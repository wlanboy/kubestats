"""Istio service mesh usage per namespace."""
from __future__ import annotations

from typing import Any

from . import pods as p
from . import resources as r
from .adoption import list_pods
from .api import Cluster, FetchError, Item, collect, count, name_of, spec
from .models import (
    GVR,
    IstioNamespaceStat,
    NamespaceInfo,
    ServiceEntryReport,
    ServiceEntryStat,
)

DEFAULT_MESH_ROOT_NAMESPACE = "istio-system"

# IstioNamespaceStat field -> resource counted for it
COUNTED: dict[str, GVR] = {
    "virtual_services": r.VIRTUAL_SERVICES,
    "destination_rules": r.DESTINATION_RULES,
    "gateways": r.ISTIO_GATEWAYS,
    "service_entries": r.SERVICE_ENTRIES,
    "workload_entries": r.WORKLOAD_ENTRIES,
    "sidecars": r.SIDECARS,
    "envoy_filters": r.ENVOY_FILTERS,
    "telemetries": r.TELEMETRIES,
    "authorization_policies": r.AUTHORIZATION_POLICIES,
    "request_authentications": r.REQUEST_AUTHENTICATIONS,
}


def injection_mode(labels: dict[str, str]) -> str:
    """How the namespace joins the mesh, following Istio's label precedence."""
    injection = labels.get("istio-injection")
    if injection == "disabled":
        return "disabled"
    if injection == "enabled":
        return "sidecar"
    if revision := labels.get("istio.io/rev"):
        return f"rev={revision}"
    if labels.get("istio.io/dataplane-mode") == "ambient":
        return "ambient"
    return "none"


# ---------------------------------------------------------------------------
# mTLS
# ---------------------------------------------------------------------------

def namespace_wide_mtls(items: list[Item]) -> str | None:
    """Mode of the PeerAuthentication without workload selector; None if absent or UNSET."""
    for item in items:
        s = spec(item)
        if not s.get("selector"):
            mode = (s.get("mtls") or {}).get("mode")
            return mode if mode and mode != "UNSET" else None
    return None


def mtls_overrides(items: list[Item]) -> int:
    """PeerAuthentications that deviate per workload or per port."""
    return sum(1 for item in items
               if spec(item).get("selector") or spec(item).get("portLevelMtls"))


def resolve_mtls(items: list[Item], mesh_mode: str | None) -> str:
    """The namespace's own policy wins; otherwise the mesh-wide one, marked "(mesh)"."""
    if own := namespace_wide_mtls(items):
        return own
    if mesh_mode:
        return f"{mesh_mode} (mesh)"
    return "none"


# ---------------------------------------------------------------------------
# Collection
# ---------------------------------------------------------------------------

def _pod_metrics(stat: IstioNamespaceStat, pods: list[Item]) -> None:
    active = [pod for pod in pods if p.is_active(pod)]
    eligible = [pod for pod in active if p.is_mesh_eligible(pod)]
    stat.pod_count = len(active)
    stat.mesh_eligible_pods = len(eligible)
    stat.sidecar_count = sum(1 for pod in eligible if p.has_sidecar(pod))
    stat.ambient_count = sum(1 for pod in eligible
                             if p.is_ambient(pod) and not p.has_sidecar(pod))
    stat.gateway_pod_count = sum(1 for pod in active if p.is_istio_gateway(pod))
    stat.opt_out_count = sum(1 for pod in eligible if p.is_opted_out(pod))
    unmeshed = [pod for pod in eligible
                if not p.has_sidecar(pod) and not p.is_ambient(pod) and not p.is_opted_out(pod)]
    stat.missing_sidecar_count = len(unmeshed) if stat.injection_enabled else 0
    stat.proxy_versions = sorted({v for pod in active if (v := p.proxy_version(pod))})


def get_istio_stats(
    cluster: Cluster,
    namespace_infos: list[NamespaceInfo],
    *,
    mesh_root_namespace: str = DEFAULT_MESH_ROOT_NAMESPACE,
) -> list[IstioNamespaceStat]:
    """Istio usage per namespace. Pods are shared with the adoption report via the cache."""
    names = [ns.name for ns in namespace_infos]

    def mesh_policy() -> str | None:
        """The PeerAuthentication without selector in the root namespace applies mesh-wide."""
        listing = cluster.list_by_namespace(r.PEER_AUTHENTICATIONS, [mesh_root_namespace])
        return namespace_wide_mtls(listing.get(mesh_root_namespace))

    calls: dict[str, Any] = {
        "pods": lambda: list_pods(cluster, names),
        "peer_auths": lambda: cluster.list_by_namespace(r.PEER_AUTHENTICATIONS, names),
        **{metric: (lambda gvr=gvr: cluster.list_by_namespace(gvr, names, metadata_only=True))
           for metric, gvr in COUNTED.items()},
    }
    lists = cluster.gather(calls)
    mesh_errors: dict[str, str] = {}
    mesh_mode = collect(mesh_errors, "mesh", mesh_policy)
    mesh_error = (f"mesh-wide policy in {mesh_root_namespace}: {mesh_errors['mesh']}"
                  if mesh_errors else None)

    stats: list[IstioNamespaceStat] = []
    for ns_info in namespace_infos:
        ns = ns_info.name
        stat = IstioNamespaceStat(namespace=ns, injection_mode=injection_mode(ns_info.labels))
        errors = stat.fetch_errors

        if (pods := collect(errors, "pod_count", lists["pods"].get, ns)) is not None:
            _pod_metrics(stat, pods)

        for metric in COUNTED:
            setattr(stat, metric, collect(errors, metric, count, ns, lists[metric]))

        peer_auths = collect(errors, "peer_authentications", lists["peer_auths"].get, ns)
        if peer_auths is not None:
            stat.peer_authentications = len(peer_auths)
            stat.mtls_overrides = mtls_overrides(peer_auths)
            if namespace_wide_mtls(peer_auths) is None and mesh_error:
                errors["mtls_mode"] = mesh_error
            else:
                stat.mtls_mode = resolve_mtls(peer_auths, mesh_mode)
        stats.append(stat)
    return stats


# ---------------------------------------------------------------------------
# Service entries (external services)
# ---------------------------------------------------------------------------

def get_service_entries(cluster: Cluster, namespaces: list[str]) -> ServiceEntryReport:
    listing = cluster.list_by_namespace(r.SERVICE_ENTRIES, namespaces)
    report = ServiceEntryReport()
    for ns in namespaces:
        try:
            items = listing.get(ns)
        except FetchError as e:
            report.fetch_errors[ns] = str(e)
            continue
        for item in sorted(items, key=name_of):
            s = spec(item)
            report.entries.append(ServiceEntryStat(
                namespace=ns,
                name=name_of(item),
                hosts=list(s.get("hosts") or []),
                resolution=s.get("resolution", "NONE"),
                ports=[f"{port.get('number')}/{port.get('protocol', 'TCP')}"
                       for port in s.get("ports") or []],
            ))
    return report
