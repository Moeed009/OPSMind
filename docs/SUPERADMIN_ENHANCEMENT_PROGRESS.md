# OpsMind Super Admin Enhancement Progress

**Branch:** `feature/superadmin-platform`  
**Base Commit:** `e86ed7d`  
**Current Alembic Head:** `q1f2a3b4c5d7` (operator must run `alembic upgrade head` on the live DB for E3a; operator reported `p0e1f2a3b4c6` applied)

---

## Latest Verified Baselines (Post-E3a)

| Check | Post-E1c (`9b3fbaa`) | Post-E3a |
|---|---|---|
| Backend Pytest (`opsmind_app`, `anon`, `authenticated`) | `749 passed` | **`927 passed`** (`+178`: E2a 73, E2b 59, E3a 46) |
| Backend Ruff (`uv run ruff check .`) | `All checks passed!` | **`All checks passed!`** |
| Alembic Head & Check | `n8c9d0e1f2a4`, clean | **`q1f2a3b4c5d7` (single head), `No new upgrade operations detected.`** |
| Frontend Lint (`npm run lint`) | `0 errors, 1 pre-existing warning` | **`0 errors, 1 pre-existing warning`** (`src/pages/SettingsPage.tsx:173`) |
| Frontend Vitest (`npx vitest run`) | `14 files, 166 passed` | **`16 files, 183 passed`** (`+17`) |
| Frontend Production Build (`tsc -b && vite build`) | `0 errors` | **`0 errors`** |

---

## Phase Status

| Phase | Scope | Status | Migration Head |
|---|---|---|---|
| **E1c** | Sessions list + refresh-token rotation + replay detection | **Completed (`9b3fbaa`)** | `n8c9d0e1f2a4` |
| **E2a** | Run cancel, workflow pause/resume, force poll, Operations page | **Completed (awaiting commit)** | `o9d0e1f2a3b5` |
| **E2b** | AI provider switch + storage cleanup outbox | **Completed (awaiting live migration & commit)** | `p0e1f2a3b4c6` |
| **E3a** | Heartbeat, queue depth, platform alerts engine, Alerts page | **Completed (awaiting live migration & commit)** | `q1f2a3b4c5d7` |
| **E3b** | Alert emails, one-time requeue of stuck queued runs, AI cap utilization | Approved, not started | — |
| **E4** | Plans, limits & Stripe Billing (TEST MODE ONLY) | Pending (design brief first) | — |
| **E5** | Platform settings + tenant announcements | Pending (design brief first) | — |
| **E6** | Metadata-only CSV exports + growth analytics | Pending (design brief first) | — |
| **E7** | Final verification, security review, real-browser run, production checklist | Pending | — |

---

## Key Decisions Made
- Super Admin API lives under `/superadmin/*` (hidden from OpenAPI), UI under `/platform/*`.
- Platform remains strictly metadata-only; company business content and secrets are never exposed.
- Stripe connector is removed; Stripe billing (`subscriptions`, `stripe_webhook_events`, `/billing/webhook`) will be extended in E4 (test mode only).
- `platform_admin_sessions` (owner-only grants) stores only SHA-256 hashes of `jti` (never raw tokens/jti); `sid` and `jti` are embedded in access and refresh JWTs and validated on every `/superadmin/*` request.
- Refresh-token rotation uses `SELECT ... FOR UPDATE` with a 5-second grace window for legitimate parallel refreshes (returns retryable `409 Conflict` + `Retry-After: 1` without revoking or issuing a second pair); replay outside the grace window revokes the whole session, clears cookies, returns `401`, and logs `superadmin.refresh_reuse_detected`.
- `totp.py` loads `CONNECTOR_ENCRYPTION_KEYS` / `CONNECTOR_ENCRYPTION_CURRENT_KEY_ID` via `get_settings()` (not raw `os.environ`).

## Open Decisions
- **Redis-down behavior on `/superadmin/auth/*` (decision requested after E1c):** Keep fail-closed `503` in production when Redis is unavailable vs. fall back to a strict in-process rate limiter (given MFA + Postgres-backed challenge counters).

## Manual Steps for Operator
1. Apply migration `q1f2a3b4c5d7` to the live Supabase DB (`cd backend; uv run alembic upgrade head`).
2. Commit E2 + E3a, then restart the Celery worker and Beat.
3. Decide on the Redis-down trade-off above.
