"""Requests, pagination, version fallback, grouping and caching in api.py."""
from __future__ import annotations

import pytest
from kubernetes.client.exceptions import ApiException

from kubestats import api
from kubestats.models import GVR
from tests.fakes import FakeApiServer, cluster, obj

WIDGETS = GVR("example.io", ("v2", "v1"), "widgets")


class TestListPages:
    def test_follows_continue_token(self) -> None:
        server = FakeApiServer(page_size=2).serve(WIDGETS, *(obj("a", f"w{i}") for i in range(5)))
        items = cluster(server).list(WIDGETS, "v2")
        assert [i["metadata"]["name"] for i in items] == ["w0", "w1", "w2", "w3", "w4"]
        assert [r.query.get("continue") for r in server.requests] == [None, "2", "4"]
        assert all(r.query["limit"] == str(api.PAGE_SIZE) for r in server.requests)

    def test_expired_continue_token_restarts_once(self) -> None:
        server = FakeApiServer(page_size=1).serve(WIDGETS, obj("a", "w0"), obj("a", "w1"))
        expired = iter([True])
        server.fail(410, "Gone", when=lambda r: r.query.get("continue") == "1"
                    and next(expired, False))
        items = cluster(server).list(WIDGETS, "v2")
        assert len(items) == 2
        assert [r.query.get("continue") for r in server.requests] == [None, "1", None, "1"]

    def test_metadata_only_sets_accept_header(self, server: FakeApiServer) -> None:
        server.serve(WIDGETS, obj("a"))
        cluster(server).list(WIDGETS, "v2", metadata_only=True)
        assert "PartialObjectMetadataList" in server.requests[0].accept

    def test_core_group_path(self, server: FakeApiServer) -> None:
        pods = GVR("", ("v1",), "pods")
        server.serve(pods, obj("a"))
        cluster(server).list(pods, "v1", "a")
        assert server.requests[0].path == "/api/v1/namespaces/a/pods"


class TestErrors:
    def test_request_error_keeps_path_and_status(self, server: FakeApiServer) -> None:
        server.serve(WIDGETS).fail(403, "Forbidden", plural="widgets")
        with pytest.raises(api.RequestError) as exc:
            cluster(server).list(WIDGETS, "v2")
        assert exc.value.status == 403
        assert exc.value.path == "/apis/example.io/v2/widgets"

    def test_transport_error_fails_later_requests_fast(self, server: FakeApiServer) -> None:
        server.serve(WIDGETS).fail(0, "ReadTimeoutError: timed out", plural="widgets")
        c = cluster(server)
        with pytest.raises(ApiException):
            c.list(WIDGETS, "v2")
        with pytest.raises(ApiException, match="ReadTimeoutError"):
            c.list(GVR("other.io", ("v1",), "things"), "v1")
        assert len(server.requests) == 1
        assert c.transport_error is not None

    def test_reason_texts(self) -> None:
        assert api.reason(ApiException(status=403, reason="Forbidden")) == "403 Forbidden"
        assert api.reason(ApiException(status=0, reason="Timeout")) == "Timeout"
        assert api.reason(ValueError("x")) == "x"

    def test_collect_records_reason(self) -> None:
        errors: dict[str, str] = {}

        def boom() -> int:
            raise ApiException(status=500, reason="Internal")
        assert api.collect(errors, "metric", boom) is None
        assert errors == {"metric": "500 Internal"}
        assert api.collect(errors, "other", lambda: 0) == 0


class TestListAnyVersion:
    def test_falls_back_and_remembers_version(self, server: FakeApiServer) -> None:
        server.serve(WIDGETS, obj("a"), version="v1")
        c = cluster(server)
        assert len(c.list_any_version(WIDGETS) or []) == 1
        # discovery shows that only v1 is served: no list request for v2
        assert [r.version for r in server.lists("widgets")] == ["v1"]
        c.list_any_version(WIDGETS, "a")
        assert [r.version for r in server.lists("widgets")] == ["v1", "v1"]

    def test_not_installed_is_none_and_remembered(self, server: FakeApiServer) -> None:
        c = cluster(server)
        assert c.list_any_version(WIDGETS) is None
        assert c.list_any_version(WIDGETS) is None
        assert len(server.requests) == 2  # discovery of v2 and v1, once each
        assert not server.lists("widgets")

    def test_other_errors_raise(self, server: FakeApiServer) -> None:
        server.serve(WIDGETS).fail(500, "Internal", plural="widgets")
        with pytest.raises(ApiException):
            cluster(server).list_any_version(WIDGETS)


class TestListByNamespace:
    def test_one_cluster_wide_request_grouped(self, server: FakeApiServer) -> None:
        server.serve(WIDGETS, obj("a"), obj("a", "y"), obj("b"), obj("other"))
        result = cluster(server).list_by_namespace(WIDGETS, ["a", "b", "c"])
        assert {ns: len(items) for ns, items in result.items.items()} == {"a": 2, "b": 1}
        assert result.get("c") == []
        assert [r.namespace for r in server.lists("widgets")] == [None]

    def test_forbidden_falls_back_per_namespace(self, server: FakeApiServer) -> None:
        server.serve(WIDGETS, obj("a"), obj("locked"))
        server.fail(403, "Forbidden", plural="widgets", namespace=None)
        server.fail(403, "Forbidden", plural="widgets", namespace="locked")
        result = cluster(server, workers=4).list_by_namespace(WIDGETS, ["a", "locked"])
        assert result.count("a") == 1
        assert result.errors == {"locked": "widgets.example.io: 403 Forbidden"}
        with pytest.raises(api.FetchError, match="403 Forbidden"):
            result.get("locked")

    def test_other_error_marks_every_namespace(self, server: FakeApiServer) -> None:
        server.serve(WIDGETS).fail(500, "Internal", plural="widgets")
        result = cluster(server).list_by_namespace(WIDGETS, ["a", "b"])
        assert result.errors == dict.fromkeys(["a", "b"], "widgets.example.io: 500 Internal")
        assert all(r.namespace is None for r in server.lists("widgets"))

    def test_single_namespace_lists_namespaced(self, server: FakeApiServer) -> None:
        server.serve(WIDGETS, obj("a"))
        assert cluster(server).list_by_namespace(WIDGETS, ["a"]).count("a") == 1
        assert [r.namespace for r in server.lists("widgets")] == ["a"]

    def test_not_installed_is_empty(self, server: FakeApiServer) -> None:
        result = cluster(server).list_by_namespace(WIDGETS, ["a", "b"])
        assert result.errors == {}
        assert result.get("a") == []

    def test_group_by_assigns_items_to_other_namespaces(self, server: FakeApiServer) -> None:
        server.serve(WIDGETS, obj("argocd", spec={"target": "a"}), obj("argocd", spec={}))

        def target(item: api.Item) -> list[str]:
            return [api.spec(item).get("target") or api.meta(item)["namespace"]]
        result = cluster(server).list_by_namespace(WIDGETS, ["a"], group_by=target)
        assert result.count("a") == 1  # even with one namespace: cluster-wide list

    def test_cache_shares_listings(self, server: FakeApiServer) -> None:
        server.serve(WIDGETS, obj("a"))
        c = cluster(server)
        c.list_by_namespace(WIDGETS, ["a", "b"])
        c.list_by_namespace(WIDGETS, ["a", "b"])
        c.list(WIDGETS, "v2")
        assert len(server.lists("widgets")) == 1


class TestParallel:
    def test_gather_keeps_keys_and_map_keeps_order(self, server: FakeApiServer) -> None:
        c = cluster(server, workers=4)
        assert c.gather({"x": lambda: 1, "y": lambda: 2}) == {"x": 1, "y": 2}
        assert c.map(lambda n: n * 2, range(10)) == [n * 2 for n in range(10)]


def test_count_sums_listings() -> None:
    a = api.NamespacedItems(items={"ns": [{}, {}]})
    b = api.NamespacedItems(items={"ns": [{}]})
    assert api.count("ns", a, b) == 3
    with pytest.raises(api.FetchError):
        api.count("ns", a, api.NamespacedItems(errors={"ns": "403"}))


class TestDiscovery:
    def test_forbidden_but_not_installed_counts_as_empty(self, server: FakeApiServer) -> None:
        # Without list rights the API server answers 403 even for unknown types.
        server.fail(403, "Forbidden", plural="widgets")
        result = cluster(server).list_by_namespace(WIDGETS, ["a", "b"])
        assert result.errors == {}
        assert not server.lists("widgets")

    def test_failed_discovery_still_tries_the_list(self, server: FakeApiServer) -> None:
        server.serve(WIDGETS, obj("a"))
        server.fail(503, "Unavailable", when=lambda r: r.plural == "")
        assert cluster(server).list_by_namespace(WIDGETS, ["a", "b"]).count("a") == 1
