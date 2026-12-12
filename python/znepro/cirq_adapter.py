"""Google Cirq histogram adapter.

Canonical order is ``tuple(sorted(circuit.all_qubits()))`` unless the caller
passes ``qubit_order``. Bit ``i`` and Pauli character ``i`` are both
``qubits[i]`` (``q0_left``). ``"ZZIII"`` is Z on ``qubits[0]`` and ``qubits[1]``.
One histogram is one ticket. Cirq is imported only when a ``cirq.*`` object
must be decomposed or exported.
"""

from __future__ import annotations

import math
import re
from collections.abc import Mapping, Sequence
from typing import Any

_QREG = re.compile(r"qreg\s+([A-Za-z_]\w*)\s*\[\s*(\d+)\s*\]", re.IGNORECASE)
_MEASURE_LINE = re.compile(r"^measure\b", re.IGNORECASE)
_CREG_LINE = re.compile(r"^creg\b", re.IGNORECASE)
_GATE_DEF = re.compile(r"^gate\s+", re.IGNORECASE)
_HEADER = re.compile(r"OPENQASM\s+2", re.IGNORECASE)

_ONE_QUBIT = {
    "h": "h",
    "hgate": "h",
    "x": "x",
    "xgate": "x",
    "y": "y",
    "ygate": "y",
    "z": "z",
    "zgate": "z",
    "s": "s",
    "sgate": "s",
    "sdg": "sdg",
    "t": "t",
    "tgate": "t",
    "tdg": "tdg",
    "id": "id",
    "i": "id",
    "sx": "sx",
}
_TWO_QUBIT = {
    "cx": "cx",
    "cnot": "cx",
    "cnotgate": "cx",
    "cz": "cz",
    "czgate": "cz",
    "cy": "cy",
    "swap": "swap",
    "swapgate": "swap",
}
_POW_ONE = {
    "hpowgate": "h",
    "xpowgate": "x",
    "ypowgate": "y",
    "zpowgate": "z",
    "cxpowgate": "cx",
    "cnotpowgate": "cx",
    "czpowgate": "cz",
    "swappowgate": "swap",
}


def _cirq_module():
    try:
        import cirq
    except ImportError as exc:
        raise ImportError(
            'Cirq is optional. Install it with: pip install "znepro[cirq]"'
        ) from exc
    return cirq


def _is_cirq_type(value: object) -> bool:
    module = type(value).__module__ or ""
    return module == "cirq" or module.startswith("cirq.")


def _class_name(gate: object) -> str:
    return type(gate).__name__.lower().replace("_", "")


def _exponent(gate: object) -> float | None:
    value = getattr(gate, "exponent", None)
    if value is None:
        return None
    return float(value)


def _is_one(value: float | None) -> bool:
    return value is None or abs(value - 1.0) <= 1e-8


def _is_zero(value: float | None) -> bool:
    return value is not None and abs(value) <= 1e-8


def _format_angle(value: float) -> str:
    ratio = value / math.pi
    if abs(ratio - round(ratio)) <= 1e-8:
        whole = int(round(ratio))
        if whole == 0:
            return "0"
        if whole == 1:
            return "pi"
        if whole == -1:
            return "-pi"
        return f"{whole}*pi"
    half = ratio * 2.0
    if abs(half - round(half)) <= 1e-8:
        numerator = int(round(half))
        if numerator == 1:
            return "pi/2"
        if numerator == -1:
            return "-pi/2"
        return f"{numerator}*pi/2"
    return f"{value:.12g}"


def _is_measurement(op: object) -> bool:
    if getattr(op, "is_measurement", False):
        return True
    gate = getattr(op, "gate", None)
    if gate is None:
        return hasattr(op, "key") and hasattr(op, "qubits")
    name = _class_name(gate)
    if name in {"measurementgate", "measure"}:
        return True
    return hasattr(gate, "key") and _exponent(gate) is None and not hasattr(gate, "_decompose_")


def _measurement_key(op: object) -> str:
    gate = getattr(op, "gate", op)
    key = getattr(gate, "key", None)
    if key is None:
        key = getattr(op, "key", None)
    if key is None or not str(key).strip():
        raise ValueError("measurement is missing a key")
    return str(key)


def _op_qubits(op: object) -> tuple[Any, ...]:
    qubits = getattr(op, "qubits", None)
    if qubits is None:
        raise ValueError("circuit operation is missing qubits")
    return tuple(qubits)


def _operations(circuit: object) -> list[object]:
    if hasattr(circuit, "all_operations"):
        return list(circuit.all_operations())
    moments = getattr(circuit, "moments", None)
    if moments is not None:
        found: list[object] = []
        for moment in moments:
            ops = getattr(moment, "operations", moment)
            found.extend(ops)
        return found
    raise ValueError("circuit has no operations")


def _canonical_qubits(circuit: object, qubit_order: Sequence[Any] | None) -> tuple[Any, ...]:
    if qubit_order is not None:
        qubits = tuple(qubit_order)
        if not qubits:
            raise ValueError("qubit_order is empty")
        return qubits
    if not hasattr(circuit, "all_qubits"):
        raise ValueError("circuit has no qubits; pass qubit_order")
    qubits = tuple(sorted(circuit.all_qubits()))
    if not qubits:
        raise ValueError("circuit has no qubits")
    return qubits


def _expand_named(gate: object, qubits: tuple[Any, ...]) -> list[tuple[str, tuple[Any, ...], list[float]]] | None:
    name = _class_name(gate)
    exponent = _exponent(gate)
    if name == "hpowgate" and not _is_one(exponent):
        target = qubits[0]
        turn = 0.0 if exponent is None else exponent
        return [
            ("ry", (target,), [math.pi / 2]),
            ("rx", (target,), [math.pi * turn]),
            ("ry", (target,), [-math.pi / 2]),
        ]
    if name == "czpowgate" and not _is_one(exponent):
        control, target = qubits[0], qubits[1]
        turn = 0.0 if exponent is None else exponent
        return [
            ("cx", (control, target), []),
            ("rz", (target,), [math.pi * turn]),
            ("cx", (control, target), []),
        ]
    if name == "iswappowgate":
        control, target = qubits[0], qubits[1]
        turn = 1.0 if exponent is None else exponent
        return [
            ("cx", (control, target), []),
            ("h", (control,), []),
            ("cx", (target, control), []),
            ("rz", (control,), [-math.pi * turn / 2]),
            ("rz", (target,), [math.pi * turn / 2]),
            ("cx", (target, control), []),
            ("h", (control,), []),
            ("cx", (control, target), []),
        ]
    if name in {"xpowgate", "ypowgate", "zpowgate"} and not _is_one(exponent) and not _is_zero(exponent):
        kind = {"xpowgate": "rx", "ypowgate": "ry", "zpowgate": "rz"}[name]
        turn = 0.0 if exponent is None else exponent
        return [(kind, (qubits[0],), [math.pi * turn])]
    return None


def _qelib_call(gate: object, qubits: tuple[Any, ...]) -> tuple[str, tuple[Any, ...], list[float]] | None:
    name = _class_name(gate)
    exponent = _exponent(gate)
    if _is_zero(exponent) and name in _POW_ONE:
        return None
    if name in _ONE_QUBIT and _is_one(exponent):
        return (_ONE_QUBIT[name], qubits, [])
    if name in _TWO_QUBIT and _is_one(exponent):
        return (_TWO_QUBIT[name], qubits, [])
    if name in _POW_ONE and _is_one(exponent):
        kind = _POW_ONE[name]
        if kind in {"cx", "cz", "swap"}:
            return (kind, qubits, [])
        return (kind, qubits, [])
    if name in {"rx", "ry", "rz"}:
        angle = getattr(gate, "angle", None)
        if angle is None:
            angle = 0.0 if exponent is None else math.pi * exponent
        return (name, qubits, [float(angle)])
    return None


def _expand_op(op: object, depth: int = 0) -> list[tuple[str, tuple[Any, ...], list[float]]]:
    if depth > 8:
        raise ValueError(f"cannot represent {type(getattr(op, 'gate', op)).__name__} in OpenQASM 2.0")
    if _is_measurement(op):
        return []
    gate = getattr(op, "gate", op)
    qubits = _op_qubits(op) if hasattr(op, "qubits") else tuple(getattr(gate, "qubits", ()))
    if not qubits:
        raise ValueError(f"cannot represent {type(gate).__name__} in OpenQASM 2.0")
    direct = _qelib_call(gate, qubits)
    if direct is not None or (_is_zero(_exponent(gate)) and _class_name(gate) in _POW_ONE):
        return [] if direct is None else [direct]
    decompose = getattr(gate, "_decompose_", None)
    if callable(decompose):
        pieces = list(decompose(qubits))
        expanded: list[tuple[str, tuple[Any, ...], list[float]]] = []
        for piece in pieces:
            expanded.extend(_expand_op(piece, depth + 1))
        return expanded
    named = _expand_named(gate, qubits)
    if named is not None:
        return named
    raise ValueError(f"cannot represent {type(gate).__name__} in OpenQASM 2.0")


def _measurement_map(circuit: object, qubits: tuple[Any, ...]) -> list[tuple[str, tuple[Any, ...]]]:
    index = {qubit: slot for slot, qubit in enumerate(qubits)}
    assigned: dict[int, tuple[str, int]] = {}
    grouped: list[tuple[str, tuple[Any, ...]]] = []
    for op in _operations(circuit):
        if not _is_measurement(op):
            continue
        measured = _op_qubits(op)
        key = _measurement_key(op)
        if not measured:
            raise ValueError(f"measurement {key!r} has no qubits")
        grouped.append((key, measured))
        for column, qubit in enumerate(measured):
            if qubit not in index:
                raise ValueError(f"measured qubit {qubit!r} is outside qubit_order")
            slot = index[qubit]
            if slot in assigned:
                raise ValueError(f"qubit {slot} is measured more than once")
            assigned[slot] = (key, column)
    missing = [slot for slot in range(len(qubits)) if slot not in assigned]
    if missing:
        raise ValueError(f"unmeasured qubits: {missing}")
    return grouped


def _rows(table: object, width: int) -> list[Any]:
    if isinstance(table, Mapping):
        raise ValueError("measurement table must be a shot array, not a dict")
    rows = list(table)  # type: ignore[arg-type]
    if not rows:
        raise ValueError("measurement table is empty")
    first = rows[0]
    scalar = isinstance(first, (int, float)) and not isinstance(first, bool)
    if width == 1 and scalar:
        return [[int(value)] for value in rows]
    return rows


def _bit(row: object, column: int) -> str:
    if isinstance(row, (int, float)) and not isinstance(row, bool):
        if column != 0:
            raise ValueError("measurement row has no column for this qubit")
        value = int(row)
    else:
        value = int(row[column])  # type: ignore[index]
    if value not in (0, 1):
        raise ValueError(f"measurement bit {value} is not 0 or 1")
    return str(value)


def _is_bitstring_counts(value: object) -> bool:
    if not isinstance(value, Mapping) or not value:
        return False
    for key, shots in value.items():
        text = str(key).strip()
        if not text or any(mark not in "01" for mark in text):
            return False
        if isinstance(shots, (list, tuple)) or hasattr(shots, "shape"):
            return False
        int(shots)
    return True


def counts_from_cirq(
    circuit: object,
    result: object,
    qubit_order: Sequence[Any] | None = None,
) -> dict[str, int]:
    """Read a ``cirq.Result`` into ``q0_left`` counts for ``qubit_order``."""
    if _is_bitstring_counts(result):
        return {str(key): int(shots) for key, shots in result.items()}  # type: ignore[union-attr]
    if _is_cirq_type(circuit) or _is_cirq_type(result):
        _cirq_module()
    qubits = _canonical_qubits(circuit, qubit_order)
    grouped = _measurement_map(circuit, qubits)
    payload = result if isinstance(result, Mapping) else getattr(result, "measurements", None)
    if not isinstance(payload, Mapping):
        raise TypeError("result must be a counts dict or a cirq.Result")
    index = {qubit: slot for slot, qubit in enumerate(qubits)}
    placed: dict[int, tuple[str, int]] = {}
    tables: dict[str, list[Any]] = {}
    width_of: dict[str, int] = {}
    for key, measured in grouped:
        if key not in payload:
            raise ValueError(f"result is missing measurement {key!r}")
        width_of[key] = len(measured)
        for column, qubit in enumerate(measured):
            placed[index[qubit]] = (key, column)
    shot_count: int | None = None
    for key, measured in grouped:
        rows = _rows(payload[key], width_of[key])
        if shot_count is None:
            shot_count = len(rows)
        elif len(rows) != shot_count:
            raise ValueError(f"measurement {key!r} has a different shot count")
        tables[key] = rows
    if not shot_count:
        raise ValueError("measurement table is empty")
    counts: dict[str, int] = {}
    for shot in range(shot_count):
        bits = []
        for slot in range(len(qubits)):
            key, column = placed[slot]
            bits.append(_bit(tables[key][shot], column))
        text = "".join(bits)
        counts[text] = counts.get(text, 0) + 1
    return counts


def _strip_comments(source: str) -> str:
    lines: list[str] = []
    for line in source.splitlines():
        code = line.split("//", 1)[0].strip()
        if code:
            lines.append(code)
    return "\n".join(lines)


def _reject_custom_gates(source: str) -> None:
    for line in source.splitlines():
        if _GATE_DEF.match(line.strip()):
            raise ValueError("OpenQASM 2.0 export still contains a custom gate definition")


def _force_canonical_measures(source: str, width: int | None = None) -> str:
    """Drop comments and bind classical bit ``i`` to ``q[i]``."""
    text = _strip_comments(source)
    _reject_custom_gates(text)
    if not text.strip():
        raise ValueError("OpenQASM text is empty")
    if _HEADER.search(text) is None:
        text = 'OPENQASM 2.0;\ninclude "qelib1.inc";\n' + text
    elif "qelib1.inc" not in text and "stdgates.inc" not in text:
        rows = text.splitlines()
        rows.insert(1, 'include "qelib1.inc";')
        text = "\n".join(rows)
    match = _QREG.search(text)
    if match is None and width is None:
        raise ValueError("OpenQASM has no qreg")
    qname = match.group(1) if match is not None else "q"
    declared = int(match.group(2)) if match is not None else int(width or 0)
    if width is not None and declared != int(width):
        raise ValueError(f"OpenQASM qreg width {declared} does not match {width} canonical qubits")
    kept = []
    for line in text.splitlines():
        code = line.strip()
        if _MEASURE_LINE.match(code) or _CREG_LINE.match(code):
            continue
        kept.append(code)
    body = "\n".join(kept).rstrip()
    measures = "\n".join(f"measure {qname}[{index}] -> c[{index}];" for index in range(declared))
    text = f"{body}\ncreg c[{declared}];\n{measures}\n"
    return text


def _format_call(name: str, qubits: tuple[Any, ...], params: list[float], index: dict[Any, int]) -> str:
    args = ", ".join(f"q[{index[qubit]}]" for qubit in qubits)
    if params:
        rendered = ",".join(_format_angle(value) for value in params)
        return f"{name}({rendered}) {args};"
    return f"{name} {args};"


def _emit_qasm(circuit: object, qubits: tuple[Any, ...]) -> str:
    _measurement_map(circuit, qubits)
    index = {qubit: slot for slot, qubit in enumerate(qubits)}
    lines = [
        "OPENQASM 2.0;",
        'include "qelib1.inc";',
        f"qreg q[{len(qubits)}];",
    ]
    for op in _operations(circuit):
        if _is_measurement(op):
            continue
        for name, op_qubits, params in _expand_op(op):
            for qubit in op_qubits:
                if qubit not in index:
                    raise ValueError(f"gate qubit {qubit!r} is outside qubit_order")
            lines.append(_format_call(name, op_qubits, params, index))
    lines.append(f"creg c[{len(qubits)}];")
    lines.extend(f"measure q[{slot}] -> c[{slot}];" for slot in range(len(qubits)))
    return "\n".join(lines) + "\n"


def _qelib_cirq_op(cirq: Any, op: object) -> bool:
    """True when Cirq's OpenQASM exporter can emit this op without a ``gate`` block.

    ``Z**0.5`` is ``s`` and has no further Cirq decomposition. ``X`` and ``Y``
    powers are ``rx`` / ``ry`` / ``sx``. Those stay in the exported circuit.
    """
    if cirq.is_measurement(op):
        return True
    gate = getattr(op, "gate", None)
    if gate is None:
        return False
    name = _class_name(gate)
    exponent = _exponent(gate)
    if name in {"hpowgate", "xpowgate", "ypowgate", "zpowgate"}:
        return True
    if name in {"cxpowgate", "cnotpowgate", "swappowgate"} and _is_one(exponent):
        return True
    if name == "czpowgate" and _is_one(exponent):
        return True
    try:
        if _qelib_call(gate, tuple(op.qubits)) is not None:
            return True
        if _is_zero(exponent) and name in _POW_ONE:
            return True
    except (TypeError, ValueError):
        return False
    return False


def _prepare_with_cirq(cirq: Any, circuit: object) -> object:
    def keep(op: object) -> bool:
        return bool(_qelib_cirq_op(cirq, op))

    prepared: list[object] = []
    for op in _operations(circuit):
        if keep(op):
            prepared.append(op)
            continue
        try:
            prepared.extend(cirq.decompose(op, keep=keep))
        except (TypeError, ValueError):
            # Fractional CZ has no Cirq decomposition. The QASM exporter still
            # writes it with qelib gates. An opaque gate is rejected after export.
            prepared.append(op)
    return cirq.Circuit(prepared)


def _cirq_qasm(cirq: Any, circuit: object, qubits: tuple[Any, ...]) -> str:
    """Export with Cirq 1.7 ``Circuit.to_qasm(qubit_order=...)``.

    Older releases took ``qubit_order`` on ``cirq.qasm``. Both paths use the
    same canonical qubit tuple.
    """
    to_qasm = getattr(circuit, "to_qasm", None)
    if callable(to_qasm):
        try:
            return str(to_qasm(qubit_order=list(qubits)))
        except TypeError:
            return str(to_qasm(qubit_order=qubits))
    try:
        return str(cirq.qasm(circuit, qubit_order=list(qubits)))
    except TypeError:
        return str(cirq.qasm(circuit))


def qasm_from_cirq(circuit_or_qasm: object, qubit_order: Sequence[Any] | None = None) -> str:
    """Export OpenQASM 2 with ``measure q[i] -> c[i]`` in canonical order."""
    if isinstance(circuit_or_qasm, str):
        return _force_canonical_measures(circuit_or_qasm)
    if _is_cirq_type(circuit_or_qasm):
        cirq = _cirq_module()
        qubits = _canonical_qubits(circuit_or_qasm, qubit_order)
        _measurement_map(circuit_or_qasm, qubits)
        prepared = _prepare_with_cirq(cirq, circuit_or_qasm)
        exported = _cirq_qasm(cirq, prepared, qubits)
        if not isinstance(exported, str) or not exported.strip():
            raise ValueError("cirq.qasm returned empty text")
        return _force_canonical_measures(str(exported), len(qubits))
    qubits = _canonical_qubits(circuit_or_qasm, qubit_order)
    return _emit_qasm(circuit_or_qasm, qubits)


def _labels(observable: str | Sequence[str]) -> list[str]:
    if isinstance(observable, str):
        labels = [observable.strip()]
    else:
        labels = [str(item).strip() for item in observable]
    if not labels or any(not label for label in labels):
        raise ValueError("observable list is empty")
    return labels


def _calibration_card(calibration: object, qubits: tuple[Any, ...]) -> object:
    if hasattr(calibration, "to_json") and hasattr(calibration, "qubit_count"):
        return calibration
    from znepro import extract_from_cirq
    from znepro._bridge import _normalize_cirq_key

    order = [_normalize_cirq_key(qubit) for qubit in qubits] if qubits else None
    return extract_from_cirq(calibration, qubit_order=order)


def mitigate_cirq(
    circuit_or_qasm: object,
    result_or_counts: object,
    observable: str | Sequence[str],
    *,
    qubit_order: Sequence[Any] | None = None,
    client: Any = None,
    api_key: str | None = None,
    base_url: str | None = None,
    shots: int | None = None,
    calibration: Any = None,
    hardware_backend: str | None = None,
    timeout_s: float | None = None,
    poll_interval_s: float = 1.0,
) -> Any:
    """Submit one Cirq histogram. Counts are ``q0_left`` on ``qubit_order``."""
    labels = _labels(observable)
    if isinstance(circuit_or_qasm, str):
        if not _is_bitstring_counts(result_or_counts):
            raise ValueError("OpenQASM input requires a counts dict of bitstrings")
        qasm = qasm_from_cirq(circuit_or_qasm)
        counts = counts_from_cirq(circuit_or_qasm, result_or_counts, qubit_order)
        order_for_card = tuple(qubit_order) if qubit_order is not None else ()
    else:
        if _is_cirq_type(circuit_or_qasm) or _is_cirq_type(result_or_counts):
            _cirq_module()
        qubits = _canonical_qubits(circuit_or_qasm, qubit_order)
        qasm = qasm_from_cirq(circuit_or_qasm, qubits)
        counts = counts_from_cirq(circuit_or_qasm, result_or_counts, qubits)
        order_for_card = qubits
    if calibration is not None:
        calibration = _calibration_card(calibration, order_for_card)
    total = sum(counts.values())
    if shots is None:
        shots = total
    if client is None:
        import os

        from znepro import DEFAULT_BASE_URL, ZNEProClient

        key = api_key if api_key is not None else os.environ.get("ZNEPRO_API_KEY")
        if key is None or not str(key).strip():
            raise RuntimeError("ZNEPRO_API_KEY is not set")
        client = ZNEProClient(
            base_url=DEFAULT_BASE_URL if base_url is None else base_url,
            api_key=str(key).strip(),
            timeout_s=180.0 if timeout_s is None else timeout_s,
        )
    return client.submit_job(
        qasm,
        counts,
        observable=labels[0],
        observables=None if len(labels) == 1 else labels,
        shots=int(shots),
        calibration=calibration,
        hardware_backend=hardware_backend,
        bit_order="cirq",
        timeout_s=timeout_s,
        poll_interval_s=poll_interval_s,
    )
