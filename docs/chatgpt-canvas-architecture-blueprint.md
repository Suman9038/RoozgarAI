# Roozgar AI — Pure ChatGPT Canvas Architecture Blueprint

**Date:** 2026-12-29  
**Status:** **✅ Implemented, Reviewed (`12/12` fixed) & Verified (`31 passed in 27.51s` via `pytest`, `LANGGRAPH_STRICT_MSGPACK=true`) — Ready for Phase 5!**  
**Visual Diagram:** [workflow_graph.png](file:///c:/CODER%20KA%20ADDA/Job%20Description%20Generator%20Using%20AI/docs/workflow_graph.png)  
**Replaces:** Rigid 13-node phase-locked HITL graph (saved on branch `feat/phase-4-langgraph-hitl`)  
**Related Docs:** [phase-4-code-review.md](file:///c:/CODER%20KA%20ADDA/Job%20Description%20Generator%20Using%20AI/docs/phase-4-code-review.md) | [phase-4-live-test-fixes.md](file:///c:/CODER%20KA%20ADDA/Job%20Description%20Generator%20Using%20AI/docs/phase-4-live-test-fixes.md)

---

## 1. Locked Product Decisions

- **Zero-Button Pure Chat + Live Canvas Viewer:** Zero forced phases, zero blocking `interrupt()` traps, and zero action buttons in chat. Only the standard `📎` attach input is used for PDF/DOCX briefs or company logos; everything else flows naturally through chat.
- **Strict Recruitment-Only Scope (Option A — Locked):** Politely redirects unrelated requests (weather, jokes, homework, general coding). *Option B (flexible HR tips helper) deferred for future.*
- **Max 1–2 Natural Questions Per Turn:** Never dumps 3–4+ questions in one message; handles typos/short answers (`"fershers"`, `"poopins"`, `"3-4 lalh"`) naturally.
- **Guided Default Flow (No Rigid Locks):**
  1. Greeting → collect core (`title`, `company_name`, `location`, `seniority_level`, `work_arrangement`, `employment_type`) + richness details (`experience_years`, `required_skills`, `education`, `salary_range`, `soft_skills`, `company_culture`, `work_hour_flexibility`, `benefits_perks`) — skip / PDF fast-path allowed!
  2. Rich **3-format JD** + **EXACT 5 knockout questions** + tags open on **Canvas `JD` tab**; user replies `1`/`2`/`3`, asks edits, or views exact saved knockout Q&As.
  3. After JD confirmed → **3 branding options** asked in chat *(URL scrape / logo upload / skip defaults)*.
  4. Color/font confirmation → **Asset A + Asset B** render on **Canvas `BANNER` tab** (supports `scene_hint` custom vibe, `use_random_color`, sticky uploaded logo, `logo_source` switch).
  5. After banner approved (or explicitly skipped) → **Export pack** (`JSON-LD` + `WhatsApp`/`X` links, `+ LinkedIn` if public job URL) opens on **Canvas `EXPORT` tab**.
  6. Final step → **`save_and_publish_job`** (`as_draft=true` to resume later, or `as_draft=false` to publish `CONFIRMED`).
- **Cloud-First LLM Chain:** `Groq (openai/gpt-oss-120b) → Gemini (gemini-3.1-flash-lite) → Ollama → HF (llama_cpp)`. *(Live benchmark proved local 2B CPU `llama_cpp` times out `>180s` on heavy `CompleteJobBundle`, so keep it optional for non-blocking short tasks like Phase 5 sidebar titles.)*
- **Dual-Project Appwrite (Option A):** Project 1 (`banners`, `social`) + Project 2 (`docs`, `logos`) routed automatically by category/`file_id` prefix. Draft previews survive **4–5+ days** offline!

---

## 2. Actual Working Workflow (Mermaid)

```mermaid
flowchart LR
    U["Recruiter Chat\n(or 📎 PDF/DOCX/Logo)"] --> API["FastAPI Route (Phase 5)\nAuth + Tenant Lock + DB Session"]
    API --> AG["canvas_agent_node\n• assert_tenant_scope()\n• Compact <workspace_state>\n• parsed_doc_text[:12000]\n• Groq -> Gemini -> Ollama -> HF"]

    AG -->|tool_calls| TN["canvas_tools (ToolNode — 8 Tools)\nInjectedState + InjectedToolCallId\n+ RunnableConfig (never LLM args)"]
    TN -->|ToolMessage + Command update| AG
    AG -->|no tool_calls| OUT["END\nNatural Reply + build_canvas_panel(state)"]

    subgraph T["8 Implemented Tools (app/graphs/tools.py)"]
        T1["1. update_job_details"]
        T2["2. generate_jd_bundle"]
        T3["3. select_jd_format"]
        T4["4. edit_jd_draft"]
        T5["5. scrape_company_branding"]
        T6["6. render_job_banners"]
        T7["7. build_export_pack"]
        T8["8. save_and_publish_job"]
    end
    TN --- T

    OUT --> CP["CanvasPanel (Right Side)\nJD | BANNER | EXPORT"]
```

---

## 3. Implemented Files & Exact Tool Contracts

### Files Updated in Canvas Phase
| File | What Changed |
| :--- | :--- |
| [job_schemas.py](file:///c:/CODER%20KA%20ADDA/Job%20Description%20Generator%20Using%20AI/app/schemas/job_schemas.py) | Added optional `education` & `work_hour_flexibility` to `JobDetails` (`job_details_json` JSONB — zero migration needed) |
| [chat_schemas.py](file:///c:/CODER%20KA%20ADDA/Job%20Description%20Generator%20Using%20AI/app/schemas/chat_schemas.py) | Added tabbed `CanvasPanel(active_tab, available_tabs, jd, banner, export)` on `ChatResponse` (kept `PreviewPanel` compatible) |
| [export_service.py](file:///c:/CODER%20KA%20ADDA/Job%20Description%20Generator%20Using%20AI/app/services/export_service.py) | Generates text-based `whatsapp` & `x` share links even when `job_url=None` (`linkedin` only with valid public URL) |
| [banner_schemas.py](file:///c:/CODER%20KA%20ADDA/Job%20Description%20Generator%20Using%20AI/app/schemas/banner_schemas.py) | Added `logo_source`, `use_random_color`, `font_family max_length=50`, and `scene_hint max_length=250` |
| [banner_service.py](file:///c:/CODER%20KA%20ADDA/Job%20Description%20Generator%20Using%20AI/app/services/banner_service.py) | Universal industry-accurate prompt receiving `company_name`, `skills`, and `scene_hint` (zero hardcoded role dicts; plain color words) |
| [state.py](file:///c:/CODER%20KA%20ADDA/Job%20Description%20Generator%20Using%20AI/app/graphs/state.py) | `active_tab`, `add_bounded_messages(24)`, `merge_dict`, `build_thread_id` (dead imports removed) |
| [prompts.py](file:///c:/CODER%20KA%20ADDA/Job%20Description%20Generator%20Using%20AI/app/graphs/prompts.py) | `CANVAS_AGENT_PROMPT` (guided flow, 1–2 Qs/turn, Option A, `work_arrangement` rule, LPA rule, `scene_hint`, honest `403`, `as_draft`), rich `SYNTHESIS_PROMPT` (5 knockouts), concise `DIFF_EDIT_PROMPT` |
| [tools.py](file:///c:/CODER%20KA%20ADDA/Job%20Description%20Generator%20Using%20AI/app/graphs/tools.py) | 8 tenant-safe tools returning `Command(update=...)` + all `/ponytail-review` fixes (`12/12`) |
| [nodes.py](file:///c:/CODER%20KA%20ADDA/Job%20Description%20Generator%20Using%20AI/app/graphs/nodes.py) | Lean ~105-line `canvas_agent_node` (compact `<workspace_state>` incl. `knockout_questions`, `parsed_doc_text[:12000]`, LLM outage guard) |
| [workflow.py](file:///c:/CODER%20KA%20ADDA/Job%20Description%20Generator%20Using%20AI/app/graphs/workflow.py) | 2-node `StateGraph` + `build_canvas_panel()` + `create_postgres_checkpointer()` |
| [test_langgraphs_services.py](file:///c:/CODER%20KA%20ADDA/Job%20Description%20Generator%20Using%20AI/tests/test_langgraphs_services.py) | Comprehensive Canvas tool & end-to-end 2-node `ToolNode` tests (`31/31` total pytest passing) |

### The 8 Implemented Tools (`app/graphs/tools.py`)
1. **`update_job_details`** — Partial merge, validates salary bounds, `clear_fields` clears `salary_range` + `min_salary`/`max_salary` & `key_responsibilities`, returns `missing_core_fields` & `missing_recommended_fields`.
2. **`generate_jd_bundle`** — Requires core fields; enforces **3 formats** + **EXACT 5 knockout questions**; retries **only** on `(ValidationError, ValueError)` (never stalls on timeouts); clears stale `export_bundle`.
3. **`select_jd_format`** — `0` LLM calls; switches Canvas format tab; warns on unsaved earlier edit; clears stale `export_bundle`.
4. **`edit_jd_draft`** — Normalized validated diff edit; flags `is_banner_stale` (+ `needs_new_scene` for `title`/`department`/`location`); clears stale `export_bundle`.
5. **`scrape_company_branding`** — IP-pinned SSRF-safe; `MAX_SCRAPE_ATTEMPTS = 2`; **never leaks default `BrandPalette` on `HTTP 403`/`is_scraped=False`**; keeps uploaded `logo_file_id` (`logo_source="upload"`) sticky!
6. **`render_job_banners`** — Validates `BannerToolInput` + logo switch; `use_random_color` skips scraped palette; `scene_hint` forces fresh scene with recruiter's vibe; reuses `raw_scene_file_id` on style tweaks; cleans replaced draft files; clears stale `export_bundle`.
7. **`build_export_pack`** — Merges live `state["job_details"]` over `bundle["job_details"]`; works **with or without banner**; returns `json_ld` (no fake homepage `url`) + `whatsapp` & `x` links.
8. **`save_and_publish_job(as_draft=False)`** — Fail-closed tenant scope + `conversation_id` UUID check + non-empty HTML/MD guard + blocks silent `COMPLETED → DRAFT` downgrade + always builds fresh `export_bundle` on publish + SQL `ON CONFLICT ... WHERE company_id == ...` + fail-closed `rowcount != 1` + **C1-safe** `owns_transaction` post-commit `raw_scene_file_id` cleanup *(never deletes `raw_scene` on `as_draft=True`!)*.

---

## 4. Safety & Reliability Summary (All Verified)

- **Multi-tenant security:** `company_id`, `user_id`, `conversation_id`, and `db` come strictly from `RunnableConfig["configurable"]` / `InjectedState` (never LLM tool args).
- **Checkpoint hygiene:** `add_bounded_messages(24)` never splits tool-call pairs; zero raw PNG/PDF bytes stored; `LANGGRAPH_STRICT_MSGPACK=true` passes with zero warnings.
- **No stale drift:** Every JD/format/banner update clears `export_bundle=None`; publish always rebuilds export from merged live `job_details`.
- **Test baseline:** `python -m pytest -v -W error::DeprecationWarning` → **`31 passed in 27.51s`** (15 job schemas + 5 Canvas graph + 8 scraper + 3 dual-project storage).

---

## 5. Phase 5 Handoff Checklist (What's Next)

Yes — **100% ready to start Phase 5!** Remaining items to wire:

1. **FastAPI Lifespan (`app/main.py`):**
   - Set `asyncio.WindowsSelectorEventLoopPolicy()` on Windows Python 3.12.
   - Initialize `AsyncPostgresSaver` once via `create_postgres_checkpointer()` and compile `build_recruiter_graph(checkpointer=saver)` onto `app.state`.
2. **Auth Routes & Services:** Finish reviewing/wiring untracked `app/auth/auth_routes.py` & `app/auth/auth_services.py`.
3. **Chat Route (`POST /api/v1/chat`):**
   - Verify JWT + `Conversation` tenant/user ownership (`SELECT ... FOR UPDATE` per-conversation concurrency lock!).
   - Pass `configurable={"thread_id": build_thread_id(company_id, conv_id), "company_id": ..., "user_id": ..., "db": db}`.
   - Return `canvas: build_canvas_panel(state)` + `bot_message` + synced `Conversation.current_phase`.
   - **If caller owns DB tx (`db.in_transaction() == True`):** delete `raw_scene_file_id` **after** `await db.commit()` succeeds (C1 contract!).
   - Optional: pass `JobRecord.created_at` into export once persisted.
4. **Upload Route (`POST /api/v1/upload`):**
   - PDF/DOCX → `parser_service` → Appwrite Project 2 (`docs`) → pass `parsed_doc_text` into graph state.
   - Logo image → Appwrite Project 2 (`logos`) → update `brand_details: {"logo_file_id": id, "logo_source": "upload"}` (delete previous `logo_file_id` if replacing).
5. **Job / Conversation CRUD Routes + Alembic Migration:**
   - Generate Alembic migration covering `job_banners` new columns (`social_image_url`, `social_file_id`, `social_scene_prompt`).
   - Optional: `GET /api/v1/jobs`, `PATCH /api/v1/jobs/{id}`, `GET /api/v1/conversations`.
6. **Phase 5/6 Ops & Integration Tests:**
   - 14–30 day Appwrite orphan TTL cleanup job (uses `Query.equal('folder', ['social/'])` **with trailing slash**; 7d for `raw_scene`, cleans dropped `SKIP` logos / partial Asset B failures).
   - Live `AsyncPostgresSaver` startup/resume/shutdown test + real SQL rollback test.
   - Optional: background sidebar conversation title generator using local `HF` (`~6` tokens) with Groq fallback.
   - Infra: container egress firewall rules (defense-in-depth alongside IP-pinned scraper).

---

> **Ponytail Note:** Doc updated to match exact implemented code (`31/31` pytest verified). Recommend committing current changes to a new branch (`git checkout -b feat/phase-4-canvas-agent`) before starting Phase 5!
