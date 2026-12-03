"""Receipt access stays identical across attribute, flat key, and metrics."""

from __future__ import annotations

from znepro import MitigationResult


def _assert_expectation(result: MitigationResult, expected: float) -> None:
    assert result.mitigated_expectation == expected
    assert result["mitigated_expectation"] == expected
    assert result.get("mitigated_expectation") == expected
    assert result["metrics"]["mitigated_expectation"] == expected
    assert result.metrics["mitigated_expectation"] == expected
    assert "mitigated_expectation" in result
    exported = result.to_dict()
    assert exported["mitigated_expectation"] == expected
    assert exported["metrics"]["mitigated_expectation"] == expected


def test_nested_metrics_receipt_bridges_to_attributes_and_flat_keys():
    result = MitigationResult.from_document(
        {
            "status": "COMPLETED",
            "job_id": "job-nested",
            "engine_version": "0.2.0",
            "calibration_applied": True,
            "metrics": {
                "mitigated_expectation": 0.5,
                "unmitigated_expectation": 0.4,
                "std_error": 0.01,
                "mitigation_method": "znepro",
            },
        }
    )
    _assert_expectation(result, 0.5)
    assert result.raw_expectation == result["raw_expectation"] == result["metrics"]["raw_expectation"] == 0.4
    assert result["metrics"]["unmitigated_expectation"] == 0.4
    assert result.std_error == result["std_error"] == result["metrics"]["std_error"] == 0.01
    assert result.job_id == "job-nested"
    assert result.engine_version == "0.2.0"
    assert result.calibration_applied is True
    assert result["calibration_applied"] is True
    assert result.get("missing") is None


def test_flat_receipt_is_visible_inside_metrics():
    result = MitigationResult(
        {
            "status": "COMPLETED",
            "mitigated_expectation": 0.91,
            "unmitigated_expectation": 0.75,
            "std_error": 0.02,
            "job_id": "job-flat",
            "engine_version": "0.2.0",
        }
    )
    _assert_expectation(result, 0.91)
    assert result.raw_expectation == 0.75
    assert result["metrics"]["unmitigated_expectation"] == 0.75
    assert result["metrics"]["std_error"] == 0.02
    assert result.job_id == result["job_id"] == "job-flat"
    assert result.engine_version == "0.2.0"


def test_metrics_value_wins_when_top_level_differs():
    result = MitigationResult(
        {
            "mitigated_expectation": 0.1,
            "metrics": {"mitigated_expectation": 0.5, "raw_expectation": 0.2},
        }
    )
    _assert_expectation(result, 0.5)
    assert result.raw_expectation == result["raw_expectation"] == 0.2


def test_joint_terms_receipt_keeps_weighted_energy_and_the_bridged_expectation():
    result = MitigationResult.from_document(
        {
            "status": "COMPLETED",
            "job_id": "job-joint",
            "engine_version": "0.2.0",
            "metrics": {"mitigated_expectation": -0.1, "std_error": 0.03},
            "joint_terms": [
                {"pauli": "Z0 Z1", "coefficient": 1.0, "raw_expectation": 0.1, "mitigated_expectation": 0.4},
                {"pauli": "X0", "coefficient": 1.0, "raw_expectation": -0.2, "mitigated_expectation": -0.5},
            ],
            "raw_energy": -0.1,
            "mitigated_energy": -0.1,
            "server_calibration_used": False,
        }
    )
    _assert_expectation(result, -0.1)
    assert result.joint_terms == {"Z0 Z1": 0.4, "X0": -0.5}
    assert result.raw_energy == result["raw_energy"] == -0.1
    assert result.mitigated_energy == result["mitigated_energy"] == result["metrics"]["mitigated_energy"] == -0.1
    assert result.calibration_applied is False
    assert result["calibration_applied"] is False
    energy = result.compute_weighted_energy({"Z0 Z1": -0.5, "X0": 0.2}, offset=-1.1)
    assert energy == -0.5 * 0.4 + 0.2 * -0.5 + -1.1
    listed = result.compute_weighted_energy([(-0.5, "Z0 Z1"), (0.2, "X0")], offset=-1.1)
    assert listed == energy
