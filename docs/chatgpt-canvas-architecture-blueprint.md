# Roozgar AI — Pure ChatGPT Canvas Architecture Blueprint

**Date:** 2026-12-29  
**Mode:** `/brainstorming` Design Blueprint *(**zero Python code changed** — review & confirm before implementation)*  
**Replaces (if approved):** Rigid 13-node phase-locked graph ([phase-4-langgraph-architecture-guide.md](file:///c:/CODER%20KA%20ADDA/Job%20Description%20Generator%20Using%20AI/docs/phase-4-langgraph-architecture-guide.md))  
**Related Docs:** [phase-4-live-test-fixes.md](file:///c:/CODER%20KA%20ADDA/Job%20Description%20Generator%20Using%20AI/docs/phase-4-live-test-fixes.md) | [phase-4-code-review.md](file:///c:/CODER%20KA%20ADDA/Job%20Description%20Generator%20Using%20AI/docs/phase-4-code-review.md)

---

## 1. Understanding Summary (Locked Choices)

- **Core UX — Zero-Button Pure Chat + Live Canvas (Locked):** Zero forced phases, zero blocking `interrupt()` traps, and **zero action buttons in chat** (no `Approve JD`, `Generate Banner`, or `Save & Publish` buttons). The recruiter does **everything purely by chatting** (only the standard ChatGPT-style `📎` attach icon is used for uploading PDF/DOCX briefs or company logos), while the right-side **Canvas** acts as a live tabbed viewer (`JD` · `Banner` · `Export`).
- **Smart Canvas Timing (Locked):**
  - AI collects missing core & role details naturally in **2–3 grouped turns** (skip allowed for optional culture/perks/salary).
  - As soon as enough details exist (or user attaches a PDF/DOCX brief), AI populates the **JD Canvas** on the right and asks in chat which format (`1` / `2` / `3`) or edits they want.
  - **Banner** generates **only** when the recruiter asks in chat (*"banner banao"*, *"scrape devot.ai"*, *"use defaults"*).
  - Only when the recruiter confirms in chat (*"save/publish karo"*, *"done, save it"*) does `save_and_publish_job` write `JobRecord` + `JobBanner` to PostgreSQL.
- **Reuses 100% of Phase 1–3:** Keeps `config.py`, `llm.py`, `storage.py` (dual-project Appwrite), `parser_service.py`, `scraper_service.py` (IP-pinned SSRF-safe), `banner_service.py` (Pillow + FLUX.2 + Google Fonts), `export_service.py`, SQLAlchemy models, `job_schemas.py`, `banner_schemas.py`, and `AsyncPostgresSaver`.

### Explicit Assumptions (Pending Confirmation on Q3)
1. **Strict recruitment scope (Locked — Option A):** Politely redirects unrelated chat (weather, jokes, homework, general salary/HR essays). *Option B (flexible HR/hiring tips helper) deferred for future iteration.*
2. **Cloud-first LLM order:** `Groq (openai/gpt-oss-120b) → Gemini (gemini-3.1-flash-lite) → Ollama → HF local`.
3. **Single PostgreSQL DB + Dual-Project Appwrite:** Draft banners survive **4–5+ days** offline (14–30 day orphan TTL cleanup later).
4. **No audio/video, no Celery, no Meta Ads** (existing project scope boundaries unchanged).

---

## 2. Why Current Graph Felt Rigid vs Pure Canvas Agent

| Aspect | Current 13-Node Phase Graph | New Pure Canvas Agent (`2` Nodes!) |
| :--- | :--- | :--- |
| **User Freedom** | Locked inside `QUESTIONING → HITL #1 → BANNER → HITL #2` | Jump freely between **any** task in **any** order |
| **Guardrail Typos** | Separate `guardrail_node` misclassified `"fershers"` as off-topic | Agent sees full recent window directly — understands typos & short replies naturally |
| **Approvals** | `"yeah its great"` re-rendered banner **3 times** | No `interrupt()` trap — agent simply replies or calls `save_and_publish_job` when asked |
| **Graph Size** | 13 nodes + `route_after_guardrail` + 2 `interrupt()` gates (`~1,100` lines in `nodes.py`) | **2 nodes (`canvas_agent` ⇄ `canvas_tools`)** + 7 focused tools (~300–350 lines total!) |
| **LLM Calls / Turn** | Often `2–3` (`guardrail` + `questioning`/`banner_agent`) | `1` call on normal chat · `2` calls when running a tool |
| **UI Right Panel** | Single `mode` that closes abruptly between phases | Persistent **Tabbed Canvas** (`JD` · `Banner` · `Export`) always browsable |

---

## 3. High-Level Architecture (Mermaid)

```mermaid
flowchart LR
    U["Recruiter Chat Message\n(or 📎 PDF/DOCX/Logo upload)"] --> API["FastAPI Route\n(Auth + Tenant Lock)"]

    API --> AG["canvas_agent_node\n(1 LLM + System Prompt\n+ Compact State Snapshot)"]
    AG -->|tool_calls| TN["canvas_tools\n(ToolNode — 7 Tools)"]
    TN -->|"ToolMessage + State Update"| AG
    AG -->|no tool_calls| OUT["END\n(Chat Reply + Live CanvasPanel)"]

    subgraph TOOLS["7 Focused Tools (Reuse Existing Services)"]
        T1["update_job_details"]
        T2["generate_jd_bundle"]
        T3["edit_jd_draft"]
        T4["scrape_company_branding"]
        T5["render_job_banners"]
        T6["build_export_pack"]
        T7["save_and_publish_job"]
    end
    TN --- TOOLS
```

### Why `canvas_agent` Gets a Compact State Snapshot Every Turn
Instead of stuffing huge HTML drafts or 100 messages into the prompt, `canvas_agent_node` injects a **tiny `<workspace_state>` summary** (~120 tokens):
- `job_details` (fields collected so far + which rounds remain)
- `jd_status`: `exists`, `selected_format`, `available_formats` keys, `has_unsaved_edit`
- `brand_details`: `company_name`, `logo_source`, `has_logo_file_id`, `has_logo_url`, `primary_color`
- `banner_status`: `exists`, `is_banner_stale`, `needs_new_scene`, active `color`/`font`, `scrape_attempts/2`
- `saved_job_id`: `None` or UUID *(already published)*

Result: **Zero amnesia!** The agent always knows whether a JD exists, whether `"poopins"` → `"Poppins"` was picked, whether an uploaded logo is sticky, and whether the banner is stale after a salary edit.

---

## 4. The 7 Focused Tools (Exact Contracts)

> **Critical Security Rule:** `company_id`, `user_id`, `conversation_id`, and `db` (`AsyncSession`) are **NEVER** tool arguments exposed to the LLM. They flow strictly through `RunnableConfig["configurable"]` / `InjectedState` so prompt injection can never read or write another tenant's data.

| # | Tool Name | Calls Existing Code | Key Rules & Edge Cases |
| :---: | :--- | :--- | :--- |
| **1** | `update_job_details(patch)` | `JobDetails` validation + `merge_dict` | Partial merge; explicit `None` clears optional fields; **India LPA rule** (`"3-4 lakh"` = `"3-4 LPA"`, never per month unless explicitly stated); adds optional `education` & `work_hour_flexibility` |
| **2** | `generate_jd_bundle(selected_format?)` | `get_llm()` + `CompleteJobBundle` | Generates **all 3 formats** (`MODERN_TECH`, `CORPORATE_FORMAL`, `STARTUP_STORY`), rich sections (About, Responsibilities, Skills, Education, Compensation/Flexibility, Culture), **exact 5 knockout questions**, and populated `tech_stack_badges`; enforces all 3 keys present |
| **3** | `edit_jd_draft(instruction, selected_format?)` | `get_fast_llm()` + `DiffEditResult` | Never fabricates `"Salary: Competitive"` if amount is missing; concise `DiffItem` values (no full HTML dumps); sets `is_banner_stale=True` (+ `needs_new_scene=True` for `title`/`department`/`location`) if banner exists |
| **4** | `scrape_company_branding(website_url)` | `scraper_service.scrape_company_branding()` | Hard cap `MAX_SCRAPE_ATTEMPTS = 2`; atomic brand replacement clears stale previous-site assets; **keeps `logo_file_id` (`logo_source="upload"`) sticky** if recruiter already uploaded a logo |
| **5** | `render_job_banners(...)` | `banner_service.generate_job_assets()` | Args: `branding_mode`, `brand_color_hex`, `font_family` (`max_length=50`, auto-fix typos like `"poopins"` → `"Poppins"`), `logo_source`, `use_random_color`, `regenerate_scene`. Reuses `raw_scene_file_id` on style tweaks; deletes old draft assets after new upload succeeds |
| **6** | `build_export_pack()` | `export_service.build_export_bundle()` | Always generates text-based **`whatsapp` + `x`** share links even when `job_url=None`; adds **`linkedin`** & JSON-LD `url` only when a real public job URL exists |
| **7** | `save_and_publish_job()` | Atomic SQL `ON CONFLICT` upsert | Validates non-empty JD HTML/MD; tenant-scoped `WHERE company_id == ...`; fail-closed `rowcount != 1`; **C1 safe**: deletes `raw_scene_file_id` only when tool owns DB commit |

*(Note: Zero action buttons in chat — format switching (`1`/`2`/`3` or *"corporate wala"*), edits, banner generation, export, and final save all flow through chat! Only the `📎` attach input for PDF/DOCX/Logo uploads hits the upload route first, then passes parsed text or `logo_file_id` into chat state.)*

---

## 5. Natural Questioning Rule — Max 1–2 Questions Per Turn (Zero Rigid Locks!)

Instead of dumping 3–4 questions at once or forcing 14 rigid turns, the agent talks naturally like ChatGPT:

- **Hard UX Rule:** Ask **at most 1–2 short questions per message** (randomly 1 or 2, whichever feels natural — **never** 3+ questions in one turn!).
- **Core fields (before drafting JD):** `title`, `company_name`, `location`, `seniority_level` *(plus `employment_type` & `work_arrangement` if mentioned)*.
- **Richness fields (collected naturally in 1–2 questions at a time, skip allowed):** `experience_years`, `required_skills`, `education`, `salary_range`, `soft_skills`, `company_culture`, `work_hour_flexibility`, `benefits_perks`.
- **PDF / DOCX shortcut:** If an uploaded brief already contains most fields, the agent calls `update_job_details` + `generate_jd_bundle` immediately (**0 unnecessary questions**!).
- **Eager override:** If the recruiter says *"just generate the JD now"* once core fields are present, the agent drafts immediately!

---

## 6. Persistent Tabbed Canvas (`CanvasPanel` Schema)

Replace single-mode `preview_panel_mode: "none" | "jd" | "banner"` with a **ChatGPT-Canvas-style tabbed projection** (computed on response, zero duplicated checkpoint HTML!):

```python
class CanvasPanel(BaseModel):
    active_tab: Literal["none", "jd", "banner", "export"] = "none"
    available_tabs: list[Literal["jd", "banner", "export"]] = Field(default_factory=list)
    jd: dict[str, Any] | None = None      # selected_format, available_formats, draft_jd, knockout_questions, tags, diff_preview
    banner: dict[str, Any] | None = None  # banner_url, social_image_url, banner_input, notices, is_banner_stale
    export: dict[str, Any] | None = None  # json_ld, share_links, markdown, html
```

- Whenever `generate_jd_bundle` or `edit_jd_draft` runs → `active_tab = "jd"` (and `"jd"` appears in `available_tabs`).
- Whenever `render_job_banners` runs → `active_tab = "banner"`.
- Whenever `build_export_pack` or `save_and_publish_job` runs → `active_tab = "export"`.
- **Recruiter can click between `JD` | `Banner` | `Export` tabs anytime** without interrupting the chat!
- If the recruiter edits salary while viewing `Banner`, the UI shows a subtle **`"Outdated — Update banner"`** badge (`is_banner_stale=True`) instead of locking them out!

---

## 7. Safety, Rate-Limit & Cost Controls

| Risk | How Pure Canvas Agent Protects Against It |
| :--- | :--- |
| **Infinite tool loop / runaway Groq cost** | `recursion_limit = 10` + `MAX_SCRAPE_ATTEMPTS = 2` + clear prompt rule to call 1 tool step at a time |
| **Unintended Cloudflare FLUX.2 spend** | `render_job_banners` runs **only** when recruiter explicitly asks in chat (e.g. *"banner banao"*, *"use defaults"*); style tweaks reuse `raw_scene_file_id` |
| **Accidental DB publish** | `save_and_publish_job` runs **only** when recruiter explicitly asks to save/publish in chat |
| **Cross-tenant data leak / prompt injection** | Tenant IDs & DB session injected via `RunnableConfig`, never LLM tool args; SQL `WHERE company_id = ...` + fail-closed `rowcount != 1` |
| **Checkpoint bloat** | `add_bounded_messages(MAX=24)` (never splits tool-call pairs); **zero raw PNG/PDF bytes** in checkpoints |
| **Stale `AIMessage(tool_calls)` on error** | ToolNode returns structured error JSON `{"ok": False, "error": "..."}` so the agent recovers gracefully instead of crashing the thread |
| **Local `llama_cpp` `json_schema` 500 error** | Cloud-first fallback `Groq → Gemini → Ollama → HF` already fixed in `app/core/llm.py` |
| **Banner draft survives 4–5+ days** | Dual-project Appwrite Option A (Project 1: `banners`/`social`, Project 2: `docs`/`logos`) + 14–30 day orphan TTL job (Phase 5/6) |

---

## 8. Migration Map (How Small Is the Refactor?)

| Layer | Action | Files |
| :--- | :---: | :--- |
| **Phase 1–3 Services & Models** | **Keep 98% untouched** | `config.py`, `llm.py`, `storage.py`, `parser_service.py`, `scraper_service.py`, `banner_service.py`, SQLAlchemy models |
| **Small targeted tweaks** | **~15 lines** | `job_schemas.py` (`education`, `work_hour_flexibility`), `export_service.py` (text-based `whatsapp` + `x` share links without `job_url`), `chat_schemas.py` (`CanvasPanel`) |
| **Graph Engine (`app/graphs/`)** | **Simplify dramatically** *(deletes ~500 lines of rigid routing/interrupt code!)* | `state.py` (keep `merge_dict`, `add_bounded_messages`, `build_thread_id`; drop `current_phase`/`intent` lock fields), `prompts.py` (1 crisp `CANVAS_AGENT_PROMPT` + `SYNTHESIS_PROMPT` + `DIFF_EDIT_PROMPT`), `tools.py` (7 tools), `workflow.py` (2-node `canvas_agent` ⇄ `canvas_tools`) |
| **Tests** | **Reuse schema/scraper/storage tests + update graph tests** | Keep 26 existing tests (`job_schemas`, `scraper_service`, `storage_service`); replace phase-locked graph tests with Canvas flow tests |

---

## 9. Decision Log & Remaining Question Before Coding

| Decision | Status | Why |
| :--- | :---: | :--- |
| Pure ChatGPT Canvas style (zero forced phases / `interrupt()` traps) | **✅ Locked** | Matches user's exact ChatGPT-style vision |
| Zero action buttons — 100% chat-driven (`📎` attach only for files) | **✅ Locked** | AI asks everything in chat; recruiter replies normally in chat |
| Smart Canvas (max 1–2 natural questions/turn w/ skip → JD → Banner only on request) | **✅ Locked** | Feels natural like ChatGPT; never dumps 3–4 questions at once |
| Reuse Phase 1–3 services + Dual-Project Appwrite | **✅ Locked** | Zero wasted work; drafts survive 4–5+ days |
| Persistent tabbed `CanvasPanel` (`JD` · `Banner` · `Export`) | **Proposed** | Lets user inspect any artifact anytime |
| Tenant IDs & `db` via `RunnableConfig` / `InjectedState` (never LLM args) | **Mandatory** | Prevents prompt-injection cross-tenant writes |
| **Q3 — Topic Scope:** Option A (strict recruitment-only redirect) | **✅ Locked** | Lowest token cost & focused UX; Option B (flexible HR tips helper) deferred for future |

### Status
Blueprint is **100% locked and ready** — awaiting your go-ahead before implementing any Python code.

1. Implement the lean 2-node Canvas graph (`app/graphs/`) reusing Phase 1–3 services + add `select_jd_format` (`0` extra synth cost) + update `job_schemas.py` (`education`, `work_hour_flexibility`), `export_service.py` (`whatsapp`/`x` links), and `chat_schemas.py` (`CanvasPanel`).
2. Test live end-to-end with the upgraded CLI (`scratch/chat_cli.py`).
3. Move straight to **Phase 5** (FastAPI `chat_routes.py`, `upload_routes.py`, `lifespan` `AsyncPostgresSaver`, `SELECT ... FOR UPDATE`, Alembic migration).

---

> **Ponytail Note:** Design blueprint only — **zero Python code modified**. Main risk to verify during implementation: Groq `openai/gpt-oss-120b` tool-calling reliability with 7 bound tools (`bind_tools` + `Command(update=...)` state updates inside LangGraph `ToolNode`).
