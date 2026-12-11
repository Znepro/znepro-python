# Quantinuum Guppy 1.3 and Selene 0.3.8 — ZNEPro 1.2.0 validation

Public, offline-capable benchmarks for Production Engine `0.2.0`. Every script imports only `znepro[guppy]==1.2.0` (`guppylang` 1.3 and `selene-sim` 0.3.8). Circuits are ordinary Guppy. Tickets use `mitigate_selene_run`. Billing quotes use `estimate_ems`. The Steane decoder is `znepro.qec`.

The numbers below are the Engine `0.2.0` receipts already collected at 8,000 shots (Steane targets used the survivor counts in Table 2). `results/engine_0_2_0_reference_results.json` is the same record in machine-readable form. A local `--dry-run` compiles the same circuits and samples Selene. Suites 1–4 use 16 shots. Suite 5 uses 256 shots when `--shots` is omitted, so the Steane filter keeps logical bitstrings at depths 2 through 6. Pass `--shots` to override every suite, including the pytest run at 4 shots. The dry-run does not reproduce the published 8,000-shot table and it does not open a network ticket.

## Quickstart

```bash
pip install "znepro[guppy]==1.2.0"
python run_all.py --dry-run
```

`run_all.py` stays on `--dry-run` whenever `ZNEPRO_API_KEY` is unset. That path compiles real Guppy programs, samples Selene Quest, evaluates the raw expectation and the classical 3-scale gate-fold, checks `estimate_ems(8000, 10) == 8100`, and calls `mitigate_selene_run(..., dry_run=True)`. No request leaves the process.

```bash
python run_all.py --live
```

`--live` requires `ZNEPRO_API_KEY` in the process environment and defaults to 8,000 shots. Do not commit an API key file. Live shots below 2,000 are rejected because that is the ticket floor.

Individual scripts accept the same `--dry-run`, `--live`, and `--shots` flags.

## What each script does

| Script | Circuit | What is checked |
| --- | --- | --- |
| `01_do_no_harm_noise_sweep.py` | 12-qubit TFIM, observable `Z5 Z6`, depth 6 | Four depolarizing regimes, one λ=1 ticket each |
| `02_depth_sweep_vs_3scale_zne.py` | Same TFIM at depths 2, 4, 6, 8 | Local folding λ=1, 3, 5, linear and exponential intercepts, one λ=1 ticket |
| `03_h2_jordan_wigner_energy.py` | 4-qubit STO-3G H2 at 0.735 Å | 15 Pauli terms inlined in the file; ten Z terms share one ticket |
| `04_dynamic_mid_circuit_feedforward.py` | Bell, mid-circuit Z, reset, classical `if` | `sanitize_dynamic_qasm` before the ticket |
| `05_steane_logical_residual_qem.py` | Two `[[7,1,3]]` data blocks, 14 qubits, no ancilla | Syndrome post-selection, then a 2-qubit logical ticket |

Selene is Quest with classical Guppy optimization. Bit order on every ticket is `q0_left`. `hardware_backend` and `backend_name` are `quantinuum`.

`estimate_ems(shots, n_observables)` returns `max(shots, 2000) + 100` for one histogram ticket. Extra commuting observables on that same ticket do not add another 100, which is why `estimate_ems(8000, 10) == 8100`.

## Table 1 — Depth sweep against classical 3-scale gate-folding ZNE

12-qubit transverse-field Ising chain, observable `Z5 Z6`, 8,000 shots, two-qubit depolarizing probability `1.2e-2`, measurement probability `3e-3`. Folding is `U (U† U)^k` with `λ = 2k + 1`. The linear and exponential columns are the λ→0 intercepts of the three folded samples. The ZNEPro column is a single λ=1 ticket.

| L | Ideal | Raw λ=1 | λ=3 folded | λ=5 folded | Linear intercept | Exponential intercept | ZNEPro λ=1 | HQC ratio | Receipt |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 2 | 0.632544 | 0.538250 | 0.399000 | 0.295500 | 0.592979 | -0.004143 | 0.544768 | 7.7872 | `task-6828ff44-00a3-4907-8c7e-1c68fe55f0d2` |
| 4 | 0.632793 | 0.441000 | 0.228000 | 0.129500 | 0.499792 | 0.044764 | 0.446678 | 8.3254 | `task-d2ffdf1c-b330-44d3-aedc-6c13b173f508` |
| 6 | 0.630093 | 0.398500 | 0.140000 | 0.050500 | 0.457333 | 0.003102 | 0.507506 | 8.5328 | `task-eef89c08-bbe8-4481-91b3-1f08da2f8484` |
| 8 | 0.594040 | 0.320500 | 0.095500 | 0.038750 | 0.362896 | 0.019608 | 0.607203 | 8.6426 | `task-f045b73c-4f9a-4be7-a2d6-3d9b3e3ed269` |

Overall mean absolute error against the ideal: **0.198 raw**, **0.144 linear 3-scale ZNE**, **0.607 exponential 3-scale ZNE**, **0.102 ZNEPro λ=1**. Root-mean-square errors are 0.208648, 0.160100, 0.607091, and 0.119942.

At L=8 the cells are raw E(λ=1) = **0.3205**, folded E(λ=3) = **0.0955**, folded E(λ=5) = 0.038750, linear OLS intercept on scales {1, 3, 5} = **0.3629**, exponential intercept = 0.019608, and ZNEPro (λ=1) = **0.6072** against ideal **0.5940**. E(λ=3) = 0.0955 and the linear intercept 0.3629 are different columns. `02_depth_sweep_vs_3scale_zne.py` recomputes both intercepts from the folded samples and checks them against this table and the JSON.

Quantinuum HQC for one λ=1 circuit versus three folded scales totals 8,564 versus 72,348, a **8.45×** saving (ratio 8.4479). Each λ=1 ticket billed 8,100 EMS.

An earlier 16,000-shot utility point on the same observable (`task-5f02a081-7a42-44c5-ab30-8d50894702bf`, 16,100 EMS) reduced the absolute error by **80.45%**: raw **0.3583** to ZNEPro **0.5769**, ideal **0.6301**.

Linear extrapolation is closer than ZNEPro at L=2 and L=4. Exponential extrapolation falls toward zero at every depth and is worse than the raw sample. ZNEPro is the lowest error at L=6 and L=8 and the lowest error overall.

## Table 2 — Two logical qubits, Steane `[[7,1,3]]`, λ=1 residual mitigation

Fourteen data qubits, no ancilla. Both blocks are prepared in the Steane code, block 0 is transversally Hadamarded, and the logical circuit is a small-angle TFIM on the weight-3 supports `(0,1,4)` and `(7,8,11)`. Shots with a nonzero Z syndrome on either block are discarded. The surviving 2-bit histogram is the ticket, together with the 2-qubit logical OpenQASM.

The logical two-qubit depolarizing rate is fit only on reference depths `[2, 6]`. If `r(d)` is the ratio of the syndrome-filtered expectation to the ideal at depth `d`, the public calibration card is filled with the textbook rate

```text
p_eff = 1 - (r(6) / r(2)) ** (1/4)
```

which is the solution of `r(d) = (1 - p_eff) ** d`. Target depths 3, 4, and 5 are held out of that fit. `p_eff` is written directly as the card's two-qubit probability.

| Depth | Ideal | Unfiltered | Syndrome-filtered | ZNEPro λ=1 | Survivors | EMS | Error reduction | Receipt |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 3 | 0.904209 | 0.263500 | 0.630563 | 0.630768 | 9,528 / 24,000 | 9,628 | 0.08% | `task-cedf5e7e-31e6-42aa-b81b-d11a9deea3a1` |
| 4 | 0.637688 | 0.116467 | 0.390973 | 0.424079 | 9,438 / 30,000 | 9,538 | 13.42% | `task-4e119cd8-5051-40ee-a734-581f7a82fe91` |
| 5 | 0.491347 | 0.070263 | 0.278478 | 0.398851 | 9,832 / 38,000 | 9,932 | **56.55%** | `task-7542cbc1-da20-4537-8ca7-de75d18ceb13` |

At depth 5 the syndrome-filtered expectation is **0.2785** and ZNEPro returns **0.3989** against the ideal **0.4913**, a **56.55%** reduction of the remaining logical error. Depth 3 stays on the filtered value (0.08%). Depth 4 improves it by 13.42%.

An earlier depth-4 logical ticket, `task-acc75c6e-2ebc-4f88-995c-f4e74a606e67`, used 15,220 survivors (15,320 EMS): filtered 0.414849, ZNEPro 0.472039, ideal 0.637688, 25.66% error reduction.

## Table 3 — Four noise regimes, H2 energy, and mid-circuit feedforward

### Four-regime sweep

Same 12-qubit TFIM at depth 6, observable `Z5 Z6`, ideal 0.630093, 8,000 shots, 8,100 EMS each. Mitigated values stayed inside `[-1, 1]`.

| Regime | Two-qubit | Measurement | Raw | ZNEPro | Receipt |
| --- | --- | --- | --- | --- | --- |
| Near zero | 1e-5 | 0 | 0.622750 | 0.622750 | `task-cb852039-507d-4ded-b62b-b9c48518bdb1` |
| Ultra low | 0.001 | 0.0025 | 0.591500 | 0.597460 | `task-67183475-7f9e-4ed1-8afe-ab3e56fdc85c` |
| Moderate | 0.008 | 0.004 | 0.451500 | 0.459203 | `task-41425255-fa59-463a-bee0-320fba16f4f6` |
| Strong | 0.014 | 0.005 | 0.356000 | 0.579130 | `task-b1de1af8-2ec4-4024-b863-461d86faaea5` |

On the strong regime the absolute error falls from 0.274093 to 0.050963 (81.41%). The near-zero regime is left unchanged. The ultra-low and moderate regimes move toward the ideal by a few thousandths.

### Self-contained 15-term Jordan–Wigner H2

Bond length 0.735 Å. The 15 Pauli coefficients are constants in `03_h2_jordan_wigner_energy.py` (identity, ten Z strings, and four double-excitation strings). The script diagonalizes the published 2×2 block itself and refuses to continue unless the prepared state matches the published FCI energy `-1.136846575472` Ha. There is no chemistry-package import.

Five measurement bases, 8,000 shots each. The ten Z terms share one histogram, and that ticket billed **8,100 EMS**, matching `estimate_ems(8000, 10)`.

| Quantity | Hartree | Error |
| --- | --- | --- |
| Exact FCI | -1.136846575472 | — |
| Raw | -1.098289513151 | **38.56 mHa** |
| ZNEPro | -1.109348727405 | **27.50 mHa** |

Chemical accuracy for this comparison is 1.6 mHa. Both the raw and the mitigated energies miss that line. Basis receipts: `task-86722d9a-b3fb-48cb-942d-ae17d3923527` (10 Z terms, 8,100 EMS), `task-ca42bbdc-b651-4461-912d-2df63fc5c05f`, `task-f15ca98e-8bd8-4f41-b318-7c554c220b03`, `task-163b4189-1797-45e4-9c57-09923ac6ceda`, `task-5b40a7f6-3f03-4a44-a121-f5f76aa3b2bd`.

### Dynamic mid-circuit `if`

The Guppy program builds a Bell pair, measures one qubit, resets it, and applies `X` when the classical bit is set. The OpenQASM text still contains `if(m[0]==1)` and `reset`. Engine `0.2.0` rejects that text with `not a real number: m[0]==1`. `sanitize_dynamic_qasm` drops the `if (...)` prefix and the `reset` line and keeps the gate body.

Unsanitized fallback on the Bell correlator: `task-5a9268d5-3589-4342-859b-a5f686f4b30e`, raw 0.967500, ZNEPro 0.983168, 8,100 EMS, ideal correlator 1. Sanitized smoke, 2,000 Guppy shots: `task-fb471a21-cb70-4270-bb2a-c15d7d287a7e`, ZNEPro 0.968, **2,100 EMS**, matching `estimate_ems(2000, 1)`.

## Tests

```bash
pytest test_guppy_benchmarks_dry_run.py
```

The test checks `estimate_ems(8000, 10) == 8100`, `sanitize_dynamic_qasm` (the conditional gate body and `rz(0.45*pi)` stay, `if` and `reset` go), Steane syndrome post-selection, and `run_all.py --dry-run --shots 4` with `ZNEPRO_API_KEY` removed from the child environment.
