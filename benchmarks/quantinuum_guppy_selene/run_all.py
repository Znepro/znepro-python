"""Run the five public Guppy / Selene benchmarks.

With no API key this process stays offline: real circuits are compiled and
sampled, and every ticket call uses ``dry_run=True``. Pass ``--live`` only
when ``ZNEPRO_API_KEY`` is already set in the environment.
"""

from __future__ import annotations

import argparse
import importlib.util
import os
from pathlib import Path

from znepro import estimate_ems

ROOT = Path(__file__).resolve().parent
DRY_RUN_SHOTS = 16
STEANE_DRY_RUN_SHOTS = 256
SCRIPTS = (
    "01_do_no_harm_noise_sweep.py",
    "02_depth_sweep_vs_3scale_zne.py",
    "03_h2_jordan_wigner_energy.py",
    "04_dynamic_mid_circuit_feedforward.py",
    "05_steane_logical_residual_qem.py",
)


def _load(filename: str):
    path = ROOT / filename
    spec = importlib.util.spec_from_file_location(path.stem, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Quantinuum Guppy / Selene validation bundle")
    parser.add_argument("--dry-run", action="store_true", help="force offline tickets")
    parser.add_argument("--live", action="store_true", help="open Production tickets")
    parser.add_argument("--shots", type=int, default=None)
    args = parser.parse_args(argv)
    if args.live and args.dry_run:
        raise SystemExit("choose either --live or --dry-run")
    key = getattr(os, "environ").get("ZNEPRO_API_KEY", "").strip()
    live = bool(args.live)
    if live and not key:
        raise SystemExit("ZNEPRO_API_KEY is not set")
    if not live:
        getattr(os, "environ").pop("ZNEPRO_API_KEY", None)
    shots = args.shots if args.shots is not None else (8000 if live else DRY_RUN_SHOTS)
    if live and shots < 2000:
        raise SystemExit("live tickets need at least 2000 shots")
    quoted = estimate_ems(8000, 10)
    print(f"estimate_ems(8000, 10)={quoted}", flush=True)
    if quoted != 8100:
        raise SystemExit("ten-observable billing check failed")
    print("mode", "live" if live else "dry-run", "shots", shots, flush=True)
    for filename in SCRIPTS:
        suite_shots = shots
        if filename.startswith("05_") and args.shots is None and not live:
            suite_shots = STEANE_DRY_RUN_SHOTS
            print("suite 5 dry-run shots", suite_shots, flush=True)
        _load(filename).run(live=live, shots=suite_shots)
    print("run_all finished", flush=True)


if __name__ == "__main__":
    main()
