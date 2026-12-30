# Changelog

## 1.4.7

- Prepared payloads no longer add a `;` after the closing brace of a custom `gate` definition.
- `MitigationResult` exposes `bounds_applied`, `clipped_terms`, and `quality_warning` from Engine 0.2.2 receipts, and `joint_term_details` for the full per-term rows.
- The client issues one `UserWarning` when a completed job has `bounds_applied` set to `true`.
- The receipt docs now describe clipping and the `gain_cap_reason` values.

## 1.4.6

- Named and split OpenQASM registers stay on one flat wire index through canonicalization.
- `extract_from_qiskit(backend)` accepts `datetime`, `date`, and numpy scalars inside `properties().to_dict()`. A properties document that is not JSON falls back to `backend.target`.
- `result.std_error` reads `std_error`, then `propagated_std_error`. `result.mitigation_applied` and `result.billing_mode` are first-class attributes.

## 1.4.5

- `extract_from_iqm(source, layout=None)` builds a calibration card from IQM quality-metric telemetry: asymmetric SSRO readout (`error_0_to_1` / `error_1_to_0`), `T1` / `T2`, PRX and CZ randomized-benchmarking fidelities, and 1Q / 2Q gate durations. It accepts a quality-metric set or wrapper dict, a JSON string, a metric-set object, or a client with `get_quality_metric_set` / `get_calibration_set`, without importing `iqm-client`. It is exported from `znepro`.
- Time units follow the Qiskit card: `t1_us` / `t2_us` in microseconds and `gate_time_1q_ns` / `gate_time_2q_ns` in nanoseconds. An IQM `unit` of `s`, or a missing unit, is seconds; `ms`, `us` and `ns` are scaled. Readout duration is not stored.
- Pass the wrapper dict that includes `qubit_names`. A bare `quality_metric_set` falls back to `QB{k} -> k - 1`, which cannot recover skipped physical labels.
- `auto_extract_calibration` detects IQM sources and dispatches to `extract_from_iqm`. Documents nested under `calibration_snapshot`, and IBM properties wrapped as `format == "ibm_backend_properties"` with `properties`, are unwrapped by `auto_extract_calibration` and `extract_from_qiskit`. An unknown dict raises `ValueError` instead of returning an empty card.
- A card extracted with an explicit `layout` records it in `applied_layout` (client-side only, not part of the wire card). Passing the same `layout` again in `prepare_isa_qasm` keeps the remapped card instead of returning `HardwareCalibration(qubits=0, edges=0)`. A different layout raises `ValueError`. A remap that matches no qubits on a non-empty card raises `ValueError`.

## 1.4.4

- Whole-register `measure q -> c` and `if(<creg>==<int>) measure q -> c` expand to `measure q[i] -> c[i]` before idle-wire compaction. A measured wire with no gate stays active. Mismatched or undeclared registers raise `ValueError`.
- `gate ... { ... }` blocks stay intact across compaction, so formal arguments are not rewritten as device wires. `r` and `prx` are recognized 1-qubit, 2-angle gates. An undefined gate raises `ValueError` before upload.
- `ZNEProTaskFailed` carries `task_id`, `code`, and the untruncated `raw_error` (or `error_message`).
- Receipts keep `gain_cap_reason`, `mitigation_applied`, and `billing_mode`.

## 1.4.3

- `prepare_isa_qasm` applies a `layout` (`layout[q_log] = q_phys`) whenever it is set, including a non-identity permutation of a dense `0..k-1` register. Indexed Paulis such as `Z0`, multi-term and dense Paulis, and `SparsePauliOp` are remapped through the layout and then renumbered by idle-wire compaction. `submit_job` applies the layout once, so the label is not permuted twice.
- A dense Pauli indexed by logical qubits must have length `len(layout)`. A layout with a duplicate, negative, non-integer, or out-of-register physical index, or an empty layout with an observable, raises `ValueError`. `tests/test_layout_permutation.py` covers these cases.
- README adds a short quick start near the top and PyPI, Python and license badges. `CITATION.cff` is added.

## 1.4.2

- `estimate_ems` warns when the caller omits both `active_qubits` and `qasm`. That call used to assume the 25-qubit utility width (`w = 1.00`) without a warning. The package version is 1.4.2.

## 1.4.1

- `estimate_ems` quotes width-scaled EMS as `max(100, round(min(shots, 4000) * w(N_active)))`, so SDK quotes follow the live four-tier wallet.
- README documents the 10,000 EMS cardless starter grant and adds a one-click Colab notebook.
- Benchmark links point at the public benchmarks repository, and quickstart shot counts are aligned.

## 1.4.0

- `mitigate_cirq` submits one Cirq histogram. Omitted `qubit_order` is `tuple(sorted(circuit.all_qubits()))`, shared by the OpenQASM export, the measurement bitstrings, and `extract_from_cirq`. Bit `i` is that qubit, so `ZZIII` is Z on qubits 0 and 1. An OpenQASM string plus a counts dict does not import Cirq.
- Two-qubit calibration keys `((0, 0), (0, 1))`, `"(0, 0)-(0, 1)"`, `"(0, 0),(0, 1)"`, and `"0_1"` map through `qubit_order` onto an edge.

## 1.3.0

- Optional extra `cudaq` installs NVIDIA CUDA-Q. `mitigate_cudaq` accepts a `@cudaq.kernel` or an OpenQASM 2 string and a `SampleResult` or a counts dict. Sample bitstrings are `q0_left` (`bitstring[0]` is `q[0]`), matching a Pauli such as `ZZIII` on qubits 0 and 1. The base install does not require CUDA-Q.

## 1.2.0

- `sanitize_dynamic_qasm` drops `if (<creg> == <int>)` prefixes and `reset` lines before a ticket is sealed, and keeps the conditioned gate. `rz(0.45*pi)` is unchanged. `prepare_isa_qasm` / `submit_job` apply it to OpenQASM strings.
- `estimate_ems(shots, n_observables)` matches a sealed histogram ticket: `max(shots, 2000) + 100`. Ten commuting observables on one ticket bill 8,100 EMS at 8,000 shots. Each extra measurement basis is `n_tickets`.
- `extract_counts_from_selene`, `extract_calibration_from_selene`, and `mitigate_selene_run(..., dry_run=False)` read duck-typed `shot.entries` and a depolarizing error model. `znepro.qec` post-selects Steane `[[7,1,3]]` data syndromes.
- Optional extra `guppy` installs `guppylang>=1.3.0` and `selene-sim>=0.3.8`. Core dependencies are unchanged.
- Engine 0.2.0 validation on one 12-qubit TFIM observable: mean absolute error 0.102 at one scale, against 0.144 for three-scale linear folding, 0.607 for three-scale exponential folding, and 0.198 raw. Three-scale folding used 8.45 times the H-series HQC of the one-scale ticket. A 14-qubit Steane depth-5 post-selected value moved from 0.2785 to 0.3989 (ideal 0.4913, 56.55%). A 15-term H2 energy error moved from 38.56 mHa to 27.50 mHa.

## 1.1.2

- The optional `qiskit` extra and the `dev` extra require `qiskit>=2.0,<3`. Qiskit 1 is outside the supported range.

## 1.1.1

- `MitigationResult` is the single receipt contract. `result.mitigated_expectation`, `result["mitigated_expectation"]`, and `result["metrics"]["mitigated_expectation"]` return the same value whether the service sent the scalar at the top level or only inside `metrics`.
- `result.raw_expectation` reads `raw_expectation`, then `unmitigated_expectation`. `result.std_error`, `result.joint_terms`, `result.raw_energy`, `result.mitigated_energy`, `result.calibration_applied`, `result.job_id`, and `result.engine_version` are attributes. `result.to_dict()` writes the unified object.
- Python snippets in the README and examples use `result.mitigated_expectation` and `result.compute_weighted_energy`.

## 1.1.0

- Compatible with ZNEPro engine `0.2.0`.
- `prepare_isa_qasm`, `submit_job`, and `mitigate` compact wide transpiled registers (`qreg q[108]`, `qreg q[127]`, `qreg q[156]`, `qreg q[256]`), keep native `ecr`, `cz`, `cx`, `sx`, `rz`, `x`, and `id`, and preserve `measure q[p] -> c[m]`. The payload carries `physical_qubit_map`. An observable on an idle wire raises `ValueError`.
- A completed receipt is a `MitigationResult` with `joint_terms`, `raw_energy`, and `mitigated_energy`. `compute_weighted_energy` applies a caller Hamiltonian: `sum(c_i * joint_terms[P_i]) + offset`.
- `ZNEProClient.wallet` reads `GET /v1/direct/wallet` and returns `ems_balance`.
- Calibration cards remain the public IBM, Rigetti (`Cepheus-1-108Q`, `Aspen-M-3`), trapped-ion, and gate-model neutral-atom formats.

## 1.0.5

- Publish both macOS wheels from Linux with Zig, together with the Linux wheels, the Windows wheel, and the source distribution. Every file is uploaded by GitHub Actions trusted publishing.

## 1.0.4

- Add PyPI project links for `https://znepro.com`, the documentation, the source repository, the benchmark archive, and the issue tracker. Wheel publication uses GitHub Actions trusted publishing.
- The trusted-publishing workflow uploads Linux wheels, the Windows wheel, and the source distribution without waiting for a hosted macOS runner.
- Document the self-serve account flow at `https://znepro.com/login` and `https://znepro.com/dashboard`, including the 25,000 EMS card-verified grant, the 10,000 EMS dual collaborator referral, and prepaid wallet top-ups from $10.
- Point the hardware-study index at the engine 0.1.8 replays. The ticket API default stays `https://api.znepro.com`.

## 1.0.3

- Wire histograms use `q0_left`: character `i` is `q[i]`, and Pauli index `i` (`"ZII"`) is `q[i]`.
- `bit_order` on `build_job_json`, `submit_job`, `submit_and_wait`, and `mitigate_json` keeps Braket keys and reverses Qiskit `get_counts()` keys before upload.
- `counts_from_qiskit` applies that reversal. `counts_from_braket` keeps `q0_left`.

## 1.0.2

- AWS Braket OpenQASM 3 programs (`OPENQASM 3.0`, `qubit[N]` / `bit[N]`, `c = measure q`, `cnot`, `ry(3*pi/4)`) are rewritten to OpenQASM 2 before upload.
- `build_job_json`, `submit_job`, `submit_and_wait`, and `mitigate_json` all run that rewrite, including a raw payload that never passed through `build_job_json`.

## 1.0.1

- Partial calibration cards omit median `default_error_1q` and `default_error_2q` instead of applying them to unmeasured qubits and edges.
- A scalar readout fidelity `F` maps to `prob_meas1_prep0 = prob_meas0_prep1 = (1-F)/2`.
- Outbound OpenQASM rewrites `cnot` to `cx` and evaluates compound `pi` angles before the R2 upload.
- Decrypted receipts keep `engine_version` when the service sends it.
