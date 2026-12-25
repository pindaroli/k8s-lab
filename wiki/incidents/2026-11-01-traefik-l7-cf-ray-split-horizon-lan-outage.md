---
title: "INC-2026-11-01: Disconnessione Servizi Homelab da LAN per Mancata Corrispondenza Header L7 CF-Ray su Traefik IngressRoute"
type: incident
status: archived
certified_for_ai: false
date: 2026-11-01
severity: P2
resolved: true
resolved_at: 2026-11-01T07:33:00+01:00
tags:
  - "#incident"
  - "#traefik"
  - "#dns"
  - "#cloudflare"
  - "#split-horizon"
  - "#k8s"
  - "#truenas"
---

# INC-2026-11-01: Disconnessione Servizi Homelab da LAN per Mancata Corrispondenza Header L7 CF-Ray su Traefik IngressRoute

## Descrizione dell'Incidente
Immediatamente dopo il completamento del piano operativo `cloudflare-static-ip-hybrid-ingress-migration.md` (migrazione a IP statico WAN `128.116.132.183`, dismissione del container `cloudflared` e cutover su Traefik Ingress HTTPS), è stato riscontrato il blocco totale dell'accesso ai servizi dell'infrastruttura (`home.pindaroli.org`, `auth.pindaroli.org`, `grafana.pindaroli.org`, `radarr.pindaroli.org`, `qbittorrent.pindaroli.org`, ecc.) dai dispositivi connessi alla rete locale LAN (VLAN 20 Client).

Il sintomo percepito dall'utente e dai browser era *"il DNS non funziona mentre la connettività si"*:
- I browser visualizzavano una pagina di errore generica o rispondevano con status HTTP `404 page not found`.
- I test di ping verso Internet e verso l'infrastruttura locale avevano esito positivo (0% packet loss).
- Le query DNS verso domini esterni (`google.com`, `apple.com`) venivano risolte regolarmente dal server Unbound su OPNsense (`192.168.2.254`).

---

## Analisi della Root Cause

```mermaid
flowchart TD
    subgraph LAN["Client LAN (Mac / Mobile VLAN 20)"]
        Client["Client (10.10.20.100)"]
    end

    subgraph DNS["DNS Unbound (OPNsense 192.168.2.254)"]
        Unbound["Split-Horizon Host Overrides:<br/>*.pindaroli.org -> 10.10.20.56"]
    end

    subgraph K8S["Kubernetes Traefik (10.10.20.56:443)"]
        RouterRule["Regola IngressRoute Ante-Fix:<br/>Host(`home.pindaroli.org`) && HeaderRegexp(`CF-Ray`, `.*`)"]
        Drop["CF-Ray ASSENTE<br/>-> HTTP 404 Not Found"]
    end

    subgraph WAN["Traffico da Internet (Cloudflare Edge)"]
        CFEdge["Cloudflare Edge Proxy"] -->|"Inietta Header CF-Ray"| TraefikWAN["128.116.132.183:443 -> 10.10.20.56"]
        TraefikWAN -->|"CF-Ray PRESENTE -> Match OK"| OAuth["OAuth2-Proxy / Service"]
    end

    Client -->|"1. Risolve FQDN"| Unbound
    Unbound -->|"2. Restituisce IP Diretto"| Client
    Client -->|"3. Connessione TCP Diretta (No Cloudflare)"| RouterRule
    RouterRule --> Drop
```

### 1. Meccanismo Anti-Bypass Cloudflare L7
Durante la Fase 5 della migrazione, per proteggere i servizi esposti all'esterno da tentativi di bypass diretto dell'autenticazione OAuth2 tramite connessioni TCP dirette all'IP WAN pubblico `128.116.132.183:443`, era stata inserita nei router esterni di Traefik la clausola:
```yaml
match: Host(`service.pindaroli.org`) && HeaderRegexp(`CF-Ray`, `.*`)
```
Tale condizione consentiva il routing esclusivamente alle richieste che presentavano l'header proprietario `CF-Ray`, generato in modo immutabile dai proxy edge di Cloudflare.

### 2. Conflitto con l'Architettura Split-Horizon DNS
Nella rete homelab locale, OPNsense Unbound opera in modalità **Split-Horizon**:
- Per evitare il "hairpin NAT" e il transito inutile su rete geografica, tutti i record `*.pindaroli.org` sono mappati via Host Overrides direttamente sull'indirizzo VIP del Load Balancer interno di Traefik (`10.10.20.56` in FULL Mode, `10.10.20.50` in ECO Mode).
- Quando un client LAN (Mac Studio, iPad, Pixel) invia una richiesta HTTPS a `https://home.pindaroli.org`, la risoluzione DNS restituisce `10.10.20.56`.
- Il client stabilisce quindi una connessione diretta `10.10.20.100 -> 10.10.20.56:443` sulla rete interna, **senza transitare da Cloudflare**.
- Di conseguenza, la richiesta HTTP/2 non conteneva l'header `CF-Ray`.
- Traefik, valutando la regola rigida `HeaderRegexp('CF-Ray', '.*')`, non trovava alcun router corrispondente e terminava la richiesta con `HTTP 404 page not found`.

---

## Risoluzione Applicata

La regola di routing L7 di tutti gli IngressRoute esterni è stata riformulata per ammettere una condizione di eccezione controllata: consentire l'accesso se la richiesta proviene da Cloudflare Edge (`CF-Ray`) **OPPURE** se l'indirizzo IP del client appartiene alle classi private RFC1918 della LAN homelab (`10.0.0.0/8` o `192.168.0.0/16`):

$$\text{match: } \text{Host}(\dots) \land (\text{HeaderRegexp}(\text{'CF-Ray'}, \text{'.*'}) \lor \text{ClientIP}(\text{'10.0.0.0/8'}) \lor \text{ClientIP}(\text{'192.168.0.0/16'}))$$

### 1. Aggiornamento IngressRoute Kubernetes
Sono stati modificati e riapplicati tutti i manifesti di progetto e le chart Helm:
- `homepage/k8s/external-deploy.yaml` (Homepage `home.pindaroli.org` e API steam)
- `headlamp/headlamp-values.yaml` (`headlamp.pindaroli.org`)
- `monitoring/ingress.yaml` (`grafana.pindaroli.org`)
- `n8n/n8n-ingress-route.yaml` (`n8n.pindaroli.org`)
- `oauth2-proxy/oauth2-proxy-complete.yaml` (`auth.pindaroli.org`)
- `prefect/ingress.yaml` (`prefect.pindaroli.org`)
- `tdarr/k8s/tdarr.yaml` (`tdarr.pindaroli.org`)
- `traefik/all-arr-ingress-routes.yaml` (`lidarr`, `prowlarr`, `qbittorrent`, `radarr`, `autobrr`, `bazarr`, `minimserver`)

### 2. Allineamento Configurazione Failover TrueNAS
Nel file dichiarativo `docker/mcp/dynamic.yaml`, utilizzato da Traefik standalone su TrueNAS SCALE in modalità ECO, sono stati simmetricamente aggiornati i router `auth-external`, `home-external`, `qbittorrent-external` e `prowlarr-external`, e il file è stato sincronizzato via SCP in `/mnt/stripe/truenas-docker/mcp/dynamic.yaml`.

---

## Verifica e Collaudo

1. **Test Connettività LAN**:
   Eseguito test curl sistematico da client LAN (`10.10.20.100`) privo di header `CF-Ray`:
   ```bash
   for h in home auth grafana headlamp radarr qbittorrent jellyfin; do
     code=$(curl -s -k -o /dev/null -w "%{http_code}" https://${h}.pindaroli.org)
     echo "${h}.pindaroli.org -> HTTP $code"
   done
   ```
   **Esito**: tutti gli endpoint rispondono con `HTTP 302` (Redirect OAuth2 Proxy o login nativo), certificando il pieno ripristino dell'accesso interno.

2. **Test Anti-Bypass WAN**:
   Le richieste esterne che raggiungono la WAN `128.116.132.183:443` da indirizzi IP pubblici senza transitare dai nodi di Cloudflare non presentano `CF-Ray` né appartengono a `10.0.0.0/8` / `192.168.0.0/16`, venendo quindi bloccate con `HTTP 404`.

---

## Lezioni Apprese & Prevenzione
1. **Regole Anti-Bypass in Ambienti Split-Horizon**: Quando si implementano filtri di sicurezza perimetrali basati su header iniettati da proxy esterni (es. Cloudflare, Cloud Armor), è indispensabile includere sempre l'eccezione esplicita per le subnet locali (`ClientIP`) se il DNS interno risolve direttamente sui VIP del bilanciatore di carico.
2. **Sintomatologia Utente**: Un errore HTTP 404 restituito a livello di Ingress per mancata corrispondenza del router viene quasi invariabilmente percepito dall'utente come "il sito non risponde" o "il DNS non funziona", pur essendo il layer DNS perfettamente sano.
