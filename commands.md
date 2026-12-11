# kubestats command reference

This page documents every `kubestats` command with its options, output columns and example output. It also explains the output formats, exit codes, how kubestats treats values it could not fetch, and how it sends requests to the API server.

The command used to be called `analytics`. That name still works as an alias.

## Command overview

| Command | Report |
| --- | --- |
| `kubestats crds` | Instances of each CRD and the share of namespaces that use it |
| `kubestats adoption` | Per-namespace workloads, workload hygiene (requests, limits, probes, PDBs, autoscaling), guardrails, traffic resources and GitOps |
| `kubestats istio` | Istio enrollment, traffic resources, security policies and ServiceEntries per namespace |
| `kubestats all` | A cluster summary followed by all of the above |
| `kubestats doctor` | Checks whether the current user may list every resource the reports read |

Global options go before the command. The [README](README.md#global-options) describes them.

## Options shared by the report commands

| Option | Description |
| --- | --- |
| `--namespace`, `-n NS` | Evaluate only this namespace. Disables the namespace filters below. |
| `--exclude`, `-x PATTERN` | Skip namespaces whose name matches the glob pattern, for example `'team-*-dev'`. Repeatable. |
| `--selector`, `-l SELECTOR` | Only namespaces matching this label selector, for example `team=payments`. The API server evaluates it. |
| `--include-system` | Also report the system namespaces `kube-*`, `openshift` and `openshift-*`, which kubestats skips by default. |
| `--output`, `-o [table\|csv\|json]` | Output format, `table` by default. |
| `--output-dir DIR` | Write CSV or JSON files to this directory instead of stdout. kubestats creates the directory if it does not exist. |

With `--namespace`, kubestats reads only that one namespace and does not list all namespaces. Users without the right to list namespaces cluster-wide can still run reports this way. In `oc` mode kubestats reads the OpenShift Project first and falls back to the Namespace. If the namespace does not exist, kubestats prints `Namespace not found: <name>` and exits with code 1 before it collects any data.

System namespaces hold cluster components (DNS, kube-proxy, OpenShift operators) that would lower every quota. `--include-system` brings them back, `--exclude` removes more. The `all` header shows how many namespaces the filters excluded, and the JSON metadata lists them.

`--output-dir` only applies to CSV and JSON. With `--output table`, kubestats prints a warning and ignores the directory.

## `kubestats crds`

This command shows how many instances of each CRD exist and in how many namespaces.

```bash
kubestats crds [--breakdown] [--search TEXT] [--group GROUP] [--all] [shared options]
```

| Option | Description |
| --- | --- |
| `--breakdown` | Also show the instance count per namespace and CRD. Table output only. |
| `--search`, `-s TEXT` | Keep only CRDs whose name, kind or group contains `TEXT` (case-insensitive substring). |
| `--group`, `-g GROUP` | Keep only CRDs whose API group contains `GROUP` (case-insensitive substring), for example `cert-manager.io`. |
| `--all` | Include CRDs with zero instances, that is CRDs that are installed but unused. |

```text
                          Custom Resource Adoption
 CRD                                         SCOPE       NAMESPACES  INSTANCES  ADOPTION
 ───────────────────────────────────────────────────────────────────────────────────────
 helmreleases.helm.toolkit.fluxcd.io         namespaced     19 / 24         91       79%
 certificates.cert-manager.io                namespaced     12 / 24         42       50%
 clusterissuers.cert-manager.io              cluster            n/a          3       n/a
 backupschedules.velero.io                   namespaced      2 / 24          5        8%
```

kubestats sorts the table by the number of instances, highest first. It shows only CRDs with at least one instance, unless `--all` is set. A CRD whose count kubestats could not fetch in some namespace also stays in the list (see [Values that could not be fetched](#values-that-could-not-be-fetched)). Without any CRD instance, kubestats prints a hint with the number of installed but unused CRDs instead of an empty table.

kubestats counts the instances of each CRD through its storage version, or through the first served version if the storage version is not served. It only requests object metadata (`PartialObjectMetadataList`), which keeps the transfer small for large custom resources.

Cluster-scoped CRDs do not live in a namespace. Their `NAMESPACES` and `ADOPTION` columns show `n/a`, and `INSTANCES` counts all instances in the cluster. `ADOPTION` is the share of evaluated namespaces with at least one instance, rounded down to a whole percent in the table.

With `--breakdown`, a second table shows the instance count per namespace and CRD. Each column header shows the CRD kind with its API group below it. The rows are the namespaces with at least one instance or a fetch error, plus `(cluster)` for cluster-scoped CRDs.

CSV columns: `name`, `group`, `kind`, `plural`, `version`, `namespaced`, `namespace_count`, `total_namespaces`, `total_instances`, `adoption_pct` (one decimal place), `fetch_errors`. For cluster-scoped CRDs `namespace_count` and `adoption_pct` are empty.

```bash
kubestats crds --search certificate
kubestats crds -g fluxcd.io --breakdown
kubestats crds --all
kubestats crds -o csv > crds.csv
```

## `kubestats adoption`

This command shows per-namespace adoption metrics in four tables for workloads, workload hygiene, guardrails and traffic, and GitOps. Each table ends with a `TOTAL` row over all evaluated namespaces.

```bash
kubestats adoption [--probe-ignore NAME]... [shared options]
```

| Option | Description |
| --- | --- |
| `--probe-ignore NAME` | Container name to skip in the `PROBES` check. The option is repeatable and replaces the default `istio-proxy`. `--probe-ignore ""` checks every container. |

```text
                Workloads per Namespace
 NAMESPACE   PODS  DEPLOY  STS  DS  CRON  JOBS  PVC  SA
 ──────────────────────────────────────────────────────
 team-alpha     8       3    1   0     1     2    4   3
 team-beta      5       2    0   0     0     0    0   1
 ──────────────────────────────────────────────────────
 TOTAL         13       5    1   0     1     2    4   4

                   Workload Hygiene per Namespace
 NAMESPACE   REQUESTS  MEM-LIM  CPU-LIM  PROBES  PDB  HPA  KEDA  VPA
 ───────────────────────────────────────────────────────────────────
 team-alpha       8/8      8/8      2/8     6/7  2/2    1     0    0
 team-beta        2/5      2/5      0/5     0/5  0/1    0     0    0
 ───────────────────────────────────────────────────────────────────
 TOTAL          10/13    10/13     2/13    6/12  2/3    1     0    0

               Guardrails and Traffic per Namespace
 NAMESPACE   NETPOL  QUOTA  LIMITRANGE  INGRESS  GATEWAY  GW-ROUTES
 ──────────────────────────────────────────────────────────────────
 team-alpha   yes     yes       no            2        0          1
 team-beta    no      no        no            1        0          0
 ──────────────────────────────────────────────────────────────────
 TOTAL        1/2     1/2       0/2           3        0          1

       GitOps per Namespace
 NAMESPACE   FLUX  ARGO  MANAGED
 ───────────────────────────────
 team-alpha     5     0      4/4
 team-beta      0     1      1/2
 ───────────────────────────────
 TOTAL          5     1      5/6
```

In `oc` mode a `DC` column (DeploymentConfigs) joins the workloads table and a `ROUTES` column the guardrails table, as soon as one namespace has data.

| Column | Source |
| --- | --- |
| `PODS` | Pods that are not finished, that is not in phase `Succeeded` or `Failed`. kubestats filters on the server with a field selector. All pod columns use this base. |
| `DEPLOY`, `STS`, `DS`, `CRON`, `JOBS` | Count of Deployments, StatefulSets, DaemonSets, CronJobs and Jobs |
| `PVC`, `SA` | Count of PersistentVolumeClaims and ServiceAccounts (including the default one) |
| `REQUESTS` | Pods in which every container requests CPU and memory |
| `MEM-LIM` | Pods in which every container sets a memory limit |
| `CPU-LIM` | Pods in which every container sets a CPU limit. Many platforms leave CPU limits out on purpose to avoid CFS throttling, so this column is for information. |
| `PROBES` | Pods in which every checked container has a liveness and a readiness probe, out of the pods the check applies to. The check skips injected sidecars (default `istio-proxy`, see `--probe-ignore`). Pods of Jobs and pods that consist only of skipped containers, such as Istio gateways, are exempt and not part of the base. |
| `PDB` | Deployments and StatefulSets with more than one replica that a PodDisruptionBudget selects, out of all such workloads. kubestats matches the PDB selector (`matchLabels` and `matchExpressions`) against the pod template labels. |
| `HPA` | Deployments and StatefulSets that a HorizontalPodAutoscaler targets, matched by kind and name. HPAs that KEDA creates count as well. |
| `KEDA` | Count of KEDA `ScaledObjects` (`keda.sh/v1alpha1`) |
| `VPA` | Count of `VerticalPodAutoscalers` (`autoscaling.k8s.io/v1`) |
| `NETPOL`, `QUOTA`, `LIMITRANGE` | At least one NetworkPolicy, ResourceQuota or LimitRange in the namespace. The `TOTAL` row shows how many namespaces have one. |
| `INGRESS` | Count of Ingress resources |
| `GATEWAY`, `GW-ROUTES` | Gateway API: count of `Gateways`, and of `HTTPRoutes` plus `GRPCRoutes` (`gateway.networking.k8s.io`) |
| `FLUX` | HelmReleases and Kustomizations that deploy into the namespace: their `spec.targetNamespace`, otherwise their own namespace. API versions tried: `v2`, `v2beta2`, `v2beta1` (HelmRelease), `v1`, `v1beta2`, `v1beta1` (Kustomization). |
| `ARGO` | Argo CD Applications that deploy into the namespace (`spec.destination.namespace`, otherwise their own namespace) |
| `MANAGED` | Deployments, StatefulSets and DaemonSets that Flux or Argo CD manages, out of all of them. kubestats recognises them by the labels `argocd.argoproj.io/instance`, `kustomize.toolkit.fluxcd.io/name`, `helm.toolkit.fluxcd.io/name` or the annotation `argocd.argoproj.io/tracking-id`. Plain Helm releases do not count. |
| `ROUTES`, `DC` | Count of OpenShift Routes and DeploymentConfigs, `oc` mode only |

`FLUX` and `ARGO` count where the GitOps objects deploy to, so the Application in namespace `argocd` that deploys `team-alpha` counts for `team-alpha`. `MANAGED` is the more reliable figure, because a Kustomization without `targetNamespace` can deploy into several namespaces.

CSV columns: `namespace`, `pod_count`, `pods_with_requests`, `pods_with_memory_limit`, `pods_with_cpu_limit`, `probe_pod_count`, `pods_with_probes`, `has_network_policy`, `has_resource_quota`, `has_limit_range`, `deployment_count`, `statefulset_count`, `daemonset_count`, `cronjob_count`, `job_count`, `pvc_count`, `serviceaccount_count`, `pdb_count`, `replicated_workloads`, `pdb_covered_workloads`, `hpa_count`, `keda_count`, `vpa_count`, `ingress_count`, `gateway_count`, `gateway_route_count`, `flux_resources`, `argocd_resources`, `workload_count`, `gitops_workloads`, `route_count`, `deploymentconfig_count`, `fetch_errors`. In `kubectl` mode `route_count` and `deploymentconfig_count` are `0`.

```bash
kubestats adoption
kubestats adoption -n team-alpha
kubestats adoption --exclude 'istio-*' --selector env=prod
kubestats adoption -o csv --output-dir ./out/
kubestats --tool oc adoption
```

## `kubestats istio`

This command shows Istio service mesh usage. Without flags it shows the namespace enrollment. The flags `--traffic`, `--external` and `--policies` select other views and can be combined. As soon as one of them is set, the enrollment view is no longer shown. With `-o json`, kubestats writes all Istio values regardless of the view flags.

```bash
kubestats istio [--traffic] [--external] [--policies] [--mesh-root-namespace NS] [shared options]
```

| Option | Description |
| --- | --- |
| `--traffic` | Show traffic resources per namespace. |
| `--external` | Show the ServiceEntries in detail. |
| `--policies` | Show security policies per namespace. |
| `--mesh-root-namespace NS` | Istio root namespace whose PeerAuthentication applies mesh-wide. Default: `istio-system`. |

### Enrollment (default)

```text
                      Istio Namespace Enrollment
 NAMESPACE      INJECTION   PODS  ELIG  SIDECAR  MESH%  MISSING  OPT-OUT  GW  PROXY
 ──────────────────────────────────────────────────────────────────────────────────
 team-alpha      sidecar       8     8        8   100%        0        0   0  1.32.1
 team-beta        none         5     5        0     0%        0        0   0
 platform      rev=stable     14    12       10    83%        1        1   2  1.31.0, 1.32.1
 istio-ingress    none         2     0        0    n/a        0        0   2  1.32.1
 ──────────────────────────────────────────────────────────────────────────────────
 TOTAL             2/4        29    25       18    72%        1        1   4  1.31.0, 1.32.1
```

- `INJECTION` shows how the namespace joins the mesh. kubestats reads the namespace labels in Istio's order of precedence, which gives `disabled` (`istio-injection=disabled`), `sidecar` (`istio-injection=enabled`), `rev=<revision>` (`istio.io/rev`), `ambient` (`istio.io/dataplane-mode=ambient`), otherwise `none`.
- `PODS` counts pods that are not finished.
- `ELIG` counts the pods that can join the mesh. Istio gateways, `hostNetwork` pods and static pods (owned by a Node) are not eligible.
- `SIDECAR` counts eligible pods with an `istio-proxy` sidecar, in `containers` or in `initContainers` (native sidecars). A gateway also runs `istio-proxy`, but as `proxy router`; kubestats does not count it as a sidecar.
- `AMBIENT` counts eligible pods without a sidecar that the ambient data plane redirects (annotation `ambient.istio.io/redirection=enabled`).
- `MESH%` is `(sidecars + ambient pods) / eligible pods`, rounded down. A namespace without eligible pods shows `n/a`.
- `MISSING` counts eligible pods in a namespace with injection that have neither a sidecar nor ambient redirection and did not opt out. Usually these pods started before the namespace got its label and need a rollout.
- `OPT-OUT` counts pods with `sidecar.istio.io/inject: "false"` as label or annotation.
- `GW` counts Istio gateway pods.
- `PROXY` lists the image tags of the `istio-proxy` containers. More than one version in the `TOTAL` row means some pods still run an old proxy after an upgrade.

The columns `AMBIENT`, `MISSING`, `OPT-OUT`, `GW` and `PROXY` only appear when one namespace has a value. The table caption explains the abbreviations.

CSV columns (`istio.csv`): `namespace`, `injection_enabled`, `injection_mode`, `pod_count`, `mesh_eligible_pods`, `sidecar_count`, `ambient_count`, `coverage_pct`, `gateway_pod_count`, `opt_out_count`, `missing_sidecar_count`, `proxy_versions`, `virtual_services`, `destination_rules`, `gateways`, `service_entries`, `workload_entries`, `sidecars`, `envoy_filters`, `telemetries`, `peer_authentications`, `authorization_policies`, `request_authentications`, `mtls_mode`, `mtls_overrides`, `fetch_errors`.

### Traffic (`--traffic`)

```text
                 Istio Traffic Resources per Namespace
 NAMESPACE    VS  DR  GW  SE  WE  SIDECAR  ENVOYFILTER  TELEMETRY
 ────────────────────────────────────────────────────────────────
 team-alpha    4   2   0   1   0        1            0          0
 platform      9   6   2   3   2        1            1          1
 VS VirtualService, DR DestinationRule, GW Gateway, SE ServiceEntry, WE WorkloadEntry
```

kubestats tries the Istio API versions `v1`, `v1beta1` and `v1alpha3` in this order and uses the first one the cluster serves. It only requests object metadata for these counts.

CSV columns (`istio-traffic.csv`): `namespace`, `virtual_services`, `destination_rules`, `gateways`, `service_entries`, `workload_entries`, `sidecars`, `envoy_filters`, `telemetries`, `fetch_errors`.

### External services (`--external`)

This view lists every ServiceEntry, that is every external service registered in the mesh:

```text
          Istio External Services (ServiceEntries)
 NAMESPACE  NAME         HOSTS                            RESOLUTION  PORTS
 platform   stripe-api   api.stripe.com                   DNS         443/HTTPS
 platform   internal-pg  postgresql.internal.example.com  DNS         5432/TCP
```

A port is shown as `<number>/<protocol>`. Without a protocol, kubestats shows `TCP`. Without a resolution, it shows `NONE`. If kubestats cannot list the ServiceEntries of a namespace, the namespace appears in the fetch error table.

CSV columns (`istio-external.csv`): `namespace`, `name`, `hosts`, `resolution`, `ports`. The CSV separates several hosts or ports with `; `.

### Security policies (`--policies`)

```text
             Istio Security Policies per Namespace
 NAMESPACE    PEERAUTH  AUTHZ  REQAUTH      mTLS       OVERRIDES
 ───────────────────────────────────────────────────────────────
 team-alpha          1      3        0     STRICT              0
 platform            3      8        1     STRICT              2
 team-beta           0      0        0  STRICT (mesh)          0
 PEERAUTH PeerAuthentication, AUTHZ AuthorizationPolicy, REQAUTH RequestAuthentication
```

`mTLS` is the mode of the namespace's own PeerAuthentication without workload selector. Without one, or with mode `UNSET`, the mesh-wide policy from the root namespace applies, and kubestats marks it `(mesh)`. `none` means there is no policy at either level. `OVERRIDES` counts PeerAuthentications with a workload selector or port-level mTLS, which deviate from the namespace mode for some workloads.

CSV columns (`istio-policies.csv`): `namespace`, `peer_authentications`, `authorization_policies`, `request_authentications`, `mtls_mode`, `mtls_overrides`, `fetch_errors`.

```bash
kubestats istio
kubestats istio --traffic --policies
kubestats istio --external -o csv > external-services.csv
kubestats istio -o json > istio.json
```

## `kubestats all`

This command runs all reports. It collects the data in four steps and then renders a cluster summary followed by the report sections.

```bash
kubestats all [--breakdown] [--probe-ignore NAME]... [--mesh-root-namespace NS] [shared options]
```

| Option | Description |
| --- | --- |
| `--breakdown` | Add the per-namespace CRD instance matrix at the end. Table output only. |
| `--probe-ignore NAME` | Same as for `adoption`. |
| `--mesh-root-namespace NS` | Same as for `istio`. |
| `--output-dir DIR` | Required for `--output csv`. Without it, kubestats prints an error and exits with code 1. |

`all` runs `crds` without filters, that is without `--search`, `--group` and `--all`.

```text
╭─────────────────────────────────────────────╮
│ kubestats (kubectl): all reports            │
│ Namespaces: 24 (61 excluded)  Output: table │
╰─────────────────────────────────────────────╯
✓ [1/4] CRD statistics   0:00:03
✓ [2/4] Adoption metrics 0:00:02
✓ [3/4] Istio stats      0:00:01
✓ [4/4] Service entries  0:00:00
```

The cluster summary puts the key figures of all reports in one table:

```text
                              Cluster Summary
 AREA        METRIC                                             VALUE  SHARE
 Workloads   Pods with CPU and memory requests             412/530 pods    77%
 Workloads   Pods with memory limit                        380/530 pods    71%
 Workloads   Pods with CPU limit                           120/530 pods    22%
 Workloads   Pods with liveness and readiness probes       301/470 pods    64%
 Workloads   Replicated workloads covered by a PDB     58/96 workloads    60%
 Workloads   Workloads managed by Flux or Argo CD     150/210 workloads   71%
 Namespaces  With NetworkPolicy                          18/24 namespaces  75%
 Namespaces  With ResourceQuota                          20/24 namespaces  83%
 Namespaces  With LimitRange                             12/24 namespaces  50%
 Mesh        Eligible pods in the mesh (sidecar or ambient) 420/480 pods  87%
 Mesh        Namespaces with mesh injection              19/24 namespaces  79%
 Mesh        Namespaces with STRICT mTLS                 24/24 namespaces 100%
 Mesh        istio-proxy versions in use                  1.31.0, 1.32.1
```

The sections that follow are Custom Resource Adoption, the four adoption tables, Istio Enrollment, Istio Traffic Resources, Istio Security Policies and Istio External Services. A section without data shows a short note instead of an empty table. The header panel and the progress display go to stderr, the tables to stdout.

With `--output csv`, kubestats writes `summary.csv`, `crds.csv`, `adoption.csv`, `istio.csv`, `istio-traffic.csv`, `istio-policies.csv` and `istio-external.csv` and lists them on stderr. With `--output json`, it writes one document to stdout, or `report.json` with `--output-dir`.

```bash
kubestats all
kubestats all --breakdown
kubestats all -o csv --output-dir ./reports/
kubestats all -o json > report.json
kubestats --tool oc all -o csv --output-dir ./openshift-report/
```

## `kubestats doctor`

This command asks the API server, through `SelfSubjectAccessReview`, whether the current user may `list` every resource type the reports read.

```bash
kubestats doctor [--namespace NS] [--mesh-root-namespace NS]
```

Without `--namespace`, kubestats checks cluster-wide permissions, which it tries first when collecting. With `--namespace`, it checks namespaced resources in that namespace, plus PeerAuthentications in the mesh root namespace for the mesh-wide mTLS policy. Cluster-scoped resources (namespaces, CRDs, OpenShift projects) are always checked cluster-wide. Resource types that are not installed show `-` and `not installed` and need no permission.

`doctor` exits with code 2 if a permission is missing. [deploy/rbac.yaml](deploy/rbac.yaml) contains a read-only ClusterRole `kubestats-reader` with every permission the reports need. It does not grant `list` on all resources, because a wildcard rule would include Secrets.

## Output formats

| Format | Behaviour |
| --- | --- |
| `table` | Rich tables in the terminal. When stdout is not a terminal and `COLUMNS` is not set, kubestats renders 180 columns wide instead of Rich's default 80. |
| `csv` | One row per resource with all fields, including `fetch_errors`. Unknown values are empty cells. Without `--output-dir`, the CSV goes to stdout; with it, each report goes to its own file. |
| `json` | One document with a `meta` block (tool version, timestamp, kubeconfig context, backend, evaluated and excluded namespaces, options) and one key per report. Unknown values are `null`, and every entry keeps its `fetch_errors`. |

| Report | CSV file | JSON key |
| --- | --- | --- |
| `all` summary | `summary.csv` | `summary` |
| `crds` | `crds.csv` | `crds` |
| `adoption` | `adoption.csv` | `adoption` |
| `istio` (enrollment) | `istio.csv` | `istio` |
| `istio --traffic` | `istio-traffic.csv` | `istio` |
| `istio --policies` | `istio-policies.csv` | `istio` |
| `istio --external` | `istio-external.csv` | `service_entries` |

If `istio` writes several CSV views to stdout, the CSV blocks follow each other, each with its own header line.

Tables, CSV and JSON go to stdout. Status messages, progress, warnings and the fetch error table go to stderr, so redirecting stdout to a file captures only the report.

## Exit codes

| Code | Meaning |
| --- | --- |
| `0` | Report complete. |
| `1` | Error: kubeconfig cannot be loaded, namespace not found, API server unreachable, an API error outside the per-metric collection (for example listing namespaces or CRDs), or `all -o csv` without `--output-dir`. |
| `2` | Report produced, but some values could not be fetched (shown as `?`). For `doctor`: a permission is missing. |

## Values that could not be fetched

kubestats first asks API discovery whether a resource type is installed. A type that is not installed counts as `0`. This also holds for users without list rights, who get a 403 from the API server even for types that do not exist.

Any other API error (missing RBAC permission, rate limit, server error) makes the value unknown rather than zero. The table shows `?`, the CSV an empty cell, JSON `null`. For CRDs the totals become lower bounds (`5+?`). After the report, a "Fetch errors" table on stderr lists namespace, metric and reason for each unknown value, and kubestats exits with code 2.

A failed listing only affects the values derived from it. The namespace keeps its row, and the `TOTAL` row shows `?` for the affected columns.

An error outside the per-metric collection, for example when listing namespaces or CRDs, ends the run with `Kubernetes API error`, the failed request (`GET /apis/...`) and exit code 1. For a 403, kubestats points to `kubestats doctor`.

## Requests

kubestats lists each resource type once for all namespaces, in pages of 500 items, and groups the items by namespace. If RBAC grants access to only some namespaces, the cluster-wide list fails with 403 and kubestats sends one request per namespace instead. With `--namespace`, it sends the namespaced request directly.

- Independent listings run in parallel, eight at a time by default (`--workers`).
- Counts (CRD instances, PVCs, ServiceAccounts, Istio resources, ...) only request object metadata.
- kubestats caches every listing for the run, so `all` lists pods once for adoption and Istio, and the Istio CRDs once for the CRD and Istio reports.
- An expired continue token (410 Gone) restarts the listing once.
- Each request times out after 30 seconds (`--request-timeout`), with one retry. After the first timeout or connection error, all further requests fail at once, and kubestats ends with `Cannot reach the API server` and exit code 1.
