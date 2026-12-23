# Indice Federato — Kubernetes Homelab — Hub SSoT

> **Generato automaticamente** da `scripts/wiki/sync_federation.py` (stdlib-only).
> **Manifest**: [`federation.json`](../../federation.json) · **Wiki Hub**: [`wiki/home.md`](../home.md) · **Compose**: [`docker/mcp/docker-compose.yaml`](../../docker/mcp/docker-compose.yaml)

## Panoramica Hub

| Progetto | Tipo | Runtime | Origine | Immagine / Pin Hub |
| :--- | :--- | :--- | :--- | :--- |
| [`pindaroli-arr-helm`](#pindaroli-arr-helm) | `helm-chart` | `k8s namespace arr (release servarr)` | Repository proprio | — |
| [`arrstack-mcp`](#arrstack-mcp) | `mcp-server` | `mcp-host:8100/arrstack/mcp` | Fork upstream | `ghcr.io/pindaroli/arrstack-mcp:1.4.0` (pin `8f660cbc0234`) |
| [`meross-mcp`](#meross-mcp) | `mcp-server` | `mcp-host:8100/meross/mcp` | Repository proprio | `ghcr.io/pindaroli/meross-mcp:0.1.2` |
| [`truenas-master-mcp`](#truenas-master-mcp) | `mcp-server` | `mcp-host:8100/truenas/mcp` | Fork upstream | `ghcr.io/pindaroli/truenas-mcp:1.0.0-r1` |
| [`llmwiki-mcp`](#llmwiki-mcp) | `mcp-server` | `local uv (Antigravity mcp_config.json)` | Fork upstream | — |
| [`prefect-tasks`](#prefect-tasks) | `automation` | `k8s namespace prefect (prefect-internal.pindaroli.org)` | Repository proprio | — |
| [`kef-reverse-engineering`](#kef-reverse-engineering) | `hardware-re` | `local CLI / libreria (target 10.10.20.210)` | Locale (`local_only`) | — |

## Progetti Federati

<!-- BEGIN project:pindaroli-arr-helm -->
### `pindaroli-arr-helm` — Servarr Helm Charts & Custom Images {#pindaroli-arr-helm}

- **Tipo**: `helm-chart` · **Runtime**: `k8s namespace arr (release servarr)` · **Origine**: Repository proprio
- **Repository**: [https://github.com/pindaroli/pindaroli-arr-helm.git](https://github.com/pindaroli/pindaroli-arr-helm.git)
- **Versione sorgente** (`charts/servarr/Chart.yaml`): `1.10.2`
- **Documentazione**:
  - [`README.md`](../../../pindaroli-arr-helm/README.md)
  - [`GEMINI.md`](../../../pindaroli-arr-helm/GEMINI.md)
<!-- END project:pindaroli-arr-helm -->

<!-- BEGIN project:arrstack-mcp -->
### `arrstack-mcp` — Arrstack MCP Server (homelab branch) {#arrstack-mcp}

- **Tipo**: `mcp-server` · **Runtime**: `mcp-host:8100/arrstack/mcp` · **Origine**: Fork upstream
- **Repository**: [https://github.com/pindaroli/arrstack-mcp.git](https://github.com/pindaroli/arrstack-mcp.git)
- **Compose (`arrstack-mcp`)**: `ghcr.io/pindaroli/arrstack-mcp:1.4.0` (`version_check: git_ref`)
- **Pin Hub**: [`docker/mcp/in-house/arrstack-mcp/UPSTREAM_REF`](../../docker/mcp/in-house/arrstack-mcp/UPSTREAM_REF) (`8f660cbc0234`)
- **Documentazione**:
  - [`README.md`](../../../arrstack-mcp/README.md)
<!-- END project:arrstack-mcp -->

<!-- BEGIN project:meross-mcp -->
### `meross-mcp` — Meross Dual Gateway MCP {#meross-mcp}

- **Tipo**: `mcp-server` · **Runtime**: `mcp-host:8100/meross/mcp` · **Origine**: Repository proprio
- **Repository**: [https://github.com/pindaroli/meross-mcp.git](https://github.com/pindaroli/meross-mcp.git)
- **Compose (`meross-mcp`)**: `ghcr.io/pindaroli/meross-mcp:0.1.2` (`version_check: exact`)
- **Versione sorgente** (`pyproject.toml`): `0.1.2`
- **Documentazione**:
  - [`README.md`](../../../meross-mcp/README.md)
  - [`AGENTS.md`](../../../meross-mcp/AGENTS.md)
<!-- END project:meross-mcp -->

<!-- BEGIN project:truenas-master-mcp -->
### `truenas-master-mcp` — TrueNAS Master MCP (Rust base image) {#truenas-master-mcp}

- **Tipo**: `mcp-server` · **Runtime**: `mcp-host:8100/truenas/mcp` · **Origine**: Fork upstream
- **Repository**: [https://github.com/pindaroli/truenas-master-mcp.git](https://github.com/pindaroli/truenas-master-mcp.git)
- **Compose (`truenas-mcp`)**: `ghcr.io/pindaroli/truenas-mcp:1.0.0-r1` (`version_check: info`)
- **Versione sorgente** (`Cargo.toml`): `1.0.0-alpha.1`
- **Documentazione**:
  - [`README.md`](../../../truenas-master-mcp/README.md)
  - [`AGENTS.md`](../../../truenas-master-mcp/AGENTS.md)
<!-- END project:truenas-master-mcp -->

<!-- BEGIN project:llmwiki-mcp -->
### `llmwiki-mcp` — LLM Wiki MCP (v0.9.1-k8slab) {#llmwiki-mcp}

- **Tipo**: `mcp-server` · **Runtime**: `local uv (Antigravity mcp_config.json)` · **Origine**: Fork upstream
- **Repository**: [https://github.com/pindaroli/llmwiki-mcp.git](https://github.com/pindaroli/llmwiki-mcp.git)
- **Versione sorgente** (`pyproject.toml`): `0.9.1`
- **Documentazione**:
  - [`README.md`](../../../llmwiki-mcp/README.md)
  - [`CLAUDE.md`](../../../llmwiki-mcp/CLAUDE.md)
  - [`docs/api-reference.md`](../../../llmwiki-mcp/docs/api-reference.md)
  - [`docs/autonomous-learning.md`](../../../llmwiki-mcp/docs/autonomous-learning.md)
  - [`docs/customization.md`](../../../llmwiki-mcp/docs/customization.md)
  - [`docs/getting-started.md`](../../../llmwiki-mcp/docs/getting-started.md)
  - [`docs/mcp-server.md`](../../../llmwiki-mcp/docs/mcp-server.md)
  - [`docs/pipelines.md`](../../../llmwiki-mcp/docs/pipelines.md)
  - [`docs/plugin-development.md`](../../../llmwiki-mcp/docs/plugin-development.md)
  - [`docs/reference-sources.md`](../../../llmwiki-mcp/docs/reference-sources.md)
  - [`docs/self-healing.md`](../../../llmwiki-mcp/docs/self-healing.md)
  - [`docs/siwen-migration.md`](../../../llmwiki-mcp/docs/siwen-migration.md)
<!-- END project:llmwiki-mcp -->

<!-- BEGIN project:prefect-tasks -->
### `prefect-tasks` — Prefect Tasks & Workflows {#prefect-tasks}

- **Tipo**: `automation` · **Runtime**: `k8s namespace prefect (prefect-internal.pindaroli.org)` · **Origine**: Repository proprio
- **Repository**: [https://github.com/pindaroli/prefect-tasks.git](https://github.com/pindaroli/prefect-tasks.git)
- **Versione sorgente** (`pyproject.toml`): `0.1.0`
- **Documentazione**:
  - [`wiki/home.md`](../../../prefect-tasks/wiki/home.md)
  - [`wiki/SCHEMA.md`](../../../prefect-tasks/wiki/SCHEMA.md)
  - [`wiki/prefect-kubernetes.md`](../../../prefect-tasks/wiki/prefect-kubernetes.md)
  - [`wiki/prefect-standards.md`](../../../prefect-tasks/wiki/prefect-standards.md)
  - [`docs/qbittorrent_k8s_setup.md`](../../../prefect-tasks/docs/qbittorrent_k8s_setup.md)
<!-- END project:prefect-tasks -->

<!-- BEGIN project:kef-reverse-engineering -->
### `kef-reverse-engineering` — KEF W2 Reverse Engineering & Control Suite {#kef-reverse-engineering}

- **Tipo**: `hardware-re` · **Runtime**: `local CLI / libreria (target 10.10.20.210)` · **Origine**: Locale (`local_only`)
- **Repository**: Locale (`local_only`)
- **Documentazione**:
  - [`README.md`](../../../kef-reverse-engineering/README.md)
  - [`AGENTS.md`](../../../kef-reverse-engineering/AGENTS.md)
  - [`docs/api-reference.md`](../../../kef-reverse-engineering/docs/api-reference.md)
  - [`docs/dsp-acoustics.md`](../../../kef-reverse-engineering/docs/dsp-acoustics.md)
  - [`docs/firmware-architecture.md`](../../../kef-reverse-engineering/docs/firmware-architecture.md)
<!-- END project:kef-reverse-engineering -->
