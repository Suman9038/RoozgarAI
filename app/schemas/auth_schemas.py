from pydantic import BaseModel, EmailStr, Field

from app.schemas.user_schemas import UserResponse


class UserRegister(BaseModel):
    full_name: str = Field(..., min_length=1, max_length=150)
    email: EmailStr
    password: str = Field(..., min_length=8, max_length=72)


class UserLogin(BaseModel):
    email: EmailStr
    password: str = Field(..., min_length=1, max_length=72)


class TokenResponse(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"


class RefreshTokenRequest(BaseModel):
    refresh_token: str = Field(..., min_length=1)


class EmailVerificationRequest(BaseModel):
    token: str = Field(..., min_length=1)


class UserRegisterResponse(BaseModel):
    message: str
    user: UserResponse
