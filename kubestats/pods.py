"""Classification of pods (as API dicts) for the adoption and Istio reports."""
from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from .api import Item, annotations_of, labels_of, meta, spec

DEFAULT_PROBE_IGNORE: frozenset[str] = frozenset({"istio-proxy"})
ISTIO_PROXY = "istio-proxy"

# Pods in these phases are not running and say nothing about the workload setup.
_INACTIVE_PHASES = ("Succeeded", "Failed")
ACTIVE_FIELD_SELECTOR = ",".join(f"status.phase!={p}" for p in _INACTIVE_PHASES)


def is_active(pod: Item) -> bool:
    return (pod.get("status") or {}).get("phase") not in _INACTIVE_PHASES


def owner_kinds(item: Item) -> set[str]:
    return {ref.get("kind", "") for ref in meta(item).get("ownerReferences") or []}


def containers(pod: Item) -> list[dict[str, Any]]:
    return spec(pod).get("containers") or []


def init_containers(pod: Item) -> list[dict[str, Any]]:
    return spec(pod).get("initContainers") or []


def long_running_containers(pod: Item) -> list[dict[str, Any]]:
    """Regular containers plus native sidecars (init containers with restartPolicy Always)."""
    sidecars = [c for c in init_containers(pod) if c.get("restartPolicy") == "Always"]
    return containers(pod) + sidecars


# ---------------------------------------------------------------------------
# Resources
# ---------------------------------------------------------------------------

def _resources(c: dict[str, Any], kind: str) -> dict[str, Any]:
    return (c.get("resources") or {}).get(kind) or {}


def has_requests(pod: Item) -> bool:
    """True if every long-running container requests CPU and memory."""
    cs = long_running_containers(pod)
    return bool(cs) and all(
        "cpu" in _resources(c, "requests") and "memory" in _resources(c, "requests")
        for c in cs)


def has_memory_limit(pod: Item) -> bool:
    cs = long_running_containers(pod)
    return bool(cs) and all("memory" in _resources(c, "limits") for c in cs)


def has_cpu_limit(pod: Item) -> bool:
    cs = long_running_containers(pod)
    return bool(cs) and all("cpu" in _resources(c, "limits") for c in cs)


# ---------------------------------------------------------------------------
# Probes
# ---------------------------------------------------------------------------

def probe_containers(pod: Item, ignore: Iterable[str] = DEFAULT_PROBE_IGNORE) -> list[dict[str, Any]]:
    """Containers the probe check applies to; empty if the pod is exempt.

    Job pods run to completion and need no probes. Injected sidecars such as
    istio-proxy ship with a readiness probe only and are skipped. A pod made
    up only of skipped containers (an Istio gateway, for example) is exempt.
    """
    if "Job" in owner_kinds(pod):
        return []
    skip = set(ignore)
    return [c for c in containers(pod) if c.get("name") not in skip]


def has_probes(pod: Item, ignore: Iterable[str] = DEFAULT_PROBE_IGNORE) -> bool:
    """True if every checked container has a liveness and a readiness probe."""
    cs = probe_containers(pod, ignore)
    return bool(cs) and all(c.get("livenessProbe") and c.get("readinessProbe") for c in cs)


# ---------------------------------------------------------------------------
# Istio
# ---------------------------------------------------------------------------

def _istio_proxies(pod: Item) -> list[dict[str, Any]]:
    return [c for c in containers(pod) + init_containers(pod) if c.get("name") == ISTIO_PROXY]


def is_istio_gateway(pod: Item) -> bool:
    """An Istio gateway runs istio-proxy as the router, not as a sidecar."""
    for proxy in _istio_proxies(pod):
        args = proxy.get("args") or []
        if len(args) >= 2 and args[0] == "proxy" and args[1] == "router":
            return True
    labels = labels_of(pod)
    return "gateway.networking.k8s.io/gateway-name" in labels and bool(_istio_proxies(pod))


def has_sidecar(pod: Item) -> bool:
    """istio-proxy as sidecar, in containers or initContainers (native sidecars)."""
    return bool(_istio_proxies(pod)) and not is_istio_gateway(pod)


def is_ambient(pod: Item) -> bool:
    return annotations_of(pod).get("ambient.istio.io/redirection") == "enabled"


def is_opted_out(pod: Item) -> bool:
    """sidecar.istio.io/inject=false as label (current) or annotation (legacy)."""
    key = "sidecar.istio.io/inject"
    return "false" in (labels_of(pod).get(key), annotations_of(pod).get(key))


def is_mesh_eligible(pod: Item) -> bool:
    """Pods that can join the mesh: no gateways, no hostNetwork, no static pods."""
    if is_istio_gateway(pod) or spec(pod).get("hostNetwork"):
        return False
    return "Node" not in owner_kinds(pod)


def proxy_version(pod: Item) -> str | None:
    """Tag of the istio-proxy image, e.g. '1.32.1'."""
    for proxy in _istio_proxies(pod):
        image = proxy.get("image") or ""
        tail = image.rsplit("/", 1)[-1]
        if "@" in tail:
            return tail.split("@", 1)[1][:19]
        if ":" in tail:
            return tail.split(":", 1)[1]
    return None
