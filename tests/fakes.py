"""A fake Kubernetes API server and builders for API objects (as dicts)."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from kubernetes.client.exceptions import ApiException

from kubestats.api import Cluster
from kubestats.models import GVR, CliTool

Item = dict[str, Any]


@dataclass
class Request:
    path: str
    query: dict[str, str]
    accept: str
    group: str
    version: str
    plural: str
    namespace: str | None
    name: str | None


def _parse(path: str, query: list[tuple[str, str]], accept: str) -> Request:
    parts = path.strip("/").split("/")
    if parts[0] == "api":
        group, version, rest = "", parts[1], parts[2:]
    else:
        group, version, rest = parts[1], parts[2], parts[3:]
    namespace = name = None
    if rest and rest[0] == "namespaces" and len(rest) >= 3:
        namespace, rest = rest[1], rest[2:]
    plural = rest[0] if rest else ""  # empty: a discovery request
    if len(rest) > 1:
        name = rest[1]
    return Request(path, dict(query), accept, group, version, plural, namespace, name)


def _labels_match(selector: str | None, item: Item) -> bool:
    if not selector:
        return True
    labels = (item.get("metadata") or {}).get("labels") or {}
    for term in selector.split(","):
        key, _, value = term.partition("=")
        if labels.get(key) != value:
            return False
    return True


def _fields_match(selector: str | None, item: Item) -> bool:
    if not selector:
        return True
    for term in selector.split(","):
        key, _, value = term.partition("!=")
        if key == "status.phase" and (item.get("status") or {}).get("phase") == value:
            return False
    return True


class FakeApiServer:
    """Serves list and get requests from registered objects.

    Resource versions that were never registered with `serve` answer 404,
    like a CRD that is not installed. `fail` makes matching requests raise.
    """

    def __init__(self, page_size: int | None = None) -> None:
        self.objects: dict[tuple[str, str, str], list[Item]] = {}
        self.failures: list[tuple[Callable[[Request], bool], ApiException]] = []
        self.requests: list[Request] = []
        self.page_size = page_size

    def serve(self, gvr: GVR, *items: Item, version: str | None = None) -> FakeApiServer:
        key = (gvr.group, version or gvr.versions[0], gvr.plural)
        self.objects.setdefault(key, []).extend(items)
        return self

    def fail(self, status: int, reason: str = "Error", *, plural: str | None = None,
             namespace: str | None | bool = False, version: str | None = None,
             when: Callable[[Request], bool] | None = None) -> FakeApiServer:
        """Fail requests for `plural`. namespace=None: only cluster-wide lists;
        a string: only that namespace; False: every request."""
        def match(req: Request) -> bool:
            if plural is not None and req.plural != plural:
                return False
            if version is not None and req.version != version:
                return False
            if namespace is not False and req.namespace != namespace:
                return False
            return when(req) if when else True
        self.failures.append((match, ApiException(status=status, reason=reason)))
        return self

    def __call__(self, path: str, query: list[tuple[str, str]], accept: str) -> dict[str, Any]:
        req = _parse(path, query, accept)
        self.requests.append(req)
        for match, error in self.failures:
            if match(req):
                raise error
        if not req.plural:
            served = [p for (g, v, p) in self.objects if (g, v) == (req.group, req.version)]
            if not served:
                raise ApiException(status=404, reason="Not Found")
            return {"resources": [{"name": p} for p in served]}
        key = (req.group, req.version, req.plural)
        if key not in self.objects:
            raise ApiException(status=404, reason="Not Found")
        items = [i for i in self.objects[key]
                 if req.namespace is None or i["metadata"].get("namespace") == req.namespace]
        if req.name is not None:
            for item in items:
                if item["metadata"]["name"] == req.name:
                    return item
            raise ApiException(status=404, reason="Not Found")
        items = [i for i in items
                 if _labels_match(req.query.get("labelSelector"), i)
                 and _fields_match(req.query.get("fieldSelector"), i)]
        start = int(req.query.get("continue", "0"))
        size = self.page_size or len(items) or 1
        page = items[start:start + size]
        more = start + size < len(items)
        return {"items": page, "metadata": {"continue": str(start + size)} if more else {}}

    def lists(self, plural: str) -> list[Request]:
        """List requests (no discovery, no single-object reads) for `plural`."""
        return [r for r in self.requests if r.plural == plural and r.name is None]


def cluster(server: FakeApiServer, backend: CliTool = CliTool.kubectl, workers: int = 1) -> Cluster:
    return Cluster(server, backend=backend, workers=workers)


# ---------------------------------------------------------------------------
# Object builders
# ---------------------------------------------------------------------------

def obj(namespace: str | None, name: str = "x", *, labels: dict[str, str] | None = None,
        annotations: dict[str, str] | None = None, owner: str | None = None,
        spec: dict[str, Any] | None = None, status: dict[str, Any] | None = None) -> Item:
    metadata: dict[str, Any] = {"name": name}
    if namespace is not None:
        metadata["namespace"] = namespace
    if labels:
        metadata["labels"] = labels
    if annotations:
        metadata["annotations"] = annotations
    if owner:
        metadata["ownerReferences"] = [{"kind": owner, "name": "owner"}]
    item: Item = {"metadata": metadata, "spec": spec or {}}
    if status is not None:
        item["status"] = status
    return item


FULL = {"cpu": "100m", "memory": "64Mi"}


def container(name: str = "app", *, liveness: bool = True, readiness: bool = True,
              requests: dict[str, str] | None = FULL, limits: dict[str, str] | None = FULL,
              image: str | None = None, args: list[str] | None = None,
              restart_policy: str | None = None) -> dict[str, Any]:
    c: dict[str, Any] = {"name": name, "resources": {}}
    if liveness:
        c["livenessProbe"] = {"httpGet": {"path": "/"}}
    if readiness:
        c["readinessProbe"] = {"httpGet": {"path": "/"}}
    if requests is not None:
        c["resources"]["requests"] = requests
    if limits is not None:
        c["resources"]["limits"] = limits
    if image:
        c["image"] = image
    if args:
        c["args"] = args
    if restart_policy:
        c["restartPolicy"] = restart_policy
    return c


def istio_proxy(version: str = "1.32.1", *, native: bool = False) -> dict[str, Any]:
    """The injected sidecar: readiness probe only, like the injector sets it."""
    return container("istio-proxy", liveness=False, image=f"docker.io/istio/proxyv2:{version}",
                     args=["proxy", "sidecar"], restart_policy="Always" if native else None)


def gateway_proxy(version: str = "1.32.1") -> dict[str, Any]:
    return container("istio-proxy", liveness=False, image=f"docker.io/istio/proxyv2:{version}",
                     args=["proxy", "router", "--domain", "x"])


def pod(namespace: str, *containers: dict[str, Any], name: str = "p",
        init: list[dict[str, Any]] | None = None, phase: str = "Running",
        owner: str | None = "ReplicaSet", labels: dict[str, str] | None = None,
        annotations: dict[str, str] | None = None, host_network: bool = False) -> Item:
    s: dict[str, Any] = {"containers": list(containers) or [container()]}
    if init:
        s["initContainers"] = init
    if host_network:
        s["hostNetwork"] = True
    return obj(namespace, name, labels=labels, annotations=annotations, owner=owner,
               spec=s, status={"phase": phase})


def workload(namespace: str, name: str, *, replicas: int = 1,
             template_labels: dict[str, str] | None = None,
             labels: dict[str, str] | None = None,
             annotations: dict[str, str] | None = None) -> Item:
    return obj(namespace, name, labels=labels, annotations=annotations, spec={
        "replicas": replicas,
        "template": {"metadata": {"labels": template_labels or {"app": name}}},
    })
