# ProofTensor (`2026 Bittensor Global Hackathon` - Apache-2.0)

**Formal-verification proof-mining subnet prototype for Bittensor SDK v11.**
Miners solve unpredictable, CSPRNG-seeded SMT-LIB2 safety conditions (with opaque randomized variable renaming, entangled decoys, and zero header leaks) via **length-prefixed SHA-256 Commit-Reveal**. Validators independently verify concrete **`SAT` witnesses** by substitution or **irreducible minimal `UNSAT` cores** via deletion-based drop-one Z3 checks, measuring round-trip latency directly on their own wall-clock.

> **Current Status (Honest Checkpoint #2 Disclosure):** Verified local + live TCP HTTP prototype with **14/14 pytest** (including adversarial Attacks A–D and Bittensor SDK v11 surface compatibility). Neuron code is ported to **Bittensor SDK v11 (`11.3.17`)** (`Wallet`, `Subtensor`, `ServeAxon`, `SetWeights`, `bt.http_auth`). Live Testnet `NetUID` registration and on-chain `SetWeights` TX hash are **pending free Test TAO** (`1.0 Test TAO` lock cost verified live on `test.finney.opentensor.ai`).
> **Deadlines:** Checkpoint #2 `2026-12-26 00:59 KST` · Final Submission `2027-01-20 00:59 KST` (`Jan 19, 2027 23:59 UTC+8`).

## 1. Architecture

| Module | Purpose |
| --- | --- |
| [`prooftensor/protocol.py`](prooftensor/protocol.py) | SDK-agnostic `ProofChallengeMessage` (zero v10 `bt.Synapse` import), 5 SMT-LIB2 families with CSPRNG entropy, zero nonce/family comments, opaque `v0..vN` renaming + entangled decoys, external `.smt2` loader, strict-hex Commit-Reveal (`PROOFTENSOR_COMMIT_V2`) |
| [`prooftensor/verifier.py`](prooftensor/verifier.py) | Direct witness substitution (`SAT`); true **irreducible minimal UNSAT core** via drop-one Z3 minimality checks (no fake `proof_sexpr` string theater or shortness bonus); validator-measured latency only; `settle_round_single_winner` |
| [`benchmarks/`](benchmarks) | 3 standalone external SMT-LIB2 benchmarks (`erc20_transfer_conservation.smt2`, `amm_rounding_bug_sat.smt2`, `escrow_milestone_unsat.smt2`) |
| [`prooftensor/yuma_engine.py`](prooftensor/yuma_engine.py) | Integer fixed-point `U16F16` (`65535`-scaled) Yuma Consensus v2 + Liquid Alpha, strict emission conservation |
| [`prooftensor/z3_incentive_proofs.py`](prooftensor/z3_incentive_proofs.py) | 4 code-faithful bounded-model `Z3 SMT` theorems (no tautologies) |
| [`prooftensor/redteam_bench.py`](prooftensor/redteam_bench.py) | Real-verifier-backed invalid-miner, Sybil-clone (`k=1,2,3,4,8`), equal-`kappa=32767` weight-copy lag benchmark, and 50-UNSAT same-environment timing report |
| [`neurons/miner.py`](neurons/miner.py) | `--mode localnet`, `--mode http`, and Bittensor v11 `--mode testnet` (`ServeAxon` + `bt.http_auth.verify`) |
| [`neurons/validator.py`](neurons/validator.py) | `--mode localnet`, `--mode localnet-http`, and Bittensor v11 `--mode testnet` (`bt.http_auth.sign` + `SetWeights` + CSPRNG challenges) |
| [`requirements.txt`](requirements.txt) | Pinned dependencies (`z3-solver`, `pytest`, `hypothesis`, `bittensor==11.3.17`) |

## 2. Verified Results (Freshly Measured 2026-12-24)

- **`pytest tests/test_prooftensor.py`:** **14/14 passed (`20.65s`)** — covers Attacks A–D, all 5 families (SAT + minimal UNSAT cores), 3 external `.smt2` benchmarks, Bittensor v11 SDK mock surface, latency spoofing/NaN/negative rejection, replay/malformed inputs, `Hypothesis` 200-example fuzzing, live TCP HTTP E2E, Z3 4/4, and real-verifier red-team bench.
- **Independent Attack Reproduction (`prooftensor_attack.py`):**
  - **Attack A (no-solver fake proof tree):** `100/100 accepted` → **`0/100 accepted`** (honest valid `8/8` on all 5 families)
  - **Attack B (bloated `N-1` core):** `5/5 accepted` → **`0/5 accepted`** (and `aux_` filter fails because zero `aux_` labels exist)
  - **Attack C (nonce/status header leak):** `500/500 predicted` → **`0/500 nonce headers leaked`**
  - **Attack D (Sybil cloning `k=1,2,3,4,8`):** when honest commits first (`10ms` vs clone `15ms`), attacker captures **`0.0%`** across all `k`. *(Under exact equal-latency `20.0ms` random tie-break, `k` clones still share the single prize lottery; eliminating equal-latency Sybil probability requires per-miner independent challenge instances on the mainnet roadmap.)*
- **Real-Verifier Red-Team Benchmark (`artifacts/redteam_benchmark.json`):**
  - Invalid miners (`10` rounds, zero hardcoding): `lazy_fake` **`10/10` rejected**, `bloated_core` **`10/10` rejected**, `replay` **`10/10` rejected** → `honest` **`100.0%`**, attackers **`0.0%`**.
  - Weight-copy lag comparison (equal `kappa = 32767` / 50%): `no_lag + static alpha` **`1.000×` ValROI/stake** → `lag=1 + Liquid Alpha` **`0.030×`**.
  - Same-environment timing (`50` UNSAT instances, plain Z3, no HTTP RTT, `0/50` failures): solve+minimize median **`28.80 ms`** (`p95 = 600.26 ms`) vs minimal-core drop-one verify median **`24.29 ms`** (`p95 = 418.62 ms`).
- **`Z3 SMT` Code-Faithful Theorems (`4/4 UNSAT`):**
  1. `T1_EMISSION_CONSERVATION` (`152.3 ms`)
  2. `T2_LENGTH_PREFIX_FRAMING_INJECTIVITY` (`40.51 ms`, byte-array model of `_lp(a)||_lp(b)`, fields ≤ 8 bytes)
  3. `T3_SINGLE_WINNER_SYBIL_BOUND` (`9.34 ms`, matches `settle_round_single_winner`)
  4. `T4_LIQUID_ALPHA_LAG_PENALTY` (`8.16 ms`)
- **Differential Oracle (`Python ≡ TypeScript` `U16F16`):** **`200/200 EXACT_MATCH`**, `mismatches = 0`, `fast-check = 200` runs.

## 3. Honest Scope & Known Limitations
- UNSAT verification checks **irreducible minimal UNSAT cores by re-solving with Z3** — not standalone deductive proof-kernel checking (Alethe/`carcara` remains future mainnet work).
- `bittensor==11.3.17` (`bittensor-core`) publishes binary wheels for Linux/macOS; Windows users run local/HTTP verification directly and use Linux/WSL2 for live `--mode testnet` execution.
- Single-winner-per-challenge stops multi-UID cloning when the honest solver submits first, but does not by itself eliminate equal-latency random tie-break lotteries; per-miner unique challenge instances are planned next.
- Z3 theorems verify strictly within stated assumptions and do **not** claim immunity against `>= 50%` stake takeover or arbitrary off-chain collusion.

## 4. Quickstart (Cross-Platform)
```bash
# Install core verification dependencies (use Linux/macOS for bittensor==11.3.17)
pip install z3-solver pytest hypothesis

# Run full 14-test adversarial & fuzz suite
pytest tests/test_prooftensor.py -v

# Run live TCP HTTP Axon E2E (3 local miner sockets, zero cost)
python neurons/validator.py --mode localnet-http --rounds 5

# Run real-verifier red-team & 50-UNSAT same-env timing benchmark
python -m prooftensor.redteam_bench

# Live Bittensor v11 Testnet (Linux/macOS with Test TAO & registered NetUID)
pip install -r requirements.txt
python neurons/miner.py --mode testnet --netuid <NETUID> --external-ip <PUBLIC_IP> --port 8091
python neurons/validator.py --mode testnet --netuid <NETUID> --subtensor.network test
```

## 5. License
Apache License, Version 2.0 ([`LICENSE`](LICENSE)). Zero secrets or wallet keys are committed.
