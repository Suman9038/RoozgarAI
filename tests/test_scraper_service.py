import json
import socket
import unittest
from unittest.mock import AsyncMock, patch

import httpcore
import httpx

from app.graphs.tools import (
    CANVAS_TOOLS,
    canvas_tool_node,
    scrape_company_branding_tool,
)
from app.services import scraper_service as ss


def _fake_addrinfo(ip: str):
    family = socket.AF_INET6 if ":" in ip else socket.AF_INET
    return [(family, socket.SOCK_STREAM, 6, "", (ip, 443))]


def _fake_mixed_addrinfo(*ips: str):
    rows = []
    for ip in ips:
        family = socket.AF_INET6 if ":" in ip else socket.AF_INET
        rows.append((family, socket.SOCK_STREAM, 6, "", (ip, 443)))
    return rows


class _FakeStreamResponse:
    def __init__(self, status_code: int, headers: dict[str, str], chunks: list[bytes], encoding: str = "utf-8"):
        self.status_code = status_code
        self.headers = httpx.Headers(headers)
        self._chunks = chunks
        self.encoding = encoding

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False

    async def aiter_bytes(self):
        for chunk in self._chunks:
            yield chunk


class _MockClientFactory:
    def __init__(self, handler):
        self._handler = handler

    def __call__(self, *args, **kwargs):
        self._kwargs = kwargs
        return self

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False

    def stream(self, method: str, url: str):
        return self._handler(url)


class TestScraperService(unittest.IsolatedAsyncioTestCase):
    async def test_validate_safe_url_blocks_unsafe_and_malformed_targets(self) -> None:
        for bad in (
            "file:///etc/passwd",
            "ftp://example.com/file",
            "javascript:alert(1)",
            "https://user:pass@example.com",
            "https://example.com:notaport/path",
            "https://example.com:99999/path",
            "https://example.com/" + "a" * ss.MAX_URL_LENGTH,
            "",
        ):
            self.assertIsNone(await ss.validate_safe_url(bad), bad)

        for private_ip in (
            "127.0.0.1",
            "10.0.0.5",
            "172.16.0.1",
            "192.168.1.10",
            "169.254.169.254",
            "::1",
            "fc00::1",
            "fe80::1",
            "::ffff:127.0.0.1",
            "0.0.0.0",
        ):
            with patch.object(ss.socket, "getaddrinfo", return_value=_fake_addrinfo(private_ip)):
                self.assertIsNone(await ss.validate_safe_url("https://internal.test"), private_ip)

        # Mixed public + private DNS records must be rejected.
        with patch.object(
            ss.socket, "getaddrinfo", return_value=_fake_mixed_addrinfo("93.184.216.34", "10.0.0.1")
        ):
            self.assertIsNone(await ss.validate_safe_url("https://mixed.example.com"))

        with patch.object(ss.socket, "getaddrinfo", return_value=_fake_addrinfo("93.184.216.34")):
            self.assertEqual(await ss.validate_safe_url("  example.com  "), "https://example.com")
            self.assertEqual(await ss.validate_safe_url("https://example.com:8443/jobs"), "https://example.com:8443/jobs")

    async def test_ip_pinned_backend_prevents_dns_rebinding_at_connect_time(self) -> None:
        inner = AsyncMock()
        inner.connect_tcp = AsyncMock(return_value="STREAM_OK")
        backend = ss._SafePublicNetworkBackend(inner=inner)

        # 1. Pins exact resolved public IP (never passes hostname to inner socket connect).
        with patch.object(ss.socket, "getaddrinfo", return_value=_fake_addrinfo("93.184.216.34")):
            stream = await backend.connect_tcp("rebind.example.com", 443, timeout=3.0)
        self.assertEqual(stream, "STREAM_OK")
        self.assertEqual(inner.connect_tcp.call_args.kwargs["host"], "93.184.216.34")

        # 2. If DNS flips to loopback before connect, connect_tcp blocks it and never dials inner.
        inner.connect_tcp.reset_mock()
        with patch.object(ss.socket, "getaddrinfo", return_value=_fake_addrinfo("127.0.0.1")):
            with self.assertRaises(httpcore.ConnectError):
                await backend.connect_tcp("rebind.example.com", 443, timeout=3.0)
        inner.connect_tcp.assert_not_called()

        # 3. _create_safe_transport installs the IP-pinned backend on AsyncHTTPTransport.
        transport = ss._create_safe_transport()
        self.assertIsInstance(transport._pool._network_backend, ss._SafePublicNetworkBackend)

    def test_domain_company_name_handles_subdomains_and_cctlds(self) -> None:
        self.assertEqual(ss._domain_company_name("https://careers.google.com"), "Google")
        self.assertEqual(ss._domain_company_name("https://www.roozgar-ai.com"), "Roozgar Ai")
        self.assertEqual(ss._domain_company_name("https://jobs.acme.co.in"), "Acme")

    def test_parse_branding_html_priority_colors_and_fonts(self) -> None:
        html = """
        <html>
          <head>
            <meta property="og:site_name" content="Acme Hiring">
            <meta property="og:logo" content="/og-logo.png">
            <meta name="theme-color" content="#0f8">
            <link rel="icon" href="/favicon.ico">
            <style>
              :root { --bg: #FFFFFF; --brand-primary: #0f8; --accent-color: #1D4ED8; }
              body { font-family: 'Poppins', system-ui, sans-serif; }
              h1 { font-family: "Space Grotesk", "Poppins", monospace; }
            </style>
          </head>
          <body>
            <header><img src="/assets/brand-logo.png" alt="Acme logo"></header>
            <h1>Careers</h1>
          </body>
        </html>
        """
        brand = ss.parse_branding_html(html, "https://acme.com/careers")
        self.assertTrue(brand.is_scraped)
        self.assertEqual(brand.company_name, "Acme Hiring")
        self.assertEqual(brand.logo_url, "https://acme.com/assets/brand-logo.png")  # header logo beats favicon/og:logo
        self.assertEqual(brand.palette.primary_color, "#00FF88")
        self.assertEqual(brand.palette.secondary_color, "#1D4ED8")
        self.assertEqual(brand.fonts, ["Poppins", "Space Grotesk"])

    def test_parse_branding_html_favicon_fallback_and_bare_page(self) -> None:
        fav_html = '<html><head><title>Roozgar | Jobs</title><link rel="icon" href="/fav.png"></head></html>'
        fav = ss.parse_branding_html(fav_html, "https://roozgar.ai")
        self.assertTrue(fav.is_scraped)
        self.assertEqual(fav.logo_url, "https://roozgar.ai/fav.png")

        bare_html = """
        <html><head>
          <title>Roozgar | Jobs</title>
          <meta name="theme-color" content="not-a-color">
          <link rel="icon" href="javascript:alert(1)">
          <style>:root { --primary-bg: #F8FAFC; }</style>
        </head></html>
        """
        bare = ss.parse_branding_html(bare_html, "https://roozgar.ai")
        self.assertFalse(bare.is_scraped)
        self.assertEqual(bare.company_name, "Roozgar")
        self.assertIsNone(bare.logo_url)

    async def test_fetch_html_redirects_errors_and_size_guards(self) -> None:
        html = b'<html><head><title>Final Site</title><meta name="theme-color" content="#10B981"></head></html>'

        # Safe redirect succeeds.
        def safe_redir(url):
            if url == "https://start.example.com":
                return _FakeStreamResponse(302, {"location": "https://final.example.com/about"}, [])
            return _FakeStreamResponse(200, {"content-type": "text/html; charset=utf-8"}, [html])

        with patch.object(ss.httpx, "AsyncClient", _MockClientFactory(safe_redir)):
            brand = await ss.scrape_company_branding("https://start.example.com")
            self.assertTrue(brand.is_scraped)
            self.assertEqual(brand.company_name, "Final Site")

        # Redirect loop exceeding MAX_REDIRECTS fails cleanly.
        loop_count = 0

        def redir_loop(url):
            nonlocal loop_count
            loop_count += 1
            return _FakeStreamResponse(302, {"location": f"https://loop.example.com/{loop_count}"}, [])

        with patch.object(ss.httpx, "AsyncClient", _MockClientFactory(redir_loop)):
            self.assertFalse((await ss.scrape_company_branding("https://loop.example.com/0")).is_scraped)
            self.assertEqual(loop_count, ss.MAX_REDIRECTS + 1)

        # Missing redirect Location, 404/500, non-HTML, oversized Content-Length, oversized stream, timeout.
        cases = [
            _FakeStreamResponse(302, {}, []),
            _FakeStreamResponse(404, {"content-type": "text/html"}, [b"missing"]),
            _FakeStreamResponse(500, {"content-type": "text/html"}, [b"err"]),
            _FakeStreamResponse(200, {"content-type": "application/json"}, [b'{"ok":true}']),
            _FakeStreamResponse(200, {"content-type": "text/html", "content-length": str(ss.MAX_HTML_BYTES + 1)}, []),
            _FakeStreamResponse(200, {"content-type": "text/html"}, [b"x" * (ss.MAX_HTML_BYTES + 1)]),
        ]
        for resp in cases:
            with patch.object(ss.httpx, "AsyncClient", _MockClientFactory(lambda url, r=resp: r)):
                self.assertFalse((await ss.scrape_company_branding("https://test.example.com")).is_scraped)

        def raise_timeout(url):
            raise httpx.ConnectTimeout("timeout")

        with patch.object(ss.httpx, "AsyncClient", _MockClientFactory(raise_timeout)):
            self.assertFalse((await ss.scrape_company_branding("https://slow.example.com")).is_scraped)

    async def test_download_logo_bytes_security_and_happy_path(self) -> None:
        png = b"\x89PNG\r\n\x1a\n" + b"0" * 32
        # Valid raster logo download.
        with patch.object(
            ss.httpx,
            "AsyncClient",
            _MockClientFactory(lambda url: _FakeStreamResponse(200, {"content-type": "image/png"}, [png])),
        ):
            self.assertEqual(await ss.download_logo_bytes("https://acme.com/logo.png"), png)

        # Reject SVG / HTML content types.
        for bad_ct in ("image/svg+xml", "text/html"):
            with patch.object(
                ss.httpx,
                "AsyncClient",
                _MockClientFactory(lambda url, ct=bad_ct: _FakeStreamResponse(200, {"content-type": ct}, [b"<svg/>"])),
            ):
                self.assertIsNone(await ss.download_logo_bytes("https://acme.com/logo.svg"))

        # Reject oversized logo.
        with patch.object(
            ss.httpx,
            "AsyncClient",
            _MockClientFactory(
                lambda url: _FakeStreamResponse(
                    200, {"content-type": "image/png", "content-length": str(ss.MAX_LOGO_BYTES + 1)}, []
                )
            ),
        ):
            self.assertIsNone(await ss.download_logo_bytes("https://acme.com/huge.png"))

        # Private IP blocked by real _SafePublicNetworkBackend path.
        with patch.object(ss.socket, "getaddrinfo", return_value=_fake_addrinfo("127.0.0.1")):
            self.assertIsNone(await ss.download_logo_bytes("http://127.0.0.1/logo.png"))

        # Redirect to private IP blocked at connect time inside transport.
        backend = ss._SafePublicNetworkBackend(inner=AsyncMock())
        with patch.object(ss.socket, "getaddrinfo", return_value=_fake_addrinfo("169.254.169.254")):
            with self.assertRaises(ss._BlockedDestinationError):
                await backend.connect_tcp("169.254.169.254", 80)

    async def test_langgraph_tool_contract_returns_compact_dict(self) -> None:
        tool_names = [t.name for t in CANVAS_TOOLS]
        self.assertIn("scrape_company_branding", tool_names)
        self.assertIn("render_job_banners", tool_names)
        self.assertIn("save_and_publish_job", tool_names)
        self.assertIn("scrape_company_branding", canvas_tool_node.tools_by_name)

        with patch.object(ss.socket, "getaddrinfo", return_value=_fake_addrinfo("127.0.0.1")):
            cmd = await scrape_company_branding_tool.coroutine(
                tool_call_id="tc1",
                state={"tool_attempts": 0, "brand_details": {}},
                website_url="http://127.0.0.1",
            )
        payload = json.loads(cmd.update["messages"][0].content)
        self.assertFalse(payload["ok"])
        self.assertFalse(payload["has_logo_url"])
        self.assertEqual(cmd.update["tool_attempts"], 1)


if __name__ == "__main__":
    unittest.main()
