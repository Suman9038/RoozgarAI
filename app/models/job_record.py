import uuid
from typing import TYPE_CHECKING, Optional

from sqlalchemy import ForeignKey, Index, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.types import Uuid

from app.models.base import Base, JSONType, TimestampMixin
from app.schemas.enums import (
    EmploymentTypeEnum,
    JDFormatEnum,
    JobStatusEnum,
    SeniorityLevelEnum,
    WorkArrangementEnum,
)

if TYPE_CHECKING:
    from app.models.company import Company
    from app.models.conversation import Conversation
    from app.models.job_banner import JobBanner
    from app.models.user import User


class JobRecord(Base, TimestampMixin):
    """Tenant-scoped generated job description bundle and screening data."""

    __tablename__ = "job_records"
    __table_args__ = (
        Index("ix_job_records_company_created", "company_id", "created_at"),
        Index("ix_job_records_company_status", "company_id", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    conversation_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("conversations.id", ondelete="CASCADE"),
        unique=True,
        nullable=False,
    )
    company_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("companies.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    created_by: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False, index=True
    )

    title: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    department: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    company_name: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    location: Mapped[str] = mapped_column(String(150), nullable=False)
    work_arrangement: Mapped[str] = mapped_column(
        String(30), default=WorkArrangementEnum.REMOTE.value, nullable=False
    )
    employment_type: Mapped[str] = mapped_column(
        String(30), default=EmploymentTypeEnum.FULL_TIME.value, nullable=False
    )
    seniority_level: Mapped[str] = mapped_column(
        String(30), default=SeniorityLevelEnum.SENIOR.value, nullable=False
    )
    salary_range: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    selected_format: Mapped[str] = mapped_column(
        String(50), default=JDFormatEnum.MODERN_TECH.value, nullable=False
    )

    job_description_html: Mapped[str] = mapped_column(Text, nullable=False)
    job_description_md: Mapped[str] = mapped_column(Text, nullable=False)

    job_details_json: Mapped[dict] = mapped_column(JSONType, nullable=False)
    knockout_criteria_json: Mapped[Optional[dict]] = mapped_column(JSONType, nullable=True)
    tags_json: Mapped[Optional[dict]] = mapped_column(JSONType, nullable=True)
    status: Mapped[str] = mapped_column(
        String(30), default=JobStatusEnum.DRAFT.value, nullable=False, index=True
    )

    conversation: Mapped["Conversation"] = relationship("Conversation", back_populates="job_record")
    company: Mapped["Company"] = relationship("Company", back_populates="jobs")
    creator: Mapped["User"] = relationship("User", back_populates="created_jobs")
    banner: Mapped[Optional["JobBanner"]] = relationship(
        "JobBanner", back_populates="job_record", uselist=False, cascade="all, delete-orphan"
    )
