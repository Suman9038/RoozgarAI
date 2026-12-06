# Roozgar AI --- Recruiter Platform Extensions

> **Purpose:** Extend the existing Roozgar AI job-description generation
> backend into a multi-company workspace for recruiters and HR teams,
> while keeping the original FastAPI, SQLAlchemy, and LangGraph
> architecture lean.

This document describes the additional backend capabilities proposed for
the recruiter-facing platform. It is intended to complement---not
replace---the existing `backend-production-implementation-plan.md`.

------------------------------------------------------------------------

## 1. Product Scope

Roozgar AI will initially support company workspaces where HR teams and
recruiters can:

-   Register and manage a company workspace.
-   Create individual recruiter accounts.
-   Invite teammates to a company.
-   Assign roles and permissions to company members.
-   Generate job descriptions through the existing AI conversation flow.
-   Save, view, update, publish, and archive job records.
-   Generate branded job banners and export job descriptions.
-   Reuse company-specific job templates.

### Explicitly out of scope for this iteration

Do not add a full Applicant Tracking System (ATS) yet. Candidate
management, resume screening, interview scheduling, interview feedback,
and hiring pipelines should remain future modules until the core
recruiter workflow is stable.

------------------------------------------------------------------------

## 2. Multi-Tenant Workspace Model

Roozgar AI should use a **shared-database, shared-schema** multi-tenant
model initially. Each company-owned record must be associated with a
`company_id`.

A user can belong to more than one company. Their role is assigned per
company membership, not globally on the user record.

### Core relationships

``` mermaid
erDiagram
    USERS ||--o{ COMPANY_MEMBERS : has
    COMPANIES ||--o{ COMPANY_MEMBERS : includes
    COMPANIES ||--o{ COMPANY_INVITATIONS : sends
    USERS ||--o{ COMPANY_INVITATIONS : invites
    USERS ||--o{ CONVERSATIONS : creates
    COMPANIES ||--o{ CONVERSATIONS : owns
    CONVERSATIONS ||--o{ MESSAGES : contains
    CONVERSATIONS ||--o| JOB_RECORDS : produces
    COMPANIES ||--o{ JOB_RECORDS : owns
    USERS ||--o{ JOB_RECORDS : creates
    JOB_RECORDS ||--o| JOB_BANNERS : has

    USERS {
        uuid id PK
        string full_name
        string email UK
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
        string name
        string slug UK
        string website_url
        string logo_url
        string industry
        string company_size
        text description
        string linkedin_url
        string location
        string status
        timestamptz created_at
        timestamptz updated_at
    }

    COMPANY_MEMBERS {
        uuid id PK
        uuid user_id FK
        uuid company_id FK
        string role
        string status
        timestamptz joined_at
        timestamptz created_at
        timestamptz updated_at
    }

    COMPANY_INVITATIONS {
        uuid id PK
        uuid company_id FK
        uuid invited_by FK
        string email
        string role
        string token_hash UK
        string status
        timestamptz expires_at
        timestamptz accepted_at
        timestamptz created_at
        timestamptz updated_at
    }

    CONVERSATIONS {
        uuid id PK
        uuid user_id FK
        uuid company_id FK
        string current_phase
        boolean is_active
        jsonb metadata_json
        timestamptz created_at
        timestamptz updated_at
    }

    MESSAGES {
        bigint id PK
        uuid conversation_id FK
        string sender
        text content
        string phase
        jsonb attachments_json
        timestamptz created_at
        timestamptz updated_at
    }

    JOB_RECORDS {
        uuid id PK
        uuid conversation_id FK
        uuid company_id FK
        uuid created_by FK
        string title
        string department
        string company_name
        string location
        string work_arrangement
        string employment_type
        string seniority_level
        string salary_range
        string selected_format
        text job_description_html
        text job_description_md
        jsonb job_details_json
        jsonb knockout_criteria_json
        jsonb tags_json
        string status
        timestamptz created_at
        timestamptz updated_at
    }

    JOB_BANNERS {
        uuid id PK
        uuid job_id FK
        string banner_url
        string local_path
        string primary_brand_color
        string font_family
        string layout_style
        int width
        int height
        timestamptz created_at
        timestamptz updated_at
    }
```

### Tenant ownership rules

-   `Company` is the workspace/tenant.
-   `CompanyMember` connects a user to a company and stores that user's
    role and membership status.
-   Every company-owned conversation and job must have a `company_id`.
-   Every job must record `created_by`, referencing the user who created
    it.
-   A user may have different roles in different companies.
-   A request must never be authorized merely because the caller knows a
    UUID.

### Database constraints and indexes

At minimum, add:

-   Unique constraint on normalized `users.email`.
-   Unique constraint on `(company_id, user_id)` in `company_members`.
-   Index on `company_members.user_id` and `company_members.company_id`.
-   Index on `(company_id, created_at)` for conversations and jobs.
-   Index on `(conversation_id, created_at)` for messages.
-   Foreign keys for all relationships.
-   Appropriate delete behavior: avoid cascading deletion of a company
    into business records unless the product has an explicit, safe
    company-deletion workflow.

Use database migrations (for example, Alembic) rather than relying on
automatic table creation for production schema changes.

------------------------------------------------------------------------

## 3. Database Models

### 3.1 User

Represents an individual recruiter, HR employee, or workspace user.

Suggested fields:

  Field             Type                 Notes
  ----------------- -------------------- -----------------------------------
  `id`              UUID                 Primary key
  `full_name`       String               Required
  `email`           String               Required, unique, normalized
  `password_hash`   String               Store only a secure password hash
  `profile_image`   String, nullable     Profile image URL/path
  `is_verified`     Boolean              Email verification status
  `is_active`       Boolean              Account enabled/disabled
  `last_login_at`   DateTime, nullable   Last successful login
  `created_at`      DateTime             Creation timestamp
  `updated_at`      DateTime             Update timestamp

Do not store plaintext passwords. Use a maintained password-hashing
implementation with a suitable algorithm such as Argon2id.

### 3.2 Company

Represents a customer organization and its workspace.

Implemented fields (`app/models/company.py`):

-   `id` (UUID PK)
-   `name` (indexed)
-   `slug` (unique, indexed)
-   `website_url` (optional)
-   `logo_url` (optional)
-   `industry` (optional)
-   `company_size` (optional)
-   `description` (optional Text)
-   `linkedin_url` (optional)
-   `location` (optional)
-   `status` (`PENDING` | `ACTIVE` | `SUSPENDED` | `REJECTED`)
-   `created_at`, `updated_at`

The first user creating a company should become its `OWNER` membership.

### 3.3 CompanyMember

Represents the relationship between a user and a company.

Implemented fields (`app/models/company_member.py`):

-   `id` (UUID PK)
-   `user_id` (FK `users.id`, `CASCADE`, indexed)
-   `company_id` (FK `companies.id`, `CASCADE`, indexed)
-   `role` (`OWNER` | `ADMIN` | `HR_MANAGER` | `RECRUITER` | `VIEWER`)
-   `status` (`ACTIVE` | `INACTIVE`)
-   `joined_at`
-   `created_at`, `updated_at`

A user can have multiple memberships. Enforce one membership per user
per company (`uq_company_members_company_user`).

### 3.4 CompanyInvitation

Represents a single-use hashed invitation to join a company workspace.

Implemented fields (`app/models/company_invitation.py`):

-   `id` (UUID PK)
-   `company_id` (FK `companies.id`, `CASCADE`, indexed)
-   `invited_by` (FK `users.id`, `SET NULL`, indexed)
-   `email` (indexed)
-   `role`
-   `token_hash` (unique — never store or return plaintext tokens)
-   `status` (`PENDING` | `ACCEPTED` | `EXPIRED` | `REVOKED`)
-   `expires_at`, `accepted_at` (timezone-aware)
-   `created_at`, `updated_at`

### 3.5 Existing model changes

**Conversation**

Add:

-   `user_id`: the user who owns/started the conversation.
-   `company_id`: the workspace in which the conversation exists.

Replace the old optional generic `recruiter_id` string with proper
foreign-key relationships. Keep the conversation's phase and
active-state fields.

**JobRecord**

Add:

-   `company_id`: the owning company.
-   `created_by`: the user who created the job.

Keep the existing job description, structured details, screening
criteria, tags, status, and timestamps.

**Message and JobBanner**

The existing core fields can remain. Access to messages must be
authorized through their parent conversation; access to banners must be
authorized through their parent job and company.

### Relationship note

The existing plan defines one job record per conversation using a unique
`conversation_id`. Keep that one-to-one relationship if one conversation
is intended to produce one job. If product requirements later allow
multiple jobs or independently saved versions from one conversation,
revise the relationship deliberately.

------------------------------------------------------------------------

## 4. Roles and Permissions (RBAC)

Use **role-based access control (RBAC)** at the company-membership
level.

Initial roles:

  -----------------------------------------------------------------------
  Role                                Suggested permissions
  ----------------------------------- -----------------------------------
  Owner                               Full workspace control, including
                                      ownership-sensitive settings

  Admin                               Manage workspace settings and
                                      members, and access company jobs

  HR Manager                          Manage jobs and recruiters within
                                      permitted workspace scope

  Recruiter                           Create and manage jobs they are
                                      permitted to access

  Viewer                              Read-only access to permitted
                                      workspace resources
  -----------------------------------------------------------------------

### Permission principles

-   A role is meaningful only within a specific company.
-   A user may be an Admin in one company and a Recruiter in another.
-   The backend must check both membership and permission on every
    protected operation.
-   Do not trust a role, `company_id`, or `user_id` supplied by the
    frontend without validating it against the authenticated user and
    database.
-   Define whether Recruiters can see all company jobs or only their
    own/assigned jobs. Make this an explicit product rule and enforce it
    consistently.
-   Owner-only actions (such as transferring ownership or deleting a
    workspace) should have separate checks.

A simple permission dependency/service in FastAPI can centralize these
checks. Avoid scattering ad hoc role comparisons across route handlers.

------------------------------------------------------------------------

## 5. Authentication and Account Security

Add an authentication module before exposing recruiter and company APIs.

### Suggested endpoints

  --------------------------------------------------------------------------------
  Method                  Endpoint                         Purpose
  ----------------------- -------------------------------- -----------------------
  POST                    `/api/v1/auth/register`          Create a user account

  POST                    `/api/v1/auth/login`             Authenticate a user

  POST                    `/api/v1/auth/refresh`           Rotate/refresh tokens

  POST                    `/api/v1/auth/logout`            Revoke the refresh
                                                           session

  POST                    `/api/v1/auth/verify-email`      Verify an email address

  POST                    `/api/v1/auth/forgot-password`   Start password reset

  POST                    `/api/v1/auth/reset-password`    Complete password reset

  GET                     `/api/v1/users/me`               Get the authenticated
                                                           user's profile

  PATCH                   `/api/v1/users/me`               Update the
                                                           authenticated user's
                                                           profile

  GET                     `/api/v1/users/me/companies`     List the user's company
                                                           memberships
  --------------------------------------------------------------------------------

### Security requirements

-   Hash passwords using Argon2id or another appropriately configured,
    maintained password-hashing algorithm.
-   Use short-lived access tokens and securely managed refresh tokens
    with rotation and revocation.
-   Validate token signature, issuer, audience, expiry, and relevant
    claims.
-   Store refresh-token/session records securely; do not store reusable
    plaintext refresh tokens.
-   Rate-limit login, registration, password-reset, and verification
    endpoints.
-   Use generic password-reset responses to avoid account enumeration.
-   Expire and single-use verification and password-reset tokens.
-   Enforce HTTPS in production.
-   Never log passwords, access tokens, refresh tokens, invitation
    tokens, or reset tokens.
-   Consider MFA and SSO later; they are not required for the first
    release.

`logout` must revoke the relevant refresh session/token. Simply deleting
a token in the browser is not server-side logout.

------------------------------------------------------------------------

## 6. Company Workspace and Invitations

### Suggested company endpoints

  Method   Endpoint                                   Purpose
  -------- ------------------------------------------ ----------------------------
  POST     `/api/v1/companies`                        Create a company workspace
  GET      `/api/v1/companies/{company_id}`           Get company details
  PATCH    `/api/v1/companies/{company_id}`           Update company details
  GET      `/api/v1/companies/{company_id}/members`   List members

### Invitation flow

1.  An authorized Owner/Admin/HR Manager requests an invitation.
2.  Backend validates permission and creates a single-use invitation
    token.
3.  Store only a secure hash of the token, plus the intended email,
    company, invited role, expiry, and status.
4.  Send the invitation through an email provider.
5.  Invitee signs in or registers with the invited email.
6.  Backend validates the token, email, expiry, and invitation status.
7.  Create or activate the `CompanyMember` record.
8.  Mark the invitation as accepted so it cannot be reused.

Suggested endpoints:

  ---------------------------------------------------------------------------------------
  Method                  Endpoint                                Purpose
  ----------------------- --------------------------------------- -----------------------
  POST                    `/api/v1/invitations`                   Invite a user to a
                                                                  company

  POST                    `/api/v1/invitations/accept`            Accept an invitation

  DELETE                  `/api/v1/invitations/{invitation_id}`   Revoke a pending
                                                                  invitation
  ---------------------------------------------------------------------------------------

Add an invitation model when implementing this feature. Do not put
invitation tokens in URLs that may be logged or exposed unnecessarily;
use short expiry and single-use semantics.

------------------------------------------------------------------------

## 7. Recruiter Job Workflow

The existing LangGraph job-description workflow remains the core AI
capability.

### Proposed workflow

1.  Recruiter signs in.
2.  Recruiter selects an active company workspace.
3.  Backend validates active company membership.
4.  Recruiter starts a conversation.
5.  Conversation is stored with `user_id` and `company_id`.
6.  LangGraph generates or revises the job description.
7.  Backend persists the job with `company_id` and `created_by`.
8.  Recruiter reviews, edits, exports, publishes, or archives the job
    according to permissions.

### Job endpoints

  ---------------------------------------------------------------------------------
  Method                  Endpoint                          Purpose
  ----------------------- --------------------------------- -----------------------
  GET                     `/api/v1/jobs`                    List jobs visible to
                                                            the current user in the
                                                            selected company

  POST                    `/api/v1/jobs`                    Create a job where
                                                            appropriate

  GET                     `/api/v1/jobs/{job_id}`           Get a job after tenant
                                                            and permission checks

  PATCH                   `/api/v1/jobs/{job_id}`           Update permitted job
                                                            fields

  DELETE                  `/api/v1/jobs/{job_id}`           Delete or soft-delete
                                                            according to retention
                                                            policy

  POST                    `/api/v1/jobs/{job_id}/publish`   Publish/mark a job
                                                            published

  POST                    `/api/v1/jobs/{job_id}/archive`   Archive a job

  GET                     `/api/v1/jobs/{job_id}/export`    Export permitted job
                                                            content
  ---------------------------------------------------------------------------------

Use pagination and filters for job listing (for example status, title,
creator, and date). Define allowed status transitions in backend
business logic; do not let clients set arbitrary status values.

### Important distinction

A `published` status in Roozgar AI does not automatically mean the job
has been posted to an external job board. External job-board publishing
requires separate integrations and authorization.

------------------------------------------------------------------------

## 8. Conversation and LangGraph Isolation

Each conversation should have a stable, unique LangGraph `thread_id`,
typically the conversation UUID.

Example:

``` python
config = {
    "configurable": {
        "thread_id": str(conversation.id)
    }
}
```

The thread ID is for graph state continuity---not an authorization
mechanism.

For every chat request:

1.  Authenticate the user.
2.  Resolve the selected company membership.
3.  Load the conversation scoped to that company and user/permission
    policy.
4.  Confirm the user is allowed to continue that conversation.
5.  Invoke LangGraph with the conversation's thread ID.
6.  Persist messages and relevant state consistently.

Do not accept an arbitrary thread ID and pass it directly to the
checkpointer without first validating access to its conversation.

------------------------------------------------------------------------

## 9. Dashboard Data

The dashboard should be powered by backend aggregates, not hard-coded
frontend numbers.

Suggested endpoints:

  ------------------------------------------------------------------------------------
  Method                  Endpoint                             Purpose
  ----------------------- ------------------------------------ -----------------------
  GET                     `/api/v1/dashboard/overview`         Summary counts for the
                                                               active company

  GET                     `/api/v1/dashboard/recent-jobs`      Recent jobs visible to
                                                               the user

  GET                     `/api/v1/dashboard/job-statistics`   Job counts grouped by
                                                               status or time
  ------------------------------------------------------------------------------------

Possible initial metrics:

-   Total jobs
-   Draft jobs
-   Published jobs
-   Archived jobs
-   Recently updated jobs

All dashboard queries must use the authenticated user's authorized
company scope and the same visibility rules as the job list.

------------------------------------------------------------------------

## 10. Job Template Management

Add company-specific reusable templates to reduce repetitive JD
creation.

A future `JobTemplate` model may contain:

-   `id`
-   `company_id`
-   `created_by`
-   `name`
-   `description`
-   `template_data_json`
-   `is_active`
-   `created_at`
-   `updated_at`

Template data can include role title, seniority, location, work
arrangement, required skills, responsibilities, qualifications, and
screening criteria.

Suggested endpoints:

  ---------------------------------------------------------------------------------------
  Method                  Endpoint                                Purpose
  ----------------------- --------------------------------------- -----------------------
  POST                    `/api/v1/job-templates`                 Create a template

  GET                     `/api/v1/job-templates`                 List company templates

  GET                     `/api/v1/job-templates/{template_id}`   Get a template

  PATCH                   `/api/v1/job-templates/{template_id}`   Update a template

  DELETE                  `/api/v1/job-templates/{template_id}`   Deactivate or delete a
                                                                  template
  ---------------------------------------------------------------------------------------

A recruiter can select a template to prefill the existing LangGraph
workflow. The AI should still ask for missing or ambiguous information
rather than treating every template field as unquestionably correct.

------------------------------------------------------------------------

## 11. API Organization

A suggested project layout:

``` text
app/
├── core/
│   ├── config.py
│   ├── database.py
│   ├── security.py
│   └── storage.py
├── models/
│   ├── user.py
│   ├── company.py
│   ├── company_member.py
│   ├── company_invitation.py
│   ├── conversation.py
│   ├── message.py
│   ├── job_record.py
│   ├── job_banner.py
│   └── job_template.py
├── schemas/
│   ├── auth_schemas.py
│   ├── user_schemas.py
│   ├── company_schemas.py
│   ├── invitation_schemas.py
│   ├── job_schemas.py
│   └── ...
├── services/
│   ├── auth_service.py
│   ├── permission_service.py
│   ├── company_service.py
│   ├── invitation_service.py
│   ├── job_service.py
│   ├── parser_service.py
│   ├── scraper_service.py
│   ├── banner_service.py
│   └── export_service.py
├── graphs/
│   ├── state.py
│   ├── nodes.py
│   └── workflow.py
├── routes/
│   ├── auth_routes.py
│   ├── user_routes.py
│   ├── company_routes.py
│   ├── invitation_routes.py
│   ├── chat_routes.py
│   ├── job_routes.py
│   ├── job_template_routes.py
│   ├── dashboard_routes.py
│   └── upload_routes.py
└── main.py
```

This is a suggested organization, not a requirement to create every file
immediately. Keep modules small and introduce them as their
functionality is implemented.

------------------------------------------------------------------------

## 12. Security and Production Considerations

### Tenant isolation

Every query for a company-owned resource must be scoped to an authorized
company. For example:

``` python
result = await db.execute(
    select(JobRecord).where(
        JobRecord.id == job_id,
        JobRecord.company_id == active_company_id,
    )
)
job = result.scalar_one_or_none()
```

This is an illustrative query. The application must also verify that the
authenticated user is an active member of `active_company_id` and has
permission for the requested action.

Apply the same principle to conversations, messages, banners, templates,
invitations, and dashboard aggregates.

### File uploads

For PDF, DOCX, and logo uploads:

-   Enforce maximum file size.
-   Validate allowed extensions and actual content/MIME type.
-   Generate server-side filenames; never trust user-supplied paths.
-   Store files outside executable/publicly writable application paths.
-   Restrict access to private documents.
-   Consider malware scanning and document parsing time/resource limits.
-   Serve public assets separately from private recruiter documents.

### Company website scraping

The branding scraper must defend against SSRF:

-   Allow only appropriate URL schemes (normally HTTPS, with HTTP only
    if explicitly needed).
-   Resolve and reject loopback, private, link-local, and reserved IP
    ranges.
-   Revalidate DNS and redirect destinations.
-   Block redirects to internal or disallowed addresses.
-   Apply timeouts, response-size limits, and content-type checks.
-   Do not expose internal network errors or response bodies to users.

### Database and deployment

-   **PostgreSQL-only (`postgresql+asyncpg`)** across local development and production using native `JSONB`, `Uuid(as_uuid=True)`, `DateTime(timezone=True)`, and `BigInteger Identity`.
-   Dependencies managed with Poetry (`pyproject.toml`).
-   Use Alembic migrations for schema evolution.
-   Configure connection pooling (`pool_size`, `max_overflow`, `pool_pre_ping`) and database backups.
-   Test concurrent writes and multi-worker behavior.
-   Keep secrets in environment/secret management, never in source control.
-   Use object storage (for example, an S3-compatible service) for production assets when local disk is not durable or shared across instances.

### Auditability

Consider adding an `AuditLog` model when the first customers need
administrative traceability. Record important events such as member
invitations, role changes, job publication, archival, and ownership
changes. Avoid logging secrets or unnecessary personal data.

------------------------------------------------------------------------

## 13. Recommended Implementation Sequence

Build the extensions in this order so that identity and tenant ownership
exist before business endpoints depend on them.

  -----------------------------------------------------------------------
  Phase                               Deliverables                        Status
  ----------------------------------- ----------------------------------- ----------
  1\. Foundation                      Configuration, PostgreSQL engine,   ✅ Done
                                      LLM router (`llm.py`), logger

  2\. Identity, Tenancy & Core        `User`, `Company`, `CompanyMember`, ✅ Done
  Models + Schemas                    `CompanyInvitation`, `Conversation`,
                                      `Message`, `JobRecord`, `JobBanner`
                                      + 10 Pydantic schema modules

  3\. Authentication, Storage &       Argon2id, JWT, RBAC permissions,    ⏳ Next
  Domain Services                     storage, parser, SSRF-safe scraper,
                                      Pillow banner, SEO export

  4\. Company workspace               Company CRUD, membership listing,   ⏳ Pending
                                      hashed single-use invitations

  5\. AI workflow                     LangGraph conversation ownership,   ⏳ Pending
                                      thread isolation, persistence

  6\. Recruiter APIs                  Job CRUD, status transitions,       ⏳ Pending
                                      dashboard, uploads and exports

  7\. Templates (Post-MVP)            Company-specific job templates and  ⏳ Deferred
                                      workflow prefill

  8\. Production validation           Alembic migrations, tenant-isolation ⏳ Pending
                                      tests, security & load checks
  -----------------------------------------------------------------------

Do not postpone authentication and authorization until after the
LangGraph implementation. The user and company ownership model should be
established during database design.

------------------------------------------------------------------------

## 14. Minimum Test Checklist

### Authentication

-   A user can register and log in.
-   Duplicate normalized emails are rejected.
-   Passwords are never stored or returned in plaintext.
-   Expired, invalid, and revoked tokens are rejected.
-   Logout revokes the refresh session.
-   Password-reset and verification tokens expire and cannot be reused.

### Company and membership

-   A company creator receives the Owner role.
-   A user can belong to multiple companies.
-   Duplicate memberships are prevented.
-   An invitation can only be accepted once and by the intended email.
-   Suspended or removed members cannot access company resources.

### Authorization and tenant isolation

-   Company A users cannot read Company B jobs.
-   Company A users cannot read Company B conversations or messages.
-   Guessing another company's UUID does not grant access.
-   Users cannot elevate their own roles by editing request payloads.
-   Viewer users cannot perform write operations.
-   Recruiter visibility follows the explicitly defined
    own-jobs/assigned-jobs policy.

### AI workflow and jobs

-   A conversation is created under the selected company and
    authenticated user.
-   A conversation cannot be continued by an unauthorized user.
-   LangGraph state is isolated by conversation thread.
-   Job records store the correct `company_id` and `created_by`.
-   Job status transitions are validated server-side.
-   Exports and banners are only available to authorized users.

### Uploads and scraper

-   Oversized and disallowed files are rejected.
-   Path traversal filenames are harmless.
-   Private documents are not publicly accessible.
-   Scraper blocks localhost, private IPs, unsafe redirects, and
    unsupported schemes.

------------------------------------------------------------------------

## 15. Release Boundary

### Required for the first recruiter-platform release

-   User accounts and authentication
-   Company workspaces
-   Company memberships and basic roles
-   Company-scoped conversations and jobs
-   Recruiter job creation and management
-   Backend-enforced tenant isolation
-   Existing AI JD generation, banner, and export workflow
-   Basic dashboard metrics
-   Automated tests for authorization and tenant isolation

### Can follow after the first release

-   Job template management
-   Audit logs
-   MFA and SSO
-   Advanced analytics
-   External job-board integrations
-   ATS features such as candidate pipelines and interview scheduling

------------------------------------------------------------------------

## Final Architecture Principle

Keep the original Roozgar AI generation engine. Add identity, company
tenancy, permissions, and recruiter job management around it.

The key rule is:

**Every company-owned resource must have an explicit owner scope, and
every request must verify that the authenticated user is allowed to
access that scope.**

This creates a practical foundation for a multi-company recruiter
workspace without prematurely building a full ATS.

# 11. Pydantic Schemas — Multi-Tenant Architecture

This section defines the Pydantic v2 schemas required for authentication, company onboarding, team management, AI recruiter conversations, job management and platform administration.

SQLAlchemy models define database structure, whereas Pydantic schemas define API request validation and response serialization.

## 11.1 Implemented Folder Structure (Phase 1 & 2)

```text
app/
├── core/
│   ├── config.py
│   ├── database.py
│   ├── llm.py
│   └── logger.py
├── models/
│   ├── __init__.py
│   ├── base.py
│   ├── user.py
│   ├── company.py
│   ├── company_member.py
│   ├── company_invitation.py
│   ├── conversation.py
│   ├── message.py
│   ├── job_record.py
│   └── job_banner.py
└── schemas/
    ├── base_schema.py
    ├── enums.py
    ├── auth_schemas.py
    ├── user_schemas.py
    ├── company_schemas.py
    ├── company_members_schemas.py
    ├── invitation_schema.py
    ├── job_schemas.py
    ├── chat_schemas.py
    └── banner_schemas.py
```

*(Note: `admin_schemas.py`, `subscription_schemas.py`, and `audit_schemas.py` below are deferred post-MVP per Ponytail scope rules.)*

## 11.2 enums.py

Centralized `UPPERCASE` string enums used across API schemas and DB defaults.

- `UserStatusEnum`: `ACTIVE`, `INACTIVE`
- `CompanyStatusEnum`: `PENDING`, `ACTIVE`, `SUSPENDED`, `REJECTED`
- `CompanyRoleEnum`: `OWNER`, `ADMIN`, `HR_MANAGER`, `RECRUITER`, `VIEWER`
- `InvitationStatusEnum`: `PENDING`, `ACCEPTED`, `EXPIRED`, `REVOKED`
- `JobStatusEnum`: `DRAFT`, `CONFIRMED`, `PUBLISHED`, `ARCHIVED`
- `SenderEnum`: `USER`, `ASSISTANT`, `SYSTEM`
- `PhaseEnum`: `GREETING`, `QUESTIONING`, `PREVIEW`, `BANNER`, `COMPLETED`
- `JDFormatEnum`: `MODERN_TECH`, `CORPORATE_FORMAL`, `STARTUP_STORY`
- `WorkArrangementEnum`: `REMOTE`, `HYBRID`, `ONSITE`
- `EmploymentTypeEnum`: `FULL_TIME`, `PART_TIME`, `CONTRACT`, `INTERNSHIP`
- `SeniorityLevelEnum`: `ENTRY`, `JUNIOR`, `MID`, `SENIOR`, `LEAD`, `EXECUTIVE`
- `MediaTypeEnum`: `PDF`, `DOCX`, `IMAGE`

*(Deferred: `SubscriptionStatusEnum`)*

---

## 11.3 auth_schemas.py

Handles customer registration, login, token responses and authentication.

### UserRegister
| Field | Type | Required |
|---|---|---|
| full_name | str | Yes |
| email | EmailStr | Yes |
| password | str | Yes |

### UserLogin
| Field | Type | Required |
|---|---|---|
| email | EmailStr | Yes |
| password | str | Yes |

### TokenResponse
| Field | Type |
|---|---|
| access_token | str |
| refresh_token | str |
| token_type | str |

### EmailVerificationRequest
| Field | Type |
|---|---|
| token | str |

### RefreshTokenRequest
| Field | Type |
|---|---|
| refresh_token | str |

### UserRegisterResponse
| Field | Type |
|---|---|
| message | str |
| user | UserResponse |

---

## 11.4 user_schemas.py

Handles user profile information.

### UserResponse
| Field | Type |
|---|---|
| id | UUID |
| full_name | str |
| email | EmailStr |
| profile_image | str or None |
| is_verified | bool |
| is_active | bool |
| last_login_at | datetime or None |
| created_at | datetime |

### UserUpdate
| Field | Type | Required |
|---|---|---|
| full_name | str | No |
| profile_image | str | No |

Password hashes must never be exposed in API responses.

---

## 11.5 company_schemas.py

Handles company registration, workspace details and company administration.

### CompanyCreate
| Field | Type | Required | Notes |
|---|---|---|---|
| name | str | Yes | |
| website_url | HttpUrl | No | Must use HTTPS |
| industry | str | No | |
| company_size | str | No | |
| description | str | No | |
| linkedin_url | HttpUrl | No | Must be `https://...linkedin.com/company/...` |
| location | str | No | |

The authenticated user becomes the initial company owner when the company is created.

### CompanyUpdate
| Field | Type | Required |
|---|---|---|
| name | str | No |
| website_url | HttpUrl | No |
| logo_url | str | No |
| industry | str | No |
| company_size | str | No |
| description | str | No |
| linkedin_url | HttpUrl | No |
| location | str | No |

### CompanyResponse
| Field | Type |
|---|---|
| id | UUID |
| name | str |
| slug | str |
| website_url | str or None |
| logo_url | str or None |
| industry | str or None |
| company_size | str or None |
| description | str or None |
| linkedin_url | str or None |
| location | str or None |
| status | CompanyStatusEnum |
| created_at | datetime |

### CompanyApprovalRequest
| Field | Type |
|---|---|
| status | CompanyStatusEnum |

Only authorized Roozgar AI administrators can approve, reject or suspend companies.

### CompanyListResponse
| Field | Type |
|---|---|
| items | list[CompanyResponse] |
| total | int |
| page | int |
| size | int |

---

## 11.6 company_members_schemas.py

Handles company team members and role management.

### CompanyMemberCreate
| Field | Type | Required |
|---|---|---|
| user_id | UUID | Yes |
| role | CompanyRoleEnum | Yes |

### CompanyMemberUpdate
| Field | Type | Required |
|---|---|---|
| role | CompanyRoleEnum | No |
| status | UserStatusEnum | No |

### CompanyMemberResponse
| Field | Type |
|---|---|
| id | UUID |
| user_id | UUID |
| company_id | UUID |
| full_name | str |
| email | EmailStr |
| role | CompanyRoleEnum |
| status | UserStatusEnum |
| joined_at | datetime |

### CompanyMemberListResponse
| Field | Type |
|---|---|
| items | list[CompanyMemberResponse] |
| total | int |

---

## 11.7 invitation_schema.py

Handles recruiter and HR team invitations.

### InvitationCreate
| Field | Type | Required |
|---|---|---|
| email | EmailStr | Yes |
| role | CompanyRoleEnum | Yes |

### InvitationAccept
| Field | Type |
|---|---|
| token | str |

### InvitationResponse
| Field | Type |
|---|---|
| id | UUID |
| company_id | UUID |
| email | EmailStr |
| role | CompanyRoleEnum |
| status | InvitationStatusEnum |
| expires_at | datetime |
| created_at | datetime |

The raw invitation token should only be delivered through the invitation link. Never return the stored token hash.

---

## 11.8 admin_schemas.py *(Deferred Post-MVP)*

Handles Roozgar AI internal administrator operations.

### AdminLogin
| Field | Type |
|---|---|
| email | EmailStr |
| password | str |

### AdminResponse
| Field | Type |
|---|---|
| id | UUID |
| full_name | str |
| email | EmailStr |
| role | str |
| is_active | bool |

### AdminTokenResponse
| Field | Type |
|---|---|
| access_token | str |
| token_type | str |

Customer authentication and administrator authentication must have separate authorization checks.

---

## 11.9 subscription_schemas.py *(Deferred Post-MVP)*

Handles company subscription information.

### SubscriptionCreate
| Field | Type | Required |
|---|---|---|
| plan_name | str | Yes |
| billing_cycle | str | No |
| starts_at | datetime | Yes |
| expires_at | datetime | No |

### SubscriptionResponse
| Field | Type |
|---|---|
| id | UUID |
| company_id | UUID |
| plan_name | str |
| status | SubscriptionStatusEnum |
| billing_cycle | str or None |
| starts_at | datetime |
| expires_at | datetime or None |

---

## 11.10 audit_schemas.py *(Deferred Post-MVP)*

Handles audit log responses.

### AuditLogResponse
| Field | Type |
|---|---|
| id | UUID |
| company_id | UUID or None |
| user_id | UUID or None |
| admin_user_id | UUID or None |
| action | str |
| resource_type | str or None |
| resource_id | UUID or None |
| details | dict or None |
| ip_address | str or None |

---

## 11.11 Implemented Core AI & Job Schemas (Phase 2)

- **`job_schemas.py`**: `JobDetails`, `KnockoutQuestion`, `KnockoutCriteria`, `JobTags`, `JobDescriptionDraft`, `CompleteJobBundle`, `JobRecordCreate`, `JobRecordUpdate`, `JobRecordResponse`, `JobListResponse`.
- **`chat_schemas.py`**: `MessageAttachment`, `MessageCreate`, `MessageResponse`, `ConversationCreate`, `ConversationResponse`, `DiffItem`, `DiffPreview`, `ChatRequest`, `ChatResponse`.
- **`banner_schemas.py`**: `BrandPalette`, `BrandDetails`, `BannerStyleOptions`, `BannerResponse`.
- **`base_schema.py`**: `BaseResponseSchema` (`ConfigDict(from_attributes=True)`).|