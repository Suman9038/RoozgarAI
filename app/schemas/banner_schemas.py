from datetime import datetime, timezone
from uuid import UUID

from pydantic import BaseModel, Field

from app.schemas.base_schema import BaseResponseSchema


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
    primary_color: str = "#2563EB"
    font_family: str = "Arial"
    layout_style: str = "modern_bold"
    show_salary_pill: bool = True
    show_logo: bool = True


class BannerResponse(BaseResponseSchema):
    id: UUID | None = None
    job_id: UUID | None = None
    banner_url: str
    local_path: str
    primary_brand_color: str = "#2563EB"
    font_family: str = "Arial"
    layout_style: str = "modern_bold"
    width: int = 1200
    height: int = 630
    generated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
