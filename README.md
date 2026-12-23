# ProofTensor (`2026 Bittensor Global Hackathon` — Apache-2.0)

**Formal-verification proof-mining subnet for Bittensor.**
Miners compete via **Commit-Reveal** to produce **`Z3` SMT-LIB2 `UNSAT` proofs** or **concrete exploitable `SAT` counterexamples** on parameterized, nonce-salted smart-contract & consensus-math invariants. Validators verify deterministically in milliseconds without trusting miner claims.

> **Track Target:** Track 1 — Build a Subnet (`$11,000 USDC`, 1st `$7,000 USDC` + Bitstarter incubation fast track), with zero-loss fallback to Track 2 — Developer Tools & Infrastructure (`$3,000 USDC`, 1st `$1,500 USDC`) if free Testnet TAO cannot be acquired in time.
> **Final Deadline:** `2027-01-20 00:59 KST` (`Jan 19, 2027 23:59 UTC+8`). **Checkpoint #2 (Working Prototype):** `2026-12-26 00:59 KST`.

## 1. Architecture

| Module | Purpose |
| --- | --- |
| [`prooftensor/protocol.py`](prooftensor/protocol.py) | `ProofChallengeSynapse` (`bittensor.Synapse` compatible + fallback), 5 parameterized SMT-LIB2 challenge families (`amm_drain`, `vault_inflation`, `reentrancy_guard`, `yuma_fixed_point`, `modular_arith`), length-prefixed SHA-256 Commit-Reveal |
| [`prooftensor/verifier.py`](prooftensor/verifier.py) | Independent deterministic verifier: direct substitution check for `SAT` witnesses, fresh bounded-timeout `Z3` re-check + digest check for `UNSAT`, binary soundness gate, convex share exponent `p=1.25` |
| [`prooftensor/yuma_engine.py`](prooftensor/yuma_engine.py) | Integer fixed-point `U16F16` (`65535`-scaled) Yuma Consensus v2 + Liquid Alpha matching `opentensor/subtensor` math, strict emission conservation |
| [`prooftensor/z3_incentive_proofs.py`](prooftensor/z3_incentive_proofs.py) | 6 bounded-model `Z3 SMT` incentive theorems (`artifacts/z3_proof_report.json`) with explicit threat-model assumptions |
| [`prooftensor/redteam_bench.py`](prooftensor/redteam_bench.py) | 60-epoch head-to-head comparative benchmark + 20-cell MAP-Elites attack sweep (`artifacts/redteam_benchmark.json`) |
| [`neurons/miner.py`](neurons/miner.py) & [`neurons/validator.py`](neurons/validator.py) | Runnable `--mode localnet` loopback epoch demo and `--mode testnet --netuid <NETUID>` live Bittensor entrypoints |
| [`tests/test_prooftensor.py`](tests/test_prooftensor.py) | `pytest` + `Hypothesis` (200 fuzzed metagraphs) verification suite |

## 2. Verified Phase 1 Results

- **`pytest tests/test_prooftensor.py`:** **6/6 passed (`3.45s`)** — includes 200-example `Hypothesis` fuzzing of `U16F16` Yuma conservation.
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
- **Localnet End-to-End Commit-Reveal Epoch (`5` rounds, `3` miners):** `honest` = `4.8089` (`weight = 65535`, `incentive = 409994`), `lazy_fake` = `0.0`, `replay` = `0.0`, `conservation_ok = True`.

## 3. Honest Scope & Limitations
- Z3 theorems prove safety strictly **within the stated bounded formal assumptions** (e.g., cartel stake `< kappa`, idealized SHA-256 binding). They do **not** claim immunity against `>= 50%` stake takeover or arbitrary off-chain collusion.
- For production mainnet scale, the bounded-timeout `Z3` UNSAT re-check in `prooftensor/verifier.py` is designed to swap to a lightweight standalone proof checker (e.g., Alethe/LFSC/drat-trim).

## 4. Quickstart
```powershell
# Localnet commit-reveal epoch (zero cost)
D:\Tools\py-championship\Scripts\python.exe neurons/validator.py --mode localnet --rounds 5

# Testnet (after obtaining Test TAO & NetUID)
D:\Tools\py-bittensor\Scripts\python.exe neurons/validator.py --mode testnet --netuid <NETUID> --subtensor.network test
```

## 5. License
Apache-2.0 (`LICENSE`). Zero secrets or wallet keys are committed (`.testnet_wallets/` and `.env` are strictly gitignored).
