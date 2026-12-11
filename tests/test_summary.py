"""Totals and cluster key figures."""
from __future__ import annotations

from kubestats import summary
from kubestats.models import AdoptionStat, IstioNamespaceStat


def test_total_is_unknown_if_any_value_is() -> None:
    assert summary.total([1, 2, 3]) == 6
    assert summary.total([1, None]) is None
    assert summary.count_true([True, False, True]) == 2
    assert summary.count_true([True, None]) is None


def test_adoption_totals(adoption_stat: AdoptionStat) -> None:
    other = AdoptionStat(namespace="x", pod_count=2, has_network_policy=False)
    t = summary.adoption_totals([adoption_stat, other])
    assert t.namespace == "TOTAL"
    assert t.pod_count == 12
    assert t.has_network_policy == 1   # namespaces with a NetworkPolicy
    assert t.deployment_count is None  # unknown in "x"


def test_istio_totals_merge_proxy_versions(istio_stat: IstioNamespaceStat) -> None:
    other = IstioNamespaceStat(namespace="x", injection_mode="none", sidecar_count=1,
                               proxy_versions=["1.31.0"])
    t = summary.istio_totals([istio_stat, other])
    assert t.sidecar_count == 7
    assert t.proxy_versions == ["1.31.0", "1.32.1"]


def test_cluster_figures(adoption_stat: AdoptionStat, istio_stat: IstioNamespaceStat) -> None:
    figures = {f.metric: f for f in summary.cluster_figures([adoption_stat], [istio_stat])}
    requests = figures["Pods with CPU and memory requests"]
    assert (requests.part, requests.total, requests.pct) == (8, 10, 80.0)
    assert figures["With NetworkPolicy"].part == 1
    assert figures["Namespaces with STRICT mTLS"].part == 1
    mesh = figures["Eligible pods in the mesh (sidecar or ambient)"]
    assert (mesh.part, mesh.total) == (6, 8)
