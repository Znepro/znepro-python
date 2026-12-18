"""Normalize IQM quality-metric sets without importing ``iqm-client``."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from typing import Any

_CLIENT_ATTRS = ("iqm_client", "_iqm_client", "client", "_client")


def unwrap_calibration_snapshot(source: Any) -> Any:
    """Return the document nested under ``calibration_snapshot``, if that is all this is."""
    if isinstance(source, str):
        text = source.lstrip()
        if not text.startswith(("{", "[")):
            return source
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError:
            return source
        unwrapped = unwrap_calibration_snapshot(parsed)
        if unwrapped is parsed:
            return source
        return unwrapped
    if isinstance(source, Mapping) and _is_snapshot_wrapper(source):
        return unwrap_calibration_snapshot(source["calibration_snapshot"])
    return source


def _is_snapshot_wrapper(source: Mapping[str, Any]) -> bool:
    if "calibration_snapshot" not in source:
        return False
    return not (
        source.get("format") == "iqm_quality_metric_set"
        or "quality_metric_set" in source
        or "gate_durations" in source
        or "qubits" in source
        or "gates" in source
        or _has_dut_observations(source)
    )


def is_iqm_calibration_source(source: Any) -> bool:
    """Return whether ``source`` is an IQM metric set, wrapper, or client."""
    source = unwrap_calibration_snapshot(source)
    if isinstance(source, str):
        text = source.lstrip()
        if not text.startswith(("{", "[")):
            return False
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError:
            return False
        return is_iqm_calibration_source(parsed)
    if isinstance(source, Mapping):
        if source.get("format") == "iqm_quality_metric_set":
            return True
        if "quality_metric_set" in source or "gate_durations" in source:
            return True
        return _has_dut_observations(source)
    if _quality_method(source) is not None or _has_dut_observations(source):
        return True
    return _find_client(source) is not None


def iqm_source_to_document(source: Any) -> dict[str, Any]:
    """Return a JSON-ready quality-metric document."""
    source = unwrap_calibration_snapshot(source)
    if isinstance(source, str):
        try:
            parsed = json.loads(source)
        except json.JSONDecodeError as exc:
            raise ValueError("IQM calibration source is not JSON") from exc
        return iqm_source_to_document(parsed)
    if isinstance(source, Mapping) and (
        source.get("format") == "iqm_quality_metric_set"
        or "quality_metric_set" in source
        or "gate_durations" in source
        or _has_dut_observations(source)
    ):
        return _normalize_wrapper(source)
    metric = _coerce_metric_set(source)
    if metric is None:
        client = _find_client(source)
        if client is not None:
            fetched = _call_quality(client, owner=source)
            metric = _coerce_metric_set(fetched if fetched is not None else client)
    if metric is None:
        fetched = _call_quality(source)
        if fetched is not None:
            metric = _coerce_metric_set(fetched)
    if metric is None:
        raise ValueError("source is not an IQM quality metric set or client")
    return metric


def _normalize_wrapper(source: Mapping[str, Any]) -> dict[str, Any]:
    document: dict[str, Any] = {}
    if source.get("format") is not None:
        document["format"] = source.get("format")
    if "qubit_names" in source:
        document["qubit_names"] = _json_names(source.get("qubit_names"))
    if "quality_metric_set" in source:
        nested = _coerce_metric_set(source.get("quality_metric_set"))
        document["quality_metric_set"] = nested if nested is not None else {"observations": []}
    elif _has_dut_observations(source):
        document["observations"] = _observation_rows(source.get("observations"))
    if "gate_durations" in source:
        document["gate_durations"] = _normalize_durations(source.get("gate_durations"))
    if "quality_metric_set" not in document and "observations" not in document and "gate_durations" not in document:
        raise ValueError("source is not an IQM quality metric set or client")
    return document


def _normalize_durations(node: Any) -> Any:
    if isinstance(node, Mapping) and "observations" not in node and "dut_field" not in node:
        converted: dict[str, Any] = {}
        for key, value in node.items():
            if isinstance(value, Mapping):
                converted[str(key)] = {
                    "value": value.get("value"),
                    "unit": value.get("unit"),
                    "invalid": bool(value.get("invalid", False)),
                }
            else:
                converted[str(key)] = value
        return converted
    rows = _observation_rows(node)
    if rows:
        return rows
    coerced = _coerce_metric_set(node)
    if coerced is not None:
        return coerced
    return []


def _coerce_metric_set(source: Any) -> dict[str, Any] | None:
    if source is None:
        return None
    if isinstance(source, Mapping):
        if _has_dut_observations(source):
            document: dict[str, Any] = {"observations": _observation_rows(source.get("observations"))}
            if "qubit_names" in source:
                document["qubit_names"] = _json_names(source.get("qubit_names"))
            return document
        if "observations" in source:
            return {"observations": _observation_rows(source.get("observations"))}
        return None
    for method in ("model_dump", "to_dict"):
        dump = getattr(source, method, None)
        if callable(dump):
            try:
                payload = dump()
            except TypeError:
                payload = None
            if isinstance(payload, Mapping):
                coerced = _coerce_metric_set(payload)
                if coerced is not None:
                    return coerced
    observations = getattr(source, "observations", None)
    if observations is None:
        return None
    rows = _observation_rows(observations)
    if not rows and observations:
        return None
    document = {"observations": rows}
    names = getattr(source, "qubit_names", None)
    if isinstance(names, Mapping):
        document["qubit_names"] = _json_names(names)
    return document


def _observation_rows(source: Any) -> list[dict[str, Any]]:
    if isinstance(source, Mapping) or isinstance(source, (str, bytes)) or source is None:
        return []
    if not isinstance(source, Sequence):
        return []
    rows: list[dict[str, Any]] = []
    for item in source:
        row = _observation_dict(item)
        if row is not None:
            rows.append(row)
    return rows


def _observation_dict(item: Any) -> dict[str, Any] | None:
    if isinstance(item, Mapping):
        if "dut_field" not in item and "value" not in item:
            return None
        return {
            "dut_field": item.get("dut_field"),
            "value": item.get("value"),
            "unit": item.get("unit"),
            "invalid": bool(item.get("invalid", False)),
        }
    dut = getattr(item, "dut_field", None)
    if dut is None:
        return None
    return {
        "dut_field": dut,
        "value": getattr(item, "value", None),
        "unit": getattr(item, "unit", None),
        "invalid": bool(getattr(item, "invalid", False)),
    }


def _has_dut_observations(source: Any) -> bool:
    observations = source.get("observations") if isinstance(source, Mapping) else getattr(source, "observations", None)
    if isinstance(observations, (str, bytes)) or observations is None:
        return False
    if not isinstance(observations, Sequence):
        return False
    for item in observations:
        row = _observation_dict(item)
        if row is not None and row.get("dut_field"):
            return True
    return False


def _quality_method(source: Any) -> Any:
    for name in ("get_quality_metric_set", "get_calibration_set"):
        method = getattr(source, name, None)
        if callable(method):
            return method
    return None


def _call_quality(source: Any, owner: Any = None) -> Any:
    method = _quality_method(source)
    if method is None:
        return None
    for obj in (owner, source):
        if obj is None:
            continue
        for attr in ("calibration_set_id", "_calibration_set_id"):
            ident = getattr(obj, attr, None)
            if ident is None:
                continue
            try:
                return method(ident)
            except TypeError:
                continue
    try:
        return method()
    except TypeError:
        return None


def _find_client(source: Any) -> Any:
    for name in _CLIENT_ATTRS:
        inner = getattr(source, name, None)
        if inner is None or inner is source:
            continue
        if _quality_method(inner) is not None or _coerce_metric_set(inner) is not None:
            return inner
    return None


def _json_names(names: Any) -> dict[str, Any]:
    if not isinstance(names, Mapping):
        return {}
    return {str(key): value for key, value in names.items()}
