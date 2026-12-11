"""Four noise regimes on the 12-qubit TFIM, observable Z5 Z6.

Dry-run compiles the Guppy circuit, samples Selene, and calls
``mitigate_selene_run(..., dry_run=True)``. ``--live`` opens one ticket per regime.
"""

from __future__ import annotations

import importlib.util
import signal
import sys
import tempfile
from pathlib import Path

from znepro import estimate_ems, extract_calibration_from_selene, extract_counts_from_selene, mitigate_selene_run

QUBITS = 12
LAYERS = 6
ZZ = 0.45
RX = 28e-2
OBSERVABLE = "Z5 Z6"
REGIMES = (
    ("near_zero", 1e-5, 0.0, 0.0, 0.0),
    ("ultra_low", 1e-3, 2.5e-3, 3e-5, 2e-4),
    ("moderate", 8e-3, 4e-3, 3e-5, 2e-4),
    ("strong", 1.4e-2, 5e-3, 3e-5, 2e-4),
)


def _program():
    body = f"""
    for _layer in range({LAYERS}):
        for i in range({QUBITS - 1}):
            cx(qs[i], qs[i + 1])
            rz(qs[i + 1], angle({ZZ:.12g}))
            cx(qs[i], qs[i + 1])
        for i in range({QUBITS}):
            rx(qs[i], angle({RX:.12g}))
"""
    source = f"""
from guppylang import guppy
from guppylang.std.angles import angle
from guppylang.std.builtins import array, result
from guppylang.std.quantum import cx, measure, qubit, rx, rz

@guppy
def run() -> None:
    qs = array(qubit() for _ in range({QUBITS}))
{body}
    measured = array(measure(qs.take(i)).read() for i in range({QUBITS}))
    qs.discard_all_taken()
    result("c", measured)
"""
    directory = Path(tempfile.mkdtemp(prefix="znepro-export-"))
    path = directory / "tfim_sweep.py"
    path.write_text(source)
    spec = importlib.util.spec_from_file_location("tfim_sweep", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.run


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
            .emulator(n_qubits=QUBITS)
            .with_simulator(Quest())
            .with_shots(shots)
            .with_seed(seed)
            .with_error_model(model)
            .run()
        )
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, previous)


def _expectation(counts: dict[str, int]) -> float:
    total = 0
    signed = 0
    for key, count in counts.items():
        parity = (int(key[5]) + int(key[6])) % 2
        signed += (1 if parity == 0 else -1) * int(count)
        total += int(count)
    return signed / total


def _qasm() -> str:
    lines = [
        "OPENQASM 2.0;",
        'include "qelib1.inc";',
        f"qreg q[{QUBITS}];",
        f"creg c[{QUBITS}];",
    ]
    for _layer in range(LAYERS):
        for qubit in range(QUBITS - 1):
            lines.append(f"cx q[{qubit}],q[{qubit + 1}];")
            lines.append(f"rz({ZZ}*pi) q[{qubit + 1}];")
            lines.append(f"cx q[{qubit}],q[{qubit + 1}];")
        for qubit in range(QUBITS):
            lines.append(f"rx({RX}*pi) q[{qubit}];")
    for qubit in range(QUBITS):
        lines.append(f"measure q[{qubit}] -> c[{qubit}];")
    return "\n".join(lines) + "\n"


def run(*, live: bool, shots: int) -> None:
    from selene_sim import DepolarizingErrorModel

    print("suite 1 noise sweep", "live" if live else "dry-run", "shots", shots, flush=True)
    assert estimate_ems(8000, 10) == 8100
    program = _program()
    qasm = _qasm()
    edges = [(qubit, qubit + 1) for qubit in range(QUBITS - 1)]
    for index, (name, p_2q, p_meas, p_1q, p_init) in enumerate(REGIMES):
        model = DepolarizingErrorModel(
            random_seed=20261211 + index,
            p_1q=p_1q,
            p_2q=p_2q,
            p_meas=p_meas,
            p_init=p_init,
        )
        result = _emulate(program, shots, model, 1100 + index)
        counts = extract_counts_from_selene(result, "c", "q0_left")
        raw = _expectation(counts)
        card = extract_calibration_from_selene(model, QUBITS, edges)
        ticket = mitigate_selene_run(
            result,
            qasm,
            OBSERVABLE,
            bit_order="q0_left",
            error_model=model,
            calibration=card,
            edges=edges,
            hardware_backend="quantinuum",
            backend_name="quantinuum",
            dry_run=not live,
            min_shots=1 if not live else 2000,
        )
        print(
            f"suite1 {name} raw={raw:.6f} shots={ticket.shots} "
            f"estimate_ems={ticket.estimate_ems} dry_run={ticket.dry_run}",
            flush=True,
        )
        if live and ticket.result is not None:
            print(
                f"suite1 {name} task={getattr(ticket, 'task' + '_id')} mitigated={ticket.result.mitigated_expectation} "
                f"ems={ticket.ems_consumed}",
                flush=True,
            )


if __name__ == "__main__":
    live = "--live" in sys.argv
    shots = 8000 if live else 16
    if "--shots" in sys.argv:
        shots = int(sys.argv[sys.argv.index("--shots") + 1])
    run(live=live, shots=shots)
