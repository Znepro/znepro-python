"""ZNP-64: clipping fields on receipts and the one-time client warning."""

from __future__ import annotations

import copy
import itertools
import json
import warnings

import pytest

from znepro import MitigationResult, ZNEProClient, seal_envelope

_KEY = "ab" * 32
_PUT = "https://example-r2.cloudflarestorage.com/bucket/in"
_GET = "https://example-r2.cloudflarestorage.com/bucket/out"
_LABEL = "Z1 Z2 Z3 Z4 Z0"
_SHARED = ("bounds_applied", "clipped_terms", "quality_warning", "std_error", "propagated_std_error", "joint_terms")


def _notice(labels: list[str], existing: str | None = None) -> str:
    text = (
        f"Clipped to [-1, 1]: {', '.join(labels)}. The reported error reflects "
        "pre-clipping measurement uncertainty and should be interpreted with care."
    )
    return f"{existing}; {text}" if existing else text


def _row(label: str, value: float, error: float, clipped: bool) -> dict:
    return {
        "pauli": label,
        "coefficient": 1.0,
        "raw_expectation": 0.9 * value,
        "mitigated_expectation": value,
        "applied_gain": 1.01,
        "gain_capped": False,
        "gain_cap_reason": "unconstrained",
        "bounds_applied": clipped,
        "std_error": error,
        "propagated_std_error": error,
    }


def _receipt(raw, mitigated, error, clipped=(), rows=None, existing=None) -> dict:
    shared = {
        "bounds_applied": bool(clipped),
        "clipped_terms": list(clipped),
        "std_error": error,
        "propagated_std_error": error,
    }
    if clipped:
        shared["quality_warning"] = _notice(list(clipped), existing)
    if rows:
        shared["joint_terms"] = rows
    return {
        "job_id": "task-1",
        "status": "COMPLETED",
        "engine_version": "0.2.2",
        "metrics": {"raw_hardware_expectation": raw, "mitigated_expectation": mitigated, **copy.deepcopy(shared)},
        **shared,
    }


def _t5() -> dict:
    labels = [" ".join(f"Z{q}" for q in subset) for k in range(1, 6) for subset in itertools.combinations(range(5), k)]
    clipped = ["Z1", "Z2", "Z3", "Z1 Z2", "Z1 Z3", "Z2 Z3"]
    rows = [_row(label, 1.0, 0.0074, True) if label in clipped else _row(label, 0.0, 0.015625, False) for label in labels]
    return _receipt(0.0, 0.0, 0.015625, clipped, rows, "below_shot_noise_floor")


CASES = {
    "T1": _receipt(0.69677734375, 1.0, 0.0201, [_LABEL]),
    "T2": _receipt(-0.98046875, -0.984084, 0.002798),
    "T3_pos": _receipt(1.0, 1.0, 1.5625e-5),
    "T3_neg": _receipt(-1.0, -1.0, 1.5625e-5),
    "T5": _t5(),
    "T6": _receipt(1.0, 1.0, 0.000574, ["Z0"], [_row("Z0", 1.0, 0.000574, True), _row("Z1", 0.06, 0.018, False)]),
}

LEGACY = {
    "job_id": "J_run1_par0",
    "status": "COMPLETED",
    "engine_version": "0.2.0",
    "target_observable": _LABEL,
    "propagated_std_error": 1.5625e-5,
    "gain_capped": True,
    "metrics": {"raw_hardware_expectation": 0.69677734375, "mitigated_expectation": 1.0},
}


def _status(receipt: dict, mirrored: bool = False) -> dict:
    view = {"task_id": "task-1", "kind": "TASK_COMPLETED", "status": "COMPLETED", "metrics": copy.deepcopy(receipt["metrics"])}
    for key in _SHARED:
        if key in receipt:
            view["metrics"].setdefault(key, copy.deepcopy(receipt[key]))
            if mirrored:
                view[key] = copy.deepcopy(receipt[key])
    return view


def _submit(receipt: dict, path: str) -> tuple[MitigationResult, list[warnings.WarningMessage]]:
    def transport(method, url, body, headers, timeout):  # noqa: ARG001
        if url.endswith("/api/v1/client/tasks/init"):
            ticket = {"task_id": "task-1", "upload_presigned_url": _PUT, "output_presigned_url": _GET, "encryption_key_hex": _KEY}
            return 200, json.dumps(ticket).encode()
        if url == _PUT:
            return 200, b""
        if url.endswith("/api/v1/client/tasks/commit"):
            return 200, json.dumps({"status": "QUEUED"}).encode()
        if url == _GET:
            if path == "sealed":
                return 200, seal_envelope(json.dumps(receipt).encode(), _KEY)
            return 404, b""
        if url.endswith("/v1/tasks/task-1") and path != "sealed":
            return 200, json.dumps(_status(receipt, mirrored=path == "status_mirrored")).encode()
        raise AssertionError(f"unexpected request {method} {url}")

    client = ZNEProClient(api_key="test-key", transport=transport, timeout_s=5)
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        result = client.submit_job("OPENQASM 2.0;\nqreg q[2];\nh q[0];\n", {"00": 4096}, observable="Z0", poll_interval_s=0.1)
        _ = (result.bounds_applied, result.clipped_terms, result.quality_warning, result.to_dict())
    return result, [item for item in caught if issubclass(item.category, UserWarning)]


def _check(res: MitigationResult, receipt: dict) -> None:
    exported = res.to_dict()
    for key in ("bounds_applied", "clipped_terms", "std_error"):
        assert getattr(res, key) == res[key] == exported[key] == exported["metrics"][key] == receipt[key]
    assert res.quality_warning == receipt.get("quality_warning")
    if "quality_warning" in receipt:
        assert res["quality_warning"] == exported["quality_warning"] == receipt["quality_warning"]
    else:
        assert "quality_warning" not in res and "quality_warning" not in exported
    rows = receipt.get("joint_terms", [])
    assert res.joint_terms == {row["pauli"]: row["mitigated_expectation"] for row in rows}
    assert list(res.joint_term_details) == list(res.joint_terms)
    if rows:
        assert res["joint_terms"] == exported["joint_terms"] == rows
    for row in rows:
        detail = res.joint_term_details[row["pauli"]]
        assert detail["bounds_applied"] is (row["pauli"] in receipt["clipped_terms"])
        assert detail == row


@pytest.mark.parametrize("name", CASES)
@pytest.mark.parametrize("shape", ["receipt", "status", "status_mirrored"])
def test_from_document_exposes_fields_silently(name: str, shape: str) -> None:
    receipt = CASES[name]
    document = receipt if shape == "receipt" else _status(receipt, mirrored=shape == "status_mirrored")
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        _check(MitigationResult.from_document(document), receipt)


@pytest.mark.parametrize("name", CASES)
@pytest.mark.parametrize("path", ["sealed", "status", "status_mirrored"])
def test_submit_job_warns_once_when_clipped(name: str, path: str) -> None:
    receipt = CASES[name]
    res, caught = _submit(receipt, path)
    _check(res, receipt)
    assert len(caught) == (1 if receipt["bounds_applied"] else 0)
    if caught:
        assert caught[0].category is UserWarning
        assert str(caught[0].message) == receipt["quality_warning"]


@pytest.mark.parametrize("path", ["sealed", "status"])
def test_legacy_receipt_has_no_bounds_fields(path: str) -> None:
    res, caught = _submit(LEGACY, path)
    assert caught == []
    assert res.bounds_applied is None
    assert res.clipped_terms is None
    assert res.quality_warning is None
    assert res.std_error == 1.5625e-5
    assert res.joint_terms == {} and res.joint_term_details == {}
    assert res.get("bounds_applied") is None
    assert "bounds_applied" not in res.to_dict()


def test_top_level_wins_and_missing_text_is_filled() -> None:
    res = MitigationResult.from_document({"bounds_applied": True, "metrics": {"bounds_applied": False}})
    assert res.bounds_applied is res["bounds_applied"] is res.to_dict()["metrics"]["bounds_applied"] is True
    bare = {"status": "COMPLETED", "metrics": {"mitigated_expectation": 1.0, "bounds_applied": True, "clipped_terms": ["Z0"]}}
    _, caught = _submit(bare, "status")
    assert [str(item.message) for item in caught] == [_notice(["Z0"])]


def test_details_are_copies_and_accept_mappings() -> None:
    res = MitigationResult.from_document(copy.deepcopy(CASES["T6"]))
    res.joint_term_details["Z0"]["bounds_applied"] = False
    assert res.joint_term_details["Z0"]["bounds_applied"] is True
    mapped = MitigationResult.from_document({"joint_terms": {"z0": 0.5, "Z1": {"mitigated_expectation": 0.2}}})
    assert mapped.joint_term_details == {
        "Z0": {"pauli": "z0", "mitigated_expectation": 0.5},
        "Z1": {"pauli": "Z1", "mitigated_expectation": 0.2},
    }
