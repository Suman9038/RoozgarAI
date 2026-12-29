# Lean Backend Production Implementation Plan
**Project**: Roozgar AI — Job Description Generator Using AI  
**Focus**: Backend-First Implementation (Zero Over-Engineering, Minimal Token Consumption)  
**Methodology**: Senior Architecture, Database Architecture, Senior Backend, Postgres Best Practices, LangGraph, & Ponytail  
**Document Location**: `docs/backend-production-implementation-plan.md`  
**Complemented By**: `docs/roozgar-ai-recruiter-platform-readme.md` (Multi-Tenant Recruiter Workspace Extensions)

---

## 1. Executive Scope Refinement: The Lean Mandate

Following the **Ponytail** and **Senior Architect** principles (*"The best code is the code never written"*), we have stripped out all speculative, costly, and complex subsystems that are not required for the core business value:

### 1.1 What Has Been Eliminated (Scope Reduction)
1. ❌ **No Audio & Video Processing**: Dropped FFmpeg, MoviePy, Whisper transcription, and media pipelines. Recruiters provide role requirements via natural chat or uploaded documents (PDF/DOCX).
2. ❌ **No Celery Background Queues**: Text parsing, LLM calls, scraping, and PIL image generation run asynchronously within native FastAPI `asyncio`. *(Redis is used strictly as a lightweight JWT JTI blocklist & email cooldown cache.)*
3. ❌ **No Paid Meta Ads Targeting Subsystem**: Dropped Meta Graph API campaign structures, ad set budgets, and `TargetProfile` table.
4. ❌ **No SQLite Runtime Fallback**: Pure **PostgreSQL (`postgresql+asyncpg`)** with native `JSONB`, `Uuid(as_uuid=True)`, `DateTime(timezone=True)`, and `BigInteger Identity` columns.
5. ❌ **Deferred Post-MVP Modules**: `Admin`, `Subscription`, `AuditLog`, and `JobTemplate` models/schemas are deferred until core recruiter workflows are live.

### 1.2 What Remains: The Core Production Backend
1. 🤖 **Single Autonomous Recruiter AI Agent**: Strict domain guardrails (politely rejects non-recruitment queries like weather or trivia).
2. 💬 **Guided 5-Phase Conversational Flow** (`GREETING` ➔ `QUESTIONING` ➔ `PREVIEW` ➔ `BANNER` ➔ `COMPLETED`):
   * **GREETING**: Conversational onboarding with role detection.
   * **QUESTIONING**: Step-by-step role questions OR instant PDF/DOCX brief extraction.
   * **PREVIEW**: Generates 3 selectable JD formats (`MODERN_TECH`, `CORPORATE_FORMAL`, `STARTUP_STORY`) + live conversational diff edits.
   * **BANNER**: Scrapes company website URL for brand logo and hex colors (with fallback to direct logo upload), then generates a 1200x630 social card in ~20ms using Python Pillow (PIL).
   * **COMPLETED**: Outputs Google for Jobs Schema.org JSON-LD, clean Markdown/HTML, and 1-click social share links.
3. ⚡ **Zero-Cost LLM Router (`app/core/llm.py`)**: LangChain native `.with_fallbacks()` chain with priority **Groq (`llama-3.3-70b-versatile`) ➔ Ollama (`llama3.2` / `qwen2.5-coder:1.5b`) ➔ Google Gemini (`gemini-2.5-flash`)**.
4. 🏢 **Multi-Tenant PostgreSQL Layer (8 Core Models)**: Clean shared-schema multi-tenancy (`User`, `Company`, `CompanyMember`, `CompanyInvitation`, `Conversation`, `Message`, `JobRecord`, `JobBanner`) managed via Poetry (`pyproject.toml`).

---

## 2. Token Consumption & Performance Optimization Strategy

To prevent hitting free-tier Rate Limits and keep latency under 1.5 seconds per turn:

```
┌────────────────────────────────────────────────────────────────────────┐
│                   TOKEN PRUNING ARCHITECTURE                           │
├────────────────────────────────────────────────────────────────────────┤
│ 1. State Distillation: Extracted fields are stored in a structured     │
│    `job_details` dictionary. The LLM does NOT re-read the entire chat. │
│ 2. Windowed Chat History: Only the system prompt + active job_details  │
│    + the last 2 user turns are passed to the model.                    │
│ 3. Fast/Default LLM Split: `get_fast_llm()` (temp 0.1) handles intent  │
│    routing and slot extraction; `get_llm()` (temp 0.7) writes the JD.  │
│ 4. Token Reduction Result: ~75% fewer tokens per conversation turn!    │
└────────────────────────────────────────────────────────────────────────┘
```

---

## 3. Multi-Tenant PostgreSQL Architecture (8 Core Models)

Applying `database-architect`, `database-schema-designer`, and `postgres-best-practices`, the database uses 8 focused PostgreSQL tables with strict FK indexes, composite indexes, and tenant isolation:

```mermaid
erDiagram
    USERS ||--o{ COMPANY_MEMBERS : "has memberships"
    COMPANIES ||--o{ COMPANY_MEMBERS : "includes members"
    COMPANIES ||--o{ COMPANY_INVITATIONS : "sends invitations"
    USERS ||--o{ COMPANY_INVITATIONS : "invited_by"
    USERS ||--o{ CONVERSATIONS : "starts"
    COMPANIES ||--o{ CONVERSATIONS : "owns (RESTRICT)"
    CONVERSATIONS ||--o{ MESSAGES : "contains (CASCADE)"
    CONVERSATIONS ||--o| JOB_RECORDS : "produces (CASCADE)"
    COMPANIES ||--o{ JOB_RECORDS : "owns (RESTRICT)"
    USERS ||--o{ JOB_RECORDS : "created_by (RESTRICT)"
    JOB_RECORDS ||--o| JOB_BANNERS : "has card (CASCADE)"

    USERS {
        uuid id PK
        string full_name
        string email UK "Indexed, normalized"
        string password_hash
        string profile_image
        boolean is_verified
        boolean is_active
        timestamptz last_login_at
        timestamptz created_at
        timestamptz updated_at
    }

    COMPANIES {
        uuid id PK
        string name "Indexed"
        string slug UK "Indexed"
        string website_url
        string logo_url
        string industry
        string company_size
        text description
        string linkedin_url
        string location
        string status "PENDING | ACTIVE | SUSPENDED | REJECTED"
        timestamptz created_at
        timestamptz updated_at
    }

    COMPANY_MEMBERS {
        uuid id PK
        uuid user_id FK "CASCADE, Indexed"
        uuid company_id FK "CASCADE, Indexed, UK(company_id, user_id)"
        string role "OWNER | ADMIN | HR_MANAGER | RECRUITER | VIEWER"
        string status "ACTIVE | INACTIVE"
        timestamptz joined_at
        timestamptz created_at
        timestamptz updated_at
    }

    COMPANY_INVITATIONS {
        uuid id PK
        uuid company_id FK "CASCADE, Indexed"
        uuid invited_by FK "SET NULL, Indexed"
        string email "Indexed"
        string role
        string token_hash UK
        string status "PENDING | ACCEPTED | EXPIRED | REVOKED"
        timestamptz expires_at
        timestamptz accepted_at
        timestamptz created_at
        timestamptz updated_at
    }

    CONVERSATIONS {
        uuid id PK
        uuid user_id FK "RESTRICT, Indexed"
        uuid company_id FK "RESTRICT, Indexed"
        string current_phase "GREETING | QUESTIONING | PREVIEW | BANNER | COMPLETED"
        boolean is_active
        jsonb metadata_json
        timestamptz created_at
        timestamptz updated_at
    }

    MESSAGES {
        bigint id PK "GENERATED ALWAYS AS IDENTITY"
        uuid conversation_id FK "CASCADE, Indexed"
        string sender "USER | ASSISTANT | SYSTEM"
        text content
        string phase
        jsonb attachments_json
        timestamptz created_at
        timestamptz updated_at
    }

    JOB_RECORDS {
        uuid id PK
        uuid conversation_id FK "UNIQUE, CASCADE"
        uuid company_id FK "RESTRICT, Indexed"
        uuid created_by FK "RESTRICT, Indexed"
        string title "Indexed"
        string department
        string company_name "Indexed"
        string location
        string work_arrangement "REMOTE | HYBRID | ONSITE"
        string employment_type "FULL_TIME | PART_TIME | CONTRACT | INTERNSHIP"
        string seniority_level "ENTRY | JUNIOR | MID | SENIOR | LEAD | EXECUTIVE"
        string salary_range
        string selected_format "MODERN_TECH | CORPORATE_FORMAL | STARTUP_STORY"
        text job_description_html
        text job_description_md
        jsonb job_details_json
        jsonb knockout_criteria_json
        jsonb tags_json
        string status "DRAFT | CONFIRMED | PUBLISHED | ARCHIVED"
        timestamptz created_at
        timestamptz updated_at
    }

    JOB_BANNERS {
        uuid id PK
        uuid job_id FK "UNIQUE, CASCADE"
        string banner_url "Asset A: Dashboard card URL (Appwrite banners/)"
        string local_path "Asset A: Appwrite file_id / path"
        string social_image_url "Asset B: Social post URL (nullable, Appwrite social/)"
        string social_file_id "Asset B: Appwrite file_id for cleanup (nullable)"
        text social_scene_prompt "Asset B: Generated FLUX scene prompt (nullable)"
        string primary_brand_color
        string font_family
        string layout_style
        int width "1200"
        int height "630"
        timestamptz created_at
        timestamptz updated_at
    }
```

---

## 4. Phase-Wise Backend Implementation Plan

```
   Phase 1                Phase 2               Phase 3               Phase 4               Phase 5
┌────────────┐        ┌────────────┐        ┌────────────┐        ┌────────────┐        ┌────────────┐
│ Foundation │───────►│ Database & │───────►│ Domain &   │───────►│ LangGraph  │───────►│ FastAPI    │
│ & Core LLM │        │ Schemas    │        │ Auth Svcs  │        │ State Flow │        │ Routes     │
└────────────┘        └────────────┘        └────────────┘        └────────────┘        └────────────┘
   [DONE]               [DONE]               [IN PROGRESS]        [PENDING]             [PENDING]
```

---

### Phase 1: Foundation, Poetry Dependencies & Core LLM Engine *(Implemented)*
*Goal: Set up environment config, structured logging, and the multi-provider LLM fallback router.*

* **Step 1.1: Dependencies (`pyproject.toml` via Poetry)**
  * ✅ Installed: `fastapi`, `uvicorn`, `pydantic`, `pydantic-settings`, `python-dotenv`, `sqlalchemy`, `asyncpg`, `greenlet`, `email-validator`, `langchain-core`, `langgraph`, `langchain-groq`, `langchain-ollama`, `langchain-google-genai`, `passlib[bcrypt]`, `itsdangerous`, `pyjwt`, `fastapi-mail`, `jinja2`, `redis`, `pypdf`, `python-docx`, `pillow`, `appwrite`.
  * ⏳ Remaining for Phase 3.4 / Phase 5: `scrapling`, `httpx` (explicit pin in `pyproject.toml`), `alembic`, `python-multipart`.
* **Step 1.2: Environment Configuration (`app/core/config.py`)** ✅ Done
  * Reads `.env` with Pydantic `BaseSettings`: LLM keys/models, `DATABASE_URL`, `LOCAL_REDIS_URL`, JWT settings, SMTP `MAIL_*` + `VERIFICATION_URL`, `APPWRITE_*` storage credentials, and `CLOUDFLARE_ACCOUNT_ID` / `CLOUDFLARE_WORKER_API_TOKEN` (+ optional `CLOUDFLARE_IMAGE_MODEL` when Asset B is wired).
* **Step 1.3: Multi-Provider LLM Router (`app/core/llm.py`)** ✅ Done
  * Uses LangChain `.with_fallbacks()`: **Groq ➔ Ollama ➔ Gemini**.
  * Exposes `get_llm()` (temp `0.7`) and `get_fast_llm()` (temp `0.1`) cached singletons plus `LLMModels`.
* **Step 1.4: Structured Logging & Exceptions (`app/core/logger.py`, `app/core/exceptions.py`)** ✅ Done
  * Rotating JSON file logs + centralized `RoozgarAIException` handlers registered in `app/main.py`.

---

### Phase 2: PostgreSQL Layer, Models & Pydantic v2 Schemas *(✅ Done)*
*Goal: Implement data contracts and the 8 multi-tenant PostgreSQL persistence models.*

* **Step 2.1: PostgreSQL Engine & Sessions (`app/core/database.py`)** ✅ Done
  * Async SQLAlchemy 2.0 engine (`postgresql+asyncpg`) with connection pooling (`pool_size=10`, `max_overflow=10`, `pool_pre_ping=True`).
  * `AsyncSessionLocal` (`async_sessionmaker`) and `get_db` FastAPI dependency.
* **Step 2.2: SQLAlchemy 2.0 Models (`app/models/`)** ✅ Done
  * `base.py`: `Base(DeclarativeBase)`, `TimestampMixin` (`timestamptz`), `JSONType = JSONB`.
  * Tenant & Identity: `user.py` (`User`), `company.py` (`Company`), `company_member.py` (`CompanyMember`), `company_invitation.py` (`CompanyInvitation`).
  * Core AI & Jobs: `conversation.py` (`Conversation`), `message.py` (`Message`), `job_record.py` (`JobRecord`), `job_banner.py` (`JobBanner`).
  * `__init__.py`: Centralized metadata export for Alembic and services.
* **Step 2.3: Pydantic v2 Schemas (`app/schemas/`)** ✅ Done
  * `base_schema.py`: `BaseResponseSchema` (`from_attributes=True`).
  * `enums.py`: `PhaseEnum`, `JDFormatEnum`, `WorkArrangementEnum`, `EmploymentTypeEnum`, `SeniorityLevelEnum`, `MediaTypeEnum`, `UserStatusEnum`, `CompanyStatusEnum`, `CompanyRoleEnum`, `InvitationStatusEnum`, `JobStatusEnum`, `SenderEnum`.
  * Auth & Tenancy: `auth_schemas.py`, `user_schemas.py`, `company_schemas.py`, `company_members_schemas.py`, `invitation_schema.py`.
  * Core JD Flow: `job_schemas.py` (including `JobRecordCreate`), `chat_schemas.py`, `banner_schemas.py`.

---

### Phase 3: Security, Storage & Domain Services *(🚧 In Progress)*
*Goal: Implement auth/RBAC, safe local storage, document parsing, SSRF-hardened AI scraper tool, Pillow banner rendering, and SEO export.*

* **Step 3.1: Auth, Security, Mail & Redis (`app/auth/`, `app/core/redis.py`, `app/core/mail.py`, `docker-compose.yml`)** *(🚧 Partial)*
  * ✅ Done: `app/auth/utils.py` (`passlib[bcrypt]` 72-byte safe hashing, PyJWT access/refresh tokens, `itsdangerous` verification & reset tokens), `app/auth/dependencies.py` (`TokenBearer`, `AccessTokenBearer`, `RefreshTokenBearer`, `get_current_user`, `get_verified_user`, `get_current_membership`, `RoleChecker`), `app/core/redis.py` (JTI blocklist with TTL + email cooldown), `docker-compose.yml` (`redis:7-alpine`), `app/core/mail.py` + `app/templates/` (`base_email.html`, `verify_email.html`, `welcome.html`, `password_reset.html`).
  * ✅ Done (`app/services/permission_service.py`): Fine-grained tenant isolation & RBAC checks ready for routes (`can_read_job`, `can_create_job`, `can_modify_job`, `can_manage_conversation`, `can_manage_members`, `can_assign_role` preventing privilege escalation and last-owner removal).
  * ⏳ Pending (Routes & Auth Service): `app/auth/auth_services.py` (with `asyncio.to_thread` for bcrypt) & `app/auth/auth_routes.py`.
* **Step 3.2: Appwrite Compact Storage (`app/core/storage.py`)** ✅ Done
  * Uses the official **`appwrite`** Python SDK (`Client`, `Storage`, `InputFile`, `folder=category`) wrapped with `asyncio.to_thread` so sync SDK calls never block the FastAPI event loop.
  * Organizes the single 2 GB free-tier bucket into virtual folders (`banners`, `social`, `logos`, `docs`) with prefixed `file_id`s.
  * Auto-converts images (`.png`/`.jpg`/`.webp`) to **WebP (`quality=78`, max `1200px`)** and losslessly compresses PDF streams (`pypdf`) and DOCX ZIPs (`compresslevel=9`) before upload.
* **Step 3.3: Document Parser (`app/services/parser_service.py`)** ✅ Done
  * OOP strategy pattern (`BaseDocumentParser`, `PdfDocumentParser`, `DocxDocumentParser`, `DocumentParserService`) with magic-byte checks, 5MB/30-page/15k-char caps, and non-blocking `asyncio.to_thread` parsing via `pypdf` and `python-docx`.
* **Step 3.4: SSRF-Safe Website Branding AI Scraper Tool (`app/services/scraper_service.py` + `app/graphs/tools.py`)** ✅ Done
  * *(Design doc: [phase-3-4-scraper-tool-guide.md](file:///c:/CODER%20KA%20ADDA/Job%20Description%20Generator%20Using%20AI/docs/phase-3-4-scraper-tool-guide.md))*
  * **Stack**: Lean `httpx` + `scrapling.parser.Selector` (0 extra LLM tokens, ~200–600ms, zero Playwright/Chromium bloat; `scrapling[fetchers]` optional later if 403/Cloudflare sites spike).
  * **SSRF Guard (`validate_safe_url`)**: `http`/`https` only, DNS preflight rejecting private/loopback/link-local/reserved IPs, `follow_redirects=False` with manual redirect IP re-checks (max 3 hops), `8s` timeout, `2MB` cap.
  * **Extraction & Fallback**: Extracts company name, logo URL, `BrandPalette` hex colors (`theme-color` / CSS vars), and fonts into `BrandDetails`; returns `BrandDetails(is_scraped=False)` cleanly on errors so chatbot asks for logo upload.
  * **AI Tool Binding (`app/graphs/tools.py`)**: Wraps `scrape_company_branding` as a `@tool` (`args_schema=ScrapeBrandingInput`) returning compact JSON (~120 tokens, never raw HTML) for LangGraph `banner_node` (`bind_tools` + `ToolNode`).
* **Step 3.5: Dual Visual Asset Generator (`app/services/banner_service.py`)** ✅ Done *(UX Polish Design Added Below)*
  * Produces **two distinct visual outputs** per job to match the Recruiter Dashboard vs. Social Sharing UX (`generate_job_assets()` runs both concurrently via `asyncio.gather`):
  1. **Asset A — Recruiter Dashboard Banner (`1200x630` via Pillow)** ✅ Done:
     * Uses company brand color (hex or common color name) with random `colorsys` HSV accent fallback, buttonless layout (no `"Apply Now →"`), vectorized gradient, crisp geometric markers, logo compositing, 2-line title wrap, multi-row skill pills, **direct on-demand Google Fonts `.ttf` fetching** (no `C:/Windows/Fonts` or `app/assets/fonts/` bloat; L1 memory + L2 OS temp cache), and Appwrite `banners` WebP upload.
  2. **Asset B — Social Media Post Image (Cloudflare Workers AI `@cf/black-forest-labs/flux-2-klein-4b` + Pillow Overlay)** ✅ Done:
     * Uses **`multipart/form-data`** (`prompt`, `width="1024"`, `height="576"`, no `steps`) via async `httpx.AsyncClient(timeout=60.0)` and uploads compressed WebP to Appwrite `social` folder (`storage_service.upload_file(..., category="social")`).
     * Prompt pipeline: `expand_visual_scene()` passes full job context (`job_title`, `department`, `location`, `work_arrangement`, `brand_color`) to `get_fast_llm().ainvoke(...)` (fixes typos like `"Delhivery"` → `"Delivery"`, matches explicit gender naturally, picks 1 matching industry attire/props/environment) ➔ `build_social_prompt()` (editorial `85mm f/2.0`, vibrant colors, right-half subject, left-half negative space, no text/signs/banners/placards) ➔ Pillow vibrant scrim (`[210, 12, 225, 48]`) + `WE ARE HIRING` pill + Logo + Company Name + Job Title + Location + chosen `font_family`.
     * Graceful fallback: returns `None` on Cloudflare error/timeout so Asset A dashboard banner always succeeds.
     * `app/core/config.py` (`CLOUDFLARE_IMAGE_MODEL`), `app/models/job_banner.py` (`social_image_url`, `social_file_id`, `social_scene_prompt`), and `app/schemas/banner_schemas.py` (`BannerResponse`) updated. *(Pending Phase 5: Alembic migration for the 3 new nullable columns.)*

* **Step 3.5.1: Autonomous Agent Branding UX & Edge-Case Resolution Design** ✅ Done
  * **Core Principle (`ponytail` + Zero Extra LLM Calls)**: The LangGraph `banner_node` Agent *already* interprets the recruiter's message — let the Agent normalize free-text **colors**, **fonts**, and **partial scrape results** inside its structured tool schema before calling `banner_service`, instead of letting code silently fall back to ugly defaults!
  * **1. Unknown Color Fix (`"warm coral"`, `"Google blue"`, `"pastel mint"`, `"royal gold"`)**:
    * Do NOT rely on a hardcoded Python `_COLOR_NAME_MAP` dict for UX.
    * **Solution**: Define the agent tool argument as `brand_color_hex: str` (`pattern=r"^#[0-9A-Fa-f]{6}$"`). The LLM already knows virtually every color name & brand color (`"Google blue"` → `#4285F4`, `"warm coral"` → `#FF6F61`, `"mint"` → `#3EB489`) at **zero extra LLM cost**.
    * **Contrast Guard (Pending Tiny Addition in `banner_service.py`)**: If the recruiter gives an extreme color (e.g. `#FFFFFF` white or `#000000` black), compute relative luminance and auto-tune badge/border/pill contrast so text never becomes invisible.
    * **Ambiguous Input**: Only ask a follow-up if the user gives something meaningless (e.g. `"nice color"` → offer 4 quick color chips + allow any color name/hex).
  * **2. Unknown / Uninstalled Font Fix (`"Poppins"`, `"Montserrat"`, `"Playfair Display"`, `"fancy font"`)**:
    * Websites use multiple fonts, so **scraping will NOT reliably pick the banner font** — the Agent always asks for Font style with **4–5 guaranteed options** (`Modern Sans`, `Classic Serif`, `Tech Mono`, `Clean Friendly`).
    * **Zero Repo Bloat — Direct Internet Font Fetch (`✅ Done` in `banner_service.py`)**:
      * Replaced OS font scanning (`C:/Windows/Fonts` / `app/assets/fonts/`) with direct on-demand `.ttf` fetching from **Google Fonts CSS2 API** (`https://fonts.googleapis.com/css2?family=<Name>:wght@400;700&display=swap` via `httpx.AsyncClient` with `User-Agent: Mozilla/5.0`, SSRF allowlist strictly to `https://fonts.gstatic.com`, max `2 MB`, `5s` timeout, sanitized slug).
      * Loads straight into Pillow via `ImageFont.truetype(io.BytesIO(ttf_bytes), size)` with **L1 in-memory dict cache (`_FONT_MEMORY_CACHE`) + L2 OS temp dir cache (`tempfile.gettempdir() / "roozgar_fonts"`)** — **0 files committed in Git, identical fonts on Windows & Linux Docker!**
      * **On `Skip` / Random**: Picks randomly from `_RANDOM_GOOGLE_FONTS` (`Inter`, `Poppins`, `DM Sans`, `Outfit`, `Space Grotesk`) and resolves color + font **once** inside `generate_job_assets()` so Asset A & B always match.
      * **Color Strategy (No Search Tool Needed)**: From URL → Phase 3.4 `scrape_company_branding`; from chat name (e.g., `"Google blue"`, `"warm coral"`) → LLM resolves directly to `brand_color_hex` (`^#[0-9A-Fa-f]{6}$`); on `Skip` → existing `colorsys.hsv_to_rgb(...)` random vibrant accent.
      * **Graceful Fallback**: Proprietary/paid fonts not on Google Fonts (e.g. `"Google Sans"`, `"Circular"`) fall back cleanly to Google Fonts `"Inter"` (or Pillow default if offline) + honest `font_notice` telling the recruiter.
  * **3. Complete Autonomous Agent Flow (All 8 Edge Cases Covered)**:
    | # | Scenario / User Action | Agent Behavior & Response |
    | :---: | :--- | :--- |
    | **1** | **Skip** | Immediately renders Asset A + Asset B with smart defaults (no logo → diamond icon, random curated color, `Modern Sans`). |
    | **2** | **Scrape URL — Full Success** | Confirms extracted items (*"Found Google logo & `#4285F4`"*), asks **only Font style** (4 option chips + free-text). |
    | **3** | **Scrape URL — Partial Success** (e.g. logo found, no color; or color found, no logo) | Locks what succeeded (never re-asks!). Prompts **only the missing field** + Font in **1 single turn** to save tokens. |
    | **4** | **Scrape URL — Failed / Blocked** (403/timeout/SSRF) | Switches cleanly to Upload path (*"Couldn't read that site automatically — upload your logo, share color/font, or say Skip"*). |
    | **5** | **Upload Logo Directly** | Saves compressed WebP to Appwrite `logos/`, asks **Color + Font in 1 single turn** with chips + free-text option. |
    | **6** | **Unknown Color Name** (`"Google blue"`, `"warm coral"`) | Agent converts to `#RRGGBB` inside tool call + echoes chosen color name/hex; contrast guard protects readability. |
    | **7** | **Unknown / Unbundled Font** (`"Montserrat"`, `"stylish serif"`) | Agent picks closest supported font from the 4-font style set and **transparently informs the recruiter**. |
    | **8** | **Post-Preview Tweak** (*"make it emerald + serif"*) | **Smart Partial Re-Render**: Re-renders **ONLY Asset A (Pillow ~20ms)** + **Asset B Pillow overlay** (reusing cached Cloudflare raw scene bytes!) when only color/font/logo changes — regenerates Cloudflare FLUX.2 **only** when role/location/scene changes or user asks *"regenerate image"*. Saves API quota & latency! |
* **Step 3.6: SEO & Organic Export Service (`app/services/export_service.py`)** ✅ Done *(Pure Python stdlib — 0 new deps, 0 LLM calls, <2ms)*
  * **Purpose (Why We Need It vs. What It Skips)**:
    * Gives recruiters **free organic reach** right after JD + Banner creation — without paid Meta/LinkedIn Ads APIs.
    * **Included**: Google for Jobs Schema.org `JobPosting` JSON-LD snippet, 1-click social share URLs (LinkedIn, X/Twitter, WhatsApp), and clean downloadable Markdown/HTML files.
    * **Explicitly Skipped (`ponytail`)**: No automated external job-board OAuth posting, no headless-Chrome PDF renderer (WeasyPrint/Puppeteer — heavy bloat), and no paid ad campaign APIs.
  * **Core Methods (`ExportService`, singleton `export_service`)**:
    1. **`build_job_posting_jsonld(job: JobRecord, banner: JobBanner | None = None, apply_url: str | None = None) -> dict`**:
       * Maps `JobRecord` fields directly to Schema.org `JobPosting`: `@context`, `@type`, `title`, `description` (`job_description_html`), `datePosted` (ISO-8601), `employmentType` (`FULL_TIME`/`PART_TIME`/`CONTRACTOR`/`INTERN`), `hiringOrganization` (`name`, optional `logo`), `jobLocation` (or `jobLocationType: "TELECOMMUTE"` when `REMOTE`), optional `baseSalary`, and `image` (`social_image_url` or `banner_url`).
       * Helper `render_jsonld_script_tag(payload: dict) -> str`: serializes JSON and escapes `</` → `<\/` to prevent `<script>` tag breakout XSS when embedded in career pages.
    2. **`build_share_links(job: JobRecord, job_url: str, banner: JobBanner | None = None) -> dict[str, str]`**:
       * Uses `urllib.parse.quote` to generate ready-to-click URLs with concise pre-filled hiring copy (no LLM call needed):
         * `linkedin`: `https://www.linkedin.com/sharing/share-offsite/?url=...`
         * `x`: `https://twitter.com/intent/tweet?text=...&url=...`
         * `whatsapp`: `https://wa.me/?text=...`
    3. **`build_export_bundle(job: JobRecord, banner: JobBanner | None = None, job_url: str | None = None) -> ExportBundle`**:
       * Packages `json_ld`, `json_ld_script`, `share_links`, `markdown` (`job.job_description_md`), `html` (`job.job_description_html`), `banner_url`, and `social_image_url` into a single Pydantic response returned by `GET /api/v1/jobs/{id}/export` and Phase 4 `export_node`.
  * **Edge Cases & Security**:
    * Only include `baseSalary` when numeric min/max or clear salary exists (avoid `"Not Disclosed"` breaking Google Rich Results validation!).
    * Validate `apply_url` / `job_url` scheme (`http`/`https` only) and never inject internal DB IDs or `local_path` into public JSON-LD.

---

### Phase 4: LangGraph Conversational Engine *(✅ Done & Audited)*
*Goal: Single autonomous, tenant-isolated AI Recruiter chatbot (`StateGraph`) with zero hardcoded AI routing, two pure HITL `interrupt()` gates, IP-pinned Scrapling tool, and atomic PostgreSQL persistence.*

* **Step 4.1: Conversational State (`app/graphs/state.py`)** ✅ Done
  * `ConversationalJobState` stores **plain string enum `.value`s** (`LANGGRAPH_STRICT_MSGPACK=true` compatible, zero warnings) and asset pointers (`banner_file_id`, `social_file_id`, `raw_scene_file_id` — **never** raw PNG/PDF bytes or DB sessions!).
  * `merge_dict()` supports partial updates, explicit single-key deletion (`key: None`), and full reset (`right=None → {}`).
  * `build_thread_id(company_id, conversation_id)` returns tenant-scoped `f"{company_id}:{conversation_id}"` (never bare `conversation_id`).
* **Step 4.2: Prompts & Tools (`app/graphs/prompts.py`, `app/graphs/tools.py`)** ✅ Done
  * 6 token-lean system prompts with `<user_input>`, `<document_text>`, and `<edit_instruction>` anti-injection delimiters.
  * `scrape_company_branding_tool` runs inside `ToolNode` (`MAX_SCRAPE_ATTEMPTS = 2`); `prepare_banner_config_schema` is schema-only and routes directly to `render_banner_node` (`-1` LLM call).
* **Step 4.3: Hardened Graph Nodes (`app/graphs/nodes.py`)** ✅ Done
  * **Fail-Closed Tenant Security (`_assert_tenant_scope`)**: Both `config["configurable"]` and `state` must contain matching non-empty `company_id` & `user_id` (checked in `guardrail_node` **and** `persist_node`).
  * **Deterministic Guardrail Priority (`route_after_guardrail`)**:
    1. `is_off_topic` → `reject` (tone-matched LLM `reply_message`)
    2. `back_to_job_details` (with `active_bundle`) → `diff_node`
    3. `export` (with `active_bundle`) → `export_node` *(never swallowed by `BANNER` phase!)*
    4. `greeting` *(only when `phase == GREETING` and no `job_details` — never resets an active workflow!)* → `greeting_node` (local HF `get_hf_llm()` `3s` timeout + `user_name`, toggleable via `USE_LOCAL_HF_GREETING`)
    5. `banner` → `banner_agent_node` (if `active_bundle` exists, else `questioning`)
    6. Phase fallback (`BANNER` → `banner_agent`, `COMPLETED` + bundle → `export`, else `questioning`).
  * **Agentic Questioning & Diff Validation**: `questioning_node` extracts partial slots + natural `follow_up_question` and validates via `JobDetails.model_validate()`. `diff_node` validates merged edits early and returns **only the normalized/validated changed keys** (plus explicit `None` deletions) so `job_details` and `active_bundle` never drift.
  * **Stale-Free Branding & Multi-Tool Ordering**: `_build_brand_replacement_patch()` clears all previous scraped assets when switching websites (e.g. Google → Microsoft) so no stale logo leaks, while keeping an explicit uploaded `logo_file_id`. `banner_agent_node` always runs `scrape_company_branding` **before** `prepare_banner_config` when both are emitted, never appends unexecuted `tool_calls` after hitting the retry cap, and validates `BannerToolInput` args safely.
  * **Safe Banner Rendering & HITL Gates (`jd_review_node`, `banner_review_node`)**: `render_banner_node` validates `JobDetails` before rendering (no `KeyError`), handles render/cache failures cleanly, resets `is_banner_stale`/`needs_new_scene`, and deletes superseded Appwrite draft files post-upload. Both HITL gates verify `isinstance(decision, dict)`, never auto-approve empty/unknown actions, and validate `tweak_style` hex colors via `BannerToolInput`.
  * **Atomic Idempotent Persistence (`persist_node`)**: **Requires** `config["configurable"]["db"]` (raises `RuntimeError` if missing — never reports false `COMPLETED` or deletes `raw_scene_file_id`). Uses `pg_insert(JobRecord)...on_conflict_do_update(..., where=(JobRecord.company_id == company_id))`, verifies `Conversation` row ownership (`rowcount > 0`), reuses an active caller transaction via `flush()` or owns `async with db.begin():`, and deletes temporary `raw_scene_file_id` **only after** commit/flush.
* **Step 4.4: Workflow & Checkpointer (`app/graphs/workflow.py`)** ✅ Done
  * `build_recruiter_graph(checkpointer)` compiles all 13 nodes with explicit `destinations={...}` metadata for live `draw_mermaid()` rendering.
  * `get_postgres_checkpoint_dsn()` validates `postgresql://` / `postgres://` (converting `postgresql+asyncpg://` while preserving `?sslmode=require` query params) and rejects non-Postgres DSNs.
  * `create_postgres_checkpointer()` initializes `AsyncPostgresSaver` (Windows Python 3.12 note: `WindowsSelectorEventLoopPolicy`). **Phase 5 `app/main.py` lifespan must call it ONCE at startup and reuse the compiled graph (never per request).**
  * `build_preview_panel(state)` projects `PreviewPanel(mode: "none" | "jd" | "banner", payload)` directly from state (returns `"none"` on invalid mode or missing `draft_jd`/banner URLs).
* **Audit & Tests**: `LANGGRAPH_STRICT_MSGPACK=true` + `-W error::DeprecationWarning` → **`32/32` unit tests passing** (`test_job_schemas.py`: 15, `test_langgraphs_services.py`: 9, `test_scraper_service.py`: 8). Full audit guide: [phase-4-langgraph-architecture-guide.md](file:///c:/CODER%20KA%20ADDA/Job%20Description%20Generator%20Using%20AI/docs/phase-4-langgraph-architecture-guide.md).

---

### Phase 5: FastAPI Routes, Migrations, Lifespan & Infra
*Goal: Wire Alembic migrations, clean REST endpoints, checkpointer lifespan, concurrency guards, and production infra config.*

* **Step 5.1: Alembic Setup**: Initial migration from `app.models.Base.metadata` — **include the 3 nullable `job_banners` columns** (`social_image_url`, `social_file_id`, `social_scene_prompt`).
* **Step 5.2: API Routers (`app/routes/`)**:
  * `auth_routes.py`, `user_routes.py`, `company_routes.py`, `invitation_routes.py`
  * `chat_routes.py`: `POST /api/v1/chat/message` & `POST /api/v1/chat/resume` (`build_thread_id(company_id, conversation_id)`, ownership check before invoking, `aget_state()` check so paused interrupts always use `Command(resume=...)`, `build_preview_panel()` response projection, and **per-conversation concurrency locking** e.g. `SELECT ... FOR UPDATE` on `Conversation` row to prevent interleaved checkpoints).
  * `upload_routes.py`, `job_routes.py`
  * **Transaction ownership**: If the route owns the outer DB transaction around `persist_node`, delete temporary `raw_scene_file_id` after `commit()`.
* **Step 5.3: Middleware & Lifespan (`app/main.py`)**:
  * FastAPI `lifespan` initializes **`create_postgres_checkpointer()` + `build_recruiter_graph(checkpointer)` ONCE at startup** (never per request) and closes cleanly on shutdown (`WindowsSelectorEventLoopPolicy` on Windows Python 3.12).
  * CORS, `/api/v1` router registration.
* **Step 5.4: Production Config & Infra Hardening**:
  * Update active **`GEMINI_MODELS`** in `.env` (`gemini-2.5-flash` currently returns `404`).
  * Enforce **container/host egress firewall rules** (or dedicated egress proxy) blocking private/loopback/metadata IP ranges as defense-in-depth alongside `scraper_service._SafePublicNetworkBackend`.

---

### Phase 6: Verification & Automated Test Suite
*Goal: Validate PostgreSQL schema migrations, tenant isolation, LLM fallback, guardrails, PIL banner rendering, and end-to-end chat flow.*

---

## 5. Implementation Task Checklist

| Phase | Core Deliverables | Status |
| :---: | :--- | :---: |
| **Phase 1** | `pyproject.toml`, `config.py`, `logger.py`, `exceptions.py`, `llm.py` (`Groq -> Ollama -> Gemini`) | ✅ Done |
| **Phase 2** | `database.py` (PostgreSQL `asyncpg`), 8 SQLAlchemy models, 10 Pydantic schema modules | ✅ Done |
| **Phase 3** | **3.1** Auth/Redis/Mail + `permission_service.py` (`✅ Done`, routes pending), **3.2** `storage.py` Appwrite (`✅ Done`), **3.3** `parser_service.py` (`✅ Done`), **3.4** Scrapling AI tool (`✅ Done`), **3.5** Asset A + Asset B Cloudflare `flux-2-klein-4b` (`✅ Done`), **3.6** `export_service.py` (`✅ Done`) | 🚧 In Progress |
| **Phase 4** | LangGraph `state.py`, `prompts.py`, `tools.py`, `nodes.py`, `workflow.py` with guardrails, HITL #1/#2, & `AsyncPostgresSaver` | ✅ Done |
| **Phase 5** | Alembic migrations (`job_banners` new cols), `lifespan` checkpointer, `chat`/`resume` endpoints + concurrency lock, `.env` Gemini model, egress firewall | ⏳ Pending |
| **Phase 6** | Automated pytest suite (tenant isolation, auth, LLM fallback, PIL, E2E flow) | ⏳ Pending |

---

## 6. Ponytail Notes: What Was Skipped & Trade-Offs

* **Skipped**:
  * Audio/video pipelines, Whisper, MoviePy, and Celery background queues.
  * `ScrapeGraphAI` & Playwright Chromium (~400MB bloat + double-LLM token cost) — using lean `httpx` + `scrapling.parser.Selector` instead.
  * Meta Ads Manager targeting (`TargetProfile`) and vector DB / RAG.
  * SQLite runtime support (`aiosqlite`) — standardized on PostgreSQL everywhere to avoid dialect drift.
  * Deferred post-MVP tables (`AdminUser`, `Subscription`, `AuditLog`, `JobTemplate`) until core recruiter & JD flows pass E2E tests.
* **Known Limits & Upgrades**:
  * *Appwrite Free Tier (2 GB)*: Images auto-convert to WebP (`q=78`, max `1200px`) and PDFs/DOCX compress before upload; `AppwriteStorageService` wraps the official `appwrite` SDK (`upload_file` / `download_file` / `delete_file`) cleanly for easy provider swapping later.
  * *Migrations*: Use Alembic for PostgreSQL schema evolution instead of `create_all`.
