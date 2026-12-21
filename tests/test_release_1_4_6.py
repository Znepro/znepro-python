"""Release 1.4.6: Qiskit datetime cards and Engine 0.2.0 receipt fields."""

from __future__ import annotations

import json
from datetime import date, datetime

from znepro import MitigationResult, extract_from_qiskit


class _Scalar:
    def __init__(self, value: float) -> None:
        self._value = value

    def item(self) -> float:
        return self._value


class _Props:
    def __init__(self, body: dict) -> None:
        self._body = body

    def to_dict(self) -> dict:
        return self._body


class _Instruction:
    def __init__(self, error: float, duration: float) -> None:
        self.error = error
        self.duration = duration


class _Target:
    def __init__(self) -> None:
        self.qubit_properties = [
            type("QP", (), {"t1": 50e-6, "t2": 40e-6})(),
            type("QP", (), {"t1": 60e-6, "t2": 30e-6})(),
        ]

    def items(self):
        return [
            ("sx", {(0,): _Instruction(0.001, 35e-9)}),
            ("cx", {(0, 1): _Instruction(0.02, 300e-9)}),
            ("measure", {(0,): _Instruction(0.01, 1e-6), (1,): _Instruction(0.01, 1e-6)}),
        ]


def _properties_body() -> dict:
    return {
        "backend_name": "fake_fez",
        "last_update_date": datetime(2026, 12, 18, 15, 4, 5),
        "qubits": [
            [
                {
                    "name": "T1",
                    "value": 100e-6,
                    "unit": "s",
                    "date": datetime(2026, 12, 1, 0, 0, 0),
                }
            ],
            [
                {
                    "name": "T1",
                    "value": 80e-6,
                    "unit": "s",
                    "date": date(2026, 12, 2),
                }
            ],
        ],
        "gates": [
            {
                "gate": "cx",
                "qubits": [0, 1],
                "parameters": [
                    {"name": "gate_error", "value": _Scalar(0.02), "date": datetime(2026, 12, 3, 8, 0, 0)},
                    {"name": "gate_length", "value": 300e-9, "unit": "s"},
                ],
            }
        ],
    }


class _DatetimeBackend:
    name = "fake_fez"

    def __init__(self, body: dict | None = None, target: _Target | None = None) -> None:
        self._body = _properties_body() if body is None else body
        self.target = target

    def properties(self) -> _Props:
        return _Props(self._body)


def test_extract_from_qiskit_backend_accepts_datetime_properties() -> None:
    stamped = _properties_body()
    backend = _DatetimeBackend(stamped)
    card = extract_from_qiskit(backend)
    normalized = json.loads(json.dumps(stamped, default=str))
    normalized["qubits"][0][0]["date"] = stamped["qubits"][0][0]["date"].isoformat()
    normalized["qubits"][1][0]["date"] = stamped["qubits"][1][0]["date"].isoformat()
    normalized["last_update_date"] = stamped["last_update_date"].isoformat()
    normalized["gates"][0]["parameters"][0]["value"] = 0.02
    normalized["gates"][0]["parameters"][0]["date"] = stamped["gates"][0]["parameters"][0]["date"].isoformat()
    direct = extract_from_qiskit(normalized)
    assert card.qubit_count() == direct.qubit_count() == 2
    assert card.edge_count() == direct.edge_count() == 1
    assert card.to_json() == direct.to_json()


def test_extract_from_qiskit_falls_back_to_target_when_properties_are_not_json() -> None:
    target = _Target()
    body = _properties_body()
    body["qubits"][0][0]["value"] = float("nan")
    backend = _DatetimeBackend(body, target=target)
    card = extract_from_qiskit(backend)
    expected = extract_from_qiskit(target)
    assert card.to_json() == expected.to_json()
    assert card.qubit_count() == 2
    assert card.edge_count() == 1


def test_std_error_reads_propagated_std_error_from_metrics_or_top_level() -> None:
    nested = MitigationResult.from_document(
        {"status": "COMPLETED", "metrics": {"mitigated_expectation": 0.4, "propagated_std_error": 0.015}}
    )
    assert nested.std_error == nested["std_error"] == nested.metrics["std_error"] == 0.015
    top = MitigationResult.from_document(
        {"status": "COMPLETED", "mitigated_expectation": 0.4, "propagated_std_error": 0.021}
    )
    assert top.std_error == 0.021
    explicit = MitigationResult.from_document(
        {
            "metrics": {"std_error": 0.01, "propagated_std_error": 0.99, "mitigated_expectation": 0.4},
        }
    )
    assert explicit.std_error == 0.01


def test_mitigation_applied_and_billing_mode_on_calibrated_and_passthrough_receipts() -> None:
    calibrated = MitigationResult.from_document(
        {
            "status": "COMPLETED",
            "calibration_applied": True,
            "metrics": {
                "mitigated_expectation": 0.8,
                "mitigation_applied": True,
                "billing_mode": "ticket",
                "std_error": 0.01,
            },
        }
    )
    assert calibrated.calibration_applied is True
    assert calibrated.mitigation_applied is True
    assert calibrated.billing_mode == "ticket"
    assert calibrated["mitigation_applied"] is True
    assert calibrated["billing_mode"] == "ticket"

    guarded = MitigationResult.from_document(
        {
            "status": "COMPLETED",
            "calibration_applied": False,
            "metrics": {
                "mitigated_expectation": 0.2,
                "mitigation_applied": False,
                "billing_mode": "passthrough_guard",
                "propagated_std_error": 0.015,
            },
            "joint_terms": [
                {
                    "pauli": "ZZ",
                    "coefficient": 1.0,
                    "mitigated_expectation": 0.2,
                    "gain_capped": True,
                    "gain_cap_reason": "guard",
                    "propagated_std_error": 0.015,
                }
            ],
        }
    )
    assert guarded.mitigation_applied is False
    assert guarded.billing_mode == "passthrough_guard"
    assert guarded["mitigation_applied"] is False
    assert guarded["billing_mode"] == "passthrough_guard"
    assert guarded.std_error == 0.015
    assert guarded.joint_terms == {"ZZ": 0.2}
    row = guarded["joint_terms"][0]
    exported = guarded.to_dict()["joint_terms"][0]
    for source in (row, exported):
        assert source["gain_capped"] is True
        assert source["gain_cap_reason"] == "guard"
        assert source["propagated_std_error"] == 0.015
