"""Adoption metrics per namespace: workload hygiene and platform features."""
from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import Any

from . import pods as p
from . import resources as r
from .api import (
    Cluster,
    Item,
    NamespacedItems,
    annotations_of,
    collect,
    count,
    labels_of,
    meta,
    name_of,
    spec,
)
from .models import GVR, AdoptionStat, CliTool

# Labels and annotations GitOps controllers put on the objects they apply.
_GITOPS_LABELS = (
    "argocd.argoproj.io/instance",
    "kustomize.toolkit.fluxcd.io/name",
    "helm.toolkit.fluxcd.io/name",
)
_GITOPS_ANNOTATIONS = ("argocd.argoproj.io/tracking-id",)


def list_pods(cluster: Cluster, namespaces: list[str]) -> NamespacedItems:
    """Active pods per namespace. Cached, so adoption and Istio share one listing."""
    return cluster.list_by_namespace(r.PODS, namespaces, field_selector=p.ACTIVE_FIELD_SELECTOR)


# ---------------------------------------------------------------------------
# Selectors and targets
# ---------------------------------------------------------------------------

def selector_matches(selector: dict[str, Any] | None, labels: dict[str, str]) -> bool:
    """Kubernetes LabelSelector semantics. A null selector matches nothing, {} everything."""
    if selector is None:
        return False
    for key, value in (selector.get("matchLabels") or {}).items():
        if labels.get(key) != value:
            return False
    for expr in selector.get("matchExpressions") or []:
        key, op, values = expr.get("key"), expr.get("operator"), expr.get("values") or []
        if op == "In" and labels.get(key) not in values:
            return False
        if op == "NotIn" and key in labels and labels[key] in values:
            return False
        if op == "Exists" and key not in labels:
            return False
        if op == "DoesNotExist" and key in labels:
            return False
    return True


def _template_labels(workload: Item) -> dict[str, str]:
    return ((spec(workload).get("template") or {}).get("metadata") or {}).get("labels") or {}


def pdb_coverage(workloads: list[Item], pdbs: list[Item]) -> tuple[int, int]:
    """(replicated workloads, of those selected by a PDB). Replicated means replicas > 1."""
    replicated = [w for w in workloads if (spec(w).get("replicas") or 1) > 1]
    selectors = [spec(pdb).get("selector") for pdb in pdbs]
    covered = sum(1 for w in replicated
                  if any(selector_matches(s, _template_labels(w)) for s in selectors))
    return len(replicated), covered


def hpa_targets(hpas: list[Item]) -> set[tuple[str, str]]:
    """(kind, name) of every HPA target."""
    refs = (spec(h).get("scaleTargetRef") or {} for h in hpas)
    return {(ref.get("kind", ""), ref.get("name", "")) for ref in refs}


def is_gitops_managed(item: Item) -> bool:
    labels, annotations = labels_of(item), annotations_of(item)
    return (any(k in labels for k in _GITOPS_LABELS)
            or any(k in annotations for k in _GITOPS_ANNOTATIONS))


def flux_target(item: Item) -> list[str]:
    """Namespace a HelmRelease or Kustomization deploys into."""
    return [spec(item).get("targetNamespace") or meta(item).get("namespace", "")]


def argocd_target(item: Item) -> list[str]:
    """Namespace an Argo CD Application deploys into."""
    destination = spec(item).get("destination") or {}
    return [destination.get("namespace") or meta(item).get("namespace", "")]


# ---------------------------------------------------------------------------
# Collection
# ---------------------------------------------------------------------------

def get_adoption_stats(
    cluster: Cluster,
    namespaces: list[str],
    *,
    probe_ignore: Iterable[str] = p.DEFAULT_PROBE_IGNORE,
) -> list[AdoptionStat]:
    """Adoption metrics per namespace.

    Each resource type is listed once for all namespaces, in parallel. A
    listing that fails makes only the metrics derived from it unknown; the
    namespace keeps its row.
    """
    ns = namespaces

    def by_ns(gvr: GVR, **kw: Any) -> Callable[[], NamespacedItems]:
        return lambda: cluster.list_by_namespace(gvr, ns, **kw)

    def counted(gvr: GVR) -> Callable[[], NamespacedItems]:
        return by_ns(gvr, metadata_only=True)

    calls: dict[str, Callable[[], NamespacedItems]] = {
        "pods": lambda: list_pods(cluster, ns),
        "deployments": by_ns(r.DEPLOYMENTS),
        "statefulsets": by_ns(r.STATEFULSETS),
        "daemonsets": counted(r.DAEMONSETS),
        "cronjobs": counted(r.CRONJOBS),
        "jobs": counted(r.JOBS),
        "pvcs": counted(r.PVCS),
        "service_accounts": counted(r.SERVICE_ACCOUNTS),
        "network_policies": counted(r.NETWORK_POLICIES),
        "quotas": counted(r.RESOURCE_QUOTAS),
        "limit_ranges": counted(r.LIMIT_RANGES),
        "ingresses": counted(r.INGRESSES),
        "gateways": counted(r.GATEWAYS),
        "http_routes": counted(r.HTTP_ROUTES),
        "grpc_routes": counted(r.GRPC_ROUTES),
        "pdbs": by_ns(r.PDBS),
        "hpas": by_ns(r.HPAS),
        "vpas": counted(r.VPAS),
        "keda": counted(r.KEDA_SCALED_OBJECTS),
        "helm_releases": by_ns(r.HELM_RELEASES, group_by=flux_target),
        "kustomizations": by_ns(r.KUSTOMIZATIONS, group_by=flux_target),
        "argocd_apps": by_ns(r.ARGOCD_APPLICATIONS, group_by=argocd_target),
    }
    if cluster.backend == CliTool.oc:
        calls["routes"] = counted(r.OC_ROUTES)
        calls["dcs"] = counted(r.OC_DEPLOYMENTCONFIGS)
    lists = cluster.gather(calls)
    ignore = frozenset(probe_ignore)
    return [_namespace_stat(name, lists, ignore) for name in namespaces]


def _namespace_stat(ns: str, lists: dict[str, NamespacedItems],
                    ignore: frozenset[str]) -> AdoptionStat:
    stat = AdoptionStat(namespace=ns)
    errors = stat.fetch_errors

    def c(metric: str, *keys: str) -> int | None:
        return collect(errors, metric, count, ns, *(lists[k] for k in keys))

    def has(metric: str, key: str) -> bool | None:
        n = c(metric, key)
        return None if n is None else n > 0

    # Pods
    pod_items = collect(errors, "pod_count", lists["pods"].get, ns)
    if pod_items is not None:
        active = [pod for pod in pod_items if p.is_active(pod)]
        probed = [pod for pod in active if p.probe_containers(pod, ignore)]
        stat.pod_count = len(active)
        stat.pods_with_requests = sum(1 for pod in active if p.has_requests(pod))
        stat.pods_with_memory_limit = sum(1 for pod in active if p.has_memory_limit(pod))
        stat.pods_with_cpu_limit = sum(1 for pod in active if p.has_cpu_limit(pod))
        stat.probe_pod_count = len(probed)
        stat.pods_with_probes = sum(1 for pod in probed if p.has_probes(pod, ignore))

    stat.has_network_policy = has("has_network_policy", "network_policies")
    stat.has_resource_quota = has("has_resource_quota", "quotas")
    stat.has_limit_range = has("has_limit_range", "limit_ranges")

    stat.deployment_count = c("deployment_count", "deployments")
    stat.statefulset_count = c("statefulset_count", "statefulsets")
    stat.daemonset_count = c("daemonset_count", "daemonsets")
    stat.cronjob_count = c("cronjob_count", "cronjobs")
    stat.job_count = c("job_count", "jobs")
    stat.pvc_count = c("pvc_count", "pvcs")
    stat.serviceaccount_count = c("serviceaccount_count", "service_accounts")
    stat.ingress_count = c("ingress_count", "ingresses")
    stat.gateway_count = c("gateway_count", "gateways")
    stat.gateway_route_count = c("gateway_route_count", "http_routes", "grpc_routes")
    stat.pdb_count = c("pdb_count", "pdbs")
    stat.vpa_count = c("vpa_count", "vpas")
    stat.keda_count = c("keda_count", "keda")
    stat.flux_resources = c("flux_resources", "helm_releases", "kustomizations")
    stat.argocd_resources = c("argocd_resources", "argocd_apps")
    if "routes" in lists:
        stat.route_count = c("route_count", "routes")
        stat.deploymentconfig_count = c("deploymentconfig_count", "dcs")

    # Derived from workloads; unknown if a listing they need failed.
    def workloads(*keys: str) -> list[Item]:
        return [item for k in keys for item in lists[k].get(ns)]

    def scaled() -> int:
        targets = hpa_targets(lists["hpas"].get(ns))
        own = {("Deployment", name_of(w)) for w in lists["deployments"].get(ns)}
        own |= {("StatefulSet", name_of(w)) for w in lists["statefulsets"].get(ns)}
        return len(targets & own)

    def coverage() -> tuple[int, int]:
        return pdb_coverage(workloads("deployments", "statefulsets"), lists["pdbs"].get(ns))

    def gitops() -> tuple[int, int]:
        items = workloads("deployments", "statefulsets")
        daemonsets = lists["daemonsets"].get(ns)  # metadata only, labels included
        return len(items) + len(daemonsets), sum(
            1 for w in [*items, *daemonsets] if is_gitops_managed(w))

    stat.hpa_count = collect(errors, "hpa_count", scaled)
    if (cov := collect(errors, "pdb_coverage", coverage)) is not None:
        stat.replicated_workloads, stat.pdb_covered_workloads = cov
    if (g := collect(errors, "gitops_workloads", gitops)) is not None:
        stat.workload_count, stat.gitops_workloads = g
    return stat

