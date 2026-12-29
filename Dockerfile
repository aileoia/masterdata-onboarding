FROM python:3.12-slim

COPY --from=ghcr.io/astral-sh/uv:0.13.13 /uv /usr/local/bin/uv
RUN useradd --system --no-create-home --uid 10001 onboarding \
  && install --directory --owner=onboarding /data
WORKDIR /app

COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project --no-cache

COPY masterdata-onboarding alembic.ini ./
COPY alembic/ alembic/
COPY masterdata/ masterdata/
COPY onboarding/ onboarding/
RUN .venv/bin/pybabel compile --directory onboarding/locale --domain messages

USER onboarding
ENV PATH="/app/.venv/bin:/app:${PATH}" PYTHONUNBUFFERED=1
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=10s --start-period=30s \
  CMD ["masterdata-onboarding", "health"]
ENTRYPOINT ["masterdata-onboarding"]
CMD ["serve"]
