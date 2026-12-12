FROM python:3.12-slim

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

RUN pip install --no-cache-dir uv && \
    useradd -u 1000 -m -s /bin/bash appuser && \
    chown -R appuser:appuser /app

COPY --chown=appuser:appuser pyproject.toml /app/
COPY --chown=appuser:appuser src/ /app/src/

RUN uv sync --no-dev

USER appuser

EXPOSE 8113

CMD ["uv", "run", "--no-sync", "uvicorn", "tuya_mcp.app:create_app", "--factory", "--host", "0.0.0.0", "--port", "8113"]
