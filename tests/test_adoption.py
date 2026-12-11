"""Adoption metrics per namespace."""
from __future__ import annotations

import pytest

from kubestats import adoption
from kubestats import resources as r
from kubestats.models import CliTool
from tests.fakes import (
    FakeApiServer,
    cluster,
    container,
    gateway_proxy,
    istio_proxy,
    obj,
    pod,
    workload,
)


def _stats(server: FakeApiServer, namespaces: list[str] | None = None, **kwargs):
    stats = adoption.get_adoption_stats(cluster(server, **kwargs), namespaces or ["a", "b"])
    return {s.namespace: s for s in stats}


class TestPods:
    @pytest.fixture()
    def pods(self, server: FakeApiServer) -> FakeApiServer:
        return server.serve(r.PODS,
            pod("a", container(), istio_proxy(), name="full"),
            pod("a", container(limits={"memory": "64Mi"}), name="no-cpu-limit"),
            pod("a", container(requests=None, limits=None, liveness=False), name="bare"),
            pod("a", gateway_proxy(), name="gateway"),
            pod("a", container(liveness=False, readiness=False), owner="Job", name="job-running"),
            pod("a", container(), phase="Succeeded", owner="Job", name="job-done"),
            pod("a", container(), phase="Failed", name="crashed"),
        )

    def test_requests_limits_probes(self, pods: FakeApiServer) -> None:
        a = _stats(pods)["a"]
        # done and failed pods do not count
        assert a.pod_count == 5
        assert (a.pods_with_requests, a.pods_with_memory_limit, a.pods_with_cpu_limit) == (4, 4, 3)
        # the gateway and the job pod are exempt from the probe check
        assert (a.pods_with_probes, a.probe_pod_count) == (2, 3)

    def test_inactive_pods_filtered_server_side(self, pods: FakeApiServer) -> None:
        _stats(pods)
        assert pods.lists("pods")[0].query["fieldSelector"] == (
            "status.phase!=Succeeded,status.phase!=Failed")


class TestWorkloads:
    def test_hpa_matches_kind_and_name(self, server: FakeApiServer) -> None:
        server.serve(r.DEPLOYMENTS, workload("a", "web"), workload("a", "api"))
        server.serve(r.STATEFULSETS, workload("a", "db"))

        def hpa(target_kind: str, target: str) -> dict:
            return obj("a", f"hpa-{target}", spec={
                "scaleTargetRef": {"kind": target_kind, "name": target}})
        server.serve(r.HPAS,
            hpa("Deployment", "web"),
            hpa("Deployment", "web"),        # second HPA on the same target counts once
            hpa("StatefulSet", "db"),        # StatefulSets count too
            hpa("StatefulSet", "api"),       # name of a Deployment, but wrong kind
            hpa("Deployment", "deleted"),
        )
        assert _stats(server)["a"].hpa_count == 2

    def test_pdb_coverage(self, server: FakeApiServer) -> None:
        server.serve(r.DEPLOYMENTS,
            workload("a", "web", replicas=3),
            workload("a", "api", replicas=2, template_labels={"app": "api", "tier": "be"}),
            workload("a", "single", replicas=1))
        server.serve(r.PDBS, obj("a", "pdb", spec={"selector": {
            "matchExpressions": [{"key": "tier", "operator": "In", "values": ["be"]}]}}))
        a = _stats(server)["a"]
        assert (a.pdb_count, a.replicated_workloads, a.pdb_covered_workloads) == (1, 2, 1)

    def test_counts_of_other_resources(self, server: FakeApiServer) -> None:
        server.serve(r.DAEMONSETS, obj("a")).serve(r.CRONJOBS, obj("a"))
        server.serve(r.JOBS, obj("a"), obj("a", "y")).serve(r.GATEWAYS, obj("a"))
        server.serve(r.HTTP_ROUTES, obj("a")).serve(r.GRPC_ROUTES, obj("a"))
        server.serve(r.KEDA_SCALED_OBJECTS, obj("a"))
        a = _stats(server)["a"]
        assert (a.daemonset_count, a.cronjob_count, a.job_count) == (1, 1, 2)
        assert (a.gateway_count, a.gateway_route_count, a.keda_count) == (1, 2, 1)


class TestGitOps:
    def test_flux_and_argo_count_in_target_namespace(self, server: FakeApiServer) -> None:
        server.serve(r.HELM_RELEASES, obj("flux-system", "hr", spec={"targetNamespace": "a"}),
                     version="v2beta2")
        server.serve(r.KUSTOMIZATIONS, obj("b", "ks"))
        server.serve(r.ARGOCD_APPLICATIONS,
                     obj("argocd", "app1", spec={"destination": {"namespace": "a"}}),
                     obj("argocd", "app2", spec={"destination": {"namespace": "b"}}))
        stats = _stats(server, ["a", "b"])
        assert (stats["a"].flux_resources, stats["a"].argocd_resources) == (1, 1)
        assert (stats["b"].flux_resources, stats["b"].argocd_resources) == (1, 1)

    def test_managed_workloads_by_label(self, server: FakeApiServer) -> None:
        server.serve(r.DEPLOYMENTS,
            workload("a", "argo", labels={"argocd.argoproj.io/instance": "app"}),
            workload("a", "flux", labels={"kustomize.toolkit.fluxcd.io/name": "apps"}),
            workload("a", "manual"))
        server.serve(r.DAEMONSETS, obj("a", "ds", annotations={
            "argocd.argoproj.io/tracking-id": "app:apps/DaemonSet:a/ds"}))
        a = _stats(server)["a"]
        assert (a.gitops_workloads, a.workload_count) == (3, 4)


class TestErrors:
    def test_failed_listing_keeps_the_row(self, server: FakeApiServer) -> None:
        server.serve(r.NETWORK_POLICIES).serve(r.PODS)
        server.fail(403, "Forbidden", plural="networkpolicies")
        server.fail(403, "Forbidden", plural="pods")
        a = _stats(server)["a"]
        assert a.has_network_policy is None and a.pod_count is None
        assert a.deployment_count == 0
        assert set(a.fetch_errors) == {"has_network_policy", "pod_count"}

    def test_not_installed_counts_as_zero(self, server: FakeApiServer) -> None:
        a = _stats(server)["a"]
        assert (a.vpa_count, a.flux_resources, a.argocd_resources, a.keda_count) == (0, 0, 0, 0)
        assert a.fetch_errors == {}


def test_openshift_resources_only_in_oc_mode(server: FakeApiServer) -> None:
    server.serve(r.OC_ROUTES, obj("a"), obj("a", "y")).serve(r.OC_DEPLOYMENTCONFIGS)
    server.fail(403, "Forbidden", plural="deploymentconfigs")
    assert _stats(server)["a"].route_count == 0
    assert not server.lists("routes")

    a = _stats(server, backend=CliTool.oc)["a"]
    assert a.route_count == 2
    assert a.deploymentconfig_count is None
    assert a.fetch_errors == {
        "deploymentconfig_count": "deploymentconfigs.apps.openshift.io: 403 Forbidden"}


@pytest.mark.parametrize(("selector", "labels", "expected"), [
    (None, {"a": "1"}, False),
    ({}, {"a": "1"}, True),
    ({"matchLabels": {"a": "1"}}, {"a": "1", "b": "2"}, True),
    ({"matchLabels": {"a": "2"}}, {"a": "1"}, False),
    ({"matchExpressions": [{"key": "a", "operator": "NotIn", "values": ["1"]}]}, {"a": "1"}, False),
    ({"matchExpressions": [{"key": "a", "operator": "Exists"}]}, {"a": "1"}, True),
    ({"matchExpressions": [{"key": "a", "operator": "DoesNotExist"}]}, {"a": "1"}, False),
])
def test_selector_matches(selector, labels, expected) -> None:
    assert adoption.selector_matches(selector, labels) is expected
