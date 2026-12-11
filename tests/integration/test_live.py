"""End-to-end run against a live cluster with fixtures.yaml applied.

Runs only with KUBESTATS_INTEGRATION=1, using the current kubeconfig context:

    kubectl apply -f tests/integration/fixtures.yaml
    KUBESTATS_INTEGRATION=1 uv run pytest -m integration
"""
from __future__ import annotations

import json
import os
from typing import Any

import pytest
from typer.testing import CliRunner

from kubestats import cli

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(os.environ.get("KUBESTATS_INTEGRATION") != "1",
                       reason="needs a live cluster (KUBESTATS_INTEGRATION=1)"),
]

NAMESPACE = "ks-fixture"


def _report(command: str) -> dict[str, Any]:
    result = CliRunner().invoke(cli.app, [command, "-n", NAMESPACE, "-o", "json"])
    assert result.exit_code == cli.EXIT_OK, result.output
    return json.loads(result.stdout)


def test_adoption() -> None:
    [a] = _report("adoption")["adoption"]
    # web x2, db, gateway, opt-out; the finished Job pod does not count
    assert a["pod_count"] == 5
    assert a["pods_with_requests"] == 4          # all but db
    assert a["pods_with_memory_limit"] == 3      # web x2, gateway
    assert a["pods_with_cpu_limit"] == 1         # gateway only
    # gateway is exempt; web x2 have probes, db and opt-out do not
    assert (a["pods_with_probes"], a["probe_pod_count"]) == (2, 4)
    assert (a["deployment_count"], a["statefulset_count"]) == (1, 1)
    assert (a["job_count"], a["cronjob_count"]) == (1, 1)
    assert a["hpa_count"] == 1                   # db; the wrong-kind HPA on web does not count
    assert (a["replicated_workloads"], a["pdb_covered_workloads"]) == (1, 1)
    assert (a["gitops_workloads"], a["workload_count"]) == (1, 2)
    assert a["has_network_policy"] is True
    assert a["has_resource_quota"] is False
    assert a["fetch_errors"] == {}


def test_istio() -> None:
    [s] = _report("istio")["istio"]
    assert s["pod_count"] == 5
    assert s["gateway_pod_count"] == 1
    assert s["sidecar_count"] == 0               # the gateway is not a sidecar
    assert s["mesh_eligible_pods"] == 4
    assert s["opt_out_count"] == 1
