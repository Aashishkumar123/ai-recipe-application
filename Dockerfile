# syntax=docker/dockerfile:1.7
# Recipe Chef — production image (gunicorn + whitenoise). See docker-compose.yml for the full stack.

# ── Build: install locked dependencies into /app/.venv with uv ──────────────────
FROM python:3.13-slim AS build
COPY --from=ghcr.io/astral-sh/uv:0.13.1 /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/app/.venv
WORKDIR /app
# Dependencies first, so code changes don't reinstall them
COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-install-project

# ── Runtime ─────────────────────────────────────────────────────────────────────
FROM python:3.13-slim
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/app/.venv/bin:$PATH" \
    GUNICORN_BIND=0.0.0.0:8000 \
    FORWARDED_ALLOW_IPS=*

RUN groupadd --system recipechef && useradd --system --gid recipechef --home /app recipechef
WORKDIR /app
COPY --from=build /app/.venv /app/.venv
COPY --chown=recipechef:recipechef . .

# Static files are baked in (whitenoise serves them); media/ and logs/ become volumes, and a
# fresh media volume starts with the default avatar and the app user's ownership.
RUN SECRET_KEY=build-only DEBUG=True python manage.py collectstatic --noinput -v 0 \
    && mkdir -p media/avatars logs \
    && cp deploy/default-avatar.png media/avatars/default.png \
    && chown -R recipechef:recipechef media logs staticfiles_collected \
    && chmod +x docker/entrypoint.sh

USER recipechef
EXPOSE 8000
ENTRYPOINT ["docker/entrypoint.sh"]
CMD ["web"]
