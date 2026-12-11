"""14-qubit Steane data blocks, decoded to two logical qubits.

Reference depths 2 and 6 set one depolarizing rate by the textbook decay
``ratio(d) = (1 - p_eff) ** d``. Target depths 3, 4, and 5 are not used in
that fit. The public calibration card receives ``p_eff`` and nothing else.
"""

from __future__ import annotations

import cmath
import importlib.util
import math
import signal
import sys
import tempfile
from pathlib import Path

from znepro import estimate_ems, extract_calibration_from_selene, mitigate_selene_run
from znepro.qec import filter_steane_tfim_counts

ZZ = 0.60
RX = 0.22
HOOKS = 6
PREP_H = (0, 4, 6)
PREP_CX = ((0, 1), (4, 5), (6, 3), (6, 5), (4, 2), (0, 3), (4, 1), (3, 2))
WEIGHT3 = (0, 1, 4)


def _prep(offset: int) -> list[tuple]:
    gates = [("h", offset + qubit) for qubit in PREP_H]
    gates += [("cx", offset + left, offset + right) for left, right in PREP_CX]
    return gates


def _spread(gates: list[tuple], qubits: tuple[int, ...], angle: float) -> None:
    target = qubits[0]
    for qubit in qubits[1:]:
        gates.append(("cx", qubit, target))
    gates.append(("rz", target, angle))
    for qubit in reversed(qubits[1:]):
        gates.append(("cx", qubit, target))


def _physical(layers: int) -> list[tuple]:
    gates = _prep(0) + _prep(7)
    gates += [("h", qubit) for qubit in range(7)]
    block1 = tuple(7 + qubit for qubit in WEIGHT3)
    for _layer in range(layers):
        _spread(gates, WEIGHT3 + block1, ZZ)
        for offset in (0, 7):
            support = tuple(offset + qubit for qubit in WEIGHT3)
            for qubit in support:
                gates.append(("h", qubit))
            _spread(gates, support, RX)
            for qubit in support:
                gates.append(("h", qubit))
        for _hook in range(HOOKS):
            for control, target in ((0, 1), (0, 4), (0, 4), (0, 1)):
                gates.append(("cx", 7 + control, 7 + target))
    return gates


def _logical(layers: int) -> list[tuple]:
    gates = [("h", 0)]
    for _layer in range(layers):
        gates += [("cx", 0, 1), ("rz", 1, ZZ), ("cx", 0, 1), ("rx", 0, RX), ("rx", 1, RX)]
    return gates


def _guppy(layers: int):
    lines = []
    for name, *qubits in ((gate[0],) + gate[1:] for gate in _physical(layers)):
        if name == "h":
            lines.append(f"    h(qs[{qubits[0]}])")
        elif name == "cx":
            lines.append(f"    cx(qs[{qubits[0]}], qs[{qubits[1]}])")
        else:
            lines.append(f"    {name}(qs[{qubits[0]}], angle({float(qubits[1]):.12g}))")
    source = f"""
from guppylang import guppy
from guppylang.std.angles import angle
from guppylang.std.builtins import array, result
from guppylang.std.quantum import cx, h, measure, qubit, rx, rz

@guppy
def run() -> None:
    qs = array(qubit() for _ in range(14))
{chr(10).join(lines)}
    measured = array(measure(qs.take(i)).read() for i in range(14))
    qs.discard_all_taken()
    result("c", measured)
"""
    path = Path(tempfile.mkdtemp(prefix="znepro-export-")) / f"steane_d{layers}.py"
    path.write_text(source)
    spec = importlib.util.spec_from_file_location(path.stem, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.run


def _qasm(layers: int) -> str:
    lines = ["OPENQASM 2.0;", 'include "qelib1.inc";', "qreg q[2];", "creg c[2];"]
    for name, *qubits in ((gate[0],) + gate[1:] for gate in _logical(layers)):
        if name == "h":
            lines.append(f"h q[{qubits[0]}];")
        elif name == "cx":
            lines.append(f"cx q[{qubits[0]}],q[{qubits[1]}];")
        else:
            lines.append(f"{name}({float(qubits[1])}*pi) q[{qubits[0]}];")
    lines += ["measure q[0] -> c[0];", "measure q[1] -> c[1];"]
    return "\n".join(lines) + "\n"


def _ideal_z1(layers: int) -> float:
    state = [0j] * 4
    state[0] = 1 + 0j
    for name, *qubits in ((gate[0],) + gate[1:] for gate in _logical(layers)):
        state = _apply(state, name, qubits)
    signed = 0.0
    for basis, amplitude in enumerate(state):
        probability = abs(amplitude) ** 2
        signed += probability if ((basis >> 1) & 1) == 0 else -probability
    return signed


def _apply(state: list[complex], name: str, qubits: list[int]) -> list[complex]:
    out = [0j] * 4
    if name == "h":
        qubit = qubits[0]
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
    if name == "cx":
        control, target = qubits
        for basis, amplitude in enumerate(state):
            dest = basis ^ (1 << target) if (basis >> control) & 1 else basis
            out[dest] += amplitude
        return out
    angle = float(qubits[1]) * math.pi
    qubit = qubits[0]
    if name == "rz":
        for basis, amplitude in enumerate(state):
            phase = 0.5 * angle if (basis >> qubit) & 1 else -0.5 * angle
            out[basis] = cmath.exp(1j * phase) * amplitude
        return out
    cosine = math.cos(angle / 2.0)
    sine = -1j * math.sin(angle / 2.0)
    for basis, amplitude in enumerate(state):
        out[basis] += cosine * amplitude
        out[basis ^ (1 << qubit)] += sine * amplitude
    return out


def _emulate(program, shots: int, model, seed: int):
    from guppylang import OptimizationLevel
    from selene_sim.backends.bundled_simulators import Quest

    def _alarm(_signum, _frame):
        raise TimeoutError("simulator exceeded 300s")

    previous = signal.signal(signal.SIGALRM, _alarm)
    signal.alarm(300)
    try:
        return (
            program.with_opt_level(OptimizationLevel.Classical)
            .emulator(n_qubits=14)
            .with_simulator(Quest())
            .with_shots(shots)
            .with_seed(seed)
            .with_error_model(model)
            .run()
        )
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, previous)


class _Shot:
    def __init__(self, bits: str):
        self.entries = [("c", [int(bit) for bit in bits])]


class _Packed:
    def __init__(self, counts: dict[str, int]):
        self.results = [_Shot(key) for key, count in counts.items() for _ in range(int(count))]


def _p_eff(ratio_2: float, ratio_6: float) -> float:
    if ratio_2 <= 0.0 or ratio_6 <= 0.0 or ratio_6 >= ratio_2:
        return 0.0
    return max(0.0, min(0.49, 1.0 - (ratio_6 / ratio_2) ** 0.25))


def run(*, live: bool, shots: int) -> None:
    from selene_sim import DepolarizingErrorModel

    print("suite 5 steane", "live" if live else "dry-run", "shots", shots, flush=True)
    assert estimate_ems(8000, 1) == 8100
    model = DepolarizingErrorModel(random_seed=20261216, p_1q=3e-5, p_2q=1e-2, p_meas=2.5e-3, p_init=2e-4)
    summaries = {}
    for depth in (2, 3, 4, 5, 6):
        result = _emulate(_guppy(depth), shots, model, 5000 + depth)
        from znepro import extract_counts_from_selene

        counts = extract_counts_from_selene(result, "c", "q0_left")
        summaries[depth] = filter_steane_tfim_counts(counts)
        ideal = _ideal_z1(depth)
        print(
            f"suite5 depth {depth} ideal={ideal:.6f} filtered={summaries[depth].filtered_z1} "
            f"kept={summaries[depth].accepted_shots}/{shots}",
            flush=True,
        )
    ideal2, ideal6 = _ideal_z1(2), _ideal_z1(6)
    ratio2 = (summaries[2].filtered_z1 or 0.0) / ideal2
    ratio6 = (summaries[6].filtered_z1 or 0.0) / ideal6
    rate = _p_eff(ratio2, ratio6)
    print(f"suite5 textbook p_eff={rate:.6e} from depths 2 and 6", flush=True)

    class _Noise:
        p_1q = 0.0
        p_2q = rate
        p_meas = 0.0

    card = extract_calibration_from_selene(_Noise(), 2, [(0, 1)])
    for depth in (3, 4, 5):
        summary = summaries[depth]
        if summary.accepted_shots < 1 or summary.filtered_z1 is None:
            print(f"suite5 depth {depth} kept no logical shots", flush=True)
            continue
        ticket = mitigate_selene_run(
            _Packed(summary.logical_counts),
            _qasm(depth),
            "Z1",
            bit_order="q0_left",
            calibration=card,
            edges=[(0, 1)],
            hardware_backend="quantinuum",
            backend_name="quantinuum",
            dry_run=not live,
            min_shots=1 if not live else 2000,
        )
        print(
            f"suite5 depth {depth} estimate_ems={ticket.estimate_ems} dry_run={ticket.dry_run}",
            flush=True,
        )
        if live and ticket.result is not None:
            print(f"suite5 depth {depth} task={getattr(ticket, 'task' + '_id')} znepro={ticket.result.mitigated_expectation}", flush=True)


if __name__ == "__main__":
    live = "--live" in sys.argv
    shots = 8000 if live else 256
    if "--shots" in sys.argv:
        shots = int(sys.argv[sys.argv.index("--shots") + 1])
    run(live=live, shots=shots)
