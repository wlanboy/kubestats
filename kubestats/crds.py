"""CRD adoption: instances of every CRD, per namespace."""
from __future__ import annotations

from typing import Any

from kubernetes.client.exceptions import ApiException

from . import resources as r
from .api import Cluster, Item, name_of, reason, spec
from .models import CLUSTER_KEY, GVR, CRDStat


def served_version(crd: Item) -> str | None:
    """The storage version if it is served, otherwise the first served version."""
    versions: list[dict[str, Any]] = spec(crd).get("versions") or []
    served = [v for v in versions if v.get("served", True)]
    for v in served:
        if v.get("storage"):
            return v.get("name")
    return served[0].get("name") if served else None


def _matches(crd: Item, search: str | None, group: str | None) -> bool:
    s = spec(crd)
    names = s.get("names") or {}
    if group and group.lower() not in s.get("group", "").lower():
        return False
    if search:
        needle = search.lower()
        return any(needle in str(v).lower()
                   for v in (name_of(crd), names.get("kind", ""), s.get("group", "")))
    return True


def _stat(cluster: Cluster, crd: Item, namespaces: list[str]) -> CRDStat:
    s = spec(crd)
    names = s.get("names") or {}
    stat = CRDStat(
        name=name_of(crd),
        group=s.get("group", ""),
        kind=names.get("kind", ""),
        plural=names.get("plural", ""),
        namespaced=s.get("scope") == "Namespaced",
    )
    version = served_version(crd)
    if version is None:  # no served version: nothing to count
        return stat
    stat.version = version
    gvr = GVR(stat.group, (version,), stat.plural, namespaced=stat.namespaced)

    if stat.namespaced:
        listing = cluster.list_by_namespace(gvr, namespaces, metadata_only=True)
        stat.fetch_errors.update(listing.errors)
        for ns, items in listing.items.items():
            if items:
                stat.instances_by_namespace[ns] = len(items)
    else:
        try:
            count = len(cluster.list_any_version(gvr, metadata_only=True) or [])
        except ApiException as e:
            stat.fetch_errors[CLUSTER_KEY] = reason(e)
        else:
            if count:
                stat.instances_by_namespace[CLUSTER_KEY] = count
    return stat


def get_crd_stats(cluster: Cluster, namespaces: list[str], *,
                  search: str | None = None, group_filter: str | None = None) -> list[CRDStat]:
    """Stats for every CRD matching the filters, empty ones included.

    Sorted by instance count, highest first. Listing the CRDs themselves
    needs cluster-wide rights; a failure there raises ApiException.
    """
    crds = [crd for crd in cluster.list(r.CRDS, "v1")
            if _matches(crd, search, group_filter)]
    stats = cluster.map(lambda crd: _stat(cluster, crd, namespaces), crds)
    return sorted(stats, key=lambda s: (-s.total_instances, s.name))


def visible(stats: list[CRDStat], include_empty: bool) -> list[CRDStat]:
    """Stats to show: with instances or fetch errors, or all with include_empty.

    A CRD whose count is unknown somewhere is not "empty" and stays visible.
    """
    if include_empty:
        return stats
    return [s for s in stats if s.total_instances > 0 or s.fetch_errors]
