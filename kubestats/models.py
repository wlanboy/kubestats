"""Data models for Kubernetes / OpenShift statistics.

Every count that comes from the API is `int | None`: None means the value
could not be fetched (the reason is in the stat's fetch_errors), so it can
never be mistaken for a real zero.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum


class CliTool(str, Enum):
    """Which CLI backend a cluster is being queried through."""
    kubectl = "kubectl"
    oc = "oc"


@dataclass(frozen=True)
class GVR:
    """A Kubernetes API group/plural, with the versions to try in order.

    `group` is "" for the core API (/api/v1). Some CRDs (VPA, Flux, Argo CD,
    Istio, ...) serve the same resource under different versions depending
    on cluster age, so callers probe `versions` in order and use the first
    that responds.
    """
    group: str
    versions: tuple[str, ...]
    plural: str
    namespaced: bool = True

    @property
    def label(self) -> str:
        """Short name for messages, e.g. helmreleases.helm.toolkit.fluxcd.io."""
        return f"{self.plural}.{self.group}" if self.group else self.plural


@dataclass(frozen=True)
class FetchError:
    """A metric that could not be fetched, so its value is unknown rather than zero."""
    namespace: str
    metric: str
    reason: str


@dataclass
class NamespaceInfo:
    name: str
    labels: dict[str, str]


def _error_rows(namespace: str, errors: dict[str, str]) -> list[FetchError]:
    return [FetchError(namespace, metric, reason) for metric, reason in errors.items()]


def ratio(part: int | None, total: int | None) -> float | None:
    """part / total in percent, one decimal; None if unknown or total is 0."""
    if part is None or total is None or total == 0:
        return None
    return round(part * 100 / total, 1)


# ---------------------------------------------------------------------------
# CRDs
# ---------------------------------------------------------------------------

CLUSTER_KEY = "(cluster)"  # instances_by_namespace key for cluster-scoped CRDs


@dataclass
class CRDStat:
    name: str           # e.g. certificates.cert-manager.io
    group: str
    kind: str
    plural: str
    namespaced: bool
    version: str = ""   # API version the instances were listed with
    instances_by_namespace: dict[str, int] = field(default_factory=dict)
    # namespace (or "(cluster)") -> reason, for counts that are unknown
    fetch_errors: dict[str, str] = field(default_factory=dict)

    @property
    def total_instances(self) -> int:
        return sum(self.instances_by_namespace.values())

    @property
    def namespace_count(self) -> int | None:
        """Namespaces with at least one instance; None for cluster-scoped CRDs."""
        if not self.namespaced:
            return None
        return sum(1 for v in self.instances_by_namespace.values() if v > 0)

    def adoption_pct(self, total_namespaces: int) -> float | None:
        """Share of namespaces using the CRD; None for cluster-scoped CRDs."""
        if not self.namespaced:
            return None
        return ratio(self.namespace_count, total_namespaces) or 0.0

    def error_rows(self) -> list[FetchError]:
        return [FetchError(ns, self.name, reason) for ns, reason in self.fetch_errors.items()]


# ---------------------------------------------------------------------------
# Adoption
# ---------------------------------------------------------------------------

@dataclass
class AdoptionStat:
    namespace: str
    # Pods: only active ones (not Succeeded/Failed).
    pod_count: int | None = None
    pods_with_requests: int | None = None        # CPU and memory request on every container
    pods_with_memory_limit: int | None = None
    pods_with_cpu_limit: int | None = None
    probe_pod_count: int | None = None           # pods subject to the probe check
    pods_with_probes: int | None = None
    # Namespace guardrails
    has_network_policy: bool | None = None
    has_resource_quota: bool | None = None
    has_limit_range: bool | None = None
    # Workloads
    deployment_count: int | None = None
    statefulset_count: int | None = None
    daemonset_count: int | None = None
    cronjob_count: int | None = None
    job_count: int | None = None
    pvc_count: int | None = None
    serviceaccount_count: int | None = None
    # Availability and scaling
    pdb_count: int | None = None
    replicated_workloads: int | None = None      # Deployments/StatefulSets with replicas > 1
    pdb_covered_workloads: int | None = None     # ... of those, selected by a PDB
    hpa_count: int | None = None                 # Deployments/StatefulSets targeted by an HPA
    keda_count: int | None = None                # KEDA ScaledObjects
    vpa_count: int | None = None
    # Traffic
    ingress_count: int | None = None
    gateway_count: int | None = None             # Gateway API Gateways
    gateway_route_count: int | None = None       # Gateway API HTTPRoutes + GRPCRoutes
    # GitOps
    flux_resources: int | None = None            # HelmReleases + Kustomizations targeting the namespace
    argocd_resources: int | None = None          # Applications targeting the namespace
    workload_count: int | None = None            # Deployments + StatefulSets + DaemonSets
    gitops_workloads: int | None = None          # ... of those, managed by Flux or Argo CD
    # OpenShift (oc mode only; 0 otherwise)
    route_count: int | None = 0
    deploymentconfig_count: int | None = 0
    # metric (field name) -> reason
    fetch_errors: dict[str, str] = field(default_factory=dict)

    def error_rows(self) -> list[FetchError]:
        return _error_rows(self.namespace, self.fetch_errors)


# ---------------------------------------------------------------------------
# Istio
# ---------------------------------------------------------------------------

@dataclass
class IstioNamespaceStat:
    namespace: str
    injection_mode: str     # sidecar | rev=<revision> | ambient | disabled | none
    # Pod-derived values; None if the pods could not be listed.
    pod_count: int | None = None          # active pods
    mesh_eligible_pods: int | None = None  # without gateways, hostNetwork and static pods
    sidecar_count: int | None = None
    ambient_count: int | None = None       # pods redirected by the ambient data plane
    gateway_pod_count: int | None = None   # Istio gateway pods (not counted as sidecars)
    opt_out_count: int | None = None       # pods with sidecar.istio.io/inject=false
    missing_sidecar_count: int | None = None  # eligible pods in an injected namespace without mesh
    proxy_versions: list[str] = field(default_factory=list)
    # Traffic resources
    virtual_services: int | None = None
    destination_rules: int | None = None
    gateways: int | None = None
    service_entries: int | None = None
    workload_entries: int | None = None
    sidecars: int | None = None
    envoy_filters: int | None = None
    telemetries: int | None = None
    # Security resources
    peer_authentications: int | None = None
    authorization_policies: int | None = None
    request_authentications: int | None = None
    # STRICT | PERMISSIVE | DISABLE | none, with " (mesh)" suffix when the
    # mode comes from the mesh-wide policy in the root namespace
    mtls_mode: str | None = None
    # PeerAuthentications with a workload selector or port-level mTLS
    mtls_overrides: int | None = None
    # metric (field name) -> reason
    fetch_errors: dict[str, str] = field(default_factory=dict)

    @property
    def injection_enabled(self) -> bool:
        return self.injection_mode not in ("none", "disabled")

    @property
    def meshed_pods(self) -> int | None:
        if self.sidecar_count is None or self.ambient_count is None:
            return None
        return self.sidecar_count + self.ambient_count

    @property
    def coverage_pct(self) -> int | None:
        """Meshed / eligible pods, rounded down. None without eligible pods."""
        if self.meshed_pods is None or not self.mesh_eligible_pods:
            return None
        return self.meshed_pods * 100 // self.mesh_eligible_pods

    def error_rows(self) -> list[FetchError]:
        return _error_rows(self.namespace, self.fetch_errors)


@dataclass
class ServiceEntryStat:
    namespace: str
    name: str
    hosts: list[str]
    resolution: str
    ports: list[str]


@dataclass
class ServiceEntryReport:
    entries: list[ServiceEntryStat] = field(default_factory=list)
    # namespace -> reason, for namespaces whose ServiceEntries are unknown
    fetch_errors: dict[str, str] = field(default_factory=dict)

    def error_rows(self) -> list[FetchError]:
        return [FetchError(ns, "service_entries", reason)
                for ns, reason in self.fetch_errors.items()]
