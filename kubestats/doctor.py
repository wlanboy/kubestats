"""Permission check: can the current user list everything the reports read?"""
from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

from kubernetes import client
from kubernetes.client.exceptions import ApiException

from . import resources as r
from .api import reason
from .models import GVR, CliTool

# Resource -> reports that read it
CHECKS: list[tuple[GVR, str]] = [
    (r.NAMESPACES, "all (without --namespace)"),
    (r.CRDS, "crds"),
    (r.PODS, "adoption, istio"),
    (r.DEPLOYMENTS, "adoption"),
    (r.STATEFULSETS, "adoption"),
    (r.DAEMONSETS, "adoption"),
    (r.JOBS, "adoption"),
    (r.CRONJOBS, "adoption"),
    (r.PVCS, "adoption"),
    (r.SERVICE_ACCOUNTS, "adoption"),
    (r.NETWORK_POLICIES, "adoption"),
    (r.RESOURCE_QUOTAS, "adoption"),
    (r.LIMIT_RANGES, "adoption"),
    (r.INGRESSES, "adoption"),
    (r.PDBS, "adoption"),
    (r.HPAS, "adoption"),
    (r.GATEWAYS, "adoption"),
    (r.HTTP_ROUTES, "adoption"),
    (r.GRPC_ROUTES, "adoption"),
    (r.VPAS, "adoption"),
    (r.KEDA_SCALED_OBJECTS, "adoption"),
    (r.HELM_RELEASES, "adoption"),
    (r.KUSTOMIZATIONS, "adoption"),
    (r.ARGOCD_APPLICATIONS, "adoption"),
    (r.VIRTUAL_SERVICES, "istio"),
    (r.DESTINATION_RULES, "istio"),
    (r.ISTIO_GATEWAYS, "istio"),
    (r.SERVICE_ENTRIES, "istio"),
    (r.WORKLOAD_ENTRIES, "istio"),
    (r.SIDECARS, "istio"),
    (r.ENVOY_FILTERS, "istio"),
    (r.TELEMETRIES, "istio"),
    (r.PEER_AUTHENTICATIONS, "istio"),
    (r.AUTHORIZATION_POLICIES, "istio"),
    (r.REQUEST_AUTHENTICATIONS, "istio"),
]
OC_CHECKS: list[tuple[GVR, str]] = [
    (r.OC_PROJECTS, "all (oc mode)"),
    (r.OC_ROUTES, "adoption (oc mode)"),
    (r.OC_DEPLOYMENTCONFIGS, "adoption (oc mode)"),
]


@dataclass
class Permission:
    gvr: GVR
    scope: str           # "cluster" or the namespace
    used_by: str
    allowed: bool | None  # None: the review itself failed
    detail: str = ""
    installed: bool = True

    @property
    def missing(self) -> bool:
        """Needed but not granted. Types that are not installed need no permission."""
        return self.installed and not self.allowed


Reviewer = Callable[[str, str, str | None], tuple[bool, str]]


def access_reviewer() -> Reviewer:
    """Ask the API server via SelfSubjectAccessReview whose result is (allowed, reason)."""
    api = client.AuthorizationV1Api()

    def review(group: str, resource: str, namespace: str | None) -> tuple[bool, str]:
        body = client.V1SelfSubjectAccessReview(spec=client.V1SelfSubjectAccessReviewSpec(
            resource_attributes=client.V1ResourceAttributes(
                verb="list", group=group, resource=resource, namespace=namespace)))
        status = api.create_self_subject_access_review(body=body).status
        return bool(status and status.allowed), (status.reason or "") if status else ""
    return review


def check_permissions(backend: CliTool, namespace: str | None,
                      review: Reviewer | None = None,
                      installed: Callable[[GVR], bool] | None = None,
                      mesh_root_namespace: str = "istio-system") -> list[Permission]:
    """`list` permission for every resource the reports read.

    Without a namespace the check is cluster-wide, which is what kubestats
    tries first; with one it is for that namespace. Cluster-scoped
    resources are always checked cluster-wide.
    """
    review = review or access_reviewer()
    checks: list[tuple[GVR, str, str | None]] = [
        (gvr, used_by, namespace) for gvr, used_by in
        CHECKS + (OC_CHECKS if backend == CliTool.oc else [])]
    if namespace and namespace != mesh_root_namespace:
        # The mesh-wide mTLS policy lives in the root namespace.
        checks.append((r.PEER_AUTHENTICATIONS, "istio (mesh-wide mTLS)", mesh_root_namespace))

    def one(check: tuple[GVR, str, str | None]) -> Permission:
        gvr, used_by, scope = check
        ns = scope if gvr.namespaced else None
        perm = Permission(gvr, ns or "cluster", used_by, None)
        if installed is not None and not installed(gvr):
            perm.installed = False
            perm.detail = "not installed"
            return perm
        try:
            perm.allowed, detail = review(gvr.group, gvr.plural, ns)
            # The API server explains denials; for allowed checks it only names the binding.
            perm.detail = "" if perm.allowed else detail
        except ApiException as e:
            perm.detail = reason(e)
        return perm

    with ThreadPoolExecutor(max_workers=8) as pool:
        return list(pool.map(one, checks))
