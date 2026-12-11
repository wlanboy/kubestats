"""Table, CSV and JSON rendering."""
from __future__ import annotations

import csv
import io
import json
import re

from rich.console import Console
from rich.table import Table

from kubestats import output_csv, output_json, output_table
from kubestats.models import (
    AdoptionStat,
    CRDStat,
    FetchError,
    IstioNamespaceStat,
    ServiceEntryReport,
    ServiceEntryStat,
)


def _text(table: Table, width: int = 200) -> str:
    console = Console(width=width, record=True, color_system=None)
    console.print(table)
    return console.export_text()


def _csv(content: str) -> list[dict[str, str]]:
    return list(csv.DictReader(io.StringIO(content)))


class TestTables:
    def test_crds_cluster_scoped_has_no_adoption(
            self, crd_stat: CRDStat, crd_stat_cluster: CRDStat) -> None:
        text = _text(output_table.render_crds([crd_stat, crd_stat_cluster], 4))
        assert "2 / 4" in text and "50%" in text
        cluster_line = next(line for line in text.splitlines() if "clusterissuers" in line)
        assert "n/a" in cluster_line and "cluster" in cluster_line

    def test_crd_with_errors_marked_as_lower_bound(self, crd_stat: CRDStat) -> None:
        crd_stat.fetch_errors = {"locked": "403 Forbidden"}
        assert "2+? / 4" in _text(output_table.render_crds([crd_stat], 4))

    def test_adoption_tables_fit_80_columns(self, adoption_stat: AdoptionStat) -> None:
        for table in output_table.render_adoption([adoption_stat]):
            text = _text(table, width=80)
            assert "…" not in text

    def test_adoption_hygiene_cells(self, adoption_stat: AdoptionStat) -> None:
        text = _text(output_table.render_adoption_hygiene([adoption_stat]))
        for cell in ("8/10", "7/10", "2/10", "5/9", "1/2"):
            assert cell in text

    def test_total_row_with_unknown_values(self, adoption_stat: AdoptionStat) -> None:
        other = AdoptionStat(namespace="x", has_network_policy=None)
        text = _text(output_table.render_adoption_platform([adoption_stat, other]))
        total_line = next(line for line in text.splitlines() if "TOTAL" in line)
        assert "?" in total_line

    def test_oc_columns_only_with_data(self, adoption_stat: AdoptionStat) -> None:
        oc_header = re.compile(r"(?<!-)ROUTES")
        assert not oc_header.search(_text(output_table.render_adoption_platform([adoption_stat])))
        adoption_stat.route_count = 3
        assert oc_header.search(_text(output_table.render_adoption_platform([adoption_stat])))

    def test_istio_enrollment(self, istio_stat: IstioNamespaceStat) -> None:
        text = _text(output_table.render_istio([istio_stat]))
        assert "75%" in text and "1.32.1" in text
        assert "AMBIENT" not in text and "GATEWAYS" not in text

    def test_mesh_mtls_mode_colored_like_base_mode(self, istio_stat: IstioNamespaceStat) -> None:
        istio_stat.mtls_mode = "STRICT (mesh)"
        table = output_table.render_istio_policies([istio_stat])
        assert "[green]STRICT (mesh)[/green]" in list(table.columns[4].cells)

    def test_unknown_values_show_question_mark(self, istio_stat: IstioNamespaceStat) -> None:
        istio_stat.mtls_mode = None
        istio_stat.authorization_policies = None
        assert "?" in _text(output_table.render_istio_policies([istio_stat]))

    def test_fetch_error_table(self) -> None:
        text = _text(output_table.render_fetch_errors([FetchError("ns", "pdb_count", "403")]))
        assert "pdb_count" in text and "unknown, not zero" in text

    def test_breakdown_namespaces_cluster_first(
            self, crd_stat: CRDStat, crd_stat_cluster: CRDStat) -> None:
        assert output_table.crd_breakdown_namespaces([crd_stat, crd_stat_cluster]) == [
            "(cluster)", "ns-a", "ns-b", "ns-c"]


class TestCsv:
    def test_crds(self, crd_stat: CRDStat, crd_stat_cluster: CRDStat) -> None:
        crd_stat.fetch_errors = {"b": "403 Forbidden", "a": "500 Internal"}
        rows = _csv(output_csv.render_crds([crd_stat, crd_stat_cluster], 4))
        assert rows[0]["adoption_pct"] == "50.0"
        assert rows[0]["fetch_errors"] == "a: 500 Internal; b: 403 Forbidden"
        assert rows[1]["namespace_count"] == "" and rows[1]["adoption_pct"] == ""

    def test_adoption_has_every_field_and_errors(self, adoption_stat: AdoptionStat) -> None:
        adoption_stat.pdb_count = None
        adoption_stat.fetch_errors = {"pdb_count": "403 Forbidden"}
        [row] = _csv(output_csv.render_adoption([adoption_stat]))
        assert list(row) == [*output_csv.ADOPTION_FIELDS, "fetch_errors"]
        assert row["pdb_count"] == ""
        assert row["fetch_errors"] == "pdb_count: 403 Forbidden"

    def test_istio_views(self, istio_stat: IstioNamespaceStat) -> None:
        [row] = _csv(output_csv.render_istio([istio_stat]))
        assert (row["coverage_pct"], row["proxy_versions"]) == ("75", "1.32.1")
        assert list(_csv(output_csv.render_istio_traffic([istio_stat]))[0])[-1] == "fetch_errors"
        assert _csv(output_csv.render_istio_policies([istio_stat]))[0]["mtls_mode"] == "STRICT"

    def test_service_entries(self, service_entry: ServiceEntryStat) -> None:
        [row] = _csv(output_csv.render_service_entries(ServiceEntryReport([service_entry])))
        assert row["hosts"] == "api.example.com; api2.example.com"
        assert row["ports"] == "443/HTTPS; 80/HTTP"


def test_json_document(adoption_stat: AdoptionStat, istio_stat: IstioNamespaceStat,
                       crd_stat: CRDStat) -> None:
    adoption_stat.vpa_count = None
    meta = output_json.metadata(version="1", context="ctx", backend="kubectl",
                                namespaces=["default"], excluded=["kube-system"], options={})
    doc = json.loads(output_json.render(meta, {
        "adoption": [adoption_stat], "istio": [istio_stat], "crds": [crd_stat]}))
    assert doc["meta"]["context"] == "ctx"
    assert doc["meta"]["excluded_namespaces"] == ["kube-system"]
    assert doc["adoption"][0]["vpa_count"] is None
    assert doc["istio"][0]["coverage_pct"] == 75
    assert doc["crds"][0]["total_instances"] == 5
