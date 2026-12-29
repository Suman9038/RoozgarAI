# Phase 4 Blueprint: LangGraph Conversational Engine, Scrapling Tool & Human-in-the-Loop

**Project**: Roozgar AI — Job Description Generator Using AI  
**Target Files (After Review)**: `app/graphs/state.py`, `app/graphs/tools.py`, `app/graphs/nodes.py`, `app/graphs/workflow.py`  
**Skills Applied**: `ponytail-review`, `langgraph`, `langchain-architecture`, `brand-guidelines`, `senior-architect`, `brainstorming`  
**Related Docs**: [backend-production-implementation-plan.md](file:///c:/CODER%20KA%20ADDA/Job%20Description%20Generator%20Using%20AI/docs/backend-production-implementation-plan.md) | [phase-3-4-scraper-tool-guide.md](file:///c:/CODER%20KA%20ADDA/Job%20Description%20Generator%20Using%20AI/docs/phase-3-4-scraper-tool-guide.md) | [banner-service-hinglish-guide.md](file:///c:/CODER%20KA%20ADDA/Job%20Description%20Generator%20Using%20AI/docs/banner-service-hinglish-guide.md)

> **Status**: **Implemented & Tested (`28/28` unit tests passing with `LANGGRAPH_STRICT_MSGPACK=true` & `-W error::DeprecationWarning`)**. Saare implemented files ka complete Hinglish explanation aur `/ponytail-review` report niche **Section 11** me hai.

---

## 0. Review Findings (`ponytail-review` Audit)

### What This Blueprint Does
This document designs a single LangGraph workflow that takes a recruiter from greeting and job-detail extraction to JD review, branding/banner generation, and final SEO export. It uses PostgreSQL checkpoints (`AsyncPostgresSaver`) so the server can pause at preview screens and resume later over HTTP.

*(Assumed load: multi-tenant SaaS with concurrent recruiters across multiple FastAPI workers, backed by one PostgreSQL DB and a 2 GB free-tier Appwrite bucket.)*

### Must Fix (All Patched Below)

1. **Wrong resume path creates conflicting graph runs** (Mermaid + `guardrail_node`)
   - **What this is:** Previously, `guardrail_node` had `PREVIEW_RESUME` and `BANNER_RESUME` edges for messages arriving while paused.
   - **Problem:** In LangGraph, calling `ainvoke(input_state)` when a checkpoint is paused at `interrupt()` starts a fresh turn from `START` instead of resuming the pause. The paused state is bypassed or forked.
   - **Fix:** Remove `PREVIEW_RESUME` and `BANNER_RESUME` edges. In the FastAPI route, call `await graph.aget_state(config)` first — if `state.next` is non-empty, always invoke `Command(resume=...)`.
   - **If we skip it:** Approving or editing in chat can silently stall or double-run earlier nodes.

2. **Empty resume payload auto-approves drafts** (`jd_review_node`, `banner_review_node`)
   - **What this is:** Both review nodes did `(decision or {}).get("action", "confirm")` / `"approve"`.
   - **Problem:** Any missing or malformed client payload silently confirms the JD or publishes to PostgreSQL without human review.
   - **Fix:** Unknown or empty actions must re-pause via `Command(goto=<same_review_node>)` with a clear error message. Never default to approve.
   - **If we skip it:** A frontend typo commits unfinished jobs and triggers extra Cloudflare calls.

3. **Stale banner flags never reset & replaced Appwrite files leak** (`render_banner_node`)
   - **What this is:** `diff_node` sets `is_banner_stale = True` and `needs_new_scene = True`, and every re-render uploads new images to Appwrite.
   - **Problem:** `render_banner_node` never reset those flags, never cleared old `social_image_url` when Asset B failed, and never deleted replaced draft files from the 2 GB Appwrite bucket.
   - **Fix:** Reset `is_banner_stale = False` and `needs_new_scene = False` after render, set `social_image_url = None` on Asset B failure, delete replaced draft file IDs after the new upload succeeds, and delete `raw_scene_file_id` after final approval.
   - **If we skip it:** Style tweaks burn Cloudflare quota and fill the 2 GB free bucket with orphan files.

4. **Extra LLM round-trip in `banner_tools` & missing state update** (`tools.py`)
   - **What this is:** Putting `prepare_banner_config_tool` inside `ToolNode` looped its result back to the LLM.
   - **Problem:** That adds an unnecessary LLM call on every banner and leaves `state["banner_input"]` empty unless parsed back from a `ToolMessage`.
   - **Fix:** Keep only `scrape_company_branding_tool` in `banner_tools`. When the LLM emits `prepare_banner_config`, read `tool_calls[0]["args"]` and route directly to `render_banner_node`.
   - **If we skip it:** Every banner takes an extra LLM call and risks rendering with default style options.

5. **`persist_node` runs after marking `COMPLETED` + SSRF risk on scraped logo** (`export_node`, `render_banner_node`)
   - **What this is:** `export_node` set `current_phase = COMPLETED` before `persist_node` saved the DB rows, and `render_banner_node` fetches brand logo bytes.
   - **Problem:** If PostgreSQL fails to commit, checkpoint state claims the job is complete while no `JobRecord` exists. Downloading an unvalidated scraped `logo_url` reopens SSRF.
   - **Fix:** Only set `current_phase = COMPLETED` and delete `raw_scene_file_id` after DB commit succeeds inside `persist_node`. Validate external `logo_url` with `validate_safe_url()` (same helper as Step 3.4) before downloading bytes.
   - **If we skip it:** Failed commits lie to the user and untrusted logo URLs can hit internal IPs.

### Should Fix (All Patched Below)

6. **Duplicated full JD payloads inside `interrupt()` checkpoint** (`jd_review_node`)
   - **What this is:** All 3 HTML+MD JDs were stored in `state["active_bundle"]` and copied again into the `interrupt()` payload.
   - **Problem:** Doubles checkpoint row size on every pause and edit.
   - **Fix:** Keep `interrupt()` payload tiny (`checkpoint`, `message`, `options`). Build `preview_panel` in the FastAPI response from `state["active_bundle"]`.
   - **If we skip it:** PostgreSQL checkpoint tables grow twice as fast.

7. **Sidebar phase drifts out of sync mid-conversation** (`Conversation.current_phase`)
   - **What this is:** `persist_node` only updated `Conversation.current_phase` at the end.
   - **Problem:** If a recruiter refreshes mid-chat, the left sidebar still shows `GREETING`.
   - **Fix:** Update `Conversation.current_phase` in the FastAPI route whenever the returned state's phase differs from the DB row (one tiny `UPDATE`).
   - **If we skip it:** Resume lists show wrong job statuses.

8. **Verbose UI copy & exclamation marks** (button labels & prompts — `/brand-guidelines`)
   - **What this is:** Draft labels like `"Confirm & Create Banner"`, `"Skip (Smart Defaults)"`, and chat prompts with `!`.
   - **Problem:** Breaks Plain Speech rules (long labels, jargon, unnecessary exclamation marks).
   - **Fix:** Short active verbs, sentence case, no periods or `!` on buttons: `"Approve JD"`, `"Edit JD"`, `"Use defaults"`, `"Approve banner"`, `"Change style"`, `"New photo"`.
   - **If we skip it:** Cluttered mobile/narrow-panel buttons.

9. **No smoke test checklist before coding**
   - **Problem:** Risky branches (empty resume, backward edit, scrape loop cap, tenant check) had no defined tests.
   - **Fix:** Added Section 9 (5 fast `InMemorySaver` tests).

### Nice to Have
10. **Switching format after editing JD:** Show a quick note or regenerate/re-apply the edit to the newly selected format (`diff_node` updates `job_details` + active draft; switching format should not silently discard user edits).

**Verdict:** Blueprint fixed — ready to implement after installing `scrapling`, `langgraph-checkpoint-postgres`, and `psycopg[binary]`.  
**Lean:** ~60–80 lines saved by deleting dead `PREVIEW_RESUME`/`BANNER_RESUME` edges, removing duplicate `ToolNode` round-trip, and keeping `interrupt()` payloads minimal.  
**Not checked:** Real `Qwen3.5-2B` greeting latency under concurrent requests and `psycopg` async pool compatibility on Windows Python 3.12 (test right after install).

---

## 1. Where Should HITL (`interrupt()`) Actually Be Used vs Normal Chat?

> **Golden Rule (`langgraph` + `ponytail`)**: `interrupt()` sirf **high-value approval gates** par lagao (jahan DB write, phase lock, ya costly API call hota hai). Normal Q&A aur missing-field prompts ke liye **plain `END` → next HTTP message** 10× simpler aur bug-free hota hai!

| Stage | Use **HITL (`interrupt()`)** or **Normal Chat (`END`)**? | Why? | Right Panel (`preview_panel.mode`) |
| :--- | :---: | :--- | :---: |
| **`greeting_node`** | **Normal Chat (`END`)** | Koi risky action nahi; local HF model + `user_name` greet karke turant `END`. | `"none"` |
| **`questioning_node`** *(chat + PDF/DOCX)* | **Normal Chat (`END`)** | Recruiter sirf details de raha hai — har sawal par `interrupt()` lagana overkill hai. | `"none"` |
| **`jd_review_node`** *(JD Preview + Format Pick)* | **✅ HITL #1 (`interrupt()`)** | Major decision gate! User 3 formats dekhta hai, edits/diff kar sakta hai, aur confirm karke `BANNER` phase lock karta hai. *(Frontend me 3 format tabs dikhao → **1 clean HITL pause**, user chahe 1-click tab switch kare ya chat me format select kare!)* | `"jd"` |
| **`banner_agent_node`** *(Scrape URL / Upload / Skip + Color/Font)* | **Normal Chat (`END`)** | Optional info gather kar raha hai; failed scrape par Upload/Skip poochna normal chat se instant aur natural lagta hai. | `"none"` *(auto-closed!)* |
| **`banner_review_node`** *(Asset A + B Preview)* | **✅ HITL #2 (`interrupt()`)** | Final approval gate! Confirm karne par **Postgres commit + raw scene cleanup + export pack** trigger hota hai; style tweak se **0 Cloudflare call** me re-render hota hai. | `"banner"` |
| **`export_node` → `persist_node`** | **Normal Response (`END`)** | Final share links, JSON-LD, aur downloads return karta hai — koi approval baki nahi. | `"none"` *(auto-closed!)* |

### Optional 3rd HITL (Post-MVP Only — Skip for Now)
* **Scraped Brand Confirmation** (*"Found Google logo + `#4285F4` — use it?"*): Abhi normal chat me confirm + ask font in 1 turn kaafi hai. Alag `interrupt()` tabhi lagana jab wrong logos frequently scrape hon.

---

## 2. Installed Versions & LLM Routing Plan (Locked)

| Package | Status | Phase 4 Impact |
| :--- | :---: | :--- |
| `langgraph` | `1.2.24` ✅ | Native **`interrupt()` + `Command(resume=...)`**. |
| `langgraph-checkpoint` | `4.3.2` ✅ | Base checkpointer interface. |
| `langchain-core` | `1.9.6` ✅ | `@tool`, `add_messages`, `RunnableConfig`. |
| `httpx` | `0.29.0` ✅ | SSRF-safe scraping & Google Fonts. |
| `langgraph-checkpoint-postgres` | **NOT INSTALLED** ⏳ | **LOCKED (Option A)** with `psycopg[binary]`. |
| `scrapling` | **NOT INSTALLED** ⏳ | Step 3.4 `scrape_company_branding` `@tool`. |

* **0-LLM Keyword Fast-Path**: `"skip"`, `"yes"`, `"approve"`, `"confirm"` → `0ms`, `0 tokens`.
* **Greeting (`greeting_node`)**: **Local HF (`get_hf_llm()`, `3s` timeout)** with **`user_name`** (`User.full_name`) → fallback `get_fast_llm()` → short Plain Speech template. *(Controlled by `USE_LOCAL_HF_GREETING` env flag.)*
* **Routing / Extraction / Tool Calling / Visual Scene**: **`get_fast_llm()`** (`Groq openai/gpt-oss-120b` primary).
* **JD 3-Format Synthesis (`synthesis_node`)**: **`get_llm()`** (temp `0.7`, all 3 formats in 1 call; instruct `"Yes"`/`"No"` only for `boolean` questions and retry once on `ValidationError`; save state via `.model_dump(mode="json")` so `UUID`/`datetime` are checkpoint-safe).
* **Agent Topology**: **1 single compiled `StateGraph` + modular nodes** (NO multi-agent supervisor swarm).
* **Gemini Note**: `gemini-2.5-flash` abhi `404` de raha hai — `.env` me active model update karna pending hai.

---

## 3. Complete Hardened Graph Architecture

```mermaid
flowchart TD
    START([START]) --> GUARD["guardrail_node<br/>(Domain Gate + Backward Jump)"]

    GUARD -->|OFF_TOPIC| REJECT["reject_node<br/>(Plain Speech redirect)"] --> END1([END])
    GUARD -->|GREETING| GREET["greeting_node<br/>(HF local + user_name)"] --> END2([END])
    GUARD -->|QUESTIONING| QUEST["questioning_node<br/>(Chat/Doc -> job_details)"]
    GUARD -->|BANNER_PREP| BANNER_AGENT["banner_agent_node<br/>(bind_tools: scrape + prepare)"]
    GUARD -->|BACK_TO_JOB_DETAILS| DIFF["diff_node<br/>(Edit + set is_banner_stale)"]
    GUARD -->|EXPORT| EXPORT["export_node<br/>(export_service: 0 LLM)"]

    QUEST -->|missing > 0| END3([END - normal chat])
    QUEST -->|all filled| SYNTH["synthesis_node<br/>(3 JD formats in 1 call)"]

    SYNTH --> JD_HITL{{"jd_review_node<br/>HITL #1 interrupt()<br/>Right panel = jd"}}
    DIFF --> JD_HITL

    JD_HITL -->|select_format| JD_HITL
    JD_HITL -->|edit_diff| DIFF
    JD_HITL -->|back_to_questions| QUEST
    JD_HITL -->|confirm + banner stale| RENDER
    JD_HITL -->|confirm + no banner yet| BANNER_AGENT
    JD_HITL -->|invalid payload| JD_HITL

    BANNER_AGENT -->|scrape_company_branding| TOOLS["banner_tools<br/>(ToolNode: Scrapling SSRF-safe)"]
    TOOLS -->|compact JSON| BANNER_AGENT
    BANNER_AGENT -->|need missing info| END4([END - normal chat])
    BANNER_AGENT -->|prepare_banner_config<br/>(direct edge, no extra LLM call)| RENDER["render_banner_node<br/>(Asset A + B, reset stale flags,<br/>delete replaced drafts)"]

    RENDER --> BANNER_HITL{{"banner_review_node<br/>HITL #2 interrupt()<br/>Right panel = banner"}}

    BANNER_HITL -->|tweak_style<br/>(0 Cloudflare calls)| RENDER
    BANNER_HITL -->|regenerate_scene<br/>(new FLUX.2)| RENDER
    BANNER_HITL -->|edit_job_details| DIFF
    BANNER_HITL -->|back_to_jd| JD_HITL
    BANNER_HITL -->|approve| EXPORT
    BANNER_HITL -->|invalid payload| BANNER_HITL

    EXPORT --> PERSIST["persist_node<br/>(DB commit -> COMPLETED -> delete raw_scene)"] --> END5([END])
```

> **Resume Rule (FastAPI Route)**: Graph jab `interrupt()` par paused ho (`state.next` non-empty), tab **har incoming request** (`POST /api/v1/chat/resume` **AND** natural-language `POST /api/v1/chat/message`) `Command(resume=...)` se hi chalega — `guardrail_node` se dubara start **nahi** hoga!

---

## 4. State Schema Blueprint (`app/graphs/state.py`)

```python
from typing import Annotated, Any, Literal, TypedDict

from langchain_core.messages import BaseMessage
from langgraph.graph.message import add_messages

from app.schemas.enums import BrandingChoiceEnum, JDFormatEnum, PhaseEnum


def merge_dict(left: dict[str, Any] | None, right: dict[str, Any] | None) -> dict[str, Any]:
    """Safe dict reducer: right=None resets all; key=None deletes that key explicitly."""
    if right is None:
        return {}  # Full reset (e.g. SCRAPE -> Use defaults/SKIP)
    out = dict(left or {})
    for key, value in right.items():
        if value is None:
            out.pop(key, None)  # Explicit delete/clear (no stale ghost values!)
        else:
            out[key] = value
    return out


class ConversationalJobState(TypedDict, total=False):
    # Identity (tenant ownership verified in FastAPI route BEFORE graph invoke!)
    conversation_id: str
    company_id: str
    user_id: str
    user_name: str  # From User.full_name for personalized HF greeting

    # Windowed conversation (pass only messages[-4:] + distilled job_details to LLMs)
    messages: Annotated[list[BaseMessage], add_messages]

    # Routing & UI projection
    current_phase: PhaseEnum
    is_off_topic: bool
    intent: Literal["greeting", "jd_flow", "edit", "back_questions", "banner", "export"]
    bot_message: str
    options: list[str]
    preview_panel_mode: Literal["none", "jd", "banner"]

    # QUESTIONING
    job_details: Annotated[dict[str, Any], merge_dict]
    missing_fields: list[str]
    parsed_doc_text: str | None  # Cleared after slot extraction

    # PREVIEW (HITL #1)
    selected_format: JDFormatEnum | None
    active_bundle: dict[str, Any] | None  # CompleteJobBundle.model_dump(mode="json")
    diff_preview: dict[str, Any] | None
    pending_edit_instruction: str | None
    has_unsaved_format_edit: bool

    # BANNER (Scrapling + HITL #2 + backward-jump sync)
    branding_mode: BrandingChoiceEnum | None
    brand_details: Annotated[dict[str, Any], merge_dict]  # BrandDetails + logo_file_id
    banner_input: dict[str, Any] | None  # BannerToolInput.model_dump(mode="json")
    tool_attempts: int  # Max 2 scrape calls per conversation
    is_banner_stale: bool
    needs_new_scene: bool

    # Asset pointers ONLY (NO raw PNG/PDF bytes in Postgres checkpoints!)
    banner_url: str | None
    banner_file_id: str | None
    social_image_url: str | None
    social_file_id: str | None
    raw_scene_file_id: str | None  # Deleted after final DB commit
    social_scene_prompt: str | None
    font_notice: str | None
    color_notice: str | None

    # COMPLETED
    export_bundle: dict[str, Any] | None
    job_id: str | None
```

---

## 5. Hardened HITL Blueprints (Safe Defaults + Plain Speech Copy)

### 5.1 HITL #1 — `jd_review_node` (Format Tabs + Approve/Edit in 1 Clean Pause)

```python
from langgraph.types import Command, interrupt

def jd_review_node(state: ConversationalJobState) -> Command:
    """Pure interrupt() gate. Never auto-approves on missing/unknown action."""
    bundle = state["active_bundle"]
    selected = state.get("selected_format") or JDFormatEnum.MODERN_TECH
    prompt = state.get("bot_message") or "Select a format on the right, then approve or request edits."

    # Keep interrupt payload tiny (FastAPI builds preview_panel from state['active_bundle']).
    decision = interrupt(
        {
            "checkpoint": "jd_preview",
            "message": prompt,
            "selected_format": selected.value,
            "available_formats": list(bundle.get("available_formats", {}).keys()),
            "options": ["Approve JD", "Edit JD", "Change details"],
        }
    )

    action = (decision or {}).get("action")
    if action == "select_format":
        fmt = decision.get("selected_format")
        if fmt not in bundle.get("available_formats", {}):
            return Command(goto="jd_review_node", update={"bot_message": "Format not found. Choose one of the three shown."})
        note = "Switched format. Previous text edits apply to the earlier draft." if state.get("has_unsaved_format_edit") else "Format updated. Approve JD or request edits."
        return Command(
            goto="jd_review_node",
            update={
                "selected_format": JDFormatEnum(fmt),
                "active_bundle": {**bundle, "draft_jd": bundle["available_formats"][fmt]},
                "bot_message": note,
                "preview_panel_mode": "jd",
            },
        )
    if action == "edit_diff":
        instruction = (decision.get("instruction") or "").strip()
        if not instruction:
            return Command(goto="jd_review_node", update={"bot_message": "Describe the change you want to make."})
        return Command(goto="diff_node", update={"pending_edit_instruction": instruction, "preview_panel_mode": "jd"})
    if action == "back_to_questions":
        return Command(goto="questioning_node", update={"current_phase": PhaseEnum.QUESTIONING, "preview_panel_mode": "none"})
    if action == "confirm":
        next_node = "render_banner_node" if state.get("is_banner_stale") and state.get("banner_url") else "banner_agent_node"
        return Command(
            goto=next_node,
            update={
                "current_phase": PhaseEnum.BANNER,
                "diff_preview": None,
                "has_unsaved_format_edit": False,
                "preview_panel_mode": "none",  # Auto-closes right panel while asking branding options
                "options": ["Scrape URL", "Upload logo", "Use defaults"],
            },
        )

    # Safe fallback: NEVER silently confirm
    return Command(goto="jd_review_node", update={"bot_message": "Action not recognized. Choose Approve JD, Edit JD, or Change details."})
```

### 5.2 HITL #2 — `banner_review_node`

```python
def banner_review_node(state: ConversationalJobState) -> Command:
    """Pure interrupt() gate after Asset A + B render."""
    decision = interrupt(
        {
            "checkpoint": "banner_preview",
            "message": state.get("bot_message") or "Review both images on the right. Approve to finish or adjust the style.",
            "options": ["Approve banner", "Change style", "New photo", "Edit job details"],
        }
    )

    action = (decision or {}).get("action")
    if action == "approve":
        return Command(goto="export_node")  # persist_node marks COMPLETED only after DB commit!
    if action == "tweak_style":
        merged = {
            **(state.get("banner_input") or {}),
            "brand_color_hex": decision.get("brand_color_hex") or (state.get("banner_input") or {}).get("brand_color_hex"),
            "font_family": decision.get("font_family") or (state.get("banner_input") or {}).get("font_family"),
            "regenerate_scene": False,  # Reuses raw_scene_file_id -> 0 Cloudflare calls
        }
        return Command(goto="render_banner_node", update={"banner_input": merged})
    if action == "regenerate_scene":
        merged = {**(state.get("banner_input") or {}), "regenerate_scene": True}
        return Command(goto="render_banner_node", update={"banner_input": merged})
    if action == "edit_job_details":
        instruction = (decision.get("instruction") or "").strip()
        if not instruction:
            return Command(goto="jd_review_node", update={"current_phase": PhaseEnum.PREVIEW, "preview_panel_mode": "jd"})
        return Command(goto="diff_node", update={"pending_edit_instruction": instruction, "preview_panel_mode": "jd"})

    # Safe fallback: NEVER silently approve
    return Command(goto="banner_review_node", update={"bot_message": "Action not recognized. Choose Approve banner, Change style, New photo, or Edit job details."})
```

### 5.3 Backward Jump & Stale-Banner Sync (`BANNER` → Job Details)
* **During `BANNER` questioning**: `guardrail_node` catches job-edit intent → jumps to `diff_node`.
* **During `BANNER` preview**: `"Edit job details"` button or chat → `diff_node`.
* **After re-confirm in `jd_review_node`**:
  * Salary / Skills changed → `needs_new_scene = False` → Asset A updates (`~20ms`), Asset B reuses `raw_scene_file_id`.
  * Title / Department / Location changed → `needs_new_scene = True` → Asset A + Asset B both render fresh.
* **Inside `render_banner_node`**: resets `is_banner_stale = False` & `needs_new_scene = False`, sets `social_image_url = None` if Asset B returns `None`, and deletes old replaced Appwrite file IDs after the new upload succeeds.

### 5.4 Split-Panel Contract (`ChatResponse` in `app/schemas/chat_schemas.py`)

```python
class PreviewPanel(BaseModel):
    mode: Literal["none", "jd", "banner"] = "none"
    payload: dict[str, Any] | None = None
```
* **FastAPI projects `preview_panel` directly from checkpoint state** (`active_bundle` when `mode="jd"`, banner URLs + notices when `mode="banner"`, `None` when `mode="none"`).
* **Left sidebar**: existing `Conversation` model + `GET /api/v1/conversations` (with `current_phase` synced on every response!).

---

## 6. Lean Scrapling Tool Integration (`app/graphs/tools.py`)

```python
from langchain_core.tools import tool
from langgraph.prebuilt import ToolNode
from pydantic import BaseModel, Field

from app.schemas.banner_schemas import BannerToolInput
from app.services.scraper_service import scrape_company_branding


class ScrapeBrandingInput(BaseModel):
    website_url: str = Field(..., description="Public http/https company URL.")


@tool("scrape_company_branding", args_schema=ScrapeBrandingInput)
async def scrape_company_branding_tool(website_url: str) -> dict:
    """Extract company name, logo URL, and hex colors from a public website."""
    brand = await scrape_company_branding(website_url)
    return brand.model_dump(exclude_none=True)


# ONLY scrape_company_branding_tool executes in ToolNode!
banner_tool_node = ToolNode([scrape_company_branding_tool])

# Schema-only tool bound alongside scrape tool: when LLM calls it,
# route_after_banner_agent extracts tool_calls[0]["args"] directly to render_banner_node (saves 1 LLM call!).
@tool("prepare_banner_config", args_schema=BannerToolInput)
def prepare_banner_config_schema(**kwargs) -> dict:
    """Start rendering banners once branding mode, optional #RRGGBB color, and Google Font are ready."""
    return BannerToolInput(**kwargs).model_dump()


BANNER_BOUND_TOOLS = [scrape_company_branding_tool, prepare_banner_config_schema]
```
* **Guards**: `tool_attempts >= 2` skips further scraping and asks user to upload/skip; `recursion_limit: 12` caps total steps; `validate_safe_url()` runs before fetching any external `logo_url`.

---

## 7. Checkpointer & Workflow (`app/graphs/workflow.py`)

* **Locked Checkpointer**: `AsyncPostgresSaver` (`langgraph-checkpoint-postgres` + `psycopg[binary]`, reusing Postgres with `.replace("+asyncpg", "")`).
* **Removed dead edges**: No `PREVIEW_RESUME` / `BANNER_RESUME` on `guardrail_node`.
* **`banner_agent_node` routing**:
  * `tool_call == "scrape_company_branding"` (and `tool_attempts < 2`) → `"tools"` (`ToolNode` → back to `banner_agent_node`)
  * `tool_call == "prepare_banner_config"` → `"render"` (direct! no wasted extra LLM call!)
  * No tool call → `"ask_user"` (`END`)
* **`persist_node` order**: commits `JobRecord` + `JobBanner` + `Conversation.current_phase = COMPLETED` → *then* sets `preview_panel_mode = "none"` and deletes temporary `raw_scene_file_id` from Appwrite!

---

## 7.1 Four Production Safety Rules (Lean `ponytail` — ~25 Lines Total, 0 New Deps)

### Rule 1: `merge_dict` Explicit Clear & Full Reset
* **Problem**: Purana `{**(left or {}), **(right or {})}` kisi key ko delete ya clear nahi kar sakta tha. Agar recruiter pehle `SCRAPE` kare (`brand_details["logo_url"]` aa gaya) aur phir **`Use defaults` (`SKIP`)** click kare, toh purana `logo_url` **ghost value** ki tarah banner me chipka reh jata!
* **Lean Fix**: Section 4 me updated `merge_dict` use karo:
  * `right is None` → **`{}`** (poora dict reset)
  * `right = {"logo_url": None}` → **`out.pop("logo_url", None)`** (single key delete/clear)
* **Skipped (`ponytail`)**: Custom `UNSET` sentinel classes ya JSON-Patch framework — hamare `job_details` / `brand_details` me "absent == cleared" already clean contract hai.

### Rule 2: Deterministic Python + Pydantic Validation (Never Trust LLM Alone)
* **Problem**: LLM `location`/`work_arrangement` chhod sakta hai ya `"remote"` (lowercase) bhej sakta hai → end me PostgreSQL **`NOT NULL` / enum crash**!
* **Lean Fix**: LLM sirf partial fields extract kare; **Python decide karega** ki saare required fields mile ya nahi:
  ```python
  from pydantic import ValidationError
  from app.schemas.job_schemas import JobDetails

  REQUIRED_JOB_FIELDS = ("title", "company_name", "location", "work_arrangement", "employment_type")

  def compute_missing_fields(job_details: dict[str, Any]) -> list[str]:
      missing = [f for f in REQUIRED_JOB_FIELDS if not str(job_details.get(f) or "").strip()]
      if missing:
          return missing
      try:
          JobDetails.model_validate(job_details)  # Verifies enums, types, salary bounds
          return []
      except ValidationError as exc:
          return [str(err["loc"][0]) for err in exc.errors() if err.get("loc")]
  ```
* **Skipped (`ponytail`)**: Separate custom validation engine — existing `JobDetails` Pydantic schema hi reuse hota hai.

### Rule 3: Tenant-Safe Checkpoints (Defense-in-Depth)
* **Problem**: Agar sirf bare `conversation_id` ko LangGraph `thread_id` banaya, toh koi bug ya leaked ID Tenant B ko Tenant A ka unpublished JD/banner read ya resume karne de sakta hai!
* **Lean Fix** (3-layer check, ~4 lines):
  1. FastAPI route **pehle** DB me verify kare: `Conversation.id == cid AND Conversation.company_id == membership.company_id AND Conversation.user_id == current_user.id`.
  2. LangGraph thread key hamesha **`thread_id = f"{company_id}:{conversation_id}"`** ho (never bare `conversation_id`!).
  3. Graph entry par assert karo ki `state["company_id"] == config["configurable"]["company_id"]` aur `user_id` match kare (mismatch → immediate `403`, zero state leak).
* **Skipped (`ponytail`)**: Separate Postgres database per tenant — shared schema + scoped `thread_id` + route check kaafi hai.

### Rule 4: Idempotent Checkpointer & Atomic DB Upsert
* **Problem**: Recruiter `"Approve banner"` **double-click** kare ya network retry aaye, toh plain `INSERT` PostgreSQL ke existing `UNIQUE` constraints (`JobRecord.conversation_id`, `JobBanner.job_id`) par **`IntegrityError 500`** maar dega!
* **Lean Fix**: Ek hi atomic transaction me PostgreSQL upsert (`ON CONFLICT DO UPDATE`), aur Appwrite cleanup **sirf commit ke baad**:
  ```python
  from sqlalchemy.dialects.postgresql import insert as pg_insert

  async with db.begin():  # Single atomic transaction
      job_stmt = pg_insert(JobRecord).values(**job_values).on_conflict_do_update(
          index_elements=["conversation_id"],
          set_=job_update_fields,
      ).returning(JobRecord.id)
      job_id = (await db.execute(job_stmt)).scalar_one()

      if banner_values:
          banner_stmt = pg_insert(JobBanner).values(job_id=job_id, **banner_values).on_conflict_do_update(
              index_elements=["job_id"],
              set_=banner_update_fields,
          )
          await db.execute(banner_stmt)

      # Mark Conversation COMPLETED inside the SAME transaction
      await db.execute(update(Conversation).where(Conversation.id == conv_id).values(current_phase=PhaseEnum.COMPLETED.value))

  # Post-commit ONLY: safe to delete temporary raw FLUX.2 scene from Appwrite
  if raw_scene_file_id:
      await storage_service.delete_file(raw_scene_file_id)
  ```
* **Skipped (`ponytail`)**: Separate `idempotency_keys` DB table aur Redis distributed lock — MVP me `ON CONFLICT DO UPDATE` + existing `UNIQUE` constraints double-submit crash rok dete hain. *(Heavy concurrent load pe sirf `SELECT ... FOR UPDATE` on `Conversation` row add karna.)*

---

## 8. Pre-Coding Checklist

1. **Install dependencies (Poetry)**:
   ```bash
   poetry add scrapling langgraph-checkpoint-postgres "psycopg[binary]"
   ```
2. **`.env` & `app/core/llm.py`**: update Gemini model name (fix `404`), add `timeout` on providers + `USE_LOCAL_HF_GREETING` flag for `get_hf_llm()` (`3s` timeout).
3. **`app/schemas/chat_schemas.py`**: add `PreviewPanel`, `social_image_url`, `export_bundle`, `awaiting_checkpoint`, `notices`.
4. **`app/schemas/banner_schemas.py`**: update `BannerToolInput.font_family` docstring to Google Fonts.
5. **Step 3.4**: implement `app/services/scraper_service.py` (with reusable `validate_safe_url` shared by `render_banner_node` logo download!).

---

## 9. Phase 4 Smoke Test Checklist (Fast `InMemorySaver` + Mocked LLMs)

1. **Off-topic reject**: `"What is the weather?"` → `reject_node`, phase unchanged.
2. **Empty/bad HITL resume**: `{}` or `{"action": "bogus"}` at `jd_review_node` & `banner_review_node` → re-interrupts, **never** auto-approves or writes DB.
3. **Backward jump + stale reset**: Edit salary from `BANNER` preview → `diff_node` → `jd_review_node` → confirm → `render_banner_node` reuses `raw_scene_file_id` and resets `is_banner_stale = False`.
4. **Scrape loop guard**: LLM keeps requesting `scrape_company_branding` → stops at `tool_attempts == 2` and asks user to upload/skip.
5. **Tenant isolation**: User B tries to resume User A's `conversation_id` → FastAPI returns `403`/`404` before calling `graph.ainvoke`.

---

## 10. Locked Decision Log

| # | Decision | Choice Locked | Why Chosen |
| :---: | :--- | :--- | :--- |
| **1** | Agent topology | **1 `StateGraph` + modular nodes** | 1× LLM hop, clean HITL, zero Supervisor overhead |
| **2** | Checkpointer | **Option A: `AsyncPostgresSaver`** | Native `interrupt()` / `Command(resume=...)` + same Postgres |
| **3** | Greeting LLM | **Local HF (`get_hf_llm()`, `3s` timeout) + `user_name`** → `get_fast_llm()` | Saves Groq quota; `.env` flag protects cloud deploys |
| **4** | Rest of graph LLM | **`get_fast_llm()`** (`Groq` primary) + `get_llm()` for 3-format JD | Reliable tool-calling & crisp prompts |
| **5** | **HITL Placement** | **ONLY 2 `interrupt()` gates** (JD Preview + Banner Preview); everything else Normal Chat | Zero wasted replay cost, frictionless UX |
| **6** | **JD HITL #1** | **1 clean pause** with 3 format tabs + Approve/Edit/Change details | Saves 1 round-trip & removes `jd_hitl_step` boilerplate |
| **7** | **Tool Loop** | Only `scrape_company_branding` in `ToolNode`; `prepare_banner_config` routes directly to `render` | Saves 1 LLM call per banner |
| **8** | **Safety & Storage** | Never auto-approve empty resume; commit DB before `COMPLETED`; delete replaced Appwrite drafts + `raw_scene_file_id` | Protects data integrity & 2 GB free bucket |
| **9** | **UI Copy** | Plain Speech (`/brand-guidelines`): 2–3 word active verbs, no `!` or jargon | Crisp buttons inside narrow chat/preview panels |
| **10** | **4 Lean Safety Rules** | `merge_dict` clear/reset, Python + Pydantic validation, tenant-scoped `thread_id`, atomic `ON CONFLICT` upsert | Prevents ghost values, LLM skips, cross-tenant leaks, and double-click `500`s (~25 lines, 0 new deps) |

> **Ponytail Note**: Sirf [phase-4-langgraph-architecture-guide.md](file:///c:/CODER%20KA%20ADDA/Job%20Description%20Generator%20Using%20AI/docs/phase-4-langgraph-architecture-guide.md) review karke update ki hai — koi Python code modify nahi kiya. Implement karne se pehle `poetry add scrapling langgraph-checkpoint-postgres "psycopg[binary]"` aur `.env` Gemini model fix pending hain.

---

## 11. Implemented Code — Complete Hinglish Walkthrough

### Files Created / Modified
| File | Role |
| :--- | :--- |
| [config.py](file:///c:/CODER%20KA%20ADDA/Job%20Description%20Generator%20Using%20AI/app/core/config.py) | `USE_LOCAL_HF_GREETING: bool = True` toggle (cloud deploy me `False` karke local HF skip kar sakte ho). |
| [llm.py](file:///c:/CODER%20KA%20ADDA/Job%20Description%20Generator%20Using%20AI/app/core/llm.py) | Saare providers (`Groq`, `HF`, `Ollama`, `Gemini`) par explicit `timeout` add kiya (`max_retries=0` on local HF). |
| [chat_schemas.py](file:///c:/CODER%20KA%20ADDA/Job%20Description%20Generator%20Using%20AI/app/schemas/chat_schemas.py) | `PreviewPanel(mode: "none" \| "jd" \| "banner", payload)` + `social_image_url`, `export_bundle`, `awaiting_checkpoint`, `notices` add kiye. |
| [state.py](file:///c:/CODER%20KA%20ADDA/Job%20Description%20Generator%20Using%20AI/app/graphs/state.py) | `ConversationalJobState`, `merge_dict()` (explicit reset & delete), aur `build_thread_id(company_id, conversation_id)`. |
| [prompts.py](file:///c:/CODER%20KA%20ADDA/Job%20Description%20Generator%20Using%20AI/app/graphs/prompts.py) | 6 token-lean system prompts (`<user_input>`/`<document_text>` delimiters anti-injection, strict enum & knockout rules, Plain Speech tone). |
| [tools.py](file:///c:/CODER%20KA%20ADDA/Job%20Description%20Generator%20Using%20AI/app/graphs/tools.py) | `scrape_company_branding_tool` (`ToolNode`) + schema-only `prepare_banner_config_schema` (`-1` LLM call!). |
| [nodes.py](file:///c:/CODER%20KA%20ADDA/Job%20Description%20Generator%20Using%20AI/app/graphs/nodes.py) | Saare 12 graph nodes + tenant guard + 0-LLM keyword fast-paths + stale-banner sync + Appwrite cleanup + atomic DB upsert. |
| [workflow.py](file:///c:/CODER%20KA%20ADDA/Job%20Description%20Generator%20Using%20AI/app/graphs/workflow.py) | `build_recruiter_graph()`, `get_postgres_checkpoint_dsn()`, `create_postgres_checkpointer()`, aur `build_preview_panel()`. |
| [test_phase4_graph.py](file:///c:/CODER%20KA%20ADDA/Job%20Description%20Generator%20Using%20AI/tests/test_phase4_graph.py) | 5 comprehensive async tests covering full HITL lifecycle, backward edit, stale reset, scrape loop cap, HF greeting, and tenant isolation. |

### Module-by-Module Simple Hinglish Explanation

1. **`state.py` — Plain Strings Rule (Strict Msgpack Fix!)**
   * Test run ne real LangGraph `1.2.24` warning pakdi: `PhaseEnum`/`JDFormatEnum` objects ko checkpoint me save karne par msgpack warn karta tha (*future versions me block hoga!*).
   * Isliye `current_phase`, `selected_format`, aur `branding_mode` ab **plain `.value` strings** store karte hain — `LANGGRAPH_STRICT_MSGPACK=true` ke sath **0 warnings**!
   * **`merge_dict(left, right)`**: `right=None` se poora dict `{}` reset (e.g. `SCRAPE` → `Use defaults/SKIP`), aur `key: None` se woh key delete (no ghost values!).
   * **`build_thread_id(company_id, conversation_id)`**: hamesha `company_id:conversation_id` — Tenant B kabhi Tenant A ka thread collide/guess nahi kar sakta.

2. **`prompts.py` — Anti-Injection + Token Pruning**
   * Untrusted chat aur uploaded PDF/DOCX text ko `<user_input>`, `<document_text>`, `<edit_instruction>` XML tags me wrap karke LLM ko explicitly bola hai ki andar likhe kisi bhi prompt-override command ko ignore kare.
   * `SYNTHESIS_PROMPT` explicitly `"Yes"`/`"No"` only for `boolean` aur comma-free choice options enforce karta hai taaki `KnockoutQuestion` validation smooth rahe.

3. **`nodes.py` — Real Execution Flow**
   * **`guardrail_node`**: Pehle `_assert_tenant_scope()` chalata hai. Phir **0-LLM keyword fast-path** (`"hi"`/`"hello"` → greeting, `"skip"`/`"use defaults"` in `BANNER` → banner). Baaki messages `get_fast_llm().with_structured_output(GuardrailDecision)` se route hote hain (off-topic block + `BANNER` → `back_to_job_details` backward jump!).
   * **`greeting_node`**: `USE_LOCAL_HF_GREETING=True` par **local HF (`Qwen3.5-2B`, `3s` timeout)** se user ka **`user_name`** leke greet karta hai → fail hone par `get_fast_llm()` (`6s` timeout) → phir clean template fallback.
   * **`questioning_node`**: Windowed `messages[-4:]` + `parsed_doc_text` (extract hone ke baad `None` clear!) → `_clean_extracted_slots()` → **`JobDetails.model_validate(merged)`** (single source of truth, zero duplicate tuple!) → missing ho toh max 3 fields poochta hai (`END`), warna `synthesis_node`.
   * **`synthesis_node`**: `get_llm()` se 1 hi call me 3 JD formats (`MODERN_TECH`, `CORPORATE_FORMAL`, `STARTUP_STORY`) + knockout questions + tags; `ValidationError` aane par **1 retry** exact error note ke sath; `.model_dump(mode="json")` se checkpoint-safe save.
   * **`jd_review_node` (HITL #1 — Pure `interrupt()`)**:
     * Payload chhota rakhta hai (`content_html` duplicate nahi!).
     * Empty/invalid resume par **kabhi auto-approve nahi karta** — re-pause karta hai.
     * `select_format` → `0` LLM calls!
     * `confirm` *(no banner yet)* → seedha **`END`** par turn end karta hai (real bug fix! Purana code old user message par `banner_agent_node` LLM waste kar raha tha!).
     * `confirm` *(stale banner exists)* → seedha `render_banner_node`!
   * **`diff_node`**: Edit apply karke `DiffPreview` banata hai, active format ko `available_formats` me sync rakhta hai, aur agar banner exist karta hai toh `is_banner_stale=True` (+ `needs_new_scene=True` **sirf** `title`/`department`/`location` badalne par!).
   * **`banner_agent_node` + `banner_tools`**: `"skip"` par `0`-LLM fast-path + `brand_details=None` full reset! Scrape tool `MAX_SCRAPE_ATTEMPTS=2` pe ruk jata hai (no infinite loop!). `prepare_banner_config` call hone par seedha `render_banner_node` jump (`-1` LLM call).
   * **`render_banner_node`**: Uploaded `logo_file_id` (Appwrite) ya scraped `logo_url` (`download_logo_bytes` IP-pinned SSRF-safe!) laata hai; `raw_scene_file_id` cache reuse karta hai jab `not regenerate_scene and not needs_new_scene`; **actual** `banner_res.primary_color` & `font_family` persist karta hai; stale flags reset karta hai; aur **replaced draft files** naye upload ke baad delete karta hai (`2 GB` free bucket safe!).
   * **`banner_review_node` (HITL #2 — Pure `interrupt()`)**: `approve` / `tweak_style` / `regenerate_scene` / `edit_job_details` / `back_to_jd` — empty payload par never auto-approves.
   * **`export_node` → `persist_node`**: `export_service` (`0` LLM calls, `<2ms`) → ek hi atomic `async with db.begin():` me `pg_insert(...).on_conflict_do_update(...)` (`JobRecord`, `JobBanner`) + `Conversation.current_phase = COMPLETED` → **commit ke baad hi** temporary `raw_scene_file_id` Appwrite se delete!

4. **`workflow.py` — Graph & Right Panel Projection**
   * `build_recruiter_graph(checkpointer)` compiles all 13 nodes (zero dead `PREVIEW_RESUME`/`BANNER_RESUME` edges).
   * `build_preview_panel(state)` FastAPI response ke liye `mode: "none" | "jd" | "banner"` payload project karta hai (checkpoint duplication zero!).
   * `create_postgres_checkpointer()` `postgresql+asyncpg://` ko libpq `postgresql://` me convert karke `AsyncPostgresSaver` setup karta hai *(Windows Python 3.12 par `WindowsSelectorEventLoopPolicy` note included)*.

### `/ponytail-review` of Phase 4 Implementation
* **Tests:** `LANGGRAPH_STRICT_MSGPACK=true` + `-W error::DeprecationWarning` → **`Ran 28 tests in 9.961s — OK`** *(15 job schema + 8 scraper + 5 Phase 4 graph tests)*.
* **Should Fix (Follow-Up in Phase 5 Wiring):**
  1. **`banner_agent_node` message-window slicing** (`app/graphs/nodes.py:L519`): Passing `messages[-4:]` can split an `AIMessage(tool_calls=...)` from its paired `ToolMessage` on multi-turn scrapes, which strict APIs (Groq/OpenAI) reject. Fix: keep the tail starting at the last `HumanMessage` (2-line helper).
  2. **`route_after_guardrail` export guard** (`app/graphs/nodes.py:L186`): `intent == "export"` should also require `and state.get("active_bundle")` (matching `back_to_job_details`) so users cannot trigger `export_node` before a JD exists.
  3. **`diff_node` salary/enum validation** (`app/graphs/nodes.py:L437`): Validate `JobDetails.model_validate(updated_details)` before accepting `edited.updated_fields` so a hallucinated enum string fails early instead of at `persist_node`.
  4. **`persist_node` DB path untested**: `test_full_hitl_lifecycle...` runs with `db=None`; add one mocked `AsyncSession` (or real PostgreSQL) test in Phase 5/6 covering `ON CONFLICT DO UPDATE` and rollback safety.
* **Not checked:** Live `AsyncPostgresSaver` connection against a running PostgreSQL instance (`psycopg` async pool on Windows) and live Groq `bind_tools` + `CompleteJobBundle` structured output.

