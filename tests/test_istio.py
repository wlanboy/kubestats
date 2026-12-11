"""Istio statistics."""
from __future__ import annotations

from typing import Any

import pytest

from kubestats import adoption, istio
from kubestats import resources as r
from kubestats.models import NamespaceInfo
from tests.fakes import (
    FakeApiServer,
    cluster,
    container,
    gateway_proxy,
    istio_proxy,
    obj,
    pod,
)


@pytest.mark.parametrize(("labels", "expected"), [
    ({"istio-injection": "enabled"}, "sidecar"),
    ({"istio-injection": "disabled", "istio.io/rev": "1-24"}, "disabled"),
    ({"istio.io/rev": "1-24"}, "rev=1-24"),
    ({"istio.io/dataplane-mode": "ambient"}, "ambient"),
    ({"istio-injection": "enabled", "istio.io/rev": "1-24"}, "sidecar"),
    ({}, "none"),
])
def test_injection_mode(labels: dict[str, str], expected: str) -> None:
    assert istio.injection_mode(labels) == expected


def _peer_auth(namespace: str, mode: str | None, **extra: Any) -> dict:
    spec: dict[str, Any] = dict(extra)
    if mode:
        spec["mtls"] = {"mode": mode}
    return obj(namespace, "pa", spec=spec)


class TestMtls:
    def test_namespace_policy_wins(self) -> None:
        assert istio.resolve_mtls([_peer_auth("a", "PERMISSIVE")], "STRICT") == "PERMISSIVE"

    def test_mesh_fallback_is_marked(self) -> None:
        assert istio.resolve_mtls([], "STRICT") == "STRICT (mesh)"
        assert istio.resolve_mtls([_peer_auth("a", "UNSET")], "STRICT") == "STRICT (mesh)"

    def test_workload_policy_is_an_override(self) -> None:
        items = [_peer_auth("a", "DISABLE", selector={"matchLabels": {"app": "x"}}),
                 _peer_auth("a", None, portLevelMtls={"8080": {"mode": "DISABLE"}})]
        assert istio.resolve_mtls(items, None) == "none"
        assert istio.mtls_overrides(items) == 2


def _stats(server: FakeApiServer, *infos: NamespaceInfo, **kwargs):
    return {s.namespace: s for s in istio.get_istio_stats(cluster(server), list(infos), **kwargs)}


class TestGetIstioStats:
    def test_pod_metrics(self, server: FakeApiServer) -> None:
        server.serve(r.PODS,
            pod("team", container(), istio_proxy("1.32.1"), name="sidecar"),
            pod("team", container(), init=[istio_proxy("1.31.0", native=True)], name="native"),
            pod("team", container(), name="missing"),
            pod("team", container(), labels={"sidecar.istio.io/inject": "false"}, name="opt-out"),
            pod("team", gateway_proxy(), name="gateway"),
            pod("team", container(), host_network=True, name="host"),
            pod("team", container(), phase="Succeeded", name="done"),
        )
        team = _stats(server, NamespaceInfo("team", {"istio-injection": "enabled"}))["team"]
        assert (team.pod_count, team.mesh_eligible_pods, team.sidecar_count) == (6, 4, 2)
        assert (team.gateway_pod_count, team.opt_out_count, team.missing_sidecar_count) == (1, 1, 1)
        assert team.coverage_pct == 50
        assert team.proxy_versions == ["1.31.0", "1.32.1"]

    def test_gateway_namespace_has_no_coverage(self, server: FakeApiServer) -> None:
        server.serve(r.PODS, pod("gw", gateway_proxy()))
        gw = _stats(server, NamespaceInfo("gw", {}))["gw"]
        assert (gw.sidecar_count, gw.gateway_pod_count, gw.coverage_pct) == (0, 1, None)
        assert gw.missing_sidecar_count == 0  # not injected: nothing missing

    def test_mesh_wide_mtls(self, server: FakeApiServer) -> None:
        server.serve(r.PEER_AUTHENTICATIONS, _peer_auth("istio-system", "STRICT"))
        team = _stats(server, NamespaceInfo("team", {}))["team"]
        assert team.mtls_mode == "STRICT (mesh)"
        assert team.fetch_errors == {}

    def test_forbidden_counts_are_unknown(self, server: FakeApiServer) -> None:
        server.serve(r.AUTHORIZATION_POLICIES)
        server.fail(403, "Forbidden", plural="authorizationpolicies")
        team = _stats(server, NamespaceInfo("team", {}))["team"]
        assert team.authorization_policies is None
        assert team.virtual_services == 0
        assert team.fetch_errors == {
            "authorization_policies": "authorizationpolicies.security.istio.io: 403 Forbidden"}

    def test_unreadable_mesh_policy_makes_mtls_unknown(self, server: FakeApiServer) -> None:
        server.serve(r.PEER_AUTHENTICATIONS)
        server.fail(403, "Forbidden", plural="peerauthentications", namespace="istio-system")
        team = _stats(server, NamespaceInfo("team", {}))["team"]
        assert team.mtls_mode is None
        assert "istio-system" in team.fetch_errors["mtls_mode"]

    def test_counts_are_metadata_only(self, server: FakeApiServer) -> None:
        server.serve(r.VIRTUAL_SERVICES, obj("team"))
        assert _stats(server, NamespaceInfo("team", {}))["team"].virtual_services == 1
        assert "PartialObjectMetadataList" in server.lists("virtualservices")[0].accept


def test_pods_listed_once_for_adoption_and_istio(server: FakeApiServer) -> None:
    server.serve(r.PODS, pod("a"))
    c = cluster(server)
    adoption.get_adoption_stats(c, ["a", "b"])
    istio.get_istio_stats(c, [NamespaceInfo("a", {}), NamespaceInfo("b", {})])
    assert len(server.lists("pods")) == 1


class TestServiceEntries:
    def test_ports_and_defaults(self, server: FakeApiServer) -> None:
        server.serve(r.SERVICE_ENTRIES, obj("a", "ext", spec={
            "hosts": ["api.example.com"], "ports": [{"number": 443, "protocol": "HTTPS"},
                                                   {"number": 80}]}))
        report = istio.get_service_entries(cluster(server), ["a"])
        [entry] = report.entries
        assert (entry.hosts, entry.resolution, entry.ports) == (
            ["api.example.com"], "NONE", ["443/HTTPS", "80/TCP"])

    def test_unreadable_namespace_is_reported(self, server: FakeApiServer) -> None:
        server.serve(r.SERVICE_ENTRIES)
        server.fail(403, "Forbidden", plural="serviceentries")
        report = istio.get_service_entries(cluster(server), ["a"])
        assert report.entries == []
        assert [e.metric for e in report.error_rows()] == ["service_entries"]
