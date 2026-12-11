"""CLI behaviour of kubestats.cli against the fake API server."""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from kubernetes.client.exceptions import ApiException
from typer.testing import CliRunner

from kubestats import cli as main
from kubestats import doctor
from kubestats import resources as r
from kubestats.api import Cluster, RequestError
from tests.fakes import FakeApiServer, obj, pod


@pytest.fixture()
def api(monkeypatch: pytest.MonkeyPatch) -> FakeApiServer:
    """A small cluster: two team namespaces and kube-system."""
    server = FakeApiServer()
    server.serve(r.NAMESPACES, obj(None, "team-a"), obj(None, "team-b"), obj(None, "kube-system"))
    server.serve(r.PODS, pod("team-a"), pod("kube-system"))
    server.serve(r.CRDS)
    monkeypatch.setattr(main, "load_config", lambda **_: None)
    monkeypatch.setattr(main, "kube_context", lambda *_: "test")
    def connect(**kw) -> Cluster:
        return Cluster(server, backend=kw.get("backend", main.CliTool.kubectl), workers=1)
    monkeypatch.setattr(Cluster, "connect", staticmethod(connect))
    return server


def _run(*args: str):
    return CliRunner().invoke(main.app, list(args))


@pytest.mark.parametrize("command", ["crds", "adoption", "istio", "all"])
def test_unknown_namespace_exits_with_error(api: FakeApiServer, command: str) -> None:
    result = _run(command, "--namespace", "tippfehler")
    assert result.exit_code == main.EXIT_ERROR
    assert "Namespace not found" in result.output
    assert not api.lists("pods")


def test_system_namespaces_excluded_by_default(api: FakeApiServer) -> None:
    result = _run("adoption", "-o", "csv")
    assert result.exit_code == 0
    namespaces = [line.split(",")[0] for line in result.output.splitlines()[1:]]
    assert namespaces == ["team-a", "team-b"]

    result = _run("adoption", "-o", "csv", "--include-system", "--exclude", "team-b")
    assert [line.split(",")[0] for line in result.output.splitlines()[1:]] == [
        "kube-system", "team-a"]


def test_fetch_errors_exit_with_partial(api: FakeApiServer) -> None:
    api.serve(r.PDBS).fail(403, "Forbidden", plural="poddisruptionbudgets")
    result = _run("adoption")
    assert result.exit_code == main.EXIT_PARTIAL
    assert "Fetch errors" in result.output


def test_all_csv_requires_output_dir(api: FakeApiServer) -> None:
    result = _run("all", "--output", "csv")
    assert result.exit_code == main.EXIT_ERROR
    assert "--output-dir is required" in result.output


def test_all_csv_writes_one_file_per_report(api: FakeApiServer, tmp_path: Path) -> None:
    result = _run("all", "-o", "csv", "--output-dir", str(tmp_path))
    assert result.exit_code == 0, result.output
    assert sorted(p.name for p in tmp_path.iterdir()) == [
        "adoption.csv", "crds.csv", "istio-external.csv", "istio-policies.csv",
        "istio-traffic.csv", "istio.csv", "summary.csv"]


def test_all_json_is_one_document(api: FakeApiServer) -> None:
    result = _run("all", "-o", "json")
    assert result.exit_code == 0
    doc = json.loads(result.stdout[result.stdout.index("{"):])
    assert set(doc) == {"meta", "summary", "crds", "adoption", "istio", "service_entries"}
    assert doc["meta"]["excluded_namespaces"] == ["kube-system"]


def test_istio_json_ignores_view_flags(api: FakeApiServer) -> None:
    result = _run("istio", "--traffic", "--external", "-o", "json")
    doc = json.loads(result.stdout)
    assert set(doc) == {"meta", "istio", "service_entries"}


def test_output_dir_with_table_warns(api: FakeApiServer, tmp_path: Path) -> None:
    result = _run("adoption", "--output-dir", str(tmp_path))
    assert "only applies to csv and json" in result.output
    assert not list(tmp_path.iterdir())


def test_empty_crd_table_shows_hint(api: FakeApiServer) -> None:
    assert "No CRD with instances" in _run("crds").output


def test_api_error_message_names_request() -> None:
    message = main._api_error_message(
        RequestError(403, "Forbidden", "/apis/apiextensions.k8s.io/v1/customresourcedefinitions"))
    assert "GET /apis/apiextensions.k8s.io/v1/customresourcedefinitions" in message
    assert "doctor" in message
    assert main._api_error_message(ApiException(status=500, reason="x")) == "500 x"


def test_doctor_reports_missing_permissions(api: FakeApiServer,
                                            monkeypatch: pytest.MonkeyPatch) -> None:
    def review(group: str, resource: str, namespace: str | None) -> tuple[bool, str]:
        return resource not in ("customresourcedefinitions", "virtualservices"), "denied"
    monkeypatch.setattr(doctor, "access_reviewer", lambda: review)
    result = _run("doctor")
    assert result.exit_code == main.EXIT_PARTIAL
    # virtualservices are not installed in the fake cluster: no permission needed
    assert "1 permission(s) missing" in result.output
    assert "not installed" in result.output


def test_doctor_scopes_namespaced_checks() -> None:
    seen: list[tuple[str, str | None]] = []

    def review(group: str, resource: str, namespace: str | None) -> tuple[bool, str]:
        seen.append((resource, namespace))
        return True, ""
    perms = doctor.check_permissions(main.CliTool.oc, "team-a", review)
    assert ("pods", "team-a") in seen
    assert ("peerauthentications", "istio-system") in seen
    assert ("customresourcedefinitions", None) in seen
    assert any(p.gvr.plural == "routes" for p in perms)
    assert all(p.allowed for p in perms)


def test_unreachable_api_server_aborts(api: FakeApiServer) -> None:
    api.fail(0, "connect timeout (10.0.0.1:6443)", plural="pods")
    result = _run("adoption")
    assert result.exit_code == main.EXIT_ERROR
    assert "Cannot reach the API server" in result.output
    assert "Workloads per Namespace" not in result.output
