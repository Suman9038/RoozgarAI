from typing import Annotated, Any, Literal, TypedDict

from langchain_core.messages import BaseMessage, ToolMessage
from langgraph.graph.message import add_messages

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
    - right is None -> full reset to {} (e.g. SKIP defaults)
    - key: None     -> delete that key explicitly (no stale ghost values)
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
    user_name: str

    # Bounded conversation window (full audit log lives in messages DB table)
    messages: Annotated[list[BaseMessage], add_bounded_messages]

    # Live Canvas projection (plain strings keep LANGGRAPH_STRICT_MSGPACK happy)
    active_tab: Literal["none", "jd", "banner", "export"]
    current_phase: str
    bot_message: str

    # Role intake & JD Canvas
    job_details: Annotated[dict[str, Any], merge_dict]
    parsed_doc_text: str | None
    selected_format: str | None
    active_bundle: dict[str, Any] | None
    diff_preview: dict[str, Any] | None
    has_unsaved_format_edit: bool

    # Branding & Banner Canvas
    branding_mode: str | None
    brand_details: Annotated[dict[str, Any], merge_dict]
    banner_input: dict[str, Any] | None
    tool_attempts: int
    is_banner_stale: bool
    needs_new_scene: bool

    # Asset pointers ONLY (never store raw PNG/PDF bytes in Postgres checkpoints!)
    banner_url: str | None
    banner_file_id: str | None
    social_image_url: str | None
    social_file_id: str | None
    raw_scene_file_id: str | None
    social_scene_prompt: str | None
    font_notice: str | None
    color_notice: str | None

    # Export & persisted DB record
    export_bundle: dict[str, Any] | None
    job_id: str | None
