"""Quantinuum Selene / Guppy histogram adapter.

The functions here read a duck-typed shot result (``shot.entries``), turn a
depolarizing error model into a public calibration card, and submit one
histogram ticket. They do not fold circuits.
"""

from __future__ import annotations

import os
import re
import warnings
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

_INDEXED_TAG = re.compile(r"^([A-Za-z_][\w]*)\[(\d+)\]$")
_IF_OPEN = re.compile(r"^\s*if\s*\(", re.IGNORECASE)
_RESET = re.compile(r"^\s*reset\b", re.IGNORECASE)
_Q0_LEFT = {"q0_left", "lsb", "braket", "cirq", "pytket", "selene"}
_REVERSED = {"msb", "q0_right", "qiskit"}

# Selene's depolarizing model has no coherence time. The public card schema
# stores T1/T2 in seconds and gate durations in seconds; 1000 s and the
# 25 ns / 250 ns durations are the values sent on a depolarizing card.
_COHERENCE_S = 1000.0
_GATE_1Q_S = 25e-9
_GATE_2Q_S = 250e-9
MIN_BILLED_SHOTS = 2000
EMS_SHOT_CEILING = 4000
EMS_MIN_TICKET = 100
_NAMED_INDEX = re.compile(r"\b([A-Za-z_]\w*)\[(\d+)\]")
_QREG_DECL = re.compile(r"^qreg\s+([A-Za-z_]\w*)\s*\[\s*(\d+)\s*\]", re.IGNORECASE)


def _width_weight(active_qubits: int) -> float:
    """Active-width weight. Matches the wallet: 0.05 / 0.25 / 0.50 / 1.00."""
    if active_qubits <= 6:
        return 0.05
    if active_qubits <= 14:
        return 0.25
    if active_qubits <= 24:
        return 0.50
    return 1.0


def _split_qasm_statements(text: str) -> list[str]:
    """Split on ``;`` and ``}`` only outside braces, parentheses, quotes, and comments."""
    statements: list[str] = []
    buf: list[str] = []
    brace = 0
    paren = 0
    quote = ""
    line_comment = False
    block_comment = False
    index = 0
    chars = text

    def emit() -> None:
        statement = "".join(buf).strip()
        buf.clear()
        if statement:
            statements.append(statement)

    while index < len(chars):
        char = chars[index]
        nxt = chars[index + 1] if index + 1 < len(chars) else ""
        if line_comment:
            if char == "\n":
                line_comment = False
            index += 1
            continue
        if block_comment:
            if char == "*" and nxt == "/":
                block_comment = False
                index += 2
                continue
            index += 1
            continue
        if quote:
            buf.append(char)
            if char == quote:
                quote = ""
            index += 1
            continue
        if char == "/" and nxt == "/" and brace == 0 and paren == 0:
            line_comment = True
            index += 2
            continue
        if char == "/" and nxt == "*":
            block_comment = True
            index += 2
            continue
        if char in {'"', "'"}:
            quote = char
            buf.append(char)
            index += 1
            continue
        if char == "{":
            brace += 1
            buf.append(char)
            index += 1
            continue
        if char == "}":
            if brace > 0:
                brace -= 1
            buf.append(char)
            index += 1
            if brace == 0 and paren == 0:
                if index < len(chars) and chars[index] == ";":
                    buf.append(";")
                    index += 1
                emit()
            continue
        if char == "(":
            paren += 1
            buf.append(char)
            index += 1
            continue
        if char == ")":
            if paren > 0:
                paren -= 1
            buf.append(char)
            index += 1
            continue
        if char == ";" and brace == 0 and paren == 0:
            buf.append(";")
            index += 1
            emit()
            continue
        if char == "\n" and brace == 0 and paren == 0:
            index += 1
            continue
        buf.append(char)
        index += 1
    emit()
    return statements


def _statement_opcode(statement: str) -> str:
    body = statement.strip().rstrip(";").strip()
    head = body.split("(", 1)[0].strip()
    return head.split(None, 1)[0].lower() if head else ""


def _active_qubits_in_qasm(qasm: str) -> int:
    """Qubits named by a gate or a measurement. The ``qreg`` width is not a count."""
    try:
        from znepro._core import canonicalize_qasm

        text = canonicalize_qasm(qasm)
    except (ValueError, OSError):
        text = qasm
    seen: set[tuple[str, int]] = set()
    quantum: set[str] = set()
    skipped = {
        "openqasm",
        "include",
        "pragma",
        "qreg",
        "creg",
        "qubit",
        "bit",
        "barrier",
        "delay",
        "gate",
        "opaque",
    }
    statements = _split_qasm_statements(text)
    for statement in statements:
        declared = _QREG_DECL.match(statement.strip().rstrip(";").strip())
        if declared is not None:
            quantum.add(declared.group(1))
    for statement in statements:
        body = _drop_if_prefix(statement).strip().rstrip(";").strip()
        if not body or _statement_opcode(body) in skipped:
            continue
        for match in _NAMED_INDEX.finditer(body):
            name = match.group(1)
            if quantum and name not in quantum:
                continue
            seen.add((name, int(match.group(2))))
    return len(seen)


def estimate_ems(
    shots: int,
    active_qubits: int | None = None,
    *,
    qasm: str | None = None,
    n_observables: int = 1,
    n_tickets: int = 1,
) -> int:
    """EMS debited for one or more sealed histogram tickets.

    One ticket is ``max(100, round(min(shots, 4000) * w(N_active)))``.
    ``w`` is 0.05 for 1–6 active qubits, 0.25 for 7–14, 0.50 for 15–24, and
    1.00 at 25 and above. Width 0 bills at the utility weight. Omitting both
    ``active_qubits`` and ``qasm`` warns and assumes 25. A calibration card
    and extra commuting observables on the same histogram add 0%;
    ``n_observables`` must be positive and does not change the quote.
    Pass ``qasm`` to count wires a gate or measurement names (a wide ``qreg``
    that only touches two qubits is width 2). Each extra measurement basis is
    another ticket: pass ``n_tickets``.
    """
    if int(shots) < 1:
        raise ValueError("shots must be positive")
    if active_qubits is not None and int(active_qubits) < 0:
        raise ValueError("active_qubits must be non-negative")
    if int(n_observables) < 1:
        raise ValueError("n_observables must be positive")
    if int(n_tickets) < 1:
        raise ValueError("n_tickets must be positive")
    if active_qubits is None and qasm is None:
        warnings.warn(
            "Neither active_qubits nor qasm was provided to estimate_ems(); "
            "assuming worst-case active_qubits=25 (w=1.00). Pass active_qubits=N "
            "or qasm=... for accurate small-circuit quotes.",
            UserWarning,
            stacklevel=2,
        )
        width = 25
    else:
        width = 25 if active_qubits is None else int(active_qubits)
        if qasm is not None:
            touched = _active_qubits_in_qasm(qasm)
            if touched > 0:
                width = touched
        if width <= 0:
            width = 25
    weighted = min(int(shots), EMS_SHOT_CEILING) * _width_weight(width)
    per_ticket = max(EMS_MIN_TICKET, int(weighted + 0.5))
    return int(n_tickets) * per_ticket


def _strip_comments(text: str) -> str:
    without_blocks = re.sub(r"/\*.*?\*/", "", text, flags=re.DOTALL)
    lines = []
    for line in without_blocks.splitlines():
        cut = line.find("//")
        lines.append(line if cut < 0 else line[:cut])
    return "\n".join(lines)


def _drop_if_prefix(statement: str) -> str:
    """Keep the gate that follows ``if (<creg> == <int>)``."""
    match = _IF_OPEN.match(statement)
    if match is None:
        return statement.strip()
    start = match.end() - 1
    depth = 0
    for index in range(start, len(statement)):
        char = statement[index]
        if char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
            if depth == 0:
                return statement[index + 1 :].strip()
    return statement.strip()


def sanitize_dynamic_qasm(qasm: str) -> str:
    """Turn a dynamic OpenQASM fragment into gate-body OpenQASM 2.

    ``if (<creg> == <int>)`` is removed and the conditioned gate is kept, so a
    condition such as ``m[0]==1`` is not read as a rotation angle. ``reset``
    statements are dropped. ``qreg``, ``creg``, gates, and ``measure`` lines
    stay. Angle expressions such as ``rz(0.45*pi)`` are unchanged.
    """
    if not isinstance(qasm, str):
        raise TypeError("qasm must be a string")
    kept: list[str] = []
    for raw in _split_qasm_statements(qasm):
        statement = _drop_if_prefix(raw).strip().rstrip(";").strip()
        if not statement or _RESET.match(statement):
            continue
        if _statement_opcode(statement) == "gate":
            kept.append(statement if statement.endswith(";") or statement.endswith("}") else statement)
            continue
        kept.append(statement)
    if not kept:
        return ""
    lines = []
    for statement in kept:
        text = statement.strip()
        # A braced `gate` body ends at `}`; a trailing `;` is not OpenQASM 2.
        if not text.endswith(";") and not text.endswith("}"):
            text = f"{text};"
        lines.append(text)
    return "\n".join(lines) + "\n"


def canonical_bit_order(bit_order: str) -> str:
    """Return ``q0_left`` or ``msb``."""
    order = str(bit_order).strip().lower()
    if order in _Q0_LEFT:
        return "q0_left"
    if order in _REVERSED:
        return "msb"
    raise ValueError(f"unknown bit_order {bit_order!r}; use 'q0_left', 'msb', or 'qiskit'")


def to_znepro_bit_order(bit_order: str) -> str:
    """Map an adapter bit order onto ``submit_job``."""
    if canonical_bit_order(bit_order) == "msb":
        return "qiskit"
    return "q0_left"


def _bit_char(value: object) -> str:
    item = getattr(value, "item", None)
    if callable(item):
        value = item()
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, int) and value in (0, 1):
        return str(value)
    raise ValueError(f"expected a bit (0/1 or bool), got {value!r}")


def _flatten_bits(value: object) -> list[str]:
    if isinstance(value, list):
        bits: list[str] = []
        for item in value:
            bits.extend(_flatten_bits(item))
        return bits
    return [_bit_char(value)]


def _shot_bits(shot: object, register_tag: str) -> str:
    entries = getattr(shot, "entries", None)
    if entries is None:
        raise TypeError("shot must expose .entries")
    indexed: dict[int, str] = {}
    flat: list[str] = []
    saw_index = False
    saw_flat = False
    for tag, data in entries:
        match = _INDEXED_TAG.match(str(tag))
        if match is not None and match.group(1) == register_tag:
            saw_index = True
            indexed[int(match.group(2))] = _bit_char(data)
            continue
        if str(tag) == register_tag:
            saw_flat = True
            flat.extend(_flatten_bits(data))
    if saw_index and saw_flat:
        raise ValueError(f"register {register_tag!r} mixes indexed tags with a packed value")
    if saw_index:
        chars = ["0"] * (max(indexed) + 1)
        for index, bit in indexed.items():
            chars[index] = bit
        return "".join(chars)
    if saw_flat:
        if not flat:
            raise ValueError(f"register {register_tag!r} has no bits")
        return "".join(flat)
    raise KeyError(f"register {register_tag!r} is missing from a shot")


def _iter_shots(qsys_result: object) -> list[object]:
    shots = getattr(qsys_result, "results", None)
    if shots is None:
        shots = getattr(qsys_result, "shots", None)
    if shots is None:
        raise TypeError("result must expose .results or .shots")
    return list(shots)


def extract_counts_from_selene(
    qsys_result: object,
    register_tag: str = "c",
    bit_order: str = "q0_left",
) -> dict[str, int]:
    """Histogram of one Selene register.

    ``q0_left`` keeps the recorded order (character ``i`` is the ``i``-th
    bit). ``msb`` and ``qiskit`` reverse that string.
    """
    reverse = canonical_bit_order(bit_order) == "msb"
    shots = _iter_shots(qsys_result)
    if not shots:
        raise ValueError("result has no shots")
    counts: Counter[str] = Counter()
    width: int | None = None
    for shot in shots:
        bits = _shot_bits(shot, register_tag)
        if width is None:
            width = len(bits)
        elif len(bits) != width:
            raise ValueError(f"register {register_tag!r} changed width from {width} to {len(bits)}")
        if reverse:
            bits = bits[::-1]
        counts[bits] += 1
    return dict(counts)


def _edge_pairs(num_qubits: int, edges: Sequence[tuple[int, int]] | None) -> list[tuple[int, int]]:
    if edges is None:
        return [(left, right) for left in range(num_qubits) for right in range(left + 1, num_qubits)]
    pairs: list[tuple[int, int]] = []
    seen: set[tuple[int, int]] = set()
    for pair in edges:
        if len(pair) != 2:
            raise ValueError(f"edge {pair!r} is not a qubit pair")
        left, right = int(pair[0]), int(pair[1])
        if left == right or min(left, right) < 0 or max(left, right) >= num_qubits:
            raise ValueError(f"edge {(left, right)} is outside 0..{num_qubits - 1}")
        ordered = (left, right) if left < right else (right, left)
        if ordered not in seen:
            seen.add(ordered)
            pairs.append(ordered)
    return pairs


def _rates(error_model: object) -> dict[str, float]:
    names = ("p_1q", "p_2q", "p_meas")
    present = [name for name in names if hasattr(error_model, name)]
    if not present:
        rates = {name: 0.0 for name in names}
    elif len(present) != len(names):
        raise TypeError("error_model must expose p_1q, p_2q, and p_meas together")
    else:
        rates = {name: float(getattr(error_model, name)) for name in names}
    for name, value in rates.items():
        if value < 0.0 or value > 1.0:
            raise ValueError(f"{name}={value} is outside [0, 1]")
    return rates


def extract_calibration_from_selene(
    error_model: object,
    num_qubits: int,
    edges: Sequence[tuple[int, int]] | None = None,
) -> Any:
    """Build a calibration card from ``p_1q``, ``p_2q``, and ``p_meas``.

    A model without those attributes is treated as a zero-noise card.
    """
    from znepro import extract_from_qiskit

    if int(num_qubits) < 1:
        raise ValueError("num_qubits must be positive")
    rates = _rates(error_model)
    pairs = _edge_pairs(int(num_qubits), edges)
    operations: dict[str, list[dict[str, object]]] = {
        "sx": [
            {"qubits": [qubit], "error": rates["p_1q"], "duration": _GATE_1Q_S}
            for qubit in range(int(num_qubits))
        ]
    }
    if pairs:
        operations["cx"] = [
            {
                "qubits": [left, right],
                "error": rates["p_2q"],
                "duration": _GATE_2Q_S,
            }
            for left, right in pairs
        ]
    payload = {
        "qubit_properties": [
            {"t1": _COHERENCE_S, "t2": _COHERENCE_S, "readout_error": rates["p_meas"]}
            for _qubit in range(int(num_qubits))
        ],
        "operations": operations,
    }
    return extract_from_qiskit(payload)


@dataclass
class SeleneMitigation:
    """One histogram ticket, or a dry run that stopped before the network."""

    counts: dict[str, int]
    qasm: str
    shots: int
    observable: str
    observables: tuple[str, ...]
    estimate_ems: int
    bit_order: str
    result: Any = None
    ems_before: int | None = None
    ems_after: int | None = None
    dry_run: bool = False

    @property
    def ems_consumed(self) -> int | None:
        if self.ems_before is None or self.ems_after is None:
            return None
        return self.ems_before - self.ems_after

    @property
    def task_id(self) -> str | None:
        if self.result is None:
            return None
        for key in ("task_id", "job_id"):
            value = self.result.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
        job_id = getattr(self.result, "job_id", None)
        if isinstance(job_id, str) and job_id.strip():
            return job_id.strip()
        return None


def _wallet_ems(client: Any) -> int | None:
    try:
        return int(client.wallet().ems_balance)
    except Exception:
        return None


def mitigate_selene_run(
    qsys_result: object,
    qasm: str,
    observable: str | Sequence[str],
    *,
    register_tag: str = "c",
    bit_order: str = "q0_left",
    error_model: object | None = None,
    calibration: Any = None,
    edges: Sequence[tuple[int, int]] | None = None,
    shots: int | None = None,
    api_key: str | None = None,
    hardware_backend: str | None = "quantinuum",
    backend_name: str | None = "quantinuum",
    client: Any = None,
    min_shots: int = MIN_BILLED_SHOTS,
    timeout_s: float = 180.0,
    sanitize_qasm: bool = True,
    dry_run: bool = False,
) -> SeleneMitigation:
    """Submit one histogram ticket for a Selene result.

    ``sanitize_qasm=True`` rewrites dynamic ``if`` / ``reset`` text before the
    payload is built. ``dry_run=True`` returns the histogram, the sanitized
    OpenQASM, and ``estimate_ems`` without opening a ticket.
    """
    if isinstance(observable, str):
        labels = [observable.strip()]
    else:
        labels = [str(item).strip() for item in observable]
    if not labels or any(not label for label in labels):
        raise ValueError("observable list is empty")
    cleaned = sanitize_dynamic_qasm(qasm) if sanitize_qasm else qasm
    histogram = extract_counts_from_selene(qsys_result, register_tag, bit_order)
    total = sum(int(count) for count in histogram.values())
    if shots is None:
        shots = total
    if int(shots) != total:
        raise ValueError(f"shots={shots} does not match sum(counts)={total}")
    if total < int(min_shots):
        raise ValueError(f"histogram has {total} shots; the ticket floor is {min_shots}")
    quoted = estimate_ems(total, qasm=cleaned, n_observables=len(labels))
    if dry_run:
        return SeleneMitigation(
            counts=histogram,
            qasm=cleaned,
            shots=total,
            observable=labels[0],
            observables=tuple(labels),
            estimate_ems=quoted,
            bit_order=canonical_bit_order(bit_order),
            dry_run=True,
        )
    from znepro import ZNEProClient

    if calibration is None and error_model is not None:
        width = len(next(iter(histogram)))
        calibration = extract_calibration_from_selene(error_model, width, edges)
    if client is None:
        key = api_key if api_key is not None else os.environ.get("ZNEPRO_API_KEY")
        if key is None or not str(key).strip() or str(key).strip().endswith("..."):
            raise RuntimeError("ZNEPRO_API_KEY is not set")
        client = ZNEProClient(api_key=str(key).strip(), timeout_s=timeout_s)
    ems_before = _wallet_ems(client)
    result = client.submit_job(
        cleaned,
        histogram,
        observable=labels[0],
        observables=labels,
        shots=total,
        calibration=calibration,
        hardware_backend=hardware_backend,
        backend_name=backend_name,
        bit_order=to_znepro_bit_order(bit_order),
        timeout_s=timeout_s,
    )
    ems_after = _wallet_ems(client)
    return SeleneMitigation(
        counts=histogram,
        qasm=cleaned,
        shots=total,
        observable=labels[0],
        observables=tuple(labels),
        estimate_ems=quoted,
        bit_order=canonical_bit_order(bit_order),
        result=result,
        ems_before=ems_before,
        ems_after=ems_after,
    )
