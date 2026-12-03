# OpsMind — Engineering Onboarding Context

> **Strict Grounding:** Every claim below is verified directly against source files in `c:\Users\AMK\Desktop\opsmind`. No secrets or `.env` values are included.

---

## 1. Overview

### What the Product Does
**OpsMind** is a multi-tenant B2B SaaS platform for AI-assisted, department-scoped operational workflow automation. Companies create isolated **departments** (`customer_support`, `finance`, `sales`, `legal`, `general`), connect external SaaS tools (Gmail, Slack, HubSpot, Google Drive, Google Calendar, Google Sheets, Zoho Books, Stripe) via Composio or direct OAuth2, upload company/department Knowledge Base documents (Hybrid RAG via `pgvector` + PostgreSQL FTS), build visual DAG workflows with AI agent nodes and human approval gates, execute them manually/on events/on cron schedules, and manage seat/run/AI billing via Stripe.

### Target Users & Tenancy Model
- **Two-level hierarchy:**
  1. **Tenant (Company)** (`backend/app/db/models/tenant.py:Tenant`): Top-level isolation boundary enforced by PostgreSQL `FORCE ROW LEVEL SECURITY` (`app.current_tenant`). Users belong to one or more tenants via `memberships` (`backend/app/db/models/membership.py:Membership`). Frontend selects the active tenant via `X-Tenant-ID` header (`frontend/src/lib/api.ts:28-31`).
  2. **Department** (`backend/app/db/models/department.py:Department`): Sub-tenant organizational unit with its own members (`DepartmentMember`), connectors (`connections.department_id`), workflows (`workflows.department_id`), knowledge docs (`documents.department_id`), runs, and approvals.

### Roles & Permissions
Defined in `backend/app/db/enums.py` (`Role` L4–9, `DepartmentRole` L64–68) and `backend/app/core/permissions.py` (`ROLE_PERMISSIONS` L35–57):
- **Company-Level Roles (`memberships.role`):**
  - `owner`: Full tenant control, `TENANT_MANAGE`, `BILLING_MANAGE`, member/admin management, implicit access to all departments.
  - `admin`: Manages departments, connectors, workflows, members (`builder`/`reviewer`/`viewer` only — cannot touch `owner`/`admin`), implicit access to all departments. No billing or tenant rename.
  - `builder`: Creates/edits/submits workflows and uploads knowledge docs within assigned departments. Cannot publish workflows or manage company members.
  - `reviewer`: Reviews workflows and approves/rejects run approvals (`WorkflowApproval`) within assigned departments.
  - `viewer`: Read-only access within assigned departments.
- **Department-Level Roles (`department_members.role`, nullable):** `admin`, `builder`, `reviewer`, `viewer` (no `owner`).
  - Resolution (`backend/app/services/department.py:get_effective_department_role`, L124–151): Company `owner`/`admin` always retain their company role across all departments without needing a `DepartmentMember` row. Non-admins require a `DepartmentMember` row; their effective role is `DepartmentMember.role` if set (allowing department-specific elevation or restriction), else their company `Membership.role`.

---

## 2. Repo Map

### Folder Tree (2–3 Levels)
```text
opsmind/
├── .github/workflows/          # CI pipeline (ci.yml: backend pytest/ruff/alembic + frontend build/lint/vitest)
├── docker/postgres/init/       # Local Postgres init SQL creating opsmind_app role (01-roles.sql)
├── supabase/                   # Supabase production role SQL (01_create_app_role.sql)
├── docs/                       # SRS, architecture docs, phase docs (PHASE_00..03)
├── docker-compose.yml          # Redis-only local compose (redis:7-alpine, 128m)
├── backend/
│   ├── alembic.ini             # Alembic config (script_location = %(here)s/migrations)
│   ├── pyproject.toml          # Python >=3.12 dependencies, ruff & pytest config
│   ├── migrations/versions/    # 27 linear Alembic migrations (776e7959a2ce -> f1a2b3c4d5e6)
│   ├── scripts/                # Utility scripts (seed_templates.py, backfill_embeddings.py, ai_smoke.py)
│   ├── tests/                  # 37 pytest files (297 tests) + hermetic conftest.py
│   └── app/
│       ├── main.py             # FastAPI app factory (create_app), CORS, security headers
│       ├── core/               # config.py, celery_app.py, security.py, permissions.py, payload_crypto.py
│       ├── api/                # deps.py, rbac.py, health.py, v1/ (16 route modules + router.py)
│       ├── db/                 # base.py, enums.py, fk.py, mixins.py, rls.py, session.py, models/ (27 files, 29 tables)
│       ├── ai/                 # providers/, routing/, guardrails/, usage/, services/ (ai_service.py & dept_ai_service.py)
│       ├── connectors/         # base.py, crypto.py, oauth.py, ingestion.py, service.py, sql_repo.py + 8 adapters
│       ├── services/           # 15 domain services (billing, composio, department, department_workflows, retrieval, etc.)
│       ├── workflows/          # definition.py, dept_executor.py, actions.py, action_registry.py, scheduler.py, tasks.py
│       └── schemas/            # 9 Pydantic request/response schema modules
└── frontend/
    ├── package.json            # React 19 + Vite 8 + Tailwind 4 + TanStack Query 5 deps
    ├── vite.config.ts          # Dev HTTPS, proxy for 24 API prefixes, Vitest config
    └── src/
        ├── App.tsx             # 16 React.lazy routes + route guards
        ├── components/         # 8 feature components (AppShell, NotificationBell, DeptApprovalsPanel, etc.) + ui/ (18 primitives)
        ├── lib/                # api.ts, payloadCrypto.ts, tenant.ts, hooks.ts + 9 domain *Api.ts clients
        ├── pages/              # 16 page components + 4 test files
        └── features/           # 16 empty scaffold directories (unused)
```

### Tech Stack & Exact Versions
- **Backend (`backend/pyproject.toml`):** Python `>=3.12`, `fastapi>=0.162.0`, `uvicorn[standard]>=0.54.0`, `sqlalchemy>=2.1.6`, `alembic>=1.20.1`, `psycopg[binary]>=3.3.6`, `pgvector>=0.5.1`, `celery>=5.7.0`, `redis>=8.1.0`, `pydantic-settings>=2.16.2`, `pyjwt[crypto]>=2.15.1`, `httpx>=0.28.1`, `composio>=0.32.0`, `presidio-analyzer>=2.2.366`, `presidio-anonymizer>=2.2.366`, `en-core-web-sm==3.8.0` (spacy wheel), `pypdf>=7.1.0`, `python-docx>=1.2.0`, `python-multipart>=0.0.34`, `email-validator>=2.3.0`, `greenlet>=3.5.6`, `stripe==17.1.0` (installed in `.venv`, NOT yet listed in `pyproject.toml` — see Known Issues). Dev: `pytest>=9.2.0`, `pytest-xdist>=3.8.0`, `ruff>=0.17.3`.
- **Frontend (`frontend/package.json`):** `react@^19.3.1`, `react-dom@^19.3.1`, `typescript@~7.0.2`, `vite@^8.3.5`, `tailwindcss@^4.3.4`, `@tailwindcss/vite@^4.3.4`, `@tanstack/react-query@^5.105.3`, `@xyflow/react@^12.12.1`, `@radix-ui/react-{dialog,dropdown-menu,tabs,tooltip}`, `lucide-react@^1.69.0`, `react-router@^8.5.1`, `react-router-dom@^7.18.5`. Dev: `vitest@^5.1.0`, `@testing-library/react@^16.3.3`, `jsdom@^30.1.3`, `oxlint@^1.89.0`.

---

## 3. Backend

### 3.1 App Entrypoint & Router Mounting
- Entrypoint: `backend/app/main.py:create_app()` (L9–44). Adds `CORSMiddleware`, `add_security_headers` HTTP middleware, and mounts `health.router` + `v1_router` (`backend/app/api/v1/router.py:22-40`) with `prefix=settings.api_prefix` (default `""`).
- Mounted routers (18 total): `health`, `tenants`, `me`, `current_tenant`, `members`, `departments`, `department_workflows` (+ `global_templates_router`), `department_ai`, `invitations`, `auth`, `connectors`, `email_settings`, `runs`, `reviews`, `knowledge`, `billing` (+ `webhook_alias_router`), `notifications`.

### 3.2 Complete Endpoint Table (All 96 Routes)
*(All paths relative to `settings.api_prefix`, which defaults to `""`.)*

| Method | Path | File & Handler | Auth / Permission Dependency | Scope |
|---|---|---|---|---|
| `GET` | `/health`, `/health/ready` | `api/health.py:health,ready` | Public | Global |
| `GET` | `/auth/public-key` | `api/v1/auth.py:get_auth_public_key` | Public | Global |
| `POST` | `/auth/signup` | `api/v1/auth.py:signup` | Public | Global |
| `POST` | `/auth/login` | `api/v1/auth.py:login` | Public | Global |
| `POST` | `/auth/refresh` | `api/v1/auth.py:refresh` | Cookie / body refresh token | Global |
| `POST` | `/auth/password/reset-request` | `api/v1/auth.py:request_password_reset` | Public (`DbSession`) | Global |
| `POST` | `/auth/password/reset` | `api/v1/auth.py:confirm_password_reset` | Bearer/body JWT (`decode_token`) | Global |
| `POST` | `/auth/logout` | `api/v1/auth.py:logout` | Cookie/Bearer (optional) | Global |
| `GET` | `/me`, `/current_user` | `api/v1/me.py:read_current_user` | `CurrentUser`, `UserDb` | User |
| `POST` | `/tenants` | `api/v1/tenants.py:create_company` | `CurrentUser`, `UserDb` | User |
| `GET` | `/tenant` | `api/v1/current_tenant.py:read_current_tenant` | `require_permission(TENANT_READ)` | Tenant |
| `PATCH` | `/tenant` | `api/v1/current_tenant.py:update_current_tenant` | `require_permission(TENANT_MANAGE)` | Tenant |
| `GET` | `/members` | `api/v1/members.py:list_company_members` | `require_permission(MEMBERS_READ)` | Tenant |
| `PATCH` | `/members/{user_id}` | `api/v1/members.py:change_member_role` | `require_permission(MEMBERS_MANAGE)` | Tenant |
| `DELETE` | `/members/{user_id}` | `api/v1/members.py:remove_company_member` | `TenantCtx` (self or `MEMBERS_MANAGE`) | Tenant |
| `GET` | `/invitations/info` | `api/v1/invitations.py:get_invitation_info` | Public (`DbSession`) | Global |
| `POST` | `/invitations` | `api/v1/invitations.py:create_invitation` | `require_permission(MEMBERS_MANAGE)` | Tenant |
| `GET` | `/invitations` | `api/v1/invitations.py:list_invitations` | `require_permission(MEMBERS_MANAGE)` | Tenant |
| `POST` | `/invitations/accept` | `api/v1/invitations.py:accept_invitation` | `CurrentUser`, `UserDb` | User |
| `DELETE` | `/invitations/{invitation_id}` | `api/v1/invitations.py:revoke_invitation` | `require_permission(MEMBERS_MANAGE)` | Tenant |
| `GET` | `/departments/templates` | `api/v1/departments.py:get_department_templates` | `TenantCtx` | Tenant |
| `GET` | `/departments` | `api/v1/departments.py:list_company_departments` | `TenantCtx` | Tenant/Assigned |
| `POST` | `/departments` | `api/v1/departments.py:create_company_department` | `TenantCtx` (Owner/Admin in service) | Tenant |
| `GET` | `/departments/{department_id}` | `api/v1/departments.py:get_company_department` | `TenantCtx` + dept access check | Dept |
| `GET` | `/departments/{department_id}/dashboard` | `api/v1/departments.py:get_company_department_dashboard` | `TenantCtx` + dept access check | Dept |
| `PATCH` | `/departments/{department_id}` | `api/v1/departments.py:update_company_department` | `TenantCtx` (Owner/Admin in service) | Dept |
| `POST` | `/departments/{department_id}/activate` | `api/v1/departments.py:activate_company_department` | `TenantCtx` (Owner/Admin in service) | Dept |
| `POST` | `/departments/{department_id}/deactivate` | `api/v1/departments.py:deactivate_company_department` | `TenantCtx` (Owner/Admin in service) | Dept |
| `POST` | `/departments/{department_id}/archive` | `api/v1/departments.py:archive_company_department` | `TenantCtx` (Owner/Admin in service) | Dept |
| `GET` | `/departments/{department_id}/members` | `api/v1/departments.py:get_department_members` | `TenantCtx` + dept access check | Dept |
| `POST` | `/departments/{department_id}/members` | `api/v1/departments.py:assign_department_members` | `TenantCtx` (Owner/Admin in service) | Dept |
| `PATCH` | `/departments/{department_id}/members/{user_id}` | `api/v1/departments.py:update_department_member_role` | `TenantCtx` (Owner/Admin/Dept Admin) | Dept |
| `DELETE` | `/departments/{department_id}/members/{user_id}` | `api/v1/departments.py:remove_department_member` | `TenantCtx` (Owner/Admin in service) | Dept |
| `GET` | `/department-workflows` | `api/v1/department_workflows.py:list_all_tenant_department_workflows` | `TenantCtx` | Tenant/Assigned |
| `GET` | `/workflow-templates` | `api/v1/department_workflows.py:list_all_workflow_templates` | `CurrentUser`, `TenantCtx` | Global |
| `GET` | `/departments/{id}/workflow-templates` | `api/v1/department_workflows.py:list_department_workflow_templates` | `TenantCtx` + dept read | Dept |
| `POST` | `/departments/{id}/workflow-templates/{key}/use` | `api/v1/department_workflows.py:use_department_workflow_template` | `TenantCtx` + dept write | Dept |
| `GET` | `/departments/{id}/workflows` | `api/v1/department_workflows.py:list_workflows` | `TenantCtx` + dept read | Dept |
| `POST` | `/departments/{id}/workflows` | `api/v1/department_workflows.py:create_workflow` | `TenantCtx` + dept write | Dept |
| `GET` | `/departments/{id}/workflows/{wf_id}` | `api/v1/department_workflows.py:get_workflow` | `TenantCtx` + dept read | Dept |
| `PATCH` | `/departments/{id}/workflows/{wf_id}` | `api/v1/department_workflows.py:update_workflow` | `TenantCtx` + dept write | Dept |
| `DELETE` | `/departments/{id}/workflows/{wf_id}` | `api/v1/department_workflows.py:delete_workflow` | `TenantCtx` + dept admin | Dept |
| `POST` | `/departments/{id}/workflows/{wf_id}/submit-review` | `api/v1/department_workflows.py:submit_review` | `TenantCtx` + dept write | Dept |
| `POST` | `/departments/{id}/workflows/{wf_id}/review` | `api/v1/department_workflows.py:decide_review` | `TenantCtx` + dept review | Dept |
| `POST` | `/departments/{id}/workflows/{wf_id}/activate` | `api/v1/department_workflows.py:activate_workflow` | `TenantCtx` + dept admin + plan limit | Dept |
| `POST` | `/departments/{id}/workflows/{wf_id}/pause` | `api/v1/department_workflows.py:pause_workflow` | `TenantCtx` + dept admin | Dept |
| `POST` | `/departments/{id}/workflows/{wf_id}/resume` | `api/v1/department_workflows.py:resume_workflow` | `TenantCtx` + dept admin | Dept |
| `POST` | `/departments/{id}/workflows/{wf_id}/run-now` | `api/v1/department_workflows.py:run_now` | `TenantCtx` + dept write | Dept |
| `POST` | `/departments/{id}/workflows/{wf_id}/eval` | `api/v1/department_workflows.py:evaluate_department_workflow_endpoint` | `TenantCtx` + dept write | Dept |
| `GET` | `/departments/{id}/workflows/{wf_id}/runs` | `api/v1/department_workflows.py:list_workflow_runs` | `TenantCtx` + dept read | Dept |
| `GET` | `/departments/{id}/runs/{run_id}` | `api/v1/department_workflows.py:get_run_detail` | `TenantCtx` + dept read | Dept |
| `POST` | `/departments/{id}/runs/{run_id}/replay` | `api/v1/department_workflows.py:replay_department_run_endpoint` | `TenantCtx` + tenant `RUNS_REPLAY` | Dept |
| `GET` | `/departments/{id}/approvals` | `api/v1/department_workflows.py:list_department_approvals` | `TenantCtx` + dept read | Dept |
| `POST` | `/departments/{id}/approvals/{approval_id}/decide` | `api/v1/department_workflows.py:decide_department_approval_endpoint` | `TenantCtx` + dept review/admin | Dept |
| `GET` | `/ai/providers/status` | `api/v1/department_ai.py:get_ai_providers_status` | `CurrentUser` | Global |
| `POST` | `/departments/{id}/ai/test` | `api/v1/department_ai.py:test_department_ai` | `TenantCtx` + dept write | Dept |
| `GET` | `/departments/{id}/ai/runs` | `api/v1/department_ai.py:list_department_ai_runs` | `TenantCtx` + dept read | Dept |
| `GET` | `/connections` | `api/v1/connectors.py:list_connections` | `require_permission(CONNECTIONS_READ)` | Tenant/Dept |
| `POST` | `/connections/oauth/start/{provider}` | `api/v1/connectors.py:start_oauth` | `TenantCtx` + `_require_dept_connection_permission` | Tenant/Dept |
| `POST` | `/connections/direct` | `api/v1/connectors.py:direct_connect` | `TenantCtx` + `_require_dept_connection_permission` | Tenant/Dept |
| `POST` | `/connections/composio/execute` | `api/v1/connectors.py:execute_composio_tool` | `TenantCtx` + `_require_dept_connection_permission` | Tenant/Dept |
| `GET` | `/connections/oauth/callback` | `api/v1/connectors.py:finish_oauth` | Signed OAuth `state` (no Bearer) | Tenant/Dept |
| `GET` | `/connections/{connection_id}` | `api/v1/connectors.py:get_connection` | `TenantCtx` + `_require_dept_connection_permission` | Dept |
| `POST` | `/connections/{connection_id}/poll` | `api/v1/connectors.py:poll_connection` | `TenantCtx` + `_require_dept_connection_permission` | Dept |
| `DELETE` | `/connections/{connection_id}` | `api/v1/connectors.py:revoke_connection` | `TenantCtx` + `_require_dept_connection_permission` | Dept |
| `GET` | `/knowledge` | `api/v1/knowledge.py:list_knowledge_documents` | `require_permission(KNOWLEDGE_READ)` | Tenant/Dept |
| `POST` | `/knowledge` | `api/v1/knowledge.py:create_knowledge_document` | `require_permission(KNOWLEDGE_WRITE)` | Tenant/Dept |
| `POST` | `/knowledge/upload` | `api/v1/knowledge.py:upload_knowledge_document_file` | `require_permission(KNOWLEDGE_WRITE)` | Tenant/Dept |
| `DELETE` | `/knowledge/{document_id}` | `api/v1/knowledge.py:delete_knowledge_document` | `require_permission(KNOWLEDGE_WRITE)` | Tenant/Dept |
| `POST` | `/knowledge/sync/{connection_id}` | `api/v1/knowledge.py:sync_connection_knowledge` | `require_permission(KNOWLEDGE_WRITE)` | Dept |
| `GET` | `/notifications` | `api/v1/notifications.py:get_notifications` | `require_permission(TENANT_READ)` | Tenant+User |
| `PATCH` | `/notifications/{notification_id}/read` | `api/v1/notifications.py:mark_read` | `require_permission(TENANT_READ)` | Tenant+User |
| `POST` | `/notifications/read-all` | `api/v1/notifications.py:mark_all_read` | `require_permission(TENANT_READ)` | Tenant+User |
| `DELETE` | `/notifications/{notification_id}` | `api/v1/notifications.py:dismiss_notification` | `require_permission(TENANT_READ)` | Tenant+User |
| `GET` | `/billing/status` | `api/v1/billing.py:get_billing_status` | `require_permission(TENANT_READ)` | Tenant |
| `POST` | `/billing/checkout-session` | `api/v1/billing.py:create_checkout_session` | `require_permission(BILLING_MANAGE)` | Tenant |
| `POST` | `/billing/verify-session` | `api/v1/billing.py:verify_checkout_session` | `require_permission(BILLING_MANAGE)` | Tenant |
| `POST` | `/billing/portal-session` | `api/v1/billing.py:create_portal_session` | `require_permission(BILLING_MANAGE)` | Tenant |
| `POST` | `/billing/webhook`, `/api/v1/billing/webhook` | `api/v1/billing.py:stripe_webhook*` | Stripe `stripe-signature` (`DbSession`) | Global->Tenant |
| `GET` | `/settings/email` | `api/v1/email_settings.py:get_email_settings` | `require_permission(CONNECTIONS_MANAGE)` | Tenant |
| `PUT` | `/settings/email` | `api/v1/email_settings.py:update_email_settings` | `require_permission(CONNECTIONS_MANAGE)` | Tenant |
| `POST` | `/settings/email/test` | `api/v1/email_settings.py:send_test_email` | `require_permission(CONNECTIONS_MANAGE)` | Tenant |
| `GET` | `/reviews` | `api/v1/reviews.py:list_review_tasks` | `require_permission(REVIEWS_READ)` | Tenant/Dept (legacy) |
| `POST` | `/reviews/{task_id}/decide` | `api/v1/reviews.py:decide_review_task` | `require_permission(REVIEWS_DECIDE)` | Dept (legacy) |
| `POST` | `/runs/workflows/{workflow_id}/execute` | `api/v1/runs.py:trigger_workflow_run` | `require_permission(WORKFLOWS_READ)` | Dept |
| `GET` | `/runs` | `api/v1/runs.py:list_runs` | `require_permission(RUNS_READ)` | Tenant/Dept |
| `GET` | `/runs/{run_id}` | `api/v1/runs.py:get_run_details` | `require_permission(RUNS_READ)` | Tenant/Dept |
| `POST` | `/runs/{run_id}/replay` | `api/v1/runs.py:replay_run_endpoint` | `require_permission(RUNS_REPLAY)` | Dept |

### 3.3 Auth Flow (Step by Step)
1. **Signup / Login (`api/v1/auth.py:196-241`):** Frontend fetches RSA-2048 public key from `GET /auth/public-key` (`core/payload_crypto.py:PayloadCryptoService`), encrypts `{email, password}` with RSA-OAEP + AES-256-GCM (`frontend/src/lib/payloadCrypto.ts`), and POSTs to `/auth/signup` or `/auth/login` (plaintext fallback also accepted). Backend decrypts, calls `SupabaseAuthService.sign_up()` / `sign_in_with_password()` (`services/supabase_auth.py`), and sets HttpOnly cookies `opsmind_access_token` (`max_age=max(60, expires_in)`) and `opsmind_refresh_token` (`max_age=30 days`).
2. **JWT Verification (`core/security.py:decode_token`, L24–52):** Extracts Bearer or `opsmind_access_token` cookie (`api/deps.py:27-42`). Verifies `exp`, `sub`, `aud` (`authenticated`), and `iss` via `HS256` (`SUPABASE_JWT_SECRET`) or `ES256`/`RS256`/`EdDSA` via cached Supabase JWKS (`PyJWKClient`, 1h TTL).
3. **Refresh & Logout (`api/v1/auth.py:243-261,352-362`):** `POST /auth/refresh` exchanges cookie/body refresh token with Supabase and re-sets cookies. `POST /auth/logout` calls Supabase logout with access token (errors swallowed) and deletes cookies.
4. **Password Reset (`api/v1/auth.py:266-349`):** Without custom SMTP, calls Supabase `/auth/v1/recover`. With custom SMTP + `SUPABASE_JWT_SECRET`, locally mints an HS256 `authenticated` JWT (15m) and emails `#access_token=...` link. `POST /auth/password/reset` calls `decode_token()` and updates password via Supabase.
5. **Invitations (`api/v1/invitations.py`, `services/invitations.py`):** Admin creates SHA-256-hashed token stored in `invitations` (enforcing member plan limit). `GET /invitations/info?token=` resolves via `SECURITY DEFINER` `app_find_invitation(text)`. `POST /invitations/accept` verifies authenticated user's email matches and inserts `Membership`.
6. **Connector OAuth (`api/v1/connectors.py:343-614`, `connectors/oauth.py`):** `POST /connections/oauth/start/{provider}` stores PKCE/Composio nonce in `oauth_states` and returns HS256-signed `state` JWT. `GET /connections/oauth/callback` atomically consumes `oauth_states` (`UPDATE ... WHERE consumed_at IS NULL RETURNING *`), resolves Gmail email via `composio_service.resolve_gmail_address`, encrypts tokens with AES-256-GCM, and upserts `connections`.

### 3.4 Permission System
- **Tenant-level (`api/rbac.py:require_permission`):** FastAPI dependency wrapping `TenantCtx` (`api/deps.py:get_tenant_context`), checking `core/permissions.py:has_permission(tc.role, permission)`. Used by `current_tenant`, `members`, `invitations`, `billing`, `email_settings`, `notifications`, `knowledge`, `reviews`, `runs`.
- **Department-level (`services/department.py:require_department_permission`):** Resolves `get_effective_department_role(db, tenant_id, user_id, tenant_role, department_id)`, enforces active department status (bypassed for company `owner`/`admin`), and checks `has_permission(effective_role, permission)`. Used by `departments`, `department_workflows`, `department_ai`, and `connectors` (`_require_dept_connection_permission`).

### 3.5 Database Access, Pooling & RLS
- **Sync Engine (`db/session.py:10-38`):** Uses `APP_DATABASE_URL` (`opsmind_app`, `NOSUPERUSER NOBYPASSRLS`), `pool_size=5`, `max_overflow=5`, `pool_pre_ping=True`, `pool_recycle=180`, `prepare_threshold=None`.
- **Async Engine (`api/v1/connectors.py:120-124`):** Separate `@lru_cache` `create_async_engine(settings.app_database_url, connect_args={"prepare_threshold": None})` for `SqlConnectionRepo`.
- **RLS Context (`db/rls.py:7-22`):** `set_rls_context(session, user_id=..., tenant_id=...)` calls `SELECT set_config('app.current_user_id'/'app.current_tenant', :v, true)` inside `with session.begin():` (transaction-local).
- **Owner/Migration Role (`DATABASE_URL`):** Used by Alembic migrations and Celery Beat tasks (`workflows/tasks.py:225,282`), bypassing RLS.

### 3.6 Celery & Beat Tasks (`core/celery_app.py`, `workflows/tasks.py`)
Broker & result backend: `settings.redis_url` (JSON serializer, `acks_late=True`, `prefetch=1`, soft/hard time limits `300s`/`600s`).
1. `opsmind.poll_all_connectors` — **Beat every 120s** (`tasks.py:216-240`): Queries all active `connections` via `DATABASE_URL` and fans out `poll_connector_task.delay(tid, cid)`.
2. `opsmind.schedule_department_workflows` — **Beat every 60s** (`tasks.py:271-294`): Uses `DATABASE_URL` to expire overdue `WorkflowApproval`s and enqueue due cron `Run`s (`scheduler.py`), dispatching `run_department_workflow_task.delay()`.
3. `opsmind.poll_connector` (`tasks.py:107-170`): Polls a single connection via `ConnectionService`, triggers `dispatch_department_event_triggers`.
4. `opsmind.execute_workflow_run` (`tasks.py:73-104`): Executes a legacy/generic run.
5. `opsmind.run_department_workflow` (`tasks.py:243-269`): Executes a department workflow `Run` via `execute_department_run`.
6. `opsmind.sync_connector_knowledge` (`tasks.py:297-309`): Syncs connector records into `documents`/`doc_chunks` via `knowledge_sync.py`.

### 3.7 Services Layer Summary
- **`billing.py` (`services/billing.py`):** Defines `PLAN_LIMITS` (Free `3/3/100/$5`, Starter/Pro `15/15/2500/$50`, Pro/Advance `unlimited/$250`), computes `get_usage_summary()`, enforces quotas (`enforce_plan_limit` -> HTTP 402), creates/auto-heals Stripe customers, and processes Stripe webhooks idempotently.
- **`connectors/service.py` & `sql_repo.py`:** Manages OAuth start/finish, `direct_connect`, AES-256-GCM encryption (`connectors/crypto.py`), health checks, polling with `pg_try_advisory_lock`, and department-scoped account binding (`_resolve_account_conflict`).
- **`composio_service.py` (`services/composio_service.py`):** Wraps Composio SDK sessions cached in `_SESSION_CACHE` keyed by `{tenant_id}:dept:{department_id}`, generates OAuth redirect links, executes tools (`execute_tool`), fetches Gmail/Drive events, and resolves Gmail addresses (`resolve_gmail_address`).
- **`dept_ai_service.py` (`ai/services/dept_ai_service.py`):** Live AI runner for workflow `agent`/`classify`/`extract`/`summarize`/`generate` nodes and `/ai/test`. Uses `DepartmentModelRouter` (Groq/Gemini fallback), regex `redact_payload()`, `<UNTRUSTED_DATA>` wrapping, and persists `AIRun`. (Does NOT call `InputGuardrail`/`OutputGuardrail`/`UsageTracker`.)
- **`dept_executor.py` (`workflows/dept_executor.py`):** Core DAG execution engine (`execute_department_run`, `_walk_from`, `decide_workflow_approval`, `dispatch_department_event_triggers`, `replay_department_run`). Walks validated `WorkflowDefinition` nodes, writes `RunStep`s, pauses on `approval`/`NEEDS_REVIEW`, and dispatches actions.
- **`actions.py` (`workflows/actions.py`):** `ActionDispatcher` executes external side effects for all 7 providers (direct HTTP + Composio branches), and records `ActionLog` idempotency rows.
- **`retrieval.py` & `embeddings.py` (`services/`):** Hybrid RAG search combining PostgreSQL `tsvector` FTS + `pgvector` cosine similarity via Reciprocal Rank Fusion (`fuse_rrf_candidates`, `k=60`) with `gemini-embedding-001` (384-d L2-normalized) and `Presidio`+regex PII redaction before embedding.
- **`notifications.py` (`services/notifications.py`):** Fail-safe persistence (`notify_user`, `notify_roles`, list/read/read-all/delete) writing to RLS-protected `notifications` table.
- **`email.py` (`services/email.py`):** Sends invite/reset/test emails using per-tenant encrypted `EmailSetting` SMTP or fallback system SMTP.
- **`guardrails` (`ai/guardrails/input_guard.py`, `output_guard.py`, `workflows/presidio_engine.py`):** Prompt-injection, Base64-injection, Presidio NER PII redaction, unauthorized tool/legal/financial-cap output checks, and `GuardrailEvent` logging — wired into legacy `ai/services/ai_service.py`.
- **`usage_tracker.py` (`ai/usage/usage_tracker.py`):** Computes token costs via `CostCalculator`, checks monthly budget caps, and appends `UsageRecord` rows — wired into legacy `ai_service.py`.

### 3.8 Workflow Engine, AI/RAG & Billing Internals
- **Node Types (`workflows/definition.py`):** `trigger`, `retrieve`, `agent`, `classify`, `extract`, `summarize`, `generate`, `condition`, `wait`, `approval`, `action`.
- **Execution & Pause/Resume:** `_walk_from()` traverses edges using `expression.py` AST-safe conditions (`templating.py` renders `{{node.field}}`). `approval` nodes create `WorkflowApproval(status=PENDING)` and pause run as `WAITING_APPROVAL`; low-confidence AI sets `NEEDS_REVIEW`. `decide_workflow_approval()` resumes `_walk_from()` from downstream nodes. Legacy `ReviewTask` (`api/v1/reviews.py`) has 0 writers.
- **ActionDispatcher (`workflows/actions.py:1368-1525`):** Computes deterministic idempotency key from `(run_id_root, node_id, action)`, checks `ActionLog` for prior completion, calls provider handler, and inserts `ActionLog`.
- **AI/RAG Pipeline:** Upload (`knowledge.py`) extracts text (`pypdf`/`python-docx`/UTF-8) → chunks (`1000` chars, `150` overlap) → redacts PII → embeds via `gemini-embedding-001` (`384-d`) → stores in `documents` + `doc_chunks` (GIN `content_tsv` + HNSW `embedding`). Retrieval filters by `tenant_id` + `(scope='company_shared' OR department_id=...)`.
- **Billing Quotas:** `members` enforced in `services/invitations.py:71`; `active_workflows` enforced in `api/v1/department_workflows.py:179` (skipped on `resume`); `monthly_runs` enforced only in legacy `WorkflowEngine.start_run` (`dept_executor.py:980`); `monthly_ai_cost_cap_usd` not enforced in `DepartmentAiService`.

---


## 4. Database

### 4.1 Complete Table Reference (29 Tables across 27 Model Files)
All models live under `backend/app/db/models/` and inherit `Base` (`db/base.py`) + mixins (`UUIDPrimaryKeyMixin`, `TimestampMixin`, `TenantScopedMixin` in `db/mixins.py`). Composite cross-tenant foreign keys use `tenant_fk(col, parent)` (`db/fk.py`). All 28 tenant-scoped tables enforce `ENABLE` + `FORCE ROW LEVEL SECURITY` with fail-closed `app_tenant_id()` / `app_user_id()`.

| Table (`model file`) | Key Columns & PK | Foreign Keys | Unique Constraints | Indexes & Check Constraints | RLS Policy & `opsmind_app` Grants |
|---|---|---|---|---|---|
| `tenants` (`tenant.py`) | `id` (PK), `name`, `slug`, `plan`, `settings` (JSONB), `created_at`, `updated_at` | None | `uq(slug)` | `ck_slug_format` | RLS (`id = app_tenant_id()` or membership); CRUD |
| `users` (`user.py`) | `id` (PK), `email`, `full_name`, `is_active`, `created_at`, `updated_at` | None | `uq(email)` | `ck_email_lowercase` | RLS (`id = app_user_id()` or shared tenant); CRUD |
| `memberships` (`membership.py`) | `id` (PK), `tenant_id`, `user_id`, `role` (`Role`), timestamps | `tenant_id->tenants` (CASCADE), `user_id->users` (CASCADE) | `uq(tenant_id, user_id)` | `ix(tenant_id)`, `ix(user_id)` | RLS (tenant or own `user_id`); CRUD |
| `invitations` (`invitation.py`) | `id` (PK), `tenant_id`, `email`, `role`, `token_hash`, `status`, `expires_at`, `invited_by`, `accepted_by`, `accepted_at` | `tenant_id->tenants`, `invited_by`/`accepted_by->users` (SET NULL) | `uq(token_hash)`, partial `uq(tenant_id, email)` pending | `ck_email_lowercase`, `ck_not_owner` | RLS (tenant); `SELECT, INSERT, UPDATE` (no DELETE) |
| `api_keys` (`api_key.py`) | `id` (PK), `tenant_id`, `name`, `key_prefix`, `key_hash`, `scopes`, `created_by`, `revoked_at`, `last_used_at` | `tenant_id->tenants`, `created_by->users` (SET NULL) | `uq(key_hash)` | `ix(tenant_id)` | RLS (tenant); CRUD |
| `audit_logs` (`audit_log.py`) | `id` (PK), `tenant_id`, `actor_user_id`, `action`, `entity_type`, `entity_id`, `metadata`, `created_at` | `tenant_id->tenants`, `actor_user_id->users` (SET NULL) | None | `ix(tenant_id, created_at)` | RLS (tenant); `SELECT, INSERT` (append-only) |
| `email_settings` (`email_setting.py`) | `id` (PK), `tenant_id`, `smtp_host`, `smtp_port`, `smtp_username`, `smtp_password`, `from_email`, `from_name`, `use_tls`, `use_ssl`, `is_active` | `tenant_id->tenants` (CASCADE) | `uq(tenant_id)` + duplicate unique index | `ix_email_settings_tenant_id` (unique) | RLS (tenant); CRUD |
| `oauth_states` (`oauth_state.py`) | `nonce` (PK Text), `tenant_id`, `user_id`, `provider`, `code_verifier`, `expires_at`, `consumed_at` | `tenant_id->tenants`, `user_id->users` (CASCADE) | PK(`nonce`) | `ix(tenant_id)` | RLS (tenant); CRUD |
| `subscriptions` (`subscription.py`) | `id` (PK), `tenant_id`, `stripe_customer_id`, `stripe_subscription_id`, `plan`, `status`, `current_period_end`, `cancel_at_period_end` | `tenant_id->tenants` (CASCADE) | `uq(stripe_subscription_id)`, partial `uq(tenant_id)` live | `ix(tenant_id)` | RLS (tenant); CRUD |
| `departments` (`department.py:28`) | `id` (PK), `tenant_id`, `name`, `code`, `description`, `department_type`, `status`, `timezone` (default `'Asia/Karachi'`), `monthly_cost_cap_usd`, `settings` (JSONB), `created_by` | `tenant_id->tenants`, `created_by->users` (SET NULL) | `uq(tenant_id, id)`, `uq(tenant_id, code)`, `uq(tenant_id, name)` | `ix(tenant_id, status)`, `ck_dept_cost_cap_non_negative` | RLS (tenant); CRUD |
| `department_members` (`department.py:66`) | `id` (PK), `tenant_id`, `department_id`, `user_id`, `role` (`DepartmentRole`, nullable), `assigned_by`, `created_at` | `tenant_fk(department_id, departments, CASCADE)`, `user_id->users` (CASCADE) | `uq(tenant_id, department_id, user_id)` | `ix(tenant_id, user_id)`, `ix(tenant_id, department_id)` | RLS (tenant); CRUD |
| `connections` (`connection.py`) | `id` (PK), `tenant_id`, `department_id`, `provider`, `display_name`, `external_account_id`, `credentials_ciphertext`, `credentials_key_id`, `status`, `sync_cursor`, `last_error`, `last_health_check_at`, `created_by` | `tenant_fk(department_id, departments, SET NULL)`, `created_by->users` | `uq(tenant_id, id)`, model: `uq(tenant_id, department_id, provider, external_account_id)` (**DRIFT**) | `ix(tenant_id, department_id)`, `ck_connections_provider` (in migration) | RLS (tenant); CRUD |
| `documents` (`document.py`) | `id` (PK), `tenant_id`, `connection_id`, `department_id`, `scope`, `external_id`, `title`, `source_type`, `mime_type`, `storage_path`, `size_bytes`, `status`, `content_hash`, `uploaded_by` | `tenant_fk(connection_id, connections)`, `tenant_fk(department_id, departments, SET NULL)` (**FK name drift**), `uploaded_by->users` | `uq(tenant_id, id)`, `uq(tenant_id, connection_id, external_id)` | `ix(tenant_id, status)`, `ix(tenant_id, scope, department_id)`, `ck_size_non_negative` | RLS (tenant); CRUD |
| `doc_chunks` (`doc_chunk.py`) | `id` (PK), `tenant_id`, `document_id`, `chunk_index`, `content`, `content_tsv` (computed `tsvector`), `embedding` (`Vector(384)`), `metadata` | `tenant_fk(document_id, documents, CASCADE)` | `uq(document_id, chunk_index)` | `ix(tenant_id, document_id)`, GIN `content_tsv`, HNSW `embedding` (`vector_cosine_ops`), `ck_chunk_index_non_negative` | RLS (tenant); CRUD |
| `events` (`event.py`) | `id` (PK), `tenant_id`, `connection_id`, `department_id`, `event_type`, `dedup_key`, `payload` (JSONB), `status`, `processed_at` | `tenant_fk(connection_id, connections)`, `tenant_fk(department_id, departments, SET NULL)` | `uq(tenant_id, id)`, `uq(tenant_id, connection_id, dedup_key)` | `ix(tenant_id, department_id)`, `ix(tenant_id, status, created_at)` | RLS (tenant); CRUD |
| `workflows` (`workflow.py`) | `id` (PK), `tenant_id`, `department_id`, `name`, `description`, `template_key`, `review_comment`, `archived_at`, `created_by` | `tenant_fk(department_id, departments, SET NULL)`, `created_by->users` | `uq(tenant_id, id)`, `uq(tenant_id, name)` | `ix(tenant_id, department_id)` | RLS (tenant); CRUD |
| `workflow_versions` (`workflow_version.py`) | `id` (PK), `tenant_id`, `workflow_id`, `version_number`, `status`, `definition` (JSONB), `trigger_connection_id`, `trigger_event_type`, `pause_reason`, `change_note`, `eval_score`, `created_by`, `published_by` | `tenant_fk(workflow_id, workflows, CASCADE)`, `tenant_fk(trigger_connection_id, connections)` | `uq(tenant_id, id)`, `uq(workflow_id, version_number)`, partial `uq(workflow_id)` published | partial `ix_workflow_versions_trigger`, `ck_version_number_positive`, `ck_eval_score_range` | RLS (tenant); CRUD |
| `workflow_templates` (`workflow_template.py`) | `id` (PK), `key`, `name`, `description`, `department_type`, `definition` (JSONB), `required_providers` | None (global) | `uq(key)` | `ix(department_type)` | **No RLS** (global); `SELECT` only |
| `runs` (`run.py`) | `id` (PK), `tenant_id`, `workflow_version_id`, `workflow_id`, `department_id`, `event_id`, `status`, `trigger_type`, `idempotency_key`, `trace_id`, `input_payload`, `output_payload`, `resume_context`, `error_message`, `total_tokens`, `cost_usd`, `scheduled_for`, `started_at`, `finished_at` | `tenant_fk(workflow_version_id, workflow_versions)`, `tenant_fk(workflow_id, workflows)`, `tenant_fk(event_id, events)`, `tenant_fk(department_id, departments, SET NULL)` | `uq(tenant_id, id)`, `uq(tenant_id, idempotency_key)`, `uq(trace_id)`, partial `uq(workflow_id, scheduled_for)` | `ix(tenant_id, workflow_version_id)`, `ix(tenant_id, workflow_id)`, `ix(tenant_id, created_at)`, `ix(tenant_id, department_id)`, partial `ix_runs_active` (**DRIFT**), `ck_cost_non_negative` | RLS (tenant); CRUD |
| `run_steps` (`run_step.py`) | `id` (PK), `tenant_id`, `run_id`, `step_index`, `node_id`, `step_type`, `status`, `attempt`, `input_payload`, `output_payload`, `confidence`, `error_message`, `started_at`, `finished_at` | `tenant_fk(run_id, runs, CASCADE)` | `uq(tenant_id, id)`, `uq(run_id, step_index, attempt)` | `ix(tenant_id, run_id)`, `ck_attempt_positive`, `ck_confidence_range` | RLS (tenant); CRUD |
| `action_logs` (`action_log.py`) | `id` (PK), `tenant_id`, `run_id`, `run_step_id`, `connection_id` (nullable), `action_type`, `idempotency_key`, `status`, `request_payload`, `response_payload`, `attempts`, `error_message` | `tenant_fk(run_id, runs, CASCADE)`, `tenant_fk(run_step_id, run_steps)`, `tenant_fk(connection_id, connections)` | `uq(tenant_id, idempotency_key)` | `ix(tenant_id, run_id)`, partial `ix_action_logs_unresolved`, `ck_attempts_non_negative` | RLS (tenant); CRUD |
| `review_tasks` (`review_task.py`) | `id` (PK), `tenant_id`, `run_id`, `run_step_id`, `status`, `proposal`, `evidence`, `confidence`, `deadline_at`, `claimed_by`, `decided_by`, `decision_note` | `tenant_fk(run_id, runs, CASCADE)`, `tenant_fk(run_step_id, run_steps)` | partial `uq(tenant_id, run_step_id)` open/escalated/claimed | `ix_review_tasks_inbox(tenant_id, status, deadline_at)`, `ix(tenant_id, run_id)` | RLS (tenant); CRUD (**0 writers**) |
| `workflow_approvals` (`workflow_approval.py`) | `id` (PK), `tenant_id`, `department_id`, `run_id`, `node_id`, `title`, `summary`, `payload`, `required_role`, `status`, `expires_at`, `decided_by`, `decision_note`, `decided_at` | `tenant_fk(department_id, departments)` (no ondelete), `tenant_fk(run_id, runs, CASCADE)` | None | `ix(tenant_id, department_id, status)`, `ix(tenant_id, run_id)` | RLS (tenant); CRUD |
| `ai_runs` (`ai_run.py`) | `id` (PK), `tenant_id`, `department_id`, `workflow_run_id`, `node_id`, `task_type`, `provider`, `model`, `prompt_tokens`, `completion_tokens`, `latency_ms`, `status`, `confidence`, `created_at` | `tenant_fk(department_id, departments)` (no ondelete), `tenant_fk(workflow_run_id, runs, SET NULL)` | None | `ix(tenant_id, department_id, created_at)` | RLS (tenant); CRUD |
| `guardrail_events` (`guardrail_event.py`) | `id` (PK), `tenant_id`, `run_id`, `run_step_id`, `direction`, `rule_name`, `decision`, `details`, `created_at` | `tenant_fk(run_id, runs)`, `tenant_fk(run_step_id, run_steps)` | None | `ix(tenant_id, created_at)`, `ix(tenant_id, run_id)` | RLS (tenant); `SELECT, INSERT` (append-only) |
| `eval_sets` (`eval_set.py`) | `id` (PK), `tenant_id`, `workflow_id`, `name`, `cases` (JSONB), `pass_threshold`, `case_count` | `tenant_fk(workflow_id, workflows)` | `uq(tenant_id, id)`, `uq(tenant_id, name)` | `ck_threshold_range`, `ck_case_count_non_negative` | RLS (tenant); CRUD |
| `eval_results` (`eval_result.py`) | `id` (PK), `tenant_id`, `eval_set_id`, `workflow_version_id`, `score`, `passed`, `cost_usd`, `details`, `created_at` | `tenant_fk(eval_set_id, eval_sets, CASCADE)`, `tenant_fk(workflow_version_id, workflow_versions)` | None | `ix(tenant_id, eval_set_id, created_at)`, `ck_score_range`, `ck_cost_non_negative` | RLS (tenant); CRUD |
| `usage_records` (`usage_record.py`) | `id` (PK), `tenant_id`, `department_id`, `run_id`, `workflow_id`, `metric`, `quantity`, `cost_usd`, `provider`, `model`, `source_key`, `occurred_at` | `tenant_fk(run_id, runs)`, `tenant_fk(workflow_id, workflows)`, `tenant_fk(department_id, departments, SET NULL)` | `uq(tenant_id, source_key)` | `ix(tenant_id, metric, occurred_at)`, `ix(tenant_id, run_id)`, `ix(tenant_id, department_id)`, `ck_quantity_non_negative`, `ck_cost_non_negative` | RLS (tenant); `SELECT, INSERT` (append-only) |
| `notifications` (`notification.py`) | `id` (PK), `tenant_id`, `user_id`, `department_id`, `type`, `severity`, `title`, `body`, `link_url`, `is_read`, `read_at`, timestamps | `user_id->users` (CASCADE), `tenant_fk(department_id, departments, SET NULL)` | None | `ix(tenant_id, user_id, is_read, created_at)` | RLS (tenant); CRUD |

### 4.2 Alembic Migrations (27 Linear Revisions)
Location: `backend/migrations/versions/` (configured in `backend/alembic.ini:2`).
1. `776e7959a2ce` — `initial_schema` (pgvector, 20 base tables, `app_tenant_id()`, `app_user_id()`, RLS + `FORCE RLS`, `opsmind_app` grants)
2. `a41c7d9e5b20` — `add_invitations` (+ `SECURITY DEFINER` `app_find_invitation(text)`)
3. `b52e8d1a3c40` — `add_oauth_states`
4. `c38f1a29d471` — `add_superadmin_flag` (later removed in #7)
5. `d49e2b38f582` — `add_superadmin_rls` (later removed in #7)
6. `e51b2c48f693` — `add_email_settings`
7. `783f9375e123` — `remove_superadmin`
8. `894e3d1b5a61` — `add_auth_lookup_functions` (`app_find_user_by_email` — unused; `app_get_active_email_setting` — dropped in #9)
9. `f62c3a95d7b1` — `drop_cross_tenant_email_fn_nullable_action_connection` (+ encrypts `email_settings.smtp_password`)
10. `a81b4c92d3e0` — `extend_usage_records_for_ai_tracking`
11. `b93c5d81e4f2` — `add_departments_module` (`departments`, `department_members`, `department_id` FKs)
12. `c4d9e2f1a8b3` — `dept_role_and_wf_pause_reason`
13. `d5e0f3a2b9c4` — `workflow_templates_and_dept_timezone`
14. `e6f1a4b3c0d5` — `dept_workflow_lifecycle_and_approvals` (`workflow_approvals`, run/workflow lifecycle fields)
15. `f7a2b5c4d1e6` — `add_ai_runs_table`
16. `a8b3c6d5e2f7` — `add_department_type` (+ `GRANT SELECT ON workflow_templates TO opsmind_app`)
17–22. `b9c4d7e6f3a8` .. `a1b2c3d4e5f6` — 6 HR module migrations (8 `hr_*` tables, all dropped in #24)
23. `b2c3d4e5f6a7` — `add_legal_dept_and_document_scope` (`documents.{department_id, scope}`, `fk_documents_tenant_dept`)
24. `c3d4e5f6a7b8` — `drop_hr_tables_and_archive_hr_depts` (irreversible)
25. `d4e5f6a7b8c9` — `remove_unapproved_connector_refs` (+ `ck_connections_provider`)
26. `e5f6a7b8c9d0` — `cleanup_legacy_hr_marketing_and_retype_depts` (irreversible)
27. `f1a2b3c4d5e6` — `add_notifications_table` **(CURRENT HEAD)**

### 4.3 Live Verification Output (`alembic heads` & `alembic check`)
Executed in `c:\Users\AMK\Desktop\opsmind\backend` on 2026-12-01:
```text
$ .\.venv\Scripts\python.exe -m alembic heads
f1a2b3c4d5e6 (head)

$ .\.venv\Scripts\python.exe -m alembic check
INFO  [alembic.runtime.migration] Context impl PostgresqlImpl.
INFO  [alembic.autogenerate.compare.constraints] Detected removed unique constraint 'uq_connections_tenant_dept_provider_account' on 'connections'
INFO  [alembic.autogenerate.compare.constraints] Detected added unique constraint 'uq_connections_tenant_id_department_id_provider_external_account_id' on '('tenant_id', 'department_id', 'provider', 'external_account_id')'
FAILED: New upgrade operations detected: [('remove_constraint', UniqueConstraint(...)), ('add_constraint', UniqueConstraint(...))]
(exit code 1)
```
**Verified Model-vs-Migration Mismatches:**
1. `connections` unique constraint was manually renamed in the live Supabase DB (`uq_connections_tenant_dept_provider_account`), while `models/connection.py:19` uses the default naming convention (`uq_connections_tenant_id_department_id_provider_external_account_id`) and **no Alembic migration** ever altered the original 3-column `uq_connections_tenant_id_provider_external_account_id` from `initial_schema.py:206`.
2. `runs.ix_runs_active` (`models/run.py:48-55`) adds `'waiting_approval', 'needs_review'` without a migration recreating the index.
3. `ck_connections_provider` exists in migration `d4e5f6a7b8c9:58` but not in `models/connection.py`.
4. `documents.department_id` FK is named `fk_documents_tenant_dept` in `b2c3d4e5f6a7:38` vs `fk_documents_tenant_id_department_id_departments` in `models/document.py:30`.

---

## 5. Frontend

### 5.1 Routing Table (`frontend/src/App.tsx:38-73`, `components/routes.tsx:11-43`)
All 16 pages are `React.lazy`-loaded behind a single `<Suspense fallback={<RouteSkeleton />}>`.

| Route | Page Component | Route Guard | Roles Allowed (UI) |
|---|---|---|---|
| `/login` | `LoginPage` | `PublicOnlyRoute` | Unauthenticated |
| `/signup` | `SignupPage` | `PublicOnlyRoute` | Unauthenticated |
| `/forgot-password` | `ForgotPasswordPage` | `PublicOnlyRoute` | Unauthenticated |
| `/reset-password` | `ResetPasswordPage` | None | Public |
| `/accept-invite`, `/accept-invitation` | `AcceptInvitePage` | None | Public / Authenticated |
| `/onboarding` | `OnboardingPage` | `ProtectedRoute` | Authenticated (0 tenants) |
| `/` | `DashboardPage` | `ProtectedRoute -> RequireCompany -> AppShell` | All roles |
| `/departments` | `DepartmentsPage` | `ProtectedRoute -> RequireCompany -> AppShell` | All roles (Create: Owner/Admin) |
| `/departments/:id` | `DepartmentDetailPage` | `ProtectedRoute -> RequireCompany -> AppShell` | Assigned / Owner / Admin |
| `/departments/:id/workflows/:wfId` | `DeptWorkflowBuilderPage` | `ProtectedRoute -> RequireCompany -> AppShell` | Assigned / Owner / Admin |
| `/connectors` | `ConnectionsPage` | `ProtectedRoute -> RequireCompany -> AppShell` | All roles (Manage: Owner/Admin) |
| `/reviews` | `ReviewInboxPage` | `ProtectedRoute -> RequireCompany -> AppShell` | **Orphaned from sidebar nav**; 0 UI RBAC gating |
| `/knowledge` | `KnowledgeBasePage` | `ProtectedRoute -> RequireCompany -> AppShell` | All roles (Upload: tenant Owner/Admin/Builder) |
| `/members` | `MembersPage` | `ProtectedRoute -> RequireCompany -> AppShell` | All roles (Manage: Owner/Admin) |
| `/settings` | `SettingsPage` | `ProtectedRoute -> RequireCompany -> AppShell` | Owner/Admin (Billing actions: Owner only) |
| `*` | `NotFoundPage` | None | Any |

### 5.2 State Management & React Query Keys
- **Providers (`frontend/src/main.tsx:10-28`):** `StrictMode -> ThemeProvider -> TooltipProvider -> ToastProvider -> QueryClientProvider(refetchOnWindowFocus: false) -> BrowserRouter -> App`.
- **Auth & Tenant Context:** `useMe()` (`lib/hooks.ts`) fetches `GET /me` (`['me']`). Active tenant ID is persisted in `localStorage['opsmind.tenantId']` via `useSyncExternalStore` (`lib/tenant.ts`, `lib/hooks.ts:useActiveTenant`).
- **Tenant Switch (`components/TenantSwitcher.tsx:92-95`):** Calls `setTenantId(t.id)` **without** calling `queryClient.clear()` — queries without `tenantId` in their key retain previous tenant data (Known Issue).
- **Verified React Query Keys:**
  - Auth/Tenant: `['me']`, `['tenant', tenantId]`
  - Departments: `['department-templates']`, `['departments', { includeArchived }]`, `['departments']`, `['department', id]`, `['department-dashboard', id]`
  - Workflows & Approvals: `['all-dept-workflows']`, `['dept-workflows', deptId]`, `['dept-workflow', deptId, wfId]`, `['dept-workflow-runs', deptId, wfId]`, `['dept-run-detail', deptId, runId]`, `['dept-workflow-templates', deptId, includeAll]`, `['dept-approvals', deptId, statusFilter]`
  - Connections: `['connections']` (invalidates `['department-dashboard']`, `['departments']`, `['workflows']`)
  - Knowledge: `['knowledge', active?.id]`
  - Members/Invites: `['members']`, `['invitations']`, `['invitation', 'info', token]`
  - Dashboard/Reviews: `['runs', 'recent', active?.id]`, `['reviews', 'open', active?.id]`
  - Billing: `['billing-status', active?.id]`
  - Notifications: `['notifications', active?.id]` (15s `refetchInterval`)

### 5.3 API Layer (`frontend/src/lib/api.ts`, `payloadCrypto.ts`)
- **Base URL:** Hardcoded `const BASE = ''` (`api.ts:3`) — relies on same-origin reverse proxy / `vite.config.ts` dev proxy.
- **Request Wrapper (`api.ts:api()`):** Sends `credentials: 'include'`, attaches `X-Tenant-ID` from `getTenantId()`, parses JSON errors into `ApiError(status, detail)`, and runs single-flight 401 refresh (`refreshInFlight` -> `POST /auth/refresh`, `api.ts:57-73`).
- **Auth Payload Encryption (`payloadCrypto.ts:50-87`):** Fetches PEM public key from `GET /auth/public-key`, generates ephemeral AES-256-GCM key, encrypts credentials + `client_timestamp`, wraps AES key with RSA-OAEP(SHA-256). Used by `LoginPage` and `SignupPage` (NOT by `AcceptInvitePage` or `ResetPasswordPage`).

### 5.4 Per-Page Summary (All 16 Pages)
1. **`DashboardPage.tsx`:** Calls `useAllDeptWorkflows`, `useConnections`, `GET /runs?limit=8`, `GET /reviews?status_filter=open`. Gates "New Workflow" on tenant role only.
2. **`DepartmentsPage.tsx`:** Calls `useDepartments`, `useDepartmentTemplates`, `useCreateDepartment`. Gates Create on tenant `owner`/`admin`.
3. **`DepartmentDetailPage.tsx`:** Calls `useDepartmentDashboard`, `useDeptWorkflows`, `useDeptApprovals`, `useUpdateDepartment`, `useSetDepartmentStatus`, `useAssignDepartmentMembers`, `useUpdateDepartmentMemberRole`, `useRemoveDepartmentMember`, `useStartOAuth`, `useDirectConnect`, `usePollConnection`, `useDeleteConnection`. Tabs: Workflows, Templates (`DeptTemplateGallery`), Approvals (`DeptApprovalsPanel`), Members, Connectors.
4. **`DeptWorkflowBuilderPage.tsx`:** Calls `useDeptWorkflow`, `useUpdateDeptWorkflow`, `useSubmitWorkflowReview`, `useReviewWorkflow`, `useEvaluateDeptWorkflow`, `useActivateDeptWorkflow`, `usePauseDeptWorkflow`, `useResumeDeptWorkflow`, `useRunDeptWorkflowNow`, `useDeptWorkflowRuns`, `useDeptRunDetail`, `useReplayDeptRun`, `POST /departments/{id}/ai/test`. Uses `@xyflow/react`, `CustomWorkflowNode`, `ScheduleEditor`.
5. **`ConnectionsPage.tsx`:** Calls `useConnections`, `useStartOAuth`, `useDirectConnect`, `usePollConnection`, `useDeleteConnection`. Gates connect/delete on tenant `owner`/`admin`.
6. **`KnowledgeBasePage.tsx`:** Calls `GET /knowledge`, `POST /knowledge`, `POST /knowledge/upload`, `DELETE /knowledge/{id}`. Gates upload/delete on tenant `owner`/`admin`/`builder`.
7. **`MembersPage.tsx`:** Calls `useMembers`, `useInvitations` (unconditionally — 403 for non-admins), `useCreateInvitation`, `useRevokeInvitation`, `useChangeMemberRole`, `useRemoveMember`, `useDepartments`, `useAssignDepartmentMembers`.
8. **`SettingsPage.tsx`:** Calls `fetchBillingStatus`, `createCheckoutSession`, `verifyCheckoutSession`, `createPortalSession`. Blocks non-admins; Owner-only Upgrade/Manage Billing buttons; 4 uncontrolled notification checkboxes.
9. **`ReviewInboxPage.tsx`:** Calls `GET /reviews`, `POST /reviews/{id}/decide`. **No RBAC gating**; orphaned from `AppShell` nav.
10. **`LoginPage.tsx` / `SignupPage.tsx`:** Encrypted `POST /auth/login` & `/auth/signup`, invalidates `['me']`.
11. **`ForgotPasswordPage.tsx` / `ResetPasswordPage.tsx`:** `POST /auth/password/reset-request` & `/auth/password/reset` (plaintext).
12. **`AcceptInvitePage.tsx`:** `GET /invitations/info`, `POST /invitations/accept`, inline login/signup (plaintext).
13. **`OnboardingPage.tsx`:** `POST /tenants`, sets active tenant ID, navigates to `/`.
14. **`NotFoundPage.tsx`:** Static 404 page with link to `/`.

### 5.5 Largest Frontend Files (Verified Line Counts)
1. `frontend/src/pages/DeptWorkflowBuilderPage.tsx` — **1,567 lines** (React Flow canvas, node inspector, AI test, workflow lifecycle toolbar, runs/step detail modal).
2. `frontend/src/pages/DepartmentDetailPage.tsx` — **1,105 lines** (Department header/lifecycle, 5 tabs: Workflows, Templates, Approvals, Members, Connectors, edit/create modals).
3. `frontend/src/pages/MembersPage.tsx` — **783 lines** (Members table + mobile cards, Pending Invitations tab, Invite modal, Assign-to-Department modal).
4. `frontend/src/pages/ConnectionsPage.tsx` — **599 lines** (8-provider catalog, OAuth/Direct connect modals, connection status cards, poll/delete).
5. `frontend/src/pages/ReviewInboxPage.tsx` — **499 lines** (Legacy `ReviewTask` split-pane inspector, evidence view, Approve/Edit/Reject).
6. `frontend/src/pages/SettingsPage.tsx` — **484 lines** (Stripe billing status/usage bars/plans, checkout verification, dead notification preferences).
7. `frontend/src/components/AppShell.tsx` — **470 lines** (Sidebar nav, mobile drawer, `TenantSwitcher`, `NotificationBell`, theme toggle, user menu).
8. `frontend/src/pages/DashboardPage.tsx` — **435 lines** (KPI stat cards, recent runs, workflow list, static guardrail summary).
9. `frontend/src/components/DeptApprovalsPanel.tsx` — **432 lines** (Department `WorkflowApproval` cards, editable AI output, Approve/Reject).
10. `frontend/src/pages/KnowledgeBasePage.tsx` — **430 lines** (Document list, upload `.pdf`/`.docx`/`.txt`/`.md`, manual text create, delete).

---


## 6. Integrations

1. **Composio (`backend/app/services/composio_service.py`, `api/v1/connectors.py`, `workflows/actions.py`):**
   - Configured via `COMPOSIO_API_KEY` (propagated to `os.environ` in `config.py:106-107`).
   - Scopes every department via `user_id = f"{tenant_id}:dept:{department_id}"` (`connectors.py:295-296`).
   - Used for managed OAuth (`create_oauth_redirect_link`), status check (`get_toolkit_connection_state`), Gmail profile resolution (`GMAIL_GET_PROFILE`), event polling (`GMAIL_FETCH_EMAILS`, `GOOGLEDRIVE_FIND_FILE`), and workflow actions (Gmail, Slack, HubSpot, Google Calendar, Google Sheets partial, Zoho Books).
2. **Stripe Billing (`backend/app/services/billing.py`, `api/v1/billing.py`):**
   - Configured via `STRIPE_SECRET_KEY`, `STRIPE_WEBHOOK_SECRET`, `STRIPE_PRICE_STARTER`, `STRIPE_PRICE_PRO`. Uses `stripe==17.1.0` (`.to_dict()` on `StripeObject`).
   - Auto-detects `test` (`sk_test_`) vs `live` (`sk_live_`) vs `unconfigured`. Handles Checkout Session creation, manual `verify-session`, Customer Portal, and signed webhook processing (`checkout.session.completed`, `customer.subscription.updated/deleted`, `invoice.payment_failed/succeeded`, `customer.deleted`).
3. **7 SaaS Connectors (`backend/app/connectors/{gmail,slack,hubspot,google_drive,google_calendar,google_sheets,zoho_books}/`; Stripe connector removed 2026-12-01, Stripe is billing-only):**
   - Direct OAuth2 configured via `SLACK_CLIENT_*`, `HUBSPOT_CLIENT_*`, `GOOGLE_CLIENT_*`, `ZOHO_CLIENT_*`, `OAUTH_STATE_SECRET`, `OAUTH_REDIRECT_BASE_URL`, `CONNECTOR_ENCRYPTION_KEYS`, `CONNECTOR_ENCRYPTION_CURRENT_KEY_ID`.
   - Credentials encrypted at rest with AES-256-GCM (`connectors/crypto.py`) using `tenant_id:connection_id` AAD.
4. **Supabase Auth & Storage (`services/supabase_auth.py`, `services/supabase_storage.py`, `core/security.py`):**
   - Configured via `SUPABASE_URL`, `SUPABASE_ANON_KEY`, `SUPABASE_SERVICE_ROLE_KEY`, `SUPABASE_JWT_SECRET`, `SUPABASE_JWT_AUDIENCE`, `SUPABASE_KNOWLEDGE_BUCKET`, `SUPABASE_PASSWORD_RESET_REDIRECT_URL`.
   - Handles user auth/JWT/JWKS and binary uploads to the `knowledge-docs` storage bucket.
5. **AI Providers (`ai/providers/{gemini,groq,dept_providers}.py`, `services/embeddings.py`):**
   - Configured via `GEMINI_API_KEY`, `GROQ_API_KEY`, `AI_PRIMARY_PROVIDER`, `AI_FALLBACK_PROVIDER`, `EMBEDDING_MODEL` (`gemini-embedding-001`, 384-d).
6. **SMTP (`services/email.py`, `api/v1/email_settings.py`):**
   - Per-tenant encrypted SMTP config in `email_settings` table, falling back to system `SMTP_HOST`, `SMTP_PORT`, `SMTP_USERNAME`, `SMTP_PASSWORD`, `SMTP_FROM_EMAIL`, `SMTP_FROM_NAME`, `SMTP_USE_TLS`, `SMTP_USE_SSL`.
7. **Redis (`core/celery_app.py`, `ai/rate_limit.py`, `api/health.py`):**
   - Configured via `REDIS_URL`. Used as Celery broker/result backend and `RedisRateLimiter` store.

---

## 7. Config and Deployment

### 7.1 Environment Variable Names (`backend/app/core/config.py:11-101` — Names Only, No Values)
- **App & URLs:** `APP_NAME` (app title), `ENVIRONMENT` (`development`/`production`), `DEBUG` (FastAPI debug flag), `API_PREFIX` (route prefix, default `""`), `FRONTEND_URL` (CORS + OAuth redirect target).
- **Database & Redis:** `DATABASE_URL` (owner/migration Postgres URL), `APP_DATABASE_URL` (`opsmind_app` RLS Postgres URL), `REDIS_URL` (Celery + rate-limiter Redis URL).
- **Supabase & Auth Cookies:** `SUPABASE_URL`, `SUPABASE_ANON_KEY`, `SUPABASE_SERVICE_ROLE_KEY`, `SUPABASE_KNOWLEDGE_BUCKET`, `SUPABASE_JWT_SECRET`, `SUPABASE_JWT_AUDIENCE`, `SUPABASE_PASSWORD_RESET_REDIRECT_URL`, `AUTH_ACCESS_COOKIE_NAME`, `AUTH_REFRESH_COOKIE_NAME`, `AUTH_COOKIE_SECURE` (must be `true` in production), `AUTH_COOKIE_SAMESITE`.
- **Connectors, OAuth & Stripe:** `CONNECTOR_ENCRYPTION_KEYS` (JSON keyring), `CONNECTOR_ENCRYPTION_CURRENT_KEY_ID`, `OAUTH_STATE_SECRET`, `OAUTH_REDIRECT_BASE_URL`, `COMPOSIO_API_KEY`, `SLACK_CLIENT_ID`, `SLACK_CLIENT_SECRET`, `HUBSPOT_CLIENT_ID`, `HUBSPOT_CLIENT_SECRET`, `STRIPE_CLIENT_ID`, `STRIPE_CLIENT_SECRET`, `STRIPE_SECRET_KEY`, `STRIPE_WEBHOOK_SECRET`, `STRIPE_PRICE_STARTER`, `STRIPE_PRICE_PRO`, `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, `ZOHO_CLIENT_ID`, `ZOHO_CLIENT_SECRET`.
- **AI & Retrieval:** `AI_DEFAULT_PROVIDER`, `AI_PRIMARY_PROVIDER`, `AI_FALLBACK_PROVIDER`, `AI_FAST_MODEL`, `AI_PRO_MODEL`, `GROQ_MODEL`, `GEMINI_MODEL`, `GROQ_FAST_MODEL`, `GROQ_PRO_MODEL`, `GEMINI_API_KEY`, `GROQ_API_KEY`, `AI_REQUEST_TIMEOUT_SECONDS`, `AI_MAX_INPUT_CHARS`, `AI_MAX_OUTPUT_TOKENS`, `GROQ_RATE_LIMIT_RPM`, `GEMINI_RATE_LIMIT_RPM`, `AI_MAX_RETRIES`, `AI_CIRCUIT_BREAKER_THRESHOLD`, `AI_CIRCUIT_BREAKER_COOLDOWN_SECONDS`, `AI_DAILY_TOKEN_LIMIT`, `AI_MONTHLY_TOKEN_LIMIT`, `AI_ALLOW_OFFLINE_FALLBACK`, `AI_FREE_TIER_MODE`, `AI_DEFAULT_MONTHLY_BUDGET_USD`, `AI_CONFIDENCE_THRESHOLD`, `AI_REDACT_OUTBOUND_PII`, `RETRIEVAL_MIN_RANK`, `RETRIEVAL_DEFAULT_TOP_K`, `RETRIEVAL_MAX_TOP_K`, `RETRIEVAL_MAX_LEXEMES`, `RETRIEVAL_VECTOR_MIN_SIMILARITY`, `RETRIEVAL_RRF_K`, `EMBEDDING_MODEL`, `EMBEDDING_DIMENSIONS`, `EMBEDDING_TIMEOUT_SECONDS`, `EMBEDDING_MAX_RETRIES`, `EMBEDDING_BATCH_SIZE`.
- **SMTP:** `SMTP_HOST`, `SMTP_PORT`, `SMTP_USERNAME`, `SMTP_PASSWORD`, `SMTP_FROM_EMAIL`, `SMTP_FROM_NAME`, `SMTP_USE_TLS`, `SMTP_USE_SSL`.
- **Tests Only (`backend/tests/conftest.py`):** `TEST_DATABASE_URL`, `TEST_APP_DATABASE_URL`.

### 7.2 Docker, CI & Local Run Commands (Windows PowerShell)
- **Dockerfiles:** **Missing** (no `Dockerfile` anywhere in repo).
- **`docker-compose.yml`:** Redis-only (`redis:7-alpine`, `128m` mem limit, AOF enabled).
- **CI (`.github/workflows/ci.yml`):** Two jobs on `push` to `main` and `pull_request`:
  - `backend`: `pgvector/pgvector:pg16` + `redis:7-alpine`, creates `opsmind_app`, runs `uv sync --locked`, `ruff check .`, `alembic upgrade head`, `alembic check`, `pytest -q`.
  - `frontend`: Node 24, `npm ci`, `npm run lint` (`oxlint`), `npm run build` (`tsc -b && vite build`), `npm test` (`vitest run`).
- **Run Locally (Windows PowerShell):**
```powershell
# 1. Start Redis (Docker)
cd c:\Users\AMK\Desktop\opsmind
docker compose up -d

# 2. Backend API (port 8000)
cd c:\Users\AMK\Desktop\opsmind\backend
.\.venv\Scripts\python.exe -m uvicorn app.main:app --reload --port 8000

# 3. Frontend Dev Server (https://localhost:5173 if .certs exist, else http://localhost:5173)
cd c:\Users\AMK\Desktop\opsmind\frontend
npm run dev

# 4. Celery Worker (Windows requires --pool=solo)
cd c:\Users\AMK\Desktop\opsmind\backend
.\.venv\Scripts\python.exe -m celery -A app.core.celery_app:celery_app worker --loglevel=info --pool=solo

# 5. Celery Beat Scheduler
cd c:\Users\AMK\Desktop\opsmind\backend
.\.venv\Scripts\python.exe -m celery -A app.core.celery_app:celery_app beat --loglevel=info

# 6. Stripe Webhook Listener (optional local billing testing)
stripe listen --forward-to http://localhost:8000/api/v1/billing/webhook
```

---

## 8. Tests

- **Backend (`backend/tests/`):** **37 test files, 297 `def test_*` tests.**
  - **Hermetic Guard (`conftest.py:1-228`):** Aborts if `TEST_DATABASE_URL` / `TEST_APP_DATABASE_URL` do not point to `localhost`/`127.0.0.1` + `opsmind_test`; blanks 22 external API env vars; forces `FakeProvider` for AI; blocks all outbound `httpx` transport.
  - **Strong real-DB coverage:** Departments, Dept Workflows lifecycle, Workflow definition/TZ, Dept executor/scheduler, Hybrid RAG (`pgvector`), RLS isolation (`test_rls_isolation.py`, 14 tests), Members/Invitations, Auth/JWT/Payload crypto, Gmail & Google Sheets connectors.
  - **Mocked-only / thin coverage:** `test_billing.py` (5 `MagicMock` unit tests; **0 HTTP/RLS/webhook tests**), `test_notifications.py` (4 `MagicMock` tests), `test_all_connectors.py` (5 unit checks; 0 polling/action tests for 6 adapters), `test_rbac_api.py` (6 tests).
  - **Zero direct tests:** `api/v1/connectors.py` HTTP routes, `services/supabase_auth.py`, `services/email.py`, `connectors/httpx_client.py`, `workflows/templating.py`.
- **Frontend (`frontend/src/`):** **7 test files, 40 mocked Vitest tests** (`api.test.ts`, `AppShell.test.tsx`, `Phase5Audit.test.tsx`, `AuthAndCompany.test.tsx`, `DepartmentRolesAndConnections.test.tsx`, `Phase4Pages.test.tsx`, `Phase6DeptWorkflows.test.tsx`). **Zero tests** for `KnowledgeBasePage`, `NotificationBell`, `DeptApprovalsPanel`, `routes.tsx`, `payloadCrypto.ts`, `SettingsPage` billing flows, `ForgotPasswordPage`, `ResetPasswordPage`, and **zero E2E tests** (no Playwright/Cypress).
- **Commands to Run:**
```powershell
# Backend pure unit tests (no local Postgres required)
cd c:\Users\AMK\Desktop\opsmind\backend
.\.venv\Scripts\python.exe -m pytest --noconftest tests/test_billing.py tests/test_notifications.py tests/test_service.py -v

# Backend full suite (requires local Postgres opsmind_test + TEST_DATABASE_URL / TEST_APP_DATABASE_URL)
.\.venv\Scripts\python.exe -m pytest -q

# Frontend tests & typecheck
cd c:\Users\AMK\Desktop\opsmind\frontend
npm test
npx tsc --noEmit
```

---

## 9. Known Issues (Verified in Code Only)

### P0 (Critical — Security, Revenue, Data Integrity)
- **`api/v1/auth.py:282-295,318-349`:** Custom SMTP password reset mints reusable 15m full-privilege `authenticated` JWT; `/auth/password/reset` accepts any regular session JWT.
- **`ai/services/dept_ai_service.py:84,256-319`:** Live `DepartmentAiService` bypasses `InputGuardrail`, `OutputGuardrail`, `PresidioPIIEngine`, `GuardrailEvent` logging, and `UsageTracker` (AI spend cap unenforced; Settings shows `$0.00`).
- **`services/billing.py:423-460`:** Stripe webhook tenant lookup queries `subscriptions` under `opsmind_app` RLS *before* `set_rls_context()` — `invoice.payment_failed` & `customer.deleted` are silently ignored.
- **`api/v1/connectors.py:568,654-727`:** Polling 5 of 8 Composio connectors (Slack, HubSpot, Sheets, Stripe, Zoho) falls through to direct `service.poll()` with `composio_managed:` token -> 401 -> `NEEDS_REAUTH` -> pauses workflows.
- **`connectors/zoho_books/connector.py:111-156`:** Violates `OAuth2Connector` interface (`str` vs `TokenSet`, nonexistent `ConnectionStatus.HEALTHY`, raw `dict` instead of `Event`).
- **`services/department_workflows.py:160-205` & `DeptWorkflowBuilderPage.tsx:260`:** `extract_required_providers` maps `sheets.*` to `"sheets"` instead of `"google_sheets"` (all Google Sheets workflows unpublishable); UI offers nonexistent `webhook.received` trigger.
- **`api/v1/reviews.py` / `ReviewInboxPage.tsx` / `DashboardPage.tsx:85-90`:** Split-brain review queue — 0 backend writers for `ReviewTask`, `/reviews` orphaned from nav, `/decide` never resumes runs, Dashboard always shows `"Zero Backlog"`.
- **`backend/migrations/` vs `models/connection.py:19`:** `alembic check` fails (exit 1) due to unmigrated 4-col unique constraint on `connections` (plus `ix_runs_active`, `ck_connections_provider`, `fk_documents_tenant_dept` drifts).

### P1 (High — Functional, Isolation, Concurrency, Frontend UX)
- **`workflows/actions.py:1242-1299,1498-1525`:** Broad Composio prefix allowlist + cross-department reusable `run_id` bypasses Stripe money-moving approval gate; Drive/Stripe actions lack Composio branches; Slack/Gmail ignore Composio errors.
- **`api/v1/email_settings.py:30-45,74-164`:** SSRF via arbitrary `smtp_host`/`smtp_port` in `/settings/email/test`; `GET /settings/email` leaks platform system SMTP host/username.
- **`api/deps.py:27-42` / `api/v1/auth.py:242-362`:** Missing CSRF protection on cookie-authenticated mutating endpoints.
- **`api/v1/billing.py:107-149` & `dept_executor.py:980` & `department_workflows.py:207`:** Pro->Advance creates duplicate Stripe subscription; monthly runs & workflow resume bypass plan quotas.
- **`services/department.py:52-88,801-895`:** `Department.settings` (`mandatory_human_approval`) is dead/unenforced; Dept Admin role update lacks hierarchy guard; `_count_other_department_admins` omits `Role.OWNER`.
- **`api/v1/knowledge.py:139-155,334-446` & `department_workflows.py:561`:** Tenant-level `require_permission` blocks dept-elevated Builders/Admins on KB write and Run Replay; Builders can create `company_shared` docs they cannot delete.
- **`services/notifications.py:54-99` & `dept_executor.py:720-749` & `runs.py:141-147`:** `notify_roles()` ignores `department_id` (cross-dept leak); `aggregate_ops` leaks all-dept stats; `department_id IS NULL` records readable by unassigned Viewers.
- **`services/department_workflows.py:584-757` & `dept_executor.py:182-248,403` & `retrieval.py:380-382`:** `run_workflow_evaluation` is a no-op stub; `pause`+`resume` fails with draft v2; `WaitNode` is a no-op; `require_sources=True` fails to pause; empty FTS lexemes skip pgvector search; missing `FOR UPDATE` on `WorkflowApproval` + non-atomic `ActionLog`.
- **`connectors/sql_repo.py:88-100` & `workflows/tasks.py:126-127,286-291` & `api/v1/connectors.py`:** Session `pg_try_advisory_lock` incompatible with PgBouncer port 6543; Celery pre-commit `.delay()` race & cross-loop `AsyncEngine` reuse; blocking sync I/O in `async def` routes.
- **Frontend (`TenantSwitcher.tsx:92-95`, `AcceptInvitePage.tsx:48,274`, `MembersPage.tsx:90`, `SettingsPage.tsx:453-481`):** Tenant switch leaks stale React Query cache; `?from=` redirect ignored by `LoginPage`; `MembersPage` fires 403 `/invitations` for non-admins; Settings notification checkboxes are dead (`defaultChecked` only).

### P2 (Medium / Low — Hardening, Dead Code, Packaging)
- **`backend/pyproject.toml`:** `stripe` is installed in `.venv` (`17.1.0`) but missing from `pyproject.toml` dependencies (will break `uv sync --locked` in CI if imported unconditionally).
- **`core/payload_crypto.py:15-51`:** Local-disk `.auth_rsa_key.pem` breaks multi-replica deploys.
- **`main.py:12-25`:** Localhost CORS origins enabled even in production; no global exception handler, `lifespan`, or structured logging.
- **`api/v1/runs.py:129-130`:** `workflow_id` query param filters `Run.workflow_version_id`.
- **`api/v1/billing.py:25,67`:** `GET /billing/status` uses `TENANT_READ` (readable by Viewers).
- **`api/v1/connectors.py:548-570`:** Composio callback skips `tk_state.get("is_active")` check.
- **Dead/Unwired Code:** `workflows/dag.py`, `schemas/workflow.py`, `app_find_user_by_email` SQL fn, 7 unused permissions in `permissions.py`, `frontend/src/features/*` empty dirs, duplicate `react-router@^8.5.1` + `react-router-dom@^7.18.5` in `package.json`, unwired backend endpoints (`email_settings`, `PATCH /tenant`, `POST /knowledge/sync/{id}`, `GET /ai/providers/status`, `GET /departments/{id}/ai/runs`), missing Audit Log read API & Workflow Version History API.

---

## 10. Conventions (With Real End-to-End Example)

### Standard Patterns in This Repo
- **Naming:** Backend Python uses `snake_case` files/functions, `PascalCase` SQLAlchemy models & Pydantic schemas (`*Create`, `*Update`, `*Out`). Frontend uses `PascalCase` `.tsx` pages/components and `camelCase` `*Api.ts` clients.
- **Multi-Tenant Safety:** Every new tenant table must inherit `UUIDPrimaryKeyMixin`, `TimestampMixin`, `TenantScopedMixin`, use `tenant_fk(...)` for cross-table FKs, enable `ENABLE` + `FORCE ROW LEVEL SECURITY` with `app_tenant_id()`, and `GRANT` privileges to `opsmind_app` in its Alembic migration.
- **Frontend Proxy:** Because `settings.api_prefix == ""`, every new top-level backend prefix must also be added to `frontend/vite.config.ts` proxy rules.

### Real End-to-End Example: `notifications` Feature
1. **Model:** `backend/app/db/models/notification.py` (`Notification` with `UUIDPrimaryKeyMixin`, `TimestampMixin`, `TenantScopedMixin`, `tenant_fk("department_id", "departments", ondelete="SET NULL")`), exported in `backend/app/db/models/__init__.py`.
2. **Migration:** `backend/migrations/versions/20261130_1050_f1a2b3c4d5e6_add_notifications_table.py` (creates table, composite index, `ENABLE/FORCE ROW LEVEL SECURITY`, `tenant_isolation` policy, `GRANT SELECT, INSERT, UPDATE, DELETE TO opsmind_app`).
3. **Service:** `backend/app/services/notifications.py` (`notify_user`, `notify_roles`, `list_user_notifications`, `mark_notification_read`, `mark_all_notifications_read`, `delete_notification`).
4. **Router:** `backend/app/api/v1/notifications.py` (`APIRouter(prefix="/notifications")`, `ReadTenantCtx = Annotated[TenantContext, Depends(require_permission(Permission.TENANT_READ))]`), mounted in `backend/app/api/v1/router.py:40`.
5. **Dev Proxy:** `frontend/vite.config.ts` proxies `/notifications` -> `http://127.0.0.1:8000`.
6. **Frontend API & Component:** `frontend/src/lib/notificationsApi.ts` calls `api(...)`; `frontend/src/components/NotificationBell.tsx` uses `useQuery({ queryKey: ['notifications', active?.id], refetchInterval: 15_000 })` and is mounted in `frontend/src/components/AppShell.tsx`.
7. **Tests:** `backend/tests/test_notifications.py`.

---

## Verification Log

### Files Directly Inspected & Commands Executed
- **Backend Core & API:** `backend/pyproject.toml`, `backend/alembic.ini`, `backend/app/main.py`, `backend/app/core/{config,celery_app,security,permissions,payload_crypto}.py`, `backend/app/api/{deps,rbac,health}.py`, `backend/app/api/v1/{router,auth,billing,connectors,current_tenant,department_ai,department_workflows,departments,email_settings,invitations,knowledge,me,members,notifications,reviews,runs,tenants}.py`.
- **Backend DB & Migrations:** `backend/app/db/{base,enums,fk,mixins,rls,session,types}.py`, all 27 files in `backend/app/db/models/`, all 27 migrations in `backend/migrations/versions/`.
- **Backend Services, Workflows, AI, Connectors:** `backend/app/services/{billing,composio_service,department,department_workflows,email,embeddings,invitations,knowledge_sync,member,notifications,retrieval,supabase_auth,supabase_storage,tenant}.py`, `backend/app/workflows/{actions,action_registry,dag,definition,dept_executor,expression,guardrails,presidio_engine,scheduler,tasks,template_seed,templating}.py`, `backend/app/ai/{rate_limit,redaction,guardrails/*,providers/*,routing/*,services/*,usage/*}.py`, `backend/app/connectors/{base,crypto,errors,ingestion,oauth,service,sql_repo,testing/memory_repo}.py` + all 8 provider adapters.
- **Frontend:** `frontend/package.json`, `frontend/vite.config.ts`, `frontend/src/{main,App}.tsx`, all 16 files in `frontend/src/pages/`, all 8 feature components in `frontend/src/components/` + `ui/`, all 17 files in `frontend/src/lib/`.
- **Infra & Tests:** `docker-compose.yml`, `.github/workflows/ci.yml`, `docker/postgres/init/01-roles.sql`, `supabase/01_create_app_role.sql`, `backend/tests/conftest.py` + all 37 backend test files + all 7 frontend test files.
- **Commands Run:** `alembic heads`, `alembic check`, AST route extraction across `backend/app/api/v1/*.py`, line-count & React Query key extraction across `frontend/src/`.

### Items Marked `NOT VERIFIED`
- Live runtime execution of the full 297-test backend suite against local `opsmind_test` PostgreSQL (`NOT VERIFIED` in this session; only unit subsets `test_billing.py`, `test_notifications.py`, `test_service.py` were executed earlier).
- Live third-party webhook delivery from Stripe production mode and live OAuth flows for non-Gmail direct OAuth apps (`NOT VERIFIED` — static code inspection only).
- Actual contents/values of local `.env` / `backend/.env` secrets (deliberately excluded per security rules; only variable names from `config.py` were documented).
