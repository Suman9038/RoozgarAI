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
2. ❌ **No Celery & Redis Infrastructure**: All operations (text parsing, LLM calls, PIL image generation) run asynchronously within native FastAPI `asyncio`.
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
        string banner_url
        string local_path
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
   [DONE]               [DONE]               [NEXT]               [PENDING]             [PENDING]
```

---

### Phase 1: Foundation, Poetry Dependencies & Core LLM Engine *(Implemented)*
*Goal: Set up environment config, structured logging, and the multi-provider LLM fallback router.*

* **Step 1.1: Dependencies (`pyproject.toml` via Poetry)**
  * Core packages configured: `fastapi`, `uvicorn`, `pydantic`, `pydantic-settings`, `python-dotenv`, `sqlalchemy`, `asyncpg`, `greenlet`, `email-validator`, `langchain-core`, `langgraph`, `langchain-groq`, `langchain-ollama`, `langchain-google-genai`.
  * Upcoming for Phase 3+: `pillow`, `beautifulsoup4`, `python-docx`, `pypdf`, `httpx`, `alembic`, `argon2-cffi`, `pyjwt`, `python-multipart`.
* **Step 1.2: Environment Configuration (`app/core/config.py`)**
  * Reads `.env` with Pydantic `BaseSettings`: `GROQ_API_KEY`, `GEMINI_API_KEY`, `GROQ_MODELS`, `GEMINI_MODELS`, `OLLAMA_MODEL`, `OLLAMA_BASE_URL`, `DATABASE_URL`.
* **Step 1.3: Multi-Provider LLM Router (`app/core/llm.py`)**
  * Uses LangChain `.with_fallbacks()`: **Groq ➔ Ollama ➔ Gemini**.
  * Exposes `get_llm()` (temp `0.7`) and `get_fast_llm()` (temp `0.1`) cached singletons plus `LLMModels`.
* **Step 1.4: Structured Logging (`app/core/logger.py`)**
  * Rotating JSON file logs + console stream logger.

---

### Phase 2: PostgreSQL Layer, Models & Pydantic v2 Schemas *(Implemented — Ready for Review)*
*Goal: Implement data contracts and the 8 multi-tenant PostgreSQL persistence models.*

* **Step 2.1: PostgreSQL Engine & Sessions (`app/core/database.py`)**
  * Async SQLAlchemy 2.0 engine (`postgresql+asyncpg`) with connection pooling (`pool_size=10`, `max_overflow=10`, `pool_pre_ping=True`).
  * `AsyncSessionLocal` (`async_sessionmaker`) and `get_db` FastAPI dependency.
* **Step 2.2: SQLAlchemy 2.0 Models (`app/models/`)**
  * `base.py`: `Base(DeclarativeBase)`, `TimestampMixin` (`timestamptz`), `JSONType = JSONB`.
  * Tenant & Identity: `user.py` (`User`), `company.py` (`Company`), `company_member.py` (`CompanyMember`), `company_invitation.py` (`CompanyInvitation`).
  * Core AI & Jobs: `conversation.py` (`Conversation`), `message.py` (`Message`), `job_record.py` (`JobRecord`), `job_banner.py` (`JobBanner`).
  * `__init__.py`: Centralized metadata export for Alembic and services.
* **Step 2.3: Pydantic v2 Schemas (`app/schemas/`)**
  * `base_schema.py`: `BaseResponseSchema` (`from_attributes=True`).
  * `enums.py`: `PhaseEnum`, `JDFormatEnum`, `WorkArrangementEnum`, `EmploymentTypeEnum`, `SeniorityLevelEnum`, `MediaTypeEnum`, `UserStatusEnum`, `CompanyStatusEnum`, `CompanyRoleEnum`, `InvitationStatusEnum`, `JobStatusEnum`, `SenderEnum`.
  * Auth & Tenancy: `auth_schemas.py`, `user_schemas.py`, `company_schemas.py`, `company_members_schemas.py`, `invitation_schema.py`.
  * Core JD Flow: `job_schemas.py`, `chat_schemas.py`, `banner_schemas.py`.

---

### Phase 3: Security, Storage & Domain Services *(Next)*
*Goal: Implement auth/RBAC, safe local storage, document parsing, SSRF-hardened website scraping, Pillow banner rendering, and SEO export.*

* **Step 3.1: Auth, Security & RBAC (`app/core/security.py`, `app/auth/`, `app/services/permission_service.py`)**
  * Argon2id password hashing, JWT access/refresh tokens, company membership & role permission dependency.
* **Step 3.2: Secure Local Storage (`app/core/storage.py`)**
  * Stores logos, banners, and uploaded briefs under `./storage/` with UUID filenames and path traversal validation.
* **Step 3.3: Document Parser (`app/services/parser_service.py`)**
  * Extracts clean text from uploaded PDF (`pypdf`) and DOCX (`python-docx`) files.
* **Step 3.4: SSRF-Safe Website Branding Scraper (`app/services/scraper_service.py`)**
  * Async `httpx` + `BeautifulSoup` scraper blocking loopback/private IPs and unsafe redirects; returns clean defaults on failure.
* **Step 3.5: Local Pillow Banner Generator (`app/services/banner_service.py`)**
  * Renders 1200x630 OpenGraph cards in ~20ms using Python Pillow.
* **Step 3.6: SEO & Export Service (`app/services/export_service.py`)**
  * Outputs Schema.org `JobPosting` JSON-LD and 1-click social share links.

---

### Phase 4: LangGraph Conversational Engine
*Goal: Build the tenant-isolated AI Recruiter chatbot with strict guardrails and PostgreSQL state persistence.*

* **Step 4.1: Conversational State (`app/graphs/state.py`)**
  * `ConversationalJobState` with windowed message pruning, `job_details`, `missing_fields`, `active_bundle`, `pending_diff`, `brand_details`, `banner_url`.
* **Step 4.2: Graph Nodes (`app/graphs/nodes.py`)**
  * `guardrail_node`, `questioning_node`, `synthesis_node`, `diff_node`, `banner_node`, `export_node`.
* **Step 4.3: Workflow Assembly (`app/graphs/workflow.py`)**
  * Compiled `StateGraph` keyed by `thread_id = str(conversation.id)` (verified against `company_id` & `user_id` before invocation) with global backward-jump routing.

---

### Phase 5: FastAPI Routes, Migrations & Main App
*Goal: Wire Alembic migrations, clean REST endpoints, middleware, and static serving.*

* **Step 5.1: Alembic Setup**: Initial migration from `app.models.Base.metadata`.
* **Step 5.2: API Routers (`app/routes/`)**:
  * `auth_routes.py`, `user_routes.py`, `company_routes.py`, `invitation_routes.py`
  * `chat_routes.py`, `upload_routes.py`, `job_routes.py`
* **Step 5.3: Middleware & Factory (`app/main.py`)**: CORS, `/static` mount for banners/logos, `/api/v1` router registration.

---

### Phase 6: Verification & Automated Test Suite
*Goal: Validate PostgreSQL schema migrations, tenant isolation, LLM fallback, guardrails, PIL banner rendering, and end-to-end chat flow.*

---

## 5. Implementation Task Checklist

| Phase | Core Deliverables | Status |
| :---: | :--- | :---: |
| **Phase 1** | `pyproject.toml`, `config.py`, `logger.py`, `llm.py` (`Groq -> Ollama -> Gemini`) | ✅ Done |
| **Phase 2** | `database.py` (PostgreSQL `asyncpg`), 8 SQLAlchemy models, 10 Pydantic schema modules | ✅ Done (Reviewing) |
| **Phase 3** | Auth/RBAC, `storage.py`, `parser_service.py`, `scraper_service.py`, `banner_service.py`, `export_service.py` | ⏳ Next |
| **Phase 4** | LangGraph `state.py`, `nodes.py`, `workflow.py` with guardrails & thread isolation | ⏳ Pending |
| **Phase 5** | Alembic migrations, API routes, middleware, `main.py` | ⏳ Pending |
| **Phase 6** | Automated pytest suite (tenant isolation, auth, LLM fallback, PIL, E2E flow) | ⏳ Pending |

---

## 6. Ponytail Notes: What Was Skipped & Trade-Offs

* **Skipped**:
  * Audio/video pipelines, Whisper, MoviePy, Celery, and Redis.
  * Meta Ads Manager targeting (`TargetProfile`) and vector DB / RAG.
  * SQLite runtime support (`aiosqlite`) — standardized on PostgreSQL everywhere to avoid dialect drift.
  * Deferred post-MVP tables (`AdminUser`, `Subscription`, `AuditLog`, `JobTemplate`) until core recruiter & JD flows pass E2E tests.
* **Known Limits & Upgrades**:
  * *Local Storage*: Logos and banners are stored in `./storage`. Swap to Cloudflare R2 or S3 in production via the same storage interface.
  * *Migrations*: Run `poetry update` / `poetry install` to install `asyncpg`, `greenlet`, and `email-validator`, then use Alembic for schema evolution instead of `create_all`.
