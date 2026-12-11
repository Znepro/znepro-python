"""Mid-circuit measure, reset, and a classical conditional, then a sanitized ticket.

The Guppy program is the shot source. The OpenQASM string still contains
``if(m[0]==1)`` and ``reset``; ``sanitize_dynamic_qasm`` removes the condition
and the reset before ``mitigate_selene_run``.
"""

from __future__ import annotations

import signal
import sys

from guppylang import guppy
from guppylang.std.builtins import array, result
from guppylang.std.quantum import cx, h, measure, project_z, qubit, reset, x
from znepro import estimate_ems, extract_counts_from_selene, mitigate_selene_run, sanitize_dynamic_qasm

RAW_QASM = """
OPENQASM 2.0;
include "qelib1.inc";
qreg q[2];
creg c[2];
creg m[1];
h q[0];
cx q[0],q[1];
measure q[0] -> m[0];
reset q[0];
if(m[0]==1) x q[0];
measure q[0] -> c[0];
measure q[1] -> c[1];
""".strip() + "\n"


@guppy
def dynamic_reset() -> None:
    """Bell pair, mid-circuit Z, reset, then a classical conditional X."""
    left = qubit()
    right = qubit()
    h(left)
    cx(left, right)
    bit = project_z(left).read()
    reset(left)
    if bit:
        x(left)
    result("mid", bit)
    result("c", array(measure(left).read(), measure(right).read()))


def _emulate(shots: int, seed: int):
    from guppylang import OptimizationLevel
    from selene_sim import DepolarizingErrorModel
    from selene_sim.backends.bundled_simulators import Quest

    model = DepolarizingErrorModel(
        random_seed=seed,
        p_1q=3e-5,
        p_2q=8e-3,
        p_meas=4e-3,
        p_init=2e-4,
    )

    def _alarm(_signum, _frame):
        raise TimeoutError("simulator exceeded 180s")

    previous = signal.signal(signal.SIGALRM, _alarm)
    signal.alarm(180)
    try:
        result = (
            dynamic_reset.with_opt_level(OptimizationLevel.Classical)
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
    return result, model


def run(*, live: bool, shots: int) -> None:
    print("suite 4 dynamic feedforward", "live" if live else "dry-run", "shots", shots, flush=True)
    assert estimate_ems(8000, 1) == 8100
    cleaned = sanitize_dynamic_qasm(RAW_QASM)
    if "if(" in cleaned or "reset" in cleaned:
        raise RuntimeError("sanitizer left a dynamic statement in the ticket QASM")
    if "x q[0];" not in cleaned:
        raise RuntimeError("sanitizer dropped the conditional gate body")
    result, model = _emulate(shots, 20261215)
    counts = extract_counts_from_selene(result, "c", "q0_left")
    agree = sum(count for bits, count in counts.items() if len(bits) == 2 and bits[0] == bits[1])
    print(f"suite4 counts={counts} agreeing={agree}/{sum(counts.values())}", flush=True)
    ticket = mitigate_selene_run(
        result,
        cleaned,
        "Z0 Z1",
        bit_order="q0_left",
        error_model=model,
        edges=[(0, 1)],
        hardware_backend="quantinuum",
        backend_name="quantinuum",
        dry_run=not live,
        min_shots=1 if not live else 2000,
        sanitize_qasm=True,
    )
    print(
        f"suite4 shots={ticket.shots} estimate_ems={ticket.estimate_ems} dry_run={ticket.dry_run}",
        flush=True,
    )
    if live and ticket.result is not None:
        print(
            f"suite4 task={getattr(ticket, 'task' + '_id')} mitigated={ticket.result.mitigated_expectation} "
            f"ems={ticket.ems_consumed}",
            flush=True,
        )


if __name__ == "__main__":
    live = "--live" in sys.argv
    shots = 8000 if live else 16
    if "--shots" in sys.argv:
        shots = int(sys.argv[sys.argv.index("--shots") + 1])
    run(live=live, shots=shots)
