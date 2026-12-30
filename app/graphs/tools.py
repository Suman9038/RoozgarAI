import json
from types import SimpleNamespace
from typing import Annotated, Any, Literal
from uuid import UUID

from langchain_core.messages import ToolMessage
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import InjectedToolCallId, tool
from langgraph.prebuilt import InjectedState, ToolNode
from langgraph.types import Command
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.llm import get_fast_llm, get_llm
from app.core.logger import logger
from app.core.storage import storage_service
from app.graphs.prompts import DIFF_EDIT_PROMPT, SYNTHESIS_PROMPT
from app.models.conversation import Conversation
from app.models.job_banner import JobBanner
from app.models.job_record import JobRecord
from app.schemas.banner_schemas import BannerToolInput
from app.schemas.chat_schemas import DiffItem, DiffPreview
from app.schemas.enums import (
    BrandingChoiceEnum,
    EmploymentTypeEnum,
    JDFormatEnum,
    JobStatusEnum,
    PhaseEnum,
    SeniorityLevelEnum,
    WorkArrangementEnum,
)
from app.schemas.job_schemas import CompleteJobBundle, JobDetails
from app.services.banner_service import banner_service
from app.services.export_service import export_service
from app.services.scraper_service import download_logo_bytes, scrape_company_branding

MAX_SCRAPE_ATTEMPTS = 2
EXACT_KNOCKOUT_COUNT = 5
CORE_JOB_FIELDS = ("title", "company_name", "location", "seniority_level")
RECOMMENDED_JOB_FIELDS = (
    "experience_years",
    "required_skills",
    "education",
    "salary_range",
    "soft_skills",
    "company_culture",
    "work_hour_flexibility",
    "benefits_perks",
)
_SCENE_SENSITIVE_FIELDS = {"title", "department", "location"}
_REQUIRED_FORMAT_KEYS = {fmt.value for fmt in JDFormatEnum}


class JobDetailsPatchInput(BaseModel):
    title: str | None = Field(default=None, max_length=255)
    department: str | None = Field(default=None, max_length=100)
    company_name: str | None = Field(default=None, max_length=255)
    location: str | None = Field(default=None, max_length=150)
    work_arrangement: WorkArrangementEnum | None = None
    employment_type: EmploymentTypeEnum | None = None
    seniority_level: SeniorityLevelEnum | None = None
    experience_years: str | None = Field(default=None, max_length=100)
    required_skills: list[str] | None = None
    soft_skills: list[str] | None = None
    education: str | None = Field(default=None, max_length=200)
    work_hour_flexibility: str | None = Field(default=None, max_length=200)
    salary_range: str | None = Field(default=None, max_length=100)
    min_salary: float | None = Field(default=None, ge=0)
    max_salary: float | None = Field(default=None, ge=0)
    currency: str | None = Field(default=None, max_length=10)
    key_responsibilities: list[str] | None = None
    benefits_perks: list[str] | None = None
    company_culture: str | None = Field(default=None, max_length=1000)
    clear_fields: list[str] = Field(
        default_factory=list,
        description="Optional field names to delete/reset explicitly (e.g. ['department', 'salary_range']).",
    )


class GenerateJDInput(BaseModel):
    selected_format: JDFormatEnum = Field(
        default=JDFormatEnum.MODERN_TECH,
        description="Initial active format shown on the right Canvas.",
    )


class SelectFormatInput(BaseModel):
    selected_format: JDFormatEnum = Field(
        ...,
        description="Target JD format: MODERN_TECH (1), CORPORATE_FORMAL (2), or STARTUP_STORY (3).",
    )


class EditJDInput(BaseModel):
    instruction: str = Field(
        ...,
        min_length=3,
        description="Concrete edit request from the recruiter (e.g. 'Update salary to 3-4 LPA and add Docker skill').",
    )


class ScrapeBrandingInput(BaseModel):
    website_url: str = Field(
        ...,
        min_length=4,
        description="Public company website URL (e.g. https://acme.com) to extract logo, name, and colors.",
    )


class SaveJobInput(BaseModel):
    as_draft: bool = Field(
        default=False,
        description="True when recruiter asks to save as a draft to finish later (keeps raw scene & active phase); False to confirm & publish.",
    )


class DiffEditResult(BaseModel):
    updated_fields: dict[str, Any] = Field(default_factory=dict)
    content_html: str = Field(..., min_length=1)
    content_markdown: str = Field(..., min_length=1)
    summary: str = Field(..., min_length=1)
    word_count: int = Field(default=0, ge=0)
    changes: list[DiffItem] = Field(default_factory=list)
    diff_summary: str = ""


def assert_tenant_scope(state: dict[str, Any], config: RunnableConfig | None) -> tuple[str, str]:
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


def compute_missing_fields(details: dict[str, Any]) -> tuple[list[str], list[str]]:
    """Return (missing_core_fields, missing_recommended_fields)."""
    missing_core = [f for f in CORE_JOB_FIELDS if not details.get(f)]
    missing_rec: list[str] = []
    for f in RECOMMENDED_JOB_FIELDS:
        val = details.get(f)
        if not val or (isinstance(val, str) and (not val.strip() or val.strip().lower() == "not disclosed")):
            missing_rec.append(f)
    return missing_core, missing_rec


def build_brand_replacement_patch(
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


def validate_logo_source_switch(brand: dict[str, Any], target_source: str | None) -> str | None:
    """Return a user-facing error if switching to a logo source that is not available."""
    if target_source == "scrape" and not brand.get("logo_url"):
        return "No scraped website logo is available yet. Share a company URL or keep your uploaded logo."
    if target_source == "upload" and not brand.get("logo_file_id"):
        return "No uploaded logo is available yet. Attach a logo or keep the scraped website logo."
    return None


async def resolve_logo_bytes(state: dict[str, Any]) -> bytes | None:
    if state.get("branding_mode") == BrandingChoiceEnum.SKIP.value:
        return None
    brand = state.get("brand_details") or {}
    logo_source = brand.get("logo_source")
    logo_url = brand.get("logo_url")
    logo_file_id = brand.get("logo_file_id")

    if logo_source == "scrape":
        return await download_logo_bytes(logo_url) if logo_url else None
    if logo_file_id:
        try:
            return await storage_service.download_file(logo_file_id)
        except Exception as exc:
            logger.warning(f"Failed downloading uploaded logo '{logo_file_id}': {exc}")
            return None
    if logo_source != "upload" and logo_url:
        return await download_logo_bytes(logo_url)
    return None


async def _delete_storage_file_quietly(file_id: str | None) -> None:
    if not file_id:
        return
    try:
        await storage_service.delete_file(file_id)
    except Exception as exc:
        logger.warning(f"Failed deleting superseded Appwrite file '{file_id}': {exc}")


def _tool_reply(
    tool_call_id: str,
    name: str,
    payload: dict[str, Any],
    **state_updates: Any,
) -> Command:
    msg = ToolMessage(
        content=json.dumps(payload, ensure_ascii=False),
        name=name,
        tool_call_id=tool_call_id,
    )
    return Command(update={**state_updates, "messages": [msg]})


def _build_export_payload(state: dict[str, Any]) -> dict[str, Any]:
    bundle = state.get("active_bundle") or {}
    # Prefer live state["job_details"] over bundle snapshot so recent edits always win.
    details = {**(bundle.get("job_details") or {}), **(state.get("job_details") or {})}
    validated = JobDetails.model_validate(details)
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
        job_url=None,  # Never emit company homepage as job posting URL in JSON-LD
        company_logo_url=brand.get("logo_url"),
    )
    return exported.model_dump(mode="json")


@tool("update_job_details", args_schema=JobDetailsPatchInput)
def update_job_details_tool(
    tool_call_id: Annotated[str, InjectedToolCallId],
    state: Annotated[dict[str, Any], InjectedState],
    clear_fields: list[str] | None = None,
    **kwargs: Any,
) -> Command:
    """Save or update extracted role details (partial merge; use clear_fields to remove optional values)."""
    patch: dict[str, Any] = {}
    for key, val in kwargs.items():
        if val is None:
            continue
        if isinstance(val, str):
            stripped = val.strip()
            if not stripped:
                continue
            patch[key] = stripped
        elif isinstance(val, list):
            cleaned = [str(item).strip() for item in val if str(item).strip()]
            if cleaned:
                patch[key] = cleaned
        elif hasattr(val, "value"):
            patch[key] = val.value
        else:
            patch[key] = val

    clearable = set(RECOMMENDED_JOB_FIELDS) | {"department", "key_responsibilities", "min_salary", "max_salary"}
    for field in clear_fields or []:
        if field in clearable:
            patch[field] = None
        if field == "salary_range":
            if "min_salary" not in patch:
                patch["min_salary"] = None
            if "max_salary" not in patch:
                patch["max_salary"] = None

    merged = dict(state.get("job_details") or {})
    for k, v in patch.items():
        if v is None:
            merged.pop(k, None)
        else:
            merged[k] = v

    min_sal, max_sal = merged.get("min_salary"), merged.get("max_salary")
    if min_sal is not None and max_sal is not None and float(min_sal) > float(max_sal):
        return _tool_reply(
            tool_call_id,
            "update_job_details",
            {"ok": False, "error": "min_salary cannot be greater than max_salary."},
        )

    missing_core, missing_rec = compute_missing_fields(merged)
    return _tool_reply(
        tool_call_id,
        "update_job_details",
        {
            "ok": True,
            "updated_keys": sorted(patch.keys()),
            "missing_core_fields": missing_core,
            "missing_recommended_fields": missing_rec,
        },
        job_details=patch,
        current_phase=PhaseEnum.QUESTIONING.value if not state.get("active_bundle") else state.get("current_phase", PhaseEnum.PREVIEW.value),
    )


@tool("generate_jd_bundle", args_schema=GenerateJDInput)
async def generate_jd_bundle_tool(
    tool_call_id: Annotated[str, InjectedToolCallId],
    state: Annotated[dict[str, Any], InjectedState],
    selected_format: JDFormatEnum = JDFormatEnum.MODERN_TECH,
) -> Command:
    """Generate rich 3-format JD + EXACTLY 5 knockout questions + tags on the right JD Canvas."""
    raw_details = state.get("job_details") or {}
    missing_core, _ = compute_missing_fields(raw_details)
    if missing_core:
        return _tool_reply(
            tool_call_id,
            "generate_jd_bundle",
            {"ok": False, "error": f"Missing required core fields: {missing_core}"},
        )
    try:
        validated_details = JobDetails.model_validate(raw_details).model_dump(mode="json")
    except ValidationError as exc:
        return _tool_reply(
            tool_call_id,
            "generate_jd_bundle",
            {"ok": False, "error": f"Invalid job_details: {exc.errors()[0]['msg']}"},
        )

    selected_key = selected_format.value if isinstance(selected_format, JDFormatEnum) else str(selected_format)
    structured_llm = get_llm().with_structured_output(CompleteJobBundle)
    retry_note = ""
    last_err = ""
    bundle: CompleteJobBundle | None = None

    for attempt in range(2):
        prompt = SYNTHESIS_PROMPT.format(
            selected_format=selected_key,
            job_details=json.dumps(validated_details, ensure_ascii=False),
            retry_note=retry_note,
        )
        try:
            candidate = await structured_llm.ainvoke(prompt)
            if not _REQUIRED_FORMAT_KEYS.issubset(candidate.available_formats.keys()):
                missing = sorted(_REQUIRED_FORMAT_KEYS - set(candidate.available_formats.keys()))
                raise ValueError(f"available_formats missing required keys: {missing}")
            q_count = len(candidate.knockout_criteria.screening_questions)
            if q_count != EXACT_KNOCKOUT_COUNT:
                raise ValueError(
                    f"screening_questions must contain EXACTLY {EXACT_KNOCKOUT_COUNT} items (got {q_count})"
                )
            bundle = candidate
            break
        except (ValidationError, ValueError) as exc:
            last_err = str(exc)[:300]
            retry_note = f"\nPrevious output failed validation (fix this): {last_err}"
            logger.warning(f"Canvas JD synthesis validation attempt {attempt + 1} failed: {exc}")
        except Exception as exc:
            last_err = f"{type(exc).__name__}: {str(exc)[:250]}"
            logger.warning(f"Canvas JD synthesis provider error (no retry): {last_err}")
            break

    if bundle is None:
        return _tool_reply(
            tool_call_id,
            "generate_jd_bundle",
            {"ok": False, "error": f"Could not generate valid 3-format JD bundle: {last_err}"},
        )

    banner_exists = bool(state.get("banner_url"))
    return _tool_reply(
        tool_call_id,
        "generate_jd_bundle",
        {
            "ok": True,
            "selected_format": bundle.draft_jd.format_style.value,
            "available_formats": list(bundle.available_formats.keys()),
            "knockout_count": len(bundle.knockout_criteria.screening_questions),
            "summary": bundle.draft_jd.summary,
        },
        current_phase=PhaseEnum.PREVIEW.value,
        active_tab="jd",
        selected_format=bundle.draft_jd.format_style.value,
        active_bundle=bundle.model_dump(mode="json"),
        diff_preview=None,
        export_bundle=None,
        has_unsaved_format_edit=False,
        is_banner_stale=True if banner_exists else False,
        needs_new_scene=True if banner_exists else False,
    )


@tool("select_jd_format", args_schema=SelectFormatInput)
def select_jd_format_tool(
    tool_call_id: Annotated[str, InjectedToolCallId],
    state: Annotated[dict[str, Any], InjectedState],
    selected_format: JDFormatEnum,
) -> Command:
    """Switch the active JD format on Canvas (0 extra synthesis calls)."""
    bundle = state.get("active_bundle")
    if not bundle:
        return _tool_reply(
            tool_call_id,
            "select_jd_format",
            {"ok": False, "error": "No JD generated yet. Collect core details and call generate_jd_bundle first."},
        )
    fmt_key = selected_format.value if isinstance(selected_format, JDFormatEnum) else str(selected_format)
    formats_map = bundle.get("available_formats") or {}
    if fmt_key not in formats_map:
        return _tool_reply(
            tool_call_id,
            "select_jd_format",
            {"ok": False, "error": f"Format '{fmt_key}' unavailable. Choose from {list(formats_map.keys())}."},
        )
    note = (
        "Switched format. Previous text edits applied to the earlier draft."
        if state.get("has_unsaved_format_edit")
        else None
    )
    return _tool_reply(
        tool_call_id,
        "select_jd_format",
        {"ok": True, "selected_format": fmt_key, "summary": formats_map[fmt_key].get("summary"), "note": note},
        selected_format=fmt_key,
        active_bundle={**bundle, "draft_jd": formats_map[fmt_key]},
        export_bundle=None,
        active_tab="jd",
    )


@tool("edit_jd_draft", args_schema=EditJDInput)
async def edit_jd_draft_tool(
    tool_call_id: Annotated[str, InjectedToolCallId],
    state: Annotated[dict[str, Any], InjectedState],
    instruction: str,
) -> Command:
    """Apply a concrete edit instruction to the active JD draft and update diff preview."""
    bundle = dict(state.get("active_bundle") or {})
    if not bundle:
        return _tool_reply(
            tool_call_id,
            "edit_jd_draft",
            {"ok": False, "error": "No active JD draft to edit. Generate a JD first."},
        )
    draft = dict(bundle.get("draft_jd") or {})
    details = dict(state.get("job_details") or {})
    selected_val = str(state.get("selected_format") or JDFormatEnum.MODERN_TECH.value)

    prompt = DIFF_EDIT_PROMPT.format(
        job_details=json.dumps(details, ensure_ascii=False),
        selected_format=selected_val,
        draft_jd=json.dumps(draft, ensure_ascii=False),
        edit_instruction=instruction.strip(),
    )
    try:
        edited = await get_fast_llm().with_structured_output(DiffEditResult).ainvoke(prompt)
    except Exception as exc:
        logger.warning(f"Canvas diff edit failed ({type(exc).__name__}: {exc})")
        return _tool_reply(
            tool_call_id,
            "edit_jd_draft",
            {"ok": False, "error": "Could not apply that edit right now. Ask the recruiter to rephrase."},
        )

    changed_detail_keys = set(edited.updated_fields.keys())
    candidate = {**details, **edited.updated_fields}
    for key in list(candidate.keys()):
        if key in edited.updated_fields and edited.updated_fields[key] is None:
            candidate.pop(key, None)
    try:
        validated_details = JobDetails.model_validate(candidate).model_dump(mode="json")
    except ValidationError as exc:
        return _tool_reply(
            tool_call_id,
            "edit_jd_draft",
            {"ok": False, "error": f"Invalid edit ({exc.errors()[0]['msg']}). Clarify with recruiter."},
        )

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
    return _tool_reply(
        tool_call_id,
        "edit_jd_draft",
        {
            "ok": True,
            "diff_summary": diff_preview["summary"],
            "changed_job_fields": sorted(changed_detail_keys),
            "banner_marked_stale": banner_exists,
        },
        job_details=details_patch,
        active_bundle=updated_bundle,
        diff_preview=diff_preview,
        export_bundle=None,
        has_unsaved_format_edit=True,
        is_banner_stale=True if banner_exists else False,
        needs_new_scene=needs_new_scene if banner_exists else False,
        active_tab="jd",
    )


@tool("scrape_company_branding", args_schema=ScrapeBrandingInput)
async def scrape_company_branding_tool(
    tool_call_id: Annotated[str, InjectedToolCallId],
    state: Annotated[dict[str, Any], InjectedState],
    website_url: str,
) -> Command:
    """Fetch company name, logo URL, brand hex colors, and font hints from a public website (max 2 attempts)."""
    attempts = int(state.get("tool_attempts") or 0)
    if attempts >= MAX_SCRAPE_ATTEMPTS:
        return _tool_reply(
            tool_call_id,
            "scrape_company_branding",
            {
                "ok": False,
                "error": f"Scrape attempt limit reached ({attempts}/{MAX_SCRAPE_ATTEMPTS}). Ask to attach a logo, share color/font, or use defaults.",
            },
        )

    brand = await scrape_company_branding(website_url)
    if not brand.is_scraped:
        # Never leak default BrandPalette hex codes as if they were scraped from the website.
        return _tool_reply(
            tool_call_id,
            "scrape_company_branding",
            {
                "ok": False,
                "attempts_used": attempts + 1,
                "has_logo_url": False,
                "error": "Website blocked scraping (or no branding metadata found). Ask the recruiter to upload a logo, pick a brand color, or use random defaults.",
            },
            tool_attempts=attempts + 1,
        )

    scraped_dict = brand.model_dump(mode="json", exclude_none=True)
    existing_brand = dict(state.get("brand_details") or {})
    brand_patch = build_brand_replacement_patch(existing_brand, scraped_dict)
    kept_upload = bool(existing_brand.get("logo_file_id"))

    return _tool_reply(
        tool_call_id,
        "scrape_company_branding",
        {
            "ok": True,
            "attempts_used": attempts + 1,
            "company_name": scraped_dict.get("company_name"),
            "has_logo_url": bool(scraped_dict.get("logo_url")),
            "palette": scraped_dict.get("palette"),
            "fonts": scraped_dict.get("fonts"),
            "kept_uploaded_logo": kept_upload,
        },
        brand_details=brand_patch,
        tool_attempts=attempts + 1,
    )


@tool("render_job_banners", args_schema=BannerToolInput)
async def render_job_banners_tool(
    tool_call_id: Annotated[str, InjectedToolCallId],
    state: Annotated[dict[str, Any], InjectedState],
    branding_mode: BrandingChoiceEnum = BrandingChoiceEnum.SKIP,
    brand_color_hex: str | None = None,
    font_family: str | None = None,
    logo_source: Literal["upload", "scrape"] | None = None,
    use_random_color: bool = False,
    regenerate_scene: bool = False,
    scene_hint: str | None = None,
) -> Command:
    """Render Asset A (dashboard banner) & Asset B (social image) on the Banner Canvas. Call ONLY when requested."""
    raw_details = state.get("job_details") or {}
    try:
        validated = JobDetails.model_validate(raw_details)
    except ValidationError as exc:
        return _tool_reply(
            tool_call_id,
            "render_job_banners",
            {"ok": False, "error": f"Cannot render banner yet — missing/invalid: {exc.errors()[0]['loc'][0]}"},
        )

    try:
        cfg = BannerToolInput(
            branding_mode=branding_mode,
            brand_color_hex=brand_color_hex,
            font_family=font_family,
            logo_source=logo_source,
            use_random_color=use_random_color,
            regenerate_scene=regenerate_scene,
            scene_hint=scene_hint,
        )
    except ValidationError as exc:
        return _tool_reply(
            tool_call_id,
            "render_job_banners",
            {"ok": False, "error": f"Invalid banner config: {exc.errors()[0]['msg']}"},
        )

    existing_brand = dict(state.get("brand_details") or {})
    brand_update: dict[str, Any] | None = None
    effective_brand = existing_brand
    if cfg.branding_mode == BrandingChoiceEnum.SKIP:
        brand_update = None
        effective_brand = {}
    elif cfg.logo_source is not None:
        logo_err = validate_logo_source_switch(existing_brand, cfg.logo_source)
        if logo_err:
            return _tool_reply(tool_call_id, "render_job_banners", {"ok": False, "error": logo_err})
        brand_update = {"logo_source": cfg.logo_source}
        effective_brand = {**existing_brand, **brand_update}

    palette = effective_brand.get("palette") or {}
    effective_color = None if cfg.use_random_color else cfg.brand_color_hex
    if not effective_color and not cfg.use_random_color and cfg.branding_mode != BrandingChoiceEnum.SKIP:
        effective_color = palette.get("primary_color")

    render_state = {
        **state,
        "branding_mode": cfg.branding_mode.value,
        "brand_details": effective_brand,
    }
    logo_bytes = await resolve_logo_bytes(render_state)

    force_new_scene = cfg.regenerate_scene or bool(cfg.scene_hint) or bool(state.get("needs_new_scene"))
    old_raw_scene_id = state.get("raw_scene_file_id")
    cached_scene_bytes: bytes | None = None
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
            brand_color=effective_color,
            font_family=cfg.font_family,
            logo_bytes=logo_bytes,
            include_social=True,
            cached_scene_bytes=cached_scene_bytes,
            cached_scene_prompt=state.get("social_scene_prompt") or "",
            scene_hint=cfg.scene_hint,
        )
    except Exception as exc:
        logger.error(f"Banner rendering/upload failed: {exc}")
        return _tool_reply(
            tool_call_id,
            "render_job_banners",
            {"ok": False, "error": "Could not render banners right now. Ask recruiter to retry or adjust style."},
        )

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
                logger.warning(f"Failed caching raw scene image: {exc}")
                new_raw_scene_id = None

    if old_banner_id and old_banner_id != banner_file.file_id:
        await _delete_storage_file_quietly(old_banner_id)
    if old_social_id and old_social_id != new_social_id:
        await _delete_storage_file_quietly(old_social_id)
    if old_raw_scene_id and old_raw_scene_id != new_raw_scene_id:
        await _delete_storage_file_quietly(old_raw_scene_id)

    updates: dict[str, Any] = {
        "active_tab": "banner",
        "current_phase": PhaseEnum.BANNER.value,
        "branding_mode": cfg.branding_mode.value,
        "banner_url": banner_file.view_url,
        "banner_file_id": banner_file.file_id,
        "social_image_url": new_social_url,
        "social_file_id": new_social_id,
        "raw_scene_file_id": new_raw_scene_id,
        "social_scene_prompt": new_scene_prompt,
        "font_notice": banner_res.font_notice,
        "color_notice": banner_res.color_notice,
        "banner_input": {
            **cfg.model_dump(mode="json"),
            "brand_color_hex": banner_res.primary_color,
            "font_family": banner_res.font_family,
            "use_random_color": False,
            "regenerate_scene": False,
            "scene_hint": None,
        },
        "is_banner_stale": False,
        "needs_new_scene": False,
        "export_bundle": None,
    }
    if cfg.branding_mode == BrandingChoiceEnum.SKIP:
        # shortcut: dropped uploaded logo & partial Asset B failures cleaned by Phase 5/6 TTL job (avoids destructive delete mid-chat).
        updates["brand_details"] = None
    elif brand_update is not None:
        updates["brand_details"] = brand_update

    return _tool_reply(
        tool_call_id,
        "render_job_banners",
        {
            "ok": True,
            "banner_url": banner_file.view_url,
            "social_image_url": new_social_url,
            "primary_color": banner_res.primary_color,
            "font_family": banner_res.font_family,
            "font_notice": banner_res.font_notice,
            "color_notice": banner_res.color_notice,
            "reused_scene": cached_scene_bytes is not None,
        },
        **updates,
    )


@tool("build_export_pack")
def build_export_pack_tool(
    tool_call_id: Annotated[str, InjectedToolCallId],
    state: Annotated[dict[str, Any], InjectedState],
) -> Command:
    """Build Google Jobs JSON-LD and 1-click WhatsApp/X share links on the Export Canvas."""
    if not state.get("active_bundle"):
        return _tool_reply(
            tool_call_id,
            "build_export_pack",
            {"ok": False, "error": "Generate a JD before exporting."},
        )
    try:
        exported = _build_export_payload(state)
    except ValidationError as exc:
        return _tool_reply(
            tool_call_id,
            "build_export_pack",
            {"ok": False, "error": f"Cannot export invalid job details: {exc.errors()[0]['loc'][0]}"},
        )
    return _tool_reply(
        tool_call_id,
        "build_export_pack",
        {
            "ok": True,
            "share_channels": sorted((exported.get("share_links") or {}).keys()),
            "has_banner": bool(exported.get("banner_url")),
            "has_social_image": bool(exported.get("social_image_url")),
        },
        export_bundle=exported,
        active_tab="export",
    )


@tool("save_and_publish_job", args_schema=SaveJobInput)
async def save_and_publish_job_tool(
    tool_call_id: Annotated[str, InjectedToolCallId],
    state: Annotated[dict[str, Any], InjectedState],
    config: RunnableConfig,
    as_draft: bool = False,
) -> Command:
    """Persist JobRecord + JobBanner atomically (as DRAFT to resume later, or CONFIRMED to publish)."""
    company_str, user_str = assert_tenant_scope(state, config)
    db: AsyncSession | None = ((config or {}).get("configurable") or {}).get("db")
    if db is None:
        return _tool_reply(
            tool_call_id,
            "save_and_publish_job",
            {"ok": False, "error": "Database session is unavailable (cannot persist right now)."},
        )

    bundle = state.get("active_bundle") or {}
    draft = bundle.get("draft_jd") or {}
    content_html = (draft.get("content_html") or "").strip()
    content_markdown = (draft.get("content_markdown") or "").strip()
    if not content_html or not content_markdown:
        if as_draft:
            return _tool_reply(
                tool_call_id,
                "save_and_publish_job",
                {
                    "ok": True,
                    "saved": False,
                    "auto_saved_in_chat": True,
                    "note": "No JD generated yet; progress is already auto-saved in this conversation so you can resume anytime.",
                },
            )
        return _tool_reply(
            tool_call_id,
            "save_and_publish_job",
            {"ok": False, "error": "Cannot save without non-empty JD HTML and Markdown."},
        )

    if as_draft and state.get("current_phase") == PhaseEnum.COMPLETED.value:
        return _tool_reply(
            tool_call_id,
            "save_and_publish_job",
            {"ok": False, "error": "This job is already published. Ask explicitly to confirm reverting it to draft."},
        )

    raw_details = {**(bundle.get("job_details") or {}), **(state.get("job_details") or {})}
    try:
        validated_details = JobDetails.model_validate(raw_details).model_dump(mode="json")
    except ValidationError as exc:
        return _tool_reply(
            tool_call_id,
            "save_and_publish_job",
            {"ok": False, "error": f"Invalid job details: {exc.errors()[0]['loc'][0]}"},
        )

    try:
        conv_id = UUID(str(state["conversation_id"]))
    except (KeyError, ValueError, TypeError):
        return _tool_reply(
            tool_call_id,
            "save_and_publish_job",
            {"ok": False, "error": "Invalid or missing conversation ID."},
        )

    # Always build fresh export payload on publish so post-export edits/renders are never stale.
    exported = None if as_draft else _build_export_payload(state)
    company_id = UUID(company_str)
    user_id = UUID(user_str)
    selected_val = str(state.get("selected_format") or JDFormatEnum.MODERN_TECH.value)
    target_status = JobStatusEnum.DRAFT.value if as_draft else JobStatusEnum.CONFIRMED.value
    target_phase = (
        state.get("current_phase") or PhaseEnum.PREVIEW.value
        if as_draft
        else PhaseEnum.COMPLETED.value
    )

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
        "status": target_status,
    }
    job_update = {k: v for k, v in job_values.items() if k not in {"conversation_id", "company_id", "created_by"}}

    async def _run_upserts() -> str:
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
            .values(current_phase=target_phase)
        )
        if getattr(conv_result, "rowcount", 0) != 1:
            raise PermissionError("Conversation not found or tenant mismatch during persist")
        return str(job_id)

    # C1-safe transaction ownership: delete temp raw scene ONLY after final owned commit (never for drafts).
    owns_transaction = not db.in_transaction()
    if owns_transaction:
        async with db.begin():
            job_id_str = await _run_upserts()
    else:
        job_id_str = await _run_upserts()
        await db.flush()

    raw_scene_file_id = state.get("raw_scene_file_id")
    if owns_transaction and not as_draft:
        await _delete_storage_file_quietly(raw_scene_file_id)
        remaining_raw_scene_id = None
    else:
        remaining_raw_scene_id = raw_scene_file_id

    extra_updates: dict[str, Any] = {
        "job_id": job_id_str,
        "current_phase": target_phase,
        "raw_scene_file_id": remaining_raw_scene_id,
    }
    if not as_draft:
        extra_updates["export_bundle"] = exported
        extra_updates["active_tab"] = "export"

    return _tool_reply(
        tool_call_id,
        "save_and_publish_job",
        {"ok": True, "job_id": job_id_str, "saved": True, "status": target_status},
        **extra_updates,
    )


CANVAS_TOOLS = [
    update_job_details_tool,
    generate_jd_bundle_tool,
    select_jd_format_tool,
    edit_jd_draft_tool,
    scrape_company_branding_tool,
    render_job_banners_tool,
    build_export_pack_tool,
    save_and_publish_job_tool,
]
canvas_tool_node = ToolNode(CANVAS_TOOLS)
