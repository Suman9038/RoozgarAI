from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, EmailStr, Field

from app.schemas.base_schema import BaseResponseSchema


class UserResponse(BaseResponseSchema):
    id: UUID
    full_name: str
    email: EmailStr
    profile_image: str | None = None
    is_verified: bool
    is_active: bool
    last_login_at: datetime | None = None
    created_at: datetime


class UserUpdate(BaseModel):
    full_name: str | None = Field(default=None, min_length=1, max_length=150)
    profile_image: str | None = Field(default=None, max_length=500)
