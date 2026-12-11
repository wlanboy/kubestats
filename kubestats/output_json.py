"""JSON serialization: one document per run, with run metadata.

Unknown values are null. Every stat keeps its fetch_errors, so a consumer
can tell "not installed" (0) from "not readable" (null).
"""
from __future__ import annotations

import dataclasses
import json
from datetime import UTC, datetime
from enum import Enum
from typing import Any

from .models import CRDStat, IstioNamespaceStat
from .summary import Figure


def _plain(obj: Any) -> Any:
    if dataclasses.is_dataclass(obj) and not isinstance(obj, type):
        data = {f.name: _plain(getattr(obj, f.name)) for f in dataclasses.fields(obj)}
        # Derived values a consumer would otherwise have to recompute.
        if isinstance(obj, IstioNamespaceStat):
            data["injection_enabled"] = obj.injection_enabled
            data["coverage_pct"] = obj.coverage_pct
        if isinstance(obj, Figure):
            data["pct"] = obj.pct
        if isinstance(obj, CRDStat):
            data["total_instances"] = obj.total_instances
            data["namespace_count"] = obj.namespace_count
        return data
    if isinstance(obj, dict):
        return {str(k): _plain(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_plain(v) for v in obj]
    if isinstance(obj, Enum):
        return obj.value
    return obj


def metadata(*, version: str, context: str, backend: str, namespaces: list[str],
             excluded: list[str], options: dict[str, Any]) -> dict[str, Any]:
    return {
        "tool": "kubestats",
        "version": version,
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "context": context,
        "backend": backend,
        "namespaces": namespaces,
        "excluded_namespaces": excluded,
        "options": options,
    }


def render(meta: dict[str, Any], reports: dict[str, Any]) -> str:
    """The JSON document: {"meta": ..., <report name>: <data>, ...}."""
    doc = {"meta": meta, **{name: _plain(data) for name, data in reports.items()}}
    return json.dumps(doc, indent=2, ensure_ascii=False) + "\n"
