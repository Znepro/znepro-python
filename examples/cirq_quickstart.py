"""Cirq sample, then one ZNEPro ticket.

``sorted(circuit.all_qubits())`` is the OpenQASM order and the histogram
order. ``observable="ZZIII"`` uses that same index. Install the extra with
``pip install "znepro[cirq]"``. This file samples locally. It opens a ticket
only when ``ZNEPRO_API_KEY`` is already set.
"""

from __future__ import annotations

import os

import cirq

from znepro import mitigate_cirq


def ghz_circuit() -> tuple[cirq.Circuit, tuple[cirq.Qid, ...]]:
    qubits = cirq.LineQubit.range(5)
    circuit = cirq.Circuit(
        cirq.H(qubits[0]),
        cirq.CNOT(qubits[0], qubits[1]),
        cirq.CNOT(qubits[1], qubits[2]),
        cirq.CNOT(qubits[2], qubits[3]),
        cirq.CNOT(qubits[3], qubits[4]),
        cirq.measure(*qubits, key="m"),
    )
    return circuit, tuple(qubits)


def main() -> None:
    circuit, _qubits = ghz_circuit()
    sampled = cirq.Simulator().run(circuit, repetitions=4000)
    print(sampled.histogram(key="m"))
    key = os.environ.get("ZNEPRO_API_KEY", "").strip()
    if not key:
        print("ZNEPRO_API_KEY is unset; no ticket was opened")
        return
    result = mitigate_cirq(circuit, sampled, observable="ZZIII", api_key=key)
    print(result.mitigated_expectation)


if __name__ == "__main__":
    main()
