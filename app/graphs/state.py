from typing import Annotated, Any, Literal, TypedDict

from langchain_core.messages import BaseMessage, ToolMessage
from langgraph.graph.message import add_messages

from app.schemas.enums import BrandingChoiceEnum, JDFormatEnum, PhaseEnum

MAX_CHECKPOINT_MESSAGES = 24


def add_bounded_messages(left: list[BaseMessage] | None, right: Any) -> list[BaseMessage]:
    """Append via add_messages and cap checkpoint history without splitting tool-call pairs."""
    merged = add_messages(left or [], right)
    if len(merged) <= MAX_CHECKPOINT_MESSAGES:
        return merged
    start = len(merged) - MAX_CHECKPOINT_MESSAGES
    while start > 0 and isinstance(merged[start], ToolMessage):
        start -= 1
    return merged[start:]


def merge_dict(left: dict[str, Any] | None, right: dict[str, Any] | None) -> dict[str, Any]:
    """
    Safe dict reducer:
    - right is None  -> full reset to {} (e.g. SCRAPE -> Use defaults/SKIP)
    - key: None      -> delete that key explicitly (prevents stale ghost values)
    """
    if right is None:
        return {}
    out = dict(left or {})
    for key, value in right.items():
        if value is None:
            out.pop(key, None)
        else:
            out[key] = value
    return out


def build_thread_id(company_id: str, conversation_id: str) -> str:
    """Tenant-scoped LangGraph thread key (never pass bare conversation_id)."""
    return f"{company_id}:{conversation_id}"


class ConversationalJobState(TypedDict, total=False):
    # Identity / tenant scope (verified by FastAPI route BEFORE invoking graph)
    conversation_id: str
    company_id: str
    user_id: str
    user_name: str  # From User.full_name for personalized greeting

    # Conversation window (bounded in checkpoints; full audit log lives in messages DB table)
    messages: Annotated[list[BaseMessage], add_bounded_messages]

    # Routing & UI projection (store plain strings so LangGraph strict msgpack stays happy)
    current_phase: str
    is_off_topic: bool
    intent: Literal["greeting", "jd_flow", "back_to_job_details", "banner", "export"]
    bot_message: str
    options: list[str]
    preview_panel_mode: Literal["none", "jd", "banner"]

    # QUESTIONING
    job_details: Annotated[dict[str, Any], merge_dict]
    missing_fields: list[str]
    parsed_doc_text: str | None  # Cleared immediately after slot extraction

    # PREVIEW (HITL #1)
    selected_format: str | None
    active_bundle: dict[str, Any] | None  # CompleteJobBundle.model_dump(mode="json")
    diff_preview: dict[str, Any] | None   # DiffPreview.model_dump(mode="json")
    pending_edit_instruction: str | None
    has_unsaved_format_edit: bool

    # BANNER (Scrapling tool + HITL #2 + backward-jump sync)
    branding_mode: str | None
    brand_details: Annotated[dict[str, Any], merge_dict]  # BrandDetails + logo_file_id
    banner_input: dict[str, Any] | None  # BannerToolInput.model_dump(mode="json")
    tool_attempts: int  # Max 2 scrape calls per conversation
    banner_route: Literal["tools", "render", "ask_user"]
    is_banner_stale: bool
    needs_new_scene: bool

    # Asset pointers ONLY (never store raw PNG/PDF bytes in Postgres checkpoints!)
    banner_url: str | None
    banner_file_id: str | None
    social_image_url: str | None
    social_file_id: str | None
    raw_scene_file_id: str | None  # Deleted after final DB commit
    social_scene_prompt: str | None
    font_notice: str | None
    color_notice: str | None

    # COMPLETED
    export_bundle: dict[str, Any] | None  # ExportBundle.model_dump(mode="json")
    job_id: str | None
