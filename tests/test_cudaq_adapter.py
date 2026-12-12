"""CUDA-Q adapter tests. The ticket path is a mock transport; no API call is made."""

from __future__ import annotations

import importlib.util
import json

import pytest

from znepro import ZNEProClient, mitigate_cudaq, open_envelope, seal_envelope
from znepro.cudaq_adapter import counts_from_cudaq, prepare_cudaq_qasm, qasm_from_cudaq

_TICKET_KEY = "11" * 32
_GHZ_NO_MEASURE = """
OPENQASM 2.0;
include "qelib1.inc";
qreg q[5];
h q[0];
cx q[0],q[1];
cx q[1],q[2];
cx q[2],q[3];
cx q[3],q[4];
""".strip()


class _SampleResult:
    """Duck-typed stand-in for ``cudaq.SampleResult``."""

    def __init__(self, rows: dict[str, int]) -> None:
        self._rows = dict(rows)

    def items(self):
        return self._rows.items()

    def count(self, bitstring: str) -> int:
        return int(self._rows[bitstring])


def _z_expectations(counts: dict[str, int]) -> list[float]:
    total = sum(counts.values())
    width = len(next(iter(counts)))
    values = []
    for qubit in range(width):
        signed = 0
        for bitstring, shots in counts.items():
            signed += shots * (1 if bitstring[qubit] == "0" else -1)
        values.append(signed / total)
    return values


def test_to_map_global_register_is_q0_left():
    class _GlobalOnly:
        def to_map(self, name="__global__"):
            assert name == "__global__"
            return {"10000": 64}

        def register_names(self):
            return ["__global__"]

    assert counts_from_cudaq(_GlobalOnly()) == {"10000": 64}


def test_sample_result_and_qasm_keep_q0_on_the_left():
    counts = counts_from_cudaq(_SampleResult({"10000": 200, "00000": 56}))
    expectations = _z_expectations(counts)
    assert counts["10000"] == 200
    assert "00001" not in counts
    assert expectations[0] == pytest.approx(-144 / 256)
    assert expectations[1:] == [pytest.approx(1.0)] * 4

    prepared = prepare_cudaq_qasm(_GHZ_NO_MEASURE)
    assert 'include "qelib1.inc";' in prepared
    assert "measure q[0] -> c[0];" in prepared
    assert "measure q[4] -> c[4];" in prepared


def test_mitigate_cudaq_submits_q0_left_counts_without_a_network():
    put_url = "https://example-r2.invalid/in"
    get_url = "https://example-r2.invalid/out"
    seen: list[str] = []

    def transport(method, url, body, headers, timeout_s):  # noqa: ARG001
        if method == "POST" and url.endswith("/api/v1/client/tasks/init"):
            return 200, json.dumps(
                {
                    "task_id": "task-cudaq-1",
                    "upload_presigned_url": put_url,
                    "output_presigned_url": get_url,
                    "encryption_key_hex": _TICKET_KEY,
                }
            ).encode()
        if method == "PUT" and url == put_url:
            uploaded = json.loads(open_envelope(body, _TICKET_KEY))
            seen.append(uploaded)
            assert "00001" not in uploaded["shots"]
            assert "api.znepro.com" not in url
            return 200, b""
        if method == "POST" and url.endswith("/api/v1/client/tasks/commit"):
            return 200, json.dumps({"status": "QUEUED"}).encode()
        if method == "GET" and url == get_url:
            receipt = {
                "status": "COMPLETED",
                "task_id": "task-cudaq-1",
                "mitigated_expectation": 0.5,
            }
            return 200, seal_envelope(json.dumps(receipt).encode(), _TICKET_KEY, nonce=b"0123456789ab")
        raise AssertionError(f"unexpected request {method} {url}")

    client = ZNEProClient(api_key="test-key", transport=transport, timeout_s=5)
    result = client.mitigate_cudaq(
        _GHZ_NO_MEASURE,
        {"10000": 200, "00000": 56},
        observable=["ZZIII", "ZIIII"],
        poll_interval_s=0.01,
    )
    assert result.mitigated_expectation == 0.5
    assert seen[0]["shots"]["10000"] == 200
    assert seen[0]["clique_observables"][0] in {"ZZIII", "Z0 Z1"}
    assert "ZIIII" in seen[0]["clique_observables"] or "Z0" in seen[0]["clique_observables"]
    assert "measure q[0] -> c[0];" in seen[0]["qasm"]
    direct = mitigate_cudaq(
        _GHZ_NO_MEASURE,
        _SampleResult({"10000": 256}),
        observable="ZZIII",
        client=client,
        poll_interval_s=0.01,
    )
    assert direct.mitigated_expectation == 0.5
    assert seen[1]["shots"] == {"10000": 256}
    assert seen[1]["clique_observables"][0] in {"ZZIII", "Z0 Z1"}


def test_kernel_translation_requires_the_optional_extra():
    if importlib.util.find_spec("cudaq") is not None:
        pytest.skip("cudaq is installed")
    with pytest.raises(ImportError, match=r"znepro\[cudaq\]"):
        qasm_from_cudaq(object())


@pytest.mark.skipif(importlib.util.find_spec("cudaq") is None, reason="cudaq is not installed")
def test_live_cudaq_ghz_and_asymmetric_bit_order():
    import cudaq

    @cudaq.kernel
    def one_on_qubit_zero():
        qubits = cudaq.qvector(5)
        x(qubits[0])
        mz(qubits)

    @cudaq.kernel
    def ghz_kernel():
        qubits = cudaq.qvector(5)
        h(qubits[0])
        x.ctrl(qubits[0], qubits[1])
        x.ctrl(qubits[1], qubits[2])
        x.ctrl(qubits[2], qubits[3])
        x.ctrl(qubits[3], qubits[4])
        mz(qubits)

    sampled = cudaq.sample(one_on_qubit_zero, shots_count=64)
    counts = counts_from_cudaq(sampled)
    expectations = _z_expectations(counts)
    assert expectations[0] == pytest.approx(-1.0)
    assert expectations[1:] == [pytest.approx(1.0)] * 4
    assert "10000" in counts

    translated = qasm_from_cudaq(ghz_kernel)
    lowered = translated.lower()
    assert "openqasm 2.0" in lowered
    assert "measure" in lowered
    assert "h " in lowered or "\nh " in lowered or lowered.strip().startswith("h ")
