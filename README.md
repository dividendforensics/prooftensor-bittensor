# ProofTensor (`2026 Bittensor Global Hackathon` — Apache-2.0)

**Formal-verification proof-mining subnet for Bittensor.**
Miners compete via **length-prefixed SHA-256 Commit-Reveal** to solve parameterized, nonce-salted smart-contract & consensus-math SMT-LIB2 invariants interleaved with 10 shuffled decoy assertions. Honest miners return either a **concrete exploitable `SAT` witness** or a **strict minimal `UNSAT` core + Z3 proof-tree S-expression certificate** bound by SHA-256. Validators measure round-trip latency directly on their own wall-clock and verify deterministically in milliseconds—never trusting miner self-reports.

> **Track Target:** Track 1 — Build a Subnet (`$11,000 USDC`, 1st `$7,000 USDC` + Bitstarter incubation fast track), with fallback to Track 2 — Developer Tools & Infrastructure (`$3,000 USDC`, 1st `$1,500 USDC`) if free Testnet TAO cannot be claimed within 48h.
> **Final Deadline:** `2027-01-20 00:59 KST` (`Jan 19, 2027 23:59 UTC+8`). **Checkpoint #2 (Working Prototype):** `2026-12-26 00:59 KST`.
> **Current Status (Honest Checkpoint #2 Framing):** Verified local + live TCP HTTP socket working prototype with full Bittensor Testnet `axon` / `dendrite` / `subtensor.set_weights()` implementation (`neurons/miner.py`, `neurons/validator.py`, `scripts/deploy_testnet_subnet.mjs`). Live Testnet `NetUID` registration is **pending free Test TAO** (`1.0 Test TAO` lock cost verified live on `test.finney.opentensor.ai`).

## 1. Architecture

| Module | Purpose |
| --- | --- |
| [`prooftensor/protocol.py`](prooftensor/protocol.py) | `ProofChallengeSynapse` (`bittensor.Synapse` compatible + fallback), 5 parameterized SMT-LIB2 families (`amm_drain`, `vault_inflation`, `reentrancy_guard`, `yuma_fixed_point`, `modular_arith`) interleaved with 10 nonce-shuffled decoy assertions, strict-hex length-prefixed SHA-256 Commit-Reveal (`PROOFTENSOR_COMMIT_V2`) |
| [`prooftensor/verifier.py`](prooftensor/verifier.py) | Independent deterministic verifier: direct substitution check for `SAT` witnesses; strict minimal `UNSAT` core + balanced Z3 proof-tree S-expression (`pt_a{i}` labels + `false` + rule tokens) + V2 certificate digest + fast core-only Z3 re-check; strictly validates `validator_measured_ms` (miner-reported `solve_ms` is excluded from the scoring API); convex share exponent `p=1.25` |
| [`prooftensor/yuma_engine.py`](prooftensor/yuma_engine.py) | Integer fixed-point `U16F16` (`65535`-scaled) Yuma Consensus v2 + Liquid Alpha matching `opentensor/subtensor` math, strict emission conservation |
| [`prooftensor/z3_incentive_proofs.py`](prooftensor/z3_incentive_proofs.py) | 6 bounded-model `Z3 SMT` incentive theorems (`artifacts/z3_proof_report.json`) with explicit threat-model assumptions |
| [`prooftensor/redteam_bench.py`](prooftensor/redteam_bench.py) | 60-epoch head-to-head comparative benchmark + 20-cell MAP-Elites attack sweep (`artifacts/redteam_benchmark.json`) |
| [`neurons/miner.py`](neurons/miner.py) | Runnable `--mode localnet`, live TCP HTTP Axon (`--mode http`), and full Bittensor `--mode testnet` (`axon.attach(forward_fn, blacklist_fn, priority_fn)` + `subtensor.serve_axon`) |
| [`neurons/validator.py`](neurons/validator.py) | Runnable `--mode localnet`, live TCP HTTP E2E (`--mode localnet-http`), and full Bittensor `--mode testnet` (`dendrite.query` commit → reveal with validator wall-clock latency → independent verify → `subtensor.set_weights()`) |
| [`scripts/deploy_testnet_subnet.mjs`](scripts/deploy_testnet_subnet.mjs) | `@polkadot/api` Testnet `--check`, `--register`, and `--set-weights` extrinsic runner |
| [`tests/test_prooftensor.py`](tests/test_prooftensor.py) | 11-test `pytest` + `Hypothesis` (200 fuzzed metagraphs) + adversarial certificate/latency/HTTP-TCP E2E suite |

## 2. Verified Results

- **`pytest tests/test_prooftensor.py`:** **11/11 passed (`8.83s`)** — covers all 5 families (SAT + UNSAT minimal cores), V1 challenge-hash forgery & bloated-core rejection, spoofed/NaN/negative latency rejection, malformed witness/salt rejection, `ProofChallengeSynapse` round-trip, live TCP HTTP Axon E2E, `Z3 6/6`, 200-example `Hypothesis` fuzzing, and 20-cell MAP-Elites.
- **Live TCP HTTP Axon E2E (`5` rounds, `3` live HTTP miner sockets):**
  - `honest` = `4.545` (`weight = 65535`, `incentive = 409994`), `lazy_fake` = `0.0` (`EMPTY_UNSAT_CORE`), `replay` = `0.0`, `conservation_ok = True`
  - **Measured asymmetric speedup (UNSAT rounds):** avg full solve RTT **`113.93 ms`** vs minimal core-only verify **`19.10 ms`** (`5.96×` faster; cores `5/15`, `3/15`, `4/14`)
- **Differential Oracle (`Python ≡ TypeScript` `U16F16`):** **`200/200 EXACT_MATCH`**, `mismatches = 0`, `fast-check = 200` runs
- **`Z3 SMT` Bounded-Model Incentive Proofs:** **6/6 `[UNSAT]` proved**
  1. `T1_EMISSION_CONSERVATION` — `sum(incentives) + sum(dividends) <= E`, non-negative payouts (`E <= 1e12`).
  2. `T2_COMMIT_REVEAL_BINDING` — distinct hotkey cannot open another miner's SHA-256 commitment (under ideal collision-resistant hash axiom).
  3. `T3_SYBIL_NON_PROFITABILITY` — convex exponent `p=1.25` makes `k ∈ {2,3,4}` splitting strictly unprofitable even at `c_reg = 0`.
  4. `T4_WEIGHT_COPY_DISADVANTAGE` — stale weight-copier (`commit_reveal_lag >= 1`, `alpha_c <= 0.50`) strictly trails aligned validator (`alpha_h = 0.90`).
  5. `T5_CARTEL_THRESHOLD_EXACT` — exact `kappa = 32767/65535` threshold: cartel stake `< kappa` cannot inflate consensus above `0`.
  6. `T6_VERIFIER_SOUNDNESS_GATE` — failing commitment, replay, or proof check always yields `score == 0.0`.
- **Comparative Red-Team Benchmark (`60` epochs, `25%` attacker stake):**
  - `weight_copy`: `ValROI/stake` **`1.000×` → `0.567×`**
  - `sybil_split`: `MinerAtk%` **`36.37%` → `0.00%`**, `ValROI/stake` `0.174×` → `0.000×`
  - `cartel_inflate`: `MinerAtk%` `0.00%`, `ValROI/stake` `0.000×`
  - `lazy_replay`: `MinerAtk%` **`36.38%` → `0.00%`**, `ValROI/stake` `0.389×` → `0.000×`
  - `MAP-Elites (stake 0.10..0.48, 20 cells)`: worst-case ProofTensor `atk_miner = 0.0%`, worst-case `ValROI = 0.666×`

## 3. Honest Scope & Limitations
- Z3 theorems prove safety strictly **within the stated bounded formal assumptions** (e.g., cartel stake `< kappa`, idealized SHA-256 binding). They do **not** claim immunity against `>= 50%` stake takeover or arbitrary off-chain collusion.
- UNSAT verification currently checks Z3 `proof=True` S-expression structural integrity + `pt_a{i}` core bindings + fast core-only Z3 re-check. At production mainnet scale, this verification slot is designed to swap to a standalone external proof checker (e.g., Alethe/`carcara` or LFSC).
- Live Testnet `NetUID` registration and live on-chain `set_weights` TX hash are **pending Test TAO** on public SS58 `5GBjP6T8Dd3PrBwSAjy7mR4BkiPyeeEuuBMypAiX6cSJVStq`.

## 4. Quickstart
```powershell
# Full verification suite (11 tests + 200 Hypothesis fuzz examples)
D:\Tools\py-championship\Scripts\python.exe -m pytest tests/test_prooftensor.py -v

# Live TCP HTTP Axon E2E (3 real local TCP miner servers)
D:\Tools\py-championship\Scripts\python.exe neurons/validator.py --mode localnet-http --rounds 5

# Differential oracle (Python === TypeScript + 200 fast-check runs)
node scripts/differential_oracle.mjs

# Testnet (after claiming Test TAO & registering NetUID)
node scripts/deploy_testnet_subnet.mjs --register
python neurons/validator.py --mode testnet --netuid <NETUID> --subtensor.network test
```

## 5. License
Apache License, Version 2.0 ([`LICENSE`](LICENSE)). Zero secrets or wallet keys are committed (`.testnet_wallets/` and `.env` are strictly gitignored).
