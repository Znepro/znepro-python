"""Logical layouts are applied before ISA compaction, including permutations of 0..k-1."""

from __future__ import annotations

import json

import pytest

from znepro import ZNEProClient, open_envelope, prepare_isa_qasm, seal_envelope

_TICKET_KEY = "22" * 32


def _dense(width: int) -> str:
    lines = [
        "OPENQASM 2.0;",
        f"qreg q[{width}];",
        f"creg c[{width}];",
        "h q[0];",
    ]
    lines.extend(f"measure q[{qubit}] -> c[{qubit}];" for qubit in range(width))
    return "\n".join(lines) + "\n"


def _capture_submit(qasm: str, observable: str, layout: list[int]) -> dict:
    """Run submit_job against a fake ticket API and return the sealed payload."""
    put_url = "https://example-r2.cloudflarestorage.com/bucket/in?X-Amz-Signature=putsig"
    get_url = "https://example-r2.cloudflarestorage.com/bucket/out?X-Amz-Signature=getsig"
    uploaded: list[dict] = []

    def transport(method, url, body, headers, timeout_s):  # noqa: ARG001
        if method == "POST" and url.endswith("/api/v1/client/tasks/init"):
            return 200, json.dumps(
                {
                    "task_id": "task-layout",
                    "upload_presigned_url": put_url,
                    "output_presigned_url": get_url,
                    "encryption_key_hex": _TICKET_KEY,
                }
            ).encode()
        if method == "PUT" and url == put_url:
            uploaded.append(json.loads(open_envelope(body, _TICKET_KEY)))
            return 200, b""
        if method == "POST" and url.endswith("/api/v1/client/tasks/commit"):
            return 200, json.dumps({"status": "QUEUED"}).encode()
        if method == "GET" and url == get_url:
            receipt = {"status": "COMPLETED", "mitigated_expectation": 0.0, "engine_version": "0.2.0"}
            return 200, seal_envelope(json.dumps(receipt).encode(), _TICKET_KEY, nonce=b"0123456789ab")
        raise AssertionError(f"unexpected request {method} {url}")

    width = qasm.split("qreg q[", 1)[1].split("]", 1)[0]
    counts = {"0" * int(width): 1}
    client = ZNEProClient(api_key="test", transport=transport, timeout_s=5)
    client.submit_job(
        qasm,
        counts,
        observable=observable,
        layout=layout,
        shots=1,
        timeout_s=2,
        poll_interval_s=0.01,
    )
    assert len(uploaded) == 1
    return uploaded[0]


def test_swap_layout_on_a_dense_register_moves_z0_to_z1():
    prepared = prepare_isa_qasm(_dense(2), observable="Z0", layout=[1, 0])
    assert prepared.physical_qubits == [0, 1]
    assert prepared.observable == "Z1"
    payload = json.loads(
        ZNEProClient.build_job_json(_dense(2), {"00": 1}, observable="Z0", layout=[1, 0], shots=1)
    )
    assert payload["clique_observables"] == ["Z1"]
    uploaded = _capture_submit(_dense(2), "Z0", [1, 0])
    assert uploaded["clique_observables"] == ["Z1"]


def test_swap_layout_rewrites_multi_term_and_dense_paulis():
    paired = prepare_isa_qasm(_dense(2), observable="X0 Z1", layout=[1, 0])
    assert paired.observable == "X1 Z0"
    listed = prepare_isa_qasm(_dense(2), observables=["Z0", "Z1"], layout=[1, 0])
    assert listed.observables == ("Z1", "Z0")
    dense = prepare_isa_qasm(_dense(2), observables=["ZZ", "ZI", "IZ"], layout=[1, 0])
    assert dense.observables == ("Z1 Z0", "Z1", "Z0")


def test_qft5_permutation_on_a_dense_register():
    layout = [3, 1, 4, 0, 2]
    zero = prepare_isa_qasm(_dense(5), observable="Z0", layout=layout)
    three = prepare_isa_qasm(_dense(5), observable="Z3", layout=layout)
    assert zero.physical_qubits == [0, 1, 2, 3, 4]
    assert zero.observable == "Z3"
    assert three.observable == "Z0"


def test_permuted_layout_is_compacted_after_the_logical_map():
    qasm = "\n".join(
        [
            "OPENQASM 2.0;",
            "qreg q[6];",
            "creg c[2];",
            "h q[2];",
            "cx q[2], q[5];",
            "measure q[2] -> c[0];",
            "measure q[5] -> c[1];",
        ]
    )
    prepared = prepare_isa_qasm(qasm, observable="Z0", layout=[5, 2])
    assert prepared.physical_qubits == [2, 5]
    assert prepared.observable == "Z1"
    other = prepare_isa_qasm(qasm, observable="Z1", layout=[5, 2])
    assert other.observable == "Z0"


def test_invalid_layouts_fail_before_a_job_is_built():
    with pytest.raises(ValueError, match="duplicate"):
        prepare_isa_qasm(_dense(2), observable="Z0", layout=[0, 0])
    with pytest.raises(ValueError, match="outside the layout"):
        prepare_isa_qasm(_dense(2), observable="Z2", layout=[1, 0])
    with pytest.raises(ValueError, match="circuit register"):
        prepare_isa_qasm(_dense(2), observable="Z0", layout=[2, 0])
    with pytest.raises(ValueError, match="does not match layout length"):
        prepare_isa_qasm(_dense(2), observable="ZZZ", layout=[1, 0])
    with pytest.raises(ValueError, match="does not match layout length"):
        prepare_isa_qasm(_dense(2), observables=["ZZ", "ZI", "IZZ"], layout=[1, 0])
    with pytest.raises(ValueError, match="empty"):
        prepare_isa_qasm(_dense(2), observable="Z0", layout=[])
    with pytest.raises(ValueError, match="negative"):
        prepare_isa_qasm(_dense(2), observable="Z0", layout=[-1, 0])
    with pytest.raises(ValueError, match="not an integer"):
        prepare_isa_qasm(_dense(2), observable="Z0", layout=[1.5, 0])
