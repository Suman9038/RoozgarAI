from datetime import datetime
from typing import Annotated
from uuid import UUID

from pydantic import BaseModel, EmailStr, Field

from app.schemas.base_schema import BaseResponseSchema
from app.schemas.enums import CompanyRoleEnum, UserStatusEnum


class CompanyMemberCreate(BaseModel):
    user_id: Annotated[UUID, Field(..., description="Target user ID")]
    role: Annotated[CompanyRoleEnum, Field(..., description="Assigned company role")]


class CompanyMemberUpdate(BaseModel):
    role: CompanyRoleEnum | None = None
    status: UserStatusEnum | None = None


class CompanyMemberResponse(BaseResponseSchema):
    id: UUID
    user_id: UUID
    company_id: UUID
    full_name: str
    email: EmailStr
    role: CompanyRoleEnum
    status: UserStatusEnum
    joined_at: datetime


class CompanyMemberListResponse(BaseModel):
    items: list[CompanyMemberResponse]
    total: int
