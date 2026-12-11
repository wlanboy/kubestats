"""Cluster-wide key figures and per-column totals across namespaces."""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from .models import AdoptionStat, IstioNamespaceStat, ratio


def total(values: Iterable[int | None]) -> int | None:
    """Sum of known values; None if any value is unknown."""
    result = 0
    for v in values:
        if v is None:
            return None
        result += v
    return result


def count_true(values: Iterable[bool | None]) -> int | None:
    """How many are True; None if any value is unknown."""
    return total(None if v is None else int(v) for v in values)


@dataclass
class Figure:
    """One key figure: part of total, e.g. 120 of 150 pods set requests."""
    area: str
    metric: str
    part: int | None
    total: int | None
    unit: str

    @property
    def pct(self) -> float | None:
        return ratio(self.part, self.total)


def adoption_totals(stats: list[AdoptionStat]) -> AdoptionStat:
    """A pseudo-namespace 'TOTAL' with every count summed over the namespaces."""
    t = AdoptionStat(namespace="TOTAL")
    for name in AdoptionStat.__dataclass_fields__:
        if name in ("namespace", "fetch_errors"):
            continue
        values = [getattr(s, name) for s in stats]
        if name.startswith("has_"):
            setattr(t, name, count_true(values))
        else:
            setattr(t, name, total(values))
    return t


def istio_totals(stats: list[IstioNamespaceStat]) -> IstioNamespaceStat:
    """A pseudo-namespace 'TOTAL' with every count summed over the namespaces."""
    t = IstioNamespaceStat(namespace="TOTAL", injection_mode="")
    for name in IstioNamespaceStat.__dataclass_fields__:
        if name in ("namespace", "injection_mode", "mtls_mode", "fetch_errors"):
            continue
        values = [getattr(s, name) for s in stats]
        if name == "proxy_versions":
            t.proxy_versions = sorted({v for vs in values for v in vs})
        else:
            setattr(t, name, total(values))
    return t


def cluster_figures(adoption: list[AdoptionStat],
                    istio: list[IstioNamespaceStat]) -> list[Figure]:
    a = adoption_totals(adoption)
    i = istio_totals(istio)
    n_adoption = len(adoption)
    strict = None if any(s.mtls_mode is None for s in istio) else sum(
        1 for s in istio if (s.mtls_mode or "").startswith("STRICT"))
    injected = sum(1 for s in istio if s.injection_enabled)
    return [
        Figure("Workloads", "Pods with CPU and memory requests",
               a.pods_with_requests, a.pod_count, "pods"),
        Figure("Workloads", "Pods with memory limit", a.pods_with_memory_limit, a.pod_count, "pods"),
        Figure("Workloads", "Pods with CPU limit", a.pods_with_cpu_limit, a.pod_count, "pods"),
        Figure("Workloads", "Pods with liveness and readiness probes",
               a.pods_with_probes, a.probe_pod_count, "pods"),
        Figure("Workloads", "Replicated workloads covered by a PDB",
               a.pdb_covered_workloads, a.replicated_workloads, "workloads"),
        Figure("Workloads", "Workloads managed by Flux or Argo CD",
               a.gitops_workloads, a.workload_count, "workloads"),
        Figure("Namespaces", "With NetworkPolicy", a.has_network_policy, n_adoption, "namespaces"),
        Figure("Namespaces", "With ResourceQuota", a.has_resource_quota, n_adoption, "namespaces"),
        Figure("Namespaces", "With LimitRange", a.has_limit_range, n_adoption, "namespaces"),
        Figure("Mesh", "Eligible pods in the mesh (sidecar or ambient)",
               i.meshed_pods, i.mesh_eligible_pods, "pods"),
        Figure("Mesh", "Namespaces with mesh injection", injected, len(istio), "namespaces"),
        Figure("Mesh", "Namespaces with STRICT mTLS", strict, len(istio), "namespaces"),
    ]
