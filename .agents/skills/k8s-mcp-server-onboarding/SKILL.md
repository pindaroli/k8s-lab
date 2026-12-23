---
name: k8s-mcp-server-onboarding
type: skill
description: "Procedura standardizzata per containerizzazione, CI/CD GHCR e deployment di nuovi Model Context Protocol (MCP) server nello stack Docker Compose su mcp-host (docker/mcp/docker-compose.yaml, Traefik dynamic.yaml, OPNsense Unbound DNS, ~/.gemini/config/mcp_config.json)."
when_to_use: "Quando l'utente richiede di aggiungere, integrare, containerizzare o migrare un nuovo server MCP nell'homelab o nella configurazione di Antigravity."
status: active
tags:
  - mcp
  - docker
  - mcp-host
  - ghcr
  - sops
  - traefik
---

# MCP Server Onboarding (`mcp-host` Docker Fleet)

## Panoramica

Questa skill standardizza l'intero ciclo di vita per l'introduzione di nuovi server **Model Context Protocol (MCP)** nell'homelab, oggi orchestrati in **Docker Compose** sulla VM dedicata `mcp-host` (`10.10.20.10`, definita in `rete.json`).

I server MCP sono containerizzati nel monorepo sotto la tassonomia unificata `docker/mcp/<category>/<app>/` (`registry-package`, `upstream-tracking`, `in-house`), pubblicati su **GHCR** via GitHub Actions, dichiarati in [docker/mcp/docker-compose.yaml](file:///Users/olindo/prj/lab/k8s-lab/docker/mcp/docker-compose.yaml), esposti via **Traefik** ([docker/mcp/dynamic.yaml](file:///Users/olindo/prj/lab/k8s-lab/docker/mcp/dynamic.yaml)) e registrati centralmente in `~/.gemini/config/mcp_config.json`.

---

## 🗺️ Pattern Obbligatori

- `[[mcp-registry-package-pattern]]`: pacchetti ufficiali su **npm** o **PyPI**.
- `[[mcp-upstream-tracking-pattern]]`: repository Git di terze parti senza release ufficiali.
- `[[mcp-secret-projection-pattern]]`: gestione sicura delle credenziali SOPS e filesystem read-only.
- `[[MCP_Platform]]`: architettura e inventario della piattaforma MCP del lab.

---

## ⛔ Golden Rules Non Negoziabili

1. **Divieto Assoluto di `:latest` e Version Pinning Rigoroso**:
   Mai usare `:latest` nei `Dockerfile`, nei pacchetti installati, nei tag GHCR o in `docker-compose.yaml`. Identificare sempre l'ultima release stabile.
2. **Clausola di Ambiguità**:
   - Se esistono solo pre-release/beta/rc o ambiguità di nome pacchetto, **consultare l'utente**.
   - Se un repo Git upstream non ha tag ma ha un solo branch (`main`), usarlo emettendo un warning formale; con branch/tag multipli, chiedere all'utente.
3. **Hardening Container (`read_only: true`, UID 1000, `no-new-privileges`)**:
   Container unprivileged (UID 1000) con rootfs read-only, `tmpfs: [/tmp]` se necessario e `security_opt: [no-new-privileges:true]`.
4. **Configurazione Client Centralizzata**:
   Ogni nuovo endpoint MCP va censito in `~/.gemini/config/mcp_config.json` (symlinkato da `~/.gemini/antigravity/mcp_config.json`).

---

## ⚡ Playbook Operativo

### Fase 1: Classificazione & Selezione Pattern
1. Verificare l'origine del server MCP (`npm`, `PyPI`, Git upstream o codice `in-house`).
2. Individuare l'ultima versione stabile (applicando la Clausola di Ambiguità se necessario).

### Fase 2: Containerizzazione (`docker/mcp/<category>/<app>/`)
1. Creare la cartella in `docker/mcp/registry-package/<app>/`, `docker/mcp/upstream-tracking/<app>/` oppure `docker/mcp/in-house/<app>/`.
2. Scrivere il `Dockerfile` pinnato e unprivileged (UID 1000) usando i template in `templates/` come riferimento.
3. Creare il workflow GitHub Actions `.github/workflows/docker-<app>.yml` per pubblicare l'immagine su GHCR con tag esplicito.

### Fase 3: Segreti (SOPS) & Dichiarazione in `docker/mcp/docker-compose.yaml`
1. Cifrare eventuali credenziali/token con SOPS (`secrets-sops/`) e proiettarle come env/file read-only sul container.
2. Aggiungere il servizio in [docker/mcp/docker-compose.yaml](file:///Users/olindo/prj/lab/k8s-lab/docker/mcp/docker-compose.yaml) sulla rete `mcp-network`, con `restart: unless-stopped`, `read_only: true` e `no-new-privileges:true`.
3. Se il servizio richiede routing HTTP/HTTPS dedicato, aggiornare [docker/mcp/dynamic.yaml](file:///Users/olindo/prj/lab/k8s-lab/docker/mcp/dynamic.yaml) e verificare eventuale Host Override DNS su OPNsense Unbound.

### Fase 4: Deploy su `mcp-host` & Client Antigravity
1. Eseguire il rollout Docker Compose su `mcp-host` (`10.10.20.10`) e verificare che il container sia `Up (healthy)`.
2. Aggiungere l'endpoint in `~/.gemini/config/mcp_config.json`.

### Fase 5: Validazione Test-Driven & Wiki Sync
1. Eseguire uno smoke test live invocando almeno un tool del nuovo server MCP.
2. Aggiornare `[[MCP_Platform]]` e il campo `in_use_by` del pattern usato.
3. Validare rete e rigenerare il contesto wiki:
   ```bash
   python3 scripts/network/validate_network.py && python3 scripts/wiki/build_wiki_context.py
   ```
