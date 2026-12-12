"""Cirq adapter tests. Ticket calls use a mock transport. Cirq itself is optional."""

from __future__ import annotations

import importlib.util
import json

import pytest

from znepro import ZNEProClient, extract_from_cirq, normalize_counts_bit_order, open_envelope, seal_envelope
from znepro.cirq_adapter import counts_from_cirq, mitigate_cirq, qasm_from_cirq

_TICKET_KEY = "11" * 32


class _Q:
    def __init__(self, *coord: int) -> None:
        self.coord = coord

    def __lt__(self, other: object) -> bool:
        return self.coord < getattr(other, "coord", ())

    def __repr__(self) -> str:
        if len(self.coord) == 1:
            return str(self.coord[0])
        return f"({self.coord[0]}, {self.coord[1]})"


class _Op:
    def __init__(self, gate: object, qubits: tuple[_Q, ...]) -> None:
        self.gate = gate
        self.qubits = tuple(qubits)


class _Measure:
    def __init__(self, key: str) -> None:
        self.key = key


class _X:
    pass


class HPowGate:
    def __init__(self, exponent: float) -> None:
        self.exponent = exponent


class CZPowGate:
    def __init__(self, exponent: float) -> None:
        self.exponent = exponent


class ISwapPowGate:
    def __init__(self, exponent: float = 1.0) -> None:
        self.exponent = exponent


class _Opaque:
    pass


class _Circuit:
    def __init__(self, qubits: tuple[_Q, ...], operations: list[_Op]) -> None:
        self._qubits = tuple(qubits)
        self._operations = list(operations)

    def all_qubits(self) -> tuple[_Q, ...]:
        return self._qubits

    def all_operations(self) -> list[_Op]:
        return list(self._operations)


class _Result:
    def __init__(self, measurements: dict[str, list[list[int]]]) -> None:
        self.measurements = measurements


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


def _line(n: int = 5) -> tuple[_Q, ...]:
    return tuple(_Q(index) for index in range(n))


def _ticket_transport(seen: list[dict], hardware_backend: str = "superconducting"):
    put_url = "https://example-r2.invalid/cirq-in"
    get_url = "https://example-r2.invalid/cirq-out"

    def transport(method, url, body, headers, timeout_s):  # noqa: ARG001
        if method == "POST" and url.endswith("/api/v1/client/tasks/init"):
            sent = json.loads(body)
            assert sent["hardware_backend"] == hardware_backend
            assert "api.znepro.com" not in url or url.startswith("https://api.znepro.com/")
            return 200, json.dumps(
                {
                    "task_id": "task-cirq-1",
                    "upload_presigned_url": put_url,
                    "output_presigned_url": get_url,
                    "encryption_key_hex": _TICKET_KEY,
                }
            ).encode()
        if method == "PUT" and url == put_url:
            uploaded = json.loads(open_envelope(body, _TICKET_KEY))
            seen.append(uploaded)
            return 200, b""
        if method == "POST" and url.endswith("/api/v1/client/tasks/commit"):
            return 200, json.dumps({"status": "QUEUED"}).encode()
        if method == "GET" and url == get_url:
            receipt = {"status": "COMPLETED", "task_id": "task-cirq-1", "mitigated_expectation": 0.5}
            return 200, seal_envelope(json.dumps(receipt).encode(), _TICKET_KEY, nonce=b"0123456789ab")
        raise AssertionError(f"unexpected request {method} {url}")

    return transport


def test_line_qubit_one_key_and_split_keys_stay_q0_left():
    qubits = _line()
    excited = [[1, 0, 0, 0, 0], [1, 0, 0, 0, 0]]
    single = _Circuit(qubits, [_Op(_X(), (qubits[0],)), _Op(_Measure("m"), qubits)])
    split_ops = [_Op(_X(), (qubits[0],))]
    split_ops.extend(_Op(_Measure(f"m{index}"), (qubits[index],)) for index in range(5))
    split = _Circuit(qubits, split_ops)
    single_counts = counts_from_cirq(single, _Result({"m": excited}))
    split_counts = counts_from_cirq(
        split,
        _Result({f"m{index}": [[1 if index == 0 else 0], [1 if index == 0 else 0]] for index in range(5)}),
    )
    assert single_counts == split_counts == {"10000": 2}
    assert normalize_counts_bit_order(single_counts, "cirq") == {"10000": 2}
    expectations = _z_expectations(single_counts)
    assert expectations[0] == pytest.approx(-1.0)
    assert expectations[1:] == [pytest.approx(1.0)] * 4

    seen: list[dict] = []
    client = ZNEProClient(api_key="test-key", transport=_ticket_transport(seen), timeout_s=5)
    result = client.mitigate_cirq(single, _Result({"m": excited}), observable="ZZIII", poll_interval_s=0.01)
    assert result.mitigated_expectation == 0.5
    assert seen[0]["shots"] == {"10000": 2}
    assert seen[0]["clique_observables"][0] in {"ZZIII", "Z0 Z1"}
    assert "measure q[0] -> c[0];" in seen[0]["qasm"]
    assert "measure q[4] -> c[4];" in seen[0]["qasm"]
    assert "//" not in seen[0]["qasm"]


def test_grid_qubit_measure_order_follows_sorted_qubits():
    q00, q01, q10 = _Q(0, 0), _Q(0, 1), _Q(1, 0)
    qubits = (q00, q01, q10)
    # Measure in the reverse of sorted order. The excited qubit is still (0, 0).
    circuit = _Circuit(
        qubits,
        [
            _Op(_X(), (q00,)),
            _Op(_Measure("m"), (q10, q01, q00)),
        ],
    )
    counts = counts_from_cirq(circuit, _Result({"m": [[0, 0, 1]]}))
    assert counts == {"100": 1}
    assert _z_expectations(counts) == pytest.approx([-1.0, 1.0, 1.0])
    qasm = qasm_from_cirq(circuit)
    assert "x q[0];" in qasm
    assert "measure q[0] -> c[0];" in qasm
    assert "measure q[2] -> c[2];" in qasm
    seen: list[dict] = []
    client = ZNEProClient(api_key="test-key", transport=_ticket_transport(seen, "ionq_aria"), timeout_s=5)
    mitigate_cirq(
        circuit,
        _Result({"m": [[0, 0, 1]]}),
        observable="ZZI",
        client=client,
        hardware_backend="ionq_aria",
        poll_interval_s=0.01,
    )
    assert seen[0]["shots"] == {"100": 1}
    assert seen[0]["clique_observables"][0] in {"ZZI", "Z0 Z1"}


def test_openqasm_string_does_not_need_cirq_and_rewrites_measures():
    qasm = """
    // cirq export
    OPENQASM 2.0;
    include "qelib1.inc";
    qreg q[5];
    creg meas[5];
    x q[0];
    measure q[4] -> meas[0];
    measure q[0] -> meas[4];
    """
    exported = qasm_from_cirq(qasm)
    assert "//" not in exported
    assert "measure q[0] -> c[0];" in exported
    assert "measure q[4] -> c[4];" in exported
    assert "meas[" not in exported
    seen: list[dict] = []
    client = ZNEProClient(api_key="test-key", transport=_ticket_transport(seen), timeout_s=5)
    mitigate_cirq(qasm, {"10000": 4}, observable="ZZIII", client=client, poll_interval_s=0.01)
    assert seen[0]["shots"] == {"10000": 4}


def test_pow_gates_decompose_and_opaque_gates_fail():
    qubits = _line(2)
    fractional = _Circuit(
        qubits,
        [
            _Op(HPowGate(0.5), (qubits[0],)),
            _Op(CZPowGate(0.5), qubits),
            _Op(ISwapPowGate(1.0), qubits),
            _Op(_Measure("m"), qubits),
        ],
    )
    qasm = qasm_from_cirq(fractional).lower()
    assert "hpow" not in qasm
    assert "czpow" not in qasm
    assert "iswap" not in qasm
    assert "\ngate " not in qasm and not qasm.startswith("gate ")
    assert "ry(" in qasm
    assert "rx(" in qasm
    assert "cx " in qasm
    assert "rz(" in qasm
    assert "measure q[0] -> c[0];" in qasm

    opaque = _Circuit(qubits, [_Op(_Opaque(), (qubits[0],)), _Op(_Measure("m"), qubits)])
    with pytest.raises(ValueError, match="OpenQASM 2.0"):
        qasm_from_cirq(opaque)

    bare = _Circuit(qubits, [_Op(_X(), (qubits[0],))])
    with pytest.raises(ValueError, match="unmeasured"):
        qasm_from_cirq(bare)

    repeated = _Circuit(
        qubits,
        [
            _Op(_Measure("m0"), (qubits[0],)),
            _Op(_Measure("m1"), (qubits[0],)),
            _Op(_Measure("m2"), (qubits[1],)),
        ],
    )
    with pytest.raises(ValueError, match="more than once"):
        counts_from_cirq(repeated, _Result({"m0": [[1]], "m1": [[0]], "m2": [[0]]}))


def test_cirq_object_without_the_extra_explains_the_install(monkeypatch: pytest.MonkeyPatch):
    import builtins

    real_import = builtins.__import__

    def blocked(name, globals=None, locals=None, fromlist=(), level=0):  # noqa: A002
        if name == "cirq" or name.startswith("cirq."):
            raise ImportError("blocked")
        return real_import(name, globals, locals, fromlist, level)

    monkeypatch.setattr(builtins, "__import__", blocked)

    class _FromCirq:
        __module__ = "cirq.circuits.circuit"

        def all_qubits(self):
            return ()

    with pytest.raises(ImportError, match=r"znepro\[cirq\]"):
        qasm_from_cirq(_FromCirq())


def test_extract_from_cirq_keeps_grid_pair_keys():
    order = ["(0, 0)", "(0, 1)"]

    class _Grid:
        def __init__(self, row: int, col: int) -> None:
            self.row = row
            self.col = col

        def __str__(self) -> str:
            return f"q({self.row}, {self.col})"

    base = {
        "single_qubit_idle_t1_micros": {(0, 0): 40.0, (0, 1): 35.0},
        "single_qubit_readout_p00_error": {(0, 0): 0.01, (0, 1): 0.02},
        "single_qubit_readout_p11_error": {(0, 0): 0.03, (0, 1): 0.04},
    }
    forms: list[dict] = [
        {((0, 0), (0, 1)): 0.015},
        {"((0, 0), (0, 1))": 0.015},
        {"(0, 0)-(0, 1)": 0.015},
        {"(0, 0),(0, 1)": 0.015},
        {(0, 1): 0.015},
        {(_Grid(0, 0), _Grid(0, 1)): 0.015},
    ]
    for edges in forms:
        raw = dict(base)
        raw["two_qubit_cz_pauli_error"] = edges
        body = json.loads(extract_from_cirq(raw, qubit_order=order).to_json())
        assert len(body["edges"]) == 1
        assert body["edges"][0]["q0"] == 0
        assert body["edges"][0]["q1"] == 1
        assert body["edges"][0]["error_2q"] == pytest.approx(0.015)
        assert body["qubits"]["0"]["prob_meas1_prep0"] == pytest.approx(0.01)
        assert body["qubits"]["0"]["prob_meas0_prep1"] == pytest.approx(0.03)


@pytest.mark.skipif(importlib.util.find_spec("cirq") is None, reason="cirq is not installed")
def test_live_cirq_line_and_iswap_export():
    import cirq

    qubits = cirq.LineQubit.range(5)
    circuit = cirq.Circuit(cirq.X(qubits[0]), cirq.measure(*qubits, key="m"))
    sampled = cirq.Simulator().run(circuit, repetitions=4)
    assert counts_from_cirq(circuit, sampled) == {"10000": 4}

    split = cirq.Circuit(
        cirq.X(qubits[0]),
        *[cirq.measure(qubits[index], key=f"m{index}") for index in range(5)],
    )
    split_sampled = cirq.Simulator().run(split, repetitions=4)
    assert counts_from_cirq(split, split_sampled) == {"10000": 4}

    grid = (
        cirq.GridQubit(0, 0),
        cirq.GridQubit(0, 1),
        cirq.GridQubit(1, 0),
    )
    permuted = cirq.Circuit(
        cirq.X(grid[0]),
        cirq.measure(grid[2], grid[1], grid[0], key="m"),
    )
    grid_sampled = cirq.Simulator().run(permuted, repetitions=2)
    assert counts_from_cirq(permuted, grid_sampled) == {"100": 2}
    grid_qasm = qasm_from_cirq(permuted)
    order = tuple(sorted(permuted.all_qubits()))
    reference = permuted.to_qasm(qubit_order=list(order)).lower()
    assert "x q[0];" in grid_qasm
    assert "x q[0];" in reference
    assert "measure q[0] -> c[0];" in grid_qasm
    assert "measure q[2] -> c[2];" in grid_qasm

    edge = {
        "single_qubit_idle_t1_micros": {(0, 0): 40.0, (0, 1): 35.0},
        "two_qubit_cz_pauli_error": {(grid[0], grid[1]): 0.015},
    }
    body = json.loads(extract_from_cirq(edge, qubit_order=["(0, 0)", "(0, 1)"]).to_json())
    assert body["edges"][0]["q0"] == 0
    assert body["edges"][0]["q1"] == 1

    pair = cirq.LineQubit.range(2)
    decomposed = cirq.Circuit(
        cirq.ISwapPowGate()(*pair),
        cirq.CZPowGate(exponent=0.5)(*pair),
        cirq.HPowGate(exponent=0.5)(pair[0]),
        cirq.measure(*pair, key="m"),
    )
    exported = qasm_from_cirq(decomposed).lower()
    assert "iswap" not in exported
    assert not any(line.strip().startswith("gate ") for line in exported.splitlines())
    assert "measure q[0] -> c[0];" in exported
