import asyncio
import base64
import colorsys
import io
import random
import re
import tempfile
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote_plus, urlparse

import httpx
from PIL import Image, ImageDraw, ImageFont, ImageOps

from app.core.config import settings
from app.core.logger import logger
from app.core.storage import StoredFile, storage_service

BANNER_WIDTH = 1200
BANNER_HEIGHT = 630

_GOOGLE_FONTS_CSS_URL = "https://fonts.googleapis.com/css2"
_ALLOWED_FONT_HOST = "fonts.gstatic.com"
_FONT_FETCH_TIMEOUT = 5.0
_MAX_FONT_BYTES = 2 * 1024 * 1024  # 2 MB per TTF guard
_LEGACY_TTF_UA = "Mozilla/5.0"  # Triggers .ttf URLs instead of .woff2 from Google Fonts
_FONT_TEMP_DIR = Path(tempfile.gettempdir()) / "roozgar_fonts"
_DEFAULT_FONT_FALLBACK = "Inter"
_RANDOM_GOOGLE_FONTS: tuple[str, ...] = ("Inter", "Poppins", "DM Sans", "Outfit", "Space Grotesk")

# L1 in-memory cache: {slug: (regular_bytes, bold_bytes)}
_FONT_MEMORY_CACHE: dict[str, tuple[bytes, bytes]] = {}

_HEX_COLOR_RE = re.compile(r"^#?([0-9a-fA-F]{3}|[0-9a-fA-F]{6})$")
_FONT_FACE_RE = re.compile(r"@font-face\s*\{([^}]+)\}")
_FONT_WEIGHT_RE = re.compile(r"font-weight\s*:\s*(\d+)")
_FONT_URL_RE = re.compile(r"url\((https://[^)'\"]+\.(?:ttf|otf))\)")
_LLM_PREFIXES = ("Visual Scene:", "Scene:", "Description:")

RGB = tuple[int, int, int]


@dataclass(frozen=True)
class FontResolution:
    family_used: str
    regular_bytes: bytes | None
    bold_bytes: bytes | None
    notice: str | None = None


@dataclass(frozen=True)
class ColorResolution:
    hex_code: str
    rgb: RGB
    notice: str | None = None


@dataclass(frozen=True)
class BannerRenderResult:
    image_bytes: bytes
    primary_color: str
    font_family: str
    font_notice: str | None = None
    color_notice: str | None = None
    width: int = BANNER_WIDTH
    height: int = BANNER_HEIGHT


@dataclass(frozen=True)
class SocialRenderResult:
    image_bytes: bytes
    raw_scene_bytes: bytes
    primary_color: str
    font_family: str
    scene_prompt: str
    font_notice: str | None = None
    color_notice: str | None = None
    width: int = BANNER_WIDTH
    height: int = BANNER_HEIGHT


def _blend(c1: RGB, c2: RGB, factor: float) -> RGB:
    return tuple(int(c1[i] + (c2[i] - c1[i]) * factor) for i in range(3))  # type: ignore[return-value]


def _relative_luminance(rgb: RGB) -> float:
    return (0.2126 * rgb[0] + 0.7152 * rgb[1] + 0.0722 * rgb[2]) / 255.0


def _rgb_to_hex(rgb: RGB) -> str:
    return f"#{rgb[0]:02X}{rgb[1]:02X}{rgb[2]:02X}"


def contrast_text_color(bg_rgb: RGB) -> RGB:
    """Return dark ink on bright backgrounds and white on dark backgrounds (WCAG readability)."""
    return (15, 23, 42) if _relative_luminance(bg_rgb) > 0.58 else (255, 255, 255)


def parse_hex_color(value: str | None) -> RGB | None:
    """Parse hex string (#RGB/#RRGGBB) into an RGB tuple; returns None if invalid."""
    if not value:
        return None
    match = _HEX_COLOR_RE.match(value.strip())
    if not match:
        return None
    hex_str = match.group(1)
    if len(hex_str) == 3:
        hex_str = "".join(ch * 2 for ch in hex_str)
    return int(hex_str[0:2], 16), int(hex_str[2:4], 16), int(hex_str[4:6], 16)


def _random_accent_rgb() -> RGB:
    """Generate a vibrant, balanced random accent color via HSV (zero hardcoded palette list)."""
    r, g, b = colorsys.hsv_to_rgb(
        random.random(),
        random.uniform(0.55, 0.78),
        random.uniform(0.68, 0.88),
    )
    return int(r * 255), int(g * 255), int(b * 255)


def resolve_brand_color(brand_color: str | None) -> ColorResolution:
    """Resolve user/scraped #RRGGBB with luminance guard, or generate a harmonious random accent."""
    if not brand_color or not brand_color.strip():
        rgb = _random_accent_rgb()
        return ColorResolution(hex_code=_rgb_to_hex(rgb), rgb=rgb)

    rgb = parse_hex_color(brand_color)
    if rgb is None:
        fallback_rgb = _random_accent_rgb()
        return ColorResolution(
            hex_code=_rgb_to_hex(fallback_rgb),
            rgb=fallback_rgb,
            notice=f"Color '{brand_color}' was not a valid hex code; selected {_rgb_to_hex(fallback_rgb)}.",
        )

    lum = _relative_luminance(rgb)
    if lum > 0.82:
        adjusted = _blend(rgb, (51, 65, 85), 0.45)
        return ColorResolution(
            hex_code=_rgb_to_hex(adjusted),
            rgb=adjusted,
            notice=f"Adjusted bright color {brand_color} to {_rgb_to_hex(adjusted)} for readable contrast.",
        )
    if lum < 0.08:
        adjusted = _blend(rgb, (148, 163, 184), 0.48)
        return ColorResolution(
            hex_code=_rgb_to_hex(adjusted),
            rgb=adjusted,
            notice=f"Lightened dark color {brand_color} to {_rgb_to_hex(adjusted)} for visibility on dark cards.",
        )

    return ColorResolution(hex_code=_rgb_to_hex(rgb), rgb=rgb)


def _font_slug(family: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", family.strip().lower()).strip("_")


def _parse_google_font_urls(css_text: str) -> tuple[str | None, str | None]:
    """Extract allowlisted HTTPS .ttf/.otf URLs for regular (~400) and bold (~700) weights."""
    weights: dict[int, str] = {}
    for block in _FONT_FACE_RE.findall(css_text):
        w_match = _FONT_WEIGHT_RE.search(block)
        u_match = _FONT_URL_RE.search(block)
        if not u_match:
            continue
        url = u_match.group(1)
        parsed = urlparse(url)
        if parsed.scheme != "https" or parsed.netloc != _ALLOWED_FONT_HOST:
            continue
        weight = int(w_match.group(1)) if w_match else 400
        weights.setdefault(weight, url)

    if not weights:
        return None, None
    reg_weight = min(weights, key=lambda w: abs(w - 400))
    bold_weight = min(weights, key=lambda w: abs(w - 700))
    return weights[reg_weight], weights[bold_weight]


def _read_temp_font_pair(slug: str) -> tuple[bytes, bytes] | None:
    reg_path = _FONT_TEMP_DIR / f"{slug}_400.ttf"
    bold_path = _FONT_TEMP_DIR / f"{slug}_700.ttf"
    if reg_path.is_file() and bold_path.is_file():
        return reg_path.read_bytes(), bold_path.read_bytes()
    return None


def _write_temp_font_pair(slug: str, regular_bytes: bytes, bold_bytes: bytes) -> None:
    try:
        _FONT_TEMP_DIR.mkdir(parents=True, exist_ok=True)
        (_FONT_TEMP_DIR / f"{slug}_400.ttf").write_bytes(regular_bytes)
        (_FONT_TEMP_DIR / f"{slug}_700.ttf").write_bytes(bold_bytes)
    except OSError as exc:
        logger.warning(f"Could not cache font '{slug}' in temp dir: {exc}")


async def _download_google_font_pair(family: str) -> tuple[bytes, bytes] | None:
    """Fetch regular + bold .ttf bytes from Google Fonts with L1 memory & L2 OS temp cache."""
    slug = _font_slug(family)
    if not slug:
        return None

    if slug in _FONT_MEMORY_CACHE:
        return _FONT_MEMORY_CACHE[slug]

    cached = await asyncio.to_thread(_read_temp_font_pair, slug)
    if cached is not None:
        _FONT_MEMORY_CACHE[slug] = cached
        return cached

    css_url = f"{_GOOGLE_FONTS_CSS_URL}?family={quote_plus(family.strip())}:wght@400;700&display=swap"
    try:
        async with httpx.AsyncClient(timeout=_FONT_FETCH_TIMEOUT, headers={"User-Agent": _LEGACY_TTF_UA}) as client:
            css_resp = await client.get(css_url)
            if css_resp.status_code != 200:
                return None
            reg_url, bold_url = _parse_google_font_urls(css_resp.text)
            if not reg_url:
                return None

            reg_resp = await client.get(reg_url)
            if reg_resp.status_code != 200 or len(reg_resp.content) > _MAX_FONT_BYTES:
                return None
            regular_bytes = reg_resp.content

            if bold_url and bold_url != reg_url:
                bold_resp = await client.get(bold_url)
                bold_bytes = (
                    bold_resp.content
                    if bold_resp.status_code == 200 and len(bold_resp.content) <= _MAX_FONT_BYTES
                    else regular_bytes
                )
            else:
                bold_bytes = regular_bytes
    except httpx.HTTPError as exc:
        logger.warning(f"Google Fonts fetch failed for '{family}': {exc}")
        return None

    pair = (regular_bytes, bold_bytes)
    _FONT_MEMORY_CACHE[slug] = pair
    await asyncio.to_thread(_write_temp_font_pair, slug, regular_bytes, bold_bytes)
    return pair


async def resolve_font(requested_font: str | None) -> FontResolution:
    """
    Fetch any Google Font directly on demand into memory/temp cache (zero repo font bloat).
    Picks a random curated Google Font when omitted (Skip flow).
    """
    target = requested_font.strip() if requested_font and requested_font.strip() else random.choice(_RANDOM_GOOGLE_FONTS)
    pair = await _download_google_font_pair(target)
    if pair is not None:
        return FontResolution(family_used=target, regular_bytes=pair[0], bold_bytes=pair[1])

    # Fallback to default Google Font ('Inter') if proprietary/typo/unavailable
    if target.lower() != _DEFAULT_FONT_FALLBACK.lower():
        fallback_pair = await _download_google_font_pair(_DEFAULT_FONT_FALLBACK)
        if fallback_pair is not None:
            return FontResolution(
                family_used=_DEFAULT_FONT_FALLBACK,
                regular_bytes=fallback_pair[0],
                bold_bytes=fallback_pair[1],
                notice=f"Font '{target}' is unavailable on Google Fonts; used '{_DEFAULT_FONT_FALLBACK}'.",
            )

    return FontResolution(
        family_used="Default",
        regular_bytes=None,
        bold_bytes=None,
        notice=f"Font '{target}' could not be fetched (offline/unavailable); used default font.",
    )


def load_font(
    size: int,
    bold: bool = False,
    font_res: FontResolution | None = None,
) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    """Load TrueType font directly from in-memory bytes via BytesIO (cross-platform)."""
    if font_res is not None:
        raw = font_res.bold_bytes if bold else font_res.regular_bytes
        if raw:
            try:
                return ImageFont.truetype(io.BytesIO(raw), size)
            except Exception:
                pass
    return ImageFont.load_default(size=size)


def create_diagonal_gradient(width: int, height: int, start_color: RGB, end_color: RGB) -> Image.Image:
    tiny = Image.new("RGB", (2, 2))
    mid = _blend(start_color, end_color, 0.5)
    tiny.putdata([start_color, mid, mid, end_color])
    return tiny.resize((width, height), Image.Resampling.BILINEAR)


def wrap_text(
    draw: ImageDraw.ImageDraw,
    text: str,
    font: ImageFont.FreeTypeFont | ImageFont.ImageFont,
    max_width: int,
    max_lines: int = 2,
) -> list[str]:
    words = text.strip().split()
    if not words:
        return []

    lines: list[str] = []
    current = words[0]
    for word in words[1:]:
        candidate = f"{current} {word}"
        if draw.textlength(candidate, font=font) <= max_width:
            current = candidate
        else:
            lines.append(current)
            current = word
            if len(lines) == max_lines - 1:
                break
    remaining_idx = len(" ".join(lines).split()) + 1 if lines else 1
    if len(lines) == max_lines - 1 and remaining_idx < len(words):
        full_tail = " ".join([current, *words[remaining_idx:]])
        tail = full_tail
        while draw.textlength(tail + "...", font=font) > max_width and len(tail) > 3:
            tail = tail[:-1].rstrip()
        lines.append(tail + ("..." if tail != full_tail else ""))
    else:
        lines.append(current)
    return lines[:max_lines]


async def expand_visual_scene(
    job_title: str,
    location: str,
    company_name: str = "",
    department: str | None = None,
    work_arrangement: str | None = None,
    brand_color_hex: str | None = None,
    skills: list[str] | None = None,
    scene_hint: str | None = None,
) -> str:
    """Use fast LLM router to build a polished, industry-accurate visual scene (zero hardcoded role dicts)."""
    place = location.strip() or "India"
    company = company_name.strip() or "a modern company"
    dept = (department or "infer from company name, job title, and skills").strip()
    mode = (work_arrangement or "On-site").strip()
    accent = brand_color_hex or resolve_brand_color(None).hex_code
    skills_hint = ", ".join(s.strip() for s in (skills or []) if s.strip())[:160] or "None"
    extra_hint = (scene_hint or "").strip()[:250] or "None"

    try:
        from app.core.llm import get_fast_llm

        prompt = (
            "You are an award-winning commercial brand photographer writing ONE visual scene for a premium hiring banner.\n"
            f"Company: {company}\n"
            f"Job Title: {job_title}\n"
            f"Department/Industry: {dept}\n"
            f"Key Skills/Tools: {skills_hint}\n"
            f"Recruiter Visual Direction: {extra_hint}\n"
            f"City Context: {place}\n"
            f"Work Mode: {mode}\n"
            f"Subtle Brand Accent Color: {accent}\n\n"
            "Rules:\n"
            "1. Infer the TRUE industry and authentic workplace from Company + Job Title + Department + Key Skills "
            "(works for ANY job: hospitality, healthcare, tech, finance, retail, construction, logistics, kitchen/culinary, "
            "education, sales, automotive, manufacturing, legal, creative, or field work).\n"
            "2. Fix any spelling typos in the job title mentally.\n"
            "3. Choose a poised, confident Indian man or woman (lock gender ONLY if explicitly implied by the title), "
            "wearing authentic, crisp, well-fitted attire/safety gear appropriate to that exact profession.\n"
            "4. Set a BRIGHT, CLEAN, WELL-COMPOSED, ASPIRATIONAL real-world workplace (interior or outdoor if field role) "
            "with warm editorial lighting, uncluttered framing, and subtle natural brand-color accents.\n"
            "5. Describe concrete mid-action work using authentic tools/objects of THAT exact role — never default unrelated roles "
            "to generic office laptops, cramped cubicles, call-center headsets, cluttered posters, or messy traffic backgrounds "
            "(include headsets/kitchens/helmets/outdoor streets ONLY when the job genuinely requires them).\n"
            "6. Write ONLY 40-55 words of concrete visual details. Use plain color words (never raw #hex codes). "
            "No quotes, no brand names, no text on uniforms/walls/signs."
        )
        reply = await get_fast_llm().ainvoke(prompt)
        scene = str(reply.content).strip().replace("\n", " ")
        for prefix in _LLM_PREFIXES:
            if scene.lower().startswith(prefix.lower()):
                scene = scene[len(prefix) :].strip()
        if len(scene.split()) >= 10:
            return scene
    except Exception as exc:
        logger.warning(f"LLM scene expansion failed ({exc}); using generic fallback.")

    person = random.choice(["an Indian woman", "an Indian man"])
    return (
        f"{person} working as a {job_title} inside a bright, modern, upscale {dept} interior "
        f"wearing crisp role-appropriate attire and actively focused on daily tasks with sleek equipment"
    )


async def build_social_prompt(
    job_title: str,
    location: str,
    company_name: str = "",
    department: str | None = None,
    work_arrangement: str | None = None,
    brand_color_hex: str | None = None,
    skills: list[str] | None = None,
    scene_hint: str | None = None,
) -> tuple[str, str]:
    scene = await expand_visual_scene(
        job_title=job_title,
        location=location,
        company_name=company_name,
        department=department,
        work_arrangement=work_arrangement,
        brand_color_hex=brand_color_hex,
        skills=skills,
        scene_hint=scene_hint,
    )
    full_prompt = (
        f"High-end commercial editorial recruitment photograph of {scene}. "
        "Rule-of-thirds composition: subject positioned cleanly on the right half of the horizontal frame, "
        "caught mid-action naturally engaged in their work rather than posing at the camera; "
        "left half features a calm, softly blurred environment matching the scene leaving clean negative space for typography. "
        "Shot on Canon EOS R5, 85mm f/1.8 lens, natural editorial daylight, rich balanced colors, "
        "realistic skin texture, shallow depth of field, magazine-grade framing. "
        "Clean uncluttered framing — avoid unrelated generic office stock vibes, fluorescent glare, wall posters, "
        "distorted hands, extra fingers, text, letters, logos, signs, banners, or watermarks."
    )
    return full_prompt, scene


def _paste_logo(
    img: Image.Image,
    draw: ImageDraw.ImageDraw,
    logo_bytes: bytes | None,
    right_x: float,
    center_y: int,
    primary_rgb: RGB,
    max_size: int = 38,
) -> None:
    if logo_bytes:
        try:
            with Image.open(io.BytesIO(logo_bytes)) as logo:
                logo = logo.convert("RGBA")
                logo.thumbnail((max_size, max_size), Image.Resampling.LANCZOS)
                img.paste(logo, (int(right_x - logo.width), int(center_y - logo.height // 2)), logo)
                return
        except Exception:
            pass
    cx = right_x - 9
    draw.polygon(
        [(cx, center_y - 9), (cx + 9, center_y), (cx, center_y + 9), (cx - 9, center_y)],
        fill=(*primary_rgb, 255),
    )


class BannerService:
    """Generates Asset A (dashboard banner) and Asset B (Cloudflare FLUX.2 social post image)."""

    def render_dashboard_banner_sync(
        self,
        job_title: str,
        company_name: str,
        location: str,
        color_res: ColorResolution,
        font_res: FontResolution,
        salary: str | None = None,
        skills: list[str] | None = None,
        logo_bytes: bytes | None = None,
        badge_text: str = "WE'RE HIRING",
        subtitle_tag: str | None = None,
    ) -> BannerRenderResult:
        primary_rgb = color_res.rgb

        dark_start = _blend((11, 15, 28), primary_rgb, 0.14)
        dark_end = _blend((18, 24, 44), primary_rgb, 0.34)
        img = create_diagonal_gradient(BANNER_WIDTH, BANNER_HEIGHT, dark_start, dark_end)
        draw = ImageDraw.Draw(img, "RGBA")

        draw.ellipse((840, -160, 1360, 360), fill=(*primary_rgb, 55))
        draw.ellipse((940, 310, 1310, 680), fill=(16, 185, 129, 36))

        card_left, card_top = 48, 48
        card_right, card_bottom = BANNER_WIDTH - 48, BANNER_HEIGHT - 48
        draw.rounded_rectangle(
            [(card_left, card_top), (card_right, card_bottom)],
            radius=28,
            fill=(24, 33, 52, 195),
            outline=(*primary_rgb, 110),
            width=2,
        )

        font_badge = load_font(20, bold=True, font_res=font_res)
        font_brand = load_font(24, bold=True, font_res=font_res)
        font_title = load_font(54, bold=True, font_res=font_res)
        font_meta = load_font(25, bold=False, font_res=font_res)
        font_skill = load_font(21, bold=True, font_res=font_res)
        font_sub = load_font(19, bold=False, font_res=font_res)

        inner_left = 96
        inner_right = BANNER_WIDTH - 96
        max_content_w = inner_right - inner_left

        badge_bbox = draw.textbbox((0, 0), badge_text, font=font_badge)
        badge_w = (badge_bbox[2] - badge_bbox[0]) + 44
        badge_fill = (16, 185, 129)
        draw.rounded_rectangle(
            [(inner_left, 94), (inner_left + badge_w, 140)],
            radius=23,
            fill=(*badge_fill, 255),
        )
        draw.text((inner_left + 22, 104), badge_text, font=font_badge, fill=contrast_text_color(badge_fill))

        safe_company = (company_name or "Company").strip()[:32]
        comp_w = draw.textlength(safe_company, font=font_brand)
        comp_x = inner_right - comp_w
        _paste_logo(img, draw, logo_bytes, comp_x - 14, 117, primary_rgb)
        draw.text((comp_x, 103), safe_company, font=font_brand, fill=(203, 213, 225))

        title_lines = wrap_text(draw, job_title or "Open Position", font_title, max_content_w, max_lines=2)
        title_y = 186
        for line in title_lines:
            draw.text((inner_left, title_y), line, font=font_title, fill=(255, 255, 255))
            title_y += 66

        meta_y = max(title_y + 18, 290)
        cursor_x = inner_left
        meta_items = [item.strip() for item in (location or "Remote", salary or "Compensation Competitive") if item.strip()]
        for idx, text in enumerate(meta_items):
            if idx > 0:
                draw.ellipse((cursor_x + 10, meta_y + 12, cursor_x + 16, meta_y + 18), fill=(100, 116, 139, 255))
                cursor_x += 34
            dot_color = (*primary_rgb, 255) if idx == 0 else (16, 185, 129, 255)
            draw.ellipse((cursor_x, meta_y + 10, cursor_x + 11, meta_y + 21), fill=dot_color)
            cursor_x += 22
            draw.text((cursor_x, meta_y), text, font=font_meta, fill=(203, 213, 225))
            cursor_x += draw.textlength(text, font=font_meta) + 12

        clean_skills = [s.strip() for s in (skills or []) if s.strip()][:5]
        if clean_skills:
            px = inner_left
            py = meta_y + 68
            pill_h = 46
            for skill in clean_skills:
                text_w = draw.textlength(skill, font=font_skill)
                pill_w = text_w + 42
                if px + pill_w > inner_right:
                    px = inner_left
                    py += pill_h + 14
                    if py + pill_h > card_bottom - 38:
                        break
                draw.rounded_rectangle(
                    [(px, py), (px + pill_w, py + pill_h)],
                    radius=23,
                    fill=(39, 51, 74, 235),
                    outline=(*primary_rgb, 210),
                    width=2,
                )
                draw.text((px + 21, py + 10), skill, font=font_skill, fill=(226, 232, 240))
                px += pill_w + 14

        footer_y = card_bottom - 44
        draw.line([(inner_left, footer_y - 16), (inner_right, footer_y - 16)], fill=(71, 85, 105, 95), width=1)
        footer_label = subtitle_tag or "Click card to view full job details & social media creative"
        draw.rectangle([(inner_left, footer_y + 5), (inner_left + 26, footer_y + 9)], fill=(*primary_rgb, 255))
        draw.text((inner_left + 38, footer_y - 4), footer_label, font=font_sub, fill=(148, 163, 184))

        out = io.BytesIO()
        img.save(out, format="PNG", optimize=True)
        return BannerRenderResult(
            image_bytes=out.getvalue(),
            primary_color=color_res.hex_code,
            font_family=font_res.family_used,
            font_notice=font_res.notice,
            color_notice=color_res.notice,
        )

    def render_social_overlay_sync(
        self,
        background_bytes: bytes,
        job_title: str,
        company_name: str,
        location: str,
        color_res: ColorResolution,
        font_res: FontResolution,
        logo_bytes: bytes | None = None,
    ) -> bytes:
        """Composite crisp Job Title, Company Name, Logo, and vibrant scrim over scene."""
        rgb = color_res.rgb
        with Image.open(io.BytesIO(background_bytes)) as raw_bg:
            img = ImageOps.fit(
                raw_bg.convert("RGB"),
                (BANNER_WIDTH, BANNER_HEIGHT),
                method=Image.Resampling.LANCZOS,
                centering=(0.5, 0.3),
            )

        scrim_grad = Image.new("L", (2, 2))
        scrim_grad.putdata([210, 12, 225, 48])
        alpha_mask = scrim_grad.resize((BANNER_WIDTH, BANNER_HEIGHT), Image.Resampling.BILINEAR)
        scrim_tint = _blend((8, 12, 24), rgb, 0.16)
        dark_layer = Image.new("RGBA", (BANNER_WIDTH, BANNER_HEIGHT), (*scrim_tint, 255))
        dark_layer.putalpha(alpha_mask)

        composed = Image.alpha_composite(img.convert("RGBA"), dark_layer)
        draw = ImageDraw.Draw(composed, "RGBA")

        font_badge = load_font(19, bold=True, font_res=font_res)
        font_company = load_font(28, bold=True, font_res=font_res)
        font_title = load_font(58, bold=True, font_res=font_res)
        font_meta = load_font(26, bold=False, font_res=font_res)

        left_x = 68
        draw.rectangle([(0, 0), (10, BANNER_HEIGHT)], fill=(*rgb, 255))

        badge_text = "WE ARE HIRING"
        bw = draw.textlength(badge_text, font=font_badge) + 38
        draw.rounded_rectangle([(left_x, 68), (left_x + bw, 110)], radius=21, fill=(*rgb, 255))
        draw.text((left_x + 19, 77), badge_text, font=font_badge, fill=contrast_text_color(rgb))

        title_lines = wrap_text(draw, job_title or "Open Position", font_title, max_width=540, max_lines=2)
        title_top = BANNER_HEIGHT - 220 - (len(title_lines) - 1) * 66

        if logo_bytes:
            _paste_logo(composed, draw, logo_bytes, left_x + 36, title_top - 34, rgb, max_size=36)
            company_x = left_x + 48
        else:
            company_x = left_x
        draw.text((company_x, title_top - 48), (company_name or "Company").upper(), font=font_company, fill=(226, 232, 240))

        y = title_top
        for line in title_lines:
            draw.text((left_x, y), line, font=font_title, fill=(255, 255, 255))
            y += 68

        draw.ellipse((left_x, y + 14, left_x + 10, y + 24), fill=(16, 185, 129, 255))
        draw.text((left_x + 22, y + 4), location or "Remote", font=font_meta, fill=(226, 232, 240))

        out = io.BytesIO()
        composed.convert("RGB").save(out, format="PNG", optimize=True)
        return out.getvalue()

    async def _fetch_cloudflare_scene(self, prompt: str) -> bytes | None:
        account_id = settings.CLOUDFLARE_ACCOUNT_ID.strip()
        api_token = settings.CLOUDFLARE_WORKER_API_TOKEN.strip()
        model_id = settings.CLOUDFLARE_IMAGE_MODEL.strip()

        if not account_id or not api_token:
            logger.warning("Cloudflare Workers AI credentials missing; skipping Asset B generation.")
            return None

        url = f"https://api.cloudflare.com/client/v4/accounts/{account_id}/ai/run/{model_id}"
        headers = {"Authorization": f"Bearer {api_token}"}

        try:
            async with httpx.AsyncClient(timeout=60.0) as client:
                if "flux-2" in model_id:
                    # FLUX.2 models require multipart/form-data and do not accept 'steps'
                    resp = await client.post(
                        url,
                        headers=headers,
                        files={
                            "prompt": (None, prompt),
                            "width": (None, "1024"),
                            "height": (None, "576"),
                        },
                    )
                elif "flux-1" in model_id:
                    resp = await client.post(url, headers=headers, json={"prompt": prompt, "steps": 6})
                else:
                    resp = await client.post(
                        url,
                        headers=headers,
                        json={"prompt": prompt, "width": 1024, "height": 576},
                    )
        except httpx.HTTPError as exc:
            logger.error(f"Cloudflare Workers AI request failed: {exc}")
            return None

        if resp.status_code != 200:
            logger.error(f"Cloudflare Workers AI HTTP {resp.status_code}: {resp.text[:300]}")
            return None

        if "application/json" in resp.headers.get("content-type", ""):
            data = resp.json()
            encoded = data.get("result", {}).get("image") if data.get("success") else None
            if not encoded:
                logger.error("Cloudflare Workers AI returned unexpected JSON payload.")
                return None
            return base64.b64decode(encoded)

        return resp.content

    async def generate_dashboard_banner(
        self,
        job_title: str,
        company_name: str,
        location: str,
        salary: str | None = None,
        skills: list[str] | None = None,
        brand_color: str | None = None,
        font_family: str | None = None,
        logo_bytes: bytes | None = None,
        badge_text: str = "WE'RE HIRING",
        subtitle_tag: str | None = None,
        _color_res: ColorResolution | None = None,
        _font_res: FontResolution | None = None,
    ) -> BannerRenderResult:
        color_res = _color_res or resolve_brand_color(brand_color)
        font_res = _font_res or await resolve_font(font_family)
        return await asyncio.to_thread(
            self.render_dashboard_banner_sync,
            job_title,
            company_name,
            location,
            color_res,
            font_res,
            salary,
            skills,
            logo_bytes,
            badge_text,
            subtitle_tag,
        )

    async def generate_social_image(
        self,
        job_title: str,
        company_name: str,
        location: str,
        department: str | None = None,
        work_arrangement: str | None = None,
        skills: list[str] | None = None,
        brand_color: str | None = None,
        font_family: str | None = None,
        logo_bytes: bytes | None = None,
        cached_scene_bytes: bytes | None = None,
        cached_scene_prompt: str = "",
        scene_hint: str | None = None,
        _color_res: ColorResolution | None = None,
        _font_res: FontResolution | None = None,
    ) -> SocialRenderResult | None:
        """
        Generate Asset B social image.
        Pass cached_scene_bytes on style tweaks (color/font/logo) to skip Cloudflare re-generation.
        """
        color_res = _color_res or resolve_brand_color(brand_color)
        font_res = _font_res or await resolve_font(font_family)

        if cached_scene_bytes is not None:
            bg_bytes = cached_scene_bytes
            scene = cached_scene_prompt
        else:
            full_prompt, scene = await build_social_prompt(
                job_title=job_title,
                location=location,
                company_name=company_name,
                department=department,
                work_arrangement=work_arrangement,
                brand_color_hex=color_res.hex_code,
                skills=skills,
                scene_hint=scene_hint,
            )
            bg_bytes = await self._fetch_cloudflare_scene(full_prompt)
            if bg_bytes is None:
                return None

        try:
            composed_bytes = await asyncio.to_thread(
                self.render_social_overlay_sync,
                bg_bytes,
                job_title,
                company_name,
                location,
                color_res,
                font_res,
                logo_bytes,
            )
            return SocialRenderResult(
                image_bytes=composed_bytes,
                raw_scene_bytes=bg_bytes,
                primary_color=color_res.hex_code,
                font_family=font_res.family_used,
                scene_prompt=scene,
                font_notice=font_res.notice,
                color_notice=color_res.notice,
            )
        except Exception as exc:
            logger.error(f"Failed compositing social media image: {exc}")
            return None

    async def generate_and_upload_dashboard_banner(
        self,
        job_title: str,
        company_name: str,
        location: str,
        salary: str | None = None,
        skills: list[str] | None = None,
        brand_color: str | None = None,
        font_family: str | None = None,
        logo_bytes: bytes | None = None,
        _color_res: ColorResolution | None = None,
        _font_res: FontResolution | None = None,
    ) -> tuple[BannerRenderResult, StoredFile]:
        rendered = await self.generate_dashboard_banner(
            job_title=job_title,
            company_name=company_name,
            location=location,
            salary=salary,
            skills=skills,
            brand_color=brand_color,
            font_family=font_family,
            logo_bytes=logo_bytes,
            _color_res=_color_res,
            _font_res=_font_res,
        )
        stored = await storage_service.upload_file("dashboard_banner.png", rendered.image_bytes, category="banners")
        return rendered, stored

    async def generate_and_upload_social_image(
        self,
        job_title: str,
        company_name: str,
        location: str,
        department: str | None = None,
        work_arrangement: str | None = None,
        skills: list[str] | None = None,
        brand_color: str | None = None,
        font_family: str | None = None,
        logo_bytes: bytes | None = None,
        cached_scene_bytes: bytes | None = None,
        cached_scene_prompt: str = "",
        scene_hint: str | None = None,
        _color_res: ColorResolution | None = None,
        _font_res: FontResolution | None = None,
    ) -> tuple[SocialRenderResult, StoredFile] | None:
        rendered = await self.generate_social_image(
            job_title=job_title,
            company_name=company_name,
            location=location,
            department=department,
            work_arrangement=work_arrangement,
            skills=skills,
            brand_color=brand_color,
            font_family=font_family,
            logo_bytes=logo_bytes,
            cached_scene_bytes=cached_scene_bytes,
            cached_scene_prompt=cached_scene_prompt,
            scene_hint=scene_hint,
            _color_res=_color_res,
            _font_res=_font_res,
        )
        if rendered is None:
            return None
        stored = await storage_service.upload_file("social_post.png", rendered.image_bytes, category="social")
        return rendered, stored

    async def generate_job_assets(
        self,
        job_title: str,
        company_name: str,
        location: str,
        department: str | None = None,
        work_arrangement: str | None = None,
        salary: str | None = None,
        skills: list[str] | None = None,
        brand_color: str | None = None,
        font_family: str | None = None,
        logo_bytes: bytes | None = None,
        include_social: bool = True,
        cached_scene_bytes: bytes | None = None,
        cached_scene_prompt: str = "",
        scene_hint: str | None = None,
    ) -> tuple[tuple[BannerRenderResult, StoredFile], tuple[SocialRenderResult, StoredFile] | None]:
        """Resolve color & Google Font once, then generate & upload Asset A (+ Asset B concurrently)."""
        shared_color = resolve_brand_color(brand_color)
        shared_font = await resolve_font(font_family)

        banner_coro = self.generate_and_upload_dashboard_banner(
            job_title=job_title,
            company_name=company_name,
            location=location,
            salary=salary,
            skills=skills,
            logo_bytes=logo_bytes,
            _color_res=shared_color,
            _font_res=shared_font,
        )
        if not include_social:
            return await banner_coro, None

        social_coro = self.generate_and_upload_social_image(
            job_title=job_title,
            company_name=company_name,
            location=location,
            department=department,
            work_arrangement=work_arrangement,
            skills=skills,
            logo_bytes=logo_bytes,
            cached_scene_bytes=cached_scene_bytes,
            cached_scene_prompt=cached_scene_prompt,
            scene_hint=scene_hint,
            _color_res=shared_color,
            _font_res=shared_font,
        )
        return await asyncio.gather(banner_coro, social_coro)


banner_service = BannerService()
