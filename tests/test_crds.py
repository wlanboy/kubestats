"""CRD statistics."""
from __future__ import annotations

from typing import Any

import pytest

from kubestats import crds
from kubestats import resources as r
from kubestats.models import CLUSTER_KEY, GVR, CRDStat
from tests.fakes import FakeApiServer, cluster, obj


def _crd(plural: str = "widgets", group: str = "example.io", kind: str = "Widget", *,
         scope: str = "Namespaced", versions: list[dict[str, Any]] | None = None) -> dict:
    return obj(None, f"{plural}.{group}", spec={
        "group": group,
        "names": {"kind": kind, "plural": plural},
        "scope": scope,
        "versions": versions or [{"name": "v1", "served": True, "storage": True}],
    })


class TestServedVersion:
    def test_storage_version_when_served(self) -> None:
        crd = _crd(versions=[{"name": "v1", "served": True},
                             {"name": "v2", "served": True, "storage": True}])
        assert crds.served_version(crd) == "v2"

    def test_unserved_storage_version_is_skipped(self) -> None:
        crd = _crd(versions=[{"name": "v1beta1", "served": False, "storage": True},
                             {"name": "v1", "served": True}])
        assert crds.served_version(crd) == "v1"

    def test_nothing_served(self) -> None:
        assert crds.served_version(_crd(versions=[{"name": "v1", "served": False}])) is None


WIDGETS = GVR("example.io", ("v1",), "widgets")
GADGETS = GVR("other.io", ("v1",), "gadgets", namespaced=False)


@pytest.fixture()
def crd_server(server: FakeApiServer) -> FakeApiServer:
    server.serve(r.CRDS, _crd(), _crd("gadgets", "other.io", "Gadget", scope="Cluster"),
                 _crd("unused", "example.io", "Unused"))
    server.serve(WIDGETS, obj("a"), obj("a", "y"), obj("b"), obj("ignored"))
    server.serve(GADGETS, obj(None, "g1"))
    server.serve(GVR("example.io", ("v1",), "unused"))
    return server


class TestGetCrdStats:
    def test_counts_sorting_and_metadata_only(self, crd_server: FakeApiServer) -> None:
        stats = crds.get_crd_stats(cluster(crd_server), ["a", "b", "c"])
        assert [(s.name, s.total_instances) for s in stats] == [
            ("widgets.example.io", 3), ("gadgets.other.io", 1), ("unused.example.io", 0)]
        widgets, gadgets, _ = stats
        assert widgets.instances_by_namespace == {"a": 2, "b": 1}
        assert widgets.namespace_count == 2
        assert gadgets.instances_by_namespace == {CLUSTER_KEY: 1}
        assert gadgets.namespace_count is None and gadgets.adoption_pct(3) is None
        counted = [req for req in crd_server.requests
                   if req.plural not in ("", "customresourcedefinitions")]
        assert all("PartialObjectMetadataList" in req.accept for req in counted)

    def test_filters(self, crd_server: FakeApiServer) -> None:
        c = cluster(crd_server)
        assert [s.name for s in crds.get_crd_stats(c, ["a"], group_filter="OTHER")] == [
            "gadgets.other.io"]
        assert [s.name for s in crds.get_crd_stats(c, ["a"], search="unus")] == [
            "unused.example.io"]

    def test_forbidden_namespace_recorded_not_zero(self, crd_server: FakeApiServer) -> None:
        crd_server.fail(403, "Forbidden", plural="widgets", namespace=None)
        crd_server.fail(403, "Forbidden", plural="widgets", namespace="b")
        stat = next(s for s in crds.get_crd_stats(cluster(crd_server), ["a", "b"])
                    if s.plural == "widgets")
        assert stat.instances_by_namespace == {"a": 2}
        assert stat.fetch_errors == {"b": "widgets.example.io: 403 Forbidden"}

    def test_cluster_scoped_error_recorded(self, crd_server: FakeApiServer) -> None:
        crd_server.fail(500, "Internal", plural="gadgets")
        stat = next(s for s in crds.get_crd_stats(cluster(crd_server), ["a"])
                    if s.plural == "gadgets")
        assert stat.fetch_errors == {CLUSTER_KEY: "500 Internal"}


def test_visible_keeps_errors_and_drops_empty() -> None:
    used = CRDStat("a", "g", "A", "as", True, instances_by_namespace={"x": 1})
    empty = CRDStat("b", "g", "B", "bs", True)
    unknown = CRDStat("c", "g", "C", "cs", True, fetch_errors={"x": "403"})
    assert crds.visible([used, empty, unknown], include_empty=False) == [used, unknown]
    assert crds.visible([used, empty, unknown], include_empty=True) == [used, empty, unknown]


def test_adoption_pct(crd_stat: CRDStat) -> None:
    assert crd_stat.adoption_pct(4) == 50.0
    assert crd_stat.adoption_pct(0) == 0.0
