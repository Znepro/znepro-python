"""Quantinuum Selene histogram flow and the Engine 0.2.0 validation summary.

Builds a 4-qubit Ising fragment in OpenQASM, reads a duck-typed shot record,
post-selects a Steane ``[[7,1,3]]`` pair, and quotes the public per-ticket EMS.
Set ``ZNEPRO_API_KEY`` and pass a real Selene histogram to ``mitigate_selene_run``
when a Production ticket is required. This file does not open one.
"""

from __future__ import annotations

from znepro import estimate_ems, extract_counts_from_selene, sanitize_dynamic_qasm
from znepro.qec import filter_steane_tfim_counts

TFIM_QASM = """
OPENQASM 2.0;
include "qelib1.inc";
qreg q[4];
creg c[4];
h q[0];
cx q[0],q[1];
cx q[1],q[2];
cx q[2],q[3];
rz(0.45*pi) q[1];
measure q[0] -> c[0];
measure q[1] -> c[1];
measure q[2] -> c[2];
measure q[3] -> c[3];
""".strip()

DYNAMIC_QASM = """
OPENQASM 2.0;
include "qelib1.inc";
qreg q[2];
creg c[2];
creg m[1];
h q[0];
cx q[0],q[1];
measure q[0] -> m[0];
reset q[0];
if(m[0]==1) x q[0];
measure q[0] -> c[0];
measure q[1] -> c[1];
""".strip()


class _Shot:
    def __init__(self, entries):
        self.entries = entries


class _Result:
    def __init__(self, shots):
        self.results = shots


def main() -> None:
    cleaned = sanitize_dynamic_qasm(DYNAMIC_QASM)
    print("dynamic gate body kept:", "x q[0];" in cleaned and "if" not in cleaned and "reset" not in cleaned)
    print("ising fragment still has rz(0.45*pi):", "rz(0.45*pi)" in sanitize_dynamic_qasm(TFIM_QASM))

    shots = [_Shot([("c", [0, 0, 0, 0])]) for _ in range(2000)]
    counts = extract_counts_from_selene(_Result(shots), "c", "q0_left")
    print("histogram", counts, "ems", estimate_ems(sum(counts.values()), active_qubits=4))
    print("two active qubits, 8192 shots", estimate_ems(8192, 2))

    logical = filter_steane_tfim_counts({"0" * 14: 8, "1" + "0" * 13: 2})
    print(
        "steane kept",
        logical.accepted_shots,
        "discarded",
        logical.discarded_shots,
        "filtered_z1",
        logical.filtered_z1,
    )

    print(
        "Engine 0.2.0 validation, 142498 EMS reconciled. "
        "One-scale mean absolute error 0.102; three-scale linear folding 0.144; "
        "three-scale exponential folding 0.607; raw 0.198. "
        "Three-scale HQC was 8.45 times the one-scale ticket. "
        "Depth 8 ideal 0.594040, raw 0.320500, linear intercept 0.362896, "
        "one-scale result 0.607203. "
        "Steane depth 5 post-selected 0.278478 moved to 0.398851 "
        "(ideal 0.491347, 56.55%). "
        "H2 energy error moved from 38.56 mHa to 27.50 mHa."
    )


if __name__ == "__main__":
    main()
