from datetime import datetime
from typing import Annotated
from uuid import UUID

from pydantic import BaseModel, Field, HttpUrl, ValidationInfo, field_validator

from app.schemas.base_schema import BaseResponseSchema
from app.schemas.enums import CompanyStatusEnum


def _validate_company_url(v: HttpUrl | None, info: ValidationInfo) -> HttpUrl | None:
    if v is None:
        return v
    if v.scheme != "https":
        raise ValueError(f"{info.field_name} must use HTTPS")
    if info.field_name == "linkedin_url":
        host = (v.host or "").lower()
        if host != "linkedin.com" and not host.endswith(".linkedin.com"):
            raise ValueError("URL must be a valid linkedin.com domain")
        if not v.path or not v.path.startswith("/company/"):
            raise ValueError("LinkedIn URL must point to a company page (/company/...)")
    return v


class CompanyCreate(BaseModel):
    name: Annotated[str, Field(..., min_length=1, max_length=200, description="Name of the company")]
    website_url: HttpUrl | None = None
    industry: str | None = Field(default=None, max_length=150)
    company_size: str | None = Field(default=None, max_length=50)
    description: str | None = Field(default=None, max_length=500)
    linkedin_url: HttpUrl | None = None
    location: str | None = Field(default=None, max_length=200)

    _check_urls = field_validator("website_url", "linkedin_url")(_validate_company_url)


class CompanyUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    website_url: HttpUrl | None = None
    logo_url: str | None = Field(default=None, max_length=500)
    industry: str | None = Field(default=None, max_length=150)
    company_size: str | None = Field(default=None, max_length=50)
    description: str | None = Field(default=None, max_length=500)
    linkedin_url: HttpUrl | None = None
    location: str | None = Field(default=None, max_length=200)

    _check_urls = field_validator("website_url", "linkedin_url")(_validate_company_url)


class CompanyResponse(BaseResponseSchema):
    id: UUID
    name: str
    slug: str
    website_url: str | None = None
    logo_url: str | None = None
    industry: str | None = None
    company_size: str | None = None
    description: str | None = None
    linkedin_url: str | None = None
    location: str | None = None
    status: CompanyStatusEnum
    created_at: datetime


class CompanyApprovalRequest(BaseModel):
    status: CompanyStatusEnum


class CompanyListResponse(BaseResponseSchema):
    items: list[CompanyResponse]
    total: int
    page: int
    size: int
