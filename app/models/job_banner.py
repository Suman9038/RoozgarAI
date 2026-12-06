import uuid
from typing import TYPE_CHECKING

from sqlalchemy import ForeignKey, Integer, String
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.types import Uuid

from app.models.base import Base, TimestampMixin

if TYPE_CHECKING:
    from app.models.job_record import JobRecord


class JobBanner(Base, TimestampMixin):
    """Generated 1200x630 branded social banner card linked to a job record."""

    __tablename__ = "job_banners"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    job_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("job_records.id", ondelete="CASCADE"),
        unique=True,
        nullable=False,
    )
    banner_url: Mapped[str] = mapped_column(String(500), nullable=False)
    local_path: Mapped[str] = mapped_column(String(500), nullable=False)
    primary_brand_color: Mapped[str] = mapped_column(String(20), default="#2563EB", nullable=False)
    font_family: Mapped[str] = mapped_column(String(50), default="Arial", nullable=False)
    layout_style: Mapped[str] = mapped_column(String(50), default="modern_bold", nullable=False)
    width: Mapped[int] = mapped_column(Integer, default=1200, nullable=False)
    height: Mapped[int] = mapped_column(Integer, default=630, nullable=False)

    job_record: Mapped["JobRecord"] = relationship("JobRecord", back_populates="banner")
