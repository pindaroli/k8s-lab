#!/usr/bin/env python3
"""
Homelab Diagnostics Script
Controlla lo stato di Proxmox, TrueNAS, Talos e della Rete via SSH e API pvesh.
Dipendenze richieste: Python 3 standard. L'utente deve avere l'accesso SSH 'root' configurato ai nodi Proxmox.
"""

import subprocess
import json
import sys
import time
import os
import socket

# Aggiungi scripts/ al path per poter importare utils.common
_base = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
sys.path.insert(0, _base)
import utils.common as common
from utils.common import (
    Colors, PROJECT_ROOT, log_ok, log_warn, log_err,
    log_info, log_info_end, print_section, run_cmd, check_ping,
    get_opnsense_oob_ip, get_transit_dns_ip
)

SSH_USER = "root"

# Configurazione Asset
PVE_NODES = {"pve1": "10.10.10.11", "pve2": "10.10.10.21", "pve-fw": "192.168.100.2"}
TALOS_IPS = {"CP 01": "10.10.20.141", "CP 02": "10.10.20.142", "CP 03": "10.10.20.143"}
GATEWAYS = {
    "OPNsense OOB / API (VLAN 99)": get_opnsense_oob_ip(),
    "OPNsense Transit / DNS": get_transit_dns_ip(),
    "OPNsense GW VLAN 10 (Server)": "10.10.10.1",
    "OPNsense GW VLAN 20 (Client)": "10.10.20.1",
}
METALLB_VIPS = {
    "MetalLB Traefik VIP": ("10.10.20.56", 443),
    "MetalLB Postgres VIP": ("10.10.20.57", 5432),
    "MetalLB Tdarr VIP": ("10.10.20.61", 8265),
}

def check_tcp(host, port, timeout=2):
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False

def run_ssh_json(host, cmd_str):
    # Esegue un comando ssh e ritorna un dizionario JSON (timeout breve per non bloccarsi)
    full_cmd = ["ssh", "-o", "StrictHostKeyChecking=no", "-o", "ConnectTimeout=3", "-o", "BatchMode=yes", f"{SSH_USER}@{host}", cmd_str]
    stdout = run_cmd(full_cmd)
    if stdout:
        try:
            return json.loads(stdout)
        except:
            return None
    return None


def format_bytes(b):
    gb = b / (1024**3)
    return f"{gb:.1f} GB"

def main():
    # Salva il CWD originale
    original_cwd = os.getcwd()
    # Spostati nella root del progetto
    os.chdir(PROJECT_ROOT)

    print(f"{Colors.HEADER}======================================================================{Colors.ENDC}")
    print(f"{Colors.HEADER}{Colors.BOLD}                 HOMELAB DIAGNOSTICS - DATA CENTER                    {Colors.ENDC}")
    print(f"{Colors.HEADER}======================================================================{Colors.ENDC}")

    start_time = time.time()

    try:
        # 1. Trova un nodo Proxmox vivo per interrogare le API
        api_node = None
        for name, ip in PVE_NODES.items():
            if check_ping(ip):
                api_node = ip
                break

        if not api_node:
            log_err("NESSUN NODO PROXMOX RAGGIUNGIBILE VIA PING. Cluster irraggiungibile.")
            sys.exit(1)

        # 2. Check Quorum e Status Nodi PVE
        print_section("CLUSTER PROXMOX & NODI PVE")
        cluster_status = run_ssh_json(api_node, "pvesh get /cluster/status --output-format json")
        resources = run_ssh_json(api_node, "pvesh get /cluster/resources --output-format json")

        if not cluster_status:
            log_err("Impossibile contattare le API del cluster Proxmox.")
        else:
            nodes = sorted([item for item in cluster_status if item.get('type') == 'node'], key=lambda x: x.get('name', ''))
            cluster = next((item for item in cluster_status if item.get('type') == 'cluster'), None)

            # Check Quorum
            if cluster and cluster.get('quorate') == 1:
                log_ok("Cluster Quorum: FORMATO (OK)")
            else:
                log_err("Cluster Quorum: PERSO / BROKEN")

            # Check Nodes resources
            for i, node in enumerate(nodes):
                name = node.get('name')
                # Look up the IP from PVE_NODES mapping
                ip = node.get('ip')
                if not ip:
                    ip = PVE_NODES.get(name, 'N/A')

                ping_ok = check_ping(ip)
                api_online = node.get('online') == 1

                if ping_ok and api_online:
                    log_ok(f"Nodo '{name}' ({ip}): ONLINE (Ping & API)")
                    if resources:
                        n_res = next((r for r in resources if r.get('type') == 'node' and r.get('node') == name), None)
                        if n_res:
                            cpu = n_res.get('cpu', 0.0) * 100
                            mem_used = n_res.get('mem', 0)
                            mem_tot = n_res.get('maxmem', 1)
                            if mem_tot > 0:
                                mem_pct = (mem_used / mem_tot) * 100
                                log_info_end(f"CPU: {cpu:>4.1f}% | RAM: {mem_pct:>4.1f}% ({format_bytes(mem_used)} / {format_bytes(mem_tot)})")
                elif ping_ok and not api_online:
                    log_err(f"Nodo '{name}' ({ip}): DEGRADED (Ping OK, ma servizio Cluster/API OFFLINE)")
                else:
                    log_err(f"Nodo '{name}' ({ip}): OFFLINE (Irraggiungibile via Rete)")

        # 3. Check Core Storage & Services (Bare Metal)
        print_section("CORE STORAGE & SERVICES")
        truenas_ip = "10.10.20.50"
        if check_ping(truenas_ip):
            zpool_out = run_cmd([
                "ssh", "-o", "StrictHostKeyChecking=no", "-o", "ConnectTimeout=3",
                "-o", "BatchMode=yes", f"olindo@{truenas_ip}", "/sbin/zpool status -x"
            ])
            if zpool_out and "all pools are healthy" in zpool_out:
                log_ok(f"TrueNAS Bare Metal ({truenas_ip}): ONLINE (ZFS pool sani)")
            elif zpool_out:
                log_warn(f"TrueNAS Bare Metal ({truenas_ip}): ONLINE ma ZFS segnalato -> {zpool_out.strip()}")
            else:
                log_warn(f"TrueNAS Bare Metal ({truenas_ip}): Ping OK ma SSH/zpool non disponibile")
        else:
            log_err(f"TrueNAS Bare Metal ({truenas_ip}): OFFLINE. Lo Storage condiviso NON E' DISPONIBILE.")

        pbs_ip = "10.10.10.100"
        pbs_port = 8007
        if check_ping(pbs_ip):
            if check_tcp(pbs_ip, pbs_port):
                log_ok(f"Proxmox Backup Server ({pbs_ip}:{pbs_port}): ONLINE (Ping & API)")
            else:
                log_warn(f"Proxmox Backup Server ({pbs_ip}): Ping OK ma porta {pbs_port} non raggiungibile")
        else:
            log_warn(f"Proxmox Backup Server ({pbs_ip}:{pbs_port}): OFFLINE")

        # 4. Check Nodi Talos (Control Planes)
        print_section("TALOS KUBERNETES CONTROL PLANES")
        for cp_name, cp_ip in TALOS_IPS.items():
            if check_ping(cp_ip):
                log_ok(f"Talos {cp_name} ({cp_ip}): ONLINE")
            else:
                log_err(f"Talos {cp_name} ({cp_ip}): UNREACHABLE / OFFLINE")

        # 5. Check Connettività di Rete
        print_section("NETWORK GATEWAYS & VIPs")
        for gw_name, gw_ip in GATEWAYS.items():
            if check_ping(gw_ip):
                log_ok(f"{gw_name:<28} ({gw_ip:<14}): REACHABLE")
            else:
                log_warn(f"{gw_name:<28} ({gw_ip:<14}): UNREACHABLE")
        for vip_name, (vip_ip, vip_port) in METALLB_VIPS.items():
            target = f"{vip_ip}:{vip_port}"
            if check_tcp(vip_ip, vip_port):
                log_ok(f"{vip_name:<28} ({target:<19}): REACHABLE (TCP)")
            else:
                log_warn(f"{vip_name:<28} ({target:<19}): UNREACHABLE (TCP)")
    finally:
        # Ripristina CWD
        os.chdir(original_cwd)

    # Footer
    elapsed = round(time.time() - start_time, 2)
    print(f"\n{Colors.HEADER}======================================================================{Colors.ENDC}")
    status_str = f"{Colors.OKGREEN}TUTTO REGOLARE{Colors.ENDC}"
    if common.errors_count > 0:
        status_str = f"{Colors.FAIL}Rilevati {common.errors_count} ERRORI (Critici){Colors.ENDC}"
    elif common.warnings_count > 0:
        status_str = f"{Colors.WARNING}Rilevati {common.warnings_count} AVVISI (Da investigare){Colors.ENDC}"

    print(f" Diagnostica completata in {elapsed}s | Stato Globale: {status_str}")
    print(f"{Colors.HEADER}======================================================================{Colors.ENDC}\n")

    if common.errors_count > 0:
        sys.exit(1)

if __name__ == "__main__":
    main()
