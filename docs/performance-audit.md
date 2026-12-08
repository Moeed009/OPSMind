# OpsMind performance and production-readiness audit

- **Date:** 2026-12-04
- **Branch:** `feature/superadmin-platform`. The working tree includes uncommitted Super Admin
  billing and redesign changes.
- **Scope:** Phases 1–3 (measure and report). No application code was changed for this audit.
- **Phase 4 fixes:** these wait for approval. Fixes are delivered as file lists and commit
  messages; Abdul commits them himself.

## 0. How this was measured, and what was not

| Item | Setup |
|---|---|
| Machine | Windows 11 Pro laptop; Postgres 16 in Docker (`opsmind-audit-testpg`, loopback); Redis in Docker |
| Database | Separate throwaway DB `opsmind_load`, migrated from empty to head `s3b4c5d6e7f9`. Synthetic data from [`perf-audit/seed.sql`](perf-audit/seed.sql). The **live Supabase DB was never touched.** |
| Backend under test | Production-equivalent command: one `uvicorn` process, as in `backend/Dockerfile:38`. Started from a folder with no `.env`, with test-only secrets. LLM keys were empty (`AI_DEFAULT_PROVIDER=offline`). |
| Load tool | k6 (already installed). Scenario [`perf-audit/load.js`](perf-audit/load.js): 20 → 100 virtual users, 2 min, 17 read endpoints, 0.5–1.5 s think time. |
| SQL profiling | Audit-only wrapper that counts and times every SQL statement per request with SQLAlchemy events. Not committed. |
| Lighthouse | `npx lighthouse@12` (temporary download, not added to `package.json`). Mobile preset with simulated throttling, against `vite preview` of the production build. |

**Not measured (and why):**

- **Login, signup and refresh.** These call Supabase Auth. Load-testing them would hit the real
  Supabase project and its rate limits.
- **LLM latency, token use and retries.** Real calls cost money (zero-spend rule). Covered by
  code review only (§2, finding M6).
- **Knowledge retrieval search.** Needs real embedding calls.
- **Lighthouse on dashboard, workflow builder and Super Admin pages.** These need a logged-in
  session. Only the two login pages were measured.
- **Test coverage %.** Neither `pytest-cov`/`coverage` nor `@vitest/coverage-v8` is installed;
  adding them is a new dependency.
- **Docker image sizes.** No images are built locally.
- **Supabase pooler connection limit.** Plan-specific; read it from the Supabase dashboard.
- **Absolute production latency.** Supabase is a network hop away rather than on loopback.
  Connection hold times will be *longer* in production, which makes finding C1 worse, not
  better.

---

## 1. Baseline numbers (before)

### 1.1 Test suites

| Suite | Result | Time |
|---|---|---|
| Backend `pytest` (throwaway DB) | **923 passed, 0 failed**, 33 warnings | 353 s (wall 367 s) |
| Frontend `vitest` | **203 passed** (21 files) | ~42 s |
| Frontend `oxlint` / `npm run build` | clean / OK | build 1.7 s |

The slowest backend test is
`test_security_batch1.py::test_f01_composio_oauth_callback_rejects_missing_forged_and_replayed_state`
at 11.1 s. Every other test takes ≤ 4.5 s.

### 1.2 Routes

There are **145 API routes**. 131 are sync `def` routes, which run in the AnyIO worker-thread
pool. 14 are `async def` routes: 7 in `connectors.py`, 2 for the Stripe webhook, 1 for the
department AI test, and 4 for the docs. 45 routes are under `/superadmin`.

### 1.3 Single-request profile (no load)

| Endpoint | Total | SQL queries | DB time | Note |
|---|---|---|---|---|
| `GET /knowledge` (320 docs) | **1,927 ms** | **645** | 1,302 ms | 2 queries per document (N+1) |
| `GET /department-workflows` (48 workflows) | **448 ms** | **154** | 292 ms | 3 queries per workflow (N+1) |
| `GET /departments/{id}/workflows` (6 workflows) | 117 ms | 24 | 45 ms | same N+1 |
| `GET /departments/{id}/dashboard` | 75 ms | 18 | 37 ms | |
| `GET /me` | 73 ms | 4 | 21 ms | 22 ms in-process after warm-up |
| `GET /runs`, `/notifications`, `/audit-logs`, `/members` | 34–73 ms | 5–6 | 11–17 ms | paginated or small |
| `GET /superadmin/overview` | 747 ms (first call) | — | — | |
| `GET /superadmin/companies`, `/users`, `/ops/runs` | 31–56 ms | — | — | |

No single statement took longer than 100 ms. The slow requests are slow because they make many
small queries, not because any one query is slow.

### 1.4 Load test, 20 → 100 users, 2 min

| Run | Req/s | Error rate | p50 | p95 | p99 |
|---|---|---|---|---|---|
| **A. Baseline (all 17 routes)** | **4.8** | **28.2%** | 832 ms | **30.00 s** | 30.09 s |
| B. Baseline with the two N+1 routes removed | 14.2 | 9.1% | 396 ms | 30.00 s | 30.00 s |
| C. Experiment: cap 18 in-flight requests, all routes | 9.7 | **0.0%** | 2.46 s | 12.74 s | 25.20 s |
| D. Experiment: cap 18 + no N+1 routes (≈ C1 + C2 + H1 fixed) | **28.7** | **0.0%** | 1.14 s | **1.72 s** | 1.87 s |

Run A per route:

| Route | p50 | p95 | p99 |
|---|---|---|---|
| `kb:/knowledge` | **24.69 s** | 30.01 s | 30.01 s |
| `wf:/department-workflows` | **6.53 s** | 30.00 s | 30.06 s |
| `ws:/departments` | 1.20 s | 30.00 s | 30.04 s |
| `sa:/ai-usage` | 1.09 s | 27.13 s | 29.45 s |
| `wf:/dept/workflows` | 1.06 s | 30.00 s | 30.06 s |
| `sa:/ops/runs` | 1.03 s | 30.00 s | 30.00 s |
| `sa:/companies` | 839 ms | 30.00 s | 30.23 s |
| `ws:/dept/dashboard` | 660 ms | 30.00 s | 30.05 s |
| `wf:/workflow/runs` | 656 ms | 30.00 s | 30.05 s |
| `auth:/me` | 645 ms | 30.00 s | 30.10 s |
| `ws:/audit-logs` | 543 ms | 30.00 s | 30.00 s |
| `ws:/members` | 492 ms | 30.00 s | 30.00 s |
| `ws:/notifications/unread` | 488 ms | 30.00 s | 30.16 s |
| `ws:/tenant` | 478 ms | 30.01 s | 30.07 s |
| `ws:/notifications` | 380 ms | 30.00 s | 30.00 s |
| `sa:/overview` | 283 ms | 30.00 s | 30.00 s |
| `ws:/runs` | 278 ms | 30.00 s | 30.00 s |

Run A logged 475 `QueuePool limit of size 10 overflow 10 reached, connection timed out,
timeout 30.00` errors, plus 5 for the platform pool (size 6, overflow 6).

### 1.5 DB pool settings

| Engine | File | Pool | Recycle / pre-ping / keepalive |
|---|---|---|---|
| App (RLS role) | `backend/app/db/session.py:17-28` | `pool_size=10, max_overflow=10` → 20 | 180 s / yes / yes |
| Platform (owner role) | `backend/app/db/platform_session.py:20-31` | `6 + 6` → 12 | 180 s / yes / yes |
| Connectors (async) | `backend/app/api/v1/connectors.py:122-125` | SQLAlchemy default `5 + 10` → 15 | **none** / **no** / **no** |
| `pool_timeout` | all engines | default 30 s | |

That is up to **47 Postgres connections per backend process**, plus every Celery worker
process. The AnyIO default thread pool is **40 threads**, more than the 20 app connections.

### 1.6 Frontend

**Build:** 52 JS chunks, `dist` 1.2 MB in total. 30 routes are lazy-loaded in `App.tsx`.

| Chunk | Size | gzip |
|---|---|---|
| `index` (entry) | 387.9 kB | 116.2 kB |
| `DeptWorkflowBuilderPage` (xyflow) | 237.2 kB | 74.5 kB |
| `Toast` (shared UI chunk) | 111.1 kB | 37.6 kB |
| `index.css` | 70.3 kB | 12.9 kB |
| `DepartmentDetailPage` | 46.4 kB | 12.1 kB |

**Lighthouse** (mobile, simulated throttling):

| Page | Perf | A11y | Best practices | FCP | LCP | TBT | CLS |
|---|---|---|---|---|---|---|---|
| `/login` | 87 | 100 | 96 | 2.3 s | 3.7 s | 90 ms | 0 |
| `/platform/login` | 90 | 100 | 96 | 2.3 s | 2.4 s | 110 ms | 0 |

Lighthouse flagged three issues on these pages:

- **Render-blocking:** the Google Fonts stylesheet (`frontend/index.html:10`), estimated
  1,148 ms.
- **Unused JS:** 60 KiB in the entry chunk and 28 KiB in the `Toast` chunk.
- **Console errors:** two 401s from the pre-login session probe. This is expected
  (unauthenticated), but it shows up as console noise.

---

## 2. Findings, ranked by impact

### Critical

#### C1. The DB pool deadlocks under concurrency, and 28% of requests fail at 100 users

**Evidence**

- Run A: 28.2% errors, p95 30 s, 475 `QueuePool … timeout 30.00` errors.
- Sampled `pg_stat_activity` during a 100-user burst: **all 20 app connections were
  `idle in transaction` (waiting on `ClientRead`) for 3.6 → 18.5 s**. The connections were
  checked out, but the app sent nothing on them.
- One request uses only one connection (measured with pool checkout events), so this is not a
  nested-session leak.
- Capping in-flight requests at 18, below the pool size (runs C and D), took errors to **0.0%**
  with no other change.

**Cause**

`get_user_db` (`backend/app/api/deps.py:47-51`) checks out a connection in a sync dependency,
running on a worker thread. The endpoint then runs in a *separate* worker-thread hop.

With 40 threads and 20 connections, new requests take all free threads and block for up to
30 s waiting for the pool (`session.py:20-21`). Meanwhile the requests that already hold a
connection cannot get a thread to continue. Nothing progresses until the 30 s pool timeout
fires.

Real Supabase latency makes each hold longer, so production will hit this at lower
concurrency than the local test did.

**Fix**

1. Add admission control so in-flight requests per process stay below `pool_size +
   max_overflow`. An async semaphore middleware is about 15 lines and needs no new dependency.
   The prototype is `perf-audit/admission_experiment.py`.
2. Set `pool_timeout` to about 5 s and turn a pool timeout into a `503` with `Retry-After`
   instead of a `500`.
3. Make the AnyIO thread limit and the pool size explicit settings, and document the rule
   (in-flight cap < pool size).

#### C2. `/knowledge` has an N+1 query and no pagination

**Evidence:** 320 documents → **645 queries, 1.93 s** for one user. Under load the p50 is
**24.7 s**. That one route holds a pooled connection for seconds, which feeds C1.

**Code:**

- `backend/app/api/v1/knowledge.py:309` loads **every** document with no `limit`.
- `knowledge.py:311-323` then runs `COUNT(doc_chunks)` and "first chunk" as two queries per
  document.

**Fix:**

1. Replace the loop with one aggregate. Use `GROUP BY document_id` for counts, and
   `DISTINCT ON (document_id) … ORDER BY chunk_index` or a lateral join for the preview.
2. Add `limit`/`offset` (or cursor) pagination with a cap such as 100. The UI needs a matching
   "load more".

### High

#### H1. Workflow lists have an N+1 query (and load on every dashboard visit)

**Code:** both list functions call `_get_workflow_and_versions` once per workflow, at 3 queries
each:

- `backend/app/services/department_workflows.py:318-322` (`list_department_workflows`)
- `department_workflows.py:354-357` (`list_all_department_workflows`)

**Evidence:** `/department-workflows` makes 154 queries in 448 ms for 48 workflows, and under
load its p50 is 6.5 s. The dashboard calls it on every load (`useAllDeptWorkflows` in
`frontend/src/pages/DashboardPage.tsx:103`).

**Fix:** load all versions for the listed workflow ids in one `IN (...)` query, then group them
in Python. The existing `uq_workflow_versions_workflow_id_version_number` index covers it.

#### H2. The backend runs as one process with no worker setting

**Code:** `backend/Dockerfile:38` runs `uvicorn app.main:app` without `--workers`.

**Evidence:** run D shows a ceiling of about 29 req/s at p95 1.7 s for one process on this
laptop.

**Fix:**

1. Add `--workers` (or a `WEB_CONCURRENCY` env var). uvicorn supports this without a new
   dependency.
2. Size it together with C1: (workers × 47 connections) + Celery must fit the Supabase pooler
   limit.
3. Shrink the platform and connector pools.

#### H3. Async routes run blocking DB and HTTP calls on the event loop

**Code:** these `async def` routes run sync code directly on the event loop. Each call freezes
**every** in-flight request for the duration of a DB round-trip or an HTTP call.

| Place | Blocking call |
|---|---|
| `backend/app/api/v1/connectors.py:312-325` (`list_connections`) | sync `department_service` queries on `tc.db` |
| `connectors.py:369` (`start_oauth`) | sync Composio HTTP call (`composio_service.authorize_provider`) |
| `connectors.py:645`, `:715`, `:757` | sync `get_session_factory()()` sessions |

Other parts of the same file already use `run_in_threadpool`, for example lines 542, 552 and
684.

**Fix:** wrap these calls in `run_in_threadpool`, or make the handlers plain `def`. Not
load-tested here, because `/connections` returned 503 in the first run due to the test key
format.

#### H4. List APIs have no upper bound

**Code:**

- `department_workflows.py:1134-1162` returns *all* runs of a workflow. That was 69 KB for 167
  runs, and it grows forever.
- `/members` (`backend/app/api/v1/members.py:14`) is unpaginated.
- `/knowledge` is covered in C2.

**Fix:** add a `limit` (default 50, max 200) plus a cursor, and keep the response shape
backwards compatible with an optional `next_cursor`.

#### H5. The connector async engine is missing the Supabase-pooler hardening

**Code:** `connectors.py:122-125` has no `pool_pre_ping`, `pool_recycle` or TCP keepalives.

The sync engines got these settings in commit `82dc94b` to stop Supabase pooler disconnects
during long calls. The async engine runs connector polls, which are exactly such long calls.

**Fix:** use the same settings as `session.py:17-28` and an explicit, smaller pool.

### Medium

#### M1. Dashboard polling roughly equals one process's capacity at 100 users

**Code:** one open dashboard polls four endpoints:

| Endpoint | Interval | Where |
|---|---|---|
| `/runs` | 10 s | `DashboardPage.tsx:107-112` |
| `/reviews` | 15 s | `DashboardPage.tsx:121-126` |
| `/notifications/unread-count` | 15 s | `NotificationBell.tsx:47-53` |
| `/runs?limit=` (analytics) | 60 s | `DashboardPage.tsx:114-119` |

That is about **0.25 req/s per open tab**, so 100 open dashboards ≈ 25 req/s. That is close to
the measured single-process ceiling (H2). Polling does pause in hidden tabs (TanStack default).

**Fix:**

1. Raise the `/runs` interval to 30 s.
2. Merge unread count and reviews into one "badges" endpoint.
3. Longer term, use SSE for run updates.

#### M2. The Google Fonts stylesheet blocks rendering

**Code:** `frontend/index.html:10`. Lighthouse estimates 1.15 s, and the login LCP is 3.7 s on
mobile. It also sends every visitor's IP to Google, and it is why the CSP allows
`fonts.googleapis.com` (`frontend/nginx.conf:26`).

**Fix:** self-host the three WOFF2 files under `public/fonts` with `font-display: swap` and
`<link rel="preload">`, then drop the Google hosts from the CSP. No npm dependency is needed.

#### M3. 36 foreign keys have no leading index

Found by querying `pg_constraint` against `pg_index`. Most are low-traffic `created_by` or
`decided_by` columns. These are worth indexing because they sit on hot or tenant-delete paths:

- `department_members(user_id)`, used by `get_assigned_department_ids` on many routes
- `documents(tenant_id, department_id)`, used by knowledge filtering
- `runs(tenant_id, event_id)`
- `ai_runs(tenant_id, workflow_run_id)`
- `action_logs(tenant_id, run_step_id)`
- `usage_records(tenant_id, workflow_id)`

**Needs a new migration**, so this waits for approval.

#### M4. No error tracking, metrics or slow-query logging

`grep` for Sentry, Prometheus, OpenTelemetry and StatsD across `backend/app`, `pyproject.toml`
and `package.json` returned nothing. No slow-query hook exists either.

**Fix (free options):**

1. Log any request slower than 1 s and any statement slower than 200 ms. This is the same
   event hook used for this audit.
2. Add Postgres `log_min_duration_statement` on Supabase.
3. Error tracking (Sentry's free tier or GlitchTip) would be a new dependency, so it needs
   approval.

#### M5. The entry bundle is large and some of it is unused

**Evidence:** the entry chunk is 388 kB (116 kB gzip). Lighthouse reports 60 KiB unused on
`/login`, plus 28 KiB unused in the shared `Toast` chunk (111 kB).

**Fix:** keep providers and heavy UI out of the entry chunk, and check whether
`Toast`/Radix is pulled in by the auth routes. Finding the biggest dependencies needs a bundle
visualiser (a new dev dependency).

#### M6. LLM calls retry too quickly and nothing is cached (code review only, not measured)

**What the code does:**

| Item | Where |
|---|---|
| Per-call timeout 30 s | `backend/app/ai/providers/dept_providers.py:46`, `:107`, `:189` |
| 2 attempts with a **50 ms** backoff | `backend/app/ai/routing/dept_router.py:24`, `:92-108` |
| Token usage is recorded | `dept_providers.py:158-163`, `:242-247` |
| Response cache | none found |

A 50 ms retry against a 429 from Groq or Gemini almost always fails again. Groq returns
`retry-after`, and `groq.py:95-103` reads it, but the department router does not use it.

**Fix:**

1. Exponential backoff with jitter that honours `retry_after_seconds`.
2. Optionally cache identical classify/extract calls by input hash for a short TTL.

### Low

#### L1. `/health/ready` is slow on first call

It took 493 ms on first call (Redis connect); later calls are fast. Fine as is. Keep the
readiness probe timeout ≥ 2 s.

#### L2. The backend image is single-stage

`backend/Dockerfile` has one `FROM`. It does already run as the non-root user `opsmind`
(`Dockerfile:27`). A builder stage that installs with `uv` and copies only the venv would
shrink the image. The image size was not measured.

#### L3. Coverage cannot be measured

Neither `pytest-cov`/`coverage` nor `@vitest/coverage-v8` is installed. Adding them is a new
dev dependency, so it needs approval. Also, 33 test warnings are `InsecureKeyLengthWarning`
from short HMAC keys in tests; this is noise only.

#### L4. Login page makes a 401 call before sign-in

The pre-login session probe produces two 401s, which show up as console errors and cost 4
points in Lighthouse "best practices". Skip the probe when no session cookie hint exists.

---

## 3. Production-readiness checklist

| Area | Item | Status | Evidence |
|---|---|---|---|
| Security | Secrets in repo | **Pass** | Only `.env.example` and `backend/.env.example` are tracked; no key patterns (`sk_`, `eyJ`, `AIza`, `gsk_`) in them. `.gitignore:5-8` ignores `.env` files. |
| | CORS | **Pass** | Explicit origin allowlist plus credentials, and fixed methods and headers (`main.py:122-130`). |
| | Rate limiting | **Partial** | Present (`core/rate_limit.py`). Fail-closed only where `fail_closed=True` in production (`rate_limit.py:113-122`), as for Super Admin login. Tenant auth limits fall back when Redis is down. |
| | JWT expiry and rotation | **Pass** | Tenant tokens are checked for signature, `exp`, `aud` and `iss` (`core/security.py:46-73`). Super Admin access tokens last 20 min (`config.py:43`, enforced 15–30). Refresh rotation and replay detection are covered by `test_superadmin_sessions.py`. |
| | MFA | **Pass** | TOTP, recovery codes and challenge limits are covered by `test_superadmin_mfa.py` (all passing). |
| | SQL injection | **Pass** | One dynamic SQL statement, `platform_companies.py:681`, uses a constant table/column whitelist with a bound parameter. Everything else uses the SQLAlchemy expression API. |
| | Input validation | **Pass** | Pydantic schemas on all bodies. Query params are typed. |
| | RBAC on every Super Admin route | **Pass** | 45 `/superadmin` routes. A 401/403 matrix is covered by `test_superadmin_phase1.py` (tenant roles get 403). |
| | Security headers | **Pass** | API: `main.py:143-155` (nosniff, DENY, CSP, HSTS). SPA: `frontend/nginx.conf:22-28` (CSP, HSTS, Permissions-Policy). |
| Reliability | Health and readiness | **Pass** | `/health`, plus `/health/ready` checking DB and Redis (measured: `{"database":true,"redis":true}`). |
| | Graceful shutdown | **Pass** | Lifespan disposes engines on exit (`main.py:89-96`). |
| | Retries with backoff | **Partial** | Celery `task_acks_late` and `task_reject_on_worker_lost` (`core/celery_app.py:30-34`). The LLM retry backoff is 50 ms (M6). |
| | Timeouts on external calls | **Partial** | LLM 30 s, JWKS 5 s (`security.py:42`), Redis 0.5 s (`rate_limit.py:99`). No `httpx` client without a timeout was found by grep. The Composio SDK calls were not verified. |
| | Under load | **Fail** | C1: 28% errors at 100 users. |
| | Job idempotency | **Partial** | Run creation has an `idempotency_key` column. Task-level idempotency was not verified end to end. |
| | Migration safety | **Pass** | CI runs `alembic check` and enforces a single head (`.github/workflows/ci.yml:77-84`). Measured: a fresh empty DB upgraded to head with no errors. |
| Observability | Structured logging | **Pass** | JSON log lines with `request_id` (seen in the load-test server log). |
| | Request IDs | **Pass** | `X-Request-ID` is propagated and echoed (`main.py:133-142`). |
| | Error tracking | **Fail** | None (M4). |
| | Metrics | **Fail** | None (M4). |
| | Slow-query logging | **Fail** | None (M4). |
| Deployment | Backend Dockerfile | **Partial** | Non-root (`Dockerfile:27`) with a healthcheck, but single-stage and one process (H2, L2). |
| | Frontend Dockerfile | **Pass** | Multi-stage (`node:24-slim` → `nginx:alpine`), gzip, 1-year asset caching. |
| | Env config | **Pass** | `pydantic-settings`, `.env.example` files, startup validation of Super Admin settings (`main.py:92`). |
| | Workers and concurrency | **Fail** | One web process. Celery worker concurrency is left at the default (`docker-compose.yml:88`). |
| | CI | **Pass** | Ruff, migrations, `alembic check`, pytest, a mandatory RLS isolation job, `pip-audit`, oxlint, build, vitest, `npm audit`, and Docker builds (`ci.yml`). |
| Data | Backups | **Not verifiable** | Managed by Supabase; check PITR or daily backups in the dashboard. |
| | FK indexes | **Partial** | 36 FKs without a leading index (M3). |
| | Tenant isolation | **Pass** | All tenant tables have RLS **and FORCE RLS**. The 15 tables without FORCE are platform/global (`platform_*`, `stripe_webhook_events`, `workflow_templates`, `alembic_version`), by design. CI runs the RLS tests with no skips allowed. |
| | Soft delete | **Pass** | Company lifecycle has a soft delete, a retention window and a purge gate (`platform_companies.py:509-640`). |
| Tests | Coverage % | **Not measured** | No coverage tool (L3). |
| | Critical paths without tests | **Partial** | No concurrency or load test exists in CI, which is why C1 went unnoticed. |
| | Flaky tests | **Pass (1 run)** | 923/923 and 203/203 passed. Only one run was made, so flakiness is not proven either way. |

---

## 4. Quick wins (under 1 hour each, no migration, no new dependency)

| # | Change | Expected effect |
|---|---|---|
| 1 | Admission-control middleware with in-flight cap < pool size (C1) | Errors at 100 users: 28% → 0% (measured in runs C and D) |
| 2 | `pool_timeout≈5` and pool timeout → `503 Retry-After` (C1) | Fast, honest failure instead of 30 s hangs |
| 3 | `/knowledge`: replace the per-document loop with one aggregate query (C2) | 645 → ~2 queries; 1.9 s → well under 100 ms for one user |
| 4 | Batch version loading in both workflow lists (H1) | 154 → ~4 queries |
| 5 | Copy pool hardening to the connector async engine (H5) | Fewer pooler disconnects during polls |
| 6 | `run_in_threadpool` around sync calls in async connector routes (H3) | No event-loop stalls |
| 7 | `--workers` from an env var in `Dockerfile` (H2) | Roughly linear scaling, sized to the pooler limit |
| 8 | Dashboard `/runs` poll 10 s → 30 s (M1) | −0.07 req/s per open dashboard |
| 9 | Self-hosted fonts with preload (M2) | Removes the ~1.1 s render-blocking request |

## 5. Bigger changes (more than an hour, or need approval)

| Change | Why | Approval needed |
|---|---|---|
| Pagination for `/knowledge`, workflow runs and `/members` (C2, H4) | Response shape plus UI "load more" | **Yes** (API change) |
| FK index migration (M3) | Hot-path joins and tenant purge | **Yes** (migration) |
| Error tracking (M4) | Production visibility | **Yes** (new dependency) |
| Coverage tooling (L3) | Know what is untested | **Yes** (new dev dependency) |
| SSE for run updates instead of polling (M1) | Removes most polling load | Design |
| Multi-stage backend image (L2) | Smaller, faster deploys | No |
| LLM backoff that honours `retry-after`, optional short cache (M6) | Fewer wasted calls and failures | No |

## 6. Enhancement ideas

| Idea | Value | Effort |
|---|---|---|
| Load test in CI (the k6 script from this audit, 1–2 min against the CI Postgres) | Catches C1-type regressions | S |
| Per-request timing log line (route, ms, query count) | Ongoing visibility without a vendor | S |
| `/me` + `/tenant` + unread count in one bootstrap call on app start | Fewer requests on every page load | S |
| Run updates via SSE with a fallback poll | Live UI, less load | M |
| Read-model table for dashboard counters, updated by the Celery worker | Dashboard in O(1) queries | M |
| Saved semantic search with result caching per tenant | Faster knowledge answers, lower embedding cost | M |
| Super Admin "capacity" panel (pool in use, in-flight requests, queue depth) | Shows C1-style pressure before users notice | M |

---

## Appendix: raw artifacts

- **Scripts in this repo:** [`perf-audit/seed.sql`](perf-audit/seed.sql),
  [`perf-audit/load.js`](perf-audit/load.js),
  [`perf-audit/admission_experiment.py`](perf-audit/admission_experiment.py) and
  [`perf-audit/README.md`](perf-audit/README.md).
- **Raw outputs (not committed):** k6 JSON summaries for runs A–D, the per-request SQL profile
  (`sqlprof-smoke.jsonl`), the Lighthouse JSON for both pages, and the pytest log. These are in
  the agent's temporary scratchpad and can be regenerated with the scripts above.
