#!/usr/bin/env python3
"""
Synchronize Alertmanager silences dynamically according to homelab power mode.

Modes:
  - off:  Core H24 only (silence talos-pve1/2, talos-truenas, full & eco workloads, truenas host alerts)
  - eco:  Core H24 + TrueNAS ECO (silence talos-pve1/2 and full workloads)
  - full: Remove all silences createdBy == "lab-mode-automation"

Uses an ephemeral local `kubectl proxy` against Kubernetes Pod Proxy:
  /api/v1/namespaces/monitoring/pods/http:vmalertmanager-vm-0:9093/proxy/api/v2/
  - GET    .../silences
  - POST   .../silences
  - DELETE .../silence/<id>  (singular!)

Exit code contract:
  - 0 on success (including WARNINGs about ambiguous/unclassified workloads)
  - non-zero only on fatal API/CLI errors
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.request
from typing import Any

CREATED_BY = "lab-mode-automation"
AM_PROXY_PREFIX = (
    "/api/v1/namespaces/monitoring/pods/http:vmalertmanager-vm-0:9093/proxy/api/v2"
)

MULTI_TIER_DAEMONSETS: set[tuple[str, str]] = {
    ("metallb-system", "metallb-speaker"),
    ("monitoring", "vector-agent"),
    ("monitoring", "victoria-monitoring-prometheus-node-exporter"),
}

ALL_NODE_DAEMONSETS: set[tuple[str, str]] = {
    ("kube-system", "csi-nfs-node"),
    ("kube-system", "kube-flannel"),
    ("kube-system", "kube-proxy"),
}

# Known CNPG standby/eco pod regex patterns per mode
CNPG_SILENCE_PODS_BY_CLUSTER: dict[str, tuple[str, str]] = {
    # cluster_name -> (tier_of_silenced_pods, anchored_pod_regex)
    # postgres-main keeps primary (-10) on talos-fw; -11/-12 live on pve1/pve2 (full)
    "postgres-main": ("full", r"^postgres-main-(11|12)$"),
    # postgres-bitmagnet runs on talos-truenas (eco)
    "postgres-bitmagnet": ("eco", r"^postgres-bitmagnet-\d+$"),
}


def run_kubectl_json(args: list[str]) -> dict[str, Any]:
    env = dict(os.environ)
    env.setdefault("KUBECONFIG", os.path.expanduser("~/.kube/config"))
    proc = subprocess.run(
        ["kubectl", *args, "-o", "json"],
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    return json.loads(proc.stdout)


def classify_tier(
    node_selector: dict[str, str],
    tolerations: list[dict[str, Any]],
    *,
    kind: str,
    namespace: str,
    name: str,
) -> tuple[str, str | None]:
    """
    Return (tier, warning_message).
    tier in {"h24", "eco", "full", "multi", "ambiguous"}
    """
    if kind == "DaemonSet" and (namespace, name) in MULTI_TIER_DAEMONSETS:
        return "multi", None
    if kind == "DaemonSet" and (namespace, name) in ALL_NODE_DAEMONSETS:
        return "multi", None

    has_h24_tol = any(
        t.get("key") == "tier" and t.get("value") == "h24" for t in tolerations
    )
    has_eco_tol = any(
        t.get("key") == "tier" and t.get("value") == "eco" for t in tolerations
    )
    has_exists_all = any(
        not t.get("key") and t.get("operator") == "Exists" for t in tolerations
    )
    host = node_selector.get("kubernetes.io/hostname", "")
    tier_sel = node_selector.get("tier", "")

    # CoreDNS (both h24 + eco tolerations, no fixed hostname) runs in all modes
    if has_h24_tol and has_eco_tol and not host:
        return "multi", None

    if has_h24_tol and has_eco_tol and host:
        return (
            "ambiguous",
            f"{kind} {namespace}/{name} has both tier=h24 and tier=eco tolerations with hostname={host}",
        )

    if host == "talos-fw" or (has_h24_tol and not has_eco_tol and tier_sel != "eco"):
        return "h24", None

    if host == "talos-truenas" or tier_sel == "eco" or (has_eco_tol and not has_h24_tol):
        return "eco", None

    if has_exists_all:
        return (
            "ambiguous",
            f"{kind} {namespace}/{name} has wildcard Exists toleration without explicit tier classification",
        )

    return "full", None


def matcher(name: str, value: str, *, is_regex: bool = False) -> dict[str, Any]:
    return {
        "name": name,
        "value": value,
        "isRegex": is_regex,
        "isEqual": True,
    }


def make_silence(
    matchers: list[dict[str, Any]],
    comment: str,
    now: dt.datetime,
    days: int = 365,
) -> dict[str, Any]:
    return {
        "matchers": matchers,
        "startsAt": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "endsAt": (now + dt.timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "createdBy": CREATED_BY,
        "comment": comment,
    }


def discover_workloads(
    *,
    synthetic_warning: bool = False,
) -> tuple[dict[str, Any], list[str]]:
    """Discover cluster workloads and classify by tier."""
    warnings: list[str] = []
    buckets: dict[str, dict[str, list[tuple[str, str]]]] = {
        "full": {"Deployment": [], "StatefulSet": [], "CronJob": [], "CNPG": [], "PDB": []},
        "eco": {"Deployment": [], "StatefulSet": [], "CronJob": [], "CNPG": [], "PDB": []},
    }

    for kind, resource in [
        ("Deployment", "deployments"),
        ("StatefulSet", "statefulsets"),
        ("DaemonSet", "daemonsets"),
    ]:
        items = run_kubectl_json(["get", resource, "-A"]).get("items", [])
        for obj in items:
            ns = obj["metadata"]["namespace"]
            name = obj["metadata"]["name"]
            tpl = obj.get("spec", {}).get("template", {}).get("spec", {})
            ns_sel = tpl.get("nodeSelector") or {}
            tols = tpl.get("tolerations") or []
            tier, warn = classify_tier(ns_sel, tols, kind=kind, namespace=ns, name=name)
            if warn:
                warnings.append(warn)
            if tier in buckets and kind in buckets[tier]:
                buckets[tier][kind].append((ns, name))

    # CronJobs (only active/unsuspended ones matter, but classify all for determinism)
    cjs = run_kubectl_json(["get", "cronjobs", "-A"]).get("items", [])
    for obj in cjs:
        ns = obj["metadata"]["namespace"]
        name = obj["metadata"]["name"]
        if obj.get("spec", {}).get("suspend"):
            continue
        tpl = (
            obj.get("spec", {})
            .get("jobTemplate", {})
            .get("spec", {})
            .get("template", {})
            .get("spec", {})
        )
        ns_sel = tpl.get("nodeSelector") or {}
        tols = tpl.get("tolerations") or []
        tier, warn = classify_tier(ns_sel, tols, kind="CronJob", namespace=ns, name=name)
        if warn:
            warnings.append(warn)
        if tier in buckets:
            buckets[tier]["CronJob"].append((ns, name))

    # CNPG Clusters
    try:
        cnpg_items = run_kubectl_json(["get", "clusters.postgresql.cnpg.io", "-A"]).get(
            "items", []
        )
    except subprocess.CalledProcessError:
        cnpg_items = []
        warnings.append("Could not list postgresql.cnpg.io/v1 Clusters")

    for obj in cnpg_items:
        ns = obj["metadata"]["namespace"]
        name = obj["metadata"]["name"]
        if name in CNPG_SILENCE_PODS_BY_CLUSTER:
            tier, pod_re = CNPG_SILENCE_PODS_BY_CLUSTER[name]
            buckets[tier]["CNPG"].append((ns, pod_re))
        else:
            aff = obj.get("spec", {}).get("affinity") or {}
            tier, warn = classify_tier(
                aff.get("nodeSelector") or {},
                aff.get("tolerations") or [],
                kind="CNPGCluster",
                namespace=ns,
                name=name,
            )
            if warn:
                warnings.append(warn)
            if tier in buckets:
                buckets[tier]["CNPG"].append((ns, rf"^{re.escape(name)}-\d+$"))

    # PDBs tied to silenced tiers
    pdbs = run_kubectl_json(["get", "poddisruptionbudgets", "-A"]).get("items", [])
    full_namespaces = {ns for ns, _ in buckets["full"]["Deployment"] + buckets["full"]["StatefulSet"]}
    for obj in pdbs:
        ns = obj["metadata"]["namespace"]
        name = obj["metadata"]["name"]
        if name == "postgres-main" or ns in full_namespaces:
            buckets["full"]["PDB"].append((ns, name))
        elif name.startswith("postgres-bitmagnet"):
            buckets["eco"]["PDB"].append((ns, name))

    if synthetic_warning:
        _, syn_warn = classify_tier(
            {},
            [{"operator": "Exists"}],
            kind="Deployment",
            namespace="synthetic",
            name="unclassified-test",
        )
        if syn_warn:
            warnings.append(syn_warn)

    return buckets, warnings


def build_desired_silences(mode: str, buckets: dict[str, Any]) -> list[dict[str, Any]]:
    if mode == "full":
        return []

    now = dt.datetime.now(dt.timezone.utc)
    silences: list[dict[str, Any]] = []
    tiers_to_silence = ["full"] if mode == "eco" else ["full", "eco"]

    # 1. Node schema
    offline_nodes = ["talos-pve1", "talos-pve2"]
    if mode == "off":
        offline_nodes.append("talos-truenas")
    node_re = "^(" + "|".join(re.escape(n) for n in offline_nodes) + ")$"
    silences.append(
        make_silence(
            [
                matcher(
                    "alertname",
                    "^(KubeNodeUnreachable|KubeNodeNotReady|KubeletDown)$",
                    is_regex=True,
                ),
                matcher("node", node_re, is_regex=True),
            ],
            f"[{mode.upper()}] Offline worker/storage nodes",
            now,
        )
    )

    # 2. TargetDown job schema
    offline_jobs = ["kubelet", "node-exporter", "pve-nodes"]
    if mode == "off":
        offline_jobs.extend(["cadvisor-truenas", "node-exporter-truenas"])
    job_re = "^(" + "|".join(re.escape(j) for j in offline_jobs) + ")$"
    silences.append(
        make_silence(
            [
                matcher("alertname", "TargetDown"),
                matcher("job", job_re, is_regex=True),
            ],
            f"[{mode.upper()}] Expected offline scrape targets (TargetDown)",
            now,
        )
    )

    # 2b. vmagent-vm scrape/log noise from offline nodes in eco/off
    silences.append(
        make_silence(
            [
                matcher("alertname", "^(TooManyScrapeErrors|TooManyLogs)$", is_regex=True),
                matcher("job", "vmagent-vm"),
            ],
            f"[{mode.upper()}] vmagent-vm scrape errors/logs from offline nodes",
            now,
        )
    )

    # 3. TrueNAS host alerts (OFF only)
    if mode == "off":
        silences.append(
            make_silence(
                [matcher("host", "truenas")],
                "[OFF] TrueNAS bare metal powered off",
                now,
            )
        )

    # 4. All-node DaemonSets schema (daemonset label) + pod prefix regex
    all_node_ds_names = sorted({name for _, name in ALL_NODE_DAEMONSETS})
    ds_re = "^(" + "|".join(re.escape(n) for n in all_node_ds_names) + ")$"
    silences.append(
        make_silence(
            [
                matcher(
                    "alertname",
                    "^(KubeDaemonSetRolloutStuck|KubeDaemonSetNotScheduled|KubeDaemonSetMisScheduled)$",
                    is_regex=True,
                ),
                matcher("daemonset", ds_re, is_regex=True),
            ],
            f"[{mode.upper()}] All-node DaemonSets on offline nodes",
            now,
        )
    )
    ds_pod_re = "^(" + "|".join(re.escape(n) for n in all_node_ds_names) + ")-[a-z0-9]+$"
    silences.append(
        make_silence(
            [
                matcher(
                    "alertname",
                    "^(KubePodNotReady|KubePodCrashLooping|KubeContainerWaiting|CustomPodCrashLooping)$",
                    is_regex=True,
                ),
                matcher("pod", ds_pod_re, is_regex=True),
            ],
            f"[{mode.upper()}] All-node DaemonSet pods on offline nodes",
            now,
        )
    )

    # 5. Per-schema silences for Deployment, StatefulSet, CronJob, CNPG, PDB, Pods
    deploys: list[str] = []
    stss: list[str] = []
    cronjobs: list[str] = []
    pod_patterns: list[str] = []
    pdbs: list[str] = []

    for tier in tiers_to_silence:
        for _, name in buckets[tier]["Deployment"]:
            deploys.append(name)
            pod_patterns.append(rf"{re.escape(name)}-[a-z0-9]+-[a-z0-9]+")
        for _, name in buckets[tier]["StatefulSet"]:
            stss.append(name)
            pod_patterns.append(rf"{re.escape(name)}-\d+")
        for _, name in buckets[tier]["CronJob"]:
            cronjobs.append(name)
            pod_patterns.append(rf"{re.escape(name)}-[0-9]+-[a-z0-9]+")
        for _, pod_re in buckets[tier]["CNPG"]:
            # Strip outer ^ $ when merging into anchored alternation
            inner = pod_re.lstrip("^").rstrip("$")
            pod_patterns.append(inner)
        for _, name in buckets[tier]["PDB"]:
            pdbs.append(name)

    deploys = sorted(set(deploys))
    stss = sorted(set(stss))
    cronjobs = sorted(set(cronjobs))
    pod_patterns = sorted(set(pod_patterns))
    pdbs = sorted(set(pdbs))

    if deploys:
        silences.append(
            make_silence(
                [
                    matcher("alertname", "KubeDeploymentReplicasMismatch"),
                    matcher("deployment", "^(" + "|".join(re.escape(n) for n in deploys) + ")$", is_regex=True),
                ],
                f"[{mode.upper()}] Deployments offline in {', '.join(tiers_to_silence)}",
                now,
            )
        )

    if stss:
        silences.append(
            make_silence(
                [
                    matcher("alertname", "KubeStatefulSetReplicasMismatch"),
                    matcher("statefulset", "^(" + "|".join(re.escape(n) for n in stss) + ")$", is_regex=True),
                ],
                f"[{mode.upper()}] StatefulSets offline in {', '.join(tiers_to_silence)}",
                now,
            )
        )

    if cronjobs:
        silences.append(
            make_silence(
                [
                    matcher("alertname", "^(KubeJobNotCompleted|KubeJobFailed)$", is_regex=True),
                    matcher("job_name", "^(" + "|".join(re.escape(n) for n in cronjobs) + ")-[0-9]+$", is_regex=True),
                ],
                f"[{mode.upper()}] CronJob jobs offline in {', '.join(tiers_to_silence)}",
                now,
            )
        )

    if pod_patterns:
        silences.append(
            make_silence(
                [
                    matcher(
                        "alertname",
                        "^(KubePodNotReady|KubePodCrashLooping|KubeContainerWaiting|CustomPodCrashLooping)$",
                        is_regex=True,
                    ),
                    matcher("pod", "^(" + "|".join(pod_patterns) + ")$", is_regex=True),
                ],
                f"[{mode.upper()}] Pods offline in {', '.join(tiers_to_silence)}",
                now,
            )
        )

    if pdbs:
        silences.append(
            make_silence(
                [
                    matcher("alertname", "KubePdbNotEnoughHealthyPods"),
                    matcher("poddisruptionbudget", "^(" + "|".join(re.escape(n) for n in pdbs) + ")$", is_regex=True),
                ],
                f"[{mode.upper()}] PDBs with expected reduced replicas",
                now,
            )
        )

    # metrics-server is tier=full -> silence KubeAggregatedAPIDown in eco/off
    if "metrics-server" in deploys:
        silences.append(
            make_silence(
                [matcher("alertname", "KubeAggregatedAPIDown")],
                f"[{mode.upper()}] metrics-server offline (KubeAggregatedAPIDown)",
                now,
            )
        )

    # ScrapePoolHasNoTargets for offline full/eco VMServiceScrapes (e.g. radarr, lidarr, velero)
    if deploys:
        sj_re = "^serviceScrape/[^/]+/(" + "|".join(re.escape(n) for n in deploys) + ")(-metrics)?/0$"
        silences.append(
            make_silence(
                [
                    matcher("alertname", "ScrapePoolHasNoTargets"),
                    matcher("scrape_job", sj_re, is_regex=True),
                ],
                f"[{mode.upper()}] Empty scrape pools for offline workloads",
                now,
            )
        )

    return silences


class AlertmanagerProxyClient:
    """Thin HTTP client over an ephemeral `kubectl proxy --port=0`."""

    def __init__(self) -> None:
        self._proc: subprocess.Popen[str] | None = None
        self.base_url: str = ""

    def __enter__(self) -> "AlertmanagerProxyClient":
        env = dict(os.environ)
        env.setdefault("KUBECONFIG", os.path.expanduser("~/.kube/config"))
        self._proc = subprocess.Popen(
            ["kubectl", "proxy", "--port=0"],
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        assert self._proc.stdout is not None
        line = self._proc.stdout.readline().strip()
        m = re.search(r"127\.0\.0\.1:(\d+)", line)
        if not m:
            err = self._proc.stderr.read() if self._proc.stderr else ""
            self._cleanup()
            raise RuntimeError(f"Failed to start kubectl proxy: stdout={line!r} stderr={err!r}")
        port = m.group(1)
        self.base_url = f"http://127.0.0.1:{port}{AM_PROXY_PREFIX}"
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self._cleanup()

    def _cleanup(self) -> None:
        if self._proc is not None:
            self._proc.terminate()
            try:
                self._proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self._proc.kill()
            self._proc = None

    def _req(self, method: str, path: str, payload: Any | None = None) -> Any:
        url = f"{self.base_url}{path}"
        headers = {"Accept": "application/json"}
        data: bytes | None = None
        if payload is not None:
            data = json.dumps(payload).encode("utf-8")
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                raw = resp.read().decode("utf-8")
                return json.loads(raw) if raw else {}
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace")
            raise RuntimeError(f"HTTP {exc.code} {method} {path}: {body}") from exc

    def list_silences(self) -> list[dict[str, Any]]:
        res = self._req("GET", "/silences")
        return res if isinstance(res, list) else []

    def create_silence(self, silence: dict[str, Any]) -> str:
        res = self._req("POST", "/silences", silence)
        return str(res.get("silenceID", ""))

    def delete_silence(self, silence_id: str) -> None:
        # Alertmanager API v2 uses singular /silence/<id> for DELETE!
        self._req("DELETE", f"/silence/{silence_id}")


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Sync Alertmanager silences for homelab power mode (off/eco/full)."
    )
    parser.add_argument("--mode", required=True, choices=["off", "eco", "full"])
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument(
        "--test-synthetic-warning",
        action="store_true",
        help="Inject a synthetic ambiguous workload to verify WARNING + exit 0 behavior",
    )
    args = parser.parse_args()

    buckets, warnings = discover_workloads(
        synthetic_warning=args.test_synthetic_warning
    )
    for w in warnings:
        print(f"WARNING: {w}", file=sys.stderr)

    desired = build_desired_silences(args.mode, buckets)

    print(
        f"[sync_alertmanager_silences] mode={args.mode.upper()} dry_run={args.dry_run} "
        f"desired_silences={len(desired)} warnings={len(warnings)}"
    )
    for idx, sil in enumerate(desired, 1):
        m_summary = ", ".join(
            f"{m['name']}{'=~' if m['isRegex'] else '='}{m['value']}"
            for m in sil["matchers"]
        )
        print(f"  [{idx}] {sil['comment']} | {m_summary}")

    if args.dry_run:
        return 0

    with AlertmanagerProxyClient() as am:
        existing = am.list_silences()
        managed = [
            s
            for s in existing
            if s.get("createdBy") == CREATED_BY
            and s.get("status", {}).get("state") in ("active", "pending")
        ]
        print(f"[sync_alertmanager_silences] deleting {len(managed)} existing managed silence(s)")
        for s in managed:
            sid = s["id"]
            am.delete_silence(sid)

        created_ids: list[str] = []
        for sil in desired:
            sid = am.create_silence(sil)
            created_ids.append(sid)
        print(f"[sync_alertmanager_silences] created {len(created_ids)} silence(s)")

    return 0


if __name__ == "__main__":
    sys.exit(main())
