"""A custom `gate` body ends at its closing brace in prepared payloads."""

import pytest

from znepro import prepare_isa_qasm
from znepro.selene import sanitize_dynamic_qasm

GATE = "gate r(param0,param1) q0 { u(param0,-(pi/2) + param1,(pi/2) - param1) q0; }"


@pytest.mark.parametrize("terminator", ["", ";"])
def test_gate_body_has_no_trailing_semicolon(terminator: str) -> None:
    qasm = (
        'OPENQASM 2.0;\ninclude "qelib1.inc";\n'
        f"{GATE}{terminator}\n"
        "qreg q[2];\ncreg meas[2];\nr(-pi/2,-2.1) q[0];\ncz q[0],q[1];\n"
        "measure q[0] -> meas[0];\nmeasure q[1] -> meas[1];\n"
    )
    for prepared in (sanitize_dynamic_qasm(qasm), prepare_isa_qasm(qasm).qasm):
        assert GATE in prepared.splitlines()
        assert "};" not in prepared
        assert "creg meas[2];" in prepared
        assert "measure q[1] -> meas[1];" in prepared
