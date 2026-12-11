"""Namespace listing and filtering."""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from fnmatch import fnmatchcase

from kubernetes.client.exceptions import ApiException

from . import resources as r
from .api import Cluster, RequestError, labels_of, name_of, reason
from .models import CliTool, NamespaceInfo

logger = logging.getLogger(__name__)

# Excluded unless --include-system is given.
SYSTEM_NAMESPACE_PATTERNS: tuple[str, ...] = ("kube-*", "openshift", "openshift-*")


def _info(item: dict) -> NamespaceInfo:
    return NamespaceInfo(name=name_of(item), labels=labels_of(item))


def get_namespaces(cluster: Cluster, label_selector: str | None = None) -> list[NamespaceInfo]:
    """List namespaces. In oc mode, tries OpenShift Projects first."""
    if cluster.backend == CliTool.oc:
        try:
            items = cluster.list(r.OC_PROJECTS, "v1", label_selector=label_selector)
            if items:
                return sorted((_info(i) for i in items), key=lambda n: n.name)
        except ApiException:
            logger.debug("OpenShift Projects API unavailable, falling back to namespaces")
    items = cluster.list(r.NAMESPACES, "v1", label_selector=label_selector)
    return sorted((_info(i) for i in items), key=lambda n: n.name)


def get_namespace(cluster: Cluster, name: str) -> NamespaceInfo:
    """Read a single namespace, for users without cluster-wide list rights.

    In oc mode the Project is tried first. A 404 (namespace does not exist) is
    raised; any other API error is tolerated and yields empty labels.
    """
    if cluster.backend == CliTool.oc:
        try:
            return _info(cluster.get(f"/apis/project.openshift.io/v1/projects/{name}"))
        except ApiException:
            logger.debug("Cannot read OpenShift Project %s, falling back to namespace", name)
    path = f"/api/v1/namespaces/{name}"
    try:
        return _info(cluster.get(path))
    except ApiException as e:
        if e.status == 404:
            raise RequestError(404, f"Namespace {name!r} not found", path) from e
        if not e.status:  # API server unreachable: nothing else will work either
            raise
        logger.warning("Cannot read namespace %s (%s), labels unknown", name, reason(e))
        return NamespaceInfo(name=name, labels={})


@dataclass
class NamespaceSelection:
    """The namespaces a report covers, and how many filters removed."""
    namespaces: list[NamespaceInfo]
    excluded: list[str] = field(default_factory=list)

    @property
    def names(self) -> list[str]:
        return [ns.name for ns in self.namespaces]


def filter_namespaces(namespaces: list[NamespaceInfo], exclude: list[str]) -> NamespaceSelection:
    """Drop namespaces whose name matches one of the glob patterns in `exclude`."""
    kept, dropped = [], []
    for ns in namespaces:
        if any(fnmatchcase(ns.name, pattern) for pattern in exclude):
            dropped.append(ns.name)
        else:
            kept.append(ns)
    return NamespaceSelection(kept, dropped)
