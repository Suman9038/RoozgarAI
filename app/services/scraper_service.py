import asyncio
import ipaddress
import re
import socket
import typing
from urllib.parse import urljoin, urlparse

import httpcore
import httpx
from scrapling.parser import Selector

from app.core.logger import logger
from app.schemas.banner_schemas import BrandDetails, BrandPalette

SCRAPE_TIMEOUT = httpx.Timeout(connect=4.0, read=6.0, write=4.0, pool=4.0)
LOGO_TIMEOUT = httpx.Timeout(connect=3.0, read=5.0, write=5.0, pool=3.0)
MAX_HTML_BYTES = 2 * 1024 * 1024  # 2 MB cap prevents memory/decompression bombs
MAX_LOGO_BYTES = 2 * 1024 * 1024  # 2 MB cap for downloaded brand logos
MAX_REDIRECTS = 3
MAX_URL_LENGTH = 2048

_SCRAPE_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml;q=0.9,*/*;q=0.8",
}
_LOGO_HEADERS = {
    "User-Agent": _SCRAPE_HEADERS["User-Agent"],
    "Accept": "image/png,image/jpeg,image/webp,image/gif,image/x-icon;q=0.9,*/*;q=0.1",
}
_ALLOWED_IMAGE_TYPES = {
    "image/png",
    "image/jpeg",
    "image/webp",
    "image/gif",
    "image/x-icon",
    "image/vnd.microsoft.icon",
}
_COMMON_SUBDOMAINS = {
    "www",
    "careers",
    "career",
    "jobs",
    "job",
    "join",
    "apply",
    "hire",
    "hiring",
    "app",
    "portal",
    "mail",
    "blog",
    "docs",
    "en",
}
_TWO_PART_SUFFIXES = {
    "co.in",
    "co.uk",
    "com.au",
    "co.jp",
    "org.in",
    "net.in",
    "gov.in",
    "ac.in",
    "com.br",
    "com.sg",
}
_HEX_COLOR_RE = re.compile(r"^#([0-9a-fA-F]{6}|[0-9a-fA-F]{3})$")
_CSS_BRAND_VAR_RE = re.compile(
    r"--(?:brand|primary|accent|theme)[-\w]*\s*:\s*(#(?:[0-9a-fA-F]{6}|[0-9a-fA-F]{3}))\b",
    re.IGNORECASE,
)
_FONT_FAMILY_RE = re.compile(r"font-family\s*:\s*([^;}{]+)", re.IGNORECASE)
_GENERIC_FONTS = {
    "sans-serif",
    "serif",
    "monospace",
    "cursive",
    "fantasy",
    "system-ui",
    "ui-sans-serif",
    "ui-serif",
    "ui-monospace",
    "inherit",
    "initial",
    "unset",
    "-apple-system",
    "blinkmacsystemfont",
}
_TITLE_SPLIT_RE = re.compile(r"\s*[|—–]\s*|\s+-\s+")

# shortcut: static HTTP + Scrapling Selector misses JS-rendered SPAs or Cloudflare-protected sites;
# upgrade to scrapling[fetchers] AsyncFetcher (curl_cffi) if >15% recruiter URLs return 403/429.


class _BlockedDestinationError(httpcore.ConnectError):
    """Raised when connection-time DNS resolution hits a non-public IP."""


def _is_blocked_ip(raw_ip: str) -> bool:
    ip = ipaddress.ip_address(raw_ip)
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_reserved
        or ip.is_multicast
        or ip.is_unspecified
    )


async def _resolve_public_ips(hostname: str, port: int) -> list[str]:
    """Resolve hostname once and return unique public IPs, or empty list if any record is blocked."""
    try:
        infos = await asyncio.to_thread(socket.getaddrinfo, hostname, port, type=socket.SOCK_STREAM)
    except OSError:
        return []

    if not infos:
        return []

    public_ips: list[str] = []
    for info in infos:
        ip_str = info[4][0]
        try:
            if _is_blocked_ip(ip_str):
                return []  # Reject mixed public + private DNS answers entirely
        except ValueError:
            return []
        if ip_str not in public_ips:
            public_ips.append(ip_str)
    return public_ips


class _SafePublicNetworkBackend(httpcore.AsyncNetworkBackend):
    """
    Pins outbound TCP sockets to DNS-validated public IPs at connect time (eliminates TOCTOU
    DNS rebinding) while letting httpcore preserve the original Host header and TLS SNI/cert check.
    """

    def __init__(self, inner: httpcore.AsyncNetworkBackend | None = None) -> None:
        self._inner = inner or httpcore.AnyIOBackend()

    async def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,
        local_address: str | None = None,
        socket_options: typing.Iterable[typing.Any] | None = None,
    ) -> httpcore.AsyncNetworkStream:
        public_ips = await _resolve_public_ips(host, port)
        if not public_ips:
            raise _BlockedDestinationError(f"Blocked non-public or unresolvable host: {host}")

        last_exc: Exception | None = None
        for ip in public_ips:
            try:
                return await self._inner.connect_tcp(
                    host=ip,
                    port=port,
                    timeout=timeout,
                    local_address=local_address,
                    socket_options=socket_options,
                )
            except (httpcore.ConnectError, httpcore.ConnectTimeout) as exc:
                last_exc = exc
        raise last_exc or _BlockedDestinationError(f"Failed connecting to validated IPs for {host}")

    async def connect_unix_socket(
        self,
        path: str,
        timeout: float | None = None,
        socket_options: typing.Iterable[typing.Any] | None = None,
    ) -> httpcore.AsyncNetworkStream:
        raise _BlockedDestinationError("Unix sockets are disabled for outbound scraping")

    async def sleep(self, seconds: float) -> None:
        await self._inner.sleep(seconds)


def _create_safe_transport() -> httpx.AsyncHTTPTransport:
    transport = httpx.AsyncHTTPTransport(verify=True)
    # Connect using IP-pinned backend; httpcore still sets Host & TLS server_hostname from origin URL.
    transport._pool._network_backend = _SafePublicNetworkBackend(transport._pool._network_backend)  # type: ignore[attr-defined]
    return transport


def _normalize_candidate_url(raw_url: str) -> str:
    cleaned = (raw_url or "").strip()
    if not cleaned:
        return ""
    lower = cleaned.lower()
    if "://" not in cleaned and not lower.startswith(("javascript:", "data:", "vbscript:", "file:", "ftp:")):
        first_segment = cleaned.split("/", 1)[0].split("?", 1)[0]
        if "." in first_segment:
            return f"https://{cleaned}"
    return cleaned


def _parse_safe_http_syntax(raw_url: str) -> tuple[str, str, int] | None:
    """Validate URL syntax, length, scheme, credentials, hostname, and port without DNS lookup."""
    cleaned = _normalize_candidate_url(raw_url)
    if not cleaned or len(cleaned) > MAX_URL_LENGTH:
        return None
    try:
        parsed = urlparse(cleaned)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            return None
        if parsed.username or parsed.password:
            return None
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
    except ValueError:
        return None
    return cleaned, parsed.hostname, port


def _domain_company_name(url: str) -> str:
    try:
        host = (urlparse(url).hostname or "Company").lower().strip(".")
    except ValueError:
        return "Company"
    if not host:
        return "Company"
    labels = host.split(".")
    while len(labels) > 2 and labels[0] in _COMMON_SUBDOMAINS:
        labels.pop(0)
    if len(labels) >= 3 and ".".join(labels[-2:]) in _TWO_PART_SUFFIXES:
        base = labels[-3]
    elif len(labels) >= 2:
        base = labels[-2]
    else:
        base = labels[0]
    cleaned = base.replace("-", " ").replace("_", " ").strip()
    return (cleaned.title() or "Company")[:120]


def _normalize_hex(raw: str | None) -> str | None:
    if not raw:
        return None
    match = _HEX_COLOR_RE.match(raw.strip())
    if not match:
        return None
    digits = match.group(1)
    if len(digits) == 3:
        digits = "".join(ch * 2 for ch in digits)
    return f"#{digits.upper()}"


def _is_neutral_hex(hex_code: str) -> bool:
    r, g, b = int(hex_code[1:3], 16), int(hex_code[3:5], 16), int(hex_code[5:7], 16)
    spread = max(r, g, b) - min(r, g, b)
    lum = (0.2126 * r + 0.7152 * g + 0.0722 * b) / 255.0
    return spread < 18 or lum > 0.94 or lum < 0.06


def _extract_palette(page: Selector) -> tuple[BrandPalette, bool]:
    theme_raw = page.css('meta[name="theme-color"]::attr(content)').get()
    theme_hex = _normalize_hex(theme_raw)

    style_text = "\n".join(page.css("style::text").getall())
    brand_vars: list[str] = []
    for raw_hex in _CSS_BRAND_VAR_RE.findall(style_text):
        normalized = _normalize_hex(raw_hex)
        if normalized and not _is_neutral_hex(normalized) and normalized not in brand_vars:
            brand_vars.append(normalized)

    primary = theme_hex or (brand_vars[0] if brand_vars else None)
    if not primary:
        return BrandPalette(), False

    secondary = next((c for c in brand_vars if c != primary), "#1E293B")
    return BrandPalette(primary_color=primary, secondary_color=secondary), True


def _extract_fonts(page: Selector) -> list[str]:
    style_text = "\n".join(page.css("style::text").getall())
    fonts: list[str] = []
    seen: set[str] = set()
    for decl in _FONT_FAMILY_RE.findall(style_text):
        for part in decl.split(","):
            name = part.strip().strip("'\"").strip()
            key = name.casefold()
            if not name or len(name) > 50 or key in _GENERIC_FONTS or key.startswith("var("):
                continue
            if key not in seen:
                seen.add(key)
                fonts.append(name)
            if len(fonts) >= 3:
                return fonts
    return fonts


def _extract_logo_url(page: Selector, base_url: str) -> str | None:
    """Prefer explicit brand logos over touch icons, favicons, and generic og:image."""
    selectors = (
        'header img[src*="logo" i]::attr(src)',
        'header img[alt*="logo" i]::attr(src)',
        'img[class*="logo" i]::attr(src)',
        'img[id*="logo" i]::attr(src)',
        'meta[property="og:logo"]::attr(content)',
        'meta[name="logo"]::attr(content)',
        'link[rel*="apple-touch-icon"]::attr(href)',
        'link[rel*="icon"]::attr(href)',
        'meta[property="og:image"]::attr(content)',
    )
    for selector in selectors:
        raw_logo = page.css(selector).get()
        if not raw_logo or not raw_logo.strip():
            continue
        resolved = urljoin(base_url, raw_logo.strip())
        parsed = _parse_safe_http_syntax(resolved)
        if parsed is not None:
            return parsed[0]
    return None


def _extract_company_name(page: Selector, base_url: str) -> str:
    og_name = (page.css('meta[property="og:site_name"]::attr(content)').get() or "").strip()
    if og_name:
        return og_name[:120]
    title = (page.css("title::text").get() or "").strip()
    if title:
        short = _TITLE_SPLIT_RE.split(title)[0].strip()
        if short:
            return short[:120]
    return _domain_company_name(base_url)


async def validate_safe_url(url: str) -> str | None:
    """Allow only public http/https URLs; blocks malformed ports, credentials, and non-public IPs."""
    syntax = _parse_safe_http_syntax(url)
    if syntax is None:
        return None
    cleaned, hostname, port = syntax
    public_ips = await _resolve_public_ips(hostname, port)
    return cleaned if public_ips else None


def parse_branding_html(html: str, base_url: str) -> BrandDetails:
    """
    Parse company name, logo URL, brand palette, and font hints via Scrapling Selector.
    Semantics: is_scraped=True only when at least one logo or brand color was extracted.
    """
    page = Selector(html, url=base_url)
    company_name = _extract_company_name(page, base_url)
    logo_url = _extract_logo_url(page, base_url)
    palette, found_color = _extract_palette(page)
    fonts = _extract_fonts(page)
    return BrandDetails(
        company_name=company_name,
        website_url=base_url,
        logo_url=logo_url,
        palette=palette,
        fonts=fonts,
        is_scraped=bool(logo_url or found_color),
    )


def _content_length_exceeds(headers: httpx.Headers, max_bytes: int) -> bool:
    raw = headers.get("content-length")
    if not raw:
        return False
    try:
        return int(raw) > max_bytes
    except ValueError:
        return False


async def _fetch_safely(
    url: str,
    *,
    headers: dict[str, str],
    timeout: httpx.Timeout,
    max_bytes: int,
    allowed_media: typing.Callable[[str], bool],
) -> tuple[bytes | None, str | None, str | None, str]:
    current_url = url
    transport = _create_safe_transport()
    async with httpx.AsyncClient(
        transport=transport,
        timeout=timeout,
        follow_redirects=False,
        trust_env=False,
        headers=headers,
    ) as client:
        for _ in range(MAX_REDIRECTS + 1):
            syntax = _parse_safe_http_syntax(current_url)
            if syntax is None:
                logger.warning(f"Blocked invalid URL during outbound fetch: {current_url}")
                return None, None, None, current_url
            safe_url = syntax[0]

            try:
                async with client.stream("GET", safe_url) as resp:
                    if resp.status_code in {301, 302, 303, 307, 308}:
                        location = resp.headers.get("location")
                        if not location:
                            return None, None, None, safe_url
                        current_url = urljoin(safe_url, location)
                        continue

                    if resp.status_code != 200:
                        logger.warning(f"Outbound fetch HTTP {resp.status_code} for {safe_url}")
                        return None, None, None, safe_url

                    content_type = resp.headers.get("content-type", "").split(";", 1)[0].strip().lower()
                    if not allowed_media(content_type):
                        return None, content_type, None, safe_url

                    if _content_length_exceeds(resp.headers, max_bytes):
                        logger.warning(f"Outbound fetch aborted (Content-Length > {max_bytes}) for {safe_url}")
                        return None, content_type, None, safe_url

                    chunks: list[bytes] = []
                    total = 0
                    async for chunk in resp.aiter_bytes():
                        total += len(chunk)
                        if total > max_bytes:
                            logger.warning(f"Outbound fetch aborted (stream > {max_bytes}) for {safe_url}")
                            return None, content_type, None, safe_url
                        chunks.append(chunk)

                    return b"".join(chunks), content_type, resp.encoding, safe_url
            except _BlockedDestinationError as exc:
                logger.warning(f"SSRF blocked at connect time: {exc}")
                return None, None, None, safe_url
            except httpx.ConnectError as exc:
                if isinstance(exc.__cause__, _BlockedDestinationError):
                    logger.warning(f"SSRF blocked at connect time: {exc.__cause__}")
                    return None, None, None, safe_url
                raise

    logger.warning(f"Outbound fetch exceeded max redirects ({MAX_REDIRECTS}) for {url}")
    return None, None, None, current_url


async def _fetch_html_safely(url: str) -> tuple[str | None, str]:
    body, _, encoding, final_url = await _fetch_safely(
        url,
        headers=_SCRAPE_HEADERS,
        timeout=SCRAPE_TIMEOUT,
        max_bytes=MAX_HTML_BYTES,
        allowed_media=lambda ct: ct == "text/html" or ct == "application/xhtml+xml",
    )
    if body is None:
        return None, final_url
    return body.decode(encoding or "utf-8", errors="replace"), final_url


async def download_logo_bytes(logo_url: str) -> bytes | None:
    """Safely download a public raster logo image using IP-pinned transport and size/type caps."""
    try:
        body, _, _, _ = await _fetch_safely(
            logo_url,
            headers=_LOGO_HEADERS,
            timeout=LOGO_TIMEOUT,
            max_bytes=MAX_LOGO_BYTES,
            allowed_media=lambda ct: ct in _ALLOWED_IMAGE_TYPES,
        )
        return body
    except (httpx.HTTPError, ValueError) as exc:
        logger.warning(f"Logo download failed for '{logo_url}': {exc}")
        return None


async def scrape_company_branding(website_url: str) -> BrandDetails:
    """Safely fetch and extract branding details; never raises on blocked or unreachable sites."""
    normalized = _normalize_candidate_url(website_url)
    fallback_name = _domain_company_name(normalized)
    try:
        html, final_url = await _fetch_html_safely(normalized)
    except (httpx.HTTPError, ValueError) as exc:
        logger.warning(f"Branding scrape failed for '{normalized}': {exc}")
        return BrandDetails(company_name=fallback_name, website_url=normalized or None, is_scraped=False)

    if not html:
        return BrandDetails(company_name=fallback_name, website_url=final_url or None, is_scraped=False)

    try:
        return parse_branding_html(html, final_url)
    except Exception as exc:
        logger.warning(f"Branding HTML parse failed for '{final_url}': {exc}")
        return BrandDetails(company_name=fallback_name, website_url=final_url or None, is_scraped=False)
