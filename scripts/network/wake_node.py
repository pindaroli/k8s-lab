#!/usr/bin/env python3
"""
scripts/network/wake_node.py
----------------------------
Utility unificata Wake-on-LAN (WoL) per i nodi fisici Homelab su VLAN 99 OOB (192.168.100.0/24).

Single Source of Truth: legge dinamicamente MAC, interfacce e broadcast da `rete.json`.
Trasporto L2 garantito:
- Su macOS (Mac Studio): lega il socket UDP all'interfaccia VLAN 99 (`vlan0`) tramite `IP_BOUND_IF`.
- Su Linux con accesso diretto a VLAN 99: lega il socket all'interfaccia OOB locale (`192.168.100.x`).
- In container Docker bridge senza accesso L2 a VLAN 99 (es. `homelab-executor`): esegue relay SSH L2 via TrueNAS (`enp8s0`).
"""

import argparse
import fcntl
import json
import re
import shlex
import socket
import struct
import subprocess
import sys
from pathlib import Path
from typing import Dict, List, Optional, Tuple

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
RETE_JSON_PATH = REPO_ROOT / "rete.json"

OOB_SUBNET_PREFIX = "192.168.100."
DARWIN_IP_BOUND_IF = 25
LINUX_SO_BINDTODEVICE = 25
SIOCGIFADDR = 0x8915


def load_wol_config(rete_path: Path = RETE_JSON_PATH) -> Tuple[Dict[str, dict], str]:
    """Carica il registro WoL e l'IP di gestione TrueNAS da rete.json."""
    if not rete_path.exists():
        raise FileNotFoundError(f"File canonico rete.json non trovato: {rete_path}")

    with rete_path.open("r", encoding="utf-8") as f:
        data = json.load(f)

    registry: Dict[str, dict] = {}
    truenas_mgmt_ip = "10.10.20.50"

    for node in data.get("nodi", []):
        node_id = node.get("id")
        if node_id == "truenas" and node.get("management_ip"):
            truenas_mgmt_ip = node["management_ip"]

        wol = node.get("wol")
        if not isinstance(wol, dict):
            continue
        if not (wol.get("supported") and wol.get("enabled")):
            continue

        primary_iface = wol["primary_interface"]
        oob_ip = None
        for port_cfg in node.get("ports", []):
            ip_val = str(port_cfg.get("ip", "")).split("/")[0]
            if not ip_val.startswith(OOB_SUBNET_PREFIX):
                continue
            if port_cfg.get("os_name") == primary_iface or port_cfg.get("id") == primary_iface:
                oob_ip = ip_val
                break
            if oob_ip is None:
                oob_ip = ip_val

        controller = wol.get("controller", "OOB 2.5G")
        registry[node_id] = {
            "label": f"{node.get('label', node_id)} ({controller})",
            "primary_interface": primary_iface,
            "mac": wol["target_mac"],
            "broadcast": wol.get("broadcast_address", "192.168.100.255"),
            "vlan": f"{wol.get('vlan', 99)} (OOB)",
            "port": int(wol.get("port", 9)),
            "ip_ref": oob_ip,
            "switch_port": wol.get("switch_port", ""),
        }

    return registry, truenas_mgmt_ip


def find_local_oob_interface(subnet_prefix: str = OOB_SUBNET_PREFIX) -> Tuple[Optional[str], Optional[str]]:
    """Individua l'interfaccia locale attestata sulla subnet OOB (es. vlan0 su macOS, enp8s0 su Linux)."""
    if sys.platform == "darwin":
        try:
            out = subprocess.check_output(["ifconfig", "-a"], text=True, stderr=subprocess.DEVNULL)
        except Exception:
            return None, None
        current_iface: Optional[str] = None
        for line in out.splitlines():
            m_iface = re.match(r"^([a-zA-Z0-9_.:-]+):\s+flags=", line)
            if m_iface:
                current_iface = m_iface.group(1)
                continue
            if current_iface and "\tinet " in line:
                parts = line.strip().split()
                if len(parts) >= 2 and parts[1].startswith(subnet_prefix):
                    return current_iface, parts[1]
        return None, None

    if sys.platform.startswith("linux"):
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                for _, ifname in socket.if_nameindex():
                    if len(ifname) > 15:
                        continue
                    try:
                        ifreq = struct.pack("256s", ifname.encode("utf-8"))
                        res = fcntl.ioctl(s.fileno(), SIOCGIFADDR, ifreq)
                        ip_addr = socket.inet_ntoa(res[20:24])
                        if ip_addr.startswith(subnet_prefix):
                            return ifname, ip_addr
                    except OSError:
                        continue
        except Exception:
            return None, None

    return None, None


def clean_mac(mac_str: str) -> bytes:
    """Normalizza e converte una stringa MAC (con : o -) in 6 byte raw."""
    cleaned = mac_str.replace(":", "").replace("-", "").strip()
    if len(cleaned) != 12:
        raise ValueError(f"Indirizzo MAC non valido (lunghezza errata): {mac_str}")
    return bytes.fromhex(cleaned)


def create_magic_packet(mac_bytes: bytes) -> bytes:
    """Costruisce il payload standard Magic Packet: 6x 0xFF seguito da 16 ripetizioni del MAC."""
    return b"\xff" * 6 + (mac_bytes * 16)


def send_wol_local(
    mac_str: str,
    broadcast_ip: str,
    port: int,
    local_iface: Optional[str],
    local_ip: Optional[str],
    dry_run: bool = False,
) -> bool:
    """Invia un pacchetto Magic Packet UDP legandolo all'interfaccia VLAN 99 locale se disponibile."""
    mac_bytes = clean_mac(mac_str)
    packet = create_magic_packet(mac_bytes)
    iface_note = f" via {local_iface} ({local_ip})" if local_iface and local_ip else " (default route)"

    if dry_run:
        print(f"  [DRY-RUN] Invierei Magic Packet ({len(packet)} bytes) per MAC {mac_str} a {broadcast_ip}:{port}{iface_note}")
        return True

    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            if local_ip:
                sock.bind((local_ip, 0))
            if local_iface:
                if sys.platform == "darwin":
                    ifindex = socket.if_nametoindex(local_iface)
                    sock.setsockopt(socket.IPPROTO_IP, DARWIN_IP_BOUND_IF, struct.pack("I", ifindex))
                elif sys.platform.startswith("linux"):
                    try:
                        sock.setsockopt(socket.SOL_SOCKET, LINUX_SO_BINDTODEVICE, local_iface.encode("utf-8") + b"\x00")
                    except PermissionError:
                        pass
            sock.sendto(packet, (broadcast_ip, port))
        print(f"  [OK] Magic Packet inviato a {broadcast_ip}:{port} per MAC {mac_str}{iface_note}")
        return True
    except Exception as e:
        print(f"  [ERRORE] Invio fallito verso {broadcast_ip}:{port} per MAC {mac_str}{iface_note}: {e}", file=sys.stderr)
        return False


def send_wol_via_pvefw_relay(
    mac_str: str,
    destinations: List[Tuple[str, int]],
    pvefw_oob_ip: str = "192.168.100.2",
    bridge_iface: str = "vmbr0",
    dry_run: bool = False,
) -> bool:
    """Invia Magic Packet L2 raw (EtherType 0x0842) + UDP broadcast su VLAN 99 tramite relay SSH su pve-fw."""
    clean_mac(mac_str)
    if dry_run:
        print(
            f"  [DRY-RUN] Inoltrerei via SSH relay (root@{pvefw_oob_ip} -> {bridge_iface}) "
            f"Magic Packet L2 0x0842 + UDP per MAC {mac_str} a {destinations}"
        )
        return True

    remote_script = (
        "import json, socket, sys; "
        "mac = bytes.fromhex(sys.argv[1].replace(':', '').replace('-', '')); "
        "pkt = b'\\xff' * 6 + mac * 16; "
        "iface = sys.argv[2]; "
        "dests = json.loads(sys.argv[3]); "
        "raw = socket.socket(socket.AF_PACKET, socket.SOCK_RAW); "
        "raw.bind((iface, 0)); "
        "src_mac = raw.getsockname()[4]; "
        "raw.send(b'\\xff' * 6 + src_mac + b'\\x08\\x42' + pkt); "
        "raw.close(); "
        "u = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); "
        "u.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1); "
        "u.setsockopt(socket.SOL_SOCKET, 25, iface.encode('utf-8') + b'\\x00'); "
        "[u.sendto(pkt, (ip, int(p))) for ip, p in dests]; "
        "u.close()"
    )
    remote_cmd = (
        f"python3 -c {shlex.quote(remote_script)} "
        f"{shlex.quote(mac_str)} {shlex.quote(bridge_iface)} {shlex.quote(json.dumps(destinations))}"
    )
    try:
        res = subprocess.run(
            [
                "ssh",
                "-o", "BatchMode=yes",
                "-o", "ConnectTimeout=5",
                f"root@{pvefw_oob_ip}",
                remote_cmd,
            ],
            capture_output=True,
            text=True,
            timeout=15,
        )
        if res.returncode == 0:
            print(
                f"  [OK] Magic Packet L2 (0x0842) + UDP inviato via relay pve-fw "
                f"({pvefw_oob_ip}/{bridge_iface}) per MAC {mac_str}"
            )
            return True
        print(f"  [ERRORE] Relay SSH via pve-fw fallito: {res.stderr.strip()}", file=sys.stderr)
        return False
    except Exception as e:
        print(f"  [ERRORE] Eccezione durante relay SSH via pve-fw: {e}", file=sys.stderr)
        return False


def send_wol_via_truenas_relay(
    mac_str: str,
    destinations: List[Tuple[str, int]],
    truenas_mgmt_ip: str,
    truenas_oob_ip: str = "192.168.100.50",
    dry_run: bool = False,
) -> bool:
    """Inoltra l'invio WoL in L2 tramite SSH su TrueNAS (enp8s0 in VLAN 99) per esecuzioni da container bridge."""
    clean_mac(mac_str)
    if dry_run:
        for dest_ip, port in destinations:
            print(
                f"  [DRY-RUN] Inoltrerei via SSH relay (olindo@{truenas_mgmt_ip} -> bind {truenas_oob_ip}) "
                f"Magic Packet per MAC {mac_str} a {dest_ip}:{port}"
            )
        return True

    remote_script = (
        "import json, socket, sys; "
        "mac = bytes.fromhex(sys.argv[1].replace(':', '').replace('-', '')); "
        "pkt = b'\\xff' * 6 + mac * 16; "
        "bind_ip = sys.argv[2]; "
        "dests = json.loads(sys.argv[3]); "
        "s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); "
        "s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1); "
        "s.bind((bind_ip, 0)); "
        "[s.sendto(pkt, (ip, int(p))) for ip, p in dests]; "
        "s.close()"
    )
    remote_cmd = (
        f"python3 -c {shlex.quote(remote_script)} "
        f"{shlex.quote(mac_str)} {shlex.quote(truenas_oob_ip)} {shlex.quote(json.dumps(destinations))}"
    )
    try:
        res = subprocess.run(
            [
                "ssh",
                "-o", "BatchMode=yes",
                "-o", "ConnectTimeout=5",
                f"olindo@{truenas_mgmt_ip}",
                remote_cmd,
            ],
            capture_output=True,
            text=True,
            timeout=15,
        )
        if res.returncode == 0:
            for dest_ip, port in destinations:
                print(
                    f"  [OK] Magic Packet inviato via SSH relay (TrueNAS {truenas_oob_ip}) "
                    f"a {dest_ip}:{port} per MAC {mac_str}"
                )
            return True
        print(f"  [ERRORE] Relay SSH via TrueNAS fallito: {res.stderr.strip()}", file=sys.stderr)
        return False
    except Exception as e:
        print(f"  [ERRORE] Eccezione durante relay SSH via TrueNAS: {e}", file=sys.stderr)
        return False


def list_nodes(registry: Dict[str, dict]):
    """Elenca tutti i nodi e relative interfacce WoL censite in rete.json."""
    print("\n📋 REGISTRO TARGET WAKE-ON-LAN HOMELAB (SSoT: rete.json):")
    print("-" * 80)
    for name, info in registry.items():
        print(f"🔹 {name.upper()}: {info['label']}")
        print(f"   - Interfaccia OOB:  {info['primary_interface']} (VLAN {info['vlan']})")
        print(f"   - MAC Target:       {info['mac']}")
        print(f"   - Broadcast:        {info['broadcast']} (porta {info['port']})")
        if info.get("ip_ref"):
            print(f"   - IP OOB:           {info['ip_ref']}")
        if info.get("switch_port"):
            print(f"   - Switch Port:      {info['switch_port']}")
        print("-" * 80)


def main():
    registry, truenas_mgmt_ip = load_wol_config()
    truenas_oob_ip = (registry.get("truenas") or {}).get("ip_ref") or "192.168.100.50"

    parser = argparse.ArgumentParser(
        description="Invio Magic Packet Wake-on-LAN per nodi fisici Homelab su VLAN 99 OOB (SSoT: rete.json)"
    )
    parser.add_argument(
        "node",
        nargs="?",
        choices=list(registry.keys()) + ["all"],
        help=f"Nome del nodo da svegliare ({', '.join(registry.keys())}, oppure 'all')",
    )
    parser.add_argument(
        "--mac",
        help="Invia a un MAC address custom arbitrario invece che a un nodo predefinito",
    )
    parser.add_argument(
        "--broadcast",
        "-b",
        help="Indirizzo IP broadcast di destinazione override (default: broadcast VLAN 99 da rete.json)",
    )
    parser.add_argument(
        "--port",
        "-p",
        type=int,
        default=None,
        help="Porta UDP di destinazione override (default: porta da rete.json, in genere 9; invia anche su 7)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Simula l'invio senza trasmettere pacchetti sulla rete",
    )
    parser.add_argument(
        "--list",
        "-l",
        action="store_true",
        help="Elenca la configurazione WoL dei nodi disponibili da rete.json",
    )

    args = parser.parse_args()

    if args.list or not (args.node or args.mac):
        list_nodes(registry)
        if not (args.node or args.mac):
            sys.exit(0)

    local_iface, local_ip = find_local_oob_interface()

    if args.mac:
        primary_port = args.port or 9
        broadcast = args.broadcast or "192.168.100.255"
        print(f"\n⚡ Risveglio MAC custom: {args.mac}")
        if local_iface:
            success = send_wol_local(args.mac, broadcast, primary_port, local_iface, local_ip, args.dry_run)
        else:
            success = send_wol_via_truenas_relay(
                args.mac, [(broadcast, primary_port)], truenas_mgmt_ip, truenas_oob_ip, args.dry_run
            )
        sys.exit(0 if success else 1)

    target_nodes = list(registry.keys()) if args.node == "all" else [args.node]

    print(f"\n⚡ INVIO WAKE-ON-LAN VLAN 99 OOB ({'SIMULAZIONE' if args.dry_run else 'INVIO REALE'})...")
    if local_iface:
        print(f"ℹ️  Interfaccia OOB locale rilevata: {local_iface} ({local_ip})")
    else:
        print(f"ℹ️  Nessuna interfaccia locale su VLAN 99 ({OOB_SUBNET_PREFIX}x): uso SSH L2 relay via TrueNAS ({truenas_mgmt_ip}) per i nodi PVE.")

    all_ok = True

    for node_name in target_nodes:
        info = registry[node_name]
        target_mac = info["mac"]
        primary_port = args.port or info["port"]
        ports = list(dict.fromkeys([primary_port, 7]))
        dest_ips = [args.broadcast] if args.broadcast else [info["broadcast"], "255.255.255.255"]
        dest_ips = list(dict.fromkeys([ip for ip in dest_ips if ip]))

        print(f"\n➡️  Target: {node_name.upper()} — {info['label']} [{info['primary_interface']}]")

        if node_name == "truenas":
            # TrueNAS RTL8125 (enp7s0) risponde in modo affidabile al Magic Packet L2 raw (0x0842) da pve-fw vmbr0.
            dests = [(ip, p) for ip in dest_ips for p in ports]
            ok_pvefw = send_wol_via_pvefw_relay(target_mac, dests, dry_run=args.dry_run)
            ok_local = False
            if local_iface:
                for ip in dest_ips:
                    for p in ports:
                        if send_wol_local(target_mac, ip, p, local_iface, local_ip, args.dry_run) and ip == dest_ips[0] and p == primary_port:
                            ok_local = True
            if not (ok_pvefw or ok_local):
                all_ok = False
        elif local_iface:
            primary_ok = False
            for ip in dest_ips:
                for p in ports:
                    ok = send_wol_local(target_mac, ip, p, local_iface, local_ip, args.dry_run)
                    if ok and ip == dest_ips[0] and p == primary_port:
                        primary_ok = True
            if not primary_ok:
                all_ok = False
        else:
            dests = [(ip, p) for ip in dest_ips for p in ports]
            ok = send_wol_via_truenas_relay(target_mac, dests, truenas_mgmt_ip, truenas_oob_ip, args.dry_run)
            if not ok:
                all_ok = False

    print("\n🏁 Operazione conclusa.")
    sys.exit(0 if all_ok else 1)


if __name__ == "__main__":
    main()
