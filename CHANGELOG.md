# Changelog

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
