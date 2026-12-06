from datetime import datetime, timezone
from typing import Any
from uuid import UUID

from pydantic import BaseModel, Field

from app.schemas.base_schema import BaseResponseSchema
from app.schemas.enums import (
    EmploymentTypeEnum,
    JDFormatEnum,
    JobStatusEnum,
    SeniorityLevelEnum,
    WorkArrangementEnum,
)


class JobDetails(BaseResponseSchema):
    title: str
    department: str | None = None
    location: str
    work_arrangement: WorkArrangementEnum = WorkArrangementEnum.REMOTE
    employment_type: EmploymentTypeEnum = EmploymentTypeEnum.FULL_TIME
    seniority_level: SeniorityLevelEnum = SeniorityLevelEnum.SENIOR
    experience_years: str | None = None
    required_skills: list[str] = Field(default_factory=list)
    soft_skills: list[str] = Field(default_factory=list)
    salary_range: str | None = "Not Disclosed"
    min_salary: float | None = None
    max_salary: float | None = None
    currency: str = "INR"
    key_responsibilities: list[str] = Field(default_factory=list)
    benefits_perks: list[str] = Field(default_factory=list)
    company_name: str = "Company"
    company_culture: str | None = None


# class JobRecordCreate(BaseModel):
#     conversation_id: UUID
#     title: str = Field(..., min_length=1, max_length=255)
#     department: str | None = Field(default=None, max_length=100)
#     company_name: str = Field(..., min_length=1, max_length=255)
#     location: str = Field(..., min_length=1, max_length=150)
#     work_arrangement: WorkArrangementEnum = WorkArrangementEnum.REMOTE
#     employment_type: EmploymentTypeEnum = EmploymentTypeEnum.FULL_TIME
#     seniority_level: SeniorityLevelEnum = SeniorityLevelEnum.SENIOR
#     salary_range: str | None = Field(default=None, max_length=100)
#     selected_format: JDFormatEnum = JDFormatEnum.MODERN_TECH
#     job_description_html: str = Field(..., min_length=1)
#     job_description_md: str = Field(..., min_length=1)
#     job_details_json: dict[str, Any] = Field(default_factory=dict)
#     knockout_criteria_json: dict[str, Any] | None = None
#     tags_json: dict[str, Any] | None = None


class JobRecordResponse(BaseResponseSchema):
    id: UUID
    conversation_id: UUID
    company_id: UUID
    created_by: UUID
    title: str
    department: str | None = None
    company_name: str
    location: str
    work_arrangement: WorkArrangementEnum
    employment_type: EmploymentTypeEnum
    seniority_level: SeniorityLevelEnum
    salary_range: str | None = None
    selected_format: JDFormatEnum
    job_description_html: str
    job_description_md: str
    job_details_json: dict[str, Any]
    knockout_criteria_json: dict[str, Any] | None = None
    tags_json: dict[str, Any] | None = None
    status: JobStatusEnum
    created_at: datetime
    updated_at: datetime


class JobRecordUpdate(BaseModel):
    title: str | None = Field(default=None, max_length=255)
    department: str | None = Field(default=None, max_length=100)
    location: str | None = Field(default=None, max_length=150)
    work_arrangement: WorkArrangementEnum | None = None
    employment_type: EmploymentTypeEnum | None = None
    seniority_level: SeniorityLevelEnum | None = None
    salary_range: str | None = Field(default=None, max_length=100)
    selected_format: JDFormatEnum | None = None
    job_description_html: str | None = None
    job_description_md: str | None = None


class JobDescriptionDraft(BaseModel):
    format_style: JDFormatEnum
    title: str
    content_html: str
    content_markdown: str
    summary: str
    word_count: int = 0
    generated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class KnockoutQuestion(BaseModel):
    question: str
    question_type: str = "boolean"
    ideal_answer: str
    is_mandatory: bool = True


class KnockoutCriteria(BaseModel):
    must_have_qualifications: list[str] = Field(default_factory=list)
    technical_filters: list[str] = Field(default_factory=list)
    disqualifiers: list[str] = Field(default_factory=list)
    screening_questions: list[KnockoutQuestion] = Field(default_factory=list)


class JobTags(BaseModel):
    seniority_badge: str
    tech_stack_badges: list[str] = Field(default_factory=list)
    industry_category: str
    role_type_badge: str


class CompleteJobBundle(BaseModel):
    job_id: UUID | None = None
    job_details: JobDetails
    draft_jd: JobDescriptionDraft
    available_formats: dict[str, JobDescriptionDraft] = Field(default_factory=dict)
    knockout_criteria: KnockoutCriteria
    tags: JobTags





class JobListResponse(BaseModel):
    items: list[JobRecordResponse]
    total: int
    page: int
    size: int
