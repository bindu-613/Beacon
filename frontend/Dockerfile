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
# The unprivileged variant runs as uid 101 and listens on ${PORT}: no root
# process in the container, and no privileged port to bind.
FROM nginxinc/nginx-unprivileged:1.27-alpine AS serve

COPY --from=build /app/dist /usr/share/nginx/html
# The nginx image runs envsubst over /etc/nginx/templates at container start.
COPY nginx/default.conf.template /etc/nginx/templates/default.conf.template

# Render sets PORT (default 10000); local Docker Compose leaves it at 8080.
ENV PORT=8080 \
    BACKEND_URL=http://api:8000 \
    BACKEND_HOST=api
# Only substitute the variables we intend to; nginx's own $host/$uri stay put.
ENV NGINX_ENVSUBST_FILTER='BACKEND_URL|BACKEND_HOST|PORT'

EXPOSE 8080

HEALTHCHECK --interval=10s --timeout=5s --start-period=5s --retries=6 \
    CMD wget -q --spider "http://127.0.0.1:${PORT:-8080}/" || exit 1
