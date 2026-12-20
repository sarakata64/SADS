# SADS: API, dashboard and scheduler in one image.
#
#   docker build -f docker/Dockerfile -t sads .
#   docker compose -f docker/compose.yaml up -d
#
# Runtime data lives in the /data volume (SADS_HOME). The image holds no secret and no
# token: the API token is created in /data on first start. Repositories SADS works on
# must be mounted into the container. Agents reach models over HTTP (openai_compat,
# anthropic, gemini); CLI runtimes such as Claude Code are not installed in the image.

# --- dashboard build ----------------------------------------------------------------
FROM node:22-slim AS dashboard
WORKDIR /build
COPY dashboard/package.json dashboard/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY dashboard/ ./
RUN npm run build

# --- runtime ------------------------------------------------------------------------
FROM python:3.12-slim
COPY --from=ghcr.io/astral-sh/uv:0.13 /uv /usr/local/bin/uv

RUN apt-get update \
    && apt-get install -y --no-install-recommends git \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home --uid 10001 sads \
    && mkdir -p /data /app \
    && chown sads:sads /data /app

USER sads
WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    PATH="/app/.venv/bin:${PATH}" \
    SADS_HOME=/data \
    SADS_API_HOST=0.0.0.0 \
    PYTHONUNBUFFERED=1

COPY --chown=sads:sads pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-dev --no-install-project
COPY --chown=sads:sads sads/ sads/
COPY --chown=sads:sads agents/ agents/
COPY --chown=sads:sads skills/ skills/
COPY --chown=sads:sads templates/ templates/
COPY --chown=sads:sads knowledge/ knowledge/
COPY --chown=sads:sads configs/ configs/
RUN uv sync --frozen --no-dev
COPY --from=dashboard --chown=sads:sads /build/dist/ dashboard/dist/

VOLUME ["/data"]
EXPOSE 8765
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD ["python", "-c", "import urllib.request as u; from sads.core.settings import Settings; from sads.security.tokens import load_or_create_api_token as t; s = Settings(); u.urlopen(u.Request(f'http://127.0.0.1:{s.api_port}/api/v1/health', headers={'Authorization': 'Bearer ' + t(s)}), timeout=4)"]

ENTRYPOINT ["sads"]
CMD ["serve", "--allow-remote"]
