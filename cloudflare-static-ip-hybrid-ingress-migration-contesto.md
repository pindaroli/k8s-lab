# Quadro Contestuale e Vincoli: Migrazione a IP Statico 128.116.132.183 e Ingress Ibrido Cloudflare

> **Riferimento Piano**: `wiki/plans/cloudflare-static-ip-hybrid-ingress-migration.md` (alias: `[[cloudflare-static-ip-hybrid-ingress-migration]]`)  
> **Contesto Globale**: `wiki/wiki_context.md`  
> **Stato del Piano**: `active` (certificato per AI)  
> **Data di Generazione**: 2026-10-31  

---

## 1. Scheda Sintetica del Piano

* **Titolo**: Migrazione a IP Statico 128.116.132.183, Ingress Ibrido Cloudflare e Dismissione Argo Tunnel
* **Obiettivo**: Dismettere la vecchia configurazione basata su Dynamic DNS (`os-ddclient`) e Cloudflare Argo Tunnel (`cloudflared-deployment` su K8s), passando all'instradamento nativo via **IP pubblico statico `128.116.132.183`** attestato su OPNsense.
* **Architettura Adottata**: Modello Ibrido. Cloudflare Proxy (Orange Cloud) + WAF/DDoS + Google OAuth2 per tutti i servizi Web/Auth/Arr/Dashboards; Direct DNS (Grey Cloud) per streaming Jellyfin (zero colli di bottiglia e zero ToS violation) e per il bastion SSH `olilab-worker` (chiave `ed25519` su porta 20200). Anti-bypass su Traefik con IP AllowList (subnet Cloudflare). Commutazione automatica del DNAT su TrueNAS (`10.10.20.50:443`) in modalità ECO con istanza OAuth2-Proxy locale.
* **Tecnologie Coinvolte**: Cloudflare API / SaaS MCP, OPNsense 26.1 (pf, Destination NAT, GeoIP, API MVC), Traefik v3.6 (DaemonSet, Middlewares, IngressRoute), Cert-Manager (Let's Encrypt DNS-01), OAuth2-Proxy (Google Login), Docker Compose su TrueNAS SCALE, Python 3, Ansible.

---

## 2. Nodi, IP e Topologia di Rete Coinvolti (`rete.json`)

| Entità | IP / Endpoint | Ruolo Architetturale nel Piano |
| :--- | :--- | :--- |
| **IP Pubblico WAN** | `128.116.132.183` | Nuovo IP pubblico statico homelab configurato su interfaccia WAN di OPNsense. |
| **OPNsense Firewall** | `192.168.100.1` (OOB)<br>`192.168.2.254` (Transit)<br>`10.10.20.254` (LAN) | Gateway, terminateur WAN, gestore delle regole Destination NAT (Port Forward 443/80), GeoIP filter, Unbound DNS. |
| **Traefik K8s LoadBalancer VIP** | `10.10.20.56` | MetalLB Layer 2 VIP. Punto di ingresso Ingress HTTP/HTTPS per il cluster Kubernetes in modalità FULL. |
| **TrueNAS SCALE** | `10.10.20.50` | Server storage bare-metal. In modalità ECO, la sua istanza `mcp-traefik` su porta 443 riceve il DNAT WAN. WebGUI amministrativa su porta 8443. |
| **Nodi Control Plane Talos** | `10.10.20.141` (`talos-cp-01`)<br>`10.10.20.142` (`talos-cp-02`)<br>`10.10.20.143` (`talos-cp-03`) | Host dei pod Traefik (DaemonSet con `externalTrafficPolicy: Local`), OAuth2-Proxy e dei carichi K8s. |
| **olilab-worker (VM 2400 su PVE2)** | `10.10.20.70` | Ubuntu 24.04 VM. Target della regola DNAT WAN 20200 -> 22 (SSH nativo con sola chiave pubblica `ed25519`). |
| **Jellyfin Endpoint** | `10.10.20.50:8096` | Server multimediale su TrueNAS Bare Metal, raggiunto da Traefik via `jellyfin-external-svc`. |
| **Switch L3 Extreme Networks** | `10.10.20.1` (SVI VLAN 20)<br>`192.168.2.1` (Transit) | Core routing L3 inter-VLAN. Gestisce il default gateway della VLAN 20 (`10.10.20.1`) con uplink verso OPNsense (`192.168.2.254`). |

---

## 3. Storage ZFS & Volumi Coinvolti (`storage.json`)

* **Dataset TrueNAS Docker**: `/mnt/stripe/truenas-docker/` su pool NVMe `stripe` (`10.10.20.50`).
  * Struttura: ospita `docker-compose.yaml` (Servarr, Bitmagnet, LiteLLM, Hermes, Dozzle, Traefik).
  * Nuovo Container: ospiterà la directory `/mnt/stripe/truenas-docker/oauth2-proxy/` per la replica dell'autenticazione Google in modalità ECO.
  * Certificati ACME Traefik: `/mnt/stripe/truenas-docker/mcp/acme/acme.json` (già configurato e operativo con Let's Encrypt DNS-01).
* **Permessi & Ownership Schema**: Schema obbligatorio `chmod 777` con owner `olindo:k8s` (`chown -R 1000:1000`) per piena compatibilità con container rootless.

---

## 4. Vincoli Architetturali e Golden Rules di Progetto (`GEMINI.md`)

1. **Regola Zero Sicurezza Accesso Esterno**:
   * TUTTI i servizi web esposti su Internet tramite Cloudflare (`<servizio>.pindaroli.org`) **DEVONO** essere protetti da OAuth2 (Google Login). Nessuna eccezione.
   * I servizi interni `-internal.pindaroli.org` sono considerati fidati (trusted LAN, no OAuth2).
2. **Anti-Loose-YAML Guard & Strict Helm-First**:
   * È severamente vietato applicare file YAML sparsi nel cluster via `kubectl apply -f`. Tutte le modifiche a Traefik devono essere espresse dichiarativamente in `traefik/traefik-values.yaml` e distribuite via Helm (`helm upgrade traefik ... -n traefik`).
3. **Simmetria di Routing e Stateful Inspection OPNsense**:
   * Traefik deve mantenere tassativamente `deployment.kind: DaemonSet` e `service.spec.externalTrafficPolicy: Local` per garantire che i pacchetti in ingresso dal VIP `10.10.20.56` vengano processati localmente dal nodo ricevente, evitando encapsulation VXLAN e drop per TCP ACK asimmetrico da parte del firewall stateful OPNsense (RCA incidente `[[2026-05-01-network-asymmetry-incident]]`).
4. **DNS Split-Horizon Sovereignty**:
   * Risoluzione interna gestita esclusivamente da Unbound su OPNsense.
   * Risoluzione pubblica gestita da Cloudflare.
   * Divieto perentorio di utilizzare record "Black Hole" (`0.0.0.0`) su Cloudflare, per evitare cache poisoning e desincronizzazione dei client interni.
5. **Protocollo Esecutivo Test-Driven**:
   * Ogni comando di configurazione deve essere spiegato preventivamente, eseguito solo previa autorizzazione esplicita, e validato immediatamente con un test di verifica oggettivo (ispezione stato, query, curl, log audit, test porta).

---

## 5. Aree di Attenzione Critica & Quesiti per il Consulto

1. **Ripristino del Real Client IP su Traefik (`trustedIPs`)**:
   * Quando il traffico passa da Cloudflare Proxy, l'IP remoto visto dal socket TCP di Traefik è un IP Anycast di Cloudflare.
   * Configurando `forwardedHeaders.trustedIPs` in Traefik, Traefik estrae il vero IP client dall'header `X-Forwarded-For` o `CF-Connecting-IP`.
   * *Quesito per il revisore*: La middleware Traefik `ipAllowList` valuta l'IP del socket remoto o l'IP estratto da `X-Forwarded-For`? Per bloccare l'accesso diretto all'IP statico, la whitelist deve validare che il socket provenga da Cloudflare, mentre per OAuth2-Proxy e i log di accesso si desidera registrare il vero IP client. È necessario accertare che la configurazione di `forwardedHeaders.trustedIPs` e della middleware `ipAllowList` interagiscano senza interferenze o vulnerabilità di header spoofing.
2. **Comportamento OPNsense Port Forward DNAT & NAT Reflection**:
   * Quando un client interno alla LAN interroga accidentalmente il dominio pubblico (es. `home.pindaroli.org`) che risolve su Cloudflare, il pacchetto esce verso Cloudflare e rientra su `128.116.132.183`.
   * Se invece un client interroga direttamente `jellyfin.pindaroli.org` (Nuvola Grigia, che risolve a `128.116.132.183`), il pacchetto dalla LAN colpisce l'IP WAN di OPNsense.
   * *Quesito per il revisore*: È necessario abilitare la **NAT Reflection (Hairpin NAT)** su OPNsense per la regola di DNAT 443, oppure lo Split-Horizon Unbound (che mappa `jellyfin-internal` o host override) è sufficiente a garantire che i client interni non colpiscano mai la WAN?
3. **Atomicità dello Switchover DNAT per ECO Mode**:
   * In modalità ECO (`lab_mode_eco.sh`), OPNsense deve commutare il target DNAT da `10.10.20.56` a `10.10.20.50`.
   * *Quesito per il revisore*: Qual è il metodo più robusto e idempotente per effettuare questo switch via API MVC di OPNsense (`/api/firewall/d_nat/...`) senza creare duplicati o generare stati TCP orfani?
4. **Sincronizzazione Token e Cookie OAuth2-Proxy tra K8s e TrueNAS**:
   * Entrambe le istanze (K8s in FULL, Docker TrueNAS in ECO) devono condividere lo stesso `cookie-secret`, `client-id` e `client-secret` Google OAuth2, con dominio cookie `.pindaroli.org`.
   * *Quesito per il revisore*: Questa condivisione garantisce che una sessione autenticata rimanga valida durante la transizione tra le due modalità senza richiedere un re-login all'utente?
5. **Resilienza GeoIP su OPNsense**:
   * L'accesso diretto a Jellyfin e SSH è filtrato da un alias GeoIP su OPNsense.
   * *Quesito per il revisore*: Quali sono i requisiti di manutenzione per le tabelle GeoIP (MaxMind license key gratuita, frequenza di refresh cron) per prevenire blocchi imprevisti durante viaggi all'estero?
