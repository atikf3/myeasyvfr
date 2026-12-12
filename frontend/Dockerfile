# syntax=docker/dockerfile:1
#
# myEasyVFR web frontend: Next.js static export served by nginx (unprivileged).
#
#   docker build -t myeasyvfr-web --build-arg NEXT_PUBLIC_API_BASE=https://api.example.ch frontend
#   docker run -p 3000:3000 myeasyvfr-web
#
# The browser calls the API directly, so the API's *public* URL is baked into
# the bundle at build time (NEXT_PUBLIC_API_BASE). Rebuild to change it, and
# list this site's origin in the API's CORS_ORIGINS.

FROM node:26-bookworm-slim AS deps
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci --no-audit --no-fund --ignore-scripts

FROM node:26-bookworm-slim AS build
WORKDIR /app
COPY --from=deps /app/node_modules ./node_modules
COPY . .
ARG NEXT_PUBLIC_API_BASE=http://localhost:8000
ARG NEXT_PUBLIC_SENTRY_DSN=""
ENV NEXT_PUBLIC_API_BASE=$NEXT_PUBLIC_API_BASE \
    NEXT_PUBLIC_SENTRY_DSN=$NEXT_PUBLIC_SENTRY_DSN \
    NEXT_TELEMETRY_DISABLED=1
RUN npm run build

FROM nginxinc/nginx-unprivileged:alpine-slim AS runtime
# Runs as the image's non-root "nginx" user; port 3000 is unprivileged.
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /app/out /usr/share/nginx/html
EXPOSE 3000
HEALTHCHECK --interval=30s --timeout=5s --start-period=5s --retries=3 \
  CMD ["wget", "-q", "-O", "/dev/null", "http://127.0.0.1:3000/"]
