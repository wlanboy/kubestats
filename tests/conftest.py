"""Shared pytest fixtures for kubestats tests."""
from __future__ import annotations

import pytest

from kubestats.models import (
    AdoptionStat,
    CRDStat,
    IstioNamespaceStat,
    ServiceEntryStat,
)
from tests.fakes import FakeApiServer


@pytest.fixture()
def server() -> FakeApiServer:
    return FakeApiServer()


@pytest.fixture()
def crd_stat() -> CRDStat:
    return CRDStat(
        name="certificates.cert-manager.io",
        group="cert-manager.io",
        kind="Certificate",
        plural="certificates",
        namespaced=True,
        version="v1",
        instances_by_namespace={"ns-a": 3, "ns-b": 2, "ns-c": 0},
    )


@pytest.fixture()
def crd_stat_cluster() -> CRDStat:
    return CRDStat(
        name="clusterissuers.cert-manager.io",
        group="cert-manager.io",
        kind="ClusterIssuer",
        plural="clusterissuers",
        namespaced=False,
        version="v1",
        instances_by_namespace={"(cluster)": 5},
    )


@pytest.fixture()
def adoption_stat() -> AdoptionStat:
    return AdoptionStat(
        namespace="default",
        pod_count=10, pods_with_requests=8, pods_with_memory_limit=7, pods_with_cpu_limit=2,
        probe_pod_count=9, pods_with_probes=5,
        has_network_policy=True, has_resource_quota=True, has_limit_range=False,
        deployment_count=3, statefulset_count=1, daemonset_count=0, cronjob_count=1,
        job_count=2, pvc_count=3, serviceaccount_count=2,
        pdb_count=1, replicated_workloads=2, pdb_covered_workloads=1,
        hpa_count=2, keda_count=0, vpa_count=0,
        ingress_count=2, gateway_count=0, gateway_route_count=1,
        flux_resources=4, argocd_resources=1, workload_count=4, gitops_workloads=3,
    )


@pytest.fixture()
def istio_stat() -> IstioNamespaceStat:
    return IstioNamespaceStat(
        namespace="prod", injection_mode="sidecar",
        pod_count=8, mesh_eligible_pods=8, sidecar_count=6, ambient_count=0,
        gateway_pod_count=0, opt_out_count=1, missing_sidecar_count=1,
        proxy_versions=["1.32.1"],
        virtual_services=2, destination_rules=1, gateways=1, service_entries=3,
        workload_entries=0, sidecars=0, envoy_filters=0, telemetries=0,
        peer_authentications=1, authorization_policies=4, request_authentications=0,
        mtls_mode="STRICT", mtls_overrides=0,
    )


@pytest.fixture()
def service_entry() -> ServiceEntryStat:
    return ServiceEntryStat(
        namespace="prod",
        name="external-api",
        hosts=["api.example.com", "api2.example.com"],
        resolution="DNS",
        ports=["443/HTTPS", "80/HTTP"],
    )
