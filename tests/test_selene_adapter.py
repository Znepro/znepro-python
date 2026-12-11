"""Selene histogram adapter, dynamic OpenQASM cleanup, and ticket EMS."""

from __future__ import annotations

import pytest

from znepro import estimate_ems, extract_counts_from_selene, mitigate_selene_run, sanitize_dynamic_qasm
from znepro.qec import filter_steane_logical_counts, filter_steane_tfim_counts, z_syndrome


class _Shot:
    def __init__(self, entries):
        self.entries = entries


class _Result:
    def __init__(self, shots):
        self.results = shots


def test_sanitize_dynamic_qasm_keeps_gates_and_angles() -> None:
    source = "\n".join(
        [
            "OPENQASM 2.0;",
            'include "qelib1.inc";',
            "qreg q[2];",
            "creg c[2];",
            "creg m[1];",
            "if(m[0]==1) cx q[0],q[1];",
            "if (c == 1) rz(0.5) q[0];",
            "reset q[0];",
            "rz(0.45*pi) q[1];",
            "measure q[0] -> c[0];",
        ]
    )
    cleaned = sanitize_dynamic_qasm(source)
    assert "if" not in cleaned
    assert "reset" not in cleaned
    assert "cx q[0],q[1];" in cleaned
    assert "rz(0.5) q[0];" in cleaned
    assert "rz(0.45*pi) q[1];" in cleaned
    assert "qreg q[2];" in cleaned
    assert "creg m[1];" in cleaned
    assert "measure q[0] -> c[0];" in cleaned
    assert sanitize_dynamic_qasm(cleaned) == cleaned


def test_extract_counts_bit_orders() -> None:
    result = _Result([_Shot([("c", [1, 0])]), _Shot([("c", [1, 0])])])
    assert extract_counts_from_selene(result, "c", "q0_left") == {"10": 2}
    assert extract_counts_from_selene(result, "c", "msb") == {"01": 2}
    assert extract_counts_from_selene(result, "c", "qiskit") == {"01": 2}


def test_estimate_ems_matches_the_ten_observable_ticket() -> None:
    assert estimate_ems(8000, 10) == 8100
    assert estimate_ems(8000, 1) == 8100
    assert estimate_ems(8000, 10, n_tickets=5) == 40500
    assert estimate_ems(1500, 1) == 2100
    with pytest.raises(ValueError):
        estimate_ems(0, 1)
    with pytest.raises(ValueError):
        estimate_ems(8000, 0)


def test_dry_run_sanitizes_without_a_client() -> None:
    shots = [_Shot([("c", [0, 0])]) for _ in range(2000)]
    qasm = "OPENQASM 2.0;\nqreg q[2];\nif(m[0]==1) x q[0];\nreset q[1];\n"
    ticket = mitigate_selene_run(shots_result(shots), qasm, "Z0", dry_run=True)
    assert ticket.dry_run is True
    assert ticket.result is None
    assert ticket.shots == 2000
    assert ticket.estimate_ems == 2100
    assert "if" not in ticket.qasm
    assert "reset" not in ticket.qasm
    assert "x q[0];" in ticket.qasm


def shots_result(shots):
    return _Result(shots)


def test_steane_postselect_discards_a_nonzero_syndrome() -> None:
    assert z_syndrome("0000000") == "000"
    summary = filter_steane_logical_counts({"0000000": 3, "1000000": 1})
    assert summary.accepted_shots == 3
    assert summary.discarded_shots == 1
    pair = filter_steane_tfim_counts({"0" * 14: 4, "1" + "0" * 13: 1})
    assert pair.accepted_shots == 4
    assert pair.discarded_shots == 1
    assert pair.filtered_z1 == 1.0
