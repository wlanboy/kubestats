"""CSV serialization of report data.

Values that could not be fetched are None and become empty cells, so they
cannot be mistaken for a real 0. The fetch_errors column says why.
"""
from __future__ import annotations

import csv
import io
from typing import Any

from .models import AdoptionStat, CRDStat, IstioNamespaceStat, ServiceEntryReport
from .summary import Figure


def _errors(errors: dict[str, str]) -> str:
    return "; ".join(f"{key}: {reason}" for key, reason in sorted(errors.items()))


def _write(fields: list[str], rows: list[dict[str, Any]]) -> str:
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=fields, extrasaction="ignore")
    writer.writeheader()
    writer.writerows(rows)
    return buf.getvalue()


def _rows(stats: list[Any], fields: list[str]) -> str:
    """One row per stat, one attribute per field, plus the fetch_errors column."""
    return _write([*fields, "fetch_errors"], [
        {**{f: getattr(s, f) for f in fields}, "fetch_errors": _errors(s.fetch_errors)}
        for s in stats
    ])


def render_crds(stats: list[CRDStat], total_namespaces: int) -> str:
    fields = ["name", "group", "kind", "plural", "version", "namespaced",
              "namespace_count", "total_namespaces", "total_instances", "adoption_pct",
              "fetch_errors"]
    return _write(fields, [{
        "name": s.name,
        "group": s.group,
        "kind": s.kind,
        "plural": s.plural,
        "version": s.version,
        "namespaced": s.namespaced,
        # empty for cluster-scoped CRDs: they do not live in a namespace
        "namespace_count": s.namespace_count,
        "total_namespaces": total_namespaces,
        "total_instances": s.total_instances,
        "adoption_pct": s.adoption_pct(total_namespaces),
        # namespaces whose count is unknown; the totals are lower bounds then
        "fetch_errors": _errors(s.fetch_errors),
    } for s in stats])


ADOPTION_FIELDS = [
    "namespace", "pod_count", "pods_with_requests", "pods_with_memory_limit",
    "pods_with_cpu_limit", "probe_pod_count", "pods_with_probes",
    "has_network_policy", "has_resource_quota", "has_limit_range",
    "deployment_count", "statefulset_count", "daemonset_count", "cronjob_count", "job_count",
    "pvc_count", "serviceaccount_count",
    "pdb_count", "replicated_workloads", "pdb_covered_workloads",
    "hpa_count", "keda_count", "vpa_count",
    "ingress_count", "gateway_count", "gateway_route_count",
    "flux_resources", "argocd_resources", "workload_count", "gitops_workloads",
    "route_count", "deploymentconfig_count",
]


def render_adoption(stats: list[AdoptionStat]) -> str:
    return _rows(stats, ADOPTION_FIELDS)


def render_istio(stats: list[IstioNamespaceStat]) -> str:
    fields = ["namespace", "injection_enabled", "injection_mode",
              "pod_count", "mesh_eligible_pods", "sidecar_count", "ambient_count",
              "coverage_pct", "gateway_pod_count", "opt_out_count", "missing_sidecar_count",
              "proxy_versions",
              "virtual_services", "destination_rules", "gateways",
              "service_entries", "workload_entries", "sidecars", "envoy_filters", "telemetries",
              "peer_authentications", "authorization_policies", "request_authentications",
              "mtls_mode", "mtls_overrides"]
    return _write([*fields, "fetch_errors"], [{
        **{f: getattr(s, f) for f in fields},
        "proxy_versions": "; ".join(s.proxy_versions),
        "fetch_errors": _errors(s.fetch_errors),
    } for s in stats])


def render_istio_traffic(stats: list[IstioNamespaceStat]) -> str:
    return _rows(stats, [
        "namespace", "virtual_services", "destination_rules", "gateways",
        "service_entries", "workload_entries", "sidecars", "envoy_filters", "telemetries",
    ])


def render_istio_policies(stats: list[IstioNamespaceStat]) -> str:
    return _rows(stats, [
        "namespace", "peer_authentications", "authorization_policies",
        "request_authentications", "mtls_mode", "mtls_overrides",
    ])


def render_service_entries(report: ServiceEntryReport) -> str:
    fields = ["namespace", "name", "hosts", "resolution", "ports"]
    return _write(fields, [{
        "namespace": e.namespace,
        "name": e.name,
        "hosts": "; ".join(e.hosts),
        "resolution": e.resolution,
        "ports": "; ".join(e.ports),
    } for e in report.entries])


def render_summary(figures: list[Figure]) -> str:
    return _write(["area", "metric", "part", "total", "unit", "pct"], [{
        "area": f.area, "metric": f.metric, "part": f.part, "total": f.total,
        "unit": f.unit, "pct": f.pct,
    } for f in figures])
