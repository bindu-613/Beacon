# syntax=docker/dockerfile:1

# --- build -----------------------------------------------------------------
# Pinned to a patch release so the built bundle is reproducible.
FROM oven/bun:1.4.2 AS build
WORKDIR /app

COPY package.json bun.lock ./
RUN bun install --frozen-lockfile

COPY . .
RUN bun run build

# --- serve -----------------------------------------------------------------
# The unprivileged variant runs as uid 101 and listens on 8080: no root process
# in the container, and no privileged port to bind.
FROM nginxinc/nginx-unprivileged:1.27-alpine AS serve

COPY --from=build /app/dist /usr/share/nginx/html
# The nginx image runs envsubst over /etc/nginx/templates at container start,
# so BACKEND_URL is the only thing that changes per environment.
COPY nginx/default.conf.template /etc/nginx/templates/default.conf.template

ENV BACKEND_URL=http://api:8000

EXPOSE 8080

HEALTHCHECK --interval=10s --timeout=5s --start-period=5s --retries=6 \
    CMD wget -q --spider http://127.0.0.1:8080/ || exit 1
