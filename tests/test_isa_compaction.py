"""Idle wires inside a transpiled IBM register compact to the active set."""

import json

import pytest

from znepro import ZNEProClient, prepare_isa_qasm, qasm_gates

WIRES = [3, 14, 15, 29, 30, 48, 49, 71, 90, 112]


def _program(wide: bool) -> str:
    header = "OPENQASM 2.0;\nqreg q[156];\ncreg c[10];\n" if wide else "OPENQASM 2.0;\nqreg q[10];\ncreg c[10];\n"
    if wide:
        body = "rz(0.5) q[3];\nsx q[14];\nx q[15];\ncz q[3], q[14];\necr q[14], q[15];\nid q[112];\n"
        body += "delay(20) q[0];\nbarrier q[1], q[2];\n"
        measures = "".join(f"measure q[{wire}] -> c[{slot}];\n" for slot, wire in enumerate(WIRES))
    else:
        body = "rz(0.5) q[0];\nsx q[1];\nx q[2];\ncz q[0], q[1];\necr q[1], q[2];\nid q[9];\n"
        measures = "".join(f"measure q[{slot}] -> c[{slot}];\n" for slot in range(len(WIRES)))
    return header + body + measures


def _expectation(counts: dict[str, int], indexed: str) -> float:
    sites = [(token[0], int(token[1:])) for token in indexed.split()]
    total = sum(counts.values())
    signed = 0
    for bitstring, count in counts.items():
        sign = 1
        for _letter, qubit in sites:
            if bitstring[qubit] == "1":
                sign = -sign
        signed += sign * count
    return signed / total


def test_heron_register_compacts_like_a_10_qubit_circuit():
    prepared = prepare_isa_qasm(_program(True), observable="Z3 Z14")
    dense = prepare_isa_qasm(_program(False), observable="Z0 Z1")
    assert prepared.physical_qubits == WIRES
    assert "qreg q[10];" in prepared.qasm
    assert "q[112]" not in prepared.qasm
    assert "delay" not in prepared.qasm
    assert "barrier" not in prepared.qasm
    assert "measure q[9] -> c[9];" in prepared.qasm
    assert qasm_gates(prepared.qasm) == qasm_gates(dense.qasm)
    assert prepared.observable == "Z0 Z1"
    assert prepared.observable == dense.observable
    counts = {"0000000000": 70, "1100000000": 30}
    assert _expectation(counts, prepared.observable) == _expectation(counts, dense.observable)

    payload = json.loads(
        ZNEProClient.build_job_json(
            _program(True),
            counts,
            shots=100,
            observable="Z3 Z14",
        )
    )
    assert "qreg q[10];" in payload["qasm"]
    assert "qreg q[156];" not in payload["qasm"]
    assert payload["clique_observables"] == ["Z0 Z1"]
    assert payload["physical_qubit_map"] == WIRES


def test_last_heron_wire_compacts_to_the_final_active_index():
    wires = [3, 14, 15, 29, 30, 48, 49, 71, 90, 155]
    body = "rz(0.5) q[3];\necr q[14], q[15];\nid q[155];\n"
    measures = "".join(f"measure q[{wire}] -> c[{slot}];\n" for slot, wire in enumerate(wires))
    wide = "OPENQASM 2.0;\nqreg q[156];\ncreg c[10];\n" + body + measures
    prepared = prepare_isa_qasm(wide, observable="Z3 Z155")
    assert prepared.physical_qubits == wires
    assert "qreg q[10];" in prepared.qasm
    assert "q[155]" not in prepared.qasm
    assert prepared.observable == "Z0 Z9"

    falcon = "OPENQASM 2.0;\nqreg q[27];\ncreg c[5];\n"
    falcon += "".join(f"sx q[{wire}];\nmeasure q[{wire}] -> c[{slot}];\n" for slot, wire in enumerate([1, 4, 9, 16, 26]))
    small = prepare_isa_qasm(falcon, observable="Z26")
    assert small.physical_qubits == [1, 4, 9, 16, 26]
    assert "qreg q[5];" in small.qasm
    assert small.observable == "Z4"


@pytest.mark.parametrize("declared", [108, 127, 156, 256])
def test_wide_device_registers_keep_ecr_and_classical_bits(declared: int):
    wires = [1, declared // 2, declared - 1]
    body = f"sx q[{wires[0]}];\nrz(0.5) q[{wires[1]}];\necr q[{wires[0]}], q[{wires[1]}];\n"
    body += f"cz q[{wires[1]}], q[{wires[2]}];\nid q[{wires[2]}];\n"
    measures = "".join(f"measure q[{wire}] -> c[{slot}];\n" for slot, wire in enumerate(reversed(wires)))
    wide = f"OPENQASM 2.0;\nqreg q[{declared}];\ncreg c[3];\n" + body + measures
    prepared = prepare_isa_qasm(wide, observable=f"Z{wires[0]} X{wires[2]}")
    assert prepared.physical_qubits == wires
    assert f"qreg q[{declared}];" not in prepared.qasm
    assert "qreg q[3];" in prepared.qasm
    assert "ecr q[0], q[1];" in prepared.qasm
    assert "measure q[2] -> c[0];" in prepared.qasm
    assert prepared.observable == "Z0 X2"


def test_logical_and_device_observables_land_on_the_same_wires():
    logical = prepare_isa_qasm(_program(True), observable="Z0 Z1", layout=WIRES)
    device = prepare_isa_qasm(_program(True), observable="Z3 Z14")
    assert logical.observable == device.observable == "Z0 Z1"
    with pytest.raises(ValueError, match="idle"):
        prepare_isa_qasm(_program(True), observable="Z0")


def test_sparse_pauli_layout_matches_apply_layout_string():
    qiskit = pytest.importorskip("qiskit")
    from qiskit.quantum_info import SparsePauliOp

    logical_op = SparsePauliOp.from_sparse_list([("ZZ", [0, 1], 1.0)], num_qubits=len(WIRES))
    device_op = SparsePauliOp.from_sparse_list([("ZZ", [WIRES[0], WIRES[1]], 1.0)], num_qubits=156)
    from_layout = prepare_isa_qasm(_program(True), observable=logical_op, layout=WIRES)
    from_device = prepare_isa_qasm(_program(True), observable=device_op)
    assert from_layout.observable == from_device.observable == "Z0 Z1"
    assert qiskit.__version__
