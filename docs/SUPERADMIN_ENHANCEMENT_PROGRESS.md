# OpsMind Super Admin Enhancement Progress

**Branch:** `feature/superadmin-platform`  
**Base Commit:** `e86ed7d`  
**Current Alembic Head:** `n8c9d0e1f2a4` (live Supabase DB is at `m7b8c9d0e1f3` — operator must run `alembic upgrade head` after committing E1c)

---

## Latest Verified Baselines (Post-E1c)

| Check | Start (`e86ed7d`) | Post-E1c |
|---|---|---|
| Backend Pytest (`opsmind_app`, `anon`, `authenticated`) | `725 passed, 0 failed, 0 skipped, 0 xfailed` | **`749 passed`** (`+24`, includes 9 review-fix tests) |
| Backend Ruff (`uv run ruff check .`) | `All checks passed!` | **`All checks passed!`** |
| Alembic Head & Check | `m7b8c9d0e1f3`, clean | **`n8c9d0e1f2a4` (single head), `No new upgrade operations detected.`** |
| Frontend Lint (`npm run lint`) | `0 errors, 1 pre-existing warning` | **`0 errors, 1 pre-existing warning`** (`src/pages/SettingsPage.tsx:173`) |
| Frontend Vitest (`npx vitest run`) | `14 files, 163 passed` | **`14 files, 166 passed`** (`+3`) |
| Frontend Production Build (`tsc -b && vite build`) | `0 errors` | **`0 errors`** |

---

## Phase Status

| Phase | Scope | Status | Migration Head |
|---|---|---|---|
| **E1c** | Sessions list + refresh-token rotation + replay detection | **Completed (awaiting commit & E2 approval)** | `n8c9d0e1f2a4` |
| **E2** | Emergency controls (cancel run, pause/resume, force poll, AI provider switch) + storage cleanup outbox | Pending (design brief first) | — |
| **E3** | Platform alerts + deeper monitoring (stuck runs, queue depth, Beat heartbeat, cap utilization) | Pending (design brief first) | — |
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
1. Commit E1c changes using the PowerShell commands in the E1c final report (verified: no `.env` or secret files included).
2. Apply migration `n8c9d0e1f2a4` to the live Supabase DB (`cd backend; uv run alembic upgrade head`).
3. Decide on the Redis-down trade-off above and reply `approved: E2` (or request the E2 design brief) when ready.
