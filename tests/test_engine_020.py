"""Engine 0.2.0 receipt energy and wallet balance."""

import json

import pytest

from znepro import MitigationResult, ZNEProClient


def _receipt() -> MitigationResult:
    return MitigationResult.from_document(
        {
            "status": "COMPLETED",
            "raw_energy": 0.2,
            "mitigated_energy": 0.3,
            "joint_terms": [
                {"pauli": "Z0 Z1", "coefficient": 1.0, "raw_expectation": 0.1, "mitigated_expectation": 0.4},
                {"pauli": "X0", "coefficient": 1.0, "raw_expectation": -0.2, "mitigated_expectation": -0.5},
            ],
        }
    )


def test_weighted_energy_uses_caller_coefficients():
    result = _receipt()
    assert result.joint_terms == {"Z0 Z1": 0.4, "X0": -0.5}
    assert result.raw_energy == 0.2
    assert result.mitigated_energy == 0.3
    assert result["status"] == "COMPLETED"
    expected = -0.5 * 0.4 + 0.2 * -0.5 + -1.1
    assert result.compute_weighted_energy({"z0  z1": -0.5, "X0": 0.2}, offset=-1.1) == pytest.approx(expected)
    assert result.compute_weighted_energy([(-0.5, "Z0 Z1"), (0.2, "X0")], offset=-1.1) == pytest.approx(expected)


def test_missing_hamiltonian_term_is_rejected():
    with pytest.raises(ValueError, match="not in joint_terms"):
        _receipt().compute_weighted_energy({"Y0": 1.0})


def test_wallet_reads_ems_balance():
    seen: list[str] = []

    def transport(method, url, body, headers, timeout):
        seen.append(url)
        assert method == "GET"
        lowered = {name.lower(): value for name, value in headers.items()}
        assert lowered["authorization"] == "Bearer test-key"
        assert url == "https://api.znepro.com/v1/direct/wallet"
        payload = {
            "ok": True,
            "ems_balance": 25000,
            "wallet_balance_micro_usd": 10000000,
            "reserved_micro_usd": 0,
            "entries": [],
        }
        return 200, json.dumps(payload).encode()

    wallet = ZNEProClient(api_key="test-key", transport=transport).wallet()
    assert wallet.ems_balance == 25000
    assert wallet.wallet_balance_micro_usd == 10000000
    assert seen == ["https://api.znepro.com/v1/direct/wallet"]
