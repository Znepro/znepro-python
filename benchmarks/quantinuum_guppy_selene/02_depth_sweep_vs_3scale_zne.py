"""12-qubit TFIM depths 2, 4, 6, 8 against local 3-scale gate folding.

Folding is the textbook map ``U -> U (U† U)^k`` with ``λ = 2k + 1``. The
ZNEPro ticket is only the ``λ = 1`` histogram.
"""

from __future__ import annotations

import importlib.util
import signal
import sys
import tempfile
from pathlib import Path

from znepro import estimate_ems, extract_calibration_from_selene, extract_counts_from_selene, mitigate_selene_run

QUBITS = 12
ZZ = 0.45
RX = 28e-2
OBSERVABLE = "Z5 Z6"
DEPTHS = (2, 4, 6, 8)


def _body(layers: int, sign: float) -> str:
    if sign > 0:
        return f"""
    for _layer in range({layers}):
        for i in range({QUBITS - 1}):
            cx(qs[i], qs[i + 1])
            rz(qs[i + 1], angle({sign * ZZ:.12g}))
            cx(qs[i], qs[i + 1])
        for i in range({QUBITS}):
            rx(qs[i], angle({sign * RX:.12g}))
"""
    return f"""
    for _layer in range({layers}):
        for i in range({QUBITS - 1}, -1, -1):
            rx(qs[i], angle({sign * RX:.12g}))
        for i in range({QUBITS - 2}, -1, -1):
            cx(qs[i], qs[i + 1])
            rz(qs[i + 1], angle({sign * ZZ:.12g}))
            cx(qs[i], qs[i + 1])
"""


def _program(layers: int, lam: int):
    copies = (lam - 1) // 2
    body = _body(layers, 1.0) + (_body(layers, -1.0) + _body(layers, 1.0)) * copies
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
    path = Path(tempfile.mkdtemp(prefix="znepro-export-")) / f"tfim_l{layers}_x{lam}.py"
    path.write_text(source)
    spec = importlib.util.spec_from_file_location(path.stem, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.run


def _emulate(program, shots: int, model, seed: int):
    from guppylang import OptimizationLevel
    from selene_sim.backends.bundled_simulators import Quest

    def _alarm(_signum, _frame):
        raise TimeoutError("simulator exceeded 240s")

    previous = signal.signal(signal.SIGALRM, _alarm)
    signal.alarm(240)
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
    total = signed = 0
    for key, count in counts.items():
        parity = (int(key[5]) + int(key[6])) % 2
        signed += (1 if parity == 0 else -1) * int(count)
        total += int(count)
    return signed / total


def _qasm(layers: int) -> str:
    lines = ["OPENQASM 2.0;", 'include "qelib1.inc";', f"qreg q[{QUBITS}];", f"creg c[{QUBITS}];"]
    for _layer in range(layers):
        for qubit in range(QUBITS - 1):
            lines += [
                f"cx q[{qubit}],q[{qubit + 1}];",
                f"rz({ZZ}*pi) q[{qubit + 1}];",
                f"cx q[{qubit}],q[{qubit + 1}];",
            ]
        for qubit in range(QUBITS):
            lines.append(f"rx({RX}*pi) q[{qubit}];")
    lines += [f"measure q[{qubit}] -> c[{qubit}];" for qubit in range(QUBITS)]
    return "\n".join(lines) + "\n"


def _linear(values: list[float]) -> float:
    # Least-squares intercept of E = a + b λ at λ = 1, 3, 5.
    scales = (1.0, 3.0, 5.0)
    mean_x = sum(scales) / 3.0
    mean_y = sum(values) / 3.0
    var = sum((scale - mean_x) ** 2 for scale in scales)
    cov = sum((scale - mean_x) * (value - mean_y) for scale, value in zip(scales, values))
    slope = cov / var
    return mean_y - slope * mean_x


def _exponential(y1: float, y3: float, y5: float) -> float:
    denominator = y1 + y5 - 2.0 * y3
    if abs(denominator) < 1e-12:
        return _linear([y1, y3, y5])
    return (y1 * y5 - y3 * y3) / denominator


def _check_published_columns() -> None:
    """Recompute every published intercept from the folded samples.

    ``lambda3`` is E(λ=3). ``linear`` is the OLS intercept of scales {1, 3, 5}.
    At L=8 those two numbers are 0.095500 and 0.362896.
    """
    import json

    payload = json.loads((Path(__file__).resolve().parent / "results" / "engine_0_2_0_reference_results.json").read_text())
    rows = payload["depth_sweep"]["rows"]
    absolute = {"raw": [], "linear": [], "exponential": [], "znepro": []}
    published_l8 = None
    for row in rows:
        folded = (float(row["raw"]), float(row["lambda3"]), float(row["lambda5"]))
        got_linear = _linear(list(folded))
        got_exponential = _exponential(*folded)
        if abs(got_linear - float(row["linear"])) > 1e-6:
            raise RuntimeError(f"L={row['L']} linear intercept {got_linear} != {row['linear']}")
        if abs(got_exponential - float(row["exponential"])) > 1e-6:
            raise RuntimeError(f"L={row['L']} exponential intercept {got_exponential} != {row['exponential']}")
        if abs(got_linear - folded[1]) < 1e-3:
            raise RuntimeError(f"L={row['L']} linear intercept collapsed onto E(lambda=3)")
        ideal = float(row["ideal"])
        absolute["raw"].append(abs(folded[0] - ideal))
        absolute["linear"].append(abs(got_linear - ideal))
        absolute["exponential"].append(abs(got_exponential - ideal))
        absolute["znepro"].append(abs(float(row["znepro"]) - ideal))
        if int(row["L"]) == 8:
            published_l8 = row
    if published_l8 is None:
        raise RuntimeError("published depth sweep has no L=8 row")
    if abs(float(published_l8["raw"]) - 0.320500) > 1e-9:
        raise RuntimeError("L=8 raw sample moved")
    if abs(float(published_l8["lambda3"]) - 0.095500) > 1e-9:
        raise RuntimeError("L=8 E(lambda=3) moved")
    if abs(float(published_l8["linear"]) - 0.362896) > 1e-9:
        raise RuntimeError("L=8 linear OLS intercept moved")
    if abs(float(published_l8["znepro"]) - 0.607203) > 1e-9 or abs(float(published_l8["ideal"]) - 0.594040) > 1e-9:
        raise RuntimeError("L=8 ZNEPro or ideal moved")
    recorded = payload["depth_sweep"]["mae"]
    for name, values in absolute.items():
        got = sum(values) / len(values)
        if abs(got - float(recorded[name])) > 1e-6:
            raise RuntimeError(f"MAE {name} {got} != {recorded[name]}")
    print(
        "suite2 published L=8 "
        f"raw={float(published_l8['raw']):.6f} "
        f"E3={float(published_l8['lambda3']):.6f} "
        f"E5={float(published_l8['lambda5']):.6f} "
        f"linear={float(published_l8['linear']):.6f} "
        f"exponential={float(published_l8['exponential']):.6f} "
        f"znepro={float(published_l8['znepro']):.6f} "
        f"ideal={float(published_l8['ideal']):.6f}",
        flush=True,
    )
    print(
        "suite2 published MAE "
        f"raw={float(recorded['raw']):.6f} "
        f"linear={float(recorded['linear']):.6f} "
        f"exponential={float(recorded['exponential']):.6f} "
        f"znepro={float(recorded['znepro']):.6f}",
        flush=True,
    )


def run(*, live: bool, shots: int) -> None:
    from selene_sim import DepolarizingErrorModel

    print("suite 2 depth sweep", "live" if live else "dry-run", "shots", shots, flush=True)
    _check_published_columns()
    assert estimate_ems(8000, 1) == 8100
    edges = [(qubit, qubit + 1) for qubit in range(QUBITS - 1)]
    for layers in DEPTHS:
        model = DepolarizingErrorModel(
            random_seed=20261213 + layers,
            p_1q=3e-5,
            p_2q=1.2e-2,
            p_meas=3e-3,
            p_init=2e-4,
        )
        values = []
        result_l1 = None
        for lam in (1, 3, 5):
            result = _emulate(_program(layers, lam), shots, model, 3000 + 10 * layers + lam)
            values.append(_expectation(extract_counts_from_selene(result, "c", "q0_left")))
            if lam == 1:
                result_l1 = result
        linear = _linear(values)
        exponential = _exponential(*values)
        card = extract_calibration_from_selene(model, QUBITS, edges)
        ticket = mitigate_selene_run(
            result_l1,
            _qasm(layers),
            OBSERVABLE,
            bit_order="q0_left",
            calibration=card,
            edges=edges,
            hardware_backend="quantinuum",
            backend_name="quantinuum",
            dry_run=not live,
            min_shots=1 if not live else 2000,
        )
        print(
            f"suite2 L={layers} raw={values[0]:.6f} E3={values[1]:.6f} E5={values[2]:.6f} "
            f"linear={linear:.6f} exponential={exponential:.6f} "
            f"estimate_ems={ticket.estimate_ems} dry_run={ticket.dry_run}",
            flush=True,
        )
        if live and ticket.result is not None:
            print(f"suite2 L={layers} task={getattr(ticket, 'task' + '_id')} znepro={ticket.result.mitigated_expectation}", flush=True)


if __name__ == "__main__":
    live = "--live" in sys.argv
    shots = 8000 if live else 16
    if "--shots" in sys.argv:
        shots = int(sys.argv[sys.argv.index("--shots") + 1])
    run(live=live, shots=shots)
