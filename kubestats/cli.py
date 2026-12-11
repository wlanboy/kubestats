"""kubestats command-line interface."""
from __future__ import annotations

import logging
import os
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from enum import Enum
from importlib.metadata import PackageNotFoundError
from importlib.metadata import version as package_version
from pathlib import Path
from typing import Annotated, Any, Protocol

import typer
from kubernetes.client.exceptions import ApiException
from rich.console import Console, RenderableType
from rich.logging import RichHandler
from rich.panel import Panel
from rich.progress import Progress, SpinnerColumn, TextColumn, TimeElapsedColumn
from rich.rule import Rule

from . import adoption, doctor, istio, output_csv, output_json, output_table, summary
from . import crds as crd_report
from .api import (
    DEFAULT_WORKERS,
    REQUEST_TIMEOUT_SECONDS,
    Cluster,
    RequestError,
    load_config,
)
from .api import current_context as kube_context
from .api import reason as error_reason
from .models import (
    GVR,
    AdoptionStat,
    CliTool,
    CRDStat,
    FetchError,
    IstioNamespaceStat,
    ServiceEntryReport,
)
from .namespaces import (
    SYSTEM_NAMESPACE_PATTERNS,
    NamespaceSelection,
    filter_namespaces,
    get_namespace,
    get_namespaces,
)

try:
    VERSION = package_version("kubestats")
except PackageNotFoundError:  # running from a source tree without install
    VERSION = "0+unknown"

# Exit codes
EXIT_OK = 0
EXIT_ERROR = 1
EXIT_PARTIAL = 2  # report produced, but some values could not be fetched

# ---------------------------------------------------------------------------
# App setup
# ---------------------------------------------------------------------------

app = typer.Typer(
    name="kubestats",
    help="Kubernetes / OpenShift adoption and mesh statistics, per namespace.",
    add_completion=False,
)
console = Console()  # report data: tables
err_console = Console(stderr=True)  # status, progress, warnings, errors
# Redirected to a file or pipe, Rich assumes 80 columns and truncates wide
# tables. Use a generous width unless the user set COLUMNS.
if not console.is_terminal and "COLUMNS" not in os.environ:
    console.width = 180


class OutputFormat(str, Enum):
    table = "table"
    csv = "csv"
    json = "json"


# ---------------------------------------------------------------------------
# Shared command options
# ---------------------------------------------------------------------------

NamespaceOption = Annotated[str | None, typer.Option(
    "--namespace", "-n",
    help="Limit to one namespace. Disables --exclude, --selector and the system filter.")]
ExcludeOption = Annotated[list[str] | None, typer.Option(
    "--exclude", "-x",
    help="Skip namespaces matching this glob pattern. Repeatable.")]
SelectorOption = Annotated[str | None, typer.Option(
    "--selector", "-l",
    help="Only namespaces matching this label selector, e.g. team=payments.")]
IncludeSystemOption = Annotated[bool, typer.Option(
    "--include-system",
    help="Also report system namespaces (" + ", ".join(SYSTEM_NAMESPACE_PATTERNS) + ").")]
OutputOption = Annotated[OutputFormat, typer.Option(
    "--output", "-o",
    help="Output format: table (default), csv or json.")]
OutputDirOption = Annotated[Path | None, typer.Option(
    "--output-dir",
    help="Write csv/json output to files in this directory instead of stdout.")]
ProbeIgnoreOption = Annotated[list[str] | None, typer.Option(
    "--probe-ignore",
    help="Container name to skip in the PROBES check (injected sidecars). "
         "Repeatable; replaces the default istio-proxy. "
         "Pass an empty string to check every container.")]
MeshRootOption = Annotated[str, typer.Option(
    "--mesh-root-namespace",
    help="Istio root namespace whose PeerAuthentication applies mesh-wide.")]


@dataclass
class _State:
    tool: CliTool = CliTool.kubectl
    kubeconfig: str | None = None
    context: str | None = None
    timeout: float = REQUEST_TIMEOUT_SECONDS
    workers: int = DEFAULT_WORKERS


_state = _State()


def _version_callback(value: bool) -> None:
    if value:
        typer.echo(f"kubestats {VERSION}")
        raise typer.Exit()


def _setup_logging(verbose: bool) -> None:
    handler = RichHandler(console=err_console, show_time=False, show_path=False,
                          markup=False, rich_tracebacks=False)
    log = logging.getLogger("kubestats")
    log.handlers[:] = [handler]
    log.setLevel(logging.DEBUG if verbose else logging.WARNING)
    log.propagate = False


@app.callback()
def _global_options(
    tool: Annotated[CliTool, typer.Option(
        "--tool", "-t",
        help="CLI backend to use: kubectl (default) or oc (OpenShift).",
    )] = CliTool.kubectl,
    kubeconfig: Annotated[str | None, typer.Option(
        "--kubeconfig",
        help="Path to kubeconfig file. Defaults to ~/.kube/config.",
        envvar="KUBECONFIG",
    )] = None,
    context: Annotated[str | None, typer.Option(
        "--context",
        help="Kubeconfig context to use. Defaults to the current context.",
    )] = None,
    request_timeout: Annotated[float, typer.Option(
        "--request-timeout",
        help="Timeout per API request in seconds. After the first timeout or "
             "connection error, all further requests fail at once.",
        min=1,
    )] = REQUEST_TIMEOUT_SECONDS,
    workers: Annotated[int, typer.Option(
        "--workers",
        help="Parallel API requests.",
        min=1, max=32,
    )] = DEFAULT_WORKERS,
    verbose: Annotated[bool, typer.Option(
        "--verbose", "-v",
        help="Log debug messages (fallbacks, skipped API versions) to stderr.",
    )] = False,
    version: Annotated[bool | None, typer.Option(
        "--version", "-V",
        callback=_version_callback,
        is_eager=True,
        help="Show version and exit.",
    )] = None,
) -> None:
    _state.tool = tool
    _state.kubeconfig = kubeconfig
    _state.context = context
    _state.timeout = request_timeout
    _state.workers = workers
    _setup_logging(verbose)


# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------

def _connect() -> Cluster:
    try:
        load_config(kubeconfig=_state.kubeconfig, context=_state.context)
    except Exception as e:  # noqa: BLE001 - CLI boundary: report any config error as a friendly message
        err_console.print(f"[red]Cannot load kubeconfig:[/red] {e}")
        raise typer.Exit(EXIT_ERROR) from None
    return Cluster.connect(backend=_state.tool, timeout=_state.timeout, workers=_state.workers)


@dataclass
class _Filters:
    namespace: str | None
    exclude: list[str] | None
    selector: str | None
    include_system: bool

    def patterns(self) -> list[str]:
        system = [] if self.include_system else list(SYSTEM_NAMESPACE_PATTERNS)
        return system + list(self.exclude or [])


def _select(cluster: Cluster, filters: _Filters) -> NamespaceSelection:
    """The namespaces to evaluate. With --namespace only that one is read, so
    users without cluster-wide list rights on namespaces can still run reports."""
    if filters.namespace:
        try:
            return NamespaceSelection([get_namespace(cluster, filters.namespace)])
        except ApiException as e:
            if e.status != 404:
                raise
            err_console.print(f"[red]Namespace not found:[/red] {filters.namespace}")
            raise typer.Exit(EXIT_ERROR) from None
    selection = filter_namespaces(get_namespaces(cluster, filters.selector), filters.patterns())
    if not selection.namespaces:
        err_console.print("[yellow]No namespaces left after filtering.[/yellow] "
                          "Check --exclude/--selector or use --include-system.")
    return selection


class _HasErrors(Protocol):
    def error_rows(self) -> list[FetchError]: ...


class _Output:
    """Routes rendered reports to the terminal, CSV files or one JSON document."""

    def __init__(self, fmt: OutputFormat, output_dir: Path | None) -> None:
        self.fmt = fmt
        self.output_dir = output_dir
        self.json_reports: dict[str, Any] = {}
        self.written: list[Path] = []
        if output_dir and fmt == OutputFormat.table:
            err_console.print("[yellow]Warning: --output-dir only applies to csv and json "
                              "output, ignoring.[/yellow]")

    def table(self, *renderables: RenderableType) -> None:
        for r in renderables:
            console.print(r)

    def text(self, content: str, name: str) -> None:
        if self.output_dir:
            self.output_dir.mkdir(parents=True, exist_ok=True)
            path = self.output_dir / f"{name}.{self.fmt.value}"
            path.write_text(content, encoding="utf-8")
            self.written.append(path)
        else:
            print(content, end="")

    def report(self, name: str, data: Any, *,
               table: Callable[[], RenderableType | list[Any]] | None = None,
               csv: Callable[[], str] | None = None) -> None:
        if self.fmt == OutputFormat.table and table is not None:
            rendered = table()
            self.table(*(rendered if isinstance(rendered, list) else [rendered]))
        elif self.fmt == OutputFormat.csv and csv is not None:
            self.text(csv(), name)
        elif self.fmt == OutputFormat.json:
            self.json_reports[name.replace("-", "_")] = data

    def finish(self, selection: NamespaceSelection, name: str, options: dict[str, Any]) -> None:
        if self.fmt == OutputFormat.json:
            meta = output_json.metadata(
                version=VERSION,
                context=kube_context(_state.kubeconfig, _state.context),
                backend=_state.tool.value,
                namespaces=selection.names,
                excluded=selection.excluded,
                options=options,
            )
            self.text(output_json.render(meta, self.json_reports), name)
        if self.written:
            err_console.print(f"\n[bold]Reports written to {self.output_dir}/[/bold]")
            for path in self.written:
                err_console.print(f"  [green]{path.name}[/green]")


def _probe_ignore(names: list[str] | None) -> set[str]:
    if names is None:
        return {"istio-proxy"}
    return {n for n in names if n}


def _require_reachable(cluster: Cluster) -> None:
    """Abort when the API server stopped answering: a report of '?' helps nobody."""
    if (e := cluster.transport_error) is not None:
        err_console.print(f"[red]Cannot reach the API server:[/red] {error_reason(e)}")
        raise typer.Exit(EXIT_ERROR)


def _finish_with_errors(*sources: Iterable[_HasErrors]) -> None:
    """List every value that could not be fetched and exit with EXIT_PARTIAL if any."""
    errors = [e for source in sources for s in source for e in s.error_rows()]
    if errors:
        err_console.print(output_table.render_fetch_errors(errors))
        raise typer.Exit(EXIT_PARTIAL)


def _excluded_note(selection: NamespaceSelection) -> str:
    if not selection.excluded:
        return ""
    return f" ({len(selection.excluded)} excluded)"


# ---------------------------------------------------------------------------
# crds command
# ---------------------------------------------------------------------------

@app.command(name="crds")
def crds_command(
    namespace: NamespaceOption = None,
    exclude: ExcludeOption = None,
    selector: SelectorOption = None,
    include_system: IncludeSystemOption = False,
    breakdown: Annotated[bool, typer.Option(
        "--breakdown",
        help="Also show per-namespace instance matrix (table output only).")] = False,
    search: Annotated[str | None, typer.Option(
        "--search", "-s",
        help="Filter by CRD name, kind, or group (case-insensitive substring).")] = None,
    group: Annotated[str | None, typer.Option(
        "--group", "-g",
        help="Filter by API group, e.g. cert-manager.io.")] = None,
    include_empty: Annotated[bool, typer.Option(
        "--all",
        help="Include CRDs with zero instances (installed but unused).")] = False,
    output: OutputOption = OutputFormat.table,
    output_dir: OutputDirOption = None,
) -> None:
    """CRD adoption rate across namespaces."""
    cluster = _connect()
    out = _Output(output, output_dir)
    if breakdown and output != OutputFormat.table:
        err_console.print("[yellow]Warning: --breakdown is only supported with "
                          "--output table, ignoring.[/yellow]")

    selection = _select(cluster, _Filters(namespace, exclude, selector, include_system))
    total = len(selection.namespaces)
    with err_console.status("Collecting CRD statistics…"):
        all_stats = crd_report.get_crd_stats(
            cluster, selection.names, search=search, group_filter=group)
    _require_reachable(cluster)
    stats = crd_report.visible(all_stats, include_empty)

    if output == OutputFormat.table:
        _crd_tables(all_stats, stats, total, breakdown)
    out.report("crds", stats, csv=lambda: output_csv.render_crds(stats, total))
    out.finish(selection, "crds", {"search": search, "group": group, "all": include_empty})
    _finish_with_errors(stats)



def _crd_tables(all_stats: list[CRDStat], stats: list[CRDStat], total: int,
                breakdown: bool) -> None:
    if not stats:
        hidden = len(all_stats)
        hint = (f" [dim]--all shows the {hidden} installed CRD(s) without instances.[/dim]"
                if hidden else "")
        err_console.print(f"No CRD with instances in the selected namespaces.{hint}")
        return
    console.print(output_table.render_crds(stats, total))
    if breakdown:
        console.print(output_table.render_crds_per_namespace(
            stats, output_table.crd_breakdown_namespaces(stats)))


# ---------------------------------------------------------------------------
# adoption command
# ---------------------------------------------------------------------------

@app.command(name="adoption")
def adoption_command(
    namespace: NamespaceOption = None,
    exclude: ExcludeOption = None,
    selector: SelectorOption = None,
    include_system: IncludeSystemOption = False,
    probe_ignore: ProbeIgnoreOption = None,
    output: OutputOption = OutputFormat.table,
    output_dir: OutputDirOption = None,
) -> None:
    """Adoption metrics per namespace: workloads, hygiene, platform features."""
    cluster = _connect()
    out = _Output(output, output_dir)
    selection = _select(cluster, _Filters(namespace, exclude, selector, include_system))

    with err_console.status("Collecting adoption metrics…"):
        stats = adoption.get_adoption_stats(
            cluster, selection.names, probe_ignore=_probe_ignore(probe_ignore))
    _require_reachable(cluster)

    out.report("adoption", stats,
               table=lambda: output_table.render_adoption(stats),
               csv=lambda: output_csv.render_adoption(stats))
    out.finish(selection, "adoption", {"probe_ignore": sorted(_probe_ignore(probe_ignore))})
    _finish_with_errors(stats)


# ---------------------------------------------------------------------------
# istio command
# ---------------------------------------------------------------------------

@app.command(name="istio")
def istio_command(
    traffic: Annotated[bool, typer.Option(
        "--traffic",
        help="Show traffic resources (VirtualServices, DestinationRules, Gateways, ...).")] = False,
    external: Annotated[bool, typer.Option(
        "--external",
        help="Show external services (ServiceEntries).")] = False,
    policies: Annotated[bool, typer.Option(
        "--policies",
        help="Show security policies (mTLS, AuthorizationPolicies, RequestAuthentications).")
    ] = False,
    namespace: NamespaceOption = None,
    exclude: ExcludeOption = None,
    selector: SelectorOption = None,
    include_system: IncludeSystemOption = False,
    mesh_root_namespace: MeshRootOption = istio.DEFAULT_MESH_ROOT_NAMESPACE,
    output: OutputOption = OutputFormat.table,
    output_dir: OutputDirOption = None,
) -> None:
    """Istio service mesh usage per namespace."""
    cluster = _connect()
    out = _Output(output, output_dir)
    selection = _select(cluster, _Filters(namespace, exclude, selector, include_system))

    # Default: show enrollment when no specific flag is given
    show_enrollment = not any([traffic, external, policies])

    stats: list[IstioNamespaceStat] = []
    if show_enrollment or traffic or policies:
        with err_console.status("Collecting Istio statistics…"):
            stats = istio.get_istio_stats(cluster, selection.namespaces,
                                          mesh_root_namespace=mesh_root_namespace)
    entries = ServiceEntryReport()
    if external:
        with err_console.status("Collecting ServiceEntries…"):
            entries = istio.get_service_entries(cluster, selection.names)
    _require_reachable(cluster)

    if output == OutputFormat.json:
        # One document: all Istio stats under "istio", whatever the view flags.
        if stats:
            out.report("istio", stats)
        if external:
            out.report("service_entries", entries.entries)
    else:
        views = [
            (show_enrollment, "istio", output_table.render_istio, output_csv.render_istio),
            (traffic, "istio-traffic", output_table.render_istio_traffic,
             output_csv.render_istio_traffic),
            (policies, "istio-policies", output_table.render_istio_policies,
             output_csv.render_istio_policies),
        ]
        for enabled, name, table_fn, csv_fn in views:
            if enabled:
                out.report(name, stats, table=lambda f=table_fn: f(stats),
                           csv=lambda f=csv_fn: f(stats))
        if external:
            out.report("istio-external", entries,
                       table=lambda: output_table.render_service_entries(entries.entries),
                       csv=lambda: output_csv.render_service_entries(entries))
    out.finish(selection, "istio", {"mesh_root_namespace": mesh_root_namespace})
    _finish_with_errors(stats, [entries])


# ---------------------------------------------------------------------------
# all command
# ---------------------------------------------------------------------------

@dataclass
class Report:
    """Everything `all` collects."""
    crds: list[CRDStat] = field(default_factory=list)
    adoption: list[AdoptionStat] = field(default_factory=list)
    istio: list[IstioNamespaceStat] = field(default_factory=list)
    entries: ServiceEntryReport = field(default_factory=ServiceEntryReport)

    @property
    def figures(self) -> list[summary.Figure]:
        return summary.cluster_figures(self.adoption, self.istio)

    @property
    def proxy_versions(self) -> list[str]:
        return summary.istio_totals(self.istio).proxy_versions


def _collect_all(cluster: Cluster, selection: NamespaceSelection, probe_ignore: set[str],
                 mesh_root_namespace: str) -> Report:
    report = Report()
    names = selection.names
    with Progress(
        SpinnerColumn(finished_text="[green]✓[/green]"),
        TextColumn("{task.description}"),
        TimeElapsedColumn(),
        console=err_console,
    ) as progress:
        def step(label: str, fn: Callable[[], Any]) -> Any:
            task = progress.add_task(label, total=1)
            result = fn()
            progress.update(task, completed=1)
            return result

        all_crds = step("[1/4] CRD statistics",
                        lambda: crd_report.get_crd_stats(cluster, names))
        report.crds = crd_report.visible(all_crds, include_empty=False)
        report.adoption = step("[2/4] Adoption metrics", lambda: adoption.get_adoption_stats(
            cluster, names, probe_ignore=probe_ignore))
        report.istio = step("[3/4] Istio stats", lambda: istio.get_istio_stats(
            cluster, selection.namespaces, mesh_root_namespace=mesh_root_namespace))
        report.entries = step("[4/4] Service entries",
                              lambda: istio.get_service_entries(cluster, names))
    return report


@app.command(name="all")
def run_all(
    namespace: NamespaceOption = None,
    exclude: ExcludeOption = None,
    selector: SelectorOption = None,
    include_system: IncludeSystemOption = False,
    breakdown: Annotated[bool, typer.Option(
        "--breakdown",
        help="Include per-namespace CRD instance matrix (table output only).")] = False,
    probe_ignore: ProbeIgnoreOption = None,
    mesh_root_namespace: MeshRootOption = istio.DEFAULT_MESH_ROOT_NAMESPACE,
    output: OutputOption = OutputFormat.table,
    output_dir: Annotated[Path | None, typer.Option(
        "--output-dir",
        help="Write output file(s) to this directory. Required for --output csv.")] = None,
) -> None:
    """Run all reports, with a cluster summary first."""
    if output == OutputFormat.csv and output_dir is None:
        err_console.print("[red]--output-dir is required for --output csv with 'all'[/red]")
        raise typer.Exit(EXIT_ERROR)
    if breakdown and output != OutputFormat.table:
        err_console.print("[yellow]Warning: --breakdown is only supported with "
                          "--output table, ignoring.[/yellow]")

    cluster = _connect()
    out = _Output(output, output_dir)
    selection = _select(cluster, _Filters(namespace, exclude, selector, include_system))
    total_ns = len(selection.namespaces)

    err_console.print(Panel(
        f"[bold]kubestats[/bold] ({_state.tool.value}): all reports\n"
        f"Namespaces: [cyan]{total_ns}[/cyan]{_excluded_note(selection)}  "
        f"Output: [cyan]{output.value}[/cyan]"
        + (f"  Dir: [cyan]{output_dir}[/cyan]" if output_dir else ""),
        expand=False,
    ))
    report = _collect_all(cluster, selection, _probe_ignore(probe_ignore), mesh_root_namespace)
    _require_reachable(cluster)

    if output == OutputFormat.table:
        _table_all(report, total_ns, breakdown)
    elif output == OutputFormat.csv:
        for name, content in _csv_all(report, total_ns).items():
            out.text(content, name)
    else:
        out.json_reports.update({
            "summary": report.figures,
            "crds": report.crds,
            "adoption": report.adoption,
            "istio": report.istio,
            "service_entries": report.entries.entries,
        })
    out.finish(selection, "report", {"mesh_root_namespace": mesh_root_namespace,
                                     "probe_ignore": sorted(_probe_ignore(probe_ignore))})
    _finish_with_errors(report.crds, report.adoption, report.istio, [report.entries])


def _table_all(report: Report, total_ns: int, breakdown: bool) -> None:
    sections: list[tuple[str, list[RenderableType]]] = [
        ("Cluster Summary", [output_table.render_summary(report.figures, report.proxy_versions)]),
        ("Custom Resource Adoption",
         [output_table.render_crds(report.crds, total_ns)] if report.crds else []),
        ("Adoption Metrics", list(output_table.render_adoption(report.adoption))),
        ("Istio Enrollment", [output_table.render_istio(report.istio)]),
        ("Istio Traffic Resources", [output_table.render_istio_traffic(report.istio)]),
        ("Istio Security Policies", [output_table.render_istio_policies(report.istio)]),
        ("Istio External Services",
         [output_table.render_service_entries(report.entries.entries)]
         if report.entries.entries else []),
    ]
    if breakdown and report.crds:
        sections.append(("CRD Instances per Namespace", [output_table.render_crds_per_namespace(
            report.crds, output_table.crd_breakdown_namespaces(report.crds))]))
    console.print()
    for title, tables in sections:
        console.print(Rule(f"[bold]{title}[/bold]"))
        if not tables:
            console.print("[dim]Nothing found in the selected namespaces.[/dim]\n")
        for table in tables:
            console.print(table)


def _csv_all(report: Report, total_ns: int) -> dict[str, str]:
    return {
        "summary": output_csv.render_summary(report.figures),
        "crds": output_csv.render_crds(report.crds, total_ns),
        "adoption": output_csv.render_adoption(report.adoption),
        "istio": output_csv.render_istio(report.istio),
        "istio-traffic": output_csv.render_istio_traffic(report.istio),
        "istio-policies": output_csv.render_istio_policies(report.istio),
        "istio-external": output_csv.render_service_entries(report.entries),
    }


# ---------------------------------------------------------------------------
# doctor command
# ---------------------------------------------------------------------------

@app.command(name="doctor")
def doctor_command(
    namespace: NamespaceOption = None,
    mesh_root_namespace: MeshRootOption = istio.DEFAULT_MESH_ROOT_NAMESPACE,
) -> None:
    """Check whether the current user may list everything the reports read."""
    cluster = _connect()

    def installed(gvr: GVR) -> bool:
        return any(cluster.served(gvr, v) is not False for v in gvr.versions)

    with err_console.status("Checking permissions…"):
        perms = doctor.check_permissions(_state.tool, namespace, installed=installed,
                                         mesh_root_namespace=mesh_root_namespace)
    console.print(output_table.render_permissions(perms))
    missing = [p for p in perms if p.missing]
    if missing:
        err_console.print(
            f"[yellow]{len(missing)} permission(s) missing.[/yellow] The affected values show "
            "as '?'. deploy/rbac.yaml contains a ClusterRole with all of them.")
        raise typer.Exit(EXIT_PARTIAL)
    err_console.print("[green]All permissions present.[/green]")


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def _api_error_message(e: ApiException) -> str:
    detail = error_reason(e)
    if isinstance(e, RequestError):
        detail += f" (GET {e.path})"
    if e.status == 403:
        detail += ("\nRun 'kubestats doctor' to see missing permissions; "
                   "deploy/rbac.yaml contains a matching ClusterRole.")
    return detail


def main() -> None:
    try:
        app()
    except ApiException as e:  # CLI boundary: API errors outside per-metric collection
        err_console.print(f"[red]Kubernetes API error:[/red] {_api_error_message(e)}")
        raise SystemExit(EXIT_ERROR) from None


if __name__ == "__main__":
    main()
