# Upstream repository RayanZaki/mcp-google-contacts-server pinned to release tag v1.0.0
ARG UPSTREAM_REF=v1.0.0

FROM python:3.12-slim

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    HOME=/tmp

COPY upstream/requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt "mcp[cli]<2.0.0"

# Unprivileged non-root user (UID 1000)
RUN useradd -u 1000 -m -s /bin/bash appuser && \
    chown -R appuser:appuser /app

COPY --chown=appuser:appuser upstream/src /app/src
COPY --chown=appuser:appuser entrypoint.py /app/entrypoint.py

USER appuser

EXPOSE 8080

ENTRYPOINT ["python", "/app/entrypoint.py"]
