# OpsMind — Software Requirements Specification (SRS)

**AI-Native Operations Platform (SaaS)**  
**Version 2.1 · December 7, 2026**

OpsMind is a multi-tenant, department-scoped SaaS platform where companies connect their tools and build no-code AI workflows that execute office jobs automatically, safely, and with a human in the loop.

---

## Table of Contents

1. Introduction
2. Overall description
3. System architecture
4. Use cases
5. Functional requirements
6. AI features
7. Non-functional requirements
8. Database design
9. UML diagrams
10. Deployment
11. Scalability and usability
12. Testing and acceptance
13. Complete System Development Flow

---

## 1. Introduction

### 1.1 Purpose
This document describes what OpsMind does and how it is designed and implemented at a system level (Version 2.1). It serves as the single authoritative reference for database design, architecture, implemented code, and verification tests, with every requirement traceable via unique IDs (`FR-x`, `UC-xx`, `AI-x`, `NFR-x`, `AC-x`).

### 1.2 Scope

- Sign-up, login, password reset, workspace switching, teams, **two-layer RBAC** (Company roles: `Owner`, `Admin`, `Member` [DB enum: `viewer`]; Department roles: `Admin`, `Builder`, `Reviewer`, `Viewer`), password-only encrypted invitation completion (`POST /invitations/complete`), Stripe Test Mode subscription plans (`Free (free)`, `Pro (starter)`, `Advance (pro)`), and plan quota enforcement (`HTTP 402`).
- Department-scoped isolation across 5 business departments (Customer Support, Finance, Sales, Legal, Internal Operations) with strict cross-department connector blocking.
- A no-code drag-and-drop visual workflow builder (`@xyflow/react`) with version management (`draft`, `in_review`, `published`, `archived`).
- A PostgreSQL-backed custom Python DAG workflow execution engine (`dept_executor.py`) supporting HITL pause/resume, idempotent external actions (`action_logs`), and step-by-step replay.
- A centralized Review Inbox for human approve / **edit-and-approve** / reject decisions on paused workflow runs, with structured extraction review cards (`extract_1`).
- AI & Hybrid RAG modules: Groq/Gemini Model Router with cost caps, structured extraction, classification, grounded Q&A, Microsoft Presidio PII redaction, PostgreSQL FTS (GIN) + `pgvector` HNSW (Gemini 384-dim) fused via Reciprocal Rank Fusion (RRF), and built-in eval sets.
- **7 real Composio/OAuth department connectors**: Gmail (live polling + resolved email display), Slack, HubSpot CRM, Zoho Books (with auto-create vendor), Google Drive, Google Calendar, and Google Sheets. Stripe is used only as the platform billing provider (see `FR-2`), not as a department connector.
- 6 pre-seeded department workflow templates: Support Reply, Supplier Invoice Processing (with Zoho Books + `#finance` Slack), Sales Lead Management (HubSpot CRM), Contract Review, Weekly Report, and Policy Q&A — plus blank custom workflow authoring (e.g., Demo Booking).
- **In-App Notifications**: Role- and department-scoped notifications with unread count polling and per-user category preferences.
- **Super Admin Platform Console** (`/platform/*` & `/superadmin/*`): Isolated platform administration with TOTP MFA, session tracking with refresh rotation & replay detection, company lifecycle/limit overrides, user disable/enable, billing/refund oversight, AI kill-switch/usage monitoring, integrations/system health, and security audit logs.
- **Production Container Deployment**: Docker Compose + Caddy (automatic TLS) + Nginx SPA reverse proxy.

**Out of scope:**
- Native mobile applications (iOS / Android).
- Self-hosted / on-premise enterprise installers.
- Custom LLM model training or fine-tuning.
- Third-party connector marketplace and standalone public Python SDK package.
- Live production credit-card billing (Stripe Test Mode Sandbox is active).
- Super Admin alerting UI and storage-cleanup UI (the underlying database tables exist but are inactive).

### 1.3 Simple terms

| Term | Simple meaning |
|---|---|
| **Tenant / Workspace** | One customer organization; all data is isolated via `tenant_id` and PostgreSQL Row-Level Security (RLS). |
| **Department** | An isolated unit inside a tenant (Support, Finance, Sales, Legal, Operations) with its own connectors, workflows, department member roles, and private knowledge docs. |
| **Workflow** | A versioned visual DAG of steps (`Classify`, `Extract`, `Retrieve`, `Agent`, `Condition`, `Approval`, `Action`, `Wait`). |
| **Run** | One execution of a published workflow version triggered by an event, schedule, or manual Run Now. |
| **Connector** | A department-scoped link to an external service (Gmail, Slack, HubSpot, Zoho Books, Google Workspace) via Composio or OAuth 2.0. |
| **Human-in-the-loop (HITL)** | Pausing an automated run until an authorized human reviewer approves (optionally after editing the AI draft) or rejects it. |
| **Review inbox** | The screen where reviewers inspect AI proposals, structured extracted fields, evidence, and confidence, edit drafts if needed, and decide Approve or Reject. |
| **Guardrail** | A deterministic safety rule (Presidio PII redaction, secret masking, schema validation) that protects inputs and outputs. |
| **Idempotency** | Ensuring an external action (email, bill, CRM contact) executes at most once via a unique `idempotency_key` in `action_logs`. |
| **Hybrid RAG** | Combining PostgreSQL Full-Text Search (GIN) and `pgvector` semantic search (HNSW) via Reciprocal Rank Fusion (`rrf_k=60`). |
| **Replay** | Re-executing or inspecting a past run step by step to see inputs, retrieved context, decisions, and action outputs. |
| **Stripe Mode** | Automatic detection of `TEST MODE` (`sk_test_`) vs `LIVE` (`sk_live_`) billing environment. |
| **Super Admin** | An isolated OpsMind platform operator (forbidden by DB triggers from holding tenant memberships) who manages platform health, companies, users, billing oversight, and AI controls via `/platform/*`. |

---

## 2. Overall description

### 2.1 Context diagram (DFD Level 0)

```mermaid
flowchart LR
    U["Company Users\n(Company: Owner, Admin, Member\nDept: Admin, Builder, Reviewer, Viewer)"]
    SA["Platform Super Admin\n(/platform/* · TOTP MFA)"]
    OPS(("0\nOpsMind\nAI-Native Operations\nPlatform"))
    EXT["External Services\n(via Composio / OAuth)\nGmail · Slack · HubSpot\nZoho Books · Google Workspace"]
    LLM["LLM Providers\n(Groq & Google Gemini)"]
    PAY["Payment Provider\n(Stripe Test Mode)"]

    U -->|"workflow designs, approvals,\nnotifications, dashboard requests"| OPS
    OPS -->|"results, review tasks,\nnotifications, reports"| U
    SA -->|"MFA auth, company/user/AI/billing\nplatform controls"| OPS
    OPS -->|"platform metrics, security logs,\nbilling & health status"| SA
    OPS -->|"actions: Gmail, Slack, HubSpot,\nZoho Books, Google Workspace"| EXT
    EXT -->|"polled events, history,\nsynced docs"| OPS
    OPS -->|"PII-redacted prompts,\nchunks"| LLM
    LLM -->|"structured JSON, drafts,\n384-dim embeddings"| OPS
    OPS -->|"checkout & portal\nsession requests"| PAY
    PAY -->|"signed subscription &\ninvoice webhooks"| OPS
```

*Figure 1: Context diagram (DFD Level 0)*

### 2.2 Main features
1. **Visual no-code workflow builder:** Companies design and version AI workflows visually using React Flow (`@xyflow/react`) without writing code.
2. **Custom DAG execution engine:** Executes dynamic JSON workflow graphs with PostgreSQL state persistence, HITL pause/resume, idempotency, and step-by-step replay.
3. **7 real department-scoped connectors:** Gmail, Slack, HubSpot, Zoho Books, Google Drive, Google Calendar, and Google Sheets via Composio Managed Auth & OAuth 2.0. Stripe is used solely for platform billing.
4. **Hybrid RAG Knowledge Hub:** `.pdf`, `.docx`, `.txt`, and `.md` ingestion with Presidio PII scrubbing, Gemini 384-dim embeddings, GIN FTS + `pgvector` HNSW, and RRF ranking.
5. **Review inbox & guardrails:** Human approval gates for risky/mismatched items with inline draft editing before approval, structured extraction cards, and deterministic PII/token redaction.
6. **Stripe Test Mode billing & quotas:** Self-serve `Free (free)`, `Pro (starter)`, and `Advance (pro)` plans with usage bars, Stripe Checkout upgrades (including Pro → Advance with replaced-subscription cancellation), Customer Portal, signed webhooks, deleted-customer auto-heal, and `HTTP 402` quota enforcement.
7. **Two-layer RBAC & In-App Notifications:** Company-level (`Owner`, `Admin`, `Member [viewer]`) and per-department (`Admin`, `Builder`, `Reviewer`, `Viewer`) role isolation, plus role/department-scoped in-app notifications.
8. **Super Admin Platform Console:** Isolated platform administration with TOTP MFA, session replay detection, tenant lifecycle/quota overrides, billing/refund oversight, AI kill-switch controls, and security audit logs.

### 2.3 Users

#### Company-Level Roles (Workspace Scope)

| Role (UI Display) | DB Enum Value | What they do |
|---|---|---|
| **Owner** | `owner` | Automatically assigned upon signup/workspace creation. Manages Stripe billing (`billing.manage`), plans, regions, members, departments, connectors, and all workspace settings. |
| **Admin** | `admin` | Invited at company level. Manages members, invitations, department assignments, connectors, policies, audit logs, and has full override access across all departments. |
| **Member** | `viewer` | Invited at company level (base workspace access only; cannot access company billing, settings, or connectors unless granted department admin). All operational permissions are granted per department via Department Roles below. |

#### Department-Level Roles (Assigned per Department after Joining)

| Department Role | DB Enum Value | What they do inside the assigned department |
|---|---|---|
| **Department Admin** | `admin` | Manages department workflows (publish/pause/resume/delete), department connections, Knowledge Base documents, approvals, run replays, and non-admin member roles within that department. |
| **Builder** | `builder` | Designs, tests, edits, runs, and submits department workflows for review; uploads, deletes, and syncs department-private Knowledge Base documents; replays department runs. |
| **Reviewer** | `reviewer` | Operates the department Review Inbox: inspects AI proposals/extracted fields/evidence, optionally edits AI drafts, and approves or rejects paused workflow runs. |
| **Viewer** | `viewer` | Read-only access to assigned department dashboards, workflows, Knowledge Base, and execution run history. |

#### Platform-Level Operator (Isolated from Tenants)

| Platform Role | Scope | What they do |
|---|---|---|
| **Super Admin** | `/platform/*` (`platform_admins`) | Operates the isolated OpsMind Platform Console (TOTP MFA required): monitors system health, integrations, AI usage, and Stripe billing/refunds; manages company lifecycle/limit overrides, user disable/enable, AI kill-switches, announcements, and security logs. Forbidden by DB triggers from belonging to any tenant. |

### 2.4 Assumptions
- **A-1:** Companies have accounts on external tools (Gmail, Slack, HubSpot, Zoho Books, Google Workspace) authorized through Composio or OAuth 2.0.
- **A-2:** Free/developer tiers of Supabase, Groq, Google Gemini, Composio, and Stripe Sandbox are configured in `backend/.env` (or `.env.production` in Docker deployments).
- **A-3:** Users access OpsMind through a modern desktop web browser over HTTPS.
- **A-4:** Local Stripe webhook testing uses the Stripe CLI (`stripe listen`) forwarding signed events to `/api/v1/billing/webhook`.
- **A-5:** If the Gemini Embedding API is unavailable, Knowledge Hub gracefully falls back to PostgreSQL Full-Text Search (fail-open).

---

## 3. System architecture

### Layers diagram

```mermaid
flowchart TB
    subgraph PRES["Presentation Layer"]
        SPA["React 19 + TypeScript SPA\nReact Flow canvas · TanStack Query"]
    end
    subgraph APP["Application Layer"]
        API["FastAPI services\nAuth · RBAC · Departments · Workflows\nReview Inbox · Notifications · Billing · Super Admin API"]
    end
    subgraph EXE["Execution Layer"]
        ENG["Custom DAG engine\n(dept_executor.py)"]
    end
    subgraph AIK["AI and Knowledge Layer"]
        ROUTER["Groq / Gemini Model Router\nPresidio PII scrubbing · Guardrails"]
        RAG["Hybrid RAG\nFTS + pgvector + RRF"]
    end
    subgraph INT["Integration Layer"]
        DISP["ActionDispatcher\n7 department connectors"]
    end
    subgraph DATA["Data Layer"]
        PG[("Supabase PostgreSQL\nRLS · pgvector · GIN FTS")]
        STO[("Supabase Storage")]
    end
    SPA --> API --> ENG
    ENG --> ROUTER
    ENG --> RAG
    ENG --> DISP
    API --> PG
    ENG --> PG
    RAG --> PG
    API --> STO
```

*Figure 2: Layers diagram*

### Component diagram

```mermaid
flowchart LR
    subgraph Client
        BROWSER["Browser"]
    end
    subgraph Edge["Edge (production)"]
        CADDY["Caddy\nautomatic TLS"]
        NGINX["Nginx\nSPA + API proxy"]
    end
    subgraph Backend["FastAPI backend"]
        AUTH["Auth + CSRF + payload decryption"]
        TEN["Members · Invitations · Departments"]
        WF["Workflows · Versions · Templates"]
        REV["Review Inbox · Notifications"]
        BILL["Billing · Quotas"]
        SUPER["Super Admin API\n/superadmin/*"]
        EXEC["DAG engine"]
        AIR["AI Router"]
        RET["Retrieval + Embeddings"]
        DISP["ActionDispatcher"]
    end
    subgraph External["External services"]
        SB["Supabase\nAuth · PostgreSQL · Storage"]
        COMP["Composio / OAuth\nGmail · Slack · HubSpot · Zoho Books\nGoogle Drive · Calendar · Sheets"]
        LLM["Groq · Google Gemini"]
        STRIPE["Stripe"]
    end
    BROWSER --> CADDY --> NGINX --> AUTH
    AUTH --> TEN
    AUTH --> WF
    AUTH --> REV
    AUTH --> BILL
    AUTH --> SUPER
    WF --> EXEC
    EXEC --> AIR --> LLM
    EXEC --> RET --> SB
    EXEC --> DISP --> COMP
    BILL --> STRIPE
    TEN --> SB
    WF --> SB
    REV --> SB
```

*Figure 3: Component diagram*

### Layer explanation
- **Presentation:** React 19 + TypeScript SPA with warm light/dark editorial theme, React Flow canvas, TanStack Query caching (`staleTime: 30s`), Vite HTTPS dev proxy (with client file warmup), and Nginx SPA reverse proxy in production; contains no business logic.
- **Application:** FastAPI services handling Supabase JWT/cookie auth, hybrid RSA-OAEP + AES-256-GCM payload decryption, CSRF middleware, two-layer RBAC (company + department), department management, workflow versioning, Review Inbox, in-app notifications, Stripe billing/quotas, and the isolated Super Admin `/superadmin/*` API.
- **Execution:** Custom Python DAG engine (`dept_executor.py`) persisting every step in PostgreSQL, managing HITL pause/resume and run cancellation, and bridging sync/async calls via `ThreadPoolExecutor`.
- **AI & Knowledge:** Groq/Gemini Model Router, Presidio PII scrubbing, Hybrid RAG (`retrieval.py` + `embeddings.py`), guardrails, and evaluation sets.
- **Integration:** Uniform `ActionDispatcher` (`actions.py`) executing all **7 department connectors** via Composio SDK or direct OAuth/SMTP with unique `idempotency_key` enforcement.
- **Data:** Single source of truth in Supabase PostgreSQL (**46 SQLAlchemy-modeled tables + `alembic_version`**, 40 Alembic migrations) protected by Row-Level Security (`set_rls_context`), superadmin isolation triggers, `pgvector` HNSW, GIN FTS, and Supabase Storage.

### Full system architecture with end-to-end workflow

```mermaid
flowchart LR
    T["Trigger\nGmail poll · Drive event\nSchedule · Run Now"] --> Q{"Plan quota\navailable?"}
    Q -- "No" --> E402["HTTP 402\nupgrade prompt"]
    Q -- "Yes" --> ENG["DAG engine\nruns and run_steps"]
    ENG --> AI["AI nodes\nClassify · Extract · Retrieve · Agent\nPII scrubbing + Model Router"]
    AI --> C{"Approval\nrequired?"}
    C -- "Yes" --> HITL["Review Inbox\nwaiting_approval"]
    HITL -- "Approve / Edit" --> ACT
    HITL -- "Reject" --> CAN["Run cancelled"]
    C -- "No" --> ACT["ActionDispatcher\nidempotent external action"]
    ACT --> LOG["action_logs · audit_logs\nnotifications · replay"]
```

*Figure 4: Full system architecture with end-to-end workflow*

### 3.1 Tech stack

| Part | Tool | Why we use it |
|---|---|---|
| **Frontend** | React 19 + TypeScript + Vite 8 | Fast, strongly typed SPA with HTTPS dev proxy and client warmup. |
| **UI styling** | Tailwind CSS v4 + Radix UI + Lucide | Warm editorial light/dark workspace design and accessible dialogs/dropdowns. |
| **Workflow canvas** | React Flow (`@xyflow/react` v12) | Drag-and-drop visual DAG editor with handles and MiniMap. |
| **Data fetching** | TanStack React Query v5 | 30s `staleTime` caching, live Review Inbox/notification polling, and instant cache invalidation. |
| **Backend** | Python 3.12 + FastAPI + Uvicorn | High-performance typed APIs, OpenAPI docs, and async support. |
| **Validation** | Pydantic v2 + `pydantic-settings` | Strict request/response (`extra="forbid"`), workflow DAG, and AI JSON validation. |
| **ORM & migrations** | SQLAlchemy 2.x (`psycopg` v3) + Alembic | 40 versioned migrations, `pool_pre_ping`, `pool_recycle=180`, TCP keepalives. |
| **Database & Vector** | Supabase PostgreSQL + `pgvector` + GIN FTS | Multi-tenant RLS, relational data, and Hybrid RAG in one database. |
| **Auth & Storage** | Supabase Auth + Supabase Storage | HTTPOnly JWT cookies, TOTP MFA for Super Admin, and `.pdf/.docx/.txt/.md` binary storage. |
| **Workflow Engine** | Custom Python DAG Engine (`dept_executor.py`) | Direct RLS control, dynamic JSON graph execution, reliable HITL pause/resume. |
| **LLMs & Embeddings** | Groq (`openai/gpt-oss-20b` / `120b`) + Gemini (`gemini-3.5-flash-lite` / `gemini-3.5-flash`, `gemini-embedding-001`) | Cost-aware multi-provider routing with fallback and 384-dim vectors (verified in `backend/app/core/config.py`). |
| **PII & Security** | Microsoft Presidio + Regex + Fernet + RSA-OAEP/AES-256-GCM + CSRF Middleware | Outbound PII redaction, token masking, encrypted connector credentials, encrypted auth payloads, and CSRF protection. |
| **Integrations** | Composio SDK + Direct OAuth2 / SMTP | Managed auth and execution across all **7 business connectors**. |
| **Billing** | Stripe Python SDK v17 + Stripe CLI | Test Mode Checkout, Customer Portal, signed webhooks, invoice/refund sync, and quota gates. |
| **Container & Proxy** | Docker Compose + Caddy + Nginx | Production container orchestration with automatic TLS and `real_ip` / `$forwarded_proto` forwarding. |
| **Testing & Lint** | Pytest + Ruff + Vitest + oxlint + TypeScript (`tsc`) | Automated backend & frontend unit/integration tests, zero-error linting, and static type checking. |

---

## 4. Use cases

### Use case diagram

```mermaid
flowchart LR
    OWN(["Company Owner"])
    ADM(["Company Admin"])
    DADM(["Department Admin"])
    BLD(["Builder"])
    REVW(["Reviewer"])
    VW(["Viewer / Member"])
    SA(["Platform Super Admin"])

    UC01("UC-01 Sign up and create workspace")
    UC02("UC-02 Connect a department tool")
    UC03("UC-03 Build, review and publish a workflow")
    UC04("UC-04 AI workflow run executes")
    UC05("UC-05 Review AI action")
    UC06("UC-06 Upload knowledge and ask Policy Q&A")
    UC07("UC-07 View dashboards and run history")
    UC08("UC-08 Upgrade and manage subscription")
    UC09("UC-09 Replay a past run")
    UC10("UC-10 Operate Super Admin console")

    OWN --> UC01
    OWN --> UC08
    OWN --> UC02
    ADM --> UC02
    DADM --> UC02
    DADM --> UC03
    BLD --> UC03
    BLD --> UC06
    BLD --> UC09
    DADM --> UC09
    ADM --> UC09
    REVW --> UC05
    DADM --> UC05
    VW --> UC07
    VW --> UC06
    SA --> UC10
    UC03 -.-> UC04
    UC04 -.-> UC05
```

*Figure 5: Use case diagram*

### 4.1 Main use cases

#### UC-01 Sign up and create workspace
1. User registers with email and password via Supabase Auth (credentials encrypted client-side via RSA-OAEP + AES-256-GCM).
2. User creates a workspace with a unique slug and data region (`us` or `eu`).
3. System creates the tenant, automatically assigns the user Company `Owner`, seeds the 5 departments, creates an active `Free (free)` subscription (\$5 AI cap), and opens the dashboard.

#### UC-02 Connect a department tool
1. Company Owner/Admin or Department Admin selects a department and clicks Connect on one of the 7 supported providers (Gmail, Slack, HubSpot, Zoho Books, Google Drive, Google Calendar, Google Sheets).
2. System generates a department-scoped Composio Connect Link (`{tenant_id}:dept:{department_id}`).
3. Admin authorizes access; system encrypts tokens with Fernet, resolves actual Gmail address (`GMAIL_GET_PROFILE`), and marks the connection healthy.

#### UC-03 Build, review and publish a workflow
1. Department Builder (or Admin) creates a new workflow (seeded with a starter node) or selects one of the 6 templates.
2. Builder configures trigger and drags/connects nodes (`Classify`, `Extract`, `Retrieve`, `Agent`, `Condition`, `Approval`, `Action`, `Wait`) on React Flow.
3. Builder saves draft, submits for review, and Company Owner/Admin or Department Admin activates it (enforcing active workflow plan quota).

#### UC-04 AI workflow run executes
1. A trigger fires (Gmail Poll, Drive event, schedule, or manual Run Now).
2. Engine verifies monthly run quota (`enforce_plan_limit`), runs AI/RAG/Condition steps, and records redacted step outputs.
3. If approval is required, run pauses in `waiting_approval` and notifies department reviewers; otherwise `ActionDispatcher` executes the external action idempotently.

#### UC-05 Review AI action (HITL)
1. Department Reviewer (or Admin) opens Review Inbox and inspects the AI proposal, structured extracted fields card (`extract_1`), evidence sources, and confidence score.
2. Reviewer optionally edits the AI-proposed response inline, then clicks **Approve** (resuming downstream external actions with the approved/edited text) or **Reject** (canceling the run).

#### UC-06 Upload Knowledge Base & ask Policy Q&A
1. Department Builder/Admin uploads a `.pdf`, `.docx`, `.txt`, or `.md` policy document scoped to their assigned department (`department_private`), or Company Owner/Admin uploads a `company_shared` document.
2. System extracts text, chunks (1000/150), scrubs PII, embeds (384-dim), and indexes in GIN FTS + `pgvector` HNSW.
3. Policy Q&A retrieves top-k passages via RRF and posts a source-cited answer to `#policy-qa` (or escalates to Review Inbox if no reliable source exists).

#### UC-07 View dashboards and run history
1. User opens the Overview dashboard or the Workflow Runs modal.
2. System shows per-step redacted inputs, outputs, and errors for the departments the user can access.

#### UC-08 Upgrade and manage Stripe subscription
1. Company Owner opens Settings, checks `TEST MODE` badge and live usage bars, and clicks Upgrade to `Pro` or `Advance`.
2. System creates/auto-heals Stripe Customer and redirects to Stripe Hosted Checkout (including when upgrading from `Pro` to `Advance`).
3. Owner pays with test card `4242 4242 4242 4242`; signed webhook + `/billing/verify-session` activate the plan, cancel any replaced prior subscription, raise AI/workflow/member/run quotas, record invoice telemetry, and enable Manage Billing portal.

#### UC-09 Replay a past run
1. Company Owner/Admin or Department Admin/Builder opens a past run of an accessible department.
2. User triggers **Replay** to re-inspect or re-run the execution trace.

#### UC-10 Operate Super Admin Platform Console
1. Platform Super Admin signs in at `/platform/login` and completes TOTP MFA verification (or uses a one-time recovery code); system issues HTTPOnly Super Admin cookies with refresh-token rotation and replay detection.
2. Super Admin inspects platform Overview, System Health, Integrations, AI Usage, and Stripe Billing (invoices & refunds).
3. Super Admin performs governed operational actions: suspend/reactivate/soft-delete/permanent-delete a company, apply tenant quota/limit overrides, disable/enable a user account, toggle global AI kill-switches, or inspect immutable `platform_security_logs`.

---

## 5. Functional requirements

### FR-1 Accounts, departments and RBAC
- **FR-1.1:** Users shall sign up, log in, log out, and reset passwords via Supabase Auth with HTTPOnly JWT cookies, auto-refresh, and client-side hybrid RSA-OAEP + AES-256-GCM credential encryption.
- **FR-1.2:** A workspace shall contain 5 isolated departments (Customer Support, Finance, Sales, Legal, Internal Operations) with explicit per-department member assignments (`department_members`).
- **FR-1.3:** The system shall enforce **two-layer RBAC**:
  - **Company level:** `Owner` (auto-assigned on signup), `Admin`, and `Member` (stored as `viewer` in `memberships.role`, displayed as `Member` in UI). Only `Admin` and `Member` (`viewer`) shall be invitable via `POST /invitations` or assignable via `PATCH /members/{user_id}` (`owner` only assignable by an existing Owner).
  - **Department level:** Four roles per department (`Admin`, `Builder`, `Reviewer`, `Viewer` in `department_members.role`, defaulting to `viewer` when omitted). Company `Owner` and `Admin` retain full override access across all departments; Company `Member` (`viewer`) users shall only access assigned departments, where their department role governs workflow authoring, Knowledge Base writes/deletes/syncs, Review Inbox decisions, and run replays.
- **FR-1.4:** Company Admins/Owners shall invite members via 7-day SHA-256 hashed tokens subject to plan member limits. Invited users shall complete onboarding on `/accept-invite?token=...` via `POST /invitations/complete` using **password-only submission** (min 12 characters, RSA+AES-GCM encrypted; no email input or Sign-In/Sign-Up tab switching). The backend shall resolve the real email and exact invited role from the token, auto-confirm new accounts via Supabase Admin API (`email_confirm=True`) or fall back to login for existing accounts, accept the invitation with the exact invited role, set HTTPOnly session cookies, and redirect directly to the Dashboard. Removing a member from a company (`DELETE /members/{user_id}`) shall delete only their `memberships` and `department_members` records for that tenant while preserving their global `users`/Supabase account and audit history.
- **FR-1.5:** Every tenant-scoped record shall be isolated by `tenant_id` and PostgreSQL Row-Level Security (`set_rls_context`).

### FR-2 Stripe subscription billing, metering and plan quotas
- **FR-2.1:** Workspaces shall operate on 3 plans (Display Name / DB `Plan` Enum):
  - **Free (`free`):** \$0/mo — 3 active workflows, 3 members, 100 runs/mo, \$5 AI cap.
  - **Pro (`starter`):** \$29/mo — 15 active workflows, 15 members, 2,500 runs/mo, \$50 AI cap.
  - **Advance (`pro`):** \$99/mo — Unlimited active workflows/members/runs, \$250 AI cap.
- **FR-2.2:** Backend shall detect `stripe_mode` (`test`, `live`, `unconfigured`) from `STRIPE_SECRET_KEY` and display the corresponding badge in Settings.
- **FR-2.3:** Owners shall upgrade via Stripe Hosted Checkout (`POST /billing/checkout-session`), including **Pro → Advance** upgrades (which shall open Checkout and cancel the replaced subscription upon completion), verify return (`POST /billing/verify-session`), and manage/cancel via Stripe Customer Portal (`POST /billing/portal-session`), with automatic recovery if a Stripe customer was deleted.
- **FR-2.4:** Signed Stripe webhooks (`POST /billing/webhook` & `/api/v1/billing/webhook`) shall synchronize `subscriptions`, `tenants.plan`, `monthly_ai_cost_cap_usd`, `billing_invoices`, `billing_refunds`, and `stripe_webhook_events` idempotently across activation, update, `past_due`, cancellation, and `customer.deleted`.
- **FR-2.5:** Exceeding active workflows, members (active + pending invites), or monthly runs shall return `HTTP 402 Payment Required` with an upgrade prompt (subject to any active `tenant_limit_overrides`).

### FR-3 Workflow builder & templates
- **FR-3.1:** React Flow canvas shall support `classify`, `extract`, `retrieve`, `agent`, `condition`, `approval`, `action`, and `wait` nodes with manual, event, and schedule triggers.
- **FR-3.2:** Blank new workflows shall initialize with a starter node to pass `min_length=1` DAG validation.
- **FR-3.3:** Workflows shall be versioned (`draft`, `in_review`, `published`, `archived`) with explicit flush on version archival prior to publishing.
- **FR-3.4:** Six pre-seeded department templates shall be ready out of the box (Support Reply, Supplier Invoice Processing — extracting `vendor_name` and `has_red_flags` with strict condition checks — Sales Lead Management, Contract Review, Weekly Report, Policy Q&A).

### FR-4 Workflow execution engine & Review Inbox
- **FR-4.1:** Custom Python DAG engine (`dept_executor.py`) shall persist `runs` and `run_steps` in PostgreSQL and support cooperative cancellation via `run_cancel_requests`.
- **FR-4.2:** Approval nodes shall pause runs (`waiting_approval`), create Review Inbox tasks, display structured extracted data (`extract_1`) as a formatted review card, allow reviewers to edit the AI-proposed response inline before approval, and resume or cancel upon reviewer decision.
- **FR-4.3:** External actions shall execute at most once via unique `idempotency_key` in `action_logs`.
- **FR-4.4:** Past runs shall be inspectable step by step and replayable by Company Owner/Admin or Department Admin/Builder.

### FR-5 Connectors & Hybrid RAG Knowledge Hub
- **FR-5.1:** **7 real department connectors** (Gmail, Slack, HubSpot, Zoho Books, Google Drive, Google Calendar, Google Sheets) shall execute via Composio SDK or direct OAuth/SMTP with Fernet-encrypted credentials. Stripe is not a department connector; it is exclusively the billing provider under `FR-2`.
- **FR-5.2:** Cross-department connector fallback shall be strictly prohibited and audited.
- **FR-5.3:** Gmail connections shall display the actual resolved email address (`GMAIL_GET_PROFILE`) and allow multiple departments within a tenant to share a Gmail account.
- **FR-5.4:** Zoho Books shall auto-resolve `organization_id`, `vendor_id` (matching existing contacts or **auto-creating** a missing vendor), and expense `account_id`; HubSpot and Google Calendar shall auto-recover verified contact/attendee emails from trigger context when LLM output is PII-redacted.
- **FR-5.5:** Knowledge Hub shall ingest `.pdf`, `.docx`, `.txt`, `.md` (max 10 MB) into Supabase Storage, chunk (1000/150), scrub PII, embed (384-dim), and retrieve top-k passages via FTS (GIN) + `pgvector` (HNSW) + RRF (`rrf_k=60`). Write/delete/sync operations on `department_private` documents and department connections shall be authorized by department role (`Admin`/`Builder`) even when the user's company role is `Member` (`viewer`).

### FR-6 In-App Notifications
- **FR-6.1:** The system shall emit role- and department-scoped in-app notifications (`notifications` table) for Approvals, Run failures, Connector alerts, Billing events, and Team changes (such as member invitations).
- **FR-6.2:** Users shall view unread notification counts (`GET /notifications/unread-count`), mark notifications read, and configure per-category notification preferences in Settings.

### FR-7 Super Admin Platform Console
- **FR-7.1:** Platform Super Admins shall authenticate via isolated `/superadmin/auth/*` endpoints with mandatory TOTP MFA (`platform_admin_mfa_challenges`, `platform_admin_recovery_codes`) and tracked sessions (`platform_admin_sessions`) enforcing refresh-token rotation and replay detection.
- **FR-7.2:** Database triggers (`trg_memberships_forbid_superadmin`, `trg_invitations_forbid_superadmin`, `trg_department_members_forbid_superadmin`) shall prohibit Super Admin identities from holding any tenant membership, invitation, or department assignment.
- **FR-7.3:** Super Admins shall view and manage companies (`/superadmin/companies/*`: list, detail, stats, suspend, reactivate, soft-delete, permanent-delete with confirmation gate, and `tenant_limit_overrides`) and users (`/superadmin/users/*`: list, detail, disable/enable).
- **FR-7.4:** Super Admins shall monitor platform health, integrations, Stripe Test Mode billing/invoices/refunds (`/superadmin/billing/*`), AI usage telemetry, and global AI controls/kill-switches (`platform_ai_control`).
- **FR-7.5:** Super Admins shall manage platform settings, announcements (`platform_announcements`), and inspect immutable `platform_security_logs`. Super Admin alerting and storage-cleanup interfaces are not part of this release.

---

## 6. AI features

### AI must
- **AI-1 Classify and route:** Assign typed labels and confidence scores to inbound emails and sales leads.
- **AI-2 Extract structured data:** Convert unstructured invoices (including `vendor_name` and `has_red_flags`), contracts, and leads into Pydantic-validated JSON fields with confidence.
- **AI-3 Ground answers in Hybrid RAG:** Retrieve tenant/department-scoped knowledge chunks (`top_k=5`, RRF) and cite sources (`require_sources=True`).
- **AI-4 Escalate to humans deterministically:** Pause and route mismatches, risky contracts, high-value refunds, or unknown policy questions to Review Inbox.
- **AI-5 Route models & enforce cost caps:** Route across Groq (`openai/gpt-oss-20b` / `openai/gpt-oss-120b`) primary and Google Gemini (`gemini-3.5-flash-lite` / `gemini-3.5-flash`) fallback with retries, circuit breaker, offline fallback, global `platform_ai_control`, and tenant `monthly_ai_cost_cap_usd`.
- **AI-6 Scrub PII & secrets:** Anonymize outbound prompts and document chunks using Microsoft Presidio + regex, and redact tokens (`xoxb-...`, JWTs, Bearer) in logs.

### AI must not
- **AI-N1:** Never execute external actions outside the department's authorized connector list.
- **AI-N2:** Never leak raw PII or secrets into external LLM prompts or UI step logs.
- **AI-N3:** Never fabricate policy facts when `retrieve_1.match_count == 0` — escalate instead.
- **AI-N4:** Never repeat an external side effect on retry (enforced by `action_logs` idempotency).

### How we check the AI

| Check | How | Target |
|---|---|---|
| **Built-in eval sets** | Seeded test cases per workflow (`template_seed.py` -> `eval_sets` / `eval_results`) | Verified accuracy across all 6 templates |
| **PII & Secret Guardrails** | Presidio + regex scrubbing + token masking (`guardrails.py`) | Zero raw secrets/PII in logs or embeddings |
| **Grounding** | `cond_1`: `retrieve_1.match_count > 0 and agent_1.has_reliable_source == True` | Cited answer or Review Inbox escalation |
| **Cost Metering** | Tracked per run in `ai_runs` and `usage_records` | Never exceeds tenant monthly AI cost cap |

---

## 7. Non-functional requirements

| ID | Area | Requirement |
|---|---|---|
| **NFR-1** | **Speed** | Standard CRUD reads respond under 500 ms (p95); Hybrid RAG uses GIN + HNSW indexes for sub-second retrieval; frontend uses TanStack Query `staleTime: 30s` and Vite client warmup; platform overview/company stats use collapsed SQL queries. |
| **NFR-2** | **Tenant Isolation** | Every business table enforces PostgreSQL RLS (`set_rls_context`) + explicit `tenant_id` filtering; DB triggers isolate Super Admin identities from tenant tables. |
| **NFR-3** | **Department Isolation** | Cross-department connector access is blocked and recorded in `audit_logs`. |
| **NFR-4** | **Reliability** | SQLAlchemy uses `pool_pre_ping=True`, `pool_recycle=180`, and TCP keepalives to prevent Supabase idle drops; `action_logs` guarantees idempotency. |
| **NFR-5** | **Fail-Open RAG** | Embedding API outages fall back seamlessly to PostgreSQL Full-Text Search without failing ingestion or search. |
| **NFR-6** | **Security** | Fernet-encrypted connector tokens, SHA-256 invitation hashes, hybrid RSA-OAEP + AES-256-GCM auth/invite payload encryption (`/auth/public-key`), CSRF middleware (`Origin` / `X-Requested-With`), HMAC-verified Stripe webhooks, HTTPOnly JWT cookies, Super Admin TOTP MFA + refresh rotation/replay detection, and security headers. |
| **NFR-7** | **Privacy** | Microsoft Presidio PII redaction before outbound AI/embedding calls and redacted run step previews. |
| **NFR-8** | **Billing Safety** | PCI compliance via Stripe Hosted Checkout/Portal; webhook event-ID idempotency (`stripe_webhook_events`); deleted Stripe customer auto-healing; replaced-subscription cancellation on Pro→Advance upgrade. |
| **NFR-9** | **Usability** | Warm editorial light/dark UI, no-code React Flow builder, password-only invite completion, resolved Gmail labels, live quota progress bars, structured Review Inbox cards with inline draft edit, and one-click approvals. |
| **NFR-10** | **Maintainability** | Typed Python 3.12 + TypeScript, 40 Alembic migrations, `ruff check` (0 errors), `oxlint` (0 errors), `tsc -b` (0 errors), Pytest backend suite, and Vitest frontend suite. |

---

## 8. Database design

### 8.1 ERD (Core Operational & Platform Entities)

```mermaid
erDiagram
    TENANT ||--o{ MEMBERSHIP : "has"
    USER ||--o{ MEMBERSHIP : "joins via"
    TENANT ||--o{ INVITATION : "issues"
    TENANT ||--o{ DEPARTMENT : "contains"
    DEPARTMENT ||--o{ DEPARTMENT_MEMBER : "assigns"
    USER ||--o{ DEPARTMENT_MEMBER : "holds dept role"
    TENANT ||--o{ NOTIFICATION : "emits"
    TENANT ||--o{ SUBSCRIPTION : "subscribes"
    TENANT ||--o{ BILLING_INVOICE : "billed via"
    TENANT ||--o{ TENANT_LIMIT_OVERRIDE : "overrides"
    TENANT ||--o{ USAGE_RECORD : "meters"
    TENANT ||--o{ AUDIT_LOG : "logs"
    DEPARTMENT ||--o{ CONNECTION : "owns"
    DEPARTMENT ||--o{ DOCUMENT : "scopes"
    DOCUMENT ||--o{ DOC_CHUNK : "splits into"
    DEPARTMENT ||--o{ WORKFLOW : "owns"
    WORKFLOW ||--o{ WORKFLOW_VERSION : "versions"
    WORKFLOW_VERSION ||--o{ RUN : "executes"
    RUN ||--o{ RUN_STEP : "records"
    RUN ||--o{ ACTION_LOG : "performs"
    RUN ||--o{ WORKFLOW_APPROVAL : "pauses for"
    RUN ||--o{ AI_RUN : "tracks"
    PLATFORM_ADMIN ||--o{ PLATFORM_ADMIN_SESSION : "authenticates"
    PLATFORM_ADMIN ||--o{ PLATFORM_SECURITY_LOG : "audited in"
```

*Figure 6: Entity relationship diagram (46 tables + `alembic_version`)*

### 8.2 Tables (46 PostgreSQL tables + `alembic_version`)

| Table(s) | What it stores | Status |
|---|---|---|
| `tenants`, `users`, `memberships` | Workspaces (plan `free`/`starter`/`pro`, region, AI cost cap), user identities, and company-level RBAC memberships (`owner`, `admin`, `viewer` [displayed as `Member`]). | Active |
| `invitations`, `api_keys` | 7-day SHA-256 hashed team invitations (`admin`/`viewer`) and scoped API keys. | Active |
| `departments`, `department_members` | 5 isolated business departments, department AI caps, and per-department 4-role assignments (`admin`, `builder`, `reviewer`, `viewer`). | Active |
| `connections`, `oauth_states`, `email_settings` | Department-scoped Composio/OAuth connectors (7 providers; Fernet-encrypted tokens, resolved Gmail address), OAuth state, and SMTP settings. | Active |
| `events` | Polled/received external connector events with deduplication. | Active |
| `workflow_templates`, `workflows`, `workflow_versions` | 6 pre-seeded templates, department workflows, and immutable JSONB versioned DAG definitions. | Active |
| `runs`, `run_steps`, `run_cancel_requests`, `action_logs` | Workflow executions, per-step redacted inputs/outputs, cooperative run cancellation requests, and idempotent external action audit records. | Active |
| `review_tasks`, `workflow_approvals` | Pending and decided HITL Review Inbox approval records (including reviewer-edited draft payloads). | Active |
| `documents`, `doc_chunks` | Knowledge Hub metadata (`scope`, `content_hash`, `storage_path`) + `content_tsv` (GIN) & `embedding` (`Vector(384)`, HNSW). | Active |
| `ai_runs`, `eval_sets`, `eval_results`, `guardrail_events` | LLM token/cost telemetry, accuracy test sets, and PII/secret guardrail logs. | Active |
| `notifications` | Role- and department-scoped in-app user notifications and read state. | Active |
| `subscriptions`, `billing_invoices`, `billing_refunds`, `stripe_webhook_events`, `usage_records`, `tenant_limit_overrides` | Stripe customer/subscription sync (`uq_subscriptions_tenant_id_live`), invoice/refund history, webhook idempotency log, metered usage, and Super Admin quota overrides. | Active |
| `audit_logs`, `alembic_version` | Tenant security/billing audit trail and Alembic schema version (40 migrations). | Active |
| `platform_admins`, `platform_admin_recovery_codes`, `platform_admin_mfa_challenges`, `platform_admin_sessions` | Isolated Super Admin identities, TOTP MFA challenges/recovery codes, and rotating refresh sessions with replay detection. | Active |
| `platform_ai_control`, `platform_heartbeats`, `platform_security_logs`, `platform_settings`, `platform_announcements`, `platform_metric_snapshots` | Super Admin AI kill-switches, worker/system heartbeats, immutable platform security audit logs, global settings, tenant announcements, and metric snapshots. | Active |
| `platform_alerts`, `storage_cleanup_jobs` | Present in the schema (Alembic migrations) but not used by any active feature; no Super Admin alerting or storage-cleanup interface is exposed. | **Inactive** |

### 8.3 Data safety
- Every multi-tenant table enforces `tenant_id` and PostgreSQL Row-Level Security (`set_rls_context`).
- Super Admin isolation triggers prevent platform admin identities from being inserted into `memberships`, `invitations`, or `department_members`.
- Connector credentials are encrypted at rest with Fernet key rotation; invitation tokens are SHA-256 hashed; auth/invite payloads are encrypted in transit with RSA-OAEP + AES-256-GCM.
- `action_logs` enforces a unique `idempotency_key` per external action; `subscriptions` enforces at most one live subscription per tenant; `stripe_webhook_events` guarantees webhook idempotency.
- All schema changes are versioned across 40 Alembic migrations.

---

## 9. UML diagrams

### 9.1 Class diagram (Billing & Core Domain)

```mermaid
classDiagram
    class BillingService {
        +get_stripe_mode() String
        +enforce_plan_limit() void
        +sync_subscription_to_db() void
        +process_stripe_webhook_event() void
        +cancel_replaced_subscription() void
    }
    class Plan {
        <<enumeration>>
        FREE ("Free" / free)
        STARTER ("Pro" / starter)
        PRO ("Advance" / pro)
    }
    class Tenant {
        +id : UUID
        +name : String
        +slug : String
        +plan : Plan
        +monthly_ai_cost_cap_usd : Decimal
    }
    class Department {
        +id : UUID
        +name : String
        +department_type : String
        +monthly_ai_cost_cap_usd : Decimal
    }
    class DepartmentMember {
        +department_id : UUID
        +user_id : UUID
        +role : DepartmentRole
    }
    class Workflow {
        +id : UUID
        +name : String
        +template_key : String
    }
    class WorkflowVersion {
        +version_number : Int
        +definition : JSONB
        +status : String
    }
    class Run {
        +id : UUID
        +status : String
        +started_at : DateTime
    }

    BillingService ..> Tenant : uses
    Tenant ..> Plan
    Tenant "1" -- "0..*" Department : contains
    Department "1" -- "0..*" DepartmentMember : assigns
    Department "1" -- "0..*" Workflow : owns
    Workflow "1" -- "0..*" WorkflowVersion : versions
    WorkflowVersion "1" -- "0..*" Run : executes
```

*Figure 7: Class diagram*

### 9.2 Sequence diagrams

#### SD-1 Finance invoice processing run (Live Gmail -> Zoho Books -> Slack `#finance`)

```mermaid
sequenceDiagram
    autonumber
    participant G as Gmail
    participant E as DAG engine
    participant A as AI Router + RAG
    participant R as Reviewer (Review Inbox)
    participant Z as Zoho Books
    participant S as Slack (finance channel)
    G->>E: New supplier invoice email (poll)
    E->>E: Check monthly run quota
    E->>A: Extract invoice fields (vendor_name, amount, has_red_flags)
    A-->>E: Structured JSON + confidence
    E->>A: Retrieve purchase-order / policy context
    A-->>E: Top-k passages
    E->>E: Condition: PO match and no red flags?
    alt Mismatch or red flags
        E->>R: Pause run (waiting_approval) and create review task
        R->>E: Approve (optionally edited) or Reject
    end
    E->>Z: Match or auto-create vendor
    E->>Z: Create bill (idempotency_key in action_logs)
    Z-->>E: Bill created
    E->>S: Post finance alert
    E->>E: Persist run_steps, audit and notifications
```

*Figure 8: Sequence diagram, Finance invoice processing run*

#### SD-2 Stripe Test Mode upgrade & webhook synchronization

```mermaid
sequenceDiagram
    autonumber
    participant O as Owner (Settings)
    participant B as Backend (billing API)
    participant ST as Stripe
    participant DB as PostgreSQL
    O->>B: POST /billing/checkout-session (Pro or Advance)
    B->>ST: Get or create customer, create Checkout session
    ST-->>O: Hosted Checkout page
    O->>ST: Pay (test card 4242 4242 4242 4242)
    ST-->>O: Redirect back to Settings
    O->>B: POST /billing/verify-session
    B->>ST: Retrieve session and subscription
    B->>ST: Cancel replaced subscription (Pro to Advance)
    B->>DB: Update subscriptions and tenants.plan
    ST->>B: Signed webhook (subscription / invoice events)
    B->>B: Verify HMAC signature and event id
    B->>DB: Upsert subscriptions, billing_invoices, stripe_webhook_events
    B-->>O: Plan active, quotas raised
```

*Figure 9: Sequence diagram, Stripe Test Mode upgrade & webhook sync*

### 9.3 Activity diagram

```mermaid
flowchart TD
    S(["Trigger fires"]) --> Q{"Monthly run quota OK?"}
    Q -- "No" --> X402["Reject with HTTP 402"]
    Q -- "Yes" --> R["Create run (queued -> running)"]
    R --> N["Execute next node"]
    N --> T{"Node type"}
    T -- "Classify / Extract / Retrieve / Agent" --> AI["Scrub PII, call AI router, record step"]
    T -- "Condition" --> CO["Evaluate expression, choose TRUE or FALSE branch"]
    T -- "Wait" --> W["waiting_timer until due"]
    T -- "Approval" --> AP["waiting_approval, create review task"]
    T -- "Action" --> AC["ActionDispatcher with idempotency_key"]
    AI --> M{"More nodes?"}
    CO --> M
    W --> M
    AC --> M
    AP --> D{"Reviewer decision"}
    D -- "Approve / Edit" --> M
    D -- "Reject" --> CA(["cancelled"])
    M -- "Yes" --> N
    M -- "No" --> OK(["succeeded"])
    AI -. "error, retries left" .-> RT["retrying"] -.-> N
    AI -. "error, retries exhausted" .-> F(["failed"])
```

*Figure 10: Activity diagram, one AI workflow run*

### 9.4 State diagrams

#### Run states

```mermaid
stateDiagram-v2
    [*] --> queued
    queued --> running
    running --> waiting_timer: Wait node
    waiting_timer --> running: timer due
    running --> waiting_approval: Approval node
    waiting_approval --> running: Approved
    waiting_approval --> cancelled: Rejected
    running --> retrying: transient error
    retrying --> running
    running --> succeeded: all nodes done
    running --> failed: error
    running --> cancelled: cancel request
    succeeded --> [*]
    failed --> [*]
    cancelled --> [*]
```

*Figure 11: State diagram, workflow run*

#### Subscription & billing states

```mermaid
stateDiagram-v2
    [*] --> Free
    Free --> CheckoutPending: Upgrade (Stripe Checkout)
    CheckoutPending --> ActivePaid: Payment verified / webhook
    CheckoutPending --> Free: Checkout abandoned
    ActivePaid --> ActivePaid: Pro to Advance (replaced subscription cancelled)
    ActivePaid --> PastDue: Payment fails
    PastDue --> ActivePaid: Payment recovered
    PastDue --> Canceled: Subscription ends
    ActivePaid --> Canceled: Cancel in Customer Portal
    Canceled --> Free: Plan reset to Free
```

*Figure 12: State diagram, subscription & billing lifecycle*

---

## 10. Deployment

OpsMind supports two deployment modes:
1. **Local Development:** Decoupled FastAPI ASGI backend (`uvicorn`, port 8000) and React Vite HTTPS frontend (port 5173 with reverse proxy for all backend routes), connected to Supabase Cloud PostgreSQL/Auth/Storage, Composio Managed Auth, Groq/Gemini APIs, and Stripe Sandbox (with Stripe CLI forwarding webhooks locally).
2. **Production Container Stack:** Orchestrated via `docker-compose.prod.yml` with **Caddy** (`docker/caddy/Caddyfile`) providing automatic HTTPS/TLS termination, **Nginx** (`frontend/nginx.conf` with `real_ip` and `$forwarded_proto`) serving the static SPA and proxying API routes, FastAPI backend container, environment template `.env.production.example`, and operational runbook in `docs/DEPLOYMENT.md`.

### What happens if something fails

| Failure | What the system does (Implemented) |
|---|---|
| **Primary LLM provider (Groq) fails** | Model Router automatically retries with backoff and falls back to Google Gemini (`gemini-3.5-flash` / `gemini-3.5-flash-lite`) and offline fallback if needed. |
| **Gemini Embedding API fails** | Fail-open design: document uploads succeed and Hybrid RAG falls back to PostgreSQL Full-Text Search. |
| **Supabase DB pooler drops idle connection** | `pool_pre_ping=True`, `pool_recycle=180`, and TCP keepalives transparently reconnect. |
| **Duplicate external action / retry** | `action_logs` unique `idempotency_key` prevents duplicate emails, Zoho bills, or HubSpot contacts. |
| **Deleted Stripe Customer in Sandbox** | `get_or_create_stripe_customer()` detects deleted customer and auto-creates a fresh customer; `customer.deleted` webhook resets tenant cleanly. |
| **Duplicate or forged Stripe webhook** | HMAC signature check rejects forged payloads (`HTTP 400`); `stripe_webhook_events` / `audit_logs` event-ID check ignores duplicate deliveries (`already_processed: True`). |
| **Plan quota exceeded** | `enforce_plan_limit()` blocks excess workflow activations, member invites, or runs with `HTTP 402` and clear upgrade prompt. |

---

## 11. Scalability and usability

### 11.1 How it scales (stage-wise)

| Stage | Load | Architecture |
|---|---|---|
| **Stage 1: Current** | 1–10 companies, hundreds of runs/day | Docker Compose (Caddy + Nginx + FastAPI) or local dev stack, Supabase PostgreSQL (`pgvector` HNSW + GIN), Composio (7 connectors), Stripe Test Mode. |
| **Stage 2: Early Production** | Tens of companies, thousands of runs/day | Dedicated Celery/Redis background workers, live Stripe billing (`sk_live_`), real-time SSE notifications. |
| **Stage 3–4: Enterprise Scale** | Hundreds–thousands of companies | Multi-region EU/US stacks, read replicas, partitioned `run_steps`, dedicated vector shards. |

### 11.2 Usability
- Warm light/dark editorial workspace theme with no-code React Flow canvas, color-coded nodes, TRUE/FALSE handles, starter node on new workflows, and 6 pre-built department templates.
- Password-only invitation acceptance (`/accept-invite`) with direct redirect to Dashboard and clear `Owner` / `Admin` / `Member` company labels + 4 department role badges.
- Connectors display real connected Gmail addresses and clear `CONNECTED` health badges.
- Review Inbox shows pending count badge, formatted `extract_1` review cards, inline AI draft editing, and one-click Approve/Reject.
- In-app notification bell with unread counter and per-category preferences in Settings.
- Settings Billing panel displays `TEST MODE` badge, 4 live usage progress bars, and self-serve Stripe Checkout & Customer Portal.

---

## 12. Testing and acceptance

### Verified acceptance checklist

- **AC-1:** Multi-tenant signup, login, two-layer RBAC (`Owner`/`Admin`/`Member [viewer]` at company level + 4 roles per department), password-only encrypted invite completion (`POST /invitations/complete`), non-destructive member removal, and 5-department isolation verified end to end.
- **AC-2:** Cross-department connector misuse is blocked and logged in `audit_logs`.
- **AC-3:** Visual React Flow builder creates blank & template workflows, versions, submits for review, and activates cleanly.
- **AC-4:** All **7 department connectors** (Gmail, Slack, HubSpot, Zoho Books, Google Drive, Google Calendar, Google Sheets) support Composio execution without 401 token errors.
- **AC-5:** Live Finance flow verified: Gmail poll -> `vendor_name`/`has_red_flags` extraction -> PO ledger match -> Zoho Books vendor match/auto-create & bill -> Slack `#finance` alert.
- **AC-6:** Sales Lead Management verified: lead extraction -> Review Inbox approval (including optional draft edit) -> HubSpot contact creation with PII-safe email recovery.
- **AC-7:** Custom no-code Demo Booking workflow verified with `GOOGLECALENDAR_CREATE_EVENT` + Gmail reply.
- **AC-8:** Hybrid RAG Knowledge Hub verified across Support (`SOP-CS-2026`), Finance (`SOP-FIN-2026`), and Legal (`SOP-LEG-2026`) documents, including department-role write authorization for Company `Member`s.
- **AC-9:** Stripe Test Mode verified: `TEST MODE` badge, Checkout (`4242...`) including Pro→Advance upgrade with replaced-subscription cancellation, signed webhooks, Customer Portal, deleted-customer auto-heal, and `HTTP 402` quota enforcement.
- **AC-10:** Static analysis & automated unit tests pass *(verified as of Dec 7, 2026)*: `uv run ruff check .` (0 errors), `npm run lint` (`oxlint`, 0 warnings / 0 errors), `npm run build` (`tsc -b && vite build`, 0 errors), `pytest tests/test_billing.py` (8/8 passed), `pytest tests/test_invitations_complete.py tests/test_permissions.py tests/test_schema_rules.py` (33/33 passed), `pytest tests/test_workflow_definition_and_timezone.py` (22/22 passed), and frontend Vitest suite (21 test files, 203/203 passed).
- **AC-11 (FR-6):** In-App Notifications verified: unread count endpoint (`GET /notifications/unread-count`), role/department-scoped notification delivery, mark-as-read, and per-category preference toggles.
- **AC-12 (FR-7 / UC-10):** Super Admin Platform Console verified: TOTP MFA login/recovery, session refresh rotation & replay detection, DB trigger isolation from tenant tables, company lifecycle/limit overrides, user disable/enable, billing/refund views, and platform security logs (`PlatformMfa.test.tsx`, `PlatformOperations.test.tsx`, `PlatformBilling.test.tsx`, `PlatformPages.test.tsx`).
- **AC-13 (NFR-6):** Hybrid RSA-OAEP + AES-256-GCM payload encryption (`/auth/public-key`, `/auth/login`, `/auth/signup`, `/invitations/complete`) and CSRF protection middleware (`Origin` / `X-Requested-With`) verified (`test_payload_encryption.py`, `test_invitations_complete.py`).

---

## 13. Complete System Development Flow

### OpsMind — Implemented Core Modules

1. **Company, Department & User Management:** Multi-tenant signup/login via Supabase Auth, two-layer RBAC (`Owner`/`Admin`/`Member [viewer]` + 4 per-department roles), password-only encrypted invitations (`POST /invitations/complete`), 5 isolated departments, and PostgreSQL RLS (`set_rls_context`).
2. **Department Tool Integration (7 Connectors):** Composio Managed Auth + direct OAuth/SMTP across Gmail, Slack, HubSpot, Zoho Books (with vendor auto-create), Google Drive, Google Calendar, and Google Sheets with Fernet encryption, resolved Gmail display addresses, and strict no-cross-department fallback.
3. **Visual Workflow Builder & Versioning:** React Flow (`@xyflow/react`) drag-and-drop canvas, Pydantic DAG validation, 6 seeded templates, and immutable `workflow_versions`.
4. **Custom Python DAG Execution Engine:** `dept_executor.py` executes `Classify`, `Extract`, `Retrieve`, `Agent`, `Condition`, `Approval`, `Action`, and `Wait` nodes with PostgreSQL persistence, cancellation, and replay.
5. **AI Model Router & PII Guardrails:** Groq (`openai/gpt-oss-20b` / `120b`) primary + Google Gemini (`gemini-3.5-flash-lite` / `gemini-3.5-flash`) fallback, Microsoft Presidio PII scrubbing, token masking, global AI controls, and monthly AI cost caps.
6. **Hybrid RAG Knowledge Hub:** `.pdf/.docx/.txt/.md` uploads to Supabase Storage, 1000/150 chunking, Gemini 384-dim embeddings (`gemini-embedding-001`), GIN FTS + `pgvector` HNSW + RRF (`k=60`).
7. **Human-in-the-Loop Review Inbox:** Pauses workflows at approval nodes (`waiting_approval`), displays formatted `extract_1` cards and redacted evidence, supports inline AI draft editing, and resumes or cancels on reviewer decision.
8. **Idempotent External Action Execution:** `ActionDispatcher` (`actions.py`) enforces `action_logs` idempotency across all 7 department connectors.
9. **Stripe Test Mode Billing & Quota Enforcement:** `services/billing.py` + `api/v1/billing.py` + `SettingsPage.tsx`: `Free (free)` / `Pro (starter)` / `Advance (pro)` plans, `TEST MODE` badge, Checkout (including Pro→Advance subscription replacement), Portal, idempotent signed webhooks, invoice/refund sync, deleted-customer auto-heal, and `HTTP 402` quota gates.
10. **In-App Notifications (`FR-6`):** Role- and department-scoped notifications with unread polling and user preferences.
11. **Super Admin Platform Console (`FR-7` / `UC-10`):** Isolated `/platform/*` console with TOTP MFA, rotating sessions with replay detection, company/user/billing/AI governance, and security logs.

### Overall System Flow
`Company & Department Management (RLS + Two-Layer RBAC)` -> `Department Tool Integration (7 Composio/OAuth Connectors)` -> `Hybrid RAG Knowledge Hub (FTS + pgvector + RRF)` -> `Visual Workflow Builder (React Flow)` -> `Trigger Event (Gmail / Drive / Schedule / Run Now)` -> `Plan Quota Gate (HTTP 402)` -> `Custom DAG Execution Engine` -> `Presidio PII Scrubbing & Groq/Gemini Model Router` -> `Review Inbox HITL Approval & Optional Draft Edit (when required)` -> `Idempotent External Action (action_logs)` -> `Persistence, In-App Notifications, Audit Logs & Replay`. Stripe Test Mode Billing and the isolated Super Admin Platform Console operate alongside this flow to synchronize subscriptions, enforce workspace quotas, and govern platform operations.

