# Hardware adapters

Video: [Adding ZNEPro to a Qiskit pipeline](https://www.youtube.com/watch?v=OYuHyvVnQZA)

Production Engine `v0.2.0` builds the calibration card on the server from the telemetry these adapters extract. Each adapter reads vendor telemetry and emits the canonical `hardware_calibration` object. Joint and multi-term Pauli observables are accepted up to 4,096 qubits (indices `0-4095`). A partial card does not copy the median of the measured rows into `default_error_1q` or `default_error_2q`, so unmeasured qubits and edges stay on the uncalibrated model. A scalar readout fidelity `F` becomes the symmetric pair `(1-F)/2`. `NaN`, infinities, and values outside the physical bounds are dropped. Qubit and edge maps are serialized in deterministic order.

Layout remapping projects a full-chip table onto the physical qubits used by a transpiled circuit. Pass `layout` as a logical-to-physical list. Edges that touch an unmapped qubit are removed.

## IBM Quantum (Qiskit)

`extract_from_qiskit(backend, layout=isa_circuit)` reads a `BackendV2` or `Target`, including `ibm_fez` (IBM Heron r2, 156 qubits). Virtual `rz` gates are ignored so a zero-duration frame change is not treated as a physical error. Asymmetric readout probabilities are kept when the backend exposes them. Pass `hardware_backend="ibm_fez"` on `submit_job` when that is the device, and `bit_order="qiskit"` when `counts` come from `get_counts()`.

```python
from znepro import extract_from_qiskit
calibration = extract_from_qiskit(backend, layout=[10, 11, 12])
```

## AWS Braket

`extract_from_braket(device, layout=[0, 1, 2])` accepts standardized gate-model properties and provider payloads for Rigetti (including `Cepheus-1-108Q`, 108 qubits), IonQ, and IQM. IQM's 1-based node labels are rewritten to 0-based OpenQASM indices.

## Google Cirq (`znepro[cirq]`)

`mitigate_cirq` reads one `cirq.Circuit` and one `cirq.Result` (or an OpenQASM 2 string and a counts dict). When `qubit_order` is omitted it is `tuple(sorted(circuit.all_qubits()))`. That same tuple is the OpenQASM register order, the histogram order, and the calibration order. Bit `i` is `qubits[i]`, so `"ZZIII"` is Z on qubits 0 and 1 whether `cirq.measure` used one key or `m0`, `m1`, … and whether those arguments were permuted. Non-OpenQASM gates (`ISwapPowGate`, fractional `HPowGate` / `CZPowGate`) are decomposed before export. A gate that still cannot be written as OpenQASM 2 raises `ValueError` and does not open a ticket.

`hardware_backend` is the published device id, for example `"google_weber"`, `"ionq_aria"`, `"pasqal_fresnel"`, or `"aqt_ibex"`. Omitting it stores `superconducting`. `ZNEPRO_API_KEY` is read only when you do not pass `api_key` or an existing client.

```python
import os
import cirq
from znepro import ZNEProClient, mitigate_cirq

qubits = cirq.LineQubit.range(5)
circuit = cirq.Circuit(
    cirq.H(qubits[0]),
    cirq.CNOT(qubits[0], qubits[1]),
    cirq.measure(*qubits, key="m"),
)
sampled = cirq.Simulator().run(circuit, repetitions=4000)
result = mitigate_cirq(circuit, sampled, observable="ZZIII", api_key=os.environ["ZNEPRO_API_KEY"])

client = ZNEProClient(api_key=os.environ["ZNEPRO_API_KEY"])
same = client.mitigate_cirq(circuit, sampled, observable="ZZIII", hardware_backend="ionq_aria")
```

`extract_from_cirq(metrics, qubit_order=[...])` maps `GridQubit` names, parallel entangling errors, and asymmetric `p00` / `p11` readout onto those same indices. Two-qubit keys may be `((0, 0), (0, 1))`, `"(0, 0)-(0, 1)"`, `"(0, 0),(0, 1)"`, `"(0, 1)"`, or `"0_1"`.

## Quantinuum and TKET

`extract_from_pytket(backend_info)` reads node and edge error tables, QCCD memory times, and 2x2 readout confusion matrices.

## Neutral atom

`build_neutral_atom_calibration(...)` builds a zoned Rydberg card for QuEra, Pasqal, or Atom Computing. Bright-state atom loss is folded into the asymmetric measurement error `prob_meas0_prep1`.

```python
from znepro import build_neutral_atom_calibration
card = build_neutral_atom_calibration(
    num_qubits=8,
    cz_fidelity=0.995,
    single_qubit_fidelity=0.9992,
    t1_s=4.0,
    t2_ms=15.0,
    readout_error=0.008,
    atom_loss_prob=0.004,
)
```

Server-only control flags are not part of this public schema and are never written into the JSON.
