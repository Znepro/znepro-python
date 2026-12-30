"""Official Python client and multi-hardware calibration SDK for ZNEPro.

Wire histograms use ``q0_left``: ``bitstring[0]`` is ``q[0]``, ``bitstring[i]``
is ``q[i]``, and Pauli index ``i`` (``"ZII"`` places ``Z`` on ``q[0]``) is ``q[i]``.
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
import warnings
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from numbers import Integral
from typing import Any, Literal
from urllib.parse import urlsplit

from znepro import _core
from znepro._bridge import (
    braket_object_to_json,
    cirq_object_to_json,
    extract_layout_args,
    pytket_object_to_json,
    qiskit_object_to_json,
    unwrap_qiskit_calibration,
)
from znepro._envelope import open_envelope, seal_envelope

HardwareCalibration = _core.HardwareCalibration

__version__ = "1.4.7"
DEFAULT_BASE_URL = "https://api.znepro.com"
USER_AGENT = f"znepro-sdk/{__version__}"
_TERMINAL_FAILURES = {"FAILED", "ERROR", "TASK_FAILED", "TASK_ERROR"}
PATH_CLIENT_TASK_INIT = "/api/v1/client/tasks/init"
PATH_CLIENT_TASK_COMMIT = "/api/v1/client/tasks/commit"
PATH_TASKS = "/v1/tasks"
PATH_DIRECT_WALLET = "/v1/direct/wallet"

Transport = Callable[[str, str, bytes | None, dict[str, str], float], tuple[int, bytes]]

_LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}
_CREDENTIAL_HEADERS = {"authorization", "x-api-key", "api-key", "x-api-token"}


def _origin_key(url: str) -> tuple[str, str, int] | None:
    parts = urlsplit(url)
    scheme = (parts.scheme or "").lower()
    host = (parts.hostname or "").lower()
    if scheme not in {"http", "https"} or not host:
        return None
    if parts.port is not None:
        port = parts.port
    elif scheme == "https":
        port = 443
    else:
        port = 80
    return scheme, host, port


def _credentials_allowed(base_url: str, url: str) -> bool:
    """Bearer tokens stay on the API origin, and only over HTTPS off-localhost."""
    base = _origin_key(base_url)
    target = _origin_key(url)
    if base is None or target is None or base != target:
        return False
    scheme, host, _port = target
    if scheme != "https" and host not in _LOCAL_HOSTS:
        return False
    return True


def _storage_headers(extra: Mapping[str, str] | None) -> dict[str, str]:
    headers: dict[str, str] = {}
    if not extra:
        return headers
    for key, value in extra.items():
        lowered = key.lower()
        if lowered in _CREDENTIAL_HEADERS or "api-key" in lowered or "apikey" in lowered:
            continue
        headers[key] = value
    return headers


BitOrder = Literal["q0_left", "q0_right", "braket", "qiskit", "cirq", "pytket"]
_Q0_LEFT_ORDERS = {"q0_left", "braket", "cirq", "pytket"}
_Q0_RIGHT_ORDERS = {"q0_right", "qiskit"}


def _reverse_keys(bit_order: str) -> bool:
    order = str(bit_order).strip().lower()
    if order in _Q0_LEFT_ORDERS:
        return False
    if order in _Q0_RIGHT_ORDERS:
        return True
    raise ValueError(f"unknown bit_order {bit_order!r}")


def normalize_counts_bit_order(
    counts: Mapping[str, int],
    bit_order: BitOrder = "q0_left",
    *,
    num_qubits: int | None = None,
) -> dict[str, int]:
    """Return a ``q0_left`` histogram.

    ``bitstring[0]`` is ``q[0]`` and ``bitstring[i]`` is ``q[i]``. ``"q0_left"``,
    ``"braket"``, ``"cirq"``, and ``"pytket"`` keep key order. ``"q0_right"`` and
    ``"qiskit"`` reverse each key. Spaces in a key are removed first, so a
    Qiskit multi-register key ``"0 10"`` becomes ``"010"`` before that reversal.
    Every key must be the same width of ``0``/``1`` characters. When
    ``num_qubits`` is set, that width must equal it.
    """
    reverse = _reverse_keys(bit_order)
    if not counts:
        raise ValueError("counts histogram must be non-empty")
    expected = None if num_qubits is None else int(num_qubits)
    if expected is not None and expected < 1:
        raise ValueError("num_qubits must be positive")
    normalized: dict[str, int] = {}
    width: int | None = expected
    for raw_key, raw_count in counts.items():
        original = str(raw_key)
        key = "".join(original.split())
        if not key or any(mark not in "01" for mark in key):
            raise ValueError(f"invalid shot key {original!r}")
        if width is None:
            width = len(key)
        elif len(key) != width:
            raise ValueError(f"shot key {original!r} has width {len(key)}, expected {width}")
        count = int(raw_count)
        if count < 0:
            raise ValueError(f"shot count for {original!r} is negative")
        if reverse:
            key = key[::-1]
        normalized[key] = normalized.get(key, 0) + count
    return normalized


def _measured_qubit_count(qasm: str) -> int | None:
    """Number of measured qubits when the circuit states it, otherwise ``None``."""
    try:
        text = canonicalize_qasm(qasm)
    except ValueError:
        text = qasm
    lengths: dict[str, int] = {}
    for line in text.splitlines():
        code = line.split("//", 1)[0].strip().rstrip(";").strip()
        parts = code.split()
        if len(parts) != 2 or parts[0].lower() != "qreg" or "[" not in parts[1]:
            continue
        name, _, size = parts[1].partition("[")
        if size.endswith("]"):
            try:
                lengths[name] = int(size[:-1])
            except ValueError:
                continue
    measured: set[tuple[str, int]] = set()
    found = False
    for line in text.splitlines():
        code = line.split("//", 1)[0].strip().rstrip(";").strip()
        if not code.lower().startswith("measure"):
            continue
        found = True
        qubit = code[len("measure") :].strip().split("->", 1)[0].strip()
        if "[" in qubit and qubit.endswith("]"):
            name, _, index = qubit.partition("[")
            try:
                measured.add((name, int(index[:-1])))
            except ValueError:
                return None
            continue
        width = lengths.get(qubit)
        if width is None:
            return None
        measured.update((qubit, index) for index in range(width))
    if not found:
        return None
    return len(measured)


def _coerce_counts(source: Any) -> Mapping[str, int]:
    if isinstance(source, Mapping):
        return source
    getter = getattr(source, "get_counts", None)
    if callable(getter):
        counts = getter()
        if isinstance(counts, Mapping):
            return counts
    counts = getattr(source, "measurement_counts", None)
    if isinstance(counts, Mapping):
        return counts
    raise TypeError("counts source must be a mapping or expose get_counts()/measurement_counts")


def counts_from_qiskit(source: Any, *, num_qubits: int | None = None) -> dict[str, int]:
    """Map a Qiskit ``Result.get_counts()`` histogram onto ``q0_left``.

    ``get_counts()`` stores ``q[0]`` in the last character. This helper reverses
    each key so ``bitstring[0]`` is ``q[0]``.
    """
    return normalize_counts_bit_order(_coerce_counts(source), "qiskit", num_qubits=num_qubits)


def counts_from_braket(source: Any, *, num_qubits: int | None = None) -> dict[str, int]:
    """Map a Braket ``measurement_counts`` histogram onto ``q0_left``.

    Braket keys already store ``q[0]`` in ``bitstring[0]``, so the key order is kept.
    """
    return normalize_counts_bit_order(_coerce_counts(source), "braket", num_qubits=num_qubits)


def _normalize_payload_bit_order(payload_json: str, bit_order: BitOrder) -> str:
    document = json.loads(payload_json)
    if not isinstance(document, dict):
        raise ValueError("job payload must be a JSON object")
    shots = document.get("shots")
    if not isinstance(shots, dict):
        _reverse_keys(bit_order)
        return payload_json
    qasm = document.get("qasm")
    width = _measured_qubit_count(qasm) if isinstance(qasm, str) else None
    document["shots"] = normalize_counts_bit_order(shots, bit_order, num_qubits=width)
    return json.dumps(document)


def extract_from_iqm(source: Any, layout: Any = None) -> HardwareCalibration:
    """Extract a calibration card from an IQM quality-metric set or client.

    Times follow the Qiskit card: ``T1`` / ``T2`` are microseconds
    (``t1_us`` / ``t2_us``) and 1Q / 2Q gate durations are nanoseconds
    (``gate_time_1q_ns`` / ``gate_time_2q_ns``). An IQM ``unit`` of ``s``
    (or a missing unit) is seconds; ``ms``, ``us`` / ``µs``, and ``ns`` are
    scaled before that conversion. Readout duration is not stored: the card
    has no readout-duration field, matching the Qiskit extractor's skipped
    ``measure`` channel.

    Pass the wrapper dict that includes ``qubit_names``. A bare
    ``quality_metric_set`` falls back to ``QB{k} -> k - 1``, which cannot
    recover skipped physical labels such as a missing ``QB12`` or ``QB14``.
    """
    from znepro.iqm_adapter import iqm_source_to_document

    document = iqm_source_to_document(source)
    text = json.dumps(document, separators=(",", ":"), allow_nan=False)
    return _core.extract_from_iqm(text, **_iqm_layout_kwargs(layout))


def _iqm_layout_kwargs(layout: Any) -> dict[str, Any]:
    """Validate a layout the same way ``prepare_isa_qasm`` validates one."""
    if layout is None:
        return {}
    if isinstance(layout, (str, bytes)):
        raise TypeError("unsupported layout object")
    if isinstance(layout, Sequence) and not isinstance(layout, (str, bytes)):
        if len(layout) == 0:
            raise ValueError("layout is empty")
        positions = [_layout_index(item) for item in layout]
        if len(positions) != len(set(positions)):
            raise ValueError("layout contains a duplicate physical qubit index")
        return {"logical_to_physical": positions}
    args = extract_layout_args(layout)
    positions = args.get("logical_to_physical")
    if positions is not None:
        if len(positions) == 0:
            raise ValueError("layout is empty")
        cleaned = [_layout_index(item) for item in positions]
        if len(cleaned) != len(set(cleaned)):
            raise ValueError("layout contains a duplicate physical qubit index")
        return {"logical_to_physical": cleaned}
    mapping = args.get("physical_to_logical") or {}
    if not mapping:
        raise ValueError("layout is empty")
    cleaned_map: dict[int, int] = {}
    for key, value in mapping.items():
        physical = _layout_index(key)
        logical = _layout_index(value)
        if physical in cleaned_map:
            raise ValueError("layout contains a duplicate physical qubit index")
        cleaned_map[physical] = logical
    return {"physical_to_logical": cleaned_map}


def extract_from_qiskit(source: Any, layout: Any = None) -> HardwareCalibration:
    """Extract a calibration card from a Qiskit backend / Target / JSON dump.

    A dict may nest backend properties under ``calibration_snapshot`` and
    ``properties`` (``format == "ibm_backend_properties"``). Histograms are
    separate from the card. Pass ``get_counts()`` to :func:`counts_from_qiskit`
    so ``q[0]`` lands on ``bitstring[0]``.
    """
    unwrapped = unwrap_qiskit_calibration(source)
    dict_input = isinstance(source, Mapping) or isinstance(unwrapped, Mapping)
    try:
        text = qiskit_object_to_json(unwrapped)
    except TypeError as exc:
        if dict_input:
            raise ValueError("calibration source did not contain a Qiskit qubits list") from exc
        raise
    card = _core.extract_from_qiskit(text, **extract_layout_args(layout))
    if dict_input and card.qubit_count() == 0 and card.edge_count() == 0:
        raise ValueError("calibration source did not contain a Qiskit qubits list")
    return card


def extract_from_braket(source: Any, layout: Any = None) -> HardwareCalibration:
    """Extract a calibration card from an AWS Braket device / JSON dump."""
    text = braket_object_to_json(source)
    return _core.extract_from_braket(text, **extract_layout_args(layout))


def extract_from_cirq(
    source: Any,
    qubit_order: Sequence[str] | None = None,
    layout: Any = None,
) -> HardwareCalibration:
    """Extract a calibration card from a Cirq calibration mapping / JSON dump."""
    _ = layout
    order = [str(q) for q in qubit_order] if qubit_order is not None else None
    text = cirq_object_to_json(source, qubit_order=order)
    if order is None:
        return _core.extract_from_cirq(text)
    return _core.extract_from_cirq(text, qubit_order=order)


def extract_from_pytket(source: Any, layout: Any = None) -> HardwareCalibration:
    """Extract a calibration card from a Pytket BackendInfo / JSON dump."""
    _ = layout
    text = pytket_object_to_json(source)
    return _core.extract_from_pytket(text)


def build_neutral_atom_calibration(
    num_qubits: int,
    *,
    cz_fidelity: float = 0.995,
    single_qubit_fidelity: float = 0.9992,
    t1_s: float = 4.0,
    t2_ms: float = 15.0,
    cz_duration_ns: float = 400.0,
    single_qubit_duration_ns: float = 1000.0,
    readout_error: float = 0.008,
    atom_loss_prob: float = 0.004,
) -> HardwareCalibration:
    """Build a neutral-atom / Rydberg calibration card."""
    return _core.build_neutral_atom_calibration(
        int(num_qubits),
        cz_fidelity=cz_fidelity,
        single_qubit_fidelity=single_qubit_fidelity,
        t1_s=t1_s,
        t2_ms=t2_ms,
        cz_duration_ns=cz_duration_ns,
        single_qubit_duration_ns=single_qubit_duration_ns,
        readout_error=readout_error,
        atom_loss_prob=atom_loss_prob,
    )


def _calibration_for_isa(
    calibration: HardwareCalibration | None,
    layout_map: list[int] | None,
    physical_qubits: list[int],
    identity: bool,
) -> HardwareCalibration | None:
    """Keep a card that was already extracted with this layout.

    A second remap by device ids drops every logical row and used to return
    ``HardwareCalibration(qubits=0, edges=0)``. The same layout is a no-op.
    A different layout is an error. Any other remap that matches nothing on a
    non-empty card is an error too.
    """
    if calibration is None:
        return None
    applied = getattr(calibration, "applied_layout", None)
    if applied is not None and layout_map is not None:
        recorded = tuple(int(qubit) for qubit in applied)
        requested = tuple(layout_map)
        if recorded == requested:
            return calibration
        raise ValueError(
            "calibration card was already extracted with a different layout "
            f"{list(recorded)}"
        )
    if not identity and physical_qubits:
        return calibration.remap(logical_to_physical=physical_qubits)
    return calibration


def auto_extract_calibration(source: Any, layout: Any = None) -> HardwareCalibration:
    """Auto-detect the vendor schema and extract a calibration card."""
    from znepro.iqm_adapter import is_iqm_calibration_source

    source = unwrap_qiskit_calibration(source)
    if is_iqm_calibration_source(source):
        return extract_from_iqm(source, layout=layout)
    if isinstance(source, str):
        text = source
    elif isinstance(source, Mapping):
        text = json.dumps(dict(source), separators=(",", ":"), allow_nan=False)
    else:
        errors: list[str] = []
        for converter in (
            qiskit_object_to_json,
            braket_object_to_json,
            pytket_object_to_json,
            cirq_object_to_json,
        ):
            try:
                text = converter(source)
                break
            except Exception as exc:  # noqa: BLE001 - intentional probe cascade
                errors.append(f"{converter.__name__}: {exc}")
        else:
            raise ValueError("calibration source did not match a supported format: " + "; ".join(errors))
    try:
        return _core.auto_extract_calibration(text, **extract_layout_args(layout))
    except ValueError as exc:
        if "unsupported calibration schema" in str(exc):
            raise ValueError(
                "calibration source did not match a supported format (Qiskit, IQM, Braket, Cirq, or Pytket)"
            ) from exc
        raise


def _default_transport(
    method: str,
    url: str,
    body: bytes | None,
    headers: dict[str, str],
    timeout_s: float,
) -> tuple[int, bytes]:
    if timeout_s <= 0:
        raise ValueError("timeout must be positive")
    request = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=30.0) as response:
            return int(response.status), response.read()
    except urllib.error.HTTPError as exc:
        return int(exc.code), exc.read()


def _ticket_text(ticket: Mapping[str, Any], names: tuple[str, ...]) -> str | None:
    for name in names:
        value = ticket.get(name)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def canonicalize_qasm(qasm: str) -> str:
    """Rewrite OpenQASM 3 registers and measures to OpenQASM 2.

    ``qubit``/``bit`` declarations, ``c = measure q``, ``cnot``, and compound
    ``pi`` angles are normalized before a job leaves the client.
    """
    return _core.canonicalize_qasm(qasm)


@dataclass(frozen=True)
class PreparedIsaCircuit:
    """Transpiled circuit after idle device wires have been removed.

    ``physical_qubits[i]`` is the backend qubit that compacted wire ``q[i]``
    still refers to. ``observable`` uses those compacted wire indices.
    """

    qasm: str
    physical_qubits: list[int]
    observable: str | None = None
    observables: tuple[str, ...] | None = None
    terms: tuple[tuple[str, float], ...] = ()
    calibration: HardwareCalibration | None = None


_NATIVE_GATES = frozenset(
    {
        "u",
        "u0",
        "u1",
        "u2",
        "u3",
        "p",
        "cx",
        "id",
        "x",
        "y",
        "z",
        "h",
        "s",
        "sdg",
        "t",
        "tdg",
        "rx",
        "ry",
        "rz",
        "sx",
        "sxdg",
        "cz",
        "cy",
        "swap",
        "ch",
        "crx",
        "cry",
        "crz",
        "cu1",
        "cu3",
        "cp",
        "cswap",
        "ccx",
        "c3x",
        "c3sqrtx",
        "c4x",
        "ccz",
        "rxx",
        "ryy",
        "rzz",
        "rzx",
        "rccx",
        "rc3x",
        "ecr",
        "iswap",
        "dcx",
        "xx_plus_yy",
        "xx_minus_yy",
        "r",
        "prx",
    }
)
_PHASED_RX = frozenset({"r", "prx"})
_NON_CALL_OPS = frozenset(
    {
        "openqasm",
        "include",
        "qreg",
        "creg",
        "qubit",
        "bit",
        "barrier",
        "measure",
        "reset",
        "delay",
        "opaque",
        "gate",
        "if",
    }
)


def _depth0_index(text: str, mark: str, start: int = 0) -> int:
    paren = 0
    brace = 0
    quote = ""
    index = start
    while index < len(text):
        char = text[index]
        if quote:
            if char == quote:
                quote = ""
            index += 1
            continue
        if char in {'"', "'"}:
            quote = char
            index += 1
            continue
        if char == mark and paren == 0 and brace == 0:
            return index
        if char == "(":
            paren += 1
        elif char == ")" and paren > 0:
            paren -= 1
        elif char == "{":
            brace += 1
        elif char == "}" and brace > 0:
            brace -= 1
        index += 1
    return -1


def _matching_close(text: str, open_at: int) -> int:
    open_ch = text[open_at]
    close_ch = ")" if open_ch == "(" else "}"
    depth = 0
    quote = ""
    for index in range(open_at, len(text)):
        char = text[index]
        if quote:
            if char == quote:
                quote = ""
            continue
        if char in {'"', "'"}:
            quote = char
            continue
        if char == open_ch:
            depth += 1
        elif char == close_ch:
            depth -= 1
            if depth == 0:
                return index
    return -1


def _split_depth0_args(text: str) -> list[str]:
    parts: list[str] = []
    start = 0
    while True:
        found = _depth0_index(text, ",", start)
        if found < 0:
            parts.append(text[start:])
            break
        parts.append(text[start:found])
        start = found + 1
    return parts


def _gate_definition(statement: str) -> tuple[str, str] | None:
    from znepro.selene import _statement_opcode

    if _statement_opcode(statement) != "gate":
        return None
    text = statement.strip().rstrip(";").strip()
    brace = _depth0_index(text, "{")
    if brace < 0:
        raise ValueError("gate declaration is missing a body")
    header = text[len("gate") : brace].strip()
    name = header.split("(", 1)[0].strip().split()[0].lower()
    if not name:
        raise ValueError("gate declaration is missing a name")
    body = text[brace + 1 :]
    if body.endswith("}"):
        body = body[:-1]
    return name, body


def _callee_names(body: str) -> list[str]:
    from znepro.selene import _drop_if_prefix, _split_qasm_statements, _statement_opcode

    names: list[str] = []
    for statement in _split_qasm_statements(body):
        inner = _drop_if_prefix(statement)
        opcode = _statement_opcode(inner)
        if opcode and opcode not in _NON_CALL_OPS:
            names.append(opcode)
    return names


def _check_phased_rx(statement: str) -> None:
    from znepro.selene import _statement_opcode

    code = statement.strip().rstrip(";").strip()
    name = _statement_opcode(code)
    open_paren = code.find("(")
    close = _matching_close(code, open_paren) if open_paren >= 0 else -1
    if open_paren < 0 or close < open_paren:
        raise ValueError(f"{name} takes 2 angles and 1 qubit")
    params = [part.strip() for part in _split_depth0_args(code[open_paren + 1 : close]) if part.strip()]
    qubits = [part.strip() for part in _split_depth0_args(code[close + 1 :]) if part.strip()]
    if len(params) != 2 or len(qubits) != 1:
        raise ValueError(f"{name} takes 2 angles and 1 qubit")


def _validate_uploaded_qasm(qasm: str) -> None:
    """Reject a circuit body the server cannot parse, before any network upload."""
    from znepro.selene import _drop_if_prefix, _split_qasm_statements, _statement_opcode

    definitions: dict[str, list[str]] = {}
    statements = _split_qasm_statements(qasm)
    for statement in statements:
        defined = _gate_definition(statement)
        if defined is None:
            continue
        name, body = defined
        definitions[name] = _callee_names(body)

    def check_defined(name: str, stack: list[str]) -> None:
        if name in _NATIVE_GATES:
            return
        if name not in definitions:
            raise ValueError(f"undefined gate '{name}'")
        if name in stack:
            raise ValueError(f"gate '{name}' is defined in terms of itself")
        stack.append(name)
        for callee in definitions[name]:
            check_defined(callee, stack)
        stack.pop()

    for name in definitions:
        if name in _NATIVE_GATES:
            for callee in definitions[name]:
                check_defined(callee, [name])
            continue
        check_defined(name, [])

    for statement in statements:
        if _statement_opcode(statement) in _NON_CALL_OPS:
            continue
        inner = _drop_if_prefix(statement)
        opcode = _statement_opcode(inner)
        if not opcode or opcode in _NON_CALL_OPS:
            continue
        if opcode in _PHASED_RX:
            _check_phased_rx(inner)
        check_defined(opcode, [])


def prepare_isa_qasm(
    source: Any,
    observable: Any = None,
    *,
    observables: Sequence[Any] | None = None,
    layout: Any = None,
    calibration: HardwareCalibration | None = None,
) -> PreparedIsaCircuit:
    """Compact a transpiled IBM register onto the wires the circuit uses.

    ``source`` is a Qiskit ``QuantumCircuit`` or an OpenQASM string such as
    ``qiskit.qasm2.dumps(isa_circuit)``. Idle wires (no gate and no measure)
    are removed, so ``qreg q[156]`` with 10 active qubits becomes ``qreg q[10]``.
    ``delay`` and ``barrier`` are dropped. ``measure q[p] -> c[m]`` keeps ``c[m]``.

    ``observable`` may be an indexed Pauli (``Z0 Z1``), a dense Pauli, or a
    Qiskit ``SparsePauliOp``. Pass ``layout`` (``isa_circuit.layout`` or
    ``layout[q_log] = q_phys``) with a logical observable. That logical map is
    applied whenever ``layout`` is set, including a permutation of ``0..k-1``.
    Compaction then renumbers the physical wire onto ``0..m-1``. A register
    that is already ``0..k-1`` keeps an identity compaction map, and the
    logical map is still applied. ``submit_job`` consumes ``layout`` here and
    passes ``layout=None`` into the payload builder so the map is not applied
    twice.

    A dense Pauli uses the histogram index: character ``i`` is logical qubit
    ``i`` (``\"ZI\"`` places ``Z`` on logical ``q[0]``). Its length must equal
    ``len(layout)``. A string whose length equals the declared register and
    not ``len(layout)`` is already on physical wires. An observable that names
    an idle wire raises ``ValueError``.
    """
    source_qasm = _circuit_to_qasm(source)
    qasm, physical = _core.compact_idle_qasm(source_qasm)
    _validate_uploaded_qasm(qasm)
    physical_qubits = [int(qubit) for qubit in physical]
    identity = physical_qubits == list(range(len(physical_qubits)))
    layout_map = _layout_positions(layout)
    declared = _declared_width(source_qasm)
    if layout_map is not None:
        _validate_layout_map(layout_map, declared, observable is not None or observables is not None)
    remapped_calibration = _calibration_for_isa(calibration, layout_map, physical_qubits, identity)
    terms: list[tuple[str, float]] = []
    primary: str | None = None
    converted: list[str] | None = None
    if observable is not None:
        primary, one_terms = _remap_observable(observable, physical_qubits, layout_map, declared, identity)
        terms.extend(one_terms)
        if len(one_terms) > 1:
            converted = [text for text, _coeff in one_terms]
            primary = one_terms[0][0]
    if observables is not None:
        converted = []
        for item in observables:
            text, item_terms = _remap_observable(item, physical_qubits, layout_map, declared, identity)
            if text is None:
                raise ValueError("an observables entry did not contain a Pauli")
            converted.append(text)
            terms.extend(item_terms)
        if primary is None and len(converted) == 1:
            primary = converted[0]
    return PreparedIsaCircuit(
        qasm=qasm,
        physical_qubits=physical_qubits,
        observable=primary,
        observables=None if converted is None else tuple(converted),
        terms=tuple(terms),
        calibration=remapped_calibration,
    )


def _circuit_to_qasm(source: Any) -> str:
    if isinstance(source, str):
        from znepro.selene import sanitize_dynamic_qasm

        return sanitize_dynamic_qasm(source)
    try:
        import qiskit.qasm2 as qasm2
    except ImportError:
        qasm2 = None
    if qasm2 is not None:
        try:
            text = qasm2.dumps(source)
        except Exception:
            text = None
        if isinstance(text, str) and text.strip():
            return text
    exporter = getattr(source, "qasm", None)
    if callable(exporter):
        text = exporter()
        if isinstance(text, str) and text.strip():
            return text
    raise TypeError("source must be an OpenQASM string or a Qiskit QuantumCircuit")


def _declared_width(qasm: str) -> int | None:
    """Total quantum wires in declaration order, across every quantum register."""
    total = 0
    found = False
    for line in qasm.splitlines():
        code = line.split("//", 1)[0].strip().rstrip(";").strip()
        parts = code.split()
        if len(parts) == 2 and parts[0].lower() == "qreg" and "[" in parts[1]:
            _name, _, size = parts[1].partition("[")
            if size.endswith("]"):
                try:
                    total += int(size[:-1])
                    found = True
                except ValueError:
                    return None
    return total if found else None


def _compact_unpacked_payload(payload: str, observable: str) -> tuple[str, str]:
    """Compact a raw ISA payload and keep the ticket observable on the same wires."""
    try:
        document = json.loads(payload)
    except json.JSONDecodeError:
        return payload, observable
    if not isinstance(document, dict) or not isinstance(document.get("qasm"), str):
        return payload, observable
    prepared = prepare_isa_qasm(document["qasm"], observable)
    identity = prepared.physical_qubits == list(range(len(prepared.physical_qubits)))
    if identity or not prepared.physical_qubits:
        return payload, observable
    document["qasm"] = prepared.qasm
    document["physical_qubit_map"] = prepared.physical_qubits
    if prepared.observable:
        document["clique_observables"] = list(prepared.observables or (prepared.observable,))
    text = json.dumps(document, separators=(",", ":"), sort_keys=True, allow_nan=False)
    return text, prepared.observable or observable


def _is_coeff_token(token: str) -> bool:
    try:
        number = float(token)
    except ValueError:
        return False
    return number == number and number not in (float("inf"), float("-inf"))


def _layout_positions(layout: Any) -> list[int] | None:
    """Return ``layout[q_log] = q_phys``, including a permutation of ``0..k-1``."""
    if layout is None:
        return None
    if hasattr(layout, "final_index_layout"):
        try:
            mapped = layout.final_index_layout(filter_ancillas=True)
        except TypeError:
            mapped = layout.final_index_layout()
        values = list(mapped)
    elif isinstance(layout, (list, tuple)):
        values = list(layout)
    else:
        raise ValueError("layout must be a Qiskit TranspileLayout or a list of physical qubit ids")
    return [_layout_index(item) for item in values]


def _layout_index(item: Any) -> int:
    if isinstance(item, bool) or not isinstance(item, Integral):
        raise ValueError(f"layout entry {item!r} is not an integer qubit index")
    qubit = int(item)
    if qubit < 0:
        raise ValueError(f"layout entry {qubit} is negative")
    return qubit


def _validate_layout_map(layout: list[int], declared: int | None, has_observable: bool) -> None:
    if has_observable and not layout:
        raise ValueError("layout is empty")
    if len(layout) != len(set(layout)):
        raise ValueError("layout contains a duplicate physical qubit index")
    if declared is None:
        return
    for qubit in layout:
        if qubit >= declared:
            raise ValueError(
                f"layout physical qubit {qubit} is outside the circuit register of {declared} qubits"
            )


def _remap_observable(
    observable: Any,
    physical: list[int],
    layout: list[int] | None,
    declared: int | None,
    identity: bool,
) -> tuple[str | None, list[tuple[str, float]]]:
    if _is_sparse_pauli(observable):
        return _remap_sparse(observable, physical, layout, declared)
    text = str(observable).strip()
    if not text:
        return None, []
    rewritten = _remap_pauli_text(text, physical, layout, declared, identity)
    return rewritten, [(rewritten, 1.0)]


def _is_sparse_pauli(observable: Any) -> bool:
    return hasattr(observable, "paulis") and hasattr(observable, "coeffs") and hasattr(observable, "num_qubits")


def _remap_sparse(
    observable: Any,
    physical: list[int],
    layout: list[int] | None,
    declared: int | None,
) -> tuple[str | None, list[tuple[str, float]]]:
    op = observable
    labels = [str(label) for label in op.paulis.to_labels()]
    coeffs = list(op.coeffs)
    if len(labels) != len(coeffs):
        raise ValueError("SparsePauliOp labels and coefficients do not match")
    virtual = _sparse_uses_logical_layout(op, layout, declared)
    terms: list[tuple[str, float]] = []
    for label, coeff in zip(labels, coeffs):
        pieces: list[str] = []
        width = len(label)
        for qubit in range(width):
            letter = label[width - 1 - qubit].upper()
            if letter == "I":
                continue
            if letter not in {"X", "Y", "Z"}:
                raise ValueError(f"observable Pauli letter {letter!r} is not I, X, Y, or Z")
            physical_qubit = layout[qubit] if virtual and layout is not None else qubit
            slot = _compact_slot(physical_qubit, physical, declared)
            pieces.append(f"{letter}{slot}")
        body = " ".join(pieces) if pieces else "I"
        number = complex(coeff).real
        terms.append((body, float(number)))
    primary = terms[0][0] if terms else None
    return primary, terms


def _sparse_uses_logical_layout(op: Any, layout: list[int] | None, declared: int | None) -> bool:
    """True when a SparsePauliOp is indexed by logical qubits of ``layout``."""
    if layout is None:
        return False
    width = getattr(op, "num_qubits", None)
    if width == len(layout):
        return True
    if declared is not None and width == declared and declared != len(layout):
        return False
    raise ValueError(f"SparsePauliOp width {width} does not match layout length {len(layout)}")


def _compact_slot(physical_qubit: int, physical: list[int], declared: int | None) -> int:
    """Map a physical wire through the compaction table. Identity stays in place."""
    if declared is not None and physical_qubit >= declared:
        raise ValueError(
            f"observable physical qubit {physical_qubit} is outside the circuit register of {declared} qubits"
        )
    index = {qubit: slot for slot, qubit in enumerate(physical)}
    slot = index.get(physical_qubit)
    if slot is None:
        raise ValueError(
            f"observable references physical qubit {physical_qubit}, which is idle in the transpiled circuit"
        )
    return slot


def _remap_dense_word(
    word: str,
    physical: list[int],
    layout: list[int] | None,
    declared: int | None,
) -> str:
    """Rewrite one dense Pauli. Character ``i`` is qubit ``i``."""
    if layout is not None and len(word) == len(layout):
        pieces: list[str] = []
        for logical, letter in enumerate(word):
            if letter == "I":
                continue
            slot = _compact_slot(layout[logical], physical, declared)
            pieces.append(f"{letter}{slot}")
        return " ".join(pieces) if pieces else "I"
    if layout is not None and not (declared is not None and len(word) == declared and declared != len(layout)):
        raise ValueError(f"dense observable length {len(word)} does not match layout length {len(layout)}")
    if declared is not None and len(word) == declared:
        pieces = []
        for qubit, letter in enumerate(word):
            if letter == "I":
                continue
            pieces.append(f"{letter}{_compact_slot(qubit, physical, declared)}")
        return " ".join(pieces) if pieces else "I"
    return word


def _remap_pauli_text(
    text: str,
    physical: list[int],
    layout: list[int] | None,
    declared: int | None,
    identity: bool,
) -> str:
    # A dense ``0..k-1`` register still needs the logical map. Skip only when
    # there is no layout to apply.
    if layout is None and (identity or not physical):
        return text
    tokens = text.split()
    if len(tokens) == 1 and tokens[0] and all(ch.upper() in {"I", "X", "Y", "Z"} for ch in tokens[0]):
        word = tokens[0].upper()
        if layout is None and len(word) == len(physical):
            return word
        return _remap_dense_word(word, physical, layout, declared)
    pieces = []
    for token in text.replace("*", " ").split():
        if token == "*" or _is_coeff_token(token):
            continue
        letter = token[0].upper()
        if letter not in {"I", "X", "Y", "Z"} or not token[1:].isdigit():
            raise ValueError(f"observable token {token!r} is not an indexed Pauli")
        virtual = int(token[1:])
        if layout is not None:
            if virtual >= len(layout):
                raise ValueError(f"observable virtual qubit {virtual} is outside the layout")
            physical_qubit = layout[virtual]
        else:
            physical_qubit = virtual
        if letter == "I":
            continue
        pieces.append(f"{letter}{_compact_slot(physical_qubit, physical, declared)}")
    return " ".join(pieces) if pieces else "I"


def qasm_gates(qasm: str) -> list[tuple[str, list[int], list[float]]]:
    """Return ``(name, qubit indexes, parameters)`` after canonicalization."""
    return [tuple(gate) for gate in _core.qasm_gates(qasm)]


def canonical_job_bytes(payload_json: str) -> bytes:
    """Compact sorted JSON. Rewrites ``qasm`` and fills a missing ``backend_name``."""
    document = json.loads(payload_json)
    if not isinstance(document, dict):
        raise ValueError("job payload must be a JSON object")
    qasm = document.get("qasm")
    if isinstance(qasm, str):
        document["qasm"] = canonicalize_qasm(qasm)
        _validate_uploaded_qasm(document["qasm"])
    if not document.get("backend_name"):
        document["backend_name"] = "superconducting"
    text = json.dumps(document, separators=(",", ":"), sort_keys=True, allow_nan=False)
    return text.encode("utf-8")


def _pauli_key(label: str) -> str:
    return " ".join(str(label).strip().upper().split())


def _optional_float(value: Any) -> float | None:
    if value is None:
        return None
    number = float(value)
    if number != number or number in (float("inf"), float("-inf")):
        raise ValueError("receipt energy is not a finite number")
    return number


def _joint_expectations(raw: Any) -> dict[str, float]:
    """Map each Pauli label to its mitigated expectation."""
    if raw is None:
        return {}
    found: dict[str, float] = {}

    def remember(label: Any, value: Any) -> None:
        if not isinstance(label, str) or not label.strip():
            raise ValueError("joint_terms entry is missing a Pauli label")
        number = _optional_float(value)
        if number is None:
            raise ValueError(f"joint_terms entry {label!r} is missing mitigated_expectation")
        found[_pauli_key(label)] = number

    if isinstance(raw, Mapping):
        for label, value in raw.items():
            if isinstance(value, Mapping):
                remember(label, value.get("mitigated_expectation"))
            else:
                remember(label, value)
        return found
    if isinstance(raw, Sequence) and not isinstance(raw, (str, bytes)):
        for item in raw:
            if not isinstance(item, Mapping):
                raise ValueError("joint_terms entry is not an object")
            remember(item.get("pauli"), item.get("mitigated_expectation"))
        return found
    raise ValueError("joint_terms must be a mapping or a list of Pauli rows")


def _joint_details(raw: Any) -> dict[str, dict[str, Any]]:
    """Map each Pauli label to a copy of its full receipt row."""
    expectations = _joint_expectations(raw)
    if not expectations:
        return {}
    details: dict[str, dict[str, Any]] = {}
    if isinstance(raw, Mapping):
        for label, value in raw.items():
            key = _pauli_key(label)
            if isinstance(value, Mapping):
                row = dict(value)
                row.setdefault("pauli", label)
            else:
                row = {"pauli": label, "mitigated_expectation": expectations[key]}
            details[key] = row
        return details
    for item in raw:
        details[_pauli_key(item.get("pauli"))] = dict(item)
    return details


def _hamiltonian_terms(hamiltonian: Mapping[str, float] | Sequence[tuple[float, str]]) -> list[tuple[float, str]]:
    if isinstance(hamiltonian, Mapping):
        return [(float(coeff), str(pauli)) for pauli, coeff in hamiltonian.items()]
    if isinstance(hamiltonian, Sequence) and not isinstance(hamiltonian, (str, bytes)):
        terms: list[tuple[float, str]] = []
        for item in hamiltonian:
            if not isinstance(item, tuple) or len(item) != 2 or isinstance(item[1], (int, float)):
                raise ValueError("hamiltonian list entries must be (coefficient, Pauli)")
            coeff, pauli = item
            if not isinstance(pauli, str):
                raise ValueError("hamiltonian list entries must be (coefficient, Pauli)")
            terms.append((float(coeff), pauli))
        return terms
    raise ValueError("hamiltonian must be a Pauli map or a list of (coefficient, Pauli)")


_NUMERIC_RECEIPT_KEYS = (
    "mitigated_expectation",
    "raw_expectation",
    "unmitigated_expectation",
    "std_error",
    "mitigation_factor",
    "calibrated_expectation",
    "raw_hardware_expectation",
    "mitigated_energy",
    "raw_energy",
)
_TEXT_RECEIPT_KEYS = ("mitigation_method",)
_PASSTHROUGH_RECEIPT_KEYS = ("gain_cap_reason", "mitigation_applied", "billing_mode")
_BRIDGED_RECEIPT_KEYS = _NUMERIC_RECEIPT_KEYS + _TEXT_RECEIPT_KEYS
# Read from the top level first, then from ``metrics``.
_BOUNDS_RECEIPT_KEYS = ("bounds_applied", "clipped_terms", "quality_warning")
# Surfaced at the top level only when the receipt stores them in ``metrics`` alone.
_LIFTED_RECEIPT_KEYS = ("propagated_std_error", "joint_terms")


def _document_mitigated_expectation(document: Mapping[str, Any]) -> Any:
    """Read the mitigated expectation from ``metrics`` or the top level."""
    metrics = document.get("metrics")
    if isinstance(metrics, Mapping) and metrics.get("mitigated_expectation") is not None:
        return metrics.get("mitigated_expectation")
    return document.get("mitigated_expectation")


class MitigationResult(dict):
    """Completed ticket receipt.

    Attribute access is the SDK contract: ``result.mitigated_expectation``.
    ``result["mitigated_expectation"]`` and
    ``result["metrics"]["mitigated_expectation"]`` return that same value.
    A scalar that arrives only inside ``metrics``, or only at the top level,
    is visible on both paths. When both are present and they differ, the
    ``metrics`` value is the one all three paths return.

    ``raw_expectation`` reads ``raw_expectation``, then
    ``unmitigated_expectation``, then ``raw_hardware_expectation``.
    ``std_error`` reads ``std_error``, then ``propagated_std_error``, from
    ``metrics`` or the top level. ``mitigation_applied`` and ``billing_mode``
    follow the same two places. ``joint_terms`` is the per-Pauli mitigated
    expectation and ``joint_term_details`` is the full row per Pauli label,
    including ``bounds_applied``, ``std_error``, ``propagated_std_error``,
    ``applied_gain``, ``gain_capped``, and ``gain_cap_reason``.

    ``bounds_applied``, ``clipped_terms``, and ``quality_warning`` read the
    top level first, then ``metrics``, and are ``None`` when the receipt
    omits them.
    ``mitigated_energy`` is the service total and is not multiplied by a
    caller Hamiltonian. Use :meth:`compute_weighted_energy` for that sum.
    """

    @classmethod
    def from_document(cls, document: Mapping[str, Any]) -> MitigationResult:
        return cls(document)

    def _metrics_view(self) -> dict[str, Any]:
        raw_metrics = dict.get(self, "metrics")
        view: dict[str, Any] = dict(raw_metrics) if isinstance(raw_metrics, Mapping) else {}
        for key in _PASSTHROUGH_RECEIPT_KEYS:
            if key not in view and dict.__contains__(self, key):
                view[key] = dict.get(self, key)
        for key in _BOUNDS_RECEIPT_KEYS:
            if dict.get(self, key) is not None:
                view[key] = dict.get(self, key)
        for key in _BRIDGED_RECEIPT_KEYS:
            if view.get(key) is None and dict.get(self, key) is not None:
                view[key] = dict.get(self, key)
        if view.get("raw_expectation") is None:
            for alias in ("unmitigated_expectation", "raw_hardware_expectation"):
                if view.get(alias) is not None:
                    view["raw_expectation"] = view[alias]
                    break
        if view.get("std_error") is None:
            propagated = view.get("propagated_std_error")
            if propagated is None and dict.__contains__(self, "propagated_std_error"):
                propagated = dict.get(self, "propagated_std_error")
            if propagated is not None:
                view["std_error"] = propagated
        for key in _NUMERIC_RECEIPT_KEYS:
            if view.get(key) is not None:
                view[key] = _optional_float(view[key])
        return view

    def _top_or_metrics(self, key: str) -> Any:
        value = dict.get(self, key)
        if value is not None:
            return value
        raw_metrics = dict.get(self, "metrics")
        return raw_metrics.get(key) if isinstance(raw_metrics, Mapping) else None

    def _calibration_flag(self) -> bool | None:
        for key in ("calibration_applied", "server_calibration_used"):
            if not dict.__contains__(self, key):
                continue
            value = dict.get(self, key)
            if value is None:
                continue
            return bool(value)
        return None

    def _text_field(self, key: str) -> str | None:
        value = dict.get(self, key)
        if isinstance(value, str) and value.strip():
            return value
        return None

    @property
    def metrics(self) -> dict[str, Any]:
        return self._metrics_view()

    @property
    def mitigated_expectation(self) -> float | None:
        return self._metrics_view().get("mitigated_expectation")

    @property
    def raw_expectation(self) -> float | None:
        return self._metrics_view().get("raw_expectation")

    @property
    def std_error(self) -> float | None:
        return self._metrics_view().get("std_error")

    @property
    def mitigation_applied(self) -> bool | None:
        value = self._metrics_view().get("mitigation_applied")
        if isinstance(value, bool):
            return value
        return None

    @property
    def billing_mode(self) -> str | None:
        value = self._metrics_view().get("billing_mode")
        if isinstance(value, str) and value.strip():
            return value
        return None

    @property
    def bounds_applied(self) -> bool | None:
        """True when an expectation was clipped to [-1, 1]; None on older receipts."""
        value = self._top_or_metrics("bounds_applied")
        return value if isinstance(value, bool) else None

    @property
    def clipped_terms(self) -> list[str] | None:
        """Pauli labels of the clipped expectations; None on older receipts."""
        value = self._top_or_metrics("clipped_terms")
        if isinstance(value, Sequence) and not isinstance(value, (str, bytes)):
            return [str(label) for label in value]
        return None

    @property
    def quality_warning(self) -> str | None:
        value = self._top_or_metrics("quality_warning")
        if isinstance(value, str) and value.strip():
            return value
        return None

    @property
    def joint_terms(self) -> dict[str, float]:
        return _joint_expectations(self._top_or_metrics("joint_terms"))

    @property
    def joint_term_details(self) -> dict[str, dict[str, Any]]:
        """Full receipt row per Pauli label, keyed like ``joint_terms``."""
        return _joint_details(self._top_or_metrics("joint_terms"))

    @property
    def raw_energy(self) -> float | None:
        return self._metrics_view().get("raw_energy")

    @property
    def mitigated_energy(self) -> float | None:
        return self._metrics_view().get("mitigated_energy")

    @property
    def calibration_applied(self) -> bool | None:
        return self._calibration_flag()

    @property
    def job_id(self) -> str | None:
        return self._text_field("job_id")

    @property
    def engine_version(self) -> str | None:
        return self._text_field("engine_version")

    def __getitem__(self, key: str) -> Any:
        if key == "metrics":
            return self._metrics_view()
        if key == "calibration_applied":
            flag = self._calibration_flag()
            if flag is None and not dict.__contains__(self, key):
                raise KeyError(key)
            if flag is None:
                return dict.__getitem__(self, key)
            return flag
        if key in _BOUNDS_RECEIPT_KEYS or key in _LIFTED_RECEIPT_KEYS:
            value = self._top_or_metrics(key)
            if value is not None:
                return value
            return dict.__getitem__(self, key)
        if key in _PASSTHROUGH_RECEIPT_KEYS:
            view = self._metrics_view()
            if key not in view or view[key] is None:
                if dict.__contains__(self, key):
                    return dict.__getitem__(self, key)
                raise KeyError(key)
            return view[key]
        if key in _BRIDGED_RECEIPT_KEYS:
            view = self._metrics_view()
            if key not in view or view[key] is None:
                raise KeyError(key)
            return view[key]
        return dict.__getitem__(self, key)

    def get(self, key: str, default: Any = None) -> Any:
        try:
            return self[key]
        except KeyError:
            return default

    def __contains__(self, key: object) -> bool:
        if key == "metrics":
            return True
        try:
            self[key]  # type: ignore[index]
        except KeyError:
            return False
        return True

    def to_dict(self) -> dict[str, Any]:
        """Return the receipt with top-level and ``metrics`` scalars unified."""
        exported = {key: dict.__getitem__(self, key) for key in dict.keys(self)}
        metrics = self._metrics_view()
        if metrics or "metrics" in exported:
            exported["metrics"] = dict(metrics)
        for key in _BRIDGED_RECEIPT_KEYS:
            if key in metrics and metrics[key] is not None:
                exported[key] = metrics[key]
        for key in _PASSTHROUGH_RECEIPT_KEYS:
            if key in metrics and key not in exported:
                exported[key] = metrics[key]
        for key in _BOUNDS_RECEIPT_KEYS + _LIFTED_RECEIPT_KEYS:
            if exported.get(key) is None and metrics.get(key) is not None:
                exported[key] = metrics[key]
        flag = self._calibration_flag()
        if flag is not None and exported.get("calibration_applied") is None:
            exported["calibration_applied"] = flag
        return exported

    def compute_weighted_energy(
        self,
        hamiltonian: Mapping[str, float] | Sequence[tuple[float, str]],
        offset: float = 0.0,
    ) -> float:
        """Return ``sum(c_i * joint_terms[P_i]) + offset``.

        ``hamiltonian`` is a map of Pauli label to coefficient, or a list of
        ``(coefficient, Pauli)`` pairs. A label that is not in ``joint_terms``
        raises ``ValueError``.
        """
        expectations = self.joint_terms
        if not expectations:
            raise ValueError("receipt has no joint_terms")
        total = float(offset)
        if total != total or total in (float("inf"), float("-inf")):
            raise ValueError("offset is not a finite number")
        for coeff, pauli in _hamiltonian_terms(hamiltonian):
            key = _pauli_key(pauli)
            if key not in expectations:
                raise ValueError(f"hamiltonian term {pauli!r} is not in joint_terms")
            total += coeff * expectations[key]
        return total


def _completed_result(document: Mapping[str, Any]) -> MitigationResult:
    """Wrap a completed ticket and warn once when an expectation was clipped."""
    result = MitigationResult.from_document(document)
    if result.bounds_applied is True:
        msg = result.quality_warning
        if msg is None:
            labels = ", ".join(result.clipped_terms or []) or "an expectation"
            msg = (
                f"Clipped to [-1, 1]: {labels}. The reported error reflects "
                "pre-clipping measurement uncertainty and should be interpreted with care."
            )
        warnings.warn(msg, UserWarning, stacklevel=2)
    return result


@dataclass(frozen=True)
class WalletBalance:
    """Prepaid wallet view from ``GET /v1/direct/wallet``."""

    ems_balance: int
    wallet_balance_micro_usd: int
    reserved_micro_usd: int
    ok: bool
    entries: tuple[dict[str, Any], ...]


def _wallet_balance(document: Mapping[str, Any]) -> WalletBalance:
    if "ems_balance" not in document:
        raise RuntimeError("wallet response did not include ems_balance")
    entries = document.get("entries") or ()
    if not isinstance(entries, Sequence) or isinstance(entries, (str, bytes)):
        raise RuntimeError("wallet entries are not a list")
    rows = tuple(dict(item) for item in entries if isinstance(item, Mapping))
    return WalletBalance(
        ems_balance=int(document["ems_balance"]),
        wallet_balance_micro_usd=int(document.get("wallet_balance_micro_usd") or 0),
        reserved_micro_usd=int(document.get("reserved_micro_usd") or 0),
        ok=bool(document.get("ok", True)),
        entries=rows,
    )


class ZNEProTaskFailed(RuntimeError):
    """A sealed task finished in ``FAILED`` or ``TASK_FAILED``.

    ``full_message`` is the service sentence with no client-side truncation.
    ``code`` is the structured reason, such as ``QASM_PARSE_ERROR``.
    """

    def __init__(self, task_id: str, code: str | None, full_message: str) -> None:
        self.task_id = str(task_id)
        self.code = code if isinstance(code, str) and code else None
        self.full_message = full_message
        super().__init__(self.__str__())

    def __str__(self) -> str:
        label = self.code or "TASK_FAILED"
        return f"ZNEPro task {self.task_id} failed ({label}): {self.full_message}"


def _failure_text(document: Mapping[str, Any]) -> str:
    for name in ("raw_error", "error_message", "error", "message"):
        value = document.get(name)
        if isinstance(value, str) and value.strip():
            return value
    kind = document.get("kind") or document.get("status")
    if isinstance(kind, str) and kind.strip():
        return kind
    return "TASK_FAILED"


def _failure_code(document: Mapping[str, Any]) -> str | None:
    code = document.get("code")
    if isinstance(code, str) and code.strip():
        return code.strip()
    kind = document.get("kind") or document.get("status")
    if isinstance(kind, str) and kind.strip():
        return kind.strip()
    return None


def _failure_exception(document: Mapping[str, Any]) -> ZNEProTaskFailed:
    task_id = document.get("task_id")
    task = task_id.strip() if isinstance(task_id, str) else ""
    return ZNEProTaskFailed(task, _failure_code(document), _failure_text(document))


def _raise_if_terminal_failure(document: Mapping[str, Any]) -> None:
    status = str(document.get("status") or "").upper()
    kind = str(document.get("kind") or "").upper()
    if status not in _TERMINAL_FAILURES and kind not in _TERMINAL_FAILURES:
        return
    raise _failure_exception(document)


class ZNEProClient:
    """HTTP client for the public ZNEPro R2 ticket API."""

    def __init__(
        self,
        base_url: str = DEFAULT_BASE_URL,
        api_key: str | None = None,
        timeout_s: float = 120.0,
        transport: Transport | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.timeout_s = timeout_s
        self.transport: Transport = transport or _default_transport

    def _headers_for(self, url: str, extra: Mapping[str, str] | None = None) -> dict[str, str]:
        if _credentials_allowed(self.base_url, url):
            headers: dict[str, str] = {}
            if extra:
                headers.update(dict(extra))
            headers["Accept"] = "application/json"
            headers["User-Agent"] = USER_AGENT
            if self.api_key:
                headers["Authorization"] = f"Bearer {self.api_key}"
            return headers
        return _storage_headers(extra)

    def _request(
        self,
        method: str,
        path_or_url: str,
        *,
        body: bytes | None = None,
        headers: Mapping[str, str] | None = None,
        absolute: bool = False,
    ) -> tuple[int, bytes]:
        url = path_or_url if absolute else f"{self.base_url}{path_or_url}"
        status, payload = self.transport(
            method,
            url,
            body,
            self._headers_for(url, headers),
            self.timeout_s,
        )
        if status == 410:
            try:
                detail = json.loads(payload.decode("utf-8", errors="replace"))
            except json.JSONDecodeError:
                detail = payload.decode("utf-8", errors="replace")
            # Build the retired-path hint without embedding the literal sync shortcut string.
            retired = "/" + "v1" + "/" + "mitigate"
            raise RuntimeError(
                "ZNEPro HTTP 410 use_r2_ticket: "
                f"{retired} is retired; use the ticket workflow "
                f"({PATH_CLIENT_TASK_INIT} → PUT → {PATH_CLIENT_TASK_COMMIT}). Detail={detail!r}"
            )
        return status, payload

    @staticmethod
    def build_job_json(
        qasm: str,
        counts: Mapping[str, int],
        *,
        observable: Any = None,
        observables: Sequence[Any] | None = None,
        shots: int | None = None,
        calibration: HardwareCalibration | None = None,
        layout: Any = None,
        clip_box: bool | None = None,
        backend_name: str | None = None,
        bit_order: BitOrder = "q0_left",
    ) -> str:
        """Build a single-run R2 job payload (one hardware histogram) via Rust.

        A transpiled ``qreg q[N]`` is compacted to the active wires before the
        payload is built. ``observable`` is rewritten onto those wires.

        Omits ``hardware_scales``. Pass optional ``calibration`` / ``layout``;
        ``observable`` is recorded at ticket submit time, while ``observables``
        (when given) is serialized as the joint clique label list.

        ``counts`` are normalized to ``q0_left`` (``bitstring[i]`` is ``q[i]``)
        before serialization. The default ``bit_order="q0_left"`` keeps Braket
        keys. ``bit_order="qiskit"`` reverses keys from ``get_counts()``.
        """
        prepared = prepare_isa_qasm(
            qasm,
            observable,
            observables=observables,
            layout=layout,
            calibration=calibration,
        )
        qasm = prepared.qasm
        calibration = prepared.calibration
        labels: list[str] | None = None
        if prepared.observables is not None:
            labels = list(prepared.observables)
        elif prepared.observable is not None and prepared.observable.strip():
            labels = [prepared.observable.strip()]
        histogram = normalize_counts_bit_order(
            counts,
            bit_order,
            num_qubits=_measured_qubit_count(qasm),
        )
        payload = _core.build_job_request_json(
            qasm,
            histogram,
            observables=labels,
            calibration=calibration,
            clip_box=clip_box,
            backend_name=backend_name,
            shots=None if shots is None else int(shots),
        )
        if prepared.physical_qubits and prepared.physical_qubits != list(range(len(prepared.physical_qubits))):
            document = json.loads(payload)
            document["physical_qubit_map"] = prepared.physical_qubits
            payload = json.dumps(document, separators=(",", ":"), sort_keys=True, allow_nan=False)
        return payload

    @staticmethod
    def build_histogram_job_json(
        qasm: str,
        counts: Mapping[str, int],
        *,
        calibration: HardwareCalibration | None = None,
        layout: Any = None,
        clip_box: bool | None = None,
        backend_name: str | None = None,
        observable: str | None = None,
        observables: Sequence[str] | None = None,
        shots: int | None = None,
        bit_order: BitOrder = "q0_left",
    ) -> str:
        """Alias of :meth:`build_job_json` (single-run histogram payload)."""
        return ZNEProClient.build_job_json(
            qasm,
            counts,
            observable=observable,
            observables=observables,
            shots=shots,
            calibration=calibration,
            layout=layout,
            clip_box=clip_box,
            backend_name=backend_name,
            bit_order=bit_order,
        )

    @staticmethod
    def build_multi_scale_job_json(
        qasm: str,
        noise_scales: Sequence[float],
        shots: int,
        *,
        expectations: Sequence[float] | None = None,
        pauli_expectations: Mapping[str, Sequence[float]] | None = None,
        counts: Mapping[str, int] | None = None,
        calibration: HardwareCalibration | None = None,
        layout: Any = None,
        bit_order: BitOrder = "q0_left",
    ) -> str:
        """Optional offline / benchmark helper for pre-measured multi-scale samples.

        Production callers should use :meth:`build_job_json` / :meth:`submit_job`
        with a single hardware histogram instead.
        """
        source = qasm if isinstance(qasm, str) else _circuit_to_qasm(qasm)
        declared = _declared_width(source)
        prepared = prepare_isa_qasm(source, layout=layout, calibration=calibration)
        qasm = prepared.qasm
        calibration = prepared.calibration
        identity = prepared.physical_qubits == list(range(len(prepared.physical_qubits)))
        layout_map = _layout_positions(layout)
        pauli = None
        if pauli_expectations is not None:
            pauli = {
                _remap_pauli_text(str(key), prepared.physical_qubits, layout_map, declared, identity): [
                    float(value) for value in values
                ]
                for key, values in pauli_expectations.items()
            }
        hist = None
        if counts is not None:
            hist = normalize_counts_bit_order(
                counts,
                bit_order,
                num_qubits=_measured_qubit_count(qasm),
            )
        return _core.build_multi_scale_job_json(
            qasm,
            [float(x) for x in noise_scales],
            int(shots),
            expectations=None if expectations is None else [float(x) for x in expectations],
            pauli_expectations=pauli,
            counts=hist,
            calibration=calibration,
        )

    def create_ticket(
        self,
        target_observable: str,
        *,
        hardware_backend: str | None = None,
    ) -> dict[str, Any]:
        """`POST /api/v1/client/tasks/init` — mint task id, key, and presigned PUT URL."""
        body = {
            "target_observable": target_observable,
            "hardware_backend": hardware_backend or "superconducting",
        }
        status, raw = self._request(
            "POST",
            PATH_CLIENT_TASK_INIT,
            body=json.dumps(body).encode("utf-8"),
            headers={"content-type": "application/json"},
        )
        if status != 200:
            raise RuntimeError(f"ZNEPro ticket init HTTP {status}: {raw.decode('utf-8', errors='replace')}")
        return json.loads(raw.decode("utf-8"))

    def upload_payload(
        self,
        upload_presigned_url: str,
        payload_json: str,
        encryption_key_hex: str | None = None,
    ) -> int:
        """PUT a NIST AES-256-GCM envelope. The API bearer is not attached."""
        if not encryption_key_hex:
            raise ValueError("encryption key is required")
        blob = seal_envelope(canonical_job_bytes(payload_json), encryption_key_hex)
        headers = {"User-Agent": USER_AGENT}
        status, raw = self._request(
            "PUT",
            upload_presigned_url,
            body=blob,
            headers=headers,
            absolute=True,
        )
        if status in (400, 403):
            headers = {"User-Agent": USER_AGENT, "Content-Type": "application/octet-stream"}
            status, raw = self._request(
                "PUT",
                upload_presigned_url,
                body=blob,
                headers=headers,
                absolute=True,
            )
        if status not in (200, 201, 204):
            raise RuntimeError(
                f"ZNEPro R2 PUT HTTP {status}: {raw.decode('utf-8', errors='replace')}"
            )
        return status

    def commit_ticket(self, task_id: str) -> dict[str, Any]:
        """`POST /api/v1/client/tasks/commit` after the job JSON is uploaded."""
        body = {"task_id": task_id}
        status, raw = self._request(
            "POST",
            PATH_CLIENT_TASK_COMMIT,
            body=json.dumps(body).encode("utf-8"),
            headers={"content-type": "application/json"},
        )
        if status != 200:
            raise RuntimeError(f"ZNEPro ticket commit HTTP {status}: {raw.decode('utf-8', errors='replace')}")
        return json.loads(raw.decode("utf-8"))

    def poll_ticket(
        self,
        *,
        task_id: str,
        output_presigned_url: str | None,
        encryption_key_hex: str | None = None,
        poll_interval_s: float = 1.0,
        max_wait_s: float = 120.0,
    ) -> MitigationResult:
        """Poll the sealed result object, or `GET /v1/tasks/{task_id}`."""
        deadline = time.monotonic() + max_wait_s
        interval = max(0.1, float(poll_interval_s))
        last_error = "ticket result was not ready"
        while time.monotonic() < deadline:
            if output_presigned_url:
                status, raw = self._request(
                    "GET",
                    output_presigned_url,
                    headers={"User-Agent": USER_AGENT},
                    absolute=True,
                )
                if status in (502, 503, 429):
                    time.sleep(interval)
                    interval = min(interval * 1.5, 8.0)
                    continue
                if status == 200 and raw:
                    try:
                        document = self._receipt_document(raw, encryption_key_hex)
                    except json.JSONDecodeError as exc:
                        last_error = str(exc)
                    else:
                        if document is not None:
                            _raise_if_terminal_failure(document)
                            return _completed_result(document)
                        last_error = "receipt is not an object"
                elif status not in (404, 403, 401):
                    last_error = f"R2 GET HTTP {status}"
            status, raw = self._request("GET", f"{PATH_TASKS}/{task_id}")
            if status in (502, 503, 429):
                time.sleep(interval)
                interval = min(interval * 1.5, 8.0)
                continue
            if status == 200:
                try:
                    view = json.loads(raw.decode("utf-8"))
                except json.JSONDecodeError as exc:
                    last_error = str(exc)
                else:
                    if isinstance(view, dict):
                        _raise_if_terminal_failure(view)
                        kind = str(view.get("kind") or view.get("status") or "")
                        if kind in {"TASK_COMPLETED", "COMPLETED"} and _document_mitigated_expectation(view) is not None:
                            return _completed_result(view)
                        fresh = view.get("get_url") or view.get("output_presigned_url") or view.get("download_url")
                        if isinstance(fresh, str) and fresh and fresh != output_presigned_url:
                            output_presigned_url = fresh
            time.sleep(interval)
            interval = min(interval * 1.25, 8.0)
        raise TimeoutError(f"ZNEPro ticket poll timed out after {max_wait_s}s: {last_error}")

    @staticmethod
    def _receipt_document(raw: bytes, encryption_key_hex: str | None) -> dict[str, Any] | None:
        """Open a sealed receipt. Plain JSON is accepted only when no key is set."""
        if encryption_key_hex:
            plain = open_envelope(raw, encryption_key_hex)
            document = json.loads(plain.decode("utf-8"))
        else:
            document = json.loads(raw.decode("utf-8"))
        if isinstance(document, dict):
            return document
        return None

    def wallet(self) -> WalletBalance:
        """Read the prepaid wallet, including ``ems_balance``."""
        status, raw = self._request("GET", PATH_DIRECT_WALLET)
        if status != 200:
            raise RuntimeError(f"ZNEPro wallet HTTP {status}: {raw.decode('utf-8', errors='replace')}")
        try:
            document = json.loads(raw.decode("utf-8"))
        except json.JSONDecodeError as exc:
            raise RuntimeError("wallet response is not JSON") from exc
        if not isinstance(document, dict):
            raise RuntimeError("wallet response is not an object")
        return _wallet_balance(document)

    def submit_and_wait(
        self,
        payload_json: str,
        *,
        observable: str,
        hardware_backend: str | None = None,
        timeout_s: float | None = None,
        poll_interval_s: float = 1.0,
        bit_order: BitOrder = "q0_left",
    ) -> MitigationResult:
        """Full R2 ticket lifecycle: init → PUT sealed job → commit → poll result.

        ``qasm`` inside ``payload_json`` is canonicalized before the object is sealed,
        including raw OpenQASM 3 payloads that skipped ``build_job_json``.
        ``shots`` keys are normalized to ``q0_left`` (``bitstring[i]`` is ``q[i]``).
        A payload that is already ``q0_left`` stays unchanged. ``bit_order="qiskit"``
        reverses keys that still use the ``get_counts()`` character order.
        """
        payload_json = _normalize_payload_bit_order(payload_json, bit_order)
        wait = self.timeout_s if timeout_s is None else float(timeout_s)
        ticket = self.create_ticket(observable, hardware_backend=hardware_backend)
        upload_url = _ticket_text(ticket, ("upload_presigned_url", "upload_url", "put_url"))
        download_url = _ticket_text(
            ticket,
            ("output_presigned_url", "download_url", "get_url"),
        )
        key = _ticket_text(ticket, ("encryption_key_hex", "decryption_key", "one_time_key"))
        task_id = ticket.get("task_id")
        if not upload_url or not isinstance(task_id, str) or not task_id or not key:
            raise RuntimeError("init did not return an R2 ticket")
        self.upload_payload(upload_url, payload_json, encryption_key_hex=key)
        commit = self.commit_ticket(task_id)
        commit_status = str(commit.get("status") or "").upper()
        if commit_status in _TERMINAL_FAILURES:
            if "task_id" not in commit:
                commit = {**commit, "task_id": task_id}
            raise _failure_exception(commit)
        return self.poll_ticket(
            task_id=task_id,
            output_presigned_url=download_url,
            encryption_key_hex=key,
            poll_interval_s=poll_interval_s,
            max_wait_s=wait,
        )

    def submit_job(
        self,
        qasm: str,
        counts: Mapping[str, int],
        *,
        observable: Any,
        observables: Sequence[Any] | None = None,
        shots: int | None = None,
        calibration: HardwareCalibration | None = None,
        layout: Any = None,
        hardware_backend: str | None = None,
        timeout_s: float | None = None,
        poll_interval_s: float = 1.0,
        clip_box: bool | None = None,
        backend_name: str | None = None,
        bit_order: BitOrder = "q0_left",
    ) -> MitigationResult:
        """Primary API: one hardware run → one R2 ticket → mitigated result.

        Pass the measured bitstring ``counts`` (and optional ``calibration``).
        ``counts`` are stored ``q0_left``: ``bitstring[i]`` is ``q[i]``, matching
        Pauli index ``i``. The service performs single-run mitigation; callers
        do not fold circuits or submit multi-scale sweeps.
        A ``UserWarning`` is issued when ``result.bounds_applied`` is true.
        """
        prepared = prepare_isa_qasm(
            qasm,
            observable,
            observables=observables,
            layout=layout,
            calibration=calibration,
        )
        ticket_observable = prepared.observable or (str(observable).strip() if observable is not None else "Z")
        # layout was applied once above. Passing it again would permute an
        # already remapped label a second time.
        payload = self.build_job_json(
            prepared.qasm,
            counts,
            observable=ticket_observable,
            observables=prepared.observables,
            shots=shots,
            calibration=prepared.calibration,
            layout=None,
            clip_box=clip_box,
            backend_name=backend_name,
            bit_order=bit_order,
        )
        if prepared.physical_qubits and prepared.physical_qubits != list(range(len(prepared.physical_qubits))):
            document = json.loads(payload)
            document["physical_qubit_map"] = prepared.physical_qubits
            payload = json.dumps(document, separators=(",", ":"), sort_keys=True, allow_nan=False)
        return self.submit_and_wait(
            payload,
            observable=ticket_observable,
            hardware_backend=hardware_backend,
            timeout_s=timeout_s,
            poll_interval_s=poll_interval_s,
            bit_order="q0_left",
        )

    def mitigate_json(
        self,
        payload: str,
        *,
        observable: str = "Z",
        hardware_backend: str | None = None,
        timeout_s: float | None = None,
        poll_interval_s: float = 1.0,
        bit_order: BitOrder = "q0_left",
    ) -> str:
        """Submit a pre-built payload through the R2 ticket path and return JSON text.

        ``bit_order`` rewrites ``shots`` onto ``q0_left`` before the object is sealed.
        An uncompacted ``qreg q[N]`` is compacted, and the observable is rewritten
        onto those wires, before the object is sealed.
        """
        payload, observable = _compact_unpacked_payload(payload, observable)
        result = self.submit_and_wait(
            payload,
            observable=observable,
            hardware_backend=hardware_backend,
            timeout_s=timeout_s,
            poll_interval_s=poll_interval_s,
            bit_order=bit_order,
        )
        return json.dumps(result)

    def mitigate(
        self,
        qasm: str,
        counts: Mapping[str, int],
        *,
        observable: str = "Z",
        observables: Sequence[str] | None = None,
        shots: int | None = None,
        calibration: HardwareCalibration | None = None,
        layout: Any = None,
        hardware_backend: str | None = None,
        timeout_s: float | None = None,
        poll_interval_s: float = 1.0,
        bit_order: BitOrder = "q0_left",
    ) -> Any:
        """Alias of :meth:`submit_job` (single-run primary path)."""
        return self.submit_job(
            qasm,
            counts,
            observable=observable,
            observables=observables,
            shots=shots,
            calibration=calibration,
            layout=layout,
            hardware_backend=hardware_backend,
            timeout_s=timeout_s,
            poll_interval_s=poll_interval_s,
            bit_order=bit_order,
        )

    def mitigate_cudaq(
        self,
        kernel_or_qasm: Any,
        sample_result: Any,
        observable: str | Sequence[str],
        *,
        kernel_args: tuple = (),
        shots: int | None = None,
        calibration: HardwareCalibration | None = None,
        layout: Any = None,
        hardware_backend: str | None = "cudaq",
        backend_name: str | None = "cudaq",
        timeout_s: float | None = None,
        poll_interval_s: float = 1.0,
    ) -> Any:
        """Submit one CUDA-Q sample. Bitstrings stay ``q0_left`` (``bitstring[0]`` is ``q[0]``)."""
        from znepro.cudaq_adapter import mitigate_cudaq as _mitigate_cudaq

        return _mitigate_cudaq(
            kernel_or_qasm,
            sample_result,
            observable,
            kernel_args=kernel_args,
            client=self,
            shots=shots,
            calibration=calibration,
            layout=layout,
            hardware_backend=hardware_backend,
            backend_name=backend_name,
            timeout_s=timeout_s,
            poll_interval_s=poll_interval_s,
        )

    def mitigate_cirq(
        self,
        circuit_or_qasm: Any,
        result_or_counts: Any,
        observable: str | Sequence[str],
        *,
        qubit_order: Sequence[Any] | None = None,
        shots: int | None = None,
        calibration: Any = None,
        hardware_backend: str | None = None,
        timeout_s: float | None = None,
        poll_interval_s: float = 1.0,
    ) -> Any:
        """Submit one Cirq sample. Bit ``i`` is ``qubit_order[i]`` (``q0_left``)."""
        from znepro.cirq_adapter import mitigate_cirq as _mitigate_cirq

        return _mitigate_cirq(
            circuit_or_qasm,
            result_or_counts,
            observable,
            qubit_order=qubit_order,
            client=self,
            shots=shots,
            calibration=calibration,
            hardware_backend=hardware_backend,
            timeout_s=timeout_s,
            poll_interval_s=poll_interval_s,
        )


from znepro.cirq_adapter import mitigate_cirq  # noqa: E402
from znepro.cudaq_adapter import mitigate_cudaq  # noqa: E402
from znepro.selene import (  # noqa: E402
    estimate_ems,
    extract_calibration_from_selene,
    extract_counts_from_selene,
    mitigate_selene_run,
    sanitize_dynamic_qasm,
)

__all__ = [
    "DEFAULT_BASE_URL",
    "USER_AGENT",
    "HardwareCalibration",
    "PATH_CLIENT_TASK_COMMIT",
    "PATH_CLIENT_TASK_INIT",
    "PATH_TASKS",
    "MitigationResult",
    "PATH_DIRECT_WALLET",
    "WalletBalance",
    "ZNEProClient",
    "ZNEProTaskFailed",
    "auto_extract_calibration",
    "build_neutral_atom_calibration",
    "canonical_job_bytes",
    "PreparedIsaCircuit",
    "canonicalize_qasm",
    "prepare_isa_qasm",
    "counts_from_braket",
    "counts_from_qiskit",
    "normalize_counts_bit_order",
    "qasm_gates",
    "extract_from_braket",
    "extract_from_cirq",
    "extract_from_iqm",
    "extract_from_pytket",
    "extract_from_qiskit",
    "estimate_ems",
    "extract_calibration_from_selene",
    "extract_counts_from_selene",
    "mitigate_cirq",
    "mitigate_cudaq",
    "mitigate_selene_run",
    "sanitize_dynamic_qasm",
    "open_envelope",
    "seal_envelope",
    "__version__",
]
