import json
from typing import Any

from langchain_core.messages import AIMessage, BaseMessage, SystemMessage, ToolMessage
from langchain_core.runnables import RunnableConfig

from app.core.llm import get_fast_llm
from app.core.logger import logger
from app.graphs.prompts import CANVAS_AGENT_PROMPT
from app.graphs.state import ConversationalJobState
from app.graphs.tools import (
    CANVAS_TOOLS,
    MAX_SCRAPE_ATTEMPTS,
    assert_tenant_scope,
    compute_missing_fields,
)
from app.schemas.enums import PhaseEnum


def _slice_tool_safe_window(messages: list[BaseMessage], limit: int = 10) -> list[BaseMessage]:
    """Keep recent messages without splitting an AIMessage(tool_calls) from its ToolMessage."""
    if len(messages) <= limit:
        return list(messages)
    start = len(messages) - limit
    while start > 0 and isinstance(messages[start], ToolMessage):
        start -= 1
    return list(messages[start:])


def _build_workspace_snapshot(state: ConversationalJobState) -> dict[str, Any]:
    details = state.get("job_details") or {}
    bundle = state.get("active_bundle") or {}
    brand = state.get("brand_details") or {}
    missing_core, missing_rec = compute_missing_fields(details)

    return {
        "active_tab": state.get("active_tab") or "none",
        "job_details": details,
        "missing_core_fields": missing_core,
        "missing_recommended_fields": missing_rec,
        "jd_status": {
            "exists": bool(bundle),
            "selected_format": state.get("selected_format"),
            "available_formats": list((bundle.get("available_formats") or {}).keys()),
            "has_unsaved_format_edit": bool(state.get("has_unsaved_format_edit")),
            "knockout_questions": (bundle.get("knockout_criteria") or {}).get("screening_questions") or [],
        },
        "brand_details": {
            "company_name": brand.get("company_name"),
            "website_url": brand.get("website_url"),
            "logo_source": brand.get("logo_source"),
            "has_logo_file_id": bool(brand.get("logo_file_id")),
            "has_logo_url": bool(brand.get("logo_url")),
            "palette": brand.get("palette"),
            "fonts": brand.get("fonts"),
        },
        "banner_status": {
            "exists": bool(state.get("banner_url")),
            "is_banner_stale": bool(state.get("is_banner_stale")),
            "needs_new_scene": bool(state.get("needs_new_scene")),
            "active_style": state.get("banner_input") or {},
            "scrape_attempts": f"{int(state.get('tool_attempts') or 0)}/{MAX_SCRAPE_ATTEMPTS}",
        },
        "export_ready": bool(state.get("export_bundle")),
        "saved_job_id": state.get("job_id"),
    }


async def canvas_agent_node(state: ConversationalJobState, config: RunnableConfig) -> dict[str, Any]:
    """Single autonomous Canvas agent: understands natural chat, calls tools, updates live Canvas."""
    assert_tenant_scope(state, config)

    user_name = (state.get("user_name") or "there").strip()
    doc_text = (state.get("parsed_doc_text") or "").strip()[:12000]
    snapshot = _build_workspace_snapshot(state)

    system_prompt = CANVAS_AGENT_PROMPT.format(
        user_name=user_name,
        workspace_state=json.dumps(snapshot, ensure_ascii=False),
        document_text=doc_text or "None",
    )

    llm_with_tools = get_fast_llm().bind_tools(CANVAS_TOOLS)
    window = _slice_tool_safe_window(state.get("messages") or [], limit=10)
    try:
        ai_msg = await llm_with_tools.ainvoke([SystemMessage(content=system_prompt), *window])
    except Exception as exc:
        logger.warning(f"Canvas agent LLM call failed ({type(exc).__name__}: {exc})")
        retry_msg = "I hit a temporary issue replying right now. Please send that again in a moment."
        return {
            "bot_message": retry_msg,
            "messages": [AIMessage(content=retry_msg)],
            "current_phase": state.get("current_phase") or PhaseEnum.QUESTIONING.value,
        }

    updates: dict[str, Any] = {
        "messages": [ai_msg],
        "parsed_doc_text": None,  # Clear doc text once consumed so tokens stay lean
        "current_phase": state.get("current_phase") or PhaseEnum.QUESTIONING.value,
    }
    if not getattr(ai_msg, "tool_calls", None):
        content = ai_msg.content if isinstance(ai_msg.content, str) else str(ai_msg.content or "")
        updates["bot_message"] = content.strip()
    return updates


def route_after_canvas_agent(state: ConversationalJobState) -> str:
    messages = state.get("messages") or []
    if messages and isinstance(messages[-1], AIMessage) and getattr(messages[-1], "tool_calls", None):
        return "tools"
    return "done"
