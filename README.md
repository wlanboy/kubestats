# kubestats

kubestats is a command-line tool that gathers statistics about Kubernetes and OpenShift cluster resources and shows them per namespace. It reports CRD adoption, the adoption of platform capabilities such as resource limits, probes and GitOps tooling, and Istio service mesh coverage.

kubestats supports both `kubectl` (standard Kubernetes) and `oc` (OpenShift) backends via the global `--tool` flag. It talks to the Kubernetes API through the official Python client and does not call the `kubectl` or `oc` binaries.

The full command reference with all options, output columns and CSV formats is in [commands.md](commands.md).

## Overview

| Command | Report |
| --- | --- |
| `analytics crds` | Instances of each CRD and the share of namespaces that use it |
| `analytics adoption` | Per-namespace counts for limits, probes, NetworkPolicies, quotas, workloads, autoscalers, Flux and ArgoCD |
| `analytics istio` | Istio enrollment, traffic policies, security policies and ServiceEntries per namespace |
| `analytics all` | All reports in one run, as tables or as one CSV file per report |

Every command supports `--namespace`, `--output table|csv` and `--output-dir`.

Design goals:

- Read-only. kubestats only reads from the Kubernetes or OpenShift API and never changes the cluster.
- No cluster-side components. kubestats runs on the client and only needs kubeconfig access.
- Per namespace by default. Every view shows one row per namespace, and cluster-wide rollups come on top.
- Graceful degradation. Missing CRDs (Istio, Flux, ArgoCD or OpenShift extensions not installed) count as 0 and do not crash the tool.
- One codebase for both backends. `kubectl` and `oc` use the same collection logic. The backend flag only changes which API kubestats uses to list namespaces and whether it queries OpenShift-specific resources.

## Requirements

- Python >= 3.14
- A valid kubeconfig (`~/.kube/config`) or an in-cluster service account
  - For Kubernetes, `kubectl cluster-info` should work.
  - For OpenShift, `oc login <cluster-url>` populates the kubeconfig automatically.

## Installation

### Global install (recommended)

Build a wheel and install `analytics` as a system-wide command:

```bash
uv build
uv tool install dist/kubestats-0.1.0-py3-none-any.whl

# the command is now available everywhere
analytics --help
analytics adoption
analytics --tool oc crds
```

Upgrade after a new build:

```bash
uv build
uv tool install --force dist/kubestats-0.1.0-py3-none-any.whl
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
uv run analytics --help
uv run analytics --tool oc adoption
```

### Building the wheel

```bash
uv build
# creates:
#   dist/kubestats-0.1.0-py3-none-any.whl
#   dist/kubestats-0.1.0.tar.gz
```

To test the wheel before installing:

```bash
uv run --with dist/kubestats-0.1.0-py3-none-any.whl analytics --help
```

## Quickstart

```bash
# Platform adoption per namespace
uv run analytics adoption

# CRD adoption, with the per-namespace instance matrix
uv run analytics crds --breakdown

# Istio enrollment for one namespace
uv run analytics istio --namespace team-alpha

# All reports as CSV files
uv run analytics all --output csv --output-dir ./reports/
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

OpenShift clusters expose the full Kubernetes API in addition to their own extensions, so all reports (CRDs, Istio, Flux, ArgoCD and the rest) work unchanged in `oc` mode. The extra columns appear automatically when there is OpenShift-specific data.

```bash
# Kubernetes cluster
uv run analytics adoption

# OpenShift cluster
uv run analytics --tool oc adoption
```

## Global options

```text
--tool, -t    [kubectl|oc]   CLI backend to use (default: kubectl)
--kubeconfig  PATH           Path to kubeconfig file (default: ~/.kube/config, or $KUBECONFIG)
--context     TEXT           Kubeconfig context to activate (default: current context)
--version, -V                Print version and exit
```

Without `--kubeconfig`, `$KUBECONFIG` and `--context`, kubestats first tries the in-cluster configuration of a service account and then `~/.kube/config`.

All global flags must come before the sub-command:

```bash
# Switch to OpenShift backend
uv run analytics --tool oc adoption

# Use a specific kubeconfig file
uv run analytics --kubeconfig ~/configs/prod.yaml crds

# Use $KUBECONFIG environment variable
KUBECONFIG=~/configs/prod.yaml uv run analytics crds

# Activate a named context from your kubeconfig
uv run analytics --context staging-eu-west adoption

# Combine: explicit file + context
uv run analytics --kubeconfig ~/configs/all.yaml --context prod-us-east all

# Print version
uv run analytics --version
```

## Development

```bash
# install including dev dependencies (pyright, ruff, pytest)
uv sync

# type checking
uv run pyright

# linting
uv run ruff check

# tests
uv run pytest

# run
uv run analytics --help
uv run analytics --tool oc adoption
```

The CI workflow in `.github/workflows/ci.yml` runs `uv sync --frozen`, `ruff check`, `pyright` and `pytest` on every push and pull request to `main`.
