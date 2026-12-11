"""4-qubit Jordan-Wigner H2 at 0.735 Å. The 15 Pauli terms are inlined.

No external chemistry package. Ten Z terms share one histogram ticket, so
``estimate_ems(8000, 10)`` is 8100.
"""

from __future__ import annotations

import cmath
import importlib.util
import math
import signal
import sys
import tempfile
from pathlib import Path

from znepro import estimate_ems, extract_calibration_from_selene, extract_counts_from_selene, mitigate_selene_run

TERMS = {
    "I": -0.05962058276034765,
    "Z0": 0.1757594291831968,
    "Z1": 0.17575942918319679,
    "Z0 Z1": 0.17001546439603182,
    "X0 Y1 Y2 X3": 0.044917169890753894,
    "X0 X1 Y2 Y3": -0.044917169890753894,
    "Y0 Y1 X2 X3": -0.044917169890753894,
    "Y0 X1 X2 Y3": 0.044917169890753894,
    "Z2": -0.23667117678035537,
    "Z0 Z2": 0.12222714936261826,
    "Z1 Z2": 0.16714431925337217,
    "Z3": -0.23667117678035543,
    "Z0 Z3": 0.16714431925337217,
    "Z1 Z3": 0.12222714936261826,
    "Z2 Z3": 0.1757033833190701,
}
FCI = -1.136846575472054
BOND = 0.735


def _tokens(label: str) -> list[tuple[int, str]]:
    if label in {"I", "II", "III", "IIII"}:
        return []
    out = []
    for token in label.split():
        letter, index = token[0], int(token[1:])
        if letter != "I":
            out.append((index, letter))
    return out


def _apply_pauli(basis: int, tokens: list[tuple[int, str]]) -> tuple[int, complex]:
    amplitude = 1 + 0j
    index = basis
    for qubit, letter in tokens:
        bit = (basis >> qubit) & 1
        if letter == "Z":
            amplitude *= -1 if bit else 1
        elif letter == "X":
            index ^= 1 << qubit
        elif letter == "Y":
            amplitude *= -1j if bit else 1j
            index ^= 1 << qubit
    return index, amplitude


def _expectation(state: list[complex], label: str) -> float:
    tokens = _tokens(label)
    if not tokens:
        return 1.0
    total = 0j
    for basis, amplitude in enumerate(state):
        if amplitude == 0:
            continue
        index, factor = _apply_pauli(basis, tokens)
        total += amplitude.conjugate() * factor * state[index]
    return float(total.real)


def _apply_gate(state: list[complex], name: str, qubits: tuple[int, ...], half_turns: float | None) -> list[complex]:
    out = [0j] * 16
    if name == "x":
        qubit = qubits[0]
        for basis, amplitude in enumerate(state):
            out[basis ^ (1 << qubit)] += amplitude
        return out
    if name == "cx":
        control, target = qubits
        for basis, amplitude in enumerate(state):
            dest = basis ^ (1 << target) if (basis >> control) & 1 else basis
            out[dest] += amplitude
        return out
    angle = float(half_turns) * math.pi
    qubit = qubits[0]
    if name == "rz":
        phase0 = cmath.exp(-0.5j * angle)
        phase1 = cmath.exp(0.5j * angle)
        for basis, amplitude in enumerate(state):
            out[basis] = (phase1 if (basis >> qubit) & 1 else phase0) * amplitude
        return out
    cosine = math.cos(angle / 2.0)
    sine = -1j * math.sin(angle / 2.0)
    for basis, amplitude in enumerate(state):
        flipped = basis ^ (1 << qubit)
        out[basis] += cosine * amplitude
        out[flipped] += sine * amplitude
    return out


def _energy(state: list[complex]) -> float:
    return sum(coefficient * _expectation(state, label) for label, coefficient in TERMS.items())


def _ansatz_half_turns() -> float:
    occupied, excited = 0b0011, 0b1100
    block = [[0j, 0j], [0j, 0j]]
    indexes = (occupied, excited)
    for label, coefficient in TERMS.items():
        tokens = _tokens(label)
        for column, basis in enumerate(indexes):
            index, amplitude = _apply_pauli(basis, tokens)
            if index in indexes:
                block[indexes.index(index)][column] += coefficient * amplitude
    trace = block[0][0] + block[1][1]
    diff = block[0][0] - block[1][1]
    root = cmath.sqrt(diff * diff + 4.0 * block[0][1] * block[1][0])
    value = 0.5 * (trace - root)
    # Eigenvector of the lower root, occupied amplitude made real and positive.
    if abs(block[0][1]) > 1e-12:
        excited_amp = (value - block[0][0]) / block[0][1]
        occupied_amp = 1 + 0j
    else:
        occupied_amp, excited_amp = (1 + 0j), 0j
    phase = cmath.exp(-1j * cmath.phase(occupied_amp))
    occupied_amp *= phase
    excited_amp *= phase
    theta = 2.0 * math.atan2(excited_amp.real, occupied_amp.real)
    return -theta / math.pi


def _basis(label: str) -> tuple[list[tuple[str, int, float | None]], str]:
    gates = []
    observed = []
    for qubit, letter in _tokens(label):
        observed.append(f"Z{qubit}")
        if letter == "X":
            gates.append(("h", qubit, None))
        elif letter == "Y":
            gates.append(("rx", qubit, 0.5))
    return gates, " ".join(observed)


def _sign(label: str, gates, observable: str) -> float:
    state = [0j] * 16
    state[0b0101] = math.sqrt(0.5)
    state[0b1010] = math.sqrt(0.5)
    target = _expectation(state, label)
    for name, qubit, angle in gates:
        if name == "h":
            state = _apply_h(state, qubit)
        else:
            state = _apply_gate(state, name, (qubit,), angle)
    measured = _expectation(state, observable)
    return 1.0 if measured * target >= 0.0 else -1.0


def _apply_h(state: list[complex], qubit: int) -> list[complex]:
    out = [0j] * 16
    scale = 1.0 / math.sqrt(2.0)
    for basis, amplitude in enumerate(state):
        flipped = basis ^ (1 << qubit)
        if (basis >> qubit) & 1:
            out[flipped] += scale * amplitude
            out[basis] += -scale * amplitude
        else:
            out[basis] += scale * amplitude
            out[flipped] += scale * amplitude
    return out


def _ansatz_gates(half_turns: float):
    return [("rz", 0, 0.5), ("rx", 0, half_turns), ("rz", 0, -0.5), ("cx", (0, 1), None), ("cx", (1, 2), None), ("cx", (2, 3), None), ("x", 0, None), ("x", 1, None)]


def _simulate(gates) -> list[complex]:
    state = [0j] * 16
    state[0] = 1 + 0j
    for name, qubits, angle in gates:
        pair = qubits if isinstance(qubits, tuple) else (qubits,)
        if name == "h":
            state = _apply_h(state, pair[0])
        else:
            state = _apply_gate(state, name, pair, angle)
    return state


def _groups():
    buckets: dict[tuple, list] = {}
    for label, coefficient in TERMS.items():
        if label == "I":
            continue
        gates, observable = _basis(label)
        key = tuple(gates)
        buckets.setdefault(key, []).append((label, coefficient, gates, observable, _sign(label, gates, observable)))
    return list(buckets.values())


def _program(name: str, gates):
    lines = []
    for name_g, qubits, angle in gates:
        pair = qubits if isinstance(qubits, tuple) else (qubits,)
        if name_g == "h":
            lines.append(f"    h(qs[{pair[0]}])")
        elif name_g == "x":
            lines.append(f"    x(qs[{pair[0]}])")
        elif name_g == "cx":
            lines.append(f"    cx(qs[{pair[0]}], qs[{pair[1]}])")
        else:
            lines.append(f"    {name_g}(qs[{pair[0]}], angle({float(angle):.12g}))")
    source = f"""
from guppylang import guppy
from guppylang.std.angles import angle
from guppylang.std.builtins import array, result
from guppylang.std.quantum import cx, h, measure, qubit, rx, rz, x

@guppy
def run() -> None:
    qs = array(qubit() for _ in range(4))
{chr(10).join(lines)}
    measured = array(measure(qs.take(i)).read() for i in range(4))
    qs.discard_all_taken()
    result("c", measured)
"""
    path = Path(tempfile.mkdtemp(prefix="znepro-export-")) / f"{name}.py"
    path.write_text(source)
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.run


def _qasm(gates) -> str:
    lines = ["OPENQASM 2.0;", 'include "qelib1.inc";', "qreg q[4];", "creg c[4];"]
    for name, qubits, angle in gates:
        pair = qubits if isinstance(qubits, tuple) else (qubits,)
        if name == "h":
            lines.append(f"h q[{pair[0]}];")
        elif name == "x":
            lines.append(f"x q[{pair[0]}];")
        elif name == "cx":
            lines.append(f"cx q[{pair[0]}],q[{pair[1]}];")
        else:
            lines.append(f"{name}({float(angle)}*pi) q[{pair[0]}];")
    lines += [f"measure q[{qubit}] -> c[{qubit}];" for qubit in range(4)]
    return "\n".join(lines) + "\n"


def _z_expectation(counts: dict[str, int], observable: str) -> float:
    qubits = [int(token[1:]) for token in observable.split()]
    total = signed = 0
    for key, count in counts.items():
        parity = sum(int(key[qubit]) for qubit in qubits) % 2
        signed += (1 if parity == 0 else -1) * int(count)
        total += int(count)
    return signed / total


def _emulate(program, shots: int, model, seed: int):
    from guppylang import OptimizationLevel
    from selene_sim.backends.bundled_simulators import Quest

    def _alarm(_signum, _frame):
        raise TimeoutError("simulator exceeded 180s")

    previous = signal.signal(signal.SIGALRM, _alarm)
    signal.alarm(180)
    try:
        return (
            program.with_opt_level(OptimizationLevel.Classical)
            .emulator(n_qubits=4)
            .with_simulator(Quest())
            .with_shots(shots)
            .with_seed(seed)
            .with_error_model(model)
            .run()
        )
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, previous)


def run(*, live: bool, shots: int) -> None:
    from selene_sim import DepolarizingErrorModel

    print("suite 3 H2", "live" if live else "dry-run", "shots", shots, "bond", BOND, flush=True)
    if estimate_ems(8000, 10) != 8100:
        raise RuntimeError("ten-observable ticket must bill 8100 EMS")
    half_turns = _ansatz_half_turns()
    prepared = _energy(_simulate(_ansatz_gates(half_turns)))
    print(f"suite3 statevector={prepared:.12f} published_fci={FCI:.12f}", flush=True)
    if abs(prepared - FCI) > 1e-6:
        raise RuntimeError("ansatz energy does not match the published FCI")
    model = DepolarizingErrorModel(random_seed=20261214, p_1q=3e-5, p_2q=8e-3, p_meas=4e-3, p_init=2e-4)
    card = extract_calibration_from_selene(model, 4, [(0, 1), (1, 2), (2, 3)])
    raw_energy = zne_energy = TERMS["I"]
    for index, group in enumerate(_groups()):
        gates = _ansatz_gates(half_turns) + [
            (name, qubit, angle) for name, qubit, angle in group[0][2]
        ]
        result = _emulate(_program(f"h2_{index}", gates), shots, model, 4000 + index)
        counts = extract_counts_from_selene(result, "c", "q0_left")
        labels = [item[3] for item in group]
        ticket = mitigate_selene_run(
            result,
            _qasm(gates),
            labels,
            bit_order="q0_left",
            calibration=card,
            edges=[(0, 1), (1, 2), (2, 3)],
            hardware_backend="quantinuum",
            backend_name="quantinuum",
            dry_run=not live,
            min_shots=1 if not live else 2000,
        )
        print(
            f"suite3 basis {index} terms={len(group)} estimate_ems={ticket.estimate_ems} dry_run={ticket.dry_run}",
            flush=True,
        )
        for label, coefficient, _gates, observable, sign in group:
            raw = _z_expectation(counts, observable)
            raw_energy += coefficient * sign * raw
            if live and ticket.result is not None:
                joint = ticket.result.joint_terms
                mitigated = float(joint[observable]) if observable in joint else float(ticket.result.mitigated_expectation)
                zne_energy += coefficient * sign * mitigated
    print(f"suite3 E_raw={raw_energy:.6f}", flush=True)
    if live:
        print(f"suite3 E_znepro={zne_energy:.6f}", flush=True)


if __name__ == "__main__":
    live = "--live" in sys.argv
    shots = 8000 if live else 16
    if "--shots" in sys.argv:
        shots = int(sys.argv[sys.argv.index("--shots") + 1])
    run(live=live, shots=shots)
