"""Rich table rendering: returns renderables, never prints directly."""
from __future__ import annotations

from collections.abc import Callable, Sequence

from rich import box
from rich.table import Table

from .doctor import Permission
from .models import (
    CLUSTER_KEY,
    AdoptionStat,
    CRDStat,
    FetchError,
    IstioNamespaceStat,
    ServiceEntryStat,
)
from .summary import Figure, adoption_totals, istio_totals

UNKNOWN = "?"   # value could not be fetched (see the fetch error list)
NA = "n/a"

_MTLS_COLOR: dict[str, str] = {
    "STRICT": "green",
    "PERMISSIVE": "yellow",
    "DISABLE": "red",
    "none": "dim",
}


def _n(value: object) -> str:
    """Cell text for a value; None (not fetched) becomes '?'."""
    return UNKNOWN if value is None else str(value)


def _of(part: int | None, whole: int | None) -> str:
    """'part/whole', '?' if either is unknown."""
    if part is None or whole is None:
        return UNKNOWN
    return f"{part}/{whole}"


def _pct(part: int | None, whole: int | None) -> str:
    if part is None or whole is None:
        return UNKNOWN
    if whole == 0:
        return NA
    return f"{part * 100 // whole}%"


def _yn(value: bool | None) -> str:
    if value is None:
        return UNKNOWN
    return "[green]yes[/green]" if value else "[red]no[/red]"


def _table(title: str, first_column: str) -> Table:
    """A table with the standard styling and its first (identifying) column.

    Headers never wrap and keep their full width; when the terminal is too
    narrow, the first column folds instead of turning headers into '…'.
    """
    table = Table(title=title, box=box.SIMPLE_HEAD, collapse_padding=True, pad_edge=False)
    table.add_column(first_column, style="cyan", overflow="fold", min_width=8)
    return table


def _col(table: Table, header: str, justify: str = "right") -> None:
    table.add_column(header, justify=justify, no_wrap=True,  # type: ignore[arg-type]
                     min_width=max(len(line) for line in header.split("\n")))


# ---------------------------------------------------------------------------
# CRD adoption
# ---------------------------------------------------------------------------

def render_crds(stats: list[CRDStat], total_namespaces: int) -> Table:
    table = _table("Custom Resource Adoption", "CRD")
    _col(table, "SCOPE", "left")
    _col(table, "NAMESPACES")
    _col(table, "INSTANCES")
    _col(table, "ADOPTION")

    for s in stats:
        # With fetch errors the counts are lower bounds: "3+?" instead of "3".
        unknown = f"+{UNKNOWN}" if s.fetch_errors else ""
        if s.namespaced:
            namespaces = f"{s.namespace_count}{unknown} / {total_namespaces}"
            adoption = _pct(s.namespace_count, total_namespaces) + unknown
        else:
            namespaces = adoption = NA
        table.add_row(s.name, "namespaced" if s.namespaced else "cluster",
                      namespaces, f"{s.total_instances}{unknown}", adoption)
    return table


def render_crds_per_namespace(stats: list[CRDStat], namespace_names: list[str]) -> Table:
    """Per-namespace breakdown: rows = namespaces, columns = CRDs."""
    table = _table("CRD Instances per Namespace", "NAMESPACE")
    for s in stats:
        table.add_column(f"{s.kind}\n[dim]{s.group}[/dim]", justify="right", no_wrap=True)
    for ns in namespace_names:
        table.add_row(ns, *(
            UNKNOWN if ns in s.fetch_errors else str(s.instances_by_namespace.get(ns, 0))
            for s in stats))
    return table


def crd_breakdown_namespaces(stats: list[CRDStat]) -> list[str]:
    names = {ns for s in stats for ns in (*s.instances_by_namespace, *s.fetch_errors)}
    # "(cluster)" sorts first by its parenthesis
    return sorted(names, key=lambda n: (n != CLUSTER_KEY, n))


# ---------------------------------------------------------------------------
# Adoption: three tables, each narrow enough for a normal terminal
# ---------------------------------------------------------------------------

def _adoption_table(title: str, stats: list[AdoptionStat],
                    columns: Sequence[tuple[str, Callable[[AdoptionStat], str], str]],
                    total_columns: Sequence[Callable[[AdoptionStat, int], str]] | None = None,
                    ) -> Table:
    table = _table(title, "NAMESPACE")
    for header, _, justify in columns:
        _col(table, header, justify)
    for s in stats:
        table.add_row(s.namespace, *(cell(s) for _, cell, _ in columns))
    if len(stats) > 1:
        t = adoption_totals(stats)
        table.add_section()
        cells = ([cell(t, len(stats)) for cell in total_columns] if total_columns
                 else [cell(t) for _, cell, _ in columns])
        table.add_row("[bold]TOTAL[/bold]", *cells)
    return table


def render_adoption_workloads(stats: list[AdoptionStat]) -> Table:
    show_oc = any(s.deploymentconfig_count != 0 for s in stats)
    cols: list[tuple[str, Callable[[AdoptionStat], str], str]] = [
        ("PODS", lambda s: _n(s.pod_count), "right"),
        ("DEPLOY", lambda s: _n(s.deployment_count), "right"),
        ("STS", lambda s: _n(s.statefulset_count), "right"),
        ("DS", lambda s: _n(s.daemonset_count), "right"),
        ("CRON", lambda s: _n(s.cronjob_count), "right"),
        ("JOBS", lambda s: _n(s.job_count), "right"),
        ("PVC", lambda s: _n(s.pvc_count), "right"),
        ("SA", lambda s: _n(s.serviceaccount_count), "right"),
    ]
    if show_oc:
        cols.append(("DC", lambda s: _n(s.deploymentconfig_count), "right"))
    return _adoption_table("Workloads per Namespace", stats, cols)


_HYGIENE: list[tuple[str, Callable[[AdoptionStat], str], str]] = [
    ("REQUESTS", lambda s: _of(s.pods_with_requests, s.pod_count), "right"),
    ("MEM-LIM", lambda s: _of(s.pods_with_memory_limit, s.pod_count), "right"),
    ("CPU-LIM", lambda s: _of(s.pods_with_cpu_limit, s.pod_count), "right"),
    ("PROBES", lambda s: _of(s.pods_with_probes, s.probe_pod_count), "right"),
    ("PDB", lambda s: _of(s.pdb_covered_workloads, s.replicated_workloads), "right"),
    ("HPA", lambda s: _n(s.hpa_count), "right"),
    ("KEDA", lambda s: _n(s.keda_count), "right"),
    ("VPA", lambda s: _n(s.vpa_count), "right"),
]


def render_adoption_hygiene(stats: list[AdoptionStat]) -> Table:
    return _adoption_table("Workload Hygiene per Namespace", stats, _HYGIENE)


def render_adoption_platform(stats: list[AdoptionStat]) -> Table:
    show_oc = any(s.route_count != 0 for s in stats)
    cols: list[tuple[str, Callable[[AdoptionStat], str], str]] = [
        ("NETPOL", lambda s: _yn(s.has_network_policy), "center"),
        ("QUOTA", lambda s: _yn(s.has_resource_quota), "center"),
        ("LIMITRANGE", lambda s: _yn(s.has_limit_range), "center"),
        ("INGRESS", lambda s: _n(s.ingress_count), "right"),
        ("GATEWAY", lambda s: _n(s.gateway_count), "right"),
        ("GW-ROUTES", lambda s: _n(s.gateway_route_count), "right"),
    ]
    if show_oc:
        cols.append(("ROUTES", lambda s: _n(s.route_count), "right"))

    # In the TOTAL row the yes/no columns become "namespaces with it / all".
    def share(attr: str) -> Callable[[AdoptionStat, int], str]:
        return lambda t, n: _of(getattr(t, attr), n)

    def same(cell: Callable[[AdoptionStat], str]) -> Callable[[AdoptionStat, int], str]:
        return lambda t, _n_namespaces: cell(t)

    totals = [share("has_network_policy"), share("has_resource_quota"),
              share("has_limit_range")] + [same(col[1]) for col in cols[3:]]
    return _adoption_table("Guardrails and Traffic per Namespace", stats, cols, totals)


def render_adoption_gitops(stats: list[AdoptionStat]) -> Table:
    return _adoption_table("GitOps per Namespace", stats, [
        ("FLUX", lambda s: _n(s.flux_resources), "right"),
        ("ARGO", lambda s: _n(s.argocd_resources), "right"),
        ("MANAGED", lambda s: _of(s.gitops_workloads, s.workload_count), "right"),
    ])


def render_adoption(stats: list[AdoptionStat]) -> list[Table]:
    return [render_adoption_workloads(stats), render_adoption_hygiene(stats),
            render_adoption_platform(stats), render_adoption_gitops(stats)]


# ---------------------------------------------------------------------------
# Istio
# ---------------------------------------------------------------------------

def render_istio(stats: list[IstioNamespaceStat]) -> Table:
    """Enrollment. Columns without data in any namespace are left out."""
    table = _table("Istio Namespace Enrollment", "NAMESPACE")

    def shown(attr: str) -> bool:
        return any(getattr(s, attr) for s in stats)

    columns: list[tuple[str, Callable[[IstioNamespaceStat], str]]] = [
        ("PODS", lambda s: _n(s.pod_count)),
        ("ELIG", lambda s: _n(s.mesh_eligible_pods)),
        ("SIDECAR", lambda s: _n(s.sidecar_count)),
    ]
    if shown("ambient_count"):
        columns.append(("AMBIENT", lambda s: _n(s.ambient_count)))
    columns.append(("MESH%", lambda s: _pct(s.meshed_pods, s.mesh_eligible_pods)))
    if shown("missing_sidecar_count"):
        columns.append(("MISSING", lambda s: (f"[yellow]{s.missing_sidecar_count}[/yellow]"
                                              if s.missing_sidecar_count
                                              else _n(s.missing_sidecar_count))))
    if shown("opt_out_count"):
        columns.append(("OPT-OUT", lambda s: _n(s.opt_out_count)))
    if shown("gateway_pod_count"):
        columns.append(("GW", lambda s: _n(s.gateway_pod_count)))
    show_proxy = shown("proxy_versions")

    _col(table, "INJECTION", "center")
    for header, _ in columns:
        _col(table, header)
    if show_proxy:
        table.add_column("PROXY", overflow="fold")
    table.caption = ("ELIG pods that can join the mesh (no gateways, hostNetwork or static "
                     "pods), MESH% of them with sidecar or ambient, GW Istio gateway pods")

    def row(s: IstioNamespaceStat, injection: str) -> list[str]:
        cells = [injection, *(cell(s) for _, cell in columns)]
        if show_proxy:
            cells.append(", ".join(s.proxy_versions))
        return cells

    for s in stats:
        color = "green" if s.injection_enabled else "red"
        table.add_row(s.namespace, *row(s, f"[{color}]{s.injection_mode}[/{color}]"))
    if len(stats) > 1:
        table.add_section()
        injected = sum(1 for s in stats if s.injection_enabled)
        table.add_row("[bold]TOTAL[/bold]", *row(istio_totals(stats), f"{injected}/{len(stats)}"))
    return table


def _count_table(title: str, stats: list[IstioNamespaceStat],
                 columns: Sequence[tuple[str, str]]) -> Table:
    table = _table(title, "NAMESPACE")
    for header, _ in columns:
        _col(table, header)
    rows = list(stats)
    for s in rows:
        table.add_row(s.namespace, *(_n(getattr(s, f)) for _, f in columns))
    if len(rows) > 1:
        t = istio_totals(rows)
        table.add_section()
        table.add_row("[bold]TOTAL[/bold]", *(_n(getattr(t, f)) for _, f in columns))
    return table


def render_istio_traffic(stats: list[IstioNamespaceStat]) -> Table:
    table = _count_table("Istio Traffic Resources per Namespace", stats, [
        ("VS", "virtual_services"),
        ("DR", "destination_rules"),
        ("GW", "gateways"),
        ("SE", "service_entries"),
        ("WE", "workload_entries"),
        ("SIDECAR", "sidecars"),
        ("ENVOYFILTER", "envoy_filters"),
        ("TELEMETRY", "telemetries"),
    ])
    table.caption = ("VS VirtualService, DR DestinationRule, GW Gateway, "
                     "SE ServiceEntry, WE WorkloadEntry")
    return table


def render_istio_policies(stats: list[IstioNamespaceStat]) -> Table:
    table = _table("Istio Security Policies per Namespace", "NAMESPACE")
    _col(table, "PEERAUTH")
    _col(table, "AUTHZ")
    _col(table, "REQAUTH")
    table.add_column("mTLS", justify="center", min_width=6)
    _col(table, "OVERRIDES")
    table.caption = ("PEERAUTH PeerAuthentication, AUTHZ AuthorizationPolicy, "
                     "REQAUTH RequestAuthentication")

    for s in stats:
        mode = _n(s.mtls_mode)
        # "STRICT (mesh)" is colored like "STRICT"
        color = _MTLS_COLOR.get(mode.split(" ", 1)[0], "white")
        overrides = _n(s.mtls_overrides)
        if s.mtls_overrides:
            overrides = f"[yellow]{overrides}[/yellow]"
        table.add_row(
            s.namespace,
            _n(s.peer_authentications),
            _n(s.authorization_policies),
            _n(s.request_authentications),
            f"[{color}]{mode}[/{color}]",
            overrides,
        )
    return table


def render_service_entries(entries: list[ServiceEntryStat]) -> Table:
    table = _table("Istio External Services (ServiceEntries)", "NAMESPACE")
    table.add_column("NAME", no_wrap=True)
    table.add_column("HOSTS")
    table.add_column("RESOLUTION", justify="center")
    table.add_column("PORTS")
    for e in entries:
        table.add_row(e.namespace, e.name, ", ".join(e.hosts), e.resolution, ", ".join(e.ports))
    return table


# ---------------------------------------------------------------------------
# Cluster summary, permissions, fetch errors
# ---------------------------------------------------------------------------

def render_summary(figures: list[Figure], proxy_versions: list[str]) -> Table:
    table = Table(title="Cluster Summary", box=box.SIMPLE_HEAD)
    table.add_column("AREA", style="cyan", no_wrap=True)
    table.add_column("METRIC")
    _col(table, "VALUE")
    _col(table, "SHARE")
    for f in figures:
        table.add_row(f.area, f.metric, f"{_of(f.part, f.total)} {f.unit}",
                      _pct(f.part, f.total))
    if proxy_versions:
        versions = ", ".join(proxy_versions)
        if len(proxy_versions) > 1:
            versions = f"[yellow]{versions}[/yellow]"
        table.add_row("Mesh", "istio-proxy versions in use", versions, "")
    return table


def render_permissions(perms: list[Permission]) -> Table:
    table = Table(title="Permissions (verb: list)", box=box.SIMPLE_HEAD)
    table.add_column("RESOURCE", style="cyan", no_wrap=True)
    table.add_column("SCOPE")
    table.add_column("ALLOWED", justify="center")
    table.add_column("USED BY")
    table.add_column("DETAIL", style="dim")
    for perm in perms:
        if not perm.installed:
            allowed = "[dim]-[/dim]"
        else:
            allowed = UNKNOWN if perm.allowed is None else _yn(perm.allowed)
        table.add_row(perm.gvr.label, perm.scope, allowed, perm.used_by, perm.detail)
    return table


def render_fetch_errors(errors: list[FetchError]) -> Table:
    table = _table(f"Fetch errors (values shown as '{UNKNOWN}' are unknown, not zero)",
                   "NAMESPACE")
    table.add_column("METRIC")
    table.add_column("REASON", style="red")
    for e in sorted(errors, key=lambda e: (e.namespace, e.metric)):
        table.add_row(e.namespace, e.metric, e.reason)
    return table
