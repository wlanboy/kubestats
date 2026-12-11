# kubestats

kubestats is a command-line tool that gathers statistics about Kubernetes and OpenShift cluster resources and shows them per namespace. It reports CRD adoption, workload hygiene (requests, limits, probes, disruption budgets, autoscaling), platform guardrails, GitOps coverage and Istio service mesh coverage, with a cluster summary on top.

kubestats supports both `kubectl` (standard Kubernetes) and `oc` (OpenShift) backends via the global `--tool` flag. It talks to the Kubernetes API through the official Python client and does not call the `kubectl` or `oc` binaries.

The full command reference with all options, output columns, formats and exit codes is in [commands.md](commands.md).

## Overview

| Command | Report |
| --- | --- |
| `kubestats crds` | Instances of each CRD and the share of namespaces that use it |
| `kubestats adoption` | Per-namespace workloads, requests and limits, probes, PDB coverage, autoscalers, NetworkPolicies, quotas, Ingress and Gateway API, Flux and Argo CD |
| `kubestats istio` | Istio enrollment, traffic resources, security policies and ServiceEntries per namespace |
| `kubestats all` | Cluster summary and all reports in one run |
| `kubestats doctor` | Checks whether the current user may read everything the reports need |

The command used to be called `analytics`; that name still works as an alias.

Every report command supports `--namespace`, `--exclude`, `--selector`, `--include-system`, `--output table|csv|json` and `--output-dir`. kubestats skips the system namespaces `kube-*`, `openshift` and `openshift-*` unless `--include-system` is set.

Design goals:

- Read-only. kubestats only reads from the Kubernetes or OpenShift API and never changes the cluster.
- No cluster-side components. kubestats runs on the client and only needs kubeconfig access. [deploy/rbac.yaml](deploy/rbac.yaml) contains a read-only ClusterRole with the permissions it needs.
- Per namespace by default. Every table shows one row per namespace and a `TOTAL` row; `all` starts with a cluster summary.
- Unknown is not zero. Resource types that are not installed count as 0. Values kubestats could not read show as `?`, as an empty CSV cell or as JSON `null`. kubestats lists them with the reason on stderr and exits with code 2.
- One codebase for both backends. `kubectl` and `oc` use the same collection logic. The backend flag only changes which API kubestats uses to list namespaces and whether it queries OpenShift-specific resources.

## Requirements

- Python >= 3.14
- A valid kubeconfig (`~/.kube/config`) or an in-cluster service account
  - For Kubernetes, `kubectl cluster-info` should work.
  - For OpenShift, `oc login <cluster-url>` populates the kubeconfig automatically.

## Installation

### Global install (recommended)

Build a wheel and install `kubestats` as a system-wide command:

```bash
uv build
uv tool install dist/kubestats-*.whl

# the command is now available everywhere
kubestats --help
kubestats adoption
kubestats --tool oc crds
```

Upgrade after a new build:

```bash
uv build
uv tool install --force dist/kubestats-*.whl
```

Uninstall:

```bash
uv tool uninstall kubestats
```

### Development install

```bash
uv sync
```

This installs all dependencies into a local `.venv` and makes the tool available via `uv run`:

```bash
uv run kubestats --help
uv run main.py --help   # same, from the source checkout
```

To test a built wheel before installing it:

```bash
uv run --with dist/kubestats-*.whl kubestats --help
```

## Quickstart

```bash
# Cluster summary and all reports
uv run kubestats all

# Workload hygiene and platform features per namespace
uv run kubestats adoption

# CRD adoption, with the per-namespace instance matrix
uv run kubestats crds --breakdown

# Istio enrollment for one namespace
uv run kubestats istio --namespace team-alpha

# All reports as CSV files, or as one JSON document
uv run kubestats all --output csv --output-dir ./reports/
uv run kubestats all --output json > report.json

# Which permissions are missing?
uv run kubestats doctor
```

## Backend: `kubectl` vs `oc`

| Aspect | `kubectl` (default) | `oc` (OpenShift) |
| --- | --- | --- |
| Namespace source | `Namespace` API | `project.openshift.io/v1/projects` (falls back to `Namespace`) |
| Extra adoption columns | none | `ROUTES`, `DC` (DeploymentConfigs) |
| Route support | no | `route.openshift.io/v1` Routes counted per namespace |
| DeploymentConfig support | no | `apps.openshift.io/v1` DeploymentConfigs counted per namespace |
| Config and auth | `~/.kube/config` | `~/.kube/config` (populated by `oc login`) |
| CRD, Istio and Flux data | full | full (identical API) |

OpenShift clusters expose the full Kubernetes API in addition to their own extensions, so all reports work unchanged in `oc` mode. The extra columns appear automatically when there is OpenShift-specific data.

## Global options

```text
--tool, -t         [kubectl|oc]  CLI backend to use (default: kubectl)
--kubeconfig       PATH          Path to kubeconfig file (default: ~/.kube/config, or $KUBECONFIG)
--context          TEXT          Kubeconfig context to activate (default: current context)
--request-timeout  SECONDS       Timeout per API request (default: 30)
--workers          N             Parallel API requests (default: 8)
--verbose, -v                    Log debug messages (fallbacks, API versions) to stderr
--version, -V                    Print version and exit
```

Without `--kubeconfig`, `$KUBECONFIG` and `--context`, kubestats first tries the in-cluster configuration of a service account and then `~/.kube/config`.

All global flags must come before the sub-command:

```bash
uv run kubestats --tool oc adoption
uv run kubestats --kubeconfig ~/configs/prod.yaml crds
uv run kubestats --context staging-eu-west adoption
uv run kubestats --request-timeout 10 --workers 4 all
```

## Development

```bash
# install including dev dependencies (pyright, ruff, pytest)
uv sync

uv run pyright
uv run ruff check
uv run pytest
```

The unit tests run against a fake API server (`tests/fakes.py`) and need no cluster. The integration tests in `tests/integration/` run against the current kubeconfig context:

```bash
kubectl apply -f tests/integration/fixtures.yaml
kubectl -n ks-fixture wait --for=condition=complete job/once --timeout=120s
kubectl -n ks-fixture rollout status deploy/web --timeout=120s
KUBESTATS_INTEGRATION=1 uv run pytest -m integration
kubectl delete namespace ks-fixture
```

The CI workflow in `.github/workflows/ci.yml` runs `uv sync --frozen`, `ruff check`, `pyright` and `pytest` on every push and pull request to `main`.
