"""Namespace listing and filtering."""
from __future__ import annotations

import pytest
from kubernetes.client.exceptions import ApiException

from kubestats import namespaces as n
from kubestats import resources as r
from kubestats.models import CliTool, NamespaceInfo
from tests.fakes import FakeApiServer, cluster, obj


def _ns(name: str, **labels: str) -> dict:
    return obj(None, name, labels=labels or None)


class TestGetNamespaces:
    def test_kubectl_lists_namespaces_sorted(self, server: FakeApiServer) -> None:
        server.serve(r.NAMESPACES, _ns("b"), _ns("a", team="x"))
        assert n.get_namespaces(cluster(server)) == [
            NamespaceInfo("a", {"team": "x"}), NamespaceInfo("b", {})]

    def test_label_selector_is_sent(self, server: FakeApiServer) -> None:
        server.serve(r.NAMESPACES, _ns("a", team="x"), _ns("b"))
        assert [i.name for i in n.get_namespaces(cluster(server), "team=x")] == ["a"]
        assert server.requests[0].query["labelSelector"] == "team=x"

    def test_oc_prefers_projects(self, server: FakeApiServer) -> None:
        server.serve(r.OC_PROJECTS, _ns("proj")).serve(r.NAMESPACES, _ns("ns"))
        assert [i.name for i in n.get_namespaces(cluster(server, CliTool.oc))] == ["proj"]

    def test_oc_falls_back_to_namespaces(self, server: FakeApiServer) -> None:
        server.serve(r.NAMESPACES, _ns("ns"))
        assert [i.name for i in n.get_namespaces(cluster(server, CliTool.oc))] == ["ns"]


class TestGetNamespace:
    def test_reads_labels(self, server: FakeApiServer) -> None:
        server.serve(r.NAMESPACES, _ns("prod", **{"istio-injection": "enabled"}))
        assert n.get_namespace(cluster(server), "prod").labels == {"istio-injection": "enabled"}

    def test_forbidden_yields_empty_labels(self, server: FakeApiServer) -> None:
        server.serve(r.NAMESPACES, _ns("prod")).fail(403, "Forbidden", plural="namespaces")
        assert n.get_namespace(cluster(server), "prod") == NamespaceInfo("prod", {})

    def test_not_found_is_raised(self, server: FakeApiServer) -> None:
        server.serve(r.NAMESPACES)
        with pytest.raises(ApiException, match="'nope' not found"):
            n.get_namespace(cluster(server), "nope")


def test_filter_namespaces_by_glob() -> None:
    infos = [NamespaceInfo(name, {}) for name in
             ("kube-system", "openshift", "openshift-monitoring", "team-a", "istio-system")]
    selection = n.filter_namespaces(infos, [*n.SYSTEM_NAMESPACE_PATTERNS, "istio-*"])
    assert selection.names == ["team-a"]
    assert selection.excluded == ["kube-system", "openshift", "openshift-monitoring",
                                  "istio-system"]
