"""IQM quality-metric cards use the same units as extract_from_qiskit."""

from __future__ import annotations

import json
import math

import pytest

from znepro import ZNEProClient, auto_extract_calibration, extract_from_iqm, extract_from_qiskit

_T1_S = 35e-6
_T2_S = 28e-6
_ONE_Q_S = 40e-9
_TWO_Q_S = 120e-9
_ONE_Q_ERROR = 0.001
_TWO_Q_ERROR = 0.012
_P01 = 0.01
_P10 = 0.04


def _obs(dut: str, value, unit="s", invalid=False) -> dict:
    return {"dut_field": dut, "value": value, "unit": unit, "invalid": invalid}


def _close(left, right, tol=1e-9) -> bool:
    if isinstance(left, dict) and isinstance(right, dict):
        assert set(left) == set(right)
        return all(_close(left[key], right[key], tol) for key in left)
    if isinstance(left, list) and isinstance(right, list):
        assert len(left) == len(right)
        return all(_close(a, b, tol) for a, b in zip(left, right))
    if isinstance(left, float) or isinstance(right, float):
        return math.isclose(float(left), float(right), rel_tol=0.0, abs_tol=tol)
    return left == right


def _qiskit_equivalent() -> dict:
    def row() -> list[dict]:
        return [
            {"name": "T1", "value": _T1_S, "unit": "s"},
            {"name": "T2", "value": _T2_S, "unit": "s"},
            {"name": "prob_meas1_prep0", "value": _P01},
            {"name": "prob_meas0_prep1", "value": _P10},
        ]

    def one_q(qubit: int) -> dict:
        return {
            "gate": "sx",
            "qubits": [qubit],
            "parameters": [
                {"name": "gate_error", "value": _ONE_Q_ERROR},
                {"name": "gate_length", "value": _ONE_Q_S, "unit": "s"},
            ],
        }

    return {
        "qubits": [row(), row()],
        "gates": [
            one_q(0),
            one_q(1),
            {
                "gate": "cz",
                "qubits": [0, 1],
                "parameters": [
                    {"name": "gate_error", "value": _TWO_Q_ERROR},
                    {"name": "gate_length", "value": _TWO_Q_S, "unit": "s"},
                ],
            },
        ],
    }


def _iqm_pair(unit_scale: str) -> dict:
    """Two-qubit Garnet-style metrics. ``unit_scale`` is ``s`` or ``mixed``."""
    if unit_scale == "s":
        t1 = (_T1_S, "s")
        t2 = (_T2_S, "s")
        one_q = (_ONE_Q_S, "s")
        two_q = (_TWO_Q_S, "s")
    else:
        t1 = (35.0, "us")
        t2 = (0.028, "ms")
        one_q = (40.0, "ns")
        two_q = (0.12, "us")
    observations = [
        _obs("characterization.model.QB1.t1_time", *t1),
        _obs("characterization.model.QB2.t1_time", *t1),
        _obs("characterization.model.QB1.t2_time", *t2),
        _obs("characterization.model.QB2.t2_echo_time", 1.0, "s", invalid=True),
        _obs("characterization.model.QB2.t2_time", *t2),
        _obs("metrics.ssro.measure.constant.QB1.error_0_to_1:herald=measure.constant", 0.9, "s"),
        _obs("metrics.ssro.measure.constant.QB1.error_0_to_1", _P01, "s"),
        _obs("metrics.ssro.measure.constant.QB1.error_1_to_0", _P10, "s"),
        _obs("metrics.ssro.measure.constant.QB2.error_0_to_1", _P01, "s"),
        _obs("metrics.ssro.measure.constant.QB2.error_1_to_0", None, "s"),
        _obs("metrics.ssro.measure.constant.QB2.error_1_to_0", _P10, "s"),
        _obs("metrics.rb.prx.drag_crf_sx.QB1.fidelity:par=d2", 1.0 - _ONE_Q_ERROR, "s"),
        _obs("metrics.rb.prx.drag_crf_sx.QB2.fidelity:par=d2", 1.0 - _ONE_Q_ERROR, "s"),
        _obs("metrics.irb.cz.slepian_crf.QB1__QB2.fidelity:par=d2", 1.0 - _TWO_Q_ERROR, "s"),
        _obs("metrics.irb.cz.slepian_crf.QB2__QB1.fidelity:par=d2", 1.0 - _TWO_Q_ERROR, "s"),
        _obs("gates.measure.constant.QB1.duration", 1.0e-6, "s"),
    ]
    durations = [
        _obs("gates.prx.drag_crf_sx.QB1.duration", *one_q),
        _obs("gates.prx.drag_crf_sx.QB2.duration", *one_q),
        _obs("gates.cz.slepian_crf.QB1__QB2.duration", *two_q),
        _obs("gates.cz.slepian_crf.QB2__QB1.duration", *two_q),
    ]
    return {
        "format": "iqm_quality_metric_set",
        "qubit_names": {"0": "QB1", "1": "QB2"},
        "quality_metric_set": {"observations": observations},
        "gate_durations": durations,
    }


def test_garnet_snapshot_keeps_asymmetric_readout_and_symmetric_edges():
    card = json.loads(extract_from_iqm(_iqm_pair("s")).to_json())
    q0 = card["qubits"]["0"]
    q1 = card["qubits"]["1"]
    assert q0["prob_meas1_prep0"] != q0["prob_meas0_prep1"]
    assert math.isclose(q0["prob_meas1_prep0"], _P01)
    assert math.isclose(q0["prob_meas0_prep1"], _P10)
    assert math.isclose(q0["t1_us"], 35.0, abs_tol=1e-9)
    assert math.isclose(q0["t2_us"], 28.0, abs_tol=1e-6)
    assert math.isclose(q0["error_1q"], _ONE_Q_ERROR, abs_tol=1e-12)
    assert math.isclose(q0["gate_time_1q_ns"], 40.0, abs_tol=1e-6)
    assert math.isclose(q1["t1_us"], 35.0, abs_tol=1e-9)
    assert "t1_s" not in q0
    assert "gate_time_1q_s" not in q0
    edges = card["edges"]
    assert len(edges) == 1
    assert (edges[0]["q0"], edges[0]["q1"]) == (0, 1)
    assert math.isclose(edges[0]["error_2q"], _TWO_Q_ERROR, abs_tol=1e-12)
    assert math.isclose(edges[0]["gate_time_2q_ns"], 120.0, abs_tol=1e-6)
    assert "readout_duration" not in q0
    assert "gate_time_readout_ns" not in q0


def test_time_units_match_extract_from_qiskit_for_seconds_and_subunits():
    qiskit = json.loads(extract_from_qiskit(_qiskit_equivalent()).to_json())
    seconds = json.loads(extract_from_iqm(_iqm_pair("s")).to_json())
    mixed = json.loads(extract_from_iqm(_iqm_pair("mixed")).to_json())
    assert _close(seconds, qiskit, tol=1e-9)
    assert _close(mixed, qiskit, tol=1e-6)
    assert "t1_us" in seconds["qubits"]["0"]
    assert "gate_time_1q_ns" in seconds["qubits"]["0"]
    assert "gate_time_2q_ns" in seconds["edges"][0]


def test_bare_set_fallbacks_and_pulse_prefixes():
    bare = {
        "observations": [
            _obs("characterization.model.QB3.t1_time", 12e-6, "s"),
            _obs("characterization.model.QB3.t2_echo_time", 9e-6, "s"),
            _obs("metrics.ssro.measure.constant.QB3.error_0_to_1:herald=measure.constant", 0.02, "s"),
            _obs("metrics.ssro.measure.constant.QB3.error_1_to_0:herald=measure.constant", 0.05, "s"),
            _obs("metrics.rb.prx.gaussian.QB3.fidelity:par=d2", 0.997, "s"),
            _obs("metrics.irb.cz.other_shape.QB3__QB4.fidelity:par=d2", 0.99, "s"),
        ]
    }
    body = json.loads(extract_from_iqm(bare).to_json())
    assert "2" in body["qubits"]
    assert "0" not in body["qubits"]
    row = body["qubits"]["2"]
    assert math.isclose(row["t1_us"], 12.0, abs_tol=1e-9)
    assert math.isclose(row["t2_us"], 9.0, abs_tol=1e-9)
    assert math.isclose(row["prob_meas1_prep0"], 0.02)
    assert math.isclose(row["prob_meas0_prep1"], 0.05)
    assert math.isclose(row["error_1q"], 0.003, abs_tol=1e-12)
    assert math.isclose(body["edges"][0]["error_2q"], 0.01, abs_tol=1e-12)
    assert (body["edges"][0]["q0"], body["edges"][0]["q1"]) == (2, 3)

    fidelity = {
        "observations": [
            _obs("metrics.ssro.measure.constant.QB1.measure_fidelity.constant", 0.96, "s"),
            _obs("metrics.rb.clifford.xy_sx.QB1.fidelity:par=d2", 0.998, "s"),
            _obs("metrics.rb.clifford.uz_cz.QB1__QB2.fidelity:par=d2", 0.985, "s"),
        ]
    }
    faded = json.loads(extract_from_iqm(fidelity).to_json())
    assert math.isclose(faded["qubits"]["0"]["prob_meas1_prep0"], 0.04)
    assert math.isclose(faded["qubits"]["0"]["prob_meas0_prep1"], 0.04)
    assert math.isclose(faded["qubits"]["0"]["error_1q"], 0.002, abs_tol=1e-12)
    assert math.isclose(faded["edges"][0]["error_2q"], 0.015, abs_tol=1e-12)

    assigned = {
        "observations": [
            _obs("metrics.ssro.measure.constant.QB1.assignment_error", 0.03, "s"),
        ]
    }
    both = json.loads(extract_from_iqm(assigned).to_json())["qubits"]["0"]
    assert math.isclose(both["prob_meas1_prep0"], 0.03)
    assert math.isclose(both["prob_meas0_prep1"], 0.03)


def test_explicit_qubit_names_and_layouts():
    named = {
        "qubit_names": {"QB1": 4},
        "observations": [_obs("characterization.model.QB1.t1_time", 21e-6, "s")],
    }
    named_card = json.loads(extract_from_iqm(named).to_json())
    assert math.isclose(named_card["qubits"]["4"]["t1_us"], 21.0, abs_tol=1e-9)

    pair = {
        "observations": [
            _obs("characterization.model.QB1.t1_time", 10e-6, "s"),
            _obs("characterization.model.QB2.t1_time", 20e-6, "s"),
            _obs("metrics.irb.cz.slepian_crf.QB1__QB2.fidelity:par=d2", 0.99, "s"),
        ]
    }
    untouched = json.loads(extract_from_iqm(pair, layout=None).to_json())
    assert math.isclose(untouched["qubits"]["0"]["t1_us"], 10.0, abs_tol=1e-9)
    swapped = json.loads(extract_from_iqm(pair, layout=[1, 0]).to_json())
    assert math.isclose(swapped["qubits"]["0"]["t1_us"], 20.0, abs_tol=1e-9)
    assert math.isclose(swapped["qubits"]["1"]["t1_us"], 10.0, abs_tol=1e-9)
    assert (swapped["edges"][0]["q0"], swapped["edges"][0]["q1"]) == (0, 1)

    sparse_source = {
        "observations": [
            _obs("characterization.model.QB4.t1_time", 30e-6, "s"),
            _obs("characterization.model.QB5.t1_time", 40e-6, "s"),
            _obs("characterization.model.QB9.t1_time", 50e-6, "s"),
        ]
    }
    sparse = json.loads(extract_from_iqm(sparse_source, layout=[4, 3, 8]).to_json())
    assert math.isclose(sparse["qubits"]["0"]["t1_us"], 40.0, abs_tol=1e-9)
    assert math.isclose(sparse["qubits"]["1"]["t1_us"], 30.0, abs_tol=1e-9)
    assert math.isclose(sparse["qubits"]["2"]["t1_us"], 50.0, abs_tol=1e-9)

    with pytest.raises(ValueError, match="empty"):
        extract_from_iqm(pair, layout=[])
    with pytest.raises(ValueError, match="duplicate"):
        extract_from_iqm(pair, layout=[1, 1])
    with pytest.raises(ValueError, match="negative"):
        extract_from_iqm(pair, layout=[-1, 0])
    with pytest.raises(ValueError, match="not an integer"):
        extract_from_iqm(pair, layout=[1.5, 0])
    with pytest.raises(ValueError, match="outside the calibrated device"):
        extract_from_iqm(pair, layout=[4, 3, 8])


def test_auto_extract_dispatches_wrappers_and_clients():
    wrapper = _iqm_pair("s")
    direct = json.loads(extract_from_iqm(wrapper).to_json())
    detected = json.loads(auto_extract_calibration(wrapper).to_json())
    assert _close(direct, detected)

    class _Observation:
        def __init__(self, dut, value, unit="s", invalid=False):
            self.dut_field = dut
            self.value = value
            self.unit = unit
            self.invalid = invalid

    class _MetricSet:
        def __init__(self, observations):
            self.observations = observations

        def model_dump(self):
            return {
                "observations": [
                    {
                        "dut_field": item.dut_field,
                        "value": item.value,
                        "unit": item.unit,
                        "invalid": item.invalid,
                    }
                    for item in self.observations
                ]
            }

    class _Client:
        def get_quality_metric_set(self, calibration_set_id=None):
            assert calibration_set_id in (None, "cal-1")
            return _MetricSet([_Observation("characterization.model.QB1.t1_time", 15e-6, "s")])

    class _Backend:
        def __init__(self):
            self._iqm_client = _Client()
            self.calibration_set_id = "cal-1"

    client_card = json.loads(auto_extract_calibration(_Client()).to_json())
    assert math.isclose(client_card["qubits"]["0"]["t1_us"], 15.0, abs_tol=1e-9)
    backend_card = json.loads(extract_from_iqm(_Backend()).to_json())
    assert math.isclose(backend_card["qubits"]["0"]["t1_us"], 15.0, abs_tol=1e-9)


def _sparse_metrics(vendor: str) -> dict:
    if vendor == "iqm":
        return {
            "observations": [
                _obs("characterization.model.QB4.t1_time", 30e-6, "s"),
                _obs("characterization.model.QB5.t1_time", 40e-6, "s"),
                _obs("characterization.model.QB9.t1_time", 50e-6, "s"),
                _obs("metrics.rb.prx.drag_crf_sx.QB4.fidelity:par=d2", 0.999, "s"),
                _obs("metrics.rb.prx.drag_crf_sx.QB5.fidelity:par=d2", 0.998, "s"),
                _obs("metrics.rb.prx.drag_crf_sx.QB9.fidelity:par=d2", 0.997, "s"),
                _obs("metrics.irb.cz.slepian_crf.QB4__QB5.fidelity:par=d2", 0.99, "s"),
                _obs("gates.prx.drag_crf_sx.QB4.duration", 40e-9, "s"),
                _obs("gates.prx.drag_crf_sx.QB5.duration", 42e-9, "s"),
                _obs("gates.prx.drag_crf_sx.QB9.duration", 44e-9, "s"),
                _obs("gates.cz.slepian_crf.QB4__QB5.duration", 120e-9, "s"),
            ]
        }
    rows = [[] for _ in range(9)]
    for index, t1 in ((3, 30e-6), (4, 40e-6), (8, 50e-6)):
        rows[index] = [{"name": "T1", "value": t1, "unit": "s"}]
    return {
        "qubits": rows,
        "gates": [
            {"gate": "sx", "qubits": [3], "parameters": [{"name": "gate_error", "value": 0.001}, {"name": "gate_length", "value": 40e-9, "unit": "s"}]},
            {"gate": "sx", "qubits": [4], "parameters": [{"name": "gate_error", "value": 0.002}, {"name": "gate_length", "value": 42e-9, "unit": "s"}]},
            {"gate": "sx", "qubits": [8], "parameters": [{"name": "gate_error", "value": 0.003}, {"name": "gate_length", "value": 44e-9, "unit": "s"}]},
            {"gate": "cz", "qubits": [3, 4], "parameters": [{"name": "gate_error", "value": 0.01}, {"name": "gate_length", "value": 120e-9, "unit": "s"}]},
        ],
    }


_GARNET = """
OPENQASM 2.0;
include "qelib1.inc";
qreg q[9];
creg c[3];
gate r(param0,param1) q0 { u(param0,-(pi/2) + param1,(pi/2) - param1) q0; }
r(0.2, 0.4) q[3];
cz q[3], q[4];
r(0.1, 0.3) q[8];
measure q[3] -> c[0];
measure q[4] -> c[1];
measure q[8] -> c[2];
""".strip()


def test_sparse_compaction_matches_qiskit_and_round_trips_into_the_job():
    iqm_card = extract_from_iqm(_sparse_metrics("iqm"))
    qiskit_card = extract_from_qiskit(_sparse_metrics("qiskit"))
    from znepro import prepare_isa_qasm

    iqm_prepared = prepare_isa_qasm(_GARNET, observable="Z3", calibration=iqm_card, layout=None)
    qiskit_prepared = prepare_isa_qasm(_GARNET, observable="Z3", calibration=qiskit_card, layout=None)
    assert iqm_prepared.physical_qubits == [3, 4, 8]
    assert qiskit_prepared.physical_qubits == [3, 4, 8]
    assert _close(
        json.loads(iqm_prepared.calibration.to_json()),
        json.loads(qiskit_prepared.calibration.to_json()),
        tol=1e-9,
    )
    remapped = json.loads(iqm_prepared.calibration.to_json())
    assert math.isclose(remapped["qubits"]["0"]["t1_us"], 30.0, abs_tol=1e-9)
    assert math.isclose(remapped["qubits"]["1"]["t1_us"], 40.0, abs_tol=1e-9)
    assert math.isclose(remapped["qubits"]["2"]["t1_us"], 50.0, abs_tol=1e-9)
    assert (remapped["edges"][0]["q0"], remapped["edges"][0]["q1"]) == (0, 1)

    payload = json.loads(
        ZNEProClient.build_job_json(
            _GARNET,
            {"000": 8},
            observable="Z3",
            calibration=iqm_card,
            backend_name="Garnet",
            shots=8,
        )
    )
    assert payload["backend_name"] == "Garnet"
    assert payload["physical_qubit_map"] == [3, 4, 8]
    assert "gate r(param0,param1) q0" in payload["qasm"]
    assert math.isclose(payload["hardware_calibration"]["qubits"]["0"]["t1_us"], 30.0, abs_tol=1e-9)
    assert math.isclose(payload["hardware_calibration"]["edges"][0]["gate_time_2q_ns"], 120.0, abs_tol=1e-6)


_LAYOUT = [4, 3, 8]


def _three_qubit_iqm() -> dict:
    return {
        "observations": [
            _obs("characterization.model.QB4.t1_time", 30e-6, "s"),
            _obs("characterization.model.QB5.t1_time", 40e-6, "s"),
            _obs("characterization.model.QB9.t1_time", 50e-6, "s"),
            _obs("metrics.irb.cz.slepian_crf.QB4__QB5.fidelity:par=d2", 0.99, "s"),
            _obs("metrics.irb.cz.slepian_crf.QB5__QB9.fidelity:par=d2", 0.98, "s"),
        ]
    }


def _three_qubit_qiskit() -> dict:
    rows: list[list[dict]] = [[] for _ in range(9)]
    for index, t1 in ((3, 30e-6), (4, 40e-6), (8, 50e-6)):
        rows[index] = [{"name": "T1", "value": t1, "unit": "s"}]
    return {
        "qubits": rows,
        "gates": [
            {"gate": "cz", "qubits": [3, 4], "parameters": [{"name": "gate_error", "value": 0.01}]},
            {"gate": "cz", "qubits": [4, 8], "parameters": [{"name": "gate_error", "value": 0.02}]},
        ],
    }


def test_same_layout_twice_keeps_the_remapped_card():
    from znepro import prepare_isa_qasm

    iqm_card = extract_from_iqm(_three_qubit_iqm(), layout=_LAYOUT)
    qiskit_card = extract_from_qiskit(_three_qubit_qiskit(), layout=_LAYOUT)
    assert tuple(iqm_card.applied_layout) == tuple(_LAYOUT)
    assert tuple(qiskit_card.applied_layout) == tuple(_LAYOUT)
    assert "applied_layout" not in iqm_card.to_json()
    for card in (iqm_card, qiskit_card):
        prepared = prepare_isa_qasm(_GARNET, calibration=card, layout=_LAYOUT)
        assert prepared.calibration.qubit_count() == 3
        assert prepared.calibration.edge_count() == 2
        assert tuple(prepared.calibration.applied_layout) == tuple(_LAYOUT)


def test_mismatched_second_layout_and_empty_remap_raise():
    from znepro import prepare_isa_qasm

    card = extract_from_iqm(_three_qubit_iqm(), layout=_LAYOUT)
    with pytest.raises(ValueError, match="already extracted with a different layout"):
        prepare_isa_qasm(_GARNET, calibration=card, layout=[8, 3, 4])
    physical = extract_from_iqm(_three_qubit_iqm())
    assert physical.applied_layout is None
    idle = "OPENQASM 2.0;\nqreg q[6];\ncreg c[1];\nh q[5];\nmeasure q[5] -> c[0];\n"
    with pytest.raises(ValueError, match="matched no qubits"):
        prepare_isa_qasm(idle, calibration=physical)


def test_calibration_snapshot_wrapper_and_unknown_source():
    snap = _three_qubit_iqm()
    wrapped = {"calibration_snapshot": snap}
    direct = json.loads(extract_from_iqm(snap).to_json())
    assert _close(json.loads(extract_from_iqm(wrapped).to_json()), direct)
    assert _close(json.loads(auto_extract_calibration(wrapped).to_json()), direct)
    with pytest.raises(ValueError, match="did not match a supported format"):
        auto_extract_calibration({"not_a_calibration": True})
