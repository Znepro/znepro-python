"""Projective data-syndrome decode for the Steane ``[[7,1,3]]`` code.

Z generators are ``ZZZZIII``, ``IZZIZZI``, and ``IIZZIZZ``. Logical Z is the
parity of all seven data bits. Character ``i`` of a q0-left key is data qubit
``i``. Nonzero syndromes are discarded in postselect mode. Correct mode flips
the single data qubit named by a weight-1 lookup.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass

STEANE_Z_STABILIZERS: tuple[tuple[int, ...], ...] = (
    (0, 1, 2, 3),
    (1, 2, 4, 5),
    (2, 3, 5, 6),
)
_X_ERROR_QUBIT = {1: 0, 3: 1, 7: 2, 5: 3, 2: 4, 6: 5, 4: 6}


def _data_key(bitstring: str, width: int) -> str:
    if len(bitstring) != width or any(bit not in "01" for bit in bitstring):
        raise ValueError(f"expected {width} q0-left bits, got {bitstring!r}")
    return bitstring


def z_syndrome(bitstring: str) -> str:
    """Three-bit Z syndrome. Character 0 is ``ZZZZIII``."""
    bits = _data_key(bitstring, 7)
    characters = []
    for support in STEANE_Z_STABILIZERS:
        parity = sum(int(bits[qubit]) for qubit in support) % 2
        characters.append(str(parity))
    return "".join(characters)


def logical_bit(bitstring: str) -> str:
    """Logical Z outcome, parity of the seven data bits."""
    bits = _data_key(bitstring, 7)
    return "1" if sum(int(bit) for bit in bits) % 2 else "0"


def correct_data_bits(bitstring: str) -> str:
    """Flip the data qubit named by a weight-1 syndrome. Syndrome 0 is unchanged."""
    bits = _data_key(bitstring, 7)
    code = int(z_syndrome(bits)[0]) + 2 * int(z_syndrome(bits)[1]) + 4 * int(z_syndrome(bits)[2])
    if code == 0:
        return bits
    qubit = _X_ERROR_QUBIT[code]
    chars = list(bits)
    chars[qubit] = "0" if chars[qubit] == "1" else "1"
    return "".join(chars)


@dataclass(frozen=True)
class LogicalShotSummary:
    mode: str
    logical_counts: dict[str, int]
    accepted_shots: int
    discarded_shots: int
    raw_logical_expectation: float
    filtered_logical_expectation: float | None


def filter_steane_logical_counts(counts: Mapping[str, int], *, mode: str = "postselect") -> LogicalShotSummary:
    """Collapse 7-bit q0-left data counts to a logical bit."""
    if mode not in {"postselect", "correct"}:
        raise ValueError("mode must be 'postselect' or 'correct'")
    logical: Counter[str] = Counter()
    accepted = 0
    discarded = 0
    raw_signed = 0
    raw_total = 0
    for raw_key, raw_count in counts.items():
        bitstring = _data_key(str(raw_key), 7)
        shots = int(raw_count)
        if shots < 0:
            raise ValueError(f"negative count for {raw_key!r}")
        syndrome = z_syndrome(bitstring)
        parity = logical_bit(bitstring) == "1"
        raw_signed += (-1 if parity else 1) * shots
        raw_total += shots
        if mode == "postselect" and syndrome != "000":
            discarded += shots
            continue
        decoded = logical_bit(correct_data_bits(bitstring) if mode == "correct" else bitstring)
        logical[decoded] += shots
        accepted += shots
    if raw_total == 0:
        raise ValueError("counts histogram is empty")
    kept = {bit: int(logical[bit]) for bit in ("0", "1") if logical[bit]}
    filtered = None
    if accepted:
        filtered = (int(logical.get("0", 0)) - int(logical.get("1", 0))) / accepted
    return LogicalShotSummary(
        mode=mode,
        logical_counts=kept,
        accepted_shots=accepted,
        discarded_shots=discarded,
        raw_logical_expectation=raw_signed / raw_total,
        filtered_logical_expectation=filtered,
    )


@dataclass(frozen=True)
class SteaneTfimSummary:
    logical_counts: dict[str, int]
    accepted_shots: int
    discarded_shots: int
    unfiltered_z1: float
    filtered_z1: float | None


def filter_steane_tfim_counts(counts: Mapping[str, int]) -> SteaneTfimSummary:
    """Post-select two 7-qubit blocks packed as 14 q0-left bits.

    A shot is kept only when both Z syndromes are ``000``. ``filtered_z1`` is
    the parity of the second block on the kept shots.
    """
    logical = {"00": 0, "01": 0, "10": 0, "11": 0}
    accepted = 0
    discarded = 0
    raw_signed = 0
    kept_signed = 0
    total = 0
    for key, count in counts.items():
        bits = _data_key(str(key), 14)
        shots = int(count)
        if shots < 0:
            raise ValueError(f"negative count for {key!r}")
        total += shots
        pair = logical_bit(bits[:7]) + logical_bit(bits[7:])
        sign = 1 if pair[1] == "0" else -1
        raw_signed += sign * shots
        if z_syndrome(bits[:7]) != "000" or z_syndrome(bits[7:]) != "000":
            discarded += shots
            continue
        logical[pair] += shots
        accepted += shots
        kept_signed += sign * shots
    if total == 0:
        raise ValueError("counts histogram sums to zero")
    packed = {key: value for key, value in logical.items() if value}
    filtered = None if accepted == 0 else kept_signed / accepted
    return SteaneTfimSummary(
        logical_counts=packed,
        accepted_shots=accepted,
        discarded_shots=discarded,
        unfiltered_z1=raw_signed / total,
        filtered_z1=filtered,
    )
