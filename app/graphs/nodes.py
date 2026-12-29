import asyncio
import json
from types import SimpleNamespace
from typing import Any, Literal
from uuid import UUID

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.runnables import RunnableConfig
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.llm import get_fast_llm, get_hf_llm, get_llm
from app.core.logger import logger
from app.core.storage import storage_service
from app.graphs.prompts import (
    BANNER_AGENT_PROMPT,
    DIFF_EDIT_PROMPT,
    GREETING_PROMPT,
    GUARDRAIL_PROMPT,
    SLOT_EXTRACTION_PROMPT,
    SYNTHESIS_PROMPT,
)
from app.graphs.state import ConversationalJobState
from app.graphs.tools import BANNER_BOUND_TOOLS
from app.models.conversation import Conversation
from app.models.job_banner import JobBanner
from app.models.job_record import JobRecord
from app.schemas.banner_schemas import BannerToolInput
from app.schemas.chat_schemas import DiffItem, DiffPreview
from app.schemas.enums import (
    BrandingChoiceEnum,
    EmploymentTypeEnum,
    JDFormatEnum,
    PhaseEnum,
    SeniorityLevelEnum,
    WorkArrangementEnum,
)
from app.schemas.job_schemas import CompleteJobBundle, JobDetails
from app.services.banner_service import banner_service
from app.services.export_service import export_service
from app.services.scraper_service import download_logo_bytes
from langgraph.graph import END
from langgraph.types import Command, interrupt

MAX_SCRAPE_ATTEMPTS = 2
_SCENE_SENSITIVE_FIELDS = {"title", "department", "location"}


class GuardrailDecision(BaseModel):
    is_off_topic: bool = False
    intent: Literal["greeting", "jd_flow", "back_to_job_details", "banner", "export"] = "jd_flow"
    edit_instruction: str | None = None
    reply_message: str | None = None


class JobSlotExtraction(BaseModel):
    title: str | None = None
    department: str | None = None
    company_name: str | None = None
    location: str | None = None
    work_arrangement: WorkArrangementEnum | None = None
    employment_type: EmploymentTypeEnum | None = None
    seniority_level: SeniorityLevelEnum | None = None
    experience_years: str | None = None
    required_skills: list[str] | None = None
    soft_skills: list[str] | None = None
    salary_range: str | None = None
    min_salary: float | None = Field(default=None, ge=0)
    max_salary: float | None = Field(default=None, ge=0)
    currency: str | None = None
    key_responsibilities: list[str] | None = None
    benefits_perks: list[str] | None = None
    company_culture: str | None = None
    follow_up_question: str | None = None


class DiffEditResult(BaseModel):
    updated_fields: dict[str, Any] = Field(default_factory=dict)
    content_html: str = Field(..., min_length=1)
    content_markdown: str = Field(..., min_length=1)
    summary: str = Field(..., min_length=1)
    word_count: int = Field(default=0, ge=0)
    changes: list[DiffItem] = Field(default_factory=list)
    diff_summary: str = ""


def _assert_tenant_scope(state: ConversationalJobState, config: RunnableConfig | None) -> tuple[str, str]:
    """Fail-closed tenant & owner check: both config and state identities must exist and match."""
    configurable = (config or {}).get("configurable") or {}
    expected_company = str(configurable.get("company_id") or "").strip()
    expected_user = str(configurable.get("user_id") or "").strip()
    state_company = str(state.get("company_id") or "").strip()
    state_user = str(state.get("user_id") or "").strip()

    if not expected_company or not state_company:
        raise PermissionError("Missing tenant company_id in config or conversation state")
    if not expected_user or not state_user:
        raise PermissionError("Missing authenticated user_id in config or conversation state")
    if state_company != expected_company:
        raise PermissionError("Conversation tenant mismatch (company_id)")
    if state_user != expected_user:
        raise PermissionError("Conversation owner mismatch (user_id)")
    return expected_company, expected_user


def _last_user_text(state: ConversationalJobState) -> str:
    for msg in reversed(state.get("messages") or []):
        if isinstance(msg, HumanMessage):
            return str(msg.content).strip()
    return ""


def _format_recent_chat(messages: list[BaseMessage], limit: int = 4) -> str:
    lines: list[str] = []
    for msg in messages[-limit:]:
        role = "User" if isinstance(msg, HumanMessage) else "Assistant" if isinstance(msg, AIMessage) else "Tool"
        lines.append(f"{role}: {str(msg.content)[:500]}")
    return "\n".join(lines)


def _validate_job_details_missing(details: dict[str, Any]) -> list[str]:
    """Single source of truth: reuses JobDetails Pydantic schema instead of a duplicate field tuple."""
    try:
        JobDetails.model_validate(details)
        return []
    except ValidationError as exc:
        seen: list[str] = []
        for err in exc.errors():
            field = str(err["loc"][0]) if err.get("loc") else "job_details"
            if field not in seen:
                seen.append(field)
        return seen


def _clean_extracted_slots(extracted: JobSlotExtraction) -> dict[str, Any]:
    """Drop None/empty strings so merge_dict never accidentally clears previously gathered slots."""
    raw = extracted.model_dump(exclude_none=True)
    cleaned: dict[str, Any] = {}
    for key, val in raw.items():
        if isinstance(val, str) and not val.strip():
            continue
        if isinstance(val, list) and not val:
            continue
        cleaned[key] = val.strip() if isinstance(val, str) else val
    return cleaned


async def _delete_storage_file_quietly(file_id: str | None) -> None:
    if not file_id:
        return
    try:
        await storage_service.delete_file(file_id)
    except Exception as exc:
        logger.warning(f"Failed deleting superseded Appwrite file '{file_id}': {exc}")


def _slice_tool_safe_window(messages: list[BaseMessage], limit: int = 4) -> list[BaseMessage]:
    """Keep recent messages without splitting an AIMessage(tool_calls) from its ToolMessage."""
    if len(messages) <= limit:
        return list(messages)
    start = len(messages) - limit
    while start > 0 and isinstance(messages[start], ToolMessage):
        start -= 1
    return list(messages[start:])


async def guardrail_node(state: ConversationalJobState, config: RunnableConfig) -> dict[str, Any]:
    _assert_tenant_scope(state, config)

    text = _last_user_text(state)
    phase = state.get("current_phase") or PhaseEnum.GREETING.value
    phase_val = phase.value if isinstance(phase, PhaseEnum) else str(phase)

    msgs = state.get("messages") or []
    recent_context = _format_recent_chat(msgs[:-1], limit=2) if len(msgs) > 1 else "None"

    prompt = GUARDRAIL_PROMPT.format(
        current_phase=phase_val,
        has_bundle=bool(state.get("active_bundle")),
        recent_context=recent_context,
        user_message=text,
    )
    try:
        decision = await get_fast_llm().with_structured_output(GuardrailDecision).ainvoke(prompt)
    except Exception as exc:
        logger.warning(f"Guardrail classification failed ({exc}); defaulting to active phase.")
        return {"is_off_topic": False, "intent": "jd_flow"}

    updates: dict[str, Any] = {"is_off_topic": decision.is_off_topic, "intent": decision.intent}
    if decision.is_off_topic and decision.reply_message:
        updates["bot_message"] = decision.reply_message.strip()
    if decision.intent == "back_to_job_details" and decision.edit_instruction:
        updates["pending_edit_instruction"] = decision.edit_instruction.strip()
    return updates


def route_after_guardrail(state: ConversationalJobState) -> str:
    """
    Deterministic routing priority:
    1. Off-topic reject
    2. Explicit backward edit (when JD bundle exists)
    3. Explicit export (never swallowed by BANNER phase fallback)
    4. Greeting (only before active workflow starts so it never resets active phase)
    5. Explicit banner intent (requires active bundle; else collect missing details)
    6. Phase fallback
    """
    if state.get("is_off_topic"):
        return "reject"
    intent = state.get("intent", "jd_flow")
    phase = state.get("current_phase") or PhaseEnum.GREETING.value
    phase_val = phase.value if isinstance(phase, PhaseEnum) else str(phase)
    has_bundle = bool(state.get("active_bundle"))

    if intent == "back_to_job_details" and has_bundle:
        return "back_to_job_details"
    if intent == "export" and has_bundle:
        return "export"
    if intent == "greeting" and phase_val == PhaseEnum.GREETING.value and not state.get("job_details"):
        return "greeting"
    if intent == "banner":
        return "banner_agent" if has_bundle else "questioning"
    if phase_val == PhaseEnum.BANNER.value and has_bundle:
        return "banner_agent"
    if phase_val == PhaseEnum.COMPLETED.value and has_bundle:
        return "export"
    return "questioning"


def reject_node(state: ConversationalJobState) -> dict[str, Any]:
    # Prefer the LLM-generated tone-matched redirect from guardrail_node (0 extra calls).
    msg = (state.get("bot_message") or "").strip() or (
        "I only help with job descriptions, hiring banners, and job export links. "
        "Share a role title or upload a PDF/DOCX brief to get started."
    )
    return {
        "bot_message": msg,
        "options": ["Create a JD", "Upload brief"],
        "messages": [AIMessage(content=msg)],
    }


async def greeting_node(state: ConversationalJobState) -> dict[str, Any]:
    user_name = (state.get("user_name") or "there").strip()
    user_msg = _last_user_text(state)
    prompt = GREETING_PROMPT.format(user_name=user_name, user_message=user_msg)

    reply_text = ""
    if settings.USE_LOCAL_HF_GREETING:
        hf = get_hf_llm(temperature=0.7, timeout=3.0)
        if hf is not None:
            try:
                res = await asyncio.wait_for(hf.ainvoke(prompt), timeout=3.0)
                reply_text = str(res.content).strip()
            except Exception as exc:
                logger.warning(f"Local HF greeting failed ({type(exc).__name__}: {exc}); falling back to fast LLM.")

    if not reply_text:
        try:
            res = await asyncio.wait_for(get_fast_llm().ainvoke(prompt), timeout=6.0)
            reply_text = str(res.content).strip()
        except Exception as exc:
            logger.warning(f"Fast LLM greeting fallback failed ({exc}); using template.")
            reply_text = (
                f"Hi {user_name}. Share the role details in chat or upload a PDF/DOCX brief, "
                "and I will draft the job description."
            )

    return {
        "current_phase": PhaseEnum.QUESTIONING.value,
        "preview_panel_mode": "none",
        "bot_message": reply_text,
        "options": ["Share role details", "Upload PDF or DOCX"],
        "messages": [AIMessage(content=reply_text)],
    }


async def questioning_node(state: ConversationalJobState) -> dict[str, Any]:
    existing = dict(state.get("job_details") or {})
    doc_text = (state.get("parsed_doc_text") or "").strip()
    recent_chat = _format_recent_chat(state.get("messages") or [])

    prompt = SLOT_EXTRACTION_PROMPT.format(
        known_details=json.dumps(existing, ensure_ascii=False),
        document_text=doc_text or "None",
        recent_chat=recent_chat,
    )
    extracted_patch: dict[str, Any] = {}
    follow_up: str | None = None
    try:
        extracted = await get_fast_llm().with_structured_output(JobSlotExtraction).ainvoke(prompt)
        follow_up = (extracted.follow_up_question or "").strip() or None
        extracted_patch = _clean_extracted_slots(extracted)
        extracted_patch.pop("follow_up_question", None)
    except Exception as exc:
        logger.warning(f"Slot extraction failed ({exc}); preserving known fields.")

    merged = {**existing, **extracted_patch}
    missing = _validate_job_details_missing(merged)

    updates: dict[str, Any] = {
        "current_phase": PhaseEnum.QUESTIONING.value,
        "preview_panel_mode": "none",
        "job_details": extracted_patch,
        "missing_fields": missing,
        "parsed_doc_text": None,  # Clear doc text once processed so tokens stay lean
    }
    if missing:
        ask = ", ".join(m.replace("_", " ") for m in missing[:3])
        msg = follow_up or f"Share the remaining required details to draft the JD: {ask}."
        updates["bot_message"] = msg
        updates["options"] = []
        updates["messages"] = [AIMessage(content=msg)]
    return updates


def route_after_questioning(state: ConversationalJobState) -> str:
    return "ask_more" if state.get("missing_fields") else "synthesize"


async def synthesis_node(state: ConversationalJobState) -> dict[str, Any]:
    details = state.get("job_details") or {}
    selected = state.get("selected_format") or JDFormatEnum.MODERN_TECH
    selected_key = selected.value if isinstance(selected, JDFormatEnum) else str(selected)

    structured_llm = get_llm().with_structured_output(CompleteJobBundle)
    retry_note = ""
    last_exc: Exception | None = None
    bundle: CompleteJobBundle | None = None

    for attempt in range(2):
        prompt = SYNTHESIS_PROMPT.format(
            selected_format=selected_key,
            job_details=json.dumps(details, ensure_ascii=False),
            retry_note=retry_note,
        )
        try:
            bundle = await structured_llm.ainvoke(prompt)
            required_formats = {f.value for f in JDFormatEnum}
            if not required_formats.issubset(bundle.available_formats.keys()):
                missing = sorted(required_formats - set(bundle.available_formats.keys()))
                raise ValueError(f"available_formats missing required keys: {missing}")
            break
        except Exception as exc:
            last_exc = exc
            retry_note = f"\nPrevious output failed validation (fix this): {str(exc)[:300]}"
            logger.warning(f"JD synthesis attempt {attempt + 1} failed: {exc}")

    if bundle is None:
        raise RuntimeError(f"Failed to synthesize JD bundle after retry: {last_exc}")

    msg = "Select a format on the right, then approve or request edits."
    return {
        "current_phase": PhaseEnum.PREVIEW.value,
        "selected_format": bundle.draft_jd.format_style.value,
        "active_bundle": bundle.model_dump(mode="json"),
        "diff_preview": None,
        "has_unsaved_format_edit": False,
        "preview_panel_mode": "jd",
        "bot_message": msg,
        "options": ["Approve JD", "Edit JD", "Change details"],
        "messages": [AIMessage(content=msg)],
    }


def jd_review_node(state: ConversationalJobState) -> Command:
    """Pure interrupt() gate. Never auto-approves on empty or unknown action."""
    bundle = state.get("active_bundle")
    if not bundle:
        return Command(
            goto="questioning_node",
            update={
                "current_phase": PhaseEnum.QUESTIONING.value,
                "preview_panel_mode": "none",
                "bot_message": "Share the job details first so I can draft the JD.",
            },
        )
    selected = state.get("selected_format") or JDFormatEnum.MODERN_TECH
    selected_val = selected.value if isinstance(selected, JDFormatEnum) else str(selected)
    available = list(bundle.get("available_formats", {}).keys())

    # Keep interrupt payload compact; FastAPI builds preview_panel from state["active_bundle"].
    decision = interrupt(
        {
            "checkpoint": "jd_preview",
            "message": state.get("bot_message") or "Select a format on the right, then approve or request edits.",
            "selected_format": selected_val,
            "available_formats": available,
            "options": ["Approve JD", "Edit JD", "Change details"],
        }
    )

    if not isinstance(decision, dict):
        return Command(
            goto="jd_review_node",
            update={"bot_message": "Action not recognized. Choose Approve JD, Edit JD, or Change details."},
        )
    action = decision.get("action")
    if action == "select_format":
        fmt = decision.get("selected_format")
        formats_map = bundle.get("available_formats", {})
        if fmt not in formats_map:
            return Command(
                goto="jd_review_node",
                update={"bot_message": "Format not found. Choose one of the three shown."},
            )
        note = (
            "Switched format. Previous text edits apply to the earlier draft."
            if state.get("has_unsaved_format_edit")
            else "Format updated. Approve JD or request edits."
        )
        return Command(
            goto="jd_review_node",
            update={
                "selected_format": fmt,
                "active_bundle": {**bundle, "draft_jd": formats_map[fmt]},
                "bot_message": note,
                "preview_panel_mode": "jd",
            },
        )
    if action == "edit_diff":
        instruction = (decision.get("instruction") or "").strip()
        if len(instruction) < 3:
            return Command(
                goto="jd_review_node",
                update={"bot_message": "Describe the specific change you want to make."},
            )
        return Command(
            goto="diff_node",
            update={"pending_edit_instruction": instruction, "preview_panel_mode": "jd"},
        )
    if action == "back_to_questions":
        return Command(
            goto="questioning_node",
            update={"current_phase": PhaseEnum.QUESTIONING.value, "preview_panel_mode": "none"},
        )
    if action == "confirm":
        if state.get("is_banner_stale") and state.get("banner_url"):
            return Command(
                goto="render_banner_node",
                update={
                    "current_phase": PhaseEnum.BANNER.value,
                    "diff_preview": None,
                    "has_unsaved_format_edit": False,
                    "preview_panel_mode": "none",
                    "bot_message": "Updating your banner with the revised job details.",
                    "options": ["Approve banner", "Change style", "New photo", "Edit job details"],
                },
            )
        msg = "JD approved. Share your company URL to scrape branding, upload a logo, or choose Use defaults."
        # End turn cleanly (0 wasted LLM calls!) so the recruiter's next message enters banner_agent_node.
        return Command(
            goto=END,
            update={
                "current_phase": PhaseEnum.BANNER.value,
                "diff_preview": None,
                "has_unsaved_format_edit": False,
                "preview_panel_mode": "none",
                "bot_message": msg,
                "options": ["Scrape URL", "Upload logo", "Use defaults"],
                "messages": [AIMessage(content=msg)],
            },
        )

    return Command(
        goto="jd_review_node",
        update={"bot_message": "Action not recognized. Choose Approve JD, Edit JD, or Change details."},
    )


async def diff_node(state: ConversationalJobState) -> dict[str, Any]:
    bundle = dict(state.get("active_bundle") or {})
    draft = dict(bundle.get("draft_jd") or {})
    details = dict(state.get("job_details") or {})
    instruction = (state.get("pending_edit_instruction") or _last_user_text(state)).strip()
    selected = state.get("selected_format") or JDFormatEnum.MODERN_TECH
    selected_val = selected.value if isinstance(selected, JDFormatEnum) else str(selected)

    prompt = DIFF_EDIT_PROMPT.format(
        job_details=json.dumps(details, ensure_ascii=False),
        selected_format=selected_val,
        draft_jd=json.dumps(draft, ensure_ascii=False),
        edit_instruction=instruction,
    )
    try:
        edited = await get_fast_llm().with_structured_output(DiffEditResult).ainvoke(prompt)
    except Exception as exc:
        logger.warning(f"JD diff edit failed ({type(exc).__name__}: {exc})")
        msg = "Could not apply that edit right now. Rephrase the change and try again."
        return {
            "current_phase": PhaseEnum.PREVIEW.value,
            "pending_edit_instruction": None,
            "preview_panel_mode": "jd",
            "bot_message": msg,
            "messages": [AIMessage(content=msg)],
        }

    changed_detail_keys = set(edited.updated_fields.keys())
    candidate_details = {**details, **edited.updated_fields}
    # Explicit None deletes optional keys cleanly without bypassing required JobDetails validation.
    for key in list(candidate_details.keys()):
        if key in edited.updated_fields and edited.updated_fields[key] is None:
            candidate_details.pop(key, None)
    try:
        # Validate merged details early so bad LLM edits cannot break persist_node later.
        validated_details = JobDetails.model_validate(candidate_details).model_dump(mode="json")
    except ValidationError as exc:
        msg = f"Could not apply that change cleanly: {exc.errors()[0]['msg']}. Clarify the value to update."
        return {
            "current_phase": PhaseEnum.PREVIEW.value,
            "pending_edit_instruction": None,
            "preview_panel_mode": "jd",
            "bot_message": msg,
            "messages": [AIMessage(content=msg)],
        }

    # Emit ONLY changed keys (validated/normalized values + explicit None deletions) to merge_dict.
    details_patch: dict[str, Any] = {}
    for key in changed_detail_keys:
        if edited.updated_fields.get(key) is None:
            details_patch[key] = None
        elif key in validated_details:
            details_patch[key] = validated_details[key]

    updated_draft = {
        **draft,
        "content_html": edited.content_html,
        "content_markdown": edited.content_markdown,
        "summary": edited.summary,
        "word_count": edited.word_count,
    }
    updated_formats = dict(bundle.get("available_formats") or {})
    if selected_val in updated_formats:
        updated_formats[selected_val] = updated_draft
    updated_bundle = {
        **bundle,
        "job_details": validated_details,
        "draft_jd": updated_draft,
        "available_formats": updated_formats,
    }

    diff_preview = DiffPreview(
        has_changes=bool(edited.changes),
        summary=edited.diff_summary or "Draft updated.",
        changes=edited.changes,
    ).model_dump(mode="json")

    banner_exists = bool(state.get("banner_url"))
    needs_new_scene = bool(state.get("needs_new_scene")) or bool(changed_detail_keys & _SCENE_SENSITIVE_FIELDS)
    msg = diff_preview["summary"]

    return {
        "current_phase": PhaseEnum.PREVIEW.value,
        "job_details": details_patch,
        "active_bundle": updated_bundle,
        "diff_preview": diff_preview,
        "pending_edit_instruction": None,
        "has_unsaved_format_edit": True,
        "is_banner_stale": True if banner_exists else False,
        "needs_new_scene": needs_new_scene if banner_exists else False,
        "preview_panel_mode": "jd",
        "bot_message": msg,
        "options": ["Approve JD", "Edit JD", "Change details"],
        "messages": [AIMessage(content=msg)],
    }


def _extract_scraped_brand_from_messages(messages: list[BaseMessage]) -> tuple[dict[str, Any] | None, int]:
    """Read latest scrape_company_branding ToolMessage payload if present."""
    for msg in reversed(messages):
        if isinstance(msg, HumanMessage):
            break
        if isinstance(msg, ToolMessage) and getattr(msg, "name", "") == "scrape_company_branding":
            try:
                content = msg.content if isinstance(msg.content, str) else json.dumps(msg.content)
                data = json.loads(content)
                if isinstance(data, dict):
                    return data, 1
            except (TypeError, ValueError):
                return None, 1
    return None, 0


def _build_brand_replacement_patch(
    existing_brand: dict[str, Any], scraped_update: dict[str, Any]
) -> dict[str, Any]:
    """Replace scraped brand assets atomically; keep an uploaded logo explicitly flagged."""
    patch: dict[str, Any] = {key: None for key in existing_brand if key not in {"logo_file_id", "logo_source"}}
    patch.update(scraped_update)
    if existing_brand.get("logo_file_id"):
        # Preserve recruiter's uploaded logo while adopting newly scraped company name/colors.
        patch["logo_source"] = "upload"
    elif scraped_update.get("logo_url"):
        patch["logo_source"] = "scrape"
    return patch


def _validate_logo_source_switch(brand: dict[str, Any], target_source: str | None) -> str | None:
    """Return a user-facing error if the recruiter asks to switch to a logo source that is missing."""
    if target_source == "scrape" and not brand.get("logo_url"):
        return "No scraped website logo is available yet. Share a company URL or keep your uploaded logo."
    if target_source == "upload" and not brand.get("logo_file_id"):
        return "No uploaded logo is available yet. Upload a logo or keep the scraped website logo."
    return None


async def banner_agent_node(state: ConversationalJobState) -> dict[str, Any]:
    attempts = state.get("tool_attempts", 0)
    existing_brand = dict(state.get("brand_details") or {})
    scraped_update, attempt_inc = _extract_scraped_brand_from_messages(state.get("messages") or [])
    attempts += attempt_inc

    brand_patch: dict[str, Any] | None = None
    if scraped_update is not None:
        brand_patch = _build_brand_replacement_patch(existing_brand, scraped_update)
        current_brand = {k: v for k, v in {**existing_brand, **brand_patch}.items() if v is not None}
    else:
        current_brand = existing_brand

    details = state.get("job_details") or {}
    job_summary = f"{details.get('title', 'Role')} at {details.get('company_name', 'Company')} ({details.get('location', 'Remote')})"
    system_prompt = BANNER_AGENT_PROMPT.format(
        job_summary=job_summary,
        brand_details=json.dumps(current_brand, ensure_ascii=False),
        current_style=json.dumps(state.get("banner_input") or {}, ensure_ascii=False),
        tool_attempts=attempts,
    )

    llm_with_tools = get_fast_llm().bind_tools(BANNER_BOUND_TOOLS)
    window = _slice_tool_safe_window(state.get("messages") or [], limit=4)
    ai_msg = await llm_with_tools.ainvoke([SystemMessage(content=system_prompt), *window])
    tool_calls = getattr(ai_msg, "tool_calls", None) or []

    updates: dict[str, Any] = {
        "current_phase": PhaseEnum.BANNER.value,
        "tool_attempts": attempts,
    }
    if brand_patch is not None:
        updates["brand_details"] = brand_patch

    has_scrape = any(call.get("name") == "scrape_company_branding" for call in tool_calls)
    prepare_call = next((call for call in tool_calls if call.get("name") == "prepare_banner_config"), None)

    # Always run one scrape_company_branding FIRST so the agent inspects real tool results before rendering.
    if has_scrape:
        if attempts < MAX_SCRAPE_ATTEMPTS:
            scrape_only = [c for c in tool_calls if c.get("name") == "scrape_company_branding"][:1]
            if prepare_call is not None or len(scrape_only) < sum(
                1 for c in tool_calls if c.get("name") == "scrape_company_branding"
            ):
                updates["messages"] = [
                    AIMessage(
                        content=str(ai_msg.content or ""),
                        tool_calls=scrape_only,
                        id=getattr(ai_msg, "id", None),
                        response_metadata=getattr(ai_msg, "response_metadata", {}) or {},
                    )
                ]
            else:
                updates["messages"] = [ai_msg]
            updates["banner_route"] = "tools"
            return updates

        fallback_msg = "Could not fetch branding from that URL. Upload a logo, share a color and font, or choose Use defaults."
        updates["bot_message"] = fallback_msg
        updates["options"] = ["Upload logo", "Use defaults"]
        updates["banner_route"] = "ask_user"
        # Do NOT append an AIMessage containing unexecuted tool_calls (breaks strict APIs).
        updates["messages"] = [AIMessage(content=fallback_msg)]
        return updates

    if prepare_call is not None:
        try:
            cfg = BannerToolInput.model_validate(prepare_call.get("args") or {})
        except ValidationError as exc:
            err_msg = f"Invalid banner configuration ({exc.errors()[0]['msg']}). Share a valid #RRGGBB color or choose Use defaults."
            updates["bot_message"] = err_msg
            updates["options"] = ["Upload logo", "Use defaults"]
            updates["banner_route"] = "ask_user"
            updates["messages"] = [AIMessage(content=err_msg)]
            return updates
        if cfg.branding_mode == BrandingChoiceEnum.SKIP:
            updates["brand_details"] = None
        elif cfg.logo_source is not None:
            logo_err = _validate_logo_source_switch(current_brand, cfg.logo_source)
            if logo_err:
                updates["bot_message"] = logo_err
                updates["options"] = ["Scrape URL", "Upload logo", "Use defaults"]
                updates["banner_route"] = "ask_user"
                updates["messages"] = [AIMessage(content=logo_err)]
                return updates
            merged_patch = dict(brand_patch or {})
            merged_patch["logo_source"] = cfg.logo_source
            updates["brand_details"] = merged_patch
        updates["branding_mode"] = cfg.branding_mode.value
        updates["banner_input"] = cfg.model_dump(mode="json")
        updates["banner_route"] = "render"
        updates["messages"] = [AIMessage(content=str(ai_msg.content or "Preparing your banner preview."))]
        return updates

    reply = str(ai_msg.content).strip() or "Share your company URL to scrape branding, upload a logo, or choose Use defaults."
    updates["bot_message"] = reply
    updates["options"] = ["Scrape URL", "Upload logo", "Use defaults"]
    updates["banner_route"] = "ask_user"
    updates["messages"] = [ai_msg]
    return updates


def route_after_banner_agent(state: ConversationalJobState) -> str:
    return state.get("banner_route", "ask_user")


async def _resolve_logo_bytes(state: ConversationalJobState) -> bytes | None:
    if state.get("branding_mode") == BrandingChoiceEnum.SKIP.value:
        return None
    brand = state.get("brand_details") or {}
    logo_source = brand.get("logo_source")
    logo_url = brand.get("logo_url")
    logo_file_id = brand.get("logo_file_id")

    if logo_source == "scrape":
        return await download_logo_bytes(logo_url) if logo_url else None  # IP-pinned SSRF-safe
    if logo_source == "upload":
        if not logo_file_id:
            return None
        try:
            return await storage_service.download_file(logo_file_id)
        except Exception as exc:
            logger.warning(f"Failed downloading uploaded logo '{logo_file_id}': {exc}")
            return None
    if logo_file_id:
        try:
            return await storage_service.download_file(logo_file_id)
        except Exception as exc:
            logger.warning(f"Failed downloading uploaded logo '{logo_file_id}': {exc}")
    if logo_url:
        return await download_logo_bytes(logo_url)  # IP-pinned SSRF-safe downloader
    return None


async def render_banner_node(state: ConversationalJobState) -> dict[str, Any]:
    raw_details = state.get("job_details") or {}
    try:
        validated = JobDetails.model_validate(raw_details)
    except ValidationError as exc:
        msg = f"Cannot render banner yet — missing or invalid job details: {exc.errors()[0]['loc'][0]}."
        return {
            "current_phase": PhaseEnum.QUESTIONING.value,
            "preview_panel_mode": "none",
            "bot_message": msg,
            "options": ["Share role details"],
            "messages": [AIMessage(content=msg)],
        }

    brand = state.get("brand_details") or {}
    banner_cfg = state.get("banner_input") or {}
    palette = brand.get("palette") or {}

    use_random_color = bool(banner_cfg.get("use_random_color"))
    brand_color = None if use_random_color else banner_cfg.get("brand_color_hex")
    if (
        not brand_color
        and not use_random_color
        and state.get("branding_mode") != BrandingChoiceEnum.SKIP.value
    ):
        brand_color = palette.get("primary_color")
    font_family = banner_cfg.get("font_family")
    force_new_scene = bool(banner_cfg.get("regenerate_scene")) or bool(state.get("needs_new_scene"))

    logo_bytes = await _resolve_logo_bytes(state)

    cached_scene_bytes: bytes | None = None
    old_raw_scene_id = state.get("raw_scene_file_id")
    if old_raw_scene_id and not force_new_scene:
        try:
            cached_scene_bytes = await storage_service.download_file(old_raw_scene_id)
        except Exception as exc:
            logger.warning(f"Failed reading cached raw scene '{old_raw_scene_id}': {exc}")

    try:
        (banner_res, banner_file), social_pair = await banner_service.generate_job_assets(
            job_title=validated.title,
            company_name=validated.company_name,
            location=validated.location,
            department=validated.department,
            work_arrangement=validated.work_arrangement.value,
            salary=validated.salary_range,
            skills=validated.required_skills,
            brand_color=brand_color,
            font_family=font_family,
            logo_bytes=logo_bytes,
            include_social=True,
            cached_scene_bytes=cached_scene_bytes,
            cached_scene_prompt=state.get("social_scene_prompt") or "",
        )
    except Exception as exc:
        logger.error(f"Banner rendering/upload failed: {exc}")
        msg = "Could not render the banner right now. Try again, change style, or continue to export."
        return {
            "current_phase": PhaseEnum.BANNER.value,
            "preview_panel_mode": "banner" if state.get("banner_url") else "none",
            "bot_message": msg,
            "options": ["Change style", "Approve banner", "Edit job details"],
            "messages": [AIMessage(content=msg)],
        }

    old_banner_id = state.get("banner_file_id")
    old_social_id = state.get("social_file_id")
    new_raw_scene_id = old_raw_scene_id if cached_scene_bytes is not None else None
    new_social_url: str | None = None
    new_social_id: str | None = None
    new_scene_prompt = state.get("social_scene_prompt")

    if social_pair is not None:
        social_res, social_file = social_pair
        new_social_url = social_file.view_url
        new_social_id = social_file.file_id
        new_scene_prompt = social_res.scene_prompt
        if cached_scene_bytes is None and social_res.raw_scene_bytes:
            try:
                stored_scene = await storage_service.upload_file(
                    "raw_scene.png", social_res.raw_scene_bytes, category="social"
                )
                new_raw_scene_id = stored_scene.file_id
            except Exception as exc:
                logger.warning(f"Failed caching raw scene image (style tweaks will regenerate): {exc}")
                new_raw_scene_id = None

    # Delete replaced draft assets AFTER new uploads succeed (protects 2 GB free Appwrite bucket).
    if old_banner_id and old_banner_id != banner_file.file_id:
        await _delete_storage_file_quietly(old_banner_id)
    if old_social_id and old_social_id != new_social_id:
        await _delete_storage_file_quietly(old_social_id)
    if old_raw_scene_id and old_raw_scene_id != new_raw_scene_id:
        await _delete_storage_file_quietly(old_raw_scene_id)

    font_notice = banner_res.font_notice
    color_notice = banner_res.color_notice
    msg = "Review both images on the right. Approve to finish or adjust the style."
    return {
        "current_phase": PhaseEnum.BANNER.value,
        "preview_panel_mode": "banner",
        "banner_url": banner_file.view_url,
        "banner_file_id": banner_file.file_id,
        "social_image_url": new_social_url,
        "social_file_id": new_social_id,
        "raw_scene_file_id": new_raw_scene_id,
        "social_scene_prompt": new_scene_prompt,
        "font_notice": font_notice,
        "color_notice": color_notice,
        "banner_input": {
            **(banner_cfg or {}),
            "brand_color_hex": banner_res.primary_color,
            "font_family": banner_res.font_family,
            "use_random_color": False,
            "regenerate_scene": False,
        },
        "is_banner_stale": False,
        "needs_new_scene": False,
        "bot_message": msg,
        "options": ["Approve banner", "Change style", "New photo", "Edit job details"],
        "messages": [AIMessage(content=msg)],
    }


def banner_review_node(state: ConversationalJobState) -> Command:
    """Pure interrupt() gate after Asset A + B render. Never auto-approves."""
    decision = interrupt(
        {
            "checkpoint": "banner_preview",
            "message": state.get("bot_message") or "Review both images on the right. Approve to finish or adjust the style.",
            "options": ["Approve banner", "Change style", "New photo", "Edit job details"],
        }
    )

    if not isinstance(decision, dict):
        return Command(
            goto="banner_review_node",
            update={"bot_message": "Action not recognized. Choose Approve banner, Change style, New photo, or Edit job details."},
        )
    action = decision.get("action")
    if action == "approve":
        return Command(goto="export_node")
    if action == "chat":
        text = (decision.get("message") or "").strip()
        if not text:
            return Command(
                goto="banner_review_node",
                update={"bot_message": "Tell me what you want to change (color, font, URL, or logo)."},
            )
        return Command(
            goto="banner_agent_node",
            update={
                "current_phase": PhaseEnum.BANNER.value,
                "preview_panel_mode": "none",
                "messages": [HumanMessage(content=text)],
            },
        )
    if action == "tweak_style":
        prev = state.get("banner_input") or {}
        if "brand_color_hex" in decision:
            next_color = decision["brand_color_hex"]
            use_random = next_color is None
        else:
            next_color = prev.get("brand_color_hex")
            use_random = bool(decision.get("use_random_color", False))
            if use_random:
                next_color = None
        next_font = decision["font_family"] if "font_family" in decision else prev.get("font_family")
        next_logo_source = decision["logo_source"] if "logo_source" in decision else prev.get("logo_source")

        merged = {
            **prev,
            "brand_color_hex": next_color,
            "font_family": next_font,
            "logo_source": next_logo_source,
            "use_random_color": use_random,
            "regenerate_scene": False,
        }
        try:
            validated_cfg = BannerToolInput.model_validate(merged).model_dump(mode="json")
        except ValidationError as exc:
            return Command(
                goto="banner_review_node",
                update={"bot_message": f"Invalid style option ({exc.errors()[0]['msg']}). Use a valid #RRGGBB hex color."},
            )
        review_update: dict[str, Any] = {"banner_input": validated_cfg}
        if "logo_source" in decision and validated_cfg["logo_source"] is not None:
            logo_err = _validate_logo_source_switch(state.get("brand_details") or {}, validated_cfg["logo_source"])
            if logo_err:
                return Command(goto="banner_review_node", update={"bot_message": logo_err})
            review_update["brand_details"] = {"logo_source": validated_cfg["logo_source"]}
        return Command(goto="render_banner_node", update=review_update)
    if action == "regenerate_scene":
        merged = {**(state.get("banner_input") or {}), "regenerate_scene": True}
        return Command(goto="render_banner_node", update={"banner_input": merged})
    if action == "edit_job_details":
        instruction = (decision.get("instruction") or "").strip()
        if not instruction:
            return Command(
                goto="jd_review_node",
                update={"current_phase": PhaseEnum.PREVIEW.value, "preview_panel_mode": "jd"},
            )
        return Command(
            goto="diff_node",
            update={"pending_edit_instruction": instruction, "preview_panel_mode": "jd"},
        )
    if action == "back_to_jd":
        return Command(
            goto="jd_review_node",
            update={"current_phase": PhaseEnum.PREVIEW.value, "preview_panel_mode": "jd"},
        )

    return Command(
        goto="banner_review_node",
        update={"bot_message": "Action not recognized. Choose Approve banner, Change style, New photo, or Edit job details."},
    )


def export_node(state: ConversationalJobState) -> dict[str, Any]:
    bundle = state.get("active_bundle") or {}
    details = bundle.get("job_details") or state.get("job_details") or {}
    try:
        validated = JobDetails.model_validate(details)
    except ValidationError as exc:
        raise ValueError(f"Cannot export job without valid job_details ({exc.errors()[0]['loc'][0]})") from exc

    draft = bundle.get("draft_jd") or {}
    brand = state.get("brand_details") or {}

    job_adapter = SimpleNamespace(
        title=validated.title,
        company_name=validated.company_name,
        location=validated.location,
        work_arrangement=validated.work_arrangement.value,
        employment_type=validated.employment_type.value,
        job_description_html=draft.get("content_html") or "",
        job_description_md=draft.get("content_markdown") or "",
        job_details_json=validated.model_dump(mode="json"),
        created_at=None,  # shortcut: uses today until Phase 5 passes JobRecord.created_at
    )
    banner_adapter = (
        SimpleNamespace(
            banner_url=state.get("banner_url"),
            social_image_url=state.get("social_image_url"),
        )
        if state.get("banner_url") or state.get("social_image_url")
        else None
    )
    exported = export_service.build_export_bundle(
        job=job_adapter,
        banner=banner_adapter,
        job_url=None,  # Do not emit company homepage as the job posting URL in JSON-LD
        company_logo_url=brand.get("logo_url"),
    )
    return {"export_bundle": exported.model_dump(mode="json")}


async def persist_node(state: ConversationalJobState, config: RunnableConfig) -> dict[str, Any]:
    """
    Atomic, idempotent, tenant-enforced upsert of JobRecord + JobBanner + Conversation.
    Never reports COMPLETED when DB session is missing, commit fails, or tenant conflicts.
    """
    company_str, user_str = _assert_tenant_scope(state, config)
    configurable = (config or {}).get("configurable") or {}
    db: AsyncSession | None = configurable.get("db")
    if db is None:
        raise RuntimeError("Database session is required in config['configurable']['db'] to persist job records")

    conv_id = UUID(str(state["conversation_id"]))
    company_id = UUID(company_str)
    user_id = UUID(user_str)

    bundle = state.get("active_bundle") or {}
    raw_details = bundle.get("job_details") or state.get("job_details") or {}
    validated_details = JobDetails.model_validate(raw_details).model_dump(mode="json")
    draft = bundle.get("draft_jd") or {}
    content_html = (draft.get("content_html") or "").strip()
    content_markdown = (draft.get("content_markdown") or "").strip()
    if not content_html or not content_markdown:
        raise ValueError("Cannot persist job record without non-empty JD HTML and Markdown")

    selected = state.get("selected_format") or JDFormatEnum.MODERN_TECH
    selected_val = selected.value if isinstance(selected, JDFormatEnum) else str(selected)

    job_values = {
        "conversation_id": conv_id,
        "company_id": company_id,
        "created_by": user_id,
        "title": validated_details["title"],
        "department": validated_details.get("department"),
        "company_name": validated_details["company_name"],
        "location": validated_details["location"],
        "work_arrangement": validated_details["work_arrangement"],
        "employment_type": validated_details["employment_type"],
        "seniority_level": validated_details["seniority_level"],
        "salary_range": validated_details.get("salary_range"),
        "selected_format": selected_val,
        "job_description_html": content_html,
        "job_description_md": content_markdown,
        "job_details_json": validated_details,
        "knockout_criteria_json": bundle.get("knockout_criteria"),
        "tags_json": bundle.get("tags"),
        "status": "CONFIRMED",
    }
    job_update = {k: v for k, v in job_values.items() if k not in {"conversation_id", "company_id", "created_by"}}

    async def _run_upserts() -> str:
        # Enforce tenant ownership inside SQL conflict clause so another company's row can never be updated.
        job_stmt = (
            pg_insert(JobRecord)
            .values(**job_values)
            .on_conflict_do_update(
                index_elements=["conversation_id"],
                set_=job_update,
                where=(JobRecord.company_id == company_id),
            )
            .returning(JobRecord.id)
        )
        job_id = (await db.execute(job_stmt)).scalar_one_or_none()
        if job_id is None:
            raise PermissionError("Cross-tenant conflict blocked while persisting job record")

        if state.get("banner_url") and state.get("banner_file_id"):
            banner_values = {
                "job_id": job_id,
                "banner_url": state["banner_url"],
                "local_path": state["banner_file_id"],
                "social_image_url": state.get("social_image_url"),
                "social_file_id": state.get("social_file_id"),
                "social_scene_prompt": state.get("social_scene_prompt"),
                "primary_brand_color": (state.get("banner_input") or {}).get("brand_color_hex") or "#2563EB",
                "font_family": ((state.get("banner_input") or {}).get("font_family") or "Default")[:50],
            }
            banner_update = {k: v for k, v in banner_values.items() if k != "job_id"}
            banner_stmt = (
                pg_insert(JobBanner)
                .values(**banner_values)
                .on_conflict_do_update(index_elements=["job_id"], set_=banner_update)
            )
            await db.execute(banner_stmt)

        conv_result = await db.execute(
            update(Conversation)
            .where(
                Conversation.id == conv_id,
                Conversation.company_id == company_id,
                Conversation.user_id == user_id,
            )
            .values(current_phase=PhaseEnum.COMPLETED.value)
        )
        if getattr(conv_result, "rowcount", 0) != 1:
            raise PermissionError("Conversation not found or tenant mismatch during persist")
        return str(job_id)

    # Single clear transaction ownership: reuse caller's active transaction when present; otherwise own begin/commit.
    owns_transaction = not db.in_transaction()
    if owns_transaction:
        async with db.begin():
            job_id_str = await _run_upserts()
    else:
        job_id_str = await _run_upserts()
        await db.flush()

    raw_scene_file_id = state.get("raw_scene_file_id")
    if owns_transaction:
        # Safe: async with db.begin() above has already committed to PostgreSQL.
        await _delete_storage_file_quietly(raw_scene_file_id)
        remaining_raw_scene_id = None
    else:
        # Caller owns commit/rollback; keep pointer so rollback never loses the cached scene.
        remaining_raw_scene_id = raw_scene_file_id

    msg = "Job description and banners are saved. Use the export links below to publish."
    return {
        "current_phase": PhaseEnum.COMPLETED.value,
        "preview_panel_mode": "none",
        "raw_scene_file_id": remaining_raw_scene_id,
        "job_id": job_id_str,
        "bot_message": msg,
        "options": [],
        "messages": [AIMessage(content=msg)],
    }
