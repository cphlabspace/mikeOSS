# syntax=docker/dockerfile:1.7
# Production image for the Mike backend (Express + Supabase + R2 + LLMs).
#
# Build:
#   docker build -t mike-backend ./backend
# Run:
#   docker run --rm -p 3001:3001 --env-file backend/.env mike-backend

# ---- builder ----------------------------------------------------------------
FROM node:20-bookworm-slim AS builder

WORKDIR /app

COPY package.json package-lock.json* ./
RUN --mount=type=cache,target=/root/.npm \
    npm ci

COPY tsconfig.json ./
COPY src ./src

RUN npm run build \
 && npm prune --omit=dev

# ---- runtime ----------------------------------------------------------------
FROM node:20-bookworm-slim AS runtime

ENV NODE_ENV=production \
    PORT=3001 \
    NPM_CONFIG_UPDATE_NOTIFIER=false

# LibreOffice + fonts so libreoffice-convert can convert DOC/DOCX -> PDF.
# fonts-liberation gives a Times/Arial fallback; fonts-dejavu covers a wide
# unicode range used in legal documents.
RUN apt-get update \
 && apt-get install -y --no-install-recommends \
        libreoffice-core \
        libreoffice-writer \
        libreoffice-common \
        fonts-liberation \
        fonts-dejavu \
        ca-certificates \
        tini \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY --from=builder /app/node_modules ./node_modules
COPY --from=builder /app/dist ./dist
COPY package.json ./

RUN useradd --system --uid 1001 --create-home --shell /bin/false mike \
 && chown -R mike:mike /app
USER mike

EXPOSE 3001

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD node -e "fetch('http://127.0.0.1:'+(process.env.PORT||3001)+'/health').then(r=>process.exit(r.ok?0:1)).catch(()=>process.exit(1))"

ENTRYPOINT ["/usr/bin/tini", "--"]
CMD ["node", "dist/index.js"]
