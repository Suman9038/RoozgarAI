import uuid
from typing import TYPE_CHECKING, Optional

from sqlalchemy import ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.types import Uuid

from app.models.base import Base, TimestampMixin

if TYPE_CHECKING:
    from app.models.job_record import JobRecord


class JobBanner(Base, TimestampMixin):
    """Stores both Asset A (dashboard card banner) and Asset B (social media post image)."""

    __tablename__ = "job_banners"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    job_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("job_records.id", ondelete="CASCADE"),
        unique=True,
        nullable=False,
    )
    # Asset A: Recruiter dashboard card banner (Pillow)
    banner_url: Mapped[str] = mapped_column(String(500), nullable=False)
    local_path: Mapped[str] = mapped_column(String(500), nullable=False)
    # Asset B: Social media post image (Cloudflare FLUX.2 + Pillow overlay)
    social_image_url: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    social_file_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    social_scene_prompt: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    primary_brand_color: Mapped[str] = mapped_column(String(20), default="#2563EB", nullable=False)
    font_family: Mapped[str] = mapped_column(String(50), default="Arial", nullable=False)
    layout_style: Mapped[str] = mapped_column(String(50), default="modern_bold", nullable=False)
    width: Mapped[int] = mapped_column(Integer, default=1200, nullable=False)
    height: Mapped[int] = mapped_column(Integer, default=630, nullable=False)

    job_record: Mapped["JobRecord"] = relationship("JobRecord", back_populates="banner")
