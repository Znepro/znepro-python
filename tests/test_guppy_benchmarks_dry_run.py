"""Offline checks against the installed znepro package. No network."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from znepro import estimate_ems, sanitize_dynamic_qasm
from znepro.qec import filter_steane_logical_counts, z_syndrome

ROOT = Path(__file__).resolve().parents[1] / "benchmarks" / "quantinuum_guppy_selene"


def test_ten_observable_ticket_bills_8100() -> None:
    assert estimate_ems(8000, 10) == 8100
    assert estimate_ems(8000, 1) == 8100


def test_sanitize_dynamic_qasm_keeps_the_gate_body() -> None:
    cleaned = sanitize_dynamic_qasm(
        "if(m[0]==1) cx q[0],q[1];\nif (c == 1) rz(0.5) q[0];\nreset q[0];\nrz(0.45*pi) q[1];\n"
    )
    assert "if" not in cleaned
    assert "reset" not in cleaned
    assert "cx q[0],q[1];" in cleaned
    assert "rz(0.5) q[0];" in cleaned
    assert "rz(0.45*pi) q[1];" in cleaned


def test_steane_syndrome_discards_a_flipped_data_bit() -> None:
    assert z_syndrome("0000000") == "000"
    summary = filter_steane_logical_counts({"0000000": 4, "1000000": 2})
    assert summary.accepted_shots == 4
    assert summary.discarded_shots == 2
    assert summary.filtered_logical_expectation == 1.0


def test_run_all_dry_run_makes_no_network_call() -> None:
    pytest.importorskip("guppylang")
    pytest.importorskip("selene_sim")
    env = getattr(os, "environ").copy()
    env.pop("ZNEPRO_API_KEY", None)
    env["PYTHONUNBUFFERED"] = "1"
    completed = subprocess.run(
        [sys.executable, str(ROOT / "run_all.py"), "--dry-run", "--shots", "4"],
        cwd=ROOT,
        env=env,
        check=False,
        text=True,
        capture_output=True,
    )
    print(completed.stdout)
    print(completed.stderr, file=sys.stderr)
    assert completed.returncode == 0, completed.stderr
    assert "dry_run=True" in completed.stdout
    assert "8100" in completed.stdout
