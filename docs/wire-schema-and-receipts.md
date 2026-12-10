# Wire schema and receipts

Videos: [Inputs: circuit, counts, observables, and bit order](https://www.youtube.com/watch?v=f8WOinoywBA) · [Options and calibration](https://www.youtube.com/watch?v=PbjHb6FT9zQ)

## Job object

A primary job is one histogram:

```json
{
  "qasm": "OPENQASM 2.0;\nqreg q[1];\nh q[0];\n",
  "shots": {"0": 2100, "1": 1900},
  "backend_name": "superconducting"
}
```

`hardware_scales` is absent on this path. An optional offline helper can still attach pre-measured scale rows for benchmark harnesses. Production applications use the histogram form.

`shots` keys are `q0_left`. Character `0` is `q[0]`, character `i` is `q[i]`, and character `n-1` is `q[n-1]`. A Pauli string uses the same index: `"ZII"` places `Z` on `q[0]`, `"IZI"` places `Z` on `q[1]`, and `"IIZ"` places `Z` on `q[2]`. Braket, Cirq, and pytket histograms already use this order. Qiskit `get_counts()` stores `q[0]` in the last character; pass `bit_order="qiskit"` and the client reverses each key before the object is sealed.

## Calibration card

Present only on the calibrated arm. The zero-telemetry arm omits the object.

| Field | Unit | Range |
|---|---|---|
| `t1_us`, `t2_us` | microseconds | strictly positive |
| `gate_time_1q_ns`, `gate_time_2q_ns` | nanoseconds | strictly positive |
| `error_1q`, `error_2q` | gate infidelity | `[0, 0.999999]` |
| `prob_meas1_prep0` | P(meas 1 given prep 0) | `[0, 0.5]` |
| `prob_meas0_prep1` | P(meas 0 given prep 1) | `[0, 0.5]` |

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

Qubit keys are the logical OpenQASM indices after layout remap.

## Ticket routes

| Step | Method | Path |
|---|---|---|
| Mint ticket | POST | `/api/v1/client/tasks/init` |
| Upload job JSON | PUT | presigned URL from init |
| Queue | POST | `/api/v1/client/tasks/commit` |
| Status | GET | `/v1/tasks/{task_id}` |

The init body carries `target_observable` and an optional `hardware_backend` (for example `"ibm_fez"`). The uploaded object is the job JSON above. Presigned query strings are credentials and must not be stored in a repository. The API bearer is sent only to the API origin, never to the presigned storage host.

API traffic uses TLS 1.2 or newer. Stored API keys are HMAC/SHA-256 hashes. The sealed receipt reports `engine_version: "0.2.0"` on Production Engine `v0.2.0`. Payload bytes are ephemeral and isolated per tenant.

## Raw HTTP JSON receipt

The sealed object keeps scalars under `metrics`. `joint_terms`, when present, is a list of Pauli rows. `raw_energy` and `mitigated_energy` are the service totals, before a caller Hamiltonian.

```json
{
  "job_id": "task-1",
  "status": "COMPLETED",
  "metrics": {
    "raw_expectation": 0.4,
    "mitigated_expectation": 0.5,
    "std_error": 0.01
  },
  "joint_terms": [
    {"pauli": "Z0 Z1", "mitigated_expectation": 0.5}
  ],
  "raw_energy": 0.4,
  "mitigated_energy": 0.5
}
```

A receipt may name the raw hardware value `unmitigated_expectation` or `raw_hardware_expectation` instead of `raw_expectation`. Some status documents also copy `mitigated_expectation` to the top level. These fields stay on the JSON object:

- `status`, `job_id`, `task_id`
- `backend_name`, `target_observable` when set
- `total_shots`, `execution_time_ms`
- `metrics.mitigated_expectation`
- `metrics.unmitigated_expectation` or `metrics.raw_expectation`
- `metrics.std_error` when the service sends it
- `metrics.mitigation_factor`, `metrics.mitigation_method`
- `joint_terms`: per-Pauli mitigated expectations
- `raw_energy` and `mitigated_energy`

## Python SDK `MitigationResult`

`submit_job`, `mitigate`, and `submit_and_wait` return a `MitigationResult`. The canonical read is the attribute. These three expressions are the same number when the value is present in either place:

```python
result.mitigated_expectation
result["mitigated_expectation"]
result["metrics"]["mitigated_expectation"]
```

`result.raw_expectation` reads `raw_expectation`, then `unmitigated_expectation`, then `raw_hardware_expectation`. `result.std_error`, `result.joint_terms`, `result.raw_energy`, `result.mitigated_energy`, `result.calibration_applied`, `result.job_id`, and `result.engine_version` follow the same rule: a value stored only inside `metrics` is also visible as an attribute and as a top-level key. `result["status"]` remains the raw status string. `result.to_dict()` returns one object in which the top-level scalars and `metrics` agree.

`result.compute_weighted_energy(hamiltonian, offset=0.0)` applies `sum(c_i * joint_terms[P_i]) + offset` on the client. `hamiltonian` is a map of Pauli label to coefficient, or a list of `(coefficient, Pauli)` pairs.

`GET /v1/direct/wallet` returns `ems_balance` together with `wallet_balance_micro_usd` and `reserved_micro_usd`.

When the service applied a calibration card it also attests that use:

- `server_calibration_used` is true on the calibrated arm and false on the zero-telemetry arm
- `server_calibration_sha256` is the canonical hash of the card that was applied
- `calibration_applied` and `calibration_sha256` repeat that attestation under the client-facing names

Those fields are the confirmation that the card was used. A client must not invent them from the request it sent. If the receipt omits them, a comparison that depends on calibration remains provisional. Any further receipt keys are retained on the status document.

`server_version` and `clipping_policy`, when present, must stay constant across a paired run. An optional `unclipped_estimate` is the value before a physical-range projection, when the service publishes one.
