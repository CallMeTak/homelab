FROM python:3.12-slim@sha256:d348349087e79cfc52b4a3eda389c62ff9cee8f71f01cafb9e0f4e3e7eb70c14

COPY --from=ghcr.io/astral-sh/uv:0.14.0@sha256:63f073253f2826c7776cfd6072c08003422c4ada0ed87c7edc734ad2358f2c7f /uv /uvx /bin/

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_NO_CACHE=1 \
    PIXIESET_BROWSER_EXECUTABLE=/usr/bin/chromium

RUN apt-get update \
    && apt-get install -y --no-install-recommends chromium fonts-liberation ca-certificates \
    && rm -rf /var/lib/apt/lists/* \
    && mkdir -p /data \
    && chown 65534:65534 /data \
    && chmod 700 /data

WORKDIR /app

COPY pyproject.toml uv.lock README.md /app/
COPY pixieset_mcp /app/pixieset_mcp

RUN uv sync --frozen --no-dev --no-editable \
    && rm -f /bin/uv /bin/uvx

USER 65534:65534
EXPOSE 3000

CMD ["/app/.venv/bin/python", "-m", "pixieset_mcp.server"]
