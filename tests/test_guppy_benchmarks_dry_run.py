"""Pure SDK checks for the Guppy/Selene helpers. No benchmark scripts and no network."""

from __future__ import annotations

from znepro import estimate_ems, sanitize_dynamic_qasm
from znepro.qec import filter_steane_logical_counts, z_syndrome


def test_active_width_quote_ignores_observable_count() -> None:
    assert estimate_ems(8192, 2) == 200
    assert estimate_ems(8192, active_qubits=2, n_observables=10) == 200
    assert estimate_ems(2000, 28) == 2000


def test_sanitize_dynamic_qasm_keeps_the_gate_body() -> None:
    cleaned = sanitize_dynamic_qasm(
        "if(m[0]==1) cx q[0],q[1];\nif (c == 1) rz(0.5) q[0];\nreset q[0];\nrz(0.45*pi) q[1];\n"
    )
    assert "if" not in cleaned
    assert "reset" not in cleaned
    assert "cx q[0],q[1];" in cleaned
    assert "rz(0.5) q[0];" in cleaned
    assert "rz(0.45*pi) q[1];" in cleaned


def test_steane_syndrome_discards_a_flipped_data_bit() -> None:
    assert z_syndrome("0000000") == "000"
    summary = filter_steane_logical_counts({"0000000": 4, "1000000": 2})
    assert summary.accepted_shots == 4
    assert summary.discarded_shots == 2
    assert summary.filtered_logical_expectation == 1.0
