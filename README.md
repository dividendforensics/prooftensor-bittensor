# ProofTensor (`2026 Bittensor Global Hackathon` - Track 2: Tools & Infrastructure)

**Formal-verification CLI, incentive auditor, U16F16 Yuma v2 oracle, and zero-dependency Subtensor RPC DevKit for Bittensor SDK v11.**

> **Selected Track:** **Track 2 — Tools and Infrastructure** (`$3,000 USDC` pool, 1st `$1,500 USDC`, **zero Testnet `NetUID` required**).
> **Deadlines:** Checkpoint #2 `2026-12-26 00:59 KST` · Final Submission `2027-01-20 00:59 KST` (`Jan 19, 2027 23:59 UTC+8`).
> **License:** Apache License, Version 2.0 ([`LICENSE`](LICENSE)).

## 1. Track 2 Developer CLI (`python -m prooftensor`)

| Command | Purpose |
| --- | --- |
| `prooftensor rpc [--network both\|mainnet\|testnet] [--json]` | Live zero-dependency pure-Python `twox128` + `state_getStorage` Subtensor storage inspector (block, runtime spec, peers, `TotalNetworks`, `NetworkMinLockCost`, `NetworkLastLockCost`, `NetworkRateLimit`, `TotalIssuance`) |
| `prooftensor verify <smt2_path> [--timeout-ms 2500] [--json]` | CI-ready SMT-LIB2 verifier: direct substitution check for `SAT` witnesses and deletion-based drop-one irreducible minimal `UNSAT` core verification (exits `0` valid / `1` invalid) |
| `prooftensor audit-yuma [--stake-frac 0.25] [--epochs 60] [--json]` | Equal-`kappa=32767` Yuma v2 + Liquid Alpha weight-copy lag auditor |
| `prooftensor prove [--json]` | Runs the 4 code-faithful bounded-model `Z3 SMT` theorems (no tautologies) |
| `prooftensor redteam [--rounds 5] [--per-family 4] [--json]` | Real-verifier invalid-miner harness (`lazy_fake`, `bloated_core`, `replay`), lag test, and same-env Z3 timing report |
| `prooftensor e2e [--rounds 5] [--json]` | Boots 3 live local TCP HTTP miner servers and verifies Commit-Reveal-Settle-Yuma end-to-end |

## 2. Architecture

| Module | Purpose |
| --- | --- |
| [`prooftensor/cli.py`](prooftensor/cli.py) | Unified developer CLI (`pyproject.toml` console script `prooftensor`) |
| [`prooftensor/subtensor_rpc.py`](prooftensor/subtensor_rpc.py) | Pure-Python `xxhash64`/`twox128` Substrate RPC storage reader (no C-extension wheels required) |
| [`prooftensor/protocol.py`](prooftensor/protocol.py) | SDK-agnostic `ProofChallengeMessage`, 5 CSPRNG SMT-LIB2 families with opaque `v0..vN` renaming + entangled decoys, external `.smt2` loader, strict-hex Commit-Reveal |
| [`prooftensor/verifier.py`](prooftensor/verifier.py) | Direct witness substitution (`SAT`); irreducible minimal `UNSAT` core via drop-one Z3 checks (soundness-preserving bounded box fallback on `QF_NIA` `unknown`); validator-measured latency only; `settle_round_single_winner` |
| [`prooftensor/yuma_engine.py`](prooftensor/yuma_engine.py) | Integer fixed-point `U16F16` (`65535`-scaled) Yuma Consensus v2 + Liquid Alpha, mirrored bit-exactly in [`web/src/yumaEngine.ts`](web/src/yumaEngine.ts) |
| [`prooftensor/z3_incentive_proofs.py`](prooftensor/z3_incentive_proofs.py) | 4 code-faithful bounded-model `Z3 SMT` theorems |
| [`prooftensor/redteam_bench.py`](prooftensor/redteam_bench.py) | Real-verifier red-team harness & same-env timing benchmark |
| [`neurons/miner.py`](neurons/miner.py) & [`neurons/validator.py`](neurons/validator.py) | Bittensor SDK v11 (`11.3.17`) reference integration (`Wallet`, `Subtensor`, `ServeAxon`, `SetWeights`, `bt.http_auth`) |
| [`benchmarks/`](benchmarks) | 3 standalone external `.smt2` verification benchmarks |

## 3. Verified Results

- **`pytest tests/test_prooftensor.py`:** **15/15 passed** — covers CLI subcommands, Attacks A–D, all 5 families (`SAT` + minimal `UNSAT` cores), 3 external `.smt2` benchmarks, Bittensor v11 SDK mock surface, latency spoofing/NaN/negative rejection, replay/malformed inputs, `Hypothesis` 200-example fuzzing, live TCP HTTP E2E, Z3 4/4, and real-verifier red-team bench.
- **Independent Attack Reproduction (`prooftensor_attack.py`):**
  - **Attack A (no-solver fake proof tree):** `100/100 accepted` → **`0/100 accepted`**
  - **Attack B (bloated `N-1` core):** `5/5 accepted` → **`0/5 accepted`** (and `aux_` filter crashes with `StopIteration`)
  - **Attack C (nonce/status header leak):** `500/500 predicted` → **`0/500 nonce headers leaked`**
  - **Attack D (Sybil cloning `k=1,2,3,4,8`):** when honest commits first (`10ms` vs clone `15ms`), attacker captures **`0.0%`** across all `k`. *(Equal-latency random tie-break lotteries require per-miner unique challenge instances on the roadmap.)*
- **Real-Verifier Red-Team Benchmark (`artifacts/redteam_benchmark.json`):**
  - Invalid miners (`10` rounds, zero hardcoding): `lazy_fake` **`10/10`**, `bloated_core` **`10/10`**, `replay` **`10/10`** rejected → `honest` **`100.0%`**, attackers **`0.0%`**.
  - Weight-copy lag comparison (equal `kappa = 32767` / 50%): `no_lag + static alpha` **`1.000×` ValROI/stake** → `lag=1 + Liquid Alpha` **`0.030×`**.
  - Same-environment timing (`50` UNSAT instances, plain Z3, no HTTP RTT, `0/50` failures): solve+minimize median **`28.80 ms`** (`p95 = 600.26 ms`) vs minimal-core drop-one verify median **`24.29 ms`** (`p95 = 418.62 ms`).
- **`Z3 SMT` Code-Faithful Theorems (`4/4 UNSAT`):** `T1_EMISSION_CONSERVATION`, `T2_LENGTH_PREFIX_FRAMING_INJECTIVITY`, `T3_SINGLE_WINNER_SYBIL_BOUND`, `T4_LIQUID_ALPHA_LAG_PENALTY`.
- **Differential Oracle (`Python ≡ TypeScript` `U16F16`):** **`200/200 EXACT_MATCH`**, `mismatches = 0`, `fast-check = 200` runs.

## 4. Honest Scope & Known Limitations
- UNSAT verification checks **irreducible minimal UNSAT cores by re-solving with Z3** — not standalone deductive proof-kernel checking (Alethe/`carcara` remains future work).
- `bittensor==11.3.17` (`bittensor-core`) publishes binary wheels for Linux/macOS; the core `prooftensor` CLI (`rpc`, `verify`, `audit-yuma`, `prove`, `redteam`, `e2e`) runs natively on Windows, Linux, and macOS with zero `bittensor-core` dependency.
- Z3 theorems verify strictly within stated bounded assumptions and do **not** claim immunity against `>= 50%` stake takeover or arbitrary off-chain collusion.

## 5. Quickstart
```bash
pip install z3-solver pytest hypothesis
pytest tests/test_prooftensor.py -v

python -m prooftensor rpc --json
python -m prooftensor verify benchmarks/erc20_transfer_conservation.smt2 --json
python -m prooftensor audit-yuma --json
python -m prooftensor prove --json
python -m prooftensor e2e --rounds 5 --json
```
