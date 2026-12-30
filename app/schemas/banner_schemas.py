from datetime import datetime, timezone
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field

from app.schemas.base_schema import BaseResponseSchema
from app.schemas.enums import BrandingChoiceEnum


class BrandPalette(BaseModel):
    primary_color: str = "#2563EB"
    secondary_color: str = "#1E293B"
    background_color: str = "#FFFFFF"
    text_color: str = "#0F172A"


class BrandDetails(BaseModel):
    company_name: str
    website_url: str | None = None
    logo_url: str | None = None
    local_logo_path: str | None = None
    palette: BrandPalette = Field(default_factory=BrandPalette)
    fonts: list[str] = Field(default_factory=list)
    is_scraped: bool = False


class BannerStyleOptions(BaseModel):
    primary_color: str | None = Field(
        default=None,
        pattern=r"^#[0-9A-Fa-f]{6}$",
        description="Resolved #RRGGBB brand accent hex color (convert any color name before passing).",
    )
    font_family: str | None = None
    layout_style: str = "modern_bold"
    show_salary_pill: bool = True
    show_logo: bool = True


class BannerToolInput(BaseModel):
    """Structured tool contract for the autonomous LangGraph banner_node agent."""

    branding_mode: BrandingChoiceEnum = Field(
        default=BrandingChoiceEnum.SKIP,
        description="SCRAPE (company URL), UPLOAD (user logo), or SKIP (smart random defaults).",
    )
    brand_color_hex: str | None = Field(
        default=None,
        pattern=r"^#[0-9A-Fa-f]{6}$",
        description=(
            "Convert any color name the recruiter asks for (e.g. 'Google blue' -> '#4285F4', "
            "'warm coral' -> '#FF6F61') into #RRGGBB. Leave null for a random accent color."
        ),
    )
    font_family: str | None = Field(
        default=None,
        max_length=50,
        description="Requested Google Font family name (e.g. 'Inter', 'Poppins', 'Space Grotesk', 'DM Sans').",
    )
    logo_source: Literal["upload", "scrape"] | None = Field(
        default=None,
        description=(
            "Explicit logo choice when switching sources: 'upload' to keep/use the uploaded logo, "
            "or 'scrape' to switch to the scraped website logo URL. Leave null to keep current source."
        ),
    )
    use_random_color: bool = Field(
        default=False,
        description="True only when the recruiter explicitly asks to drop the scraped/previous color and pick a random accent.",
    )
    regenerate_scene: bool = Field(
        default=False,
        description="True only when job role/location changed or user explicitly asked for a new background image.",
    )
    scene_hint: str | None = Field(
        default=None,
        max_length=250,
        description="Optional visual direction from recruiter when requesting/changing the background photo (e.g. 'luxury hotel reception lobby').",
    )


class BannerResponse(BaseResponseSchema):
    id: UUID | None = None
    job_id: UUID | None = None
    banner_url: str
    local_path: str
    social_image_url: str | None = None
    social_file_id: str | None = None
    social_scene_prompt: str | None = None
    primary_brand_color: str
    font_family: str
    font_notice: str | None = None
    color_notice: str | None = None
    layout_style: str = "modern_bold"
    width: int = 1200
    height: int = 630
    generated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
