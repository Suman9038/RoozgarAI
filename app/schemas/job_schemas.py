from datetime import datetime, timezone
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.schemas.base_schema import BaseResponseSchema
from app.schemas.enums import (
    EmploymentTypeEnum,
    JDFormatEnum,
    JobStatusEnum,
    QuestionTypeEnum,
    SeniorityLevelEnum,
    WorkArrangementEnum,
)


def _normalize_unique_strings(items: list[str], field_label: str) -> list[str]:
    cleaned: list[str] = []
    seen: set[str] = set()
    for raw in items:
        value = raw.strip()
        if not value:
            raise ValueError(f"{field_label} cannot contain empty or whitespace-only entries")
        key = value.casefold()
        if key not in seen:
            seen.add(key)
            cleaned.append(value)
    return cleaned


class JobDetails(BaseResponseSchema):
    model_config = ConfigDict(from_attributes=True, str_strip_whitespace=True)

    title: str = Field(..., min_length=1, max_length=255)
    department: str | None = Field(default=None, max_length=100)
    location: str = Field(..., min_length=1, max_length=150)
    work_arrangement: WorkArrangementEnum = WorkArrangementEnum.REMOTE
    employment_type: EmploymentTypeEnum = EmploymentTypeEnum.FULL_TIME
    seniority_level: SeniorityLevelEnum
    experience_years: str | None = Field(default=None, max_length=100)
    required_skills: list[str] = Field(default_factory=list)
    soft_skills: list[str] = Field(default_factory=list)
    education: str | None = Field(default=None, max_length=200)
    work_hour_flexibility: str | None = Field(default=None, max_length=200)
    salary_range: str | None = Field(default="Not Disclosed", max_length=100)
    min_salary: float | None = Field(default=None, ge=0)
    max_salary: float | None = Field(default=None, ge=0)
    currency: str = Field(default="INR", min_length=1, max_length=10)
    key_responsibilities: list[str] = Field(default_factory=list)
    benefits_perks: list[str] = Field(default_factory=list)
    company_name: str = Field(..., min_length=1, max_length=255)
    company_culture: str | None = Field(default=None, max_length=1000)

    @field_validator("required_skills", "soft_skills", "key_responsibilities", "benefits_perks")
    @classmethod
    def normalize_detail_lists(cls, items: list[str]) -> list[str]:
        return _normalize_unique_strings(items, "job details list entries")

    @model_validator(mode="after")
    def validate_salary_bounds(self) -> "JobDetails":
        if self.min_salary is not None and self.max_salary is not None and self.min_salary > self.max_salary:
            raise ValueError("min_salary must be less than or equal to max_salary")
        return self


class JobRecordCreate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    conversation_id: UUID
    title: str = Field(..., min_length=1, max_length=255)
    department: str | None = Field(default=None, max_length=100)
    company_name: str = Field(..., min_length=1, max_length=255)
    location: str = Field(..., min_length=1, max_length=150)
    work_arrangement: WorkArrangementEnum = WorkArrangementEnum.REMOTE
    employment_type: EmploymentTypeEnum = EmploymentTypeEnum.FULL_TIME
    seniority_level: SeniorityLevelEnum
    salary_range: str | None = Field(default=None, max_length=100)
    selected_format: JDFormatEnum = JDFormatEnum.MODERN_TECH
    job_description_html: str = Field(..., min_length=1)
    job_description_md: str = Field(..., min_length=1)
    job_details_json: dict[str, Any] = Field(default_factory=dict)
    knockout_criteria_json: dict[str, Any] | None = None
    tags_json: dict[str, Any] | None = None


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


_NON_NULLABLE_UPDATE_FIELDS = (
    "title",
    "location",
    "work_arrangement",
    "employment_type",
    "seniority_level",
    "selected_format",
    "job_description_html",
    "job_description_md",
)


class JobRecordUpdate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    title: str | None = Field(default=None, min_length=1, max_length=255)
    department: str | None = Field(default=None, max_length=100)
    location: str | None = Field(default=None, min_length=1, max_length=150)
    work_arrangement: WorkArrangementEnum | None = None
    employment_type: EmploymentTypeEnum | None = None
    seniority_level: SeniorityLevelEnum | None = None
    salary_range: str | None = Field(default=None, max_length=100)
    selected_format: JDFormatEnum | None = None
    job_description_html: str | None = Field(default=None, min_length=1)
    job_description_md: str | None = Field(default=None, min_length=1)

    @model_validator(mode="after")
    def reject_explicit_null_for_required_columns(self) -> "JobRecordUpdate":
        # Services must apply updates with model_dump(exclude_unset=True) to leave omitted fields unchanged.
        for field_name in _NON_NULLABLE_UPDATE_FIELDS:
            if field_name in self.model_fields_set and getattr(self, field_name) is None:
                raise ValueError(f"{field_name} cannot be set to null")
        return self


class JobDescriptionDraft(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    format_style: JDFormatEnum
    title: str = Field(..., min_length=1, max_length=255)
    content_html: str = Field(..., min_length=1)
    content_markdown: str = Field(..., min_length=1)
    summary: str = Field(..., min_length=1, max_length=1000)
    word_count: int = Field(default=0, ge=0)
    generated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class KnockoutQuestion(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    question: str = Field(..., min_length=1, max_length=500)
    question_type: QuestionTypeEnum = QuestionTypeEnum.BOOLEAN
    options: list[str] = Field(default_factory=list)
    ideal_answer: str | list[str] | None = None
    is_mandatory: bool = True

    @model_validator(mode="after")
    def validate_question_options(self) -> "KnockoutQuestion":
        cleaned = _normalize_unique_strings(self.options, "options")

        if self.question_type in (QuestionTypeEnum.SINGLE_CHOICE, QuestionTypeEnum.MULTIPLE_CHOICE):
            if len(cleaned) < 2:
                raise ValueError(f"{self.question_type.value} questions require at least 2 unique options")
            self.options = cleaned
            if self.ideal_answer is not None:
                lookup = {opt.casefold(): opt for opt in cleaned}
                if self.question_type == QuestionTypeEnum.SINGLE_CHOICE:
                    if not isinstance(self.ideal_answer, str) or len(self.ideal_answer) > 500:
                        raise ValueError("single_choice ideal_answer must be a string up to 500 characters")
                    matched = lookup.get(self.ideal_answer.casefold())
                    if matched is None:
                        raise ValueError("single_choice ideal_answer must match one of the available options")
                    self.ideal_answer = matched
                else:
                    if isinstance(self.ideal_answer, list):
                        parts = _normalize_unique_strings(self.ideal_answer, "ideal_answer")
                        if not parts or any(p.casefold() not in lookup for p in parts):
                            raise ValueError("multiple_choice ideal_answer values must match available options")
                        self.ideal_answer = [lookup[p.casefold()] for p in parts]
                    else:
                        if not self.ideal_answer or len(self.ideal_answer) > 500:
                            raise ValueError("multiple_choice ideal_answer must be non-empty and up to 500 characters")
                        exact = lookup.get(self.ideal_answer.casefold())
                        if exact is not None:
                            self.ideal_answer = exact
                        else:
                            parts = [p.strip() for p in self.ideal_answer.split(",") if p.strip()]
                            if not parts or any(p.casefold() not in lookup for p in parts):
                                raise ValueError("multiple_choice ideal_answer values must match available options")
                            self.ideal_answer = ", ".join(dict.fromkeys(lookup[p.casefold()] for p in parts))
        else:
            if cleaned:
                raise ValueError(f"{self.question_type.value} questions must have empty options")
            self.options = []
            if self.ideal_answer is not None:
                if not isinstance(self.ideal_answer, str) or not self.ideal_answer or len(self.ideal_answer) > 500:
                    raise ValueError(f"{self.question_type.value} ideal_answer must be a non-empty string up to 500 characters")
                if self.question_type == QuestionTypeEnum.BOOLEAN:
                    answer = self.ideal_answer.casefold()
                    if answer not in ("yes", "no"):
                        raise ValueError("boolean ideal_answer must be 'Yes' or 'No'")
                    self.ideal_answer = "Yes" if answer == "yes" else "No"
        return self


class KnockoutCriteria(BaseModel):
    must_have_qualifications: list[str] = Field(default_factory=list)
    technical_filters: list[str] = Field(default_factory=list)
    disqualifiers: list[str] = Field(default_factory=list)
    screening_questions: list[KnockoutQuestion] = Field(default_factory=list)

    @field_validator("must_have_qualifications", "technical_filters", "disqualifiers")
    @classmethod
    def validate_non_empty_items(cls, items: list[str]) -> list[str]:
        return _normalize_unique_strings(items, "criteria list entries")

    @field_validator("screening_questions")
    @classmethod
    def deduplicate_screening_questions(cls, questions: list[KnockoutQuestion]) -> list[KnockoutQuestion]:
        unique: list[KnockoutQuestion] = []
        seen: set[tuple[str, QuestionTypeEnum]] = set()
        for q in questions:
            key = (q.question.casefold(), q.question_type)
            if key not in seen:
                seen.add(key)
                unique.append(q)
        return unique


class JobTags(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    seniority_badge: str = Field(..., min_length=1, max_length=100)
    tech_stack_badges: list[str] = Field(default_factory=list)
    industry_category: str = Field(..., min_length=1, max_length=100)
    role_type_badge: str = Field(..., min_length=1, max_length=100)

    @field_validator("tech_stack_badges")
    @classmethod
    def validate_tech_stack_badges(cls, items: list[str]) -> list[str]:
        return _normalize_unique_strings(items, "tech_stack_badges")


class CompleteJobBundle(BaseModel):
    job_id: UUID | None = None
    job_details: JobDetails
    draft_jd: JobDescriptionDraft
    available_formats: dict[str, JobDescriptionDraft] = Field(default_factory=dict)
    knockout_criteria: KnockoutCriteria
    tags: JobTags

    @model_validator(mode="after")
    def validate_available_formats(self) -> "CompleteJobBundle":
        for key, draft in self.available_formats.items():
            if key != draft.format_style.value:
                raise ValueError(
                    f"available_formats key '{key}' must match draft format_style '{draft.format_style.value}'"
                )
        if self.available_formats and self.draft_jd.format_style.value not in self.available_formats:
            raise ValueError(
                f"draft_jd format '{self.draft_jd.format_style.value}' must exist in available_formats"
            )
        return self





class JobListResponse(BaseModel):
    items: list[JobRecordResponse]
    total: int
    page: int
    size: int
