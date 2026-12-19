# Quickstart

[![Open In Colab](https://colab.research.google.com/assets/colab-badge.svg)](https://colab.research.google.com/github/Znepro/znepro-python/blob/main/examples/quickstart_colab.ipynb)

Video: [Install and first run](https://www.youtube.com/watch?v=SOEr-U80EJ4)

One hardware execution becomes one R2 ticket. Production Engine `v0.2.0` is single-execution ($\lambda = 1$) post-processing: calibrated single-run channel recovery on that histogram, with zero extra circuits, zero noise-stretching runs, and zero ancilla qubits. The client sends OpenQASM, the measured bitstring histogram, the target observable, and an optional calibration card.

A direct console key and an AWS Marketplace key are both `znepro_live_...` values in `ZNEPRO_API_KEY`. The SDK call does not change.

- Direct console: sign up at [https://www.znepro.com](https://www.znepro.com). A card-verified account starts with 25,000 EMS. A dual collaborator referral adds 10,000 EMS. Prepaid wallet top-ups start at $10.
- AWS Marketplace: subscribe at [ZNEPro Quantum Error Mitigation Platform](https://aws.amazon.com/marketplace/pp/prodview-57wqi7fpn22oy) (25,000 free EMS), then bind a work email at [https://www.znepro.com/aws-marketplace](https://www.znepro.com/aws-marketplace). Later sign-in is [https://www.znepro.com/aws/login](https://www.znepro.com/aws/login). Overage is metered as `kilo_effective_shots` (1 unit = 1,000 overage EMS, with sub-1,000 EMS carry-over).

One ticket is `max(100, round(min(shots, 4000) * w(N_active)))` EMS, where `N_active` is the number of active qubits: `w = 0.05` for 1–6, `0.25` for 7–14, `0.50` for 15–24, and `1.00` for 25+. A calibration card and extra commuting observables on the same histogram add 0%. When the safety guard returns the raw expectation unchanged (`passthrough_guard`), completed tickets settle at `min(10, full_ems)` EMS, and failed tasks charge `0` EMS. Live tickets need at least 2,000 shots.

The default API host is `https://api.znepro.com`. Histogram character `i` is `q[i]` (`q0_left`). Pauli index `i` in `"ZII"` is the same qubit. Pass `bit_order="qiskit"` when `counts` come from `get_counts()`. Joint and multi-term Pauli observables are accepted up to 4,096 qubits (indices `0-4095`).

## Python

```bash
pip install znepro
```

```python
import os
from znepro import ZNEProClient

client = ZNEProClient(api_key=os.environ["ZNEPRO_API_KEY"])
result = client.submit_job(
    qasm="OPENQASM 2.0;\ninclude \"qelib1.inc\";\nqreg q[1];\nh q[0];\n",
    counts={"0": 2100, "1": 1900},
    shots=4000,
    observable="Z",
    hardware_backend="ibm_fez",
    calibration=None,
)
print(result.mitigated_expectation)
```

`submit_job` runs the ticket lifecycle:

1. `POST /api/v1/client/tasks/init`
2. Seal the job JSON with the one-time key and `PUT` it to the presigned URL
3. `POST /api/v1/client/tasks/commit`
4. Poll the result object, or `GET /v1/tasks/{task_id}`

Leave the API key in the environment (`ZNEPRO_API_KEY`). Do not commit it.

## Rust

```rust
use std::collections::BTreeMap;
use znepro_sdk::{QubitLayout, ZneproJobRequest, PATH_CLIENT_TASK_INIT};

fn main() {
    let mut counts = BTreeMap::new();
    counts.insert("0".into(), 2100);
    counts.insert("1".into(), 1900);
    let job = ZneproJobRequest::single(
        "OPENQASM 2.0;\nqreg q[1];\nh q[0];\n",
        counts,
        None,
    );
    assert!(job.to_json_value().get("hardware_calibration").is_none());
    assert!(job.to_json_value().get("hardware_scales").is_none());
    assert_eq!(PATH_CLIENT_TASK_INIT, "/api/v1/client/tasks/init");
    let _ = QubitLayout::LogicalToPhysical(vec![0]);
}
```

## Calibrated job

Pass a `HardwareCalibration` from one of the five adapters. The JSON field `hardware_calibration` is present only when a card is attached. The zero-telemetry payload omits that field entirely.

See [hardware-adapters.md](hardware-adapters.md) and [wire-schema-and-receipts.md](wire-schema-and-receipts.md).

## Logical vs. Transpiled (ISA) Circuits on Real IBM Hardware

For a real IBM Quantum run (`SamplerV2` or `EstimatorV2`), pass the transpiled ISA circuit. Device attenuation comes from the physical `cz` / `ecr` gates and from the routing `SWAP`s added during transpilation, which the logical circuit does not contain.

`qiskit.qasm2.dumps(isa_circuit)` emits the full backend register (`qreg q[127]` or `qreg q[156]`) with physical qubit indices. ZNEPro compacts the idle wires, so a 10-qubit circuit on a 156-qubit Heron processor is metered and solved as a 10-qubit circuit. `physical_qubits` keeps the backend ids for calibration, and `measure q[p] -> c[m]` keeps the classical bit `c[m]`.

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

`prepare_isa_qasm(isa_circuit, observable=observable, layout=isa_circuit.layout)` maps a logical observable through that layout onto the same compacted wires. `submit_job` and `mitigate` compact a wide register automatically. Eagle `qreg q[127]`, Rigetti `qreg q[108]`, Heron `qreg q[156]`, and `qreg q[256]` all follow that rule. `ecr` is kept. `measure q[p] -> c[m]` keeps `c[m]`.

The result is a `MitigationResult`. Read `result.mitigated_expectation`. Weight a Hamiltonian on the client:

```python
result.mitigated_expectation
result.compute_weighted_energy({"Z0 Z1": -0.5, "X0": 0.2}, offset=-1.1)
wallet = client.wallet()
wallet.ems_balance
```
