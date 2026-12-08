# OpsMind — Production Deployment Runbook (Docker Compose + Caddy HTTPS)

This guide deploys OpsMind on a single Linux VPS (Ubuntu 24.04, 2 vCPU / 4 GB RAM recommended) using `docker-compose.yml` + `docker-compose.prod.yml` with automatic Let's Encrypt HTTPS via Caddy.

---

## 1. Prerequisites

- A Linux VPS (DigitalOcean, Hetzner, AWS EC2, or Hostinger) with Ubuntu 24.04
- A domain name (e.g., `app.yourdomain.com`) with an **A record** pointing to your VPS public IPv4 address
- Your existing **Supabase** project (PostgreSQL + pgvector + Storage bucket `knowledge-docs`)

---

## 2. Server Setup (One-Time)

SSH into your VPS and install Docker + enable the firewall:

```bash
sudo apt update && sudo apt upgrade -y
curl -fsSL https://get.docker.com | sh
sudo usermod -aG docker $USER
newgrp docker

# Allow SSH, HTTP (for Let's Encrypt), and HTTPS only
sudo ufw allow 22/tcp
sudo ufw allow 80/tcp
sudo ufw allow 443/tcp
sudo ufw allow 443/udp
sudo ufw --force enable
```

Clone your repository:

```bash
git clone <YOUR_GIT_REPO_URL> opsmind
cd opsmind
```

---

## 3. Generate Production Secrets

Run this one-liner on the server (or locally) to generate strong secrets:

```bash
python3 - <<'EOF'
import base64, os, secrets
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives import serialization

rsa_key = rsa.generate_private_key(65537, 2048).private_bytes(
    serialization.Encoding.PEM,
    serialization.PrivateFormat.PKCS8,
    serialization.NoEncryption(),
).decode().replace("\n", "\\n")

print("REDIS_PASSWORD=" + secrets.token_urlsafe(32))
print("SUPERADMIN_JWT_SECRET=" + secrets.token_urlsafe(48))
print("OAUTH_STATE_SECRET=" + secrets.token_hex(32))
print('CONNECTOR_ENCRYPTION_KEYS={"k1": "' + base64.b64encode(os.urandom(32)).decode() + '"}')
print(f'AUTH_PAYLOAD_RSA_PRIVATE_KEY="{rsa_key}"')
EOF
```

*(If `cryptography` isn't installed on the host Python, run `openssl genpkey -algorithm RSA -pkeyopt rsa_keygen_bits:2048` and replace newlines with `\n`.)*

---

## 4. Configure `.env` Files

1. **Root `.env`** (used by `docker-compose.prod.yml` for Caddy & Redis):
   ```env
   APP_DOMAIN=app.yourdomain.com
   REDIS_PASSWORD=<generated-redis-password>
   ```

2. **`backend/.env`** (copy from `.env.production.example` and fill in real values):
   ```bash
   cp .env.production.example backend/.env
   nano backend/.env
   ```
   Verify these mandatory production settings:
   - `ENVIRONMENT=production`
   - `AUTH_COOKIE_SECURE=true`
   - `FRONTEND_URL=https://app.yourdomain.com`
   - `OAUTH_REDIRECT_BASE_URL=https://app.yourdomain.com`
   - `SUPABASE_PASSWORD_RESET_REDIRECT_URL=https://app.yourdomain.com/reset-password`
   - `DATABASE_URL`, `APP_DATABASE_URL`, `SUPABASE_*`, `GEMINI_API_KEY`, `GROQ_API_KEY`
   - `AUTH_PAYLOAD_RSA_PRIVATE_KEY`, `CONNECTOR_ENCRYPTION_KEYS`, `OAUTH_STATE_SECRET`, `SUPERADMIN_JWT_SECRET`
   - `STRIPE_SECRET_KEY=sk_test_...`, `STRIPE_WEBHOOK_SECRET=whsec_...`

Lock down file permissions:

```bash
chmod 600 .env backend/.env
```

---

## 5. Build & Launch

```bash
docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d --build
```

This automatically:
1. Starts Redis (with `AUTH` required, internal-only).
2. Runs `alembic upgrade head` via the `migrate` service.
3. Starts `backend` (FastAPI), `worker` (Celery), `beat` (Celery Beat), `frontend` (Nginx SPA + API proxy), and `caddy` (automatic Let's Encrypt HTTPS).

Check container status:

```bash
docker compose -f docker-compose.yml -f docker-compose.prod.yml ps
```

---

## 6. Provision Super Admin (First Deploy Only)

```bash
docker compose -f docker-compose.yml -f docker-compose.prod.yml exec backend \
  python scripts/provision_superadmin.py
```

Then open **`https://app.yourdomain.com/platform/login`**, sign in with `SUPERADMIN_EMAIL` / `SUPERADMIN_PASSWORD`, and complete the **mandatory TOTP MFA setup** (save your recovery codes offline).

---

## 7. Update External Service URLs

1. **Supabase Auth → URL Configuration:**
   - Site URL: `https://app.yourdomain.com`
   - Redirect URLs: `https://app.yourdomain.com/reset-password`
2. **OAuth Providers (Google, Slack, HubSpot, Zoho):**
   - Update callback URLs to `https://app.yourdomain.com/connections/oauth/<provider>/callback`
3. **Stripe Dashboard (Test Mode) → Webhooks:**
   - Endpoint URL: `https://app.yourdomain.com/api/v1/billing/webhook`
   - Events: `checkout.session.completed`, `customer.subscription.created`, `customer.subscription.updated`, `customer.subscription.deleted`, `invoice.payment_succeeded`, `invoice.payment_failed`, `customer.deleted`
   - Copy the signing secret (`whsec_...`) into `backend/.env` as `STRIPE_WEBHOOK_SECRET`, then restart `backend`.

---

## 8. Post-Deploy Verification

```bash
curl -fsS https://app.yourdomain.com/health
# Expected: {"status":"ok","app":"OpsMind"}
```

- Log in as a normal user at `https://app.yourdomain.com/login` and verify cookies are `HttpOnly; Secure; SameSite=Lax`.
- Log in as Super Admin at `https://app.yourdomain.com/platform/login` → open **System health** and confirm **API server, Database, File storage, Redis, Background workers, Task queue, and Scheduler** are all **Healthy**.

---

## 9. Updating / Redeploying Later

```bash
git pull origin main
docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d --build
```
