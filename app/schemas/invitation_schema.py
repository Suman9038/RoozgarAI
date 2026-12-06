from datetime import datetime
from typing import Annotated
from uuid import UUID

from pydantic import BaseModel, EmailStr, Field

from app.schemas.base_schema import BaseResponseSchema
from app.schemas.enums import CompanyRoleEnum, InvitationStatusEnum


class InvitationCreate(BaseModel):
    email: Annotated[EmailStr, Field(..., description="Email address for invitation")]
    role: Annotated[CompanyRoleEnum, Field(..., description="Role to invite")]


class InvitationAccept(BaseModel):
    token: Annotated[str, Field(..., min_length=1, description="Raw invitation token")]


class InvitationResponse(BaseResponseSchema):
    id: UUID
    company_id: UUID
    email: EmailStr
    role: CompanyRoleEnum
    status: InvitationStatusEnum
    expires_at: datetime
    created_at: datetime
