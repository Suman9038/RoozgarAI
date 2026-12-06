import uuid
from typing import TYPE_CHECKING, List, Optional

from sqlalchemy import String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.types import Uuid

from app.models.base import Base, TimestampMixin
from app.schemas.enums import CompanyStatusEnum

if TYPE_CHECKING:
    from app.models.company_invitation import CompanyInvitation
    from app.models.company_member import CompanyMember
    from app.models.conversation import Conversation
    from app.models.job_record import JobRecord


class Company(Base, TimestampMixin):
    """Multi-tenant workspace representing a customer organization."""

    __tablename__ = "companies"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(200), nullable=False, index=True)
    slug: Mapped[str] = mapped_column(String(220), unique=True, nullable=False, index=True)
    website_url: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    logo_url: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    industry: Mapped[Optional[str]] = mapped_column(String(150), nullable=True)
    company_size: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    description: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    linkedin_url: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    location: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)
    status: Mapped[str] = mapped_column(
        String(30), default=CompanyStatusEnum.PENDING.value, nullable=False, index=True
    )

    members: Mapped[List["CompanyMember"]] = relationship(
        "CompanyMember", back_populates="company", cascade="all, delete-orphan"
    )
    invitations: Mapped[List["CompanyInvitation"]] = relationship(
        "CompanyInvitation", back_populates="company", cascade="all, delete-orphan"
    )
    conversations: Mapped[List["Conversation"]] = relationship("Conversation", back_populates="company")
    jobs: Mapped[List["JobRecord"]] = relationship("JobRecord", back_populates="company")
