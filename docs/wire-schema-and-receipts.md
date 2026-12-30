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

## Clipped expectations

The Python accessors in this section require `znepro` `1.4.7` or later. Starting with Engine `0.2.2`, a completed receipt reports whether any expectation was clipped to the physical range `[-1, 1]`. The fields appear at the top level and again inside `metrics`, on both the sealed receipt and `GET /v1/tasks/{task_id}`.

| Field | Type | Meaning |
|---|---|---|
| `bounds_applied` | bool | `true` when at least one expectation on the receipt was clipped. |
| `clipped_terms` | list of strings | Pauli labels of the clipped expectations, spelled as on the receipt. Empty when nothing was clipped. |
| `quality_warning` | string | Warning text for the job. Omitted when there is nothing to report. |
| `std_error` | number | Standard error of the primary expectation. Equal to `propagated_std_error`. |

Each `joint_terms` row carries its own `bounds_applied`, `std_error`, and `propagated_std_error`.

`bounds_applied` records an actual clip. A measured value of exactly `1.0` or `-1.0` that needed no clipping has `bounds_applied: false`. Making several observables consistent with each other does not set the flag by itself. When several observables are returned together, a term clipped earlier can end up inside `[-1, 1]` after the terms are made consistent with each other, so read the flag and do not infer it from the value. Clipping is tracked for single-run jobs.

When `bounds_applied` is `true`, `quality_warning` contains this message:

```text
Clipped to [-1, 1]: Z0, Z1 Z2. The reported error reflects pre-clipping measurement uncertainty and should be interpreted with care.
```

Labels are separated by `", "`. If the job already had a warning, that warning comes first and the two are joined with `"; "`, for example `below_shot_noise_floor; Clipped to [-1, 1]: Z0. ...`. Match on substrings, because the text can hold more than one warning.

For a clipped term, `std_error` describes the measurement uncertainty of the estimate before it was clipped. It keeps the scale of that uncertainty visible, but an interval drawn around the clipped value is not a calibrated confidence interval. Use it with care in downstream fits. The top-level `std_error` always belongs to the primary observable. If only other terms were clipped, read their errors from `joint_terms`. Unclipped terms report the same error as before.

```python
result = client.submit_job(qasm, counts, observable="Z0", observables=["Z0", "Z1"])

if result.bounds_applied:
    print(result.clipped_terms, result.quality_warning)

for label, detail in result.joint_term_details.items():
    print(label, detail["mitigated_expectation"], detail.get("std_error"), detail.get("bounds_applied"))
```

- `result.bounds_applied`, `result.clipped_terms`, and `result.quality_warning` read the top level first, then `metrics`. They return `None` when the field is absent, which is the case for receipts from engines before `0.2.2`.
- `result.joint_terms` remains a map of label to float. `result.joint_term_details` uses the same labels and returns a copy of each full row, including `bounds_applied`, `std_error`, `propagated_std_error`, `applied_gain`, `gain_capped`, and `gain_cap_reason` when present.
- `result["bounds_applied"]` and `result.to_dict()` expose these fields at the top level even when the response stored them only in `metrics`.
- When a completed job has `bounds_applied` set to `true`, the client issues one `UserWarning` containing the warning text. Loading a receipt with `MitigationResult.from_document` and reading attributes never warn. Use `warnings.filterwarnings` to silence or escalate it.

## `gain_cap_reason` values

`gain_cap_reason` explains how the gate-error correction (`applied_gain`) was set. The top-level and `metrics` value describes the primary observable, and each `joint_terms` row has its own. A gain of `1` means that stage left the expectation unchanged. Readout correction is a separate stage and still applies. The field can be absent on jobs that do not use this correction path.

| Value | Effect on gain | Meaning |
|---|---|---|
| `unconstrained` | Unchanged | The full correction was applied, or no correction was needed. |
| `below_shot_noise_floor` | Held at 1 | The measured signal is too small to separate from shot noise, so no gate-error correction was applied. More shots may help. |
| `transverse_phase_ambiguous` | Held at 1 | The signal of an X or Y observable is too weak for its sign to be trusted, so no gate-error correction was applied. |
| `transverse_regularized` | Reduced | On a circuit with fractional rotations and no calibration card, the correction was kept conservative. |
| `wiener_shrinkage` | Reduced | The correction was scaled down because the signal, or the expected correction, is small compared with shot noise. |
| `variance_regularized` | Reduced | The standard correction for this circuit and calibration was applied. It is slightly smaller than a full inversion of the estimated noise, which limits how much noise is amplified. |
| `pauli_knee` | Reduced | The corrected value was close to the limit of the physical range and was compressed smoothly to stay inside it. |
| `near_zero_snr_guard` | Held at 1 | A large correction would have amplified a weak signal, so the value from before the gate-error correction was kept. |

Treat an unfamiliar value from a later engine as informational.
