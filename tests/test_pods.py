"""Pod classification in pods.py."""
from __future__ import annotations

from kubestats import pods as p
from tests.fakes import container, gateway_proxy, istio_proxy, pod


class TestResources:
    def test_requests_and_limits_on_every_container(self) -> None:
        full = pod("a", container(), istio_proxy())
        assert p.has_requests(full) and p.has_memory_limit(full) and p.has_cpu_limit(full)

    def test_memory_limit_without_cpu_limit(self) -> None:
        mem_only = pod("a", container(limits={"memory": "64Mi"}))
        assert p.has_requests(mem_only)
        assert p.has_memory_limit(mem_only)
        assert not p.has_cpu_limit(mem_only)

    def test_missing_requests(self) -> None:
        assert not p.has_requests(pod("a", container(requests={"memory": "1Gi"})))
        assert not p.has_requests(pod("a", container(requests=None)))

    def test_native_sidecar_is_checked(self) -> None:
        bare = container("log", requests=None, limits=None, restart_policy="Always")
        assert not p.has_requests(pod("a", container(), init=[bare]))

    def test_plain_init_container_is_not_checked(self) -> None:
        setup = container("setup", requests=None, limits=None)
        assert p.has_requests(pod("a", container(), init=[setup]))


class TestProbes:
    def test_sidecar_without_liveness_is_ignored(self) -> None:
        assert p.has_probes(pod("a", container(), istio_proxy()))

    def test_sidecar_checked_when_not_ignored(self) -> None:
        assert not p.has_probes(pod("a", container(), istio_proxy()), ignore=())

    def test_app_without_liveness_fails(self) -> None:
        assert not p.has_probes(pod("a", container(liveness=False)))

    def test_job_pods_are_exempt(self) -> None:
        job_pod = pod("a", container(liveness=False, readiness=False), owner="Job")
        assert p.probe_containers(job_pod) == []

    def test_gateway_pod_is_exempt(self) -> None:
        assert p.probe_containers(pod("a", gateway_proxy())) == []


class TestIstio:
    def test_gateway_is_not_a_sidecar(self) -> None:
        gw = pod("a", gateway_proxy())
        assert p.is_istio_gateway(gw)
        assert not p.has_sidecar(gw)
        assert not p.is_mesh_eligible(gw)

    def test_gateway_api_managed_gateway(self) -> None:
        gw = pod("a", istio_proxy(), labels={"gateway.networking.k8s.io/gateway-name": "gw"})
        assert p.is_istio_gateway(gw)

    def test_sidecar_and_native_sidecar(self) -> None:
        assert p.has_sidecar(pod("a", container(), istio_proxy()))
        assert p.has_sidecar(pod("a", container(), init=[istio_proxy(native=True)]))
        assert not p.has_sidecar(pod("a", container()))

    def test_ambient(self) -> None:
        assert p.is_ambient(pod("a", annotations={"ambient.istio.io/redirection": "enabled"}))

    def test_opt_out_by_label_or_annotation(self) -> None:
        assert p.is_opted_out(pod("a", labels={"sidecar.istio.io/inject": "false"}))
        assert p.is_opted_out(pod("a", annotations={"sidecar.istio.io/inject": "false"}))
        assert not p.is_opted_out(pod("a", labels={"sidecar.istio.io/inject": "true"}))

    def test_host_network_and_static_pods_are_not_eligible(self) -> None:
        assert not p.is_mesh_eligible(pod("a", host_network=True))
        assert not p.is_mesh_eligible(pod("a", owner="Node"))
        assert p.is_mesh_eligible(pod("a"))

    def test_proxy_version(self) -> None:
        assert p.proxy_version(pod("a", container(), istio_proxy("1.31.0"))) == "1.31.0"
        assert p.proxy_version(pod("a", container())) is None


def test_inactive_phases() -> None:
    assert p.is_active(pod("a", phase="Running"))
    assert p.is_active(pod("a", phase="Pending"))
    assert not p.is_active(pod("a", phase="Succeeded"))
    assert not p.is_active(pod("a", phase="Failed"))
