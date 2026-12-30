# ZNEPro SDK (`znepro` / `znepro-sdk`)

[![PyPI](https://img.shields.io/pypi/v/znepro)](https://pypi.org/project/znepro/)
[![Python](https://img.shields.io/pypi/pyversions/znepro)](https://pypi.org/project/znepro/)
[![License](https://img.shields.io/badge/license-Apache--2.0-blue)](https://github.com/Znepro/znepro-python/blob/main/LICENSE)
[![Qiskit Ecosystem](https://qisk.it/e-7b8f07f7)](https://qiskit.github.io/ecosystem/p/7b8f07f7/)
[![Qiskit 2.x](https://img.shields.io/badge/Qiskit-2.x-6929c4)](https://qiskit.github.io/ecosystem/p/7b8f07f7/)
[![Open In Colab](https://colab.research.google.com/assets/colab-badge.svg)](https://colab.research.google.com/github/Znepro/znepro-python/blob/main/examples/quickstart_colab.ipynb)

## Quick start

```bash
pip install "znepro[qiskit]"
export ZNEPRO_API_KEY=znepro_live_...
```

This is the IBM path from `examples/qiskit_ibm_quickstart.py`. The literal counts are already `q0_left`.

```python
import os

from znepro import ZNEProClient, extract_from_qiskit
from qiskit_ibm_runtime import QiskitRuntimeService

service = QiskitRuntimeService()
backend_name = os.environ.get("QISKIT_BACKEND", "ibm_fez")
backend = service.backend(backend_name)
calibration = extract_from_qiskit(backend, layout=None)
client = ZNEProClient(api_key=os.environ["ZNEPRO_API_KEY"])
result = client.submit_job(
    qasm="OPENQASM 2.0;\ninclude \"qelib1.inc\";\nqreg q[2];\nh q[0];\ncx q[0],q[1];\n",
    counts={"00": 3100, "01": 400, "10": 350, "11": 150},
    shots=4000,
    observable="ZZ",
    hardware_backend=backend_name,
    calibration=calibration,
)
print(result.mitigated_expectation)
```

The sections below keep the install extras, the OpenQASM ticket, and the other adapters.

Official open-source client and multi-platform hardware calibration extractor for the **ZNEPro** Quantum Error Mitigation (QEM) service. Project home: https://znepro.com — documentation: https://znepro.com/docs

Built around a zero-internal-dependency Rust core with native Python `abi3` bindings (`Python >= 3.10`), this SDK normalizes raw device telemetry—coherence times ($T_1, T_2$), native 1Q/2Q gate infidelities, gate durations, and asymmetric readout assignment errors—into deterministic JSON payloads for the live **R2 ticket** API at `https://api.znepro.com`.

**Primary contract:** one hardware execution (OpenQASM + bitstring histogram + target observable, optional calibration) → one R2 ticket. Callers do **not** fold circuits or submit multi-scale sweeps; the service performs single-run mitigation server-side. Pre-measured multi-scale sample arrays remain available only as an optional offline / benchmark helper.

**Production Engine `v0.2.0`** is single-execution ($\lambda = 1$) post-processing middleware. It applies calibrated single-run channel recovery post-processing to that one recorded histogram: zero extra circuits, zero noise-stretching runs, and zero ancilla qubits. A completed receipt carries `engine_version: "0.2.0"`. The same `pip install znepro` client and the `ZNEPRO_API_KEY` environment variable accept both a direct console key and an AWS Marketplace key.

---

## Key Capabilities

- **R2 Ticket Workflow:** `POST /api/v1/client/tasks/init` → PUT the job JSON to the returned presigned URL → `POST /api/v1/client/tasks/commit` → poll the result object (or `GET /v1/tasks/{task_id}`). The API bearer is not attached to the presigned storage request.
- **Single-Run Primary Jobs:** Build one-shot bitstring histograms (`shots`) with optional `hardware_calibration`. Multi-scale `hardware_scales` payloads are optional for offline harnesses only.
- **Wire histogram (`q0_left`):** `bitstring[0]` is `q[0]`, `bitstring[i]` is `q[i]`, and Pauli index `i` in `"ZII"` is `q[i]`. `bit_order="braket"` keeps keys unchanged. `bit_order="qiskit"` reverses each `get_counts()` key onto that order.
- **Production Engine `v0.2.0` calibration cards** for five adapter families. The server attaches the card; the client does not run a second circuit.
  - **AWS Braket:** Rigetti (including `Cepheus-1-108Q`, 108 qubits), IonQ, and IQM
  - **IBM / Qiskit:** including `ibm_fez` (IBM Heron r2, 156 qubits)
  - **Google Cirq**
  - **Quantinuum / TKET**
  - **Neutral-atom QPUs:** QuEra, Pasqal, and Atom Computing
- **Observable scale:** joint and multi-term Pauli observables up to **4,096 qubits** (indices `0-4095`).
- **Automatic Transpile Layout Remapping:** Projects full-chip calibration tables onto the physical-to-logical qubit subset used by a transpiled OpenQASM circuit.
- **Strict Numerical Sanitization:** Scrubs `NaN`, `Inf`, and non-physical values inside Rust, imputes missing device defaults from calibrated medians, and guarantees deterministic `BTreeMap` JSON serialization.
- **Zero Runtime Bloat:** Neither the Python wheel nor the Rust crate requires vendor quantum SDKs unless you pass live vendor objects at runtime.

---

## Getting an API Key

Both channels issue a `znepro_live_...` key. Pass it as `ZNEPRO_API_KEY`. The SDK call is the same either way. The ticket API default remains `https://api.znepro.com`.

### Option A — Direct web console (No credit card required)

Sign in at https://www.znepro.com with **GitHub**, **Google**, or a work/academic email (or a passwordless email one-time code) to open the console and mint a `znepro_live_...` key immediately:

- **Instant Starter Tier (No card required):** Eligible GitHub, Google, and work/academic email sign-ins receive **10,000 free effective measurement shots (EMS)** instantly—enough for 2–4 live single-run ($\lambda = 1$) hardware jobs right away (up to 5 committed sandbox tickets / 24h).
- **Card-Verified Upgrade:** Verify a card anytime ($0 charge) to unlock the remaining **+15,000 EMS** (**25,000 free EMS total**) and lift daily sandbox rate limits. A dual collaborator referral adds **10,000 EMS**. Prepaid wallet top-ups start at $10.

### Option B — AWS Marketplace

Subscribe to [ZNEPro Quantum Error Mitigation Platform](https://aws.amazon.com/marketplace/pp/prodview-57wqi7fpn22oy). Registration includes **25,000 free EMS**. After subscribe, complete the one-time redirect to [https://www.znepro.com/aws-marketplace](https://www.znepro.com/aws-marketplace) and bind a work email with a one-time code.

Returning subscribers sign in at [https://www.znepro.com/aws/login](https://www.znepro.com/aws/login) with the work email, the last 6 digits of the 12-digit AWS account ID, and an email one-time code. That session opens the **1x Mitigation Workbench** and the `znepro_live_...` key manager.

AWS metered overage uses the unit `kilo_effective_shots`: **1 unit = 1,000 overage EMS**. A remainder under 1,000 EMS carries forward automatically. One ticket is `max(100, round(min(shots, 4000) * w(N_active)))` EMS, where `N_active` is the number of active qubits: `w = 0.05` for 1–6, `0.25` for 7–14, `0.50` for 15–24, and `1.00` for 25+. A calibration card and extra commuting observables on the same histogram add 0%. When the safety guard returns the raw expectation unchanged (`passthrough_guard`), completed tickets settle at `min(10, full_ems)` EMS, and failed tasks charge `0` EMS. Live tickets need at least 2,000 shots. The meter does not add a circuit execution. Direct console accounts use the same EMS definition.

## Installation

### Python (`pip`)

```bash
pip install znepro
```

Optional extras:

```bash
pip install "znepro[qiskit]"
pip install "znepro[braket]"
pip install "znepro[cirq]"
pip install "znepro[pytket]"
pip install "znepro[guppy]"
pip install "znepro[cudaq]"
```

`znepro[guppy]` installs `guppylang` and `selene-sim`. The Selene helpers also run without that extra: shot records are read from `shot.entries`. `znepro[cudaq]` and `znepro[cirq]` install NVIDIA CUDA-Q and Cirq. Those helpers import the extra only when a circuit object must be translated, so `pip install znepro` stays free of both packages. An OpenQASM string and a counts dict do not import them.

```python
from znepro import estimate_ems, sanitize_dynamic_qasm

estimate_ems(8000, 10)  # 1000 EMS; 10 is N_active (w = 0.25), and shots above 4,000 stay capped
estimate_ems(8000, 10, n_observables=10)  # still 1000 EMS; extra commuting observables add 0%
sanitize_dynamic_qasm("if(m[0]==1) cx q[0],q[1];")
```

### Rust

Build the crate from source in this repo and add that path to your `Cargo.toml`. Dependencies are only `serde`, `serde_json`, and `thiserror`.

---

## Live R2 Ticket Routes

| Step | Method | Path |
|---|---|---|
| Mint ticket | `POST` | `/api/v1/client/tasks/init` |
| Upload job JSON | `PUT` | *presigned URL from init* |
| Queue task | `POST` | `/api/v1/client/tasks/commit` |
| Status / result | `GET` | `/v1/tasks/{task_id}` |
| Sealed receipt | `GET` | *presigned `output_presigned_url`* |

`ZNEProClient.submit_job` / `mitigate` / `submit_and_wait` run this flow end-to-end. Do **not** call retired sync shortcuts; the client never posts to them.

---

## Python Quickstart

> **Run in browser (zero local setup):** [Launch the 1-click interactive benchmark in Google Colab](https://colab.research.google.com/github/Znepro/znepro-python/blob/main/examples/quickstart_colab.ipynb).

### 1. Uncalibrated single hardware run (primary)

```python
import os
from znepro import ZNEProClient

# Direct and AWS Marketplace keys both use this variable. A key looks like znepro_live_...
client = ZNEProClient(api_key=os.environ["ZNEPRO_API_KEY"])  # base_url defaults to https://api.znepro.com

# One device execution → one ticket. No circuit folding on the client.
# These literal counts are already q0_left. Pass bit_order="qiskit" for get_counts() keys.
result = client.submit_job(
    qasm="OPENQASM 2.0;\ninclude \"qelib1.inc\";\nqreg q[1];\nh q[0];\n",
    counts={"0": 2100, "1": 1900},
    shots=4000,
    observable="Z",
    hardware_backend="ibm_fez",
    calibration=None,  # omits hardware_calibration from JSON
)
print(result.mitigated_expectation)
```

Equivalent payload builder:

```python
payload = client.build_job_json(
    qasm=qasm_str,
    counts={"0": 2100, "1": 1900},
    shots=4000,
    observable="Z",
    calibration=None,
)
result = client.submit_and_wait(payload, observable="Z", hardware_backend="ibm_fez")
```

### 2. Calibrated single-histogram mitigation

```python
from znepro import ZNEProClient, extract_from_qiskit

calibration = extract_from_qiskit(backend, layout=isa_circuit)
client = ZNEProClient(api_key="znepro_live_...")

result = client.submit_job(
    qasm=qasm_str,
    counts={"00": 3100, "01": 400, "10": 350, "11": 150},
    shots=4000,
    observable="ZZ",
    observables=["ZZ", "XX"],  # optional joint clique labels
    hardware_backend="ibm_fez",
    calibration=calibration,
)
print(result.mitigated_expectation, result.raw_expectation)
```

### 3. Optional offline multi-scale harness (not required)

```python
# Only for pre-measured benchmark arrays. Production apps use submit_job.
payload = client.build_multi_scale_job_json(
    qasm=qasm_str,
    noise_scales=[1.0, 1.5, 2.0],
    expectations=[0.91, 0.84, 0.77],
    shots=4000,
    calibration=None,
)
result = client.submit_and_wait(payload, observable="Z")
```

---

## Hardware Adapter Examples (Python)

```python
import znepro

ibm_cal = znepro.extract_from_qiskit(backend, layout=[10, 11, 12])
braket_cal = znepro.extract_from_braket(aws_device, layout=[0, 1, 2])
cirq_cal = znepro.extract_from_cirq(cirq_metrics_dict, qubit_order=["(0, 0)", "(0, 1)"])
iqm_cal = znepro.extract_from_iqm(iqm_quality_metrics, layout=[3, 4, 8])
tket_cal = znepro.extract_from_pytket(quantinuum_backend.backend_info)
rydberg_cal = znepro.build_neutral_atom_calibration(
    num_qubits=8,
    cz_fidelity=0.995,
    single_qubit_fidelity=0.9992,
    t1_s=4.0,
    t2_ms=15.0,
    readout_error=0.008,
    atom_loss_prob=0.004,
)
print(rydberg_cal.to_json(pretty=True))
```

Normalized `hardware_calibration` JSON (server-side flags are never emitted):

```json
{
  "default_error_1q": 0.001,
  "default_error_2q": 0.01,
  "default_gate_time_1q_ns": 30.0,
  "default_gate_time_2q_ns": 300.0,
  "qubits": {
    "0": {
      "t1_us": 60.0,
      "t2_us": 45.0,
      "error_1q": 0.001,
      "prob_meas1_prep0": 0.008,
      "prob_meas0_prep1": 0.04
    }
  },
  "edges": [{"q0": 0, "q1": 1, "error_2q": 0.01, "gate_time_2q_ns": 300.0}]
}
```

---

## Logical vs. Transpiled (ISA) Circuits on Real IBM Hardware

For a real IBM Quantum run (`SamplerV2` or `EstimatorV2`), pass the **transpiled ISA circuit**. Attenuation on the device comes from the physical two-qubit gates (`cz` / `ecr`) and from the routing `SWAP`s that transpilation inserts. The pre-transpilation logical circuit does not contain that overhead.

`qiskit.qasm2.dumps(isa_circuit)` writes the full backend register, `qreg q[127]` or `qreg q[156]`, and the gate lines keep the physical qubit indices. ZNEPro drops the idle wires. A 10-qubit circuit transpiled onto a 156-qubit Heron processor is metered and solved as a **10-qubit circuit**. The helper still returns `physical_qubits`, so a calibration row for backend qubit 14 stays attached to that device qubit after the wires are renumbered to `0..9`. Classical bits are unchanged: `measure q[14] -> c[3]` becomes `measure q[i] -> c[3]`.

```python
from qiskit.transpiler.preset_passmanagers import generate_preset_pass_manager
import qiskit.qasm2
import znepro

pm = generate_preset_pass_manager(optimization_level=1, backend=backend)
isa_circuit = pm.run(circuit)
isa_observable = observable.apply_layout(isa_circuit.layout)
qasm = qiskit.qasm2.dumps(isa_circuit)
prepared = znepro.prepare_isa_qasm(qasm, observable=isa_observable)
result = client.submit_job(
    prepared.qasm,
    counts,
    observable=prepared.observable,
    hardware_backend="ibm_fez",
    bit_order="qiskit",
)
```

`prepare_isa_qasm(isa_circuit, observable=observable, layout=isa_circuit.layout)` accepts the logical `SparsePauliOp` plus the transpiler layout and produces the same compacted observable. `submit_job` and `mitigate` run this compaction on their own, so a raw `qreg q[156]` payload is still billed and solved on the active wires. The same helper accepts Eagle `qreg q[127]` (`ecr`), Rigetti `qreg q[108]`, and wider registers such as `qreg q[256]`. Native `ecr`, `cz`, `cx`, `sx`, `rz`, `x`, and `id` stay in the compacted program. `measure q[p] -> c[m]` keeps the classical bit `c[m]`.

## Engine 0.2.0 receipts and wallet

A completed `submit_job` / `mitigate` result is a `MitigationResult`. The canonical value is the attribute `result.mitigated_expectation`. `result["mitigated_expectation"]` and `result["metrics"]["mitigated_expectation"]` return that same number, whether the service put it at the top level or only inside `metrics`. `result.raw_expectation` is the raw hardware expectation (`raw_expectation`, or `unmitigated_expectation` when that is the name on the receipt). `result["status"]` still works. `joint_terms` maps each Pauli label to its mitigated expectation. `raw_energy` and `mitigated_energy` are the service totals. They are not multiplied by a chemistry or MaxCut Hamiltonian. Apply that Hamiltonian on the client:

```python
print(result.mitigated_expectation)
energy = result.compute_weighted_energy({"Z0 Z1": -0.5, "X0": 0.2}, offset=-1.1)
energy = result.compute_weighted_energy([(-0.5, "Z0 Z1"), (0.2, "X0")], offset=-1.1)
```

A missing Pauli raises `ValueError`.

From `znepro` `1.4.7`, `result.bounds_applied` and `result.clipped_terms` report expectations that Engine `0.2.2` or later clipped to `[-1, 1]`, and the client issues one `UserWarning` when that happens. `result.joint_term_details` returns the full row for each Pauli label. The [receipt reference](https://github.com/Znepro/znepro-python/blob/main/docs/wire-schema-and-receipts.md#clipped-expectations) explains these fields and the `gain_cap_reason` values.

```python
wallet = client.wallet()
wallet.ems_balance
```

`wallet()` calls `GET /v1/direct/wallet`.

Engine `v0.2.0` calibration cards stay the public formats for IBM Quantum (including `ibm_fez`), Rigetti (`Cepheus-1-108Q`, `Aspen-M-3`), IonQ, IQM, Google Cirq, Quantinuum / TKET, and gate-model neutral atoms (QuEra, Pasqal, Atom Computing). See the hardware-adapter guide.

## Rust Quickstart

```rust
use std::collections::BTreeMap;
use znepro_sdk::{
    extract_from_braket_json, ClientError, QubitLayout, ZneproJobRequest, PATH_CLIENT_TASK_INIT,
};

fn main() -> Result<(), ClientError> {
    let layout = QubitLayout::LogicalToPhysical(vec![10, 11]);
    let calibration = extract_from_braket_json(&braket_dump, Some(&layout))?;

    // Primary: one hardware histogram → one sealed job object.
    let mut counts = BTreeMap::new();
    counts.insert("00".into(), 3500);
    counts.insert("11".into(), 500);
    let job = ZneproJobRequest::single_with_observables(
        "OPENQASM 2.0;\nqreg q[2];\nh q[0];\ncx q[0],q[1];\n",
        counts,
        Some(vec!["ZZ".into()]),
        Some(calibration),
    );
    assert!(job.to_json_value().get("hardware_scales").is_none());
    println!("{}", serde_json::to_string_pretty(&job.to_json_value()).unwrap());

    // Uncalibrated single-run omits hardware_calibration entirely.
    let mut bare = BTreeMap::new();
    bare.insert("0".into(), 4000);
    let uncal = ZneproJobRequest::single("OPENQASM 2.0;\nqreg q[1];\nh q[0];\n", bare, None);
    assert!(uncal.to_json_value().get("hardware_calibration").is_none());
    assert_eq!(PATH_CLIENT_TASK_INIT, "/api/v1/client/tasks/init");
    Ok(())
}
```

Optional offline multi-scale helper (benchmarks only):

```rust
let multi = ZneproJobRequest::multi_scale(
    "OPENQASM 2.0;\nqreg q[1];\n",
    &[1.0, 1.5, 2.0],
    &[0.875, 0.790, 0.612],
    4000,
    None,
    None,
);
```

---

## Zero-trust transport

Traffic to the API uses TLS 1.2 or newer. API keys are stored as HMAC/SHA-256 hashes. The job object travels on a presigned URL, and the API key is not attached to that storage request. The service returns a cryptographically sealed receipt with `engine_version: "0.2.0"`. Payload bytes are ephemeral and isolated per tenant.

## Documentation

- [Quickstart](https://github.com/Znepro/znepro-python/blob/main/docs/quickstart.md) — one hardware run, one R2 ticket, Python and Rust
- [Hardware adapters](https://github.com/Znepro/znepro-python/blob/main/docs/hardware-adapters.md) — IBM Qiskit, AWS Braket, Cirq, TKET, neutral atom
- [Wire schema and receipts](https://github.com/Znepro/znepro-python/blob/main/docs/wire-schema-and-receipts.md) — `hardware_calibration` and receipt attestation
- [Benchmarks](https://github.com/Znepro/znepro-benchmarks) — public case studies. The archived engine 0.1.8 replay of 25 IBM Fez cases has zero-telemetry mean absolute error 0.054999, against 0.061687 for engine 0.1.3. The archived engine `v0.1.4` 100-qubit `ibm_fez` utility baseline reports about a 79% MAE reduction from one noisy histogram. Production is Engine `v0.2.0`.

## Official links

- Documentation: https://www.znepro.com/docs
- AWS Marketplace listing: https://aws.amazon.com/marketplace/pp/prodview-57wqi7fpn22oy
- AWS subscriber sign-in: https://www.znepro.com/aws/login
- Support: https://www.znepro.com/support
- Benchmarks: https://github.com/Znepro/znepro-benchmarks

## Video guide

These videos follow the usage guide, one step at a time.

1. [Install and first run](https://www.youtube.com/watch?v=SOEr-U80EJ4) — [Quickstart](https://github.com/Znepro/znepro-python/blob/main/docs/quickstart.md)
2. [Adding ZNEPro to a Qiskit pipeline](https://www.youtube.com/watch?v=OYuHyvVnQZA) — [IBM Quantum (Qiskit)](https://github.com/Znepro/znepro-python/blob/main/docs/hardware-adapters.md)
3. [Inputs: circuit, counts, observables, and bit order](https://www.youtube.com/watch?v=f8WOinoywBA) — [Wire schema and receipts](https://github.com/Znepro/znepro-python/blob/main/docs/wire-schema-and-receipts.md)
4. [Options and calibration](https://www.youtube.com/watch?v=PbjHb6FT9zQ) — [Calibration card](https://github.com/Znepro/znepro-python/blob/main/docs/wire-schema-and-receipts.md)
5. [Reading the output](https://www.youtube.com/watch?v=xi60BdQ9In0) — Docs: https://www.znepro.com/docs

## NVIDIA CUDA-Q Integration (λ = 1, Zero Extra QPU Shots)

`cudaq.sample` already writes `bitstring[0]` as `q[0]`. `mitigate_cudaq` keeps that order, so `observable="ZZIII"` is Z on qubits 0 and 1. One sample is one ticket. Install with `pip install "znepro[cudaq]"`. The full script is `examples/cudaq_quickstart.py`.

```python
import cudaq
import znepro

counts = cudaq.sample(ghz_kernel, shots_count=4000)
result = znepro.mitigate_cudaq(ghz_kernel, counts, observable="ZZIII")
print(result.mitigated_expectation)
```

## Google Cirq (`znepro[cirq]`, λ = 1, Zero Extra QPU Shots)

`mitigate_cirq` puts `sorted(circuit.all_qubits())` on both the OpenQASM register and the histogram, unless you pass the same `qubit_order` yourself. Bit `i` is that qubit, so `observable="ZZIII"` is Z on qubits 0 and 1. One sample is one ticket. `hardware_backend` is the published device id (`"google_weber"`, `"ionq_aria"`, `"pasqal_fresnel"`, `"aqt_ibex"`, …). Omitting it stores `superconducting`. Install with `pip install "znepro[cirq]"`. The full script is `examples/cirq_quickstart.py`.

```python
import os
import cirq
import znepro

qubits = cirq.LineQubit.range(5)
circuit = cirq.Circuit(cirq.H(qubits[0]), cirq.CNOT(qubits[0], qubits[1]), cirq.measure(*qubits, key="m"))
result = cirq.Simulator().run(circuit, repetitions=4000)
mitigated = znepro.mitigate_cirq(circuit, result, observable="ZZIII", api_key=os.environ["ZNEPRO_API_KEY"])
print(mitigated.mitigated_expectation)

client = znepro.ZNEProClient(api_key=os.environ["ZNEPRO_API_KEY"])
same = client.mitigate_cirq(circuit, result, observable="ZZIII", hardware_backend="google_weber")
```

## Quantinuum Guppy 1.3 & Selene Benchmarks (`v1.2.0`)

Five offline-capable suites exercise Production Engine `v0.2.0` through `znepro==1.2.0` on Guppy 1.3 and Selene. The recorded 8,000-shot receipts are in the benchmarks repository: [quantinuum_guppy_selene](https://github.com/Znepro/znepro-benchmarks/tree/main/quantinuum_guppy_selene).

- **12-qubit TFIM depth sweep (`L = 2..8`).** Mean absolute error is **0.102** for ZNEPro at λ=1, against **0.144** for linear 3-scale ZNE, **0.607** for exponential 3-scale ZNE, and **0.198** raw. Mean H-series HQC is **8.45×** lower (**8.64×** at `L = 8`). At that depth the λ=3 and λ=5 folded circuits fall to **0.0955** and **0.0388**, so linear OLS is **0.3629** and the exponential intercept is **0.0196**, while ZNEPro returns **0.6072** against the ideal **0.5940**. A separate 16,000-shot run reduced the absolute error by **80.45%**.
- **2-logical-qubit Steane `[[7,1,3]]` plus λ=1 residual mitigation.** Out-of-sample residual logical error at depth 5 moves from 0.2785 to 0.3989, reducing the distance to the ideal 0.4913 by 56.55%.
- **Jordan–Wigner H2 and dynamic `if` feedforward.** The 15-term energy error moves from **38.56 mHa** to **27.50 mHa**. The ten commuting Z terms on that recorded receipt shared one ticket and were billed under the prior meter. `sanitize_dynamic_qasm` keeps a mid-circuit conditional gate body.

## Repository layout

| Path | Contents |
|---|---|
| `src/` | Rust schema, layout remapper, R2 client types, five adapters, PyO3 |
| `python/znepro/` | `ZNEProClient` and the vendor-object bridge |
| `examples/` | Customer quickstarts and the public Qiskit benchmark script |
| `benchmarks/braket_case_studies/` | Recorded Braket studies and public receipts |
| [znepro-benchmarks](https://github.com/Znepro/znepro-benchmarks/tree/main/quantinuum_guppy_selene) | Guppy 1.3 and Selene validation for package `1.2.0` |
| `tests/` | Adapter security tests, Python bindings, customer ticket tests, leak scan |

## License

Apache-2.0. Copyright 2026 QRefinery Labs LLC / ZNEPro. See [LICENSE](https://github.com/Znepro/znepro-python/blob/main/LICENSE).
