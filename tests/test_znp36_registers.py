"""Named and split OpenQASM registers stay on one flat wire index."""

from __future__ import annotations

import json

from znepro import canonical_job_bytes, qasm_gates


NODE = """\
OPENQASM 2.0;
qreg node[8];
creg ro[8];
h node[0];
cx node[1], node[5];
rz(0.5) node[3];
measure node[0] -> ro[0];
measure node[3] -> ro[3];
"""

SPLIT = """\
OPENQASM 2.0;
qreg a[4];
qreg b[4];
creg ca[4];
creg cb[4];
h a[0];
cx a[3], b[0];
measure a[0] -> ca[0];
measure b[0] -> cb[0];
"""


def test_node_and_split_registers_keep_every_gate() -> None:
    node = qasm_gates(NODE)
    assert [gate[0] for gate in node] == ["h", "cx", "rz"]
    assert node[0][1] == [0]
    assert node[1][1] == [1, 5]
    assert node[2][1] == [3]
    assert abs(node[2][2][0] - 0.5) < 1e-12

    split = qasm_gates(SPLIT)
    assert split[0][1] == [0]
    assert split[1][1] == [3, 4]

    payload = canonical_job_bytes(
        json.dumps({"qasm": SPLIT, "shots": {"00000000": 4}, "backend_name": "superconducting"})
    )
    uploaded = json.loads(payload)
    assert "cx a[3], b[0];" in uploaded["qasm"]
    assert "h a[0];" in uploaded["qasm"]
    assert uploaded["shots"]["00000000"] == 4
