# Reproducing the performance audit

These files back the numbers in [`../performance-audit.md`](../performance-audit.md). Everything
runs against a **throwaway local Postgres container**. Never point any of this at the live
Supabase database.

| File | Purpose |
|---|---|
| `seed.sql` | Synthetic data: 40 companies, 70 users, 516 workflows, 10,356 runs, 2,000 notifications, 6,000 audit logs, 320 documents. Fixed ids for the main tenant (`22222222-…`) and its owner (`11111111-…`). |
| `load.js` | k6 scenario: 20 → 100 virtual users over 2 minutes, weighted mix of 17 read endpoints (workspace + Super Admin), 0.5–1.5 s think time. |
| `admission_experiment.py` | Audit-only ASGI wrapper that caps in-flight requests at 18. It was used to confirm finding C1 and is **not** a production fix. |

## Steps

1. Start the throwaway container and create a separate database, then migrate it to head with
   `DATABASE_URL` pointing at it.
2. Load `seed.sql` with `psql -f seed.sql`.
3. Start the backend from a folder that has **no** `.env` file, with env vars that point only at
   the throwaway database:
   - `DATABASE_URL` and `APP_DATABASE_URL`
   - a dummy `SUPABASE_URL`
   - freshly generated test values for `SUPABASE_JWT_SECRET`, `SUPERADMIN_JWT_SECRET`,
     `OAUTH_STATE_SECRET` and `CONNECTOR_ENCRYPTION_KEYS`
   - `AI_DEFAULT_PROVIDER=offline`, with empty LLM keys
   - `REDIS_URL` set to an unused Redis database number
4. Mint test tokens with the test secrets:
   - a tenant HS256 token for the owner, written to `token.txt`
   - a Super Admin access token via `encode_superadmin_access_token`, written to
     `sa_token.txt`. This needs a seeded `platform_admins` row and a `platform_admin_sessions`
     row.
5. Run the test:

   ```
   k6 run -e DEPT_ID=<id> -e WORKFLOW_ID=<id> load.js
   ```
