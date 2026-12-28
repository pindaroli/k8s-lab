# Minimal hardened Dockerfile for Homelab Executor (Multi-Profile, 1 profile = 1 container)
ARG PYTHON_BASE_IMAGE=python:3.12-slim
FROM ${PYTHON_BASE_IMAGE}

ARG APP_VERSION=2.0.0

ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    APP_VERSION=${APP_VERSION} \
    EXECUTOR_PROFILE=ro \
    EXECUTOR_TOKEN_FILE=/home/executor-ro/.executor_token

# 1. Install minimal system utilities required for runtime & read-only sensors
RUN apt-get update && apt-get install -y --no-install-recommends \
    tini \
    gosu \
    openssh-client \
    curl \
    dnsutils \
    iputils-ping \
    ca-certificates \
    && rm -rf /var/lib/apt/lists/*

# 2. Create dedicated non-root runtime user (UID 1001, no login shell)
RUN groupadd -g 1001 executor-ro && \
    useradd -u 1001 -g 1001 -m -s /usr/sbin/nologin executor-ro

# 3. Hardened SSH client configuration for profile runtime
COPY docker/homelab-executor/ssh_config_ro /etc/ssh/ssh_config_ro

# 4. Install Python dependencies (minimal FastAPI + FastMCP stack)
COPY docker/homelab-executor/requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -r /tmp/requirements.txt && rm -f /tmp/requirements.txt

# 5. Immutable Application Snapshot (no secrets-sops/, no ansible/)
WORKDIR /app

COPY --chown=root:root scripts/ /app/scripts/
COPY --chown=root:root rete.json /app/rete.json
COPY --chown=root:root storage.json /app/storage.json
COPY --chown=root:root schemas/ /app/schemas/
COPY --chown=root:root docker/homelab-executor/server/ /app/server/
COPY --chown=root:root docker/homelab-executor/entrypoint.sh /app/entrypoint.sh

# Harden filesystem permissions (world-readable, non-writable by group/others)
RUN chmod -R a+rX,go-w /app && \
    chmod 0755 /app/entrypoint.sh

# Expose HTTP/MCP port only (no SSH daemon)
EXPOSE 8000

# Supervision entrypoint via tini
ENTRYPOINT ["/usr/bin/tini", "--", "/app/entrypoint.sh"]
