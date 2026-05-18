# Deployment Guide

This guide walks through launching Mike as a real website. Mike is two
processes (a Next.js frontend and an Express backend) plus three external
services (Supabase, an S3‑compatible object store, and at least one LLM
provider). You can deploy the frontend and backend to almost any modern host;
this guide covers the most common combinations.

If you just want the shortest path: **Cloudflare Workers for the frontend +
Fly.io (or any Docker host) for the backend.** That combination is what the
configuration files in this repo are tuned for.

---

## Contents

1. [Architecture](#architecture)
2. [Prerequisites](#prerequisites)
3. [External services](#external-services)
4. [Environment variables](#environment-variables)
5. [Frontend deployment](#frontend-deployment)
   - [Cloudflare Workers (recommended)](#frontend-cloudflare-workers-recommended)
   - [Vercel](#frontend-vercel)
   - [Docker / self-hosted](#frontend-docker--self-hosted)
6. [Backend deployment](#backend-deployment)
   - [Fly.io](#backend-flyio)
   - [Render](#backend-render)
   - [Railway](#backend-railway)
   - [Docker / self-hosted](#backend-docker--self-hosted)
7. [Wiring frontend and backend together](#wiring-frontend-and-backend-together)
8. [Custom domain and HTTPS](#custom-domain-and-https)
9. [Post-launch checks](#post-launch-checks)
10. [Troubleshooting](#troubleshooting)

---

## Architecture

```
                 ┌─────────────────────────┐
   Browser  ───▶ │  Frontend (Next.js)     │ ──▶ Supabase Auth
                 │  Cloudflare / Vercel /  │ ──▶ Backend API
                 │  Docker                 │
                 └─────────────────────────┘
                              │
                              ▼
                 ┌─────────────────────────┐
                 │  Backend (Express)      │ ──▶ Supabase Postgres
                 │  Fly / Render / Railway │ ──▶ R2 / S3-compatible store
                 │  / Docker               │ ──▶ Anthropic / Gemini / OpenAI
                 └─────────────────────────┘
```

- The frontend talks to Supabase directly for auth, and to the backend for
  everything else.
- The backend talks to Supabase Postgres (service role key), the object
  store (R2/MinIO/S3), and the model providers.
- LibreOffice runs inside the backend process for DOC/DOCX → PDF
  conversion. The provided `backend/Dockerfile` includes it.

## Prerequisites

- A GitHub account with this repo (or a fork) pushed up.
- Node.js 20+ locally if you want to build or run things by hand.
- Accounts for:
  - **Supabase** (auth + Postgres). Free tier is fine to start.
  - An **S3-compatible object store**. Cloudflare R2 is the default; MinIO,
    Backblaze B2 with the S3 API, or AWS S3 also work.
  - At least one **LLM provider** key: Anthropic, Google Gemini, or OpenAI.
  - Optionally **Resend** for outbound email.
  - The hosting provider(s) you pick below.

## External services

### 1. Supabase

1. Create a new Supabase project. Pick a region close to where the backend
   will run.
2. In the SQL editor, paste and run the full contents of
   `backend/schema.sql`. This creates every table, function, and policy
   Mike needs.
3. From **Project Settings → API**, grab:
   - the project URL (`SUPABASE_URL` and `NEXT_PUBLIC_SUPABASE_URL`)
   - the **anon / publishable** key (`NEXT_PUBLIC_SUPABASE_PUBLISHABLE_DEFAULT_KEY`)
   - the **service role** key (`SUPABASE_SECRET_KEY`) — **server-side only**,
     never expose this to the browser
4. In **Authentication → URL Configuration**, set:
   - Site URL → your frontend URL, e.g. `https://app.example.com`
   - Additional Redirect URLs → include any preview domains you use
5. In **Authentication → Providers → Email**, decide whether to require
   email confirmation. If you do, configure custom SMTP under
   **Project Settings → Auth → SMTP**; the built-in mailer is heavily rate
   limited.

### 2. Object storage (Cloudflare R2 shown)

1. In the Cloudflare dashboard, create an R2 bucket named `mike` (or
   whatever you like — set `R2_BUCKET_NAME` to match).
2. Under **R2 → Manage R2 API Tokens**, create a token with **Object
   Read & Write** for that bucket. Record:
   - the S3 endpoint URL → `R2_ENDPOINT_URL`
     (e.g. `https://<account-id>.r2.cloudflarestorage.com`)
   - the Access Key ID → `R2_ACCESS_KEY_ID`
   - the Secret Access Key → `R2_SECRET_ACCESS_KEY`
3. CORS: presigned URLs are server-generated, but if you ever fetch
   directly from R2 in the browser add a CORS rule allowing your frontend
   origin.

### 3. Model providers

Create accounts and grab API keys for whichever providers you want
available to every user:

- Anthropic → `ANTHROPIC_API_KEY`
- Google Gemini → `GEMINI_API_KEY`
- OpenAI → `OPENAI_API_KEY`

Any provider key omitted from the backend env can still be set per-user
inside the app under **Account → Models & API Keys**.

### 4. Resend (optional)

Used only for outbound email features. Create an API key → `RESEND_API_KEY`.

## Environment variables

Authoritative examples live in `backend/.env.example` and
`frontend/.env.local.example`. Summary:

### Backend (`backend/.env`)

| Variable                          | Required | Notes                                                                                         |
| --------------------------------- | -------- | --------------------------------------------------------------------------------------------- |
| `PORT`                            | no       | Defaults to `3001`. Most hosts set this for you.                                              |
| `NODE_ENV`                        | yes      | Set to `production`.                                                                          |
| `FRONTEND_URL`                    | yes      | Exact origin of the deployed frontend, e.g. `https://app.example.com`. Used for CORS.         |
| `DOWNLOAD_SIGNING_SECRET`         | yes      | 32-byte hex. Generate with `openssl rand -hex 32`. Rotating it invalidates outstanding links. |
| `SUPABASE_URL`                    | yes      | From Supabase.                                                                                |
| `SUPABASE_SECRET_KEY`             | yes      | Supabase **service role** key. Server-side only.                                              |
| `R2_ENDPOINT_URL`                 | yes      | S3 endpoint URL.                                                                              |
| `R2_ACCESS_KEY_ID`                | yes      |                                                                                               |
| `R2_SECRET_ACCESS_KEY`            | yes      |                                                                                               |
| `R2_BUCKET_NAME`                  | yes      | Defaults to `mike` if omitted, but set it explicitly.                                         |
| `ANTHROPIC_API_KEY`               | at least one of the LLM keys |                                                                          |
| `GEMINI_API_KEY`                  | "        |                                                                                               |
| `OPENAI_API_KEY`                  | "        |                                                                                               |
| `USER_API_KEYS_ENCRYPTION_SECRET` | yes      | Long random string. Encrypts per-user provider keys at rest.                                  |
| `RESEND_API_KEY`                  | no       | Required only if you use email features.                                                      |
| `TRUST_PROXY_HOPS`                | no       | Number of proxies in front of the backend (Fly/Render usually 1).                             |
| `RATE_LIMIT_*`                    | no       | Override the defaults in `backend/src/index.ts` if needed.                                    |

### Frontend (`frontend/.env.local`)

| Variable                                       | Required        | Notes                                                                                |
| ---------------------------------------------- | --------------- | ------------------------------------------------------------------------------------ |
| `NEXT_PUBLIC_SUPABASE_URL`                     | yes             | Public — exposed to the browser.                                                     |
| `NEXT_PUBLIC_SUPABASE_PUBLISHABLE_DEFAULT_KEY` | yes             | Supabase **anon** key. Public.                                                       |
| `NEXT_PUBLIC_API_BASE_URL`                     | yes             | Public URL of the deployed backend, e.g. `https://api.example.com`. Used by browser. |
| `SUPABASE_SECRET_KEY`                          | no (optional)   | Only used for some server-side helpers. Set if those features are enabled.           |
| `R2_*`                                         | no (optional)   | Only required if you let the frontend talk directly to R2 for certain operations.    |

Any value prefixed with `NEXT_PUBLIC_` is baked into the build. **If you
change one, rebuild the frontend.**

## Frontend deployment

### Frontend: Cloudflare Workers (recommended)

The frontend already includes `open-next.config.ts` and
`wrangler.jsonc`, and `npm run deploy` does the right thing.

```bash
cd frontend
npm install
# Authenticate once:
npx wrangler login

# Add the secrets your build needs. Public values are baked at build
# time, so export them in your shell before running `npm run deploy`:
export NEXT_PUBLIC_SUPABASE_URL="https://<project>.supabase.co"
export NEXT_PUBLIC_SUPABASE_PUBLISHABLE_DEFAULT_KEY="<anon-key>"
export NEXT_PUBLIC_API_BASE_URL="https://api.example.com"

# Add any server-side secrets used inside route handlers (optional):
npx wrangler secret put SUPABASE_SECRET_KEY
# ...repeat for R2_* and any others you need server-side.

npm run deploy
```

The first deploy creates a `*.workers.dev` subdomain. Map a custom
domain from the Cloudflare dashboard → **Workers & Pages → mike →
Custom Domains**.

### Frontend: Vercel

1. Import the repo into Vercel and point the **Root Directory** at
   `frontend/`.
2. Build command: `npm run build`. Output: detected automatically.
3. Add the `NEXT_PUBLIC_*` env vars under **Project Settings →
   Environment Variables** for the **Production** environment.
4. Deploy.

The OpenNext Cloudflare config is unused on Vercel; it's there only for
the Cloudflare path.

### Frontend: Docker / self-hosted

A production-ready `frontend/Dockerfile` is provided that builds the
Next.js app in standalone mode.

```bash
docker build ./frontend \
  --build-arg NEXT_PUBLIC_SUPABASE_URL=https://<project>.supabase.co \
  --build-arg NEXT_PUBLIC_SUPABASE_PUBLISHABLE_DEFAULT_KEY=<anon-key> \
  --build-arg NEXT_PUBLIC_API_BASE_URL=https://api.example.com \
  -t mike-frontend

docker run --rm -p 3000:3000 --env-file frontend/.env.local mike-frontend
```

Or use the top-level `docker-compose.yml`:

```bash
docker compose up --build
```

## Backend deployment

The backend needs LibreOffice for DOC/DOCX → PDF conversion. All three
options below handle that.

### Backend: Fly.io

Fly.io is a strong default — it runs the provided `Dockerfile` directly.

```bash
cd backend
fly launch --no-deploy --copy-config --name mike-api
# Accept the suggestions; pick a region close to your Supabase project.

# Set secrets (do NOT commit them):
fly secrets set \
  NODE_ENV=production \
  FRONTEND_URL=https://app.example.com \
  SUPABASE_URL=https://<project>.supabase.co \
  SUPABASE_SECRET_KEY=<service-role-key> \
  DOWNLOAD_SIGNING_SECRET=$(openssl rand -hex 32) \
  USER_API_KEYS_ENCRYPTION_SECRET=$(openssl rand -hex 32) \
  R2_ENDPOINT_URL=https://<account>.r2.cloudflarestorage.com \
  R2_ACCESS_KEY_ID=<id> \
  R2_SECRET_ACCESS_KEY=<secret> \
  R2_BUCKET_NAME=mike \
  ANTHROPIC_API_KEY=<key> \
  GEMINI_API_KEY=<key> \
  OPENAI_API_KEY=<key>

fly deploy
```

Make sure the generated `fly.toml` has `internal_port = 3001` and an
HTTP service exposing port `443` → `3001`.

### Backend: Render

Render auto-detects the `backend/nixpacks.toml` and installs LibreOffice
during the build.

1. **New → Web Service** in the Render dashboard.
2. Connect this repo, set **Root Directory** to `backend`.
3. Build command: `npm install && npm run build`.
4. Start command: `npm start`.
5. Health check path: `/health`.
6. Add every backend env var from the table above under **Environment**.

If you'd rather use the Dockerfile, switch the runtime to **Docker** and
point Render at `backend/Dockerfile`.

### Backend: Railway

Railway also speaks Nixpacks and will pick up `backend/nixpacks.toml`.

1. **New Project → Deploy from GitHub repo**, choose this repo.
2. Set the service root to `backend`.
3. Add every backend env var.
4. Railway sets `PORT` automatically — the app already reads it.

### Backend: Docker / self-hosted

`backend/Dockerfile` is multi-stage, includes LibreOffice and fonts,
runs as a non-root user, and exposes `/health` for health checks.

```bash
docker build -t mike-backend ./backend
docker run --rm -p 3001:3001 --env-file backend/.env mike-backend
```

For a one-command full stack, use the root `docker-compose.yml`. Put a
reverse proxy (Caddy, Traefik, nginx) in front to terminate TLS.

## Wiring frontend and backend together

The two apps only need to agree on a handful of things:

1. **Backend `FRONTEND_URL`** must match the frontend's deployed origin
   **exactly** (scheme + host + port, no trailing slash). CORS will
   silently reject mismatches.
2. **Frontend `NEXT_PUBLIC_API_BASE_URL`** must point at the backend's
   public origin (e.g. `https://api.example.com`) — no trailing slash.
3. **Supabase Site URL** under **Authentication → URL Configuration**
   must match the frontend origin so magic links and email confirmations
   land on the right place.
4. If you later move the frontend to a new domain, update all three
   values and redeploy.

## Custom domain and HTTPS

A typical setup:

- `app.example.com` → frontend (Cloudflare/Vercel/Docker host).
- `api.example.com` → backend (Fly/Render/Railway/Docker host).

Each provider has a one-click custom domain flow that issues a free
Let's Encrypt or Cloudflare-managed certificate. If you self-host, the
simplest path is Caddy as a reverse proxy in front of `docker compose`:

```caddyfile
app.example.com {
    reverse_proxy frontend:3000
}
api.example.com {
    reverse_proxy backend:3001
}
```

## Post-launch checks

After both services are deployed:

1. `curl https://api.example.com/health` → `{"ok":true}`.
2. Open `https://app.example.com`, sign up, confirm email if required.
3. Create a project, upload a small PDF, run a chat. Watch backend logs
   for any 4xx/5xx.
4. Upload a DOCX. If conversion fails, LibreOffice is not on the path
   (only matters for self-hosted/non-Docker installs).
5. In the Supabase dashboard → **Authentication → Users**, confirm the
   test user appears.
6. In R2 → your bucket, confirm uploads landed under
   `user-files/<userId>/...` and (for DOCX) `converted-pdfs/...`.

## Troubleshooting

**CORS errors in the browser console.** `FRONTEND_URL` on the backend
must match the page's origin exactly. Check protocol, host, port,
and the absence of trailing slashes.

**`/health` returns 200 but every other route returns 401.** Supabase
keys are wrong or swapped. The backend must hold the **service role**
key (`SUPABASE_SECRET_KEY`); the frontend must hold the **anon** key.

**Sign-up emails never arrive.** Mike does not send confirmation emails
itself — Supabase does. Configure custom SMTP in Supabase, or disable
email confirmation while testing.

**DOCX uploads fail with "Could not find soffice binary".**
LibreOffice isn't installed in the runtime image. Use the provided
`backend/Dockerfile`, or on Nixpacks make sure `backend/nixpacks.toml`
is being picked up (it lists `libreoffice` as a setup package).

**Rate limit responses (HTTP 429) during normal use.** Raise the
limits via the `RATE_LIMIT_*` env vars; defaults assume a single user
per IP.

**"Missing required environment variable" at startup.**
`DOWNLOAD_SIGNING_SECRET` and `USER_API_KEYS_ENCRYPTION_SECRET` are
strictly required. Generate with `openssl rand -hex 32` for each and
keep them stable — rotating invalidates signed download links and
encrypted user keys respectively.

**Cloudflare deploy succeeds but the site 500s on first request.**
You probably forgot to set the server-side secrets via
`wrangler secret put`. The `NEXT_PUBLIC_*` build args alone aren't
enough if any server route needs `SUPABASE_SECRET_KEY` / R2 keys.

---

For day-to-day local dev, see the top-level [`README.md`](./README.md).
For contribution guidelines see [`CONTRIBUTING.md`](./CONTRIBUTING.md).
