"""Access to the Kubernetes API: requests, pagination, caching, parallelism.

Every list call goes through `Cluster.list`, which issues plain GET requests
and returns the items as dicts, for built-in resources and custom resources
alike. A 404 means "resource type not installed" and counts as empty. Any
other API error (403, 429, 5xx, ...) makes a value unknown: the caller turns
the metric into None and records the reason in the stat's fetch_errors.
"""
from __future__ import annotations

import logging
import threading
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any, cast

import urllib3
from kubernetes import client, config
from kubernetes.client.exceptions import ApiException

from .models import GVR, CliTool

logger = logging.getLogger(__name__)

REQUEST_TIMEOUT_SECONDS = 30.0
PAGE_SIZE = 500
DEFAULT_WORKERS = 8

_ACCEPT_JSON = "application/json"
# Server returns only metadata (PartialObjectMetadataList): enough for counting.
_ACCEPT_METADATA = "application/json;as=PartialObjectMetadataList;g=meta.k8s.io;v=v1,application/json"

Item = dict[str, Any]
# (path, query parameters, Accept header) -> decoded JSON response
Transport = Callable[[str, list[tuple[str, str]], str], dict[str, Any]]


# ---------------------------------------------------------------------------
# Errors
# ---------------------------------------------------------------------------

class RequestError(ApiException):
    """An ApiException that remembers which request failed."""

    def __init__(self, status: int | None, reason: str | None, path: str) -> None:
        super().__init__(status=status, reason=reason)
        self.path = path


class FetchError(Exception):
    """A value could not be fetched; carries a short human-readable reason."""


def reason(e: Exception) -> str:
    """Short text for an API or transport error, e.g. '403 Forbidden'."""
    if isinstance(e, ApiException):
        if not e.status:  # transport error (timeout, connection refused, TLS)
            return str(e.reason or "request failed").strip()
        return f"{e.status} {e.reason}".strip()
    return str(e)


def collect[**P, T](errors: dict[str, str], metric: str, fn: Callable[P, T],
                    *args: P.args, **kwargs: P.kwargs) -> T | None:
    """Call fn; on a fetch or API error record the reason under `metric` and return None."""
    try:
        return fn(*args, **kwargs)
    except FetchError as e:
        errors[metric] = str(e)
    except ApiException as e:
        errors[metric] = reason(e)
    return None


# ---------------------------------------------------------------------------
# Item helpers
# ---------------------------------------------------------------------------

def meta(item: Item) -> dict[str, Any]:
    return item.get("metadata") or {}


def spec(item: Item) -> dict[str, Any]:
    return item.get("spec") or {}


def name_of(item: Item) -> str:
    return meta(item).get("name", "")


def labels_of(item: Item) -> dict[str, str]:
    return meta(item).get("labels") or {}


def annotations_of(item: Item) -> dict[str, str]:
    return meta(item).get("annotations") or {}


# ---------------------------------------------------------------------------
# Items grouped by namespace
# ---------------------------------------------------------------------------

@dataclass
class NamespacedItems:
    """Items of one resource type, grouped by namespace.

    A namespace in `errors` could not be listed; its items are unknown.
    """
    items: dict[str, list[Item]] = field(default_factory=dict)
    errors: dict[str, str] = field(default_factory=dict)

    def get(self, namespace: str) -> list[Item]:
        """Items in `namespace`. Raises FetchError if it could not be listed."""
        if namespace in self.errors:
            raise FetchError(self.errors[namespace])
        return self.items.get(namespace, [])

    def count(self, namespace: str) -> int:
        return len(self.get(namespace))


def count(namespace: str, *listings: NamespacedItems) -> int:
    """Summed item count in `namespace`. Raises FetchError if any listing failed there."""
    return sum(listing.count(namespace) for listing in listings)


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

def load_config(kubeconfig: str | None = None, context: str | None = None) -> None:
    """Load the cluster configuration.

    An explicit kubeconfig or context always wins. Without either, the
    in-cluster configuration is tried first, then the local ~/.kube/config.
    """
    if kubeconfig is None and context is None:
        try:
            config.load_incluster_config()
            return
        except config.ConfigException:
            pass
    config.load_kube_config(config_file=kubeconfig, context=context)


def current_context(kubeconfig: str | None = None, context: str | None = None) -> str:
    """Name of the active kubeconfig context, or 'in-cluster'."""
    try:
        _, active = config.list_kube_config_contexts(config_file=kubeconfig)
    except (config.ConfigException, OSError, TypeError):
        return context or "in-cluster"
    return context or (active or {}).get("name", "unknown")


def transport_reason(e: urllib3.exceptions.HTTPError) -> str:
    """Short text for a transport error: the innermost cause and the host."""
    inner: BaseException = e
    if isinstance(e, urllib3.exceptions.MaxRetryError) and e.reason is not None:
        inner = e.reason
    host = ""
    pool = getattr(e, "pool", None)
    if pool is not None and getattr(pool, "host", None):
        host = f" ({pool.host}:{pool.port})"
    text = type(inner).__name__
    if isinstance(inner, urllib3.exceptions.ConnectTimeoutError):
        text = "connect timeout"
    elif isinstance(inner, urllib3.exceptions.ReadTimeoutError):
        text = "read timeout"
    elif isinstance(inner, urllib3.exceptions.NewConnectionError):
        text = "connection refused or host unreachable"
    elif isinstance(inner, urllib3.exceptions.SSLError):
        text = "TLS error"
    return f"{text}{host}"


def client_transport(api_client: client.ApiClient, timeout: float) -> Transport:
    """A Transport that sends GET requests through the official client."""
    def get(path: str, query: list[tuple[str, str]], accept: str) -> dict[str, Any]:
        method, url, headers, body, post = api_client.param_serialize(
            "GET", path, query_params=query, header_params={"Accept": accept},
            auth_settings=["BearerToken"])
        try:
            response = api_client.call_api(method, url, headers, body, post,
                                           _request_timeout=timeout)
            response.read()
        except urllib3.exceptions.HTTPError as e:
            raise ApiException(status=0, reason=transport_reason(e)) from e
        data = api_client.response_deserialize(response, {"200": "object"}).data
        return cast(dict[str, Any], data)
    return get


# ---------------------------------------------------------------------------
# Cluster
# ---------------------------------------------------------------------------

def resource_path(gvr: GVR, version: str, namespace: str | None = None) -> str:
    base = f"/api/{version}" if not gvr.group else f"/apis/{gvr.group}/{version}"
    if namespace is not None:
        return f"{base}/namespaces/{namespace}/{gvr.plural}"
    return f"{base}/{gvr.plural}"


class Cluster:
    """One connection to a cluster, with a response cache and a worker pool.

    Collectors call `list_by_namespace` for the resources they need. Results
    are cached per query, so reports that share a resource (pods for adoption
    and Istio, Istio CRDs for the CRD report) list it only once.

    After the first transport error (timeout, connection refused) every
    further request fails at once with the same reason instead of waiting
    for its own timeout.
    """

    def __init__(self, transport: Transport, *, backend: CliTool = CliTool.kubectl,
                 workers: int = DEFAULT_WORKERS) -> None:
        self._transport = transport
        self.backend = backend
        self.workers = max(1, workers)
        self._cache: dict[tuple[Any, ...], Any] = {}
        self._versions: dict[tuple[str, str], str | None] = {}
        self._discovery: dict[tuple[str, str], set[str] | None] = {}
        self._lock = threading.Lock()
        self._transport_error: ApiException | None = None

    @classmethod
    def connect(cls, *, backend: CliTool = CliTool.kubectl,
                timeout: float = REQUEST_TIMEOUT_SECONDS,
                workers: int = DEFAULT_WORKERS) -> Cluster:
        """A Cluster using the configuration loaded by load_config()."""
        cfg = client.Configuration.get_default_copy()
        cfg.connection_pool_maxsize = max(cfg.connection_pool_maxsize or 0, workers * 2)
        # urllib3 retries three times by default, so a dead API server took
        # four timeouts per request. One retry covers a dropped connection.
        cfg.retries = 1
        return cls(client_transport(client.ApiClient(cfg), timeout),
                   backend=backend, workers=workers)

    @property
    def transport_error(self) -> ApiException | None:
        """The first timeout or connection error, if any request had one."""
        return self._transport_error

    # -- requests ----------------------------------------------------------

    def get(self, path: str, query: list[tuple[str, str]] | None = None,
            accept: str = _ACCEPT_JSON) -> dict[str, Any]:
        """One GET request. Raises RequestError (an ApiException) on failure."""
        if self._transport_error is not None:
            raise RequestError(0, reason(self._transport_error), path)
        try:
            return self._transport(path, query or [], accept)
        except ApiException as e:
            if not e.status:
                self._transport_error = e
            raise RequestError(e.status, e.reason, path) from e

    def _list_pages(self, path: str, query: list[tuple[str, str]], accept: str) -> list[Item]:
        """All items of a list request, fetched in pages of PAGE_SIZE.

        An expired continue token (410 Gone) restarts the listing once.
        """
        for attempt in range(2):
            items: list[Item] = []
            token: str | None = None
            try:
                while True:
                    params = [*query, ("limit", str(PAGE_SIZE))]
                    if token:
                        params.append(("continue", token))
                    page = self.get(path, params, accept)
                    items.extend(page.get("items") or [])
                    token = (page.get("metadata") or {}).get("continue")
                    if not token:
                        return items
            except ApiException as e:
                if e.status != 410 or attempt:
                    raise
                logger.debug("Continue token expired for %s, restarting the list", path)
        raise AssertionError("unreachable")

    def list(self, gvr: GVR, version: str, namespace: str | None = None, *,
             metadata_only: bool = False, field_selector: str | None = None,
             label_selector: str | None = None) -> list[Item]:
        """All items of one resource version. Raises RequestError, also on 404."""
        query: list[tuple[str, str]] = []
        if field_selector:
            query.append(("fieldSelector", field_selector))
        if label_selector:
            query.append(("labelSelector", label_selector))
        key = (gvr.group, version, gvr.plural, namespace, metadata_only,
               field_selector, label_selector)
        with self._lock:
            if key in self._cache:
                return self._cache[key]
        accept = _ACCEPT_METADATA if metadata_only else _ACCEPT_JSON
        items = self._list_pages(resource_path(gvr, version, namespace), query, accept)
        with self._lock:
            self._cache[key] = items
        return items

    def served(self, gvr: GVR, version: str) -> bool | None:
        """Whether the API server serves `gvr` in `version`, from API discovery.

        Discovery is readable for every authenticated user, so this tells
        "not installed" apart from "forbidden": without list rights the API
        server answers 403 even for resource types that do not exist.
        None means discovery itself failed; callers then just try the list.
        """
        key = (gvr.group, version)
        with self._lock:
            cached = key in self._discovery
            resources = self._discovery.get(key)
        if not cached:
            base = f"/api/{version}" if not gvr.group else f"/apis/{gvr.group}/{version}"
            try:
                doc = self.get(base)
                resources = {r.get("name", "") for r in doc.get("resources") or []}
            except ApiException as e:
                if e.status != 404:
                    logger.debug("Discovery of %s failed: %s", base, reason(e))
                    return None
                resources = set()
            with self._lock:
                self._discovery[key] = resources
        return resources is not None and gvr.plural in resources

    def list_any_version(self, gvr: GVR, namespace: str | None = None,
                         **kwargs: Any) -> list[Item] | None:
        """Items of the first served version of `gvr`; None if no version is installed.

        Lists cluster-wide when `namespace` is None. Raises ApiException on any
        error other than 404. The version found is remembered for later calls.
        """
        vkey = (gvr.group, gvr.plural)
        known = self._versions.get(vkey, "")
        if known is None:
            return None
        versions = (known,) if known else tuple(
            v for v in gvr.versions if self.served(gvr, v) is not False)
        if not versions:
            self._versions[vkey] = None
            return None
        for version in versions:
            try:
                items = self.list(gvr, version, namespace, **kwargs)
            except ApiException as e:
                if e.status != 404:
                    raise
                continue
            self._versions[vkey] = version
            return items
        # A namespaced 404 can also mean "namespace gone"; only remember
        # "not installed" for cluster-wide lists.
        if namespace is None:
            self._versions[vkey] = None
        return None

    def list_by_namespace(self, gvr: GVR, namespaces: list[str], *,
                          group_by: Callable[[Item], Iterable[str]] | None = None,
                          **kwargs: Any) -> NamespacedItems:
        """Items of `gvr` for `namespaces`, with one cluster-wide request if possible.

        Falls back to one request per namespace if the cluster-wide list is
        forbidden (403) or only one namespace is wanted. A resource type that
        is not installed yields no items. `group_by` maps an item to the
        namespaces it counts for (default: its own namespace); it only works
        with the cluster-wide list.
        """
        key = ("by-namespace", gvr, tuple(namespaces), group_by,
               tuple(sorted(kwargs.items())))
        with self._lock:
            if key in self._cache:
                return self._cache[key]
        result = self._list_by_namespace(gvr, namespaces, group_by, kwargs)
        with self._lock:
            self._cache[key] = result
        return result

    def _list_by_namespace(self, gvr: GVR, namespaces: list[str],
                           group_by: Callable[[Item], Iterable[str]] | None,
                           kwargs: dict[str, Any]) -> NamespacedItems:
        def fmt(e: Exception) -> str:
            return f"{gvr.label}: {reason(e)}"

        result = NamespacedItems()
        if len(namespaces) > 1 or group_by is not None:
            try:
                items = self.list_any_version(gvr, **kwargs) or []
            except ApiException as e:
                if e.status != 403:
                    result.errors = dict.fromkeys(namespaces, fmt(e))
                    return result
                logger.debug("Cluster-wide list of %s forbidden, listing per namespace",
                             gvr.label)
            else:
                wanted = set(namespaces)
                group = group_by or (lambda item: [meta(item).get("namespace", "")])
                for item in items:
                    for ns in group(item):
                        if ns in wanted:
                            result.items.setdefault(ns, []).append(item)
                return result

        def one(ns: str) -> tuple[str, list[Item] | None, str | None]:
            try:
                return ns, self.list_any_version(gvr, ns, **kwargs) or [], None
            except ApiException as e:
                return ns, None, fmt(e)

        for ns, items, error in self.map(one, namespaces):
            if error is not None:
                result.errors[ns] = error
            else:
                result.items[ns] = items or []
        return result

    # -- parallelism -------------------------------------------------------

    def map[T, R](self, fn: Callable[[T], R], args: Iterable[T]) -> list[R]:
        """fn over args on the worker pool, results in input order."""
        args = list(args)
        if self.workers == 1 or len(args) <= 1:
            return [fn(a) for a in args]
        with ThreadPoolExecutor(max_workers=self.workers) as pool:
            return list(pool.map(fn, args))

    def gather[R](self, calls: dict[str, Callable[[], R]]) -> dict[str, R]:
        """Run independent calls on the worker pool; results by key."""
        keys = list(calls)
        return dict(zip(keys, self.map(lambda k: calls[k](), keys), strict=True))
