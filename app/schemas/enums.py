from enum import Enum


class PhaseEnum(str, Enum):
    GREETING = "GREETING"
    QUESTIONING = "QUESTIONING"
    PREVIEW = "PREVIEW"
    BANNER = "BANNER"
    COMPLETED = "COMPLETED"


class JDFormatEnum(str, Enum):
    MODERN_TECH = "MODERN_TECH"
    CORPORATE_FORMAL = "CORPORATE_FORMAL"
    STARTUP_STORY = "STARTUP_STORY"


class WorkArrangementEnum(str, Enum):
    REMOTE = "REMOTE"
    HYBRID = "HYBRID"
    ONSITE = "ONSITE"


class EmploymentTypeEnum(str, Enum):
    FULL_TIME = "FULL_TIME"
    PART_TIME = "PART_TIME"
    CONTRACT = "CONTRACT"
    INTERNSHIP = "INTERNSHIP"


class SeniorityLevelEnum(str, Enum):
    ENTRY = "ENTRY"
    JUNIOR = "JUNIOR"
    MID = "MID"
    SENIOR = "SENIOR"
    LEAD = "LEAD"
    EXECUTIVE = "EXECUTIVE"


class MediaTypeEnum(str, Enum):
    PDF = "PDF"
    DOCX = "DOCX"
    IMAGE = "IMAGE"


class UserStatusEnum(str, Enum):
    ACTIVE = "ACTIVE"
    INACTIVE = "INACTIVE"


class CompanyStatusEnum(str, Enum):
    PENDING = "PENDING"
    ACTIVE = "ACTIVE"
    SUSPENDED = "SUSPENDED"
    REJECTED = "REJECTED"


class CompanyRoleEnum(str, Enum):
    OWNER = "OWNER"
    ADMIN = "ADMIN"
    HR_MANAGER = "HR_MANAGER"
    RECRUITER = "RECRUITER"
    VIEWER = "VIEWER"


class InvitationStatusEnum(str, Enum):
    PENDING = "PENDING"
    ACCEPTED = "ACCEPTED"
    EXPIRED = "EXPIRED"
    REVOKED = "REVOKED"


class JobStatusEnum(str, Enum):
    DRAFT = "DRAFT"
    CONFIRMED = "CONFIRMED"
    PUBLISHED = "PUBLISHED"
    ARCHIVED = "ARCHIVED"


class SenderEnum(str, Enum):
    USER = "USER"
    ASSISTANT = "ASSISTANT"
    SYSTEM = "SYSTEM"


class BrandingChoiceEnum(str, Enum):
    SCRAPE = "SCRAPE"
    UPLOAD = "UPLOAD"
    SKIP = "SKIP"


class QuestionTypeEnum(str, Enum):
    # Lowercase values preserve backward compatibility with existing question_type="boolean" payloads.
    BOOLEAN = "boolean"
    TEXT = "text"
    SINGLE_CHOICE = "single_choice"
    MULTIPLE_CHOICE = "multiple_choice"
