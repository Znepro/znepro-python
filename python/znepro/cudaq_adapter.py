"""NVIDIA CUDA-Q histogram adapter.

``cudaq.sample`` bitstrings are ``q0_left``: ``bitstring[0]`` is ``q[0]`` and
``bitstring[i]`` is ``q[i]``. A Pauli such as ``"ZZIII"`` uses that same index,
so the first character is qubit 0. Qiskit ``get_counts()`` is the opposite
order and is not applied here. One histogram is one ticket.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any

_QREG = re.compile(r"qreg\s+([A-Za-z_]\w*)\s*\[\s*(\d+)\s*\]", re.IGNORECASE)
_CREG = re.compile(r"creg\s+([A-Za-z_]\w*)\s*\[\s*(\d+)\s*\]", re.IGNORECASE)
_MEASURE = re.compile(r"\bmeasure\b", re.IGNORECASE)
_HEADER = re.compile(r"OPENQASM\s+2", re.IGNORECASE)


def _cudaq_module():
    try:
        import cudaq
    except ImportError as exc:
        raise ImportError(
            "CUDA-Q is optional. Install it with: pip install \"znepro[cudaq]\""
        ) from exc
    return cudaq


def _bitstring(key: object) -> str:
    if isinstance(key, (bytes, bytearray)):
        key = key.decode()
    if isinstance(key, (list, tuple)):
        text = "".join(str(int(bit)) for bit in key)
    else:
        text = "".join(str(key).split())
    if not text or any(mark not in "01" for mark in text):
        raise ValueError(f"invalid CUDA-Q shot key {key!r}")
    return text


def _pairs_to_counts(pairs: object) -> dict[str, int] | None:
    try:
        rows = list(pairs)  # type: ignore[arg-type]
    except TypeError:
        return None
    if not rows:
        return {}
    counts: dict[str, int] = {}
    for row in rows:
        if not isinstance(row, tuple) or len(row) != 2:
            return None
        key, value = row
        bitstring = _bitstring(key)
        counts[bitstring] = counts.get(bitstring, 0) + int(value)
    return counts


def _nonempty_counts(pairs: object) -> dict[str, int] | None:
    counts = _pairs_to_counts(pairs)
    if not counts:
        return None
    return counts


def counts_from_cudaq(sample_result: object) -> dict[str, int]:
    """Read a ``cudaq.SampleResult`` or a ``dict[str, int]`` as ``q0_left`` counts.

    A plain dict is used as given. A ``SampleResult`` is read from ``items()``
    or ``to_map()`` on the global register (``__global__``), which is the joint
    bitstring. Keys are not reversed.
    """
    if isinstance(sample_result, Mapping):
        counts = _pairs_to_counts(sample_result.items())
        if counts is None:
            raise ValueError("counts histogram must map bitstrings to shot totals")
        if not counts:
            raise ValueError("counts histogram must be non-empty")
        return counts
    to_map = getattr(sample_result, "to_map", None)
    if callable(to_map):
        try:
            mapped = to_map()
        except TypeError:
            mapped = None
        if isinstance(mapped, Mapping):
            counts = _nonempty_counts(mapped.items())
            if counts:
                return counts
    items = getattr(sample_result, "items", None)
    if callable(items):
        counts = _nonempty_counts(items())
        if counts:
            return counts
    register_names = getattr(sample_result, "register_names", None)
    if callable(to_map) and callable(register_names):
        names = [str(name) for name in register_names()]
        if "__global__" in names:
            chosen = "__global__"
        elif len(names) == 1:
            chosen = names[0]
        else:
            chosen = None
        if chosen is not None:
            mapped = to_map(chosen)
            if isinstance(mapped, Mapping):
                counts = _nonempty_counts(mapped.items())
                if counts:
                    return counts
    raise TypeError("sample_result must be a counts dict or a cudaq.SampleResult")


def prepare_cudaq_qasm(source: str) -> str:
    """Return OpenQASM 2 with ``qelib1.inc`` and one ``measure`` per qubit.

    ``cudaq.translate(..., format="openqasm2")`` usually already includes both.
    A kernel translation that omitted ``mz`` still needs explicit measures so
    classical bit ``i`` is ``q[i]``.
    """
    if not isinstance(source, str) or not source.strip():
        raise ValueError("OpenQASM text is empty")
    text = source.strip()
    if _HEADER.search(text) is None:
        text = 'OPENQASM 2.0;\ninclude "qelib1.inc";\n' + text
    elif "qelib1.inc" not in text and "stdgates.inc" not in text:
        lines = text.splitlines()
        lines.insert(1, 'include "qelib1.inc";')
        text = "\n".join(lines)
    if _MEASURE.search(text) is None:
        match = _QREG.search(text)
        if match is None:
            raise ValueError("OpenQASM has no qreg and no measure")
        qname, width_text = match.group(1), match.group(2)
        width = int(width_text)
        creg = _CREG.search(text)
        if creg is None:
            text += f"\ncreg c[{width}];"
            cname = "c"
        else:
            cname = creg.group(1)
        measures = "\n".join(
            f"measure {qname}[{index}] -> {cname}[{index}];" for index in range(width)
        )
        text = text.rstrip() + "\n" + measures
    if not text.endswith("\n"):
        text += "\n"
    from znepro._core import canonicalize_qasm

    return canonicalize_qasm(text)


def qasm_from_cudaq(kernel_or_qasm: object, kernel_args: tuple = ()) -> str:
    """Translate a kernel, or sanitize an OpenQASM 2 string."""
    if isinstance(kernel_or_qasm, str):
        return prepare_cudaq_qasm(kernel_or_qasm)
    cudaq = _cudaq_module()
    translated = cudaq.translate(kernel_or_qasm, *kernel_args, format="openqasm2")
    return prepare_cudaq_qasm(str(translated))


def _observable_labels(observable: str | Sequence[str]) -> list[str]:
    if isinstance(observable, str):
        labels = [observable.strip()]
    else:
        labels = [str(item).strip() for item in observable]
    if not labels or any(not label for label in labels):
        raise ValueError("observable list is empty")
    return labels


def mitigate_cudaq(
    kernel_or_qasm: object,
    sample_result: object,
    observable: str | Sequence[str],
    *,
    kernel_args: tuple = (),
    client: Any = None,
    api_key: str | None = None,
    shots: int | None = None,
    calibration: Any = None,
    layout: Any = None,
    hardware_backend: str | None = "cudaq",
    backend_name: str | None = "cudaq",
    timeout_s: float | None = None,
    poll_interval_s: float = 1.0,
) -> Any:
    """Submit one CUDA-Q histogram. Counts stay ``q0_left`` (no Qiskit reversal)."""
    labels = _observable_labels(observable)
    qasm = qasm_from_cudaq(kernel_or_qasm, kernel_args)
    counts = counts_from_cudaq(sample_result)
    total = sum(counts.values())
    if shots is None:
        shots = total
    if client is None:
        import os

        from znepro import ZNEProClient

        key = api_key if api_key is not None else os.environ.get("ZNEPRO_API_KEY")
        if key is None or not str(key).strip():
            raise RuntimeError("ZNEPRO_API_KEY is not set")
        client = ZNEProClient(api_key=str(key).strip(), timeout_s=180.0 if timeout_s is None else timeout_s)
    return client.submit_job(
        qasm,
        counts,
        observable=labels[0],
        observables=None if len(labels) == 1 else labels,
        shots=int(shots),
        calibration=calibration,
        layout=layout,
        hardware_backend=hardware_backend,
        backend_name=backend_name,
        bit_order="q0_left",
        timeout_s=timeout_s,
        poll_interval_s=poll_interval_s,
    )
