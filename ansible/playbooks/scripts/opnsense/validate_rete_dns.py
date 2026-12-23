import json
import re

def get_ip(node):
    # Prioritize VLAN 20 for multihomed nodes (TrueNAS) to avoid asymmetric routing
    if 'client_ip_vlan20' in node: return node['client_ip_vlan20']

    if 'ip' in node: return node['ip']
    if 'management IP' in node: return node['management IP']
    if 'management_ip' in node: return node['management_ip']
    if 'management_ip_vlan10' in node: return node['management_ip_vlan10']

    if 'interfaces' in node:
        for iface in node['interfaces']:
            if 'ip' in iface: return iface['ip']

    if 'ports' in node:
        for port in node['ports']:
            if 'logical_interfaces' in port:
                for log_if in port['logical_interfaces']:
                    if 'subnet' in log_if:
                         return log_if['subnet'].split('/')[0]
    return None

def check_duplicates(file_path, mode='validate'):
    with open(file_path, 'r') as f:
        data = json.load(f)

    records = []

    # 1. Parse all nodes
    for node in data.get('nodi', []):
        ip = get_ip(node)
        if not ip:
            continue

        # Primary ID
        records.append({
            'hostname': node.get('id'),
            'ip': ip,
            'source': f"Node ID: {node.get('id')}"
        })

        # Aliases
        for alias in node.get('aliases', []):
            records.append({
                'hostname': alias,
                'ip': ip,
                'source': f"Alias of {node.get('id')}"
            })

            # Traefik Internal Aliases Logic
            if node.get('id') == 'traefik-lb' and not alias.endswith('-internal'):
                records.append({
                    'hostname': f"{alias}-internal",
                    'ip': ip,
                    'source': f"Auto-Internal Alias of {alias}"
                })

        # DNS Policy: Add Logical Interfaces with `node_id-name` syntax
        for port in node.get('ports', []):
            for log_iface in port.get('logical_interfaces', []):
                log_name = log_iface.get('name', '')
                if log_name and 'ip' in log_iface:
                    log_ip = log_iface['ip']
                    # Skip deprecated opnsense-gw-admin alias
                    if node.get('id') == 'opnsense' and log_name == 'gw-admin':
                        continue
                    if log_ip and log_ip.lower() != 'none':
                        records.append({
                            'hostname': f"{node.get('id')}-{log_name}",
                            'ip': log_ip,
                            'source': f"Logical Interface of {node.get('id')}"
                        })

        # DNS Policy: Add VLAN 99 OOB service ports/interfaces (<dns_alias> or <node_id>-oob)
        # Only emit when the OOB IP differs from the node's primary IP (avoids redundant aliases on opnsense/pve-fw)
        for iface_list_key in ('ports', 'interfaces'):
            for iface in node.get(iface_list_key, []):
                iface_ip = iface.get('ip', '')
                iface_vlan = str(iface.get('vlan', ''))
                if iface_ip and iface_ip != ip and (iface_vlan == '99' or iface_ip.startswith('192.168.100.')):
                    oob_host = iface.get('dns_alias') or f"{node.get('id')}-oob"
                    records.append({
                        'hostname': oob_host,
                        'ip': iface_ip,
                        'source': f"OOB VLAN 99 of {node.get('id')}"
                    })

    # 2. Analyze or Output
    if mode == 'json':
        # Transform for Output
        output_list = []
        for r in records:
            output_list.append({
                'hostname': r['hostname'],
                'domain': 'pindaroli.org',
                'ip': r['ip'],
                'desc': r['source']
            })
        print(json.dumps(output_list, indent=2))
        return output_list

    if mode == 'return':
        return records

    # Debug / Validation Mode
    seen_exact = {} # (host, ip) -> count
    seen_host = {}  # host -> {ip1, ip2}

    issues_found = False

    print(f"--- Scanning {len(records)} generated DNS records from rete.json ---\n")

    for r in records:
        pair = (r['hostname'], r['ip'])
        host = r['hostname']

        # Check Exact Duplicates
        if pair in seen_exact:
            print(f"[DUPLICATE] {host} -> {r['ip']}")
            print(f"  - Source 1: {seen_exact[pair]['source']}")
            print(f"  - Source 2: {r['source']}")
            issues_found = True
        else:
            seen_exact[pair] = r

        # Check Conflicts (Split-Brain)
        if host in seen_host:
            if r['ip'] not in seen_host[host]:
                print(f"[CONFLICT] {host} resolves to multiple IPs:")
                print(f"  - {seen_host[host]}")
                print(f"  - {r['ip']} (Source: {r['source']})")
                issues_found = True
                seen_host[host].add(r['ip'])
        else:
            seen_host[host] = {r['ip']}

    if not issues_found:
        print("✅ No duplicates or conflicts found in rete.json.")

    return []

if __name__ == "__main__":
    import argparse
    import os
    script_dir = os.path.dirname(os.path.abspath(__file__))
    project_root = os.path.abspath(os.path.join(script_dir, '../../../'))
    default_rete = os.environ.get('RETE_JSON_PATH') or os.path.join(project_root, 'rete.json')

    parser = argparse.ArgumentParser()
    parser.add_argument('--file', default=default_rete, help='Path to rete.json')
    parser.add_argument('--json', action='store_true', help='Output results as JSON for Ansible')
    args = parser.parse_args()

    check_duplicates(args.file, mode='json' if args.json else 'validate')
