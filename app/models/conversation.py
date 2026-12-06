import uuid
from typing import TYPE_CHECKING, List, Optional

from sqlalchemy import Boolean, ForeignKey, Index, String
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.types import Uuid

from app.models.base import Base, JSONType, TimestampMixin
from app.schemas.enums import PhaseEnum

if TYPE_CHECKING:
    from app.models.company import Company
    from app.models.job_record import JobRecord
    from app.models.message import Message
    from app.models.user import User


class Conversation(Base, TimestampMixin):
    """Tenant-scoped AI recruiter chat session aligned with LangGraph thread_id."""

    __tablename__ = "conversations"
    __table_args__ = (Index("ix_conversations_company_created", "company_id", "created_at"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    company_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("companies.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    current_phase: Mapped[str] = mapped_column(String(30), default=PhaseEnum.GREETING.value, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    metadata_json: Mapped[Optional[dict]] = mapped_column(JSONType, nullable=True)

    user: Mapped["User"] = relationship("User", back_populates="conversations")
    company: Mapped["Company"] = relationship("Company", back_populates="conversations")
    messages: Mapped[List["Message"]] = relationship(
        "Message",
        back_populates="conversation",
        cascade="all, delete-orphan",
        order_by="Message.id",
    )
    job_record: Mapped[Optional["JobRecord"]] = relationship(
        "JobRecord",
        back_populates="conversation",
        uselist=False,
        cascade="all, delete-orphan",
    )
