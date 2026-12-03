# OpsMind — Platform Super Admin SRS Addendum

**Document Status:** Implemented (Phases 1–4 + Enhancements E1, E1b & E1c)  
**Target Codebase:** OpsMind (FastAPI + SQLAlchemy 2.x + Alembic + PostgreSQL/Supabase + Celery/Redis + React/Vite/Tailwind)  
**Migration Head:** `q1f2a3b4c5d7` (`20261203_1900_q1f2a3b4c5d7_add_platform_alerts.py`)

---

## 1. Purpose & Scope

This addendum specifies the Platform-Level Single Super Admin capability and separate Super Admin Operations Console for OpsMind. It extends the existing multi-tenant workspace architecture without altering tenant RBAC (`Owner`, `Admin`, `Member`, and department roles `admin`, `builder`, `reviewer`, `viewer`) or modifying tenant-scoped data isolation.

---

## 2. Functional & Security Requirements

1. **Single Platform Super Admin:** Exactly one platform-level Super Admin identity exists at any time, provisioned exclusively via CLI (`backend/scripts/provision_superadmin.py`) from environment variables. No UI, signup, invitation, or API endpoint may create, promote, or demote a Super Admin.
2. **Strict Identity Separation:** The Super Admin never exists in `users`, `memberships`, or `department_members`. Tenant login (`/auth/login`), refresh (`/auth/refresh`), and `_sync_local_user` must reject the Super Admin identity.
3. **Separate Session & Route Isolation:** Super Admin authentication uses dedicated backend-signed JWTs (`aud="opsmind-superadmin"`, `scope="superadmin"`) stored in `HttpOnly` cookies (`opsmind_sa_at`, `opsmind_sa_rt`) scoped to `Path=/superadmin`. All Super Admin backend endpoints live under `/superadmin/*` and are hidden from `/openapi.json` and `/docs` (`include_in_schema=False`).
4. **Tenant Lifecycle Management:** The Super Admin can inspect all companies, members, departments, and stats, and perform validated lifecycle transitions (`suspend`, `reactivate`, `soft-delete`, `restore`, `permanent-delete`).
5. **Cross-Tenant User Management:** The Super Admin can search and filter users across companies, disable/enable accounts (synced with Supabase Auth `ban_duration`), and revoke active sessions immediately (`users.sessions_revoked_at`). The Super Admin cannot target themselves or mutate roles via user management endpoints.
6. **Platform Monitoring & Auditability:** Dedicated endpoints and UI views provide platform overview metrics, workflow run monitoring, AI usage/cost analytics, connector/integration health (active providers only; Stripe connector removed), system health probes (FastAPI, Supabase DB, Supabase Storage, Redis, Celery), and append-only `platform_security_logs`.
7. **Zero Secret Leakage:** No API response or security log may expose credentials, ciphertext, tokens, API keys, sync cursors, or raw Stripe secrets. Error strings are scrubbed via `platform_sanitize.py`.

---

## 3. Approved Architecture & Design Decisions

### 3.1 Singleton `platform_admins` Table & DB-Level Enforcement
- Stored in a dedicated `platform_admins` table (`id`, `supabase_user_id UNIQUE`, `email UNIQUE`, `full_name`, `singleton_key BOOLEAN NOT NULL DEFAULT TRUE UNIQUE CHECK (singleton_key IS TRUE)`, `sessions_revoked_at`, `created_at`, `last_login_at`).
- PostgreSQL triggers (`trg_protect_platform_admin` and `trg_protect_platform_admin_truncate`, hardened in revision `l6a7b8c9d0e2`) block `DELETE`, `TRUNCATE`, and altering `id`, `singleton_key`, `supabase_user_id`, or `email` during normal operation. Email change is a break-glass DB-owner procedure only. `trg_protect_platform_admin_truncate` blocks `TRUNCATE`.
- Database role grants enforce least privilege: `opsmind_app` (the tenant application role) has **zero** privileges on `platform_admins` and `platform_security_logs`. `platform_security_logs` is append-only (no `UPDATE`/`DELETE` grants).
- Super Admin routes use `PlatformDb` (`backend/app/db/platform_session.py`, owner connection); tenant routers never import `PlatformDb` (verified by automated test).

### 3.2 Separate Backend-Signed Token & Cookie Isolation
- `SUPERADMIN_JWT_SECRET` (minimum 32 characters) is **mandatory** at application startup (`validate_superadmin_startup_settings`); there is no fallback secret.
- Access token TTL: 15–30 minutes (`opsmind_sa_at`, `Path=/superadmin`, `HttpOnly`, `SameSite=lax`). Refresh token (`opsmind_sa_rt`, `Path=/superadmin`) re-validates the `platform_admins` row, `sessions_revoked_at`, and the live Supabase Auth ban state before issuing fresh cookies. A session has an absolute limit of `SUPERADMIN_REFRESH_TOKEN_TTL_HOURS` (default 12) from login; refreshing never extends it. If Supabase cannot answer, refresh returns `503` and keeps the cookies. Logout accepts the refresh cookie when the access token has expired.
- Failed refresh responses on both `/auth/refresh` and `/superadmin/auth/refresh` return explicit `JSONResponse` errors with session cookies deleted (`max-age=0`), preventing FastAPI from discarding cookie-deletion headers when raising `HTTPException`.
- Tenant session revocation sets `users.sessions_revoked_at` and validates against both a signed `opsmind_session_start` cookie and any JWT `amr` auth timestamp, blocking refresh-token bypass.

### 3.3 Tenant Status Lifecycle & Fail-Closed Enforcement
- `tenants.status` enum: `active`, `suspended`, `soft_deleted`, with `suspended_at`, `suspended_reason`, `deleted_at`, `deleted_reason`.
- Valid transitions only (invalid transitions return `409`):
  - `active` → `suspended` (`reason` required) or `soft_deleted` (`reason` required)
  - `suspended` → `active` (`reactivate`) or `soft_deleted` (`reason` required)
  - `soft_deleted` → `active` (`restore`) or permanent delete (subject to purge gates)
- **Enforcement on `suspended` / `soft_deleted`:**
  - Tenant API (`get_tenant_context`) returns `403 Forbidden`.
  - Published `workflow_versions` are transitioned to `PAUSED` with `pause_reason = "company suspended"`. Reactivate/restore leaves them `PAUSED` until company admins explicitly resume them.
  - All Celery Beat tasks (`poll_all_connectors_task`, `schedule_department_workflows_task` → `enqueue_due_scheduled_runs`, `resume_due_timer_runs`) and Celery workers (`poll_connector_task`, `execute_workflow_run_task`, `run_department_workflow_task`, `sync_connector_knowledge_task`) **fail closed** for missing, `suspended`, or `soft_deleted` tenants (`tenant_is_active`).
  - Suspend/reactivate/soft-delete/restore do not modify Stripe billing state.

### 3.4 Permanent Delete (Purge) Rules & `422` vs `409` Semantics
- **State Conflicts (`409 Conflict`):**
  1. Tenant is not in `soft_deleted` status.
  2. Retention window (`SUPERADMIN_PURGE_RETENTION_HOURS`, default `24`) has not elapsed since `tenants.deleted_at`.
  3. Tenant has a live paid subscription (`SubscriptionStatus.ACTIVE` or `SubscriptionStatus.PAST_DUE` with `stripe_subscription_id IS NOT NULL`). Stripe API is not called during purge; subscriptions must be canceled first.
- **Request-Body Validation (`422 Unprocessable Content`):**
  1. `confirm_slug != tenant.slug`, or
  2. `confirmation_phrase != f"DELETE {tenant.slug}"`.
- **Frontend Dialog Differentiation:** `purgeErrorMessage()` renders distinct operator copy:
  - `422`: instructs the admin to re-type the company slug and exact confirmation phrase.
  - `409`: explains that the company's current state forbids deletion and displays the server conflict reason.
- **Execution & Isolation:** Deletes tenant-scoped rows in a single atomic transaction following `TENANT_SCOPED_DELETE_ORDER`, commits, logs the purge to `platform_security_logs`, and runs best-effort Supabase Storage cleanup strictly under `<tenant_id>/`. Supabase Auth user identities are not deleted.

### 3.5 Separate UI Prefix (`/platform/*`) vs API Prefix (`/superadmin/*`)
- FastAPI mounts all routes with `api_prefix = ""`, so Super Admin API endpoints live directly at `/superadmin/*` (`/superadmin/companies`, `/superadmin/users`, `/superadmin/workflows`, `/superadmin/ai-usage`, `/superadmin/integrations`, `/superadmin/system-health`, `/superadmin/security-logs`).
- Both Vite (`frontend/vite.config.ts`) and production Nginx (`frontend/nginx.conf`) proxy `/superadmin` unconditionally to FastAPI as an API-only prefix.
- Hosting the SPA pages under `/platform/*` (`/platform`, `/platform/login`, `/platform/companies`, etc.) eliminates all URL path collisions on direct loads and browser refreshes without requiring fragile `Accept: text/html` content-negotiation rules for `/superadmin/*`.

### 3.6 Tenant-Cookie `403` Behavior on `/platform/*`
- Tenant access cookies (`opsmind_access_token`) are scoped to `Path=/`, so a browser signed into a tenant workspace sends that cookie on `GET /superadmin/auth/me` if the user manually navigates to `/platform/*`.
- `require_super_admin` detects the valid tenant cookie with no `opsmind_sa_at` cookie and returns `403 Forbidden` (`"Platform Super Admin access required"`).
- `RequireSuperAdmin` in `frontend/src/components/platform/platformRoutes.tsx` handles `401` by redirecting to `/platform/login`, and handles `403` by rendering an isolated `Access denied` screen with zero Super Admin shell, navigation, or data rendered.
- No public or tenant page links to `/platform/login` or `/platform`.

### 3.7 Backend-Owned RFC 6238 TOTP MFA & Recovery Codes (Enhancement E1b)
- **Enforcement (`SUPERADMIN_REQUIRE_MFA`):** Defaults to `true` when `ENVIRONMENT=production` (`false` otherwise). When MFA is required and the Super Admin has not enrolled yet, `POST /superadmin/auth/login` issues a limited-scope `opsmind_sa_at` session (`scope="superadmin_mfa_enroll"`, no refresh cookie) that can only reach `/superadmin/auth/me`, `/superadmin/auth/logout`, `/superadmin/auth/mfa/setup`, and `/superadmin/auth/mfa/confirm`. Any other `/superadmin/*` endpoint returns `403`.
- **Two-Step Challenge Flow:** Once enrolled, `POST /superadmin/auth/login` issues a single-use, short-lived `HttpOnly` challenge cookie (`opsmind_sa_mfa`, `Path=/superadmin`, default 300s) backed by `platform_admin_mfa_challenges`. `POST /superadmin/auth/mfa/verify` is rate-limited separately (`SUPERADMIN_MFA_VERIFY_RATE_LIMIT_PER_MINUTE`, default 5/min, `fail_closed=True`), invalidates the challenge after 5 wrong codes, and returns the exact same `401 "Invalid Super Admin credentials"` response as a wrong password.
- **TOTP Cryptography & Storage:** Pure Python stdlib RFC 6238 (SHA-1, 6 digits, 30-second steps, `+/-1` step window, `hmac.compare_digest` constant-time comparison, replay protection via `platform_admins.mfa_last_totp_step`). The base32 secret is encrypted at rest using the existing AES-256-GCM keyring (`CONNECTOR_ENCRYPTION_KEYS`), displayed once during setup as an `otpauth://` URI + manual key (no QR code library), and never logged.
- **Recovery Codes:** 10 high-entropy single-use codes are shown once on enrollment confirmation and stored only as PBKDF2-HMAC-SHA256 salted hashes in `platform_admin_recovery_codes`. Regenerating codes (`POST /superadmin/auth/mfa/recovery-codes/regenerate`) requires a valid current TOTP code.
- **Refresh Enforcement:** Refresh tokens carry `"mfa": true`; `/superadmin/auth/refresh` rejects any refresh token lacking `mfa=true` when `platform_admins.mfa_enabled` is `true` (`401` + clears cookies).
- **Redis Outage Behavior:** Because `POST /superadmin/auth/mfa/verify` uses `enforce_rate_limit(..., fail_closed=True)`, a Redis outage in `ENVIRONMENT=production` fails closed with `503 Service Unavailable` (preserving A7 fail-closed guarantees). Challenge state and attempt counters live in PostgreSQL (`platform_admin_mfa_challenges`).
- **Audit Logging:** `platform_security_logs` records `superadmin.mfa_setup_initiated`, `superadmin.mfa_enrolled`, `superadmin.mfa_enroll_failed`, `superadmin.mfa_challenge_issued`, `superadmin.mfa_verify_succeeded`, `superadmin.mfa_verify_failed`, `superadmin.mfa_recovery_code_used`, `superadmin.mfa_recovery_codes_regenerated`, `superadmin.mfa_recovery_regenerate_failed`, and `superadmin.mfa_breakglass_reset` without ever logging secrets, URIs, TOTP codes, or recovery codes.

### 3.8 Super Admin Session Tracking & Refresh-Token Rotation (Enhancement E1c)
- **Table `platform_admin_sessions` (owner-only grants):** Tracks `sid`, `admin_id`, `current_jti_hash`, `previous_jti_hash`, `previous_rotated_at`, `ip_address`, `user_agent` (truncated to 256 chars), `mfa`, `created_at`, `last_seen_at`, `expires_at`, `revoked_at`, `revoked_reason`. Only SHA-256 hashes of `jti` are persisted — never raw tokens or raw `jti` values.
- **Per-Request Session Validation:** Both access and refresh JWTs embed `sid` and `jti`. Every authenticated `/superadmin/*` request validates the `platform_admin_sessions` row (one indexed PK lookup) in addition to `platform_admins`, `sessions_revoked_at`, MFA claim, and the absolute 12h session cap.
- **Refresh-Token Rotation & Replay Detection:** `POST /superadmin/auth/refresh` locks the session row with `SELECT ... FOR UPDATE`, rotates `current_jti_hash` → `previous_jti_hash`, and mints a fresh `jti`. Replaying an already-rotated refresh token outside a 5-second parallel-refresh grace window revokes the entire session (`revoked_reason="refresh_reuse_detected"`), clears cookies, returns `401`, and logs `superadmin.refresh_reuse_detected`. Inside the 5-second grace window, a legitimate parallel refresh returns a retryable `409 Conflict` (`Retry-After: 1`) without revoking or issuing a second token pair.
- **Endpoints & UI:** `GET /superadmin/auth/sessions` (paginated, max `page_size=100`), `POST /superadmin/auth/sessions/{sid}/revoke` (required reason), and `POST /superadmin/auth/sessions/revoke-all` (required reason, `keep_current` option). Logout ends every session (`sessions_revoked_at`), so it marks the current row `logout` and every other active row `logout_other_session`. `last_seen_at` is written at most once a minute in its own short transaction, so no session row lock is held for the length of a request. The grace window starts when a rotation completes; on `409` the UI waits one second and replays the original request with the shared cookies. Enrollment-only sessions receive a DB row and can be listed/revoked by a full session while still blocked (`403`) from non-MFA routes. Surfaced in the **Sessions** section on `/platform/security`.
- **Audit Actions:** `superadmin.session_created`, `superadmin.session_revoked`, `superadmin.sessions_revoked_all`, `superadmin.refresh_reuse_detected`.

---

### 3.9 Emergency Controls (Enhancement E2a)
All actions live under `/superadmin/ops/*`, require a 3–500 character reason and write a `platform_security_logs` row (success rows commit with the action; refusals are logged in their own transaction). Lists expose metadata only.
- **Run cancel** is cooperative: a `run_cancel_requests` row makes the executor stop before its next node. A step in progress finishes and nothing is undone; a run already on its last step still succeeds. Runs nobody is executing are cancelled at once. Beat settles leftovers: waiting runs, and `running` runs whose request is over 15 minutes old. Cancelled runs' pending approvals expire and cannot be decided.
- **Workflow pause** sets `workflows.platform_paused_at`, separate from version status. The company cannot resume or activate the workflow (409) and runs that have not started are cancelled. Runs under way continue. The admin's reason is never shown to the company.
- **Resume** republishes only a version this pause stopped, after checking company, department, plan limit and connectors; otherwise it just lifts the hold.
- **Force poll** accepts healthy connections of active companies, at most once per 60 s per connection. The audit row is committed before the task is queued; a queue failure returns 503 and does not start the cooldown.
- `celery_app.set_default()` is required: API threads otherwise enqueue to Celery's unconfigured default app.

### 3.10 AI Provider Switch & Storage Cleanup Outbox (Enhancement E2b)
- **AI mode** is one row in `platform_ai_control` (`default`, `groq_first`, `gemini_first`, `groq_only`, `gemini_only`, `all_off`), read before every AI step, so no restart is needed. `*_first` only reorders `auto` steps; `*_only` and `all_off` override the provider chosen in a step, and a model the forced provider does not offer is ignored. With `all_off`, or when the row cannot be read, the AI step fails its run and no provider is called. Embeddings are not affected. `opsmind_app` can read only `mode`.
- Changing the mode needs a reason; `all_off` also needs the phrase `DISABLE AI` (checked by the server). `*_only` is refused when that provider has no API key. A banner shows on every platform page while an override is active.
- **Storage cleanup**: the purge writes one `storage_cleanup_jobs` row per file in its own transaction, so a crash or storage outage cannot lose the paths. The request tries at once; Beat (`opsmind.process_storage_cleanup`, every minute) retries with backoff from 1 minute to 6 hours and marks a job `dead` after 8 failures. A job is deleted when its file is. Paths must be inside `<former tenant id>/` (code and CHECK constraint) and are never returned by the API. A dead job can be retried manually.
- The E2b downgrade refuses to run while jobs remain.

### 3.11 Platform Alerts & Heartbeat (Enhancement E3a)
- Beat queues `opsmind.platform_monitor` every minute; a worker runs it, writes the `beat` row in `platform_heartbeats`, then evaluates every check in its own transaction. A failing check neither stops the others nor resolves its alerts.
- `platform_alerts` holds at most one unresolved row per problem (per company where one applies). Alerts resolve by themselves; acknowledging needs a reason, is logged, and only hides the alert from the badge and banner. Resolved alerts are deleted after 90 days. A company's alerts are deleted with the company.
- Kinds: `beat_down`, `worker_down`, `redis_down`, `queue_backlog` (> 200), `run_queued_stuck` (15 min), `run_running_stuck` (no run or step activity for 20 min), `connector_failing` (60 min), `failure_spike` (>= 20 finished runs and >= 50% failed in an hour), `storage_cleanup_dead`, `ai_override_active` (24 h), `login_attack` (>= 10 in 15 min), `refresh_reuse` (24 h). Thresholds are constants in `platform_alerts.py`.
- With a stale heartbeat (> 5 min), waiting tasks mean the worker is down; an empty queue means Beat is. `GET /superadmin/alerts/summary` repeats the infrastructure checks, so they work without Celery. If everything is down and nobody opens the console, nothing is sent: use an external uptime monitor.
- Alert details contain counts and ids only.

## 4. Acceptance Criteria

- [x] Exactly one `platform_admins` row enforced by DB unique constraint, check constraint, and trigger; `opsmind_app` has no access to `platform_admins` or `platform_security_logs`.
- [x] Missing `SUPERADMIN_JWT_SECRET` prevents backend startup; `/superadmin/*` is absent from `/openapi.json`.
- [x] Anonymous requests to `/superadmin/*` return `401`; every tenant role (`owner`, `admin`, `builder`, `reviewer`, `viewer`) returns `403`.
- [x] `saApi.ts` never sends `X-Tenant-ID`, refreshes only via `POST /superadmin/auth/refresh`, and `/platform/*` never calls tenant endpoints.
- [x] Tenant suspend/soft-delete returns `403` on tenant APIs, pauses published workflow versions, and causes all Beat/worker tasks to fail closed.
- [x] Permanent delete enforces all `409` state gates and `422` confirmation gates, deletes only the target tenant's rows and `<tenant_id>/` storage objects, and leaves all other tenants intact.
- [x] Revoking user sessions invalidates both active access tokens and `/auth/refresh`, clearing stale session cookies on rejection.
- [x] Secret-leak scanner confirms zero secrets in any Super Admin success or error response.
- [x] Production `nginx.conf` passes `nginx -t` and routes `/superadmin/*` → FastAPI and `/platform/*` → `index.html`.

---

## 5. Super Admin Account Rotation & Recovery Procedure

All operations preserve the singleton protection on `platform_admins`. Never drop `uq_platform_admins_singleton_key` or `ck_platform_admins_singleton_true`.

### 5.1 Rotating the Super Admin Password
1. Update the password for the Super Admin user in **Supabase Auth Dashboard** (Authentication → Users) or via Supabase Admin API.
2. Update `SUPERADMIN_PASSWORD` in your deployment secret manager / local `backend/.env` (never commit `.env`).
3. Optionally revoke existing Super Admin sessions by setting `platform_admins.sessions_revoked_at = now()` as the DB owner role.
4. Verify sign-in at `/platform/login` (which hits `POST /superadmin/auth/login`).

### 5.2 Rotating `SUPERADMIN_JWT_SECRET`
1. Generate a new cryptographically random secret (≥ 32 characters) and update `SUPERADMIN_JWT_SECRET` in the environment.
2. Restart the backend service. All existing `opsmind_sa_at` and `opsmind_sa_rt` cookies immediately become invalid and require fresh login at `/platform/login`.

### 5.3 Changing the Super Admin Email or Recovering a Lost Account
Because `trg_protect_platform_admin` blocks `DELETE` and blocks changing `email` or `supabase_user_id` during normal operation, email/identity replacement requires privileged DB-owner maintenance:
1. Provision or update the target user in Supabase Auth (or confirm the new `supabase_user_id` and `email`).
2. Update `SUPERADMIN_EMAIL`, `SUPERADMIN_PASSWORD`, and `SUPERADMIN_FULL_NAME` in the server environment.
3. In a single DB-owner transaction (maintenance window):
   ```sql
   BEGIN;
   ALTER TABLE platform_admins DISABLE TRIGGER trg_protect_platform_admin;
   UPDATE platform_admins
      SET supabase_user_id = '<new_supabase_user_uuid>',
          email = '<new_lowercase_email>',
          sessions_revoked_at = now()
    WHERE singleton_key IS TRUE;
   ALTER TABLE platform_admins ENABLE TRIGGER trg_protect_platform_admin;
   COMMIT;
   ```
4. Run `uv run python scripts/provision_superadmin.py` to verify the row reports `verified`, then confirm `SELECT count(*) FROM platform_admins;` returns `1` and `trg_protect_platform_admin` is enabled.
5. Ban or delete the old Supabase Auth user if recovering from compromise.

### 5.4 Break-Glass MFA Reset (Lost Authenticator & Recovery Codes)
If the Super Admin loses both their authenticator device and all single-use recovery codes, a DB-owner operator can reset MFA from the backend host:
1. Ensure `DATABASE_URL` (DB owner credentials) is set in the environment.
2. Run the break-glass CLI with explicit confirmation and an audit reason (from `backend/`):
   ```powershell
   uv run python scripts/reset_superadmin_mfa.py --confirm-reset-mfa --reason "Lost authenticator device"
   ```
   The script refuses to run without `--confirm-reset-mfa`.
3. The script clears all MFA fields on `platform_admins`, deletes all rows in `platform_admin_recovery_codes` and `platform_admin_mfa_challenges`, revokes all active Super Admin sessions (`sessions_revoked_at = now()`), and writes a `superadmin.mfa_breakglass_reset` entry to `platform_security_logs`.
4. Sign in at `/platform/login`; when `SUPERADMIN_REQUIRE_MFA` is enabled (default in production), the console immediately routes the admin to `/platform/mfa-setup` to enroll a new authenticator and save a fresh set of 10 recovery codes.
