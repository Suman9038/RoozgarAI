from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, Field

from app.schemas.base_schema import BaseResponseSchema
from app.schemas.enums import JDFormatEnum, MediaTypeEnum, PhaseEnum, SenderEnum
from app.schemas.job_schemas import CompleteJobBundle


class MessageAttachment(BaseResponseSchema):
    file_name: str
    file_url: str
    media_type: MediaTypeEnum
    file_size_bytes: int = Field(..., ge=0)


class MessageCreate(BaseModel):
    content: str = Field(..., min_length=1)
    sender: SenderEnum = SenderEnum.USER
    phase: PhaseEnum
    attachments: list[MessageAttachment] = Field(default_factory=list)


class MessageResponse(BaseResponseSchema):
    id: int
    conversation_id: UUID
    sender: SenderEnum
    content: str
    phase: PhaseEnum
    attachments_json: list[dict[str, Any]] | None = None
    created_at: datetime


class ConversationCreate(BaseModel):
    metadata_json: dict[str, Any] | None = None


class ConversationResponse(BaseResponseSchema):
    id: UUID
    user_id: UUID
    company_id: UUID
    current_phase: PhaseEnum
    is_active: bool
    metadata_json: dict[str, Any] | None = None
    created_at: datetime
    updated_at: datetime


class DiffItem(BaseModel):
    field_name: str
    old_value: Any = None
    new_value: Any = None
    diff_type: str  # added | modified | removed


class DiffPreview(BaseModel):
    has_changes: bool = False
    summary: str = ""
    changes: list[DiffItem] = Field(default_factory=list)


class ChatRequest(BaseModel):
    conversation_id: UUID | None = None
    message: str = Field(..., min_length=1)
    selected_format: JDFormatEnum | None = None
    client_metadata: dict[str, Any] | None = None


class PreviewPanel(BaseModel):
    mode: Literal["none", "jd", "banner"] = "none"
    payload: dict[str, Any] | None = None


class CanvasPanel(BaseModel):
    active_tab: Literal["none", "jd", "banner", "export"] = "none"
    available_tabs: list[Literal["jd", "banner", "export"]] = Field(default_factory=list)
    jd: dict[str, Any] | None = None
    banner: dict[str, Any] | None = None
    export: dict[str, Any] | None = None


class ChatResponse(BaseModel):
    conversation_id: UUID
    current_phase: PhaseEnum
    bot_message: str
    missing_fields: list[str] = Field(default_factory=list)
    job_bundle: CompleteJobBundle | None = None
    diff_preview: DiffPreview | None = None
    banner_url: str | None = None
    social_image_url: str | None = None
    export_bundle: dict[str, Any] | None = None
    awaiting_checkpoint: Literal["jd_preview", "banner_preview"] | None = None
    preview_panel: PreviewPanel = Field(default_factory=PreviewPanel)
    canvas: CanvasPanel = Field(default_factory=CanvasPanel)
    notices: list[str] = Field(default_factory=list)
    options: list[str] = Field(default_factory=list)
