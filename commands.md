# kubestats command reference

This page documents every `analytics` command with its options, output columns and example output. It also explains the CSV output, how kubestats treats values it could not fetch, and how it sends requests to the API server.

## Command overview

| Command | Report |
| --- | --- |
| `analytics crds` | Instances of each CRD and the share of namespaces that use it |
| `analytics adoption` | Per-namespace counts for platform capabilities such as limits, probes, NetworkPolicies and GitOps resources |
| `analytics istio` | Istio enrollment, traffic policies, security policies and ServiceEntries per namespace |
| `analytics all` | All of the above in one run |

Global options (`--tool`, `--kubeconfig`, `--context`, `--version`) go before the command. The [README](README.md#global-options) describes them.

## Options shared by all commands

| Option | Description |
| --- | --- |
| `--namespace`, `-n NS` | Evaluate only this namespace. |
| `--output`, `-o [table\|csv]` | Output format, `table` by default. |
| `--output-dir DIR` | Write CSV files to this directory instead of stdout. kubestats creates the directory if it does not exist. |

With `--namespace`, kubestats reads only that one namespace and does not list all namespaces. Users without the right to list namespaces cluster-wide can still run reports this way. In `oc` mode kubestats reads the OpenShift Project first and falls back to the Namespace. If the namespace does not exist, kubestats prints `Namespace not found: <name>` and exits with code 1 before it collects any data. If reading the namespace fails for another reason, kubestats logs a warning and continues without the namespace labels.

`--output-dir` only applies to CSV output. With `--output table`, kubestats prints the tables to the terminal and ignores the directory.

## `analytics crds`

This command shows the CRD adoption rate, that is how many instances of each CRD exist and in how many namespaces.

```bash
uv run analytics crds [--namespace NS] [--breakdown] [--search TEXT] [--group GROUP]
                      [--all] [--output table|csv] [--output-dir DIR]
```

| Option | Description |
| --- | --- |
| `--breakdown` | Also show the instance count per namespace and CRD. Table output only. With `--output csv`, kubestats prints a warning and ignores the option. |
| `--search`, `-s TEXT` | Keep only CRDs whose name, kind or group contains `TEXT` (case-insensitive substring). |
| `--group`, `-g GROUP` | Keep only CRDs whose API group contains `GROUP` (case-insensitive substring), for example `cert-manager.io`. |
| `--all` | Include CRDs with zero instances, that is CRDs that are installed but unused. |

Output (`--output table`):

```text
                 Custom Resource Adoption
 CRD                                         NAMESPACES  INSTANCES  ADOPTION
 helmreleases.helm.toolkit.fluxcd.io        19 / 24      91         79%
 certificates.cert-manager.io               12 / 24      42         50%
 kustomizations.kustomize.toolkit.fluxcd.io 14 / 24      34         58%
 issuers.cert-manager.io                     8 / 24      18         33%
 backupschedules.velero.io                   2 / 24       5          8%
```

kubestats sorts the table by the number of instances, highest first. It shows only CRDs with at least one instance, unless `--all` is set. A CRD whose count kubestats could not fetch in some namespace also stays in the list (see [Values that could not be fetched](#values-that-could-not-be-fetched)).

kubestats lists the instances of each CRD through its storage version. kubestats counts cluster-scoped CRDs cluster-wide under the key `(cluster)`, which counts as one namespace in the `NAMESPACES` and `ADOPTION` columns. `ADOPTION` is the share of evaluated namespaces with at least one instance, rounded down to a whole percent in the table.

With `--breakdown`, a second table shows the raw instance count per namespace and CRD. Each column header shows the CRD kind with its API group below it. The rows are the namespaces that have at least one instance or a fetch error, sorted by name. The example is shortened to three CRDs:

```text
                    CRD Instances per Namespace
 NAMESPACE    HelmRelease             Certificate      BackupSchedule
              helm.toolkit.fluxcd.io  cert-manager.io  velero.io
 platform     12                      8                4
 team-alpha   5                       3                1
 team-beta    2                       0                0
```

CSV columns: `name`, `group`, `kind`, `plural`, `namespaced`, `namespace_count`, `total_namespaces`, `total_instances`, `adoption_pct` (rounded to one decimal place), `fetch_errors`.

Examples:

```bash
# All namespaces, table output
uv run analytics crds

# Limit to one namespace
uv run analytics crds --namespace platform

# Show per-namespace instance matrix below the summary table
uv run analytics crds --breakdown

# Filter by CRD name, kind, or group (case-insensitive substring)
uv run analytics crds --search certificate
uv run analytics crds -s helmrelease

# Filter by API group (substring, so fluxcd.io matches all Flux groups)
uv run analytics crds --group cert-manager.io
uv run analytics crds -g fluxcd.io

# Include CRDs with zero instances (installed but unused)
uv run analytics crds --all

# Combine filters with breakdown
uv run analytics crds --group istio.io --breakdown --namespace team-alpha

# Export as CSV
uv run analytics crds --output csv > crds.csv

# OpenShift, same flags, uses Projects as namespace source
uv run analytics --tool oc crds --breakdown
```

## `analytics adoption`

This command shows per-namespace adoption metrics as raw counts for key platform capabilities.

```bash
uv run analytics adoption [--namespace NS] [--probe-ignore NAME]...
                          [--output table|csv] [--output-dir DIR]
```

| Option | Description |
| --- | --- |
| `--probe-ignore NAME` | Container name to skip in the `PROBES` check. The option is repeatable and replaces the default `istio-proxy`. `--probe-ignore ""` checks every container. |

Standard output (`kubectl`):

```text
             Adoption Rate per Namespace
 NAMESPACE    PODS  LIMITS  PROBES  NETPOL  QUOTA  LIMITRANGE  DEPLOYS  STS  INGRESS  PVC  SA  PDB  HPA  VPA  FLUX  ARGO
 team-alpha   8     8/8     6/8     yes     yes    no          3        1    2        4    3   1    1    0    5     0
 team-beta    5     2/5     0/5     no      no     no          2        0    1        0    1   0    0    0    2     0
 platform     14    14/14   14/14   yes     yes    yes         7        2    4        9    6   4    3    1    12    0
```

OpenShift output (`--tool oc`) with the two extra columns:

```text
             Adoption Rate per Namespace
 NAMESPACE    PODS  LIMITS  PROBES  NETPOL  QUOTA  LIMITRANGE  DEPLOYS  STS  INGRESS  PVC  SA  PDB  HPA  VPA  FLUX  ARGO  ROUTES  DC
 team-alpha   8     8/8     6/8     yes     yes    no          3        1    2        4    3   1    1    0    5     0     2       1
 team-beta    5     2/5     0/5     no      no     no          2        0    1        0    1   0    0    0    2     0     1       0
 platform     14    14/14   14/14   yes     yes    yes         7        2    4        9    6   4    3    1    12    0     8       3
```

The `ROUTES` and `DC` columns only appear when at least one namespace has data. kubestats queries Routes and DeploymentConfigs only in `oc` mode, so the columns stay hidden on plain Kubernetes clusters.

| Column | Source |
| --- | --- |
| `PODS` | count of Pods in the namespace |
| `LIMITS` | pods in which every container sets both a CPU and a memory limit (`pods_with_limits / pod_count`) |
| `PROBES` | pods in which every container has both a liveness and a readiness probe (`pods_with_probes / pod_count`). The check skips injected sidecars, by default `istio-proxy`, which has a readiness probe but no liveness probe. A pod that consists only of skipped containers counts as a pod without probes. `--probe-ignore NAME` (repeatable) replaces the list of skipped containers, `--probe-ignore ""` checks every container. |
| `NETPOL` | at least one `NetworkPolicy` in the namespace |
| `QUOTA` | at least one `ResourceQuota` in the namespace |
| `LIMITRANGE` | at least one `LimitRange` in the namespace |
| `DEPLOYS` | count of `Deployments` |
| `STS` | count of `StatefulSets` |
| `INGRESS` | count of `Ingress` resources |
| `PVC` | count of `PersistentVolumeClaims` in the namespace |
| `SA` | count of `ServiceAccounts` in the namespace (includes the default one) |
| `PDB` | count of `PodDisruptionBudgets` |
| `HPA` | count of Deployments that a `HorizontalPodAutoscaler` targets by name |
| `VPA` | count of `VerticalPodAutoscalers` (`autoscaling.k8s.io/v1`) |
| `FLUX` | sum of `HelmReleases` and `Kustomizations`. kubestats tries the API versions `v2`, `v2beta2`, `v2beta1` (HelmRelease) and `v1`, `v1beta2`, `v1beta1` (Kustomization) in this order and uses the first one the cluster serves. |
| `ARGO` | count of ArgoCD `Applications` (`argoproj.io/v1alpha1`) |
| `ROUTES` | count of OpenShift `Routes` (`route.openshift.io/v1`), `oc` mode only |
| `DC` | count of `DeploymentConfigs` (`apps.openshift.io/v1`), `oc` mode only |

CSV columns: `namespace`, `pod_count`, `pods_with_limits`, `pods_with_probes`, `has_network_policy`, `has_resource_quota`, `has_limit_range`, `deployment_count`, `statefulset_count`, `ingress_count`, `pvc_count`, `serviceaccount_count`, `pdb_count`, `hpa_count`, `vpa_count`, `flux_resources`, `argocd_resources`, `route_count`, `deploymentconfig_count`. The CSV always contains `route_count` and `deploymentconfig_count`. In `kubectl` mode both are `0`.

Examples:

```bash
# All namespaces
uv run analytics adoption

# Limit to one namespace
uv run analytics adoption --namespace team-alpha
uv run analytics adoption -n platform

# Export as CSV to stdout
uv run analytics adoption --output csv > adoption.csv

# Write output to a directory (file: adoption.csv)
uv run analytics adoption --output csv --output-dir ./out/

# OpenShift, includes ROUTES and DC columns
uv run analytics --tool oc adoption

# OpenShift, single namespace, CSV export
uv run analytics --tool oc adoption --namespace team-alpha --output csv > adoption.csv
```

## `analytics istio`

This command shows Istio service mesh usage. Without flags it shows the namespace enrollment. The flags `--traffic`, `--external` and `--policies` select other views and can be combined. As soon as one of them is set, the enrollment view is no longer shown.

```bash
uv run analytics istio [--traffic] [--external] [--policies]
                [--namespace NS] [--mesh-root-namespace NS]
                [--output table|csv] [--output-dir DIR]
```

| Option | Description |
| --- | --- |
| `--traffic` | Show traffic resources per namespace. |
| `--external` | Show the ServiceEntries in detail. |
| `--policies` | Show security policies per namespace. |
| `--mesh-root-namespace NS` | Istio root namespace whose PeerAuthentication applies mesh-wide. Default: `istio-system`. |

kubestats prints the selected views in the order enrollment, traffic, policies, external.

### Enrollment (default)

```text
           Istio Namespace Enrollment
 NAMESPACE    INJECTION  SIDECARS  PODS  COVERAGE
 team-alpha   sidecar     8         8     100%
 team-beta    none        0         5       0%
 platform     rev=stable  12        14     85%
 legacy       disabled    0         3       0%
```

- `INJECTION` shows how the namespace joins the mesh. kubestats reads the namespace labels in Istio's order of precedence, which gives `disabled` (`istio-injection=disabled`), `sidecar` (`istio-injection=enabled`), `rev=<revision>` (`istio.io/rev`), `ambient` (`istio.io/dataplane-mode=ambient`), otherwise `none`.
- `SIDECARS` counts pods with an `istio-proxy` container, in `containers` or in `initContainers` (native sidecars).
- `AMBIENT` counts pods without a sidecar that the ambient data plane redirects (annotation `ambient.istio.io/redirection=enabled`). The column only appears when there are any.
- `COVERAGE` is `(sidecars + ambient pods) / pods`, rounded down. A namespace without pods shows `n/a`.

CSV columns (`istio.csv`): `namespace`, `injection_enabled`, `injection_mode`, `pod_count`, `sidecar_count`, `ambient_count`, `virtual_services`, `destination_rules`, `gateways`, `service_entries`, `workload_entries`, `peer_authentications`, `authorization_policies`, `mtls_mode`. `injection_enabled` is `False` for the modes `none` and `disabled`.

### Traffic (`--traffic`)

This view counts VirtualServices, DestinationRules, Gateways, ServiceEntries and WorkloadEntries per namespace:

```text
        Istio Traffic Policies per Namespace
 NAMESPACE    VirtualServices  DestinationRules  Gateways  ServiceEntries  WorkloadEntries
 team-alpha   4                2                 0         1               0
 platform     9                6                 2         3               2
 team-beta    0                0                 0         0               0
```

VirtualServices define routing rules (retries, timeouts, traffic splits). A namespace with Deployments but no VirtualServices relies on plain Kubernetes Service routing.

kubestats tries the Istio API versions `v1`, `v1beta1` and `v1alpha3` in this order and uses the first one the cluster serves.

CSV columns (`istio-traffic.csv`): `namespace`, `virtual_services`, `destination_rules`, `gateways`, `service_entries`, `workload_entries`.

### External services (`--external`)

This view lists every ServiceEntry, that is every external service registered in the mesh:

```text
          Istio External Services (ServiceEntries)
 NAMESPACE  NAME              HOSTS                            RESOLUTION  PORTS
 platform   stripe-api        api.stripe.com                   DNS         443/HTTPS
 platform   internal-pg       postgresql.internal.example.com  DNS         5432/TCP
 team-alpha legacy-erp        legacy-erp.corp                  STATIC      8080/HTTP
```

ServiceEntries register external services such as databases, third-party APIs and legacy systems in the mesh. Traffic from a namespace to an external host without a ServiceEntry bypasses all mesh policies.

A port is shown as `<number>/<protocol>`. Without a protocol, kubestats shows `TCP`. Without a resolution, it shows `NONE`. If kubestats cannot list the ServiceEntries of a namespace, it logs a warning and skips the namespace. These errors do not appear in the fetch error table.

CSV columns (`istio-external.csv`): `namespace`, `name`, `hosts`, `resolution`, `ports`. The CSV separates several hosts or ports with `; `.

### Security policies (`--policies`)

This view counts PeerAuthentications and AuthorizationPolicies per namespace and shows the effective mTLS mode:

```text
       Istio Security Policies per Namespace
 NAMESPACE    PeerAuthentication  AuthorizationPolicies  mTLS-MODE
 team-alpha   1                   3                      STRICT
 platform     1                   8                      STRICT
 team-beta    0                   0                      STRICT (mesh)
```

`mTLS-MODE` is the mode of the namespace's own PeerAuthentication without workload selector. Without one, or with mode `UNSET`, the mesh-wide policy from the root namespace applies and is marked `(mesh)`. The root namespace is `istio-system` unless set with `--mesh-root-namespace`. `none` means there is no policy at either level.

CSV columns (`istio-policies.csv`): `namespace`, `peer_authentications`, `authorization_policies`, `mtls_mode`.

### Examples

```bash
# Enrollment overview (default when no flag is given)
uv run analytics istio

# Limit to one namespace
uv run analytics istio --namespace team-alpha
uv run analytics istio -n platform

# Traffic policies only
uv run analytics istio --traffic

# Security policies only
uv run analytics istio --policies

# External services (ServiceEntries) only
uv run analytics istio --external

# Combine flags, all three views at once
uv run analytics istio --traffic --policies --external

# Combined: traffic and security policies
uv run analytics istio --traffic --policies

# Export external services as CSV
uv run analytics istio --external --output csv > external-services.csv

# Write traffic policies to a directory (file: istio-traffic.csv)
uv run analytics istio --traffic --output csv --output-dir ./out/

# OpenShift, same flags, identical output
uv run analytics --tool oc istio --traffic
```

## `analytics all`

This command runs all reports in one go. It first collects the data in five steps and then renders six sections.

```bash
uv run analytics all [--namespace NS] [--breakdown] [--probe-ignore NAME]...
                     [--mesh-root-namespace NS] [--output table|csv] [--output-dir DIR]
```

| Option | Description |
| --- | --- |
| `--breakdown` | Add the per-namespace CRD instance matrix after the six sections. Table output only. With `--output csv`, kubestats prints a warning and ignores the option. |
| `--probe-ignore NAME` | Same as for `adoption`. |
| `--mesh-root-namespace NS` | Same as for `istio`. Default: `istio-system`. |
| `--output-dir DIR` | Required for `--output csv`. Without it, kubestats prints an error and exits with code 1. |

`all` runs `crds` without filters, that is without `--search`, `--group` and `--all`. It lists the pods once and uses the result for both the adoption and the Istio report.

```text
╭─ kubectl analytics — all reports ──────────────╮
│ Namespaces: 24  Output: table                  │
╰────────────────────────────────────────────────╯
✓ [1/5] CRD statistics       3.2s
✓ [2/5] Pods                 0.9s
✓ [3/5] Adoption metrics     1.8s
✓ [4/5] Istio stats          1.1s
✓ [5/5] Service entries      0.4s

──────────── Custom Resource Adoption ────────────
 ...table...
─────────── Adoption Rate Metrics ────────────────
 ...table...
──────────── Istio Enrollment ────────────────────
 ...
```

The six sections are Custom Resource Adoption, Adoption Rate Metrics, Istio Enrollment, Istio Traffic Policies, Istio Security Policies and Istio External Services. The header panel and the progress display go to stderr, the tables to stdout. With `--output-dir`, the header also shows the directory.

In OpenShift mode the header shows `oc analytics`:

```text
╭─ oc analytics — all reports ────────────────────╮
│ Namespaces: 18  Output: table                   │
╰─────────────────────────────────────────────────╯
```

With `--output csv`, kubestats writes one file per report and then lists the written files on stderr.

Examples:

```bash
# All namespaces, table output (default)
uv run analytics all

# Limit to one namespace
uv run analytics all --namespace platform
uv run analytics all -n team-alpha

# Include the per-namespace CRD instance matrix (table output only)
uv run analytics all --breakdown

# CSV, --output-dir is required; writes one file per report:
#   crds.csv, adoption.csv, istio.csv,
#   istio-traffic.csv, istio-policies.csv, istio-external.csv
uv run analytics all --output csv --output-dir ./reports/

# OpenShift, adoption.csv includes route_count and deploymentconfig_count
uv run analytics --tool oc all --output csv --output-dir ./reports/
```

## Output formats

All commands support `--output table|csv`.

- `table` (default) renders the report in the terminal with Rich. OpenShift-specific columns appear automatically when there is data.
- `csv` writes one row per resource and always includes all fields. OpenShift fields are `0` on non-OpenShift clusters. Without `--output-dir`, the CSV goes to stdout. With `--output-dir`, each report goes to its own file.

| Report | CSV file |
| --- | --- |
| `crds` | `crds.csv` |
| `adoption` | `adoption.csv` |
| `istio` (enrollment) | `istio.csv` |
| `istio --traffic` | `istio-traffic.csv` |
| `istio --policies` | `istio-policies.csv` |
| `istio --external` | `istio-external.csv` |

If `istio` writes several views to stdout, the CSV blocks follow each other, each with its own header line.

Tables and CSV data go to stdout. Status messages, progress, warnings and the fetch error table go to stderr, so redirecting stdout to a file captures only the report.

```bash
# stream CSV to stdout
uv run analytics istio --external --output csv > external-services.csv

# write to directory
uv run analytics crds --output csv --output-dir ./out/

# OpenShift full export
uv run analytics --tool oc all --output csv --output-dir ./openshift-report/
```

### Values that could not be fetched

A 404 means the resource type is not installed and counts as `0`. Any other API error (missing RBAC permission, rate limit, server error) makes the value unknown rather than zero. The table shows `?`, the CSV an empty cell. For CRDs the totals become lower bounds (`5+?`), and the CSV column `fetch_errors` names the affected namespaces with the reason. After the report, a "Fetch errors" table on stderr lists namespace, metric and reason for each unknown value.

Some metrics are required for a namespace row. If kubestats cannot list pods, Deployments, HorizontalPodAutoscalers, NetworkPolicies, ResourceQuotas, LimitRanges, StatefulSets, Ingresses, PersistentVolumeClaims or ServiceAccounts in a namespace, it logs a warning and leaves the namespace out of the adoption report. The Istio report leaves out a namespace whose pods it cannot list. Only `PDB`, `VPA`, `FLUX`, `ARGO`, `ROUTES`, `DC` and the Istio resource counts can show `?`.

If kubeconfig cannot be loaded, kubestats prints `Cannot load kubeconfig` with the reason and exits with code 1. An API error outside the per-metric collection, for example when listing namespaces, ends the run with `Kubernetes API error` and exit code 1.

### Requests

kubestats lists each resource type once for all namespaces, in pages of 500 items, and groups the items by namespace. If RBAC grants access to only some namespaces, the cluster-wide list fails with 403 and kubestats sends one request per namespace instead. With `--namespace`, kubestats sends the namespaced request directly. Each request times out after 30 seconds. A timeout counts as a fetch error, like any other API error. The `all` command lists pods once and uses the result for both the adoption and the Istio report.
