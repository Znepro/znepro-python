"""QA-8, QA-9, QA-13, and passthrough receipt fields for package 1.4.4."""

from __future__ import annotations

import json

import pytest

from znepro import (
    MitigationResult,
    ZNEProClient,
    ZNEProTaskFailed,
    estimate_ems,
    mitigate_cudaq,
    open_envelope,
    prepare_isa_qasm,
    qasm_gates,
    seal_envelope,
)
from znepro.cudaq_adapter import prepare_cudaq_qasm

_TICKET_KEY = "11" * 32

_CUDAQ_BROADCAST = """
OPENQASM 2.0;
include "qelib1.inc";
qreg var0[3];
creg var3[3];
x var0[0];
ry(0.7) var0[1];
measure var0 -> var3;
""".strip()

_IQM_SINGLE = """
OPENQASM 2.0;
include "qelib1.inc";
qreg q[1];
gate r(param0,param1) q0 { u(param0,-(pi/2) + param1,(pi/2) - param1) q0; }
r(0.2, 0.4) q[0];
""".strip()

_IQM_MULTI = """
OPENQASM 2.0;
include "qelib1.inc";
qreg q[1];
gate r(param0,param1) q0 {
  u(param0,-(pi/2) + param1,(pi/2) - param1) q0;
}
r(0.2, 0.4) q[0];
""".strip()


def _ticket_transport(seen: list[dict]):
    put_url = "https://example-r2.invalid/in"
    get_url = "https://example-r2.invalid/out"

    def transport(method, url, body, headers, timeout_s):  # noqa: ARG001
        if method == "POST" and url.endswith("/api/v1/client/tasks/init"):
            return 200, json.dumps(
                {
                    "task_id": "task-qa",
                    "upload_presigned_url": put_url,
                    "output_presigned_url": get_url,
                    "encryption_key_hex": _TICKET_KEY,
                }
            ).encode()
        if method == "PUT" and url == put_url:
            seen.append(json.loads(open_envelope(body, _TICKET_KEY)))
            return 200, b""
        if method == "POST" and url.endswith("/api/v1/client/tasks/commit"):
            return 200, json.dumps({"status": "QUEUED"}).encode()
        if method == "GET" and url == get_url:
            receipt = {
                "status": "COMPLETED",
                "task_id": "task-qa",
                "mitigated_expectation": 0.25,
                "metrics": {
                    "mitigated_expectation": 0.25,
                    "gain_cap_reason": "guard",
                    "mitigation_applied": False,
                    "billing_mode": "passthrough_guard",
                    "solver_trace_id": "keep-me",
                },
            }
            return 200, seal_envelope(json.dumps(receipt).encode(), _TICKET_KEY, nonce=b"0123456789ab")
        raise AssertionError(f"unexpected request {method} {url}")

    return transport


def test_whole_register_measure_keeps_ungated_wires_and_rejects_mismatches():
    prepared = prepare_cudaq_qasm(_CUDAQ_BROADCAST)
    assert "measure var0[0] -> var3[0];" in prepared
    assert "measure var0[2] -> var3[2];" in prepared
    assert "measure var0 -> var3;" not in prepared
    isa = prepare_isa_qasm(prepared, "Z2", layout=[0, 1, 2])
    assert isa.physical_qubits == [0, 1, 2]
    assert isa.observable == "Z2"
    assert estimate_ems(4000, qasm=prepared) == estimate_ems(4000, active_qubits=3)

    conditional = prepare_isa_qasm(
        "OPENQASM 2.0;\nqreg q[3];\ncreg c[3];\nx q[0];\nif(c==1) measure q -> c;\n",
        "Z2",
        layout=[0, 1, 2],
    )
    assert conditional.physical_qubits == [0, 1, 2]
    assert "measure q[2] -> c[2];" in conditional.qasm
    assert "if(" not in conditional.qasm.lower()

    with pytest.raises(ValueError, match="widths differ"):
        prepare_isa_qasm("OPENQASM 2.0;\nqreg q[3];\ncreg c[2];\nmeasure q -> c;\n")
    with pytest.raises(ValueError, match="not declared"):
        prepare_isa_qasm("OPENQASM 2.0;\nqreg q[3];\nmeasure q -> bits;\n")


def test_mitigate_cudaq_accepts_three_bit_counts_and_qubit_two():
    seen: list[dict] = []
    client = ZNEProClient(api_key="test-key", transport=_ticket_transport(seen), timeout_s=5)
    result = mitigate_cudaq(
        _CUDAQ_BROADCAST,
        {"100": 12, "000": 4},
        observable="Z2",
        layout=[0, 1, 2],
        client=client,
        poll_interval_s=0.01,
    )
    assert result.mitigated_expectation == 0.25
    assert seen[0]["shots"]["100"] == 12
    assert "measure var0[2] -> var3[2];" in seen[0]["qasm"]
    assert seen[0]["clique_observables"][0] == "Z2"


def test_iqm_gate_block_stays_intact_and_undefined_gates_fail_locally():
    for source in (_IQM_SINGLE, _IQM_MULTI):
        gates = qasm_gates(source)
        assert [(name, qubits, len(params)) for name, qubits, params in gates] == [("r", [0], 2)]
        prepared = prepare_isa_qasm(source)
        assert "q0" in prepared.qasm
        assert "q0[" not in prepared.qasm
        assert prepared.physical_qubits == [0]
    prx = qasm_gates('OPENQASM 2.0;\ninclude "qelib1.inc";\nqreg q[1];\nprx(0.3, -0.4) q[0];\n')
    assert prx[0][0] == "prx"
    assert prx[0][1] == [0]
    assert len(prx[0][2]) == 2
    prepare_isa_qasm('OPENQASM 2.0;\ninclude "qelib1.inc";\nqreg q[1];\nprx(0.3, -0.4) q[0];\n')
    with pytest.raises(ValueError, match="undefined gate 'notagate'"):
        prepare_isa_qasm("OPENQASM 2.0;\nqreg q[1];\nnotagate q[0];\n")
    with pytest.raises(ValueError, match="2 angles and 1 qubit"):
        prepare_isa_qasm("OPENQASM 2.0;\nqreg q[1];\nr(0.2) q[0];\n")
    cycle = """
OPENQASM 2.0;
qreg q[1];
gate echo q0 { ghost q0; }
gate ghost q0 { echo q0; }
echo q[0];
"""
    with pytest.raises(ValueError, match="defined in terms of itself"):
        prepare_isa_qasm(cycle)


def test_task_failed_keeps_the_full_raw_error():
    sentence = "QASM parse failed at the phased-RX call. " + ("detail " * 80)
    document = {
        "kind": "TASK_FAILED",
        "task_id": "task-parse",
        "code": "QASM_PARSE_ERROR",
        "raw_error": sentence,
        "error_message": "short",
    }
    put_url = "https://example-r2.invalid/in"
    get_url = "https://example-r2.invalid/out"

    def transport(method, url, body, headers, timeout_s):  # noqa: ARG001
        if method == "POST" and url.endswith("/api/v1/client/tasks/init"):
            return 200, json.dumps(
                {
                    "task_id": "task-parse",
                    "upload_presigned_url": put_url,
                    "output_presigned_url": get_url,
                    "encryption_key_hex": _TICKET_KEY,
                }
            ).encode()
        if method == "PUT":
            return 200, b""
        if method == "POST" and url.endswith("/api/v1/client/tasks/commit"):
            return 200, json.dumps({"status": "QUEUED"}).encode()
        if method == "GET" and url == get_url:
            return 200, seal_envelope(json.dumps(document).encode(), _TICKET_KEY, nonce=b"0123456789ab")
        raise AssertionError(method + " " + url)

    client = ZNEProClient(api_key="test-key", transport=transport, timeout_s=5)
    with pytest.raises(ZNEProTaskFailed) as caught:
        client.submit_job(
            "OPENQASM 2.0;\nqreg q[1];\nh q[0];\n",
            {"0": 4, "1": 4},
            observable="Z",
            poll_interval_s=0.01,
            timeout_s=2,
        )
    exc = caught.value
    assert isinstance(exc, RuntimeError)
    assert exc.task_id == "task-parse"
    assert exc.code == "QASM_PARSE_ERROR"
    assert exc.full_message == sentence
    assert sentence in str(exc)
    assert "short" not in str(exc)

    message_only = {
        "status": "FAILED",
        "task_id": "task-msg",
        "error_message": "service rejected the histogram because the register width did not match",
    }

    def message_transport(method, url, body, headers, timeout_s):  # noqa: ARG001
        if method == "POST" and url.endswith("/api/v1/client/tasks/init"):
            return 200, json.dumps(
                {
                    "task_id": "task-msg",
                    "upload_presigned_url": put_url,
                    "output_presigned_url": get_url,
                    "encryption_key_hex": _TICKET_KEY,
                }
            ).encode()
        if method == "PUT":
            return 200, b""
        if method == "POST" and url.endswith("/api/v1/client/tasks/commit"):
            return 200, json.dumps({"status": "QUEUED"}).encode()
        if method == "GET" and url == get_url:
            return 200, seal_envelope(json.dumps(message_only).encode(), _TICKET_KEY, nonce=b"0123456789ab")
        raise AssertionError(method + " " + url)

    message_client = ZNEProClient(api_key="test-key", transport=message_transport, timeout_s=5)
    with pytest.raises(ZNEProTaskFailed) as message_caught:
        message_client.submit_job(
            "OPENQASM 2.0;\nqreg q[1];\nh q[0];\n",
            {"0": 4, "1": 4},
            observable="Z",
            poll_interval_s=0.01,
            timeout_s=2,
        )
    message_exc = message_caught.value
    assert isinstance(message_exc, RuntimeError)
    assert message_exc.task_id == "task-msg"
    assert message_exc.code == "FAILED"
    assert message_exc.full_message == message_only["error_message"]
    assert message_only["error_message"] in str(message_exc)


def test_receipt_keeps_passthrough_guard_fields():
    seen: list[dict] = []
    client = ZNEProClient(api_key="test-key", transport=_ticket_transport(seen), timeout_s=5)
    result = client.submit_job(
        "OPENQASM 2.0;\nqreg q[1];\nh q[0];\n",
        {"0": 3, "1": 1},
        observable="Z",
        poll_interval_s=0.01,
    )
    assert isinstance(result, MitigationResult)
    assert result.metrics["gain_cap_reason"] == "guard"
    assert result.metrics["mitigation_applied"] is False
    assert result.metrics["billing_mode"] == "passthrough_guard"
    assert result.metrics["solver_trace_id"] == "keep-me"
    exported = result.to_dict()
    assert exported["metrics"]["mitigation_applied"] is False
    assert exported["billing_mode"] == "passthrough_guard"
    assert exported["gain_cap_reason"] == "guard"
