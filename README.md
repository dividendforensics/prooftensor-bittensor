# ProofTensor (`v0.4.1`)

**Replay any Bittensor subnet's real epoch, then test a setting change before you make it on-chain.**

Open-source Python CLI and web inspector built for **2026 Bittensor Global Hackathon — Track 2 (Tools and Infrastructure)**. Zero Bittensor wallet, zero `Testnet NetUID`, zero `bittensor-core` C-extension, and zero `z3-solver` required. Runs natively on Windows, Linux, and macOS with Python `3.10+` and `numpy`.

- **Live Web Inspector:** https://dividendforensics.github.io/prooftensor-bittensor/
- **Repository (Apache-2.0):** https://github.com/dividendforensics/prooftensor-bittensor
- **Algorithm Attribution:** Epoch replay follows the order of operations in [`raofoundation/subtensor`](https://github.com/raofoundation/subtensor) `pallets/subtensor/src/epoch/run_epoch.rs` (Apache-2.0).

---

## Install (60-second quickstart)

```bash
pip install "git+https://github.com/dividendforensics/prooftensor-bittensor.git@v0.4.1"
# or clone locally:
git clone https://github.com/dividendforensics/prooftensor-bittensor.git
cd prooftensor-bittensor
pip install ".[dev]"
```

## Three Core CLI Commands

```bash
# 1. Replay any mainnet subnet epoch (latest or historical --block)
prooftensor replay --netuid 2 --save-snapshot sn2.json
prooftensor replay --from-snapshot sn2.json --json

# 2. Lint subnet settings against chain rules (zero arbitrary risk scores)
prooftensor lint --netuid 74
prooftensor lint --from-snapshot tests/fixtures/epochs/sn74_9792033.json

# 3. Simulate a setting change across consecutive real epochs + virtual weight-copier
prooftensor whatif --netuid 28 --epochs 8 --set yuma3_enabled=true --add-copier
prooftensor whatif --from-snapshots tests/fixtures/whatif/sn2 --set bonds_penalty=0 --add-copier
```

### Real CLI Output (`SN2 @ block 9792105`, Yuma3 + Liquid Alpha)

```text
=== ProofTensor Replay: SN2 @ block 9792105 (Yuma3 + Liquid Alpha) ===
  n_uids=256  active_validators=4  mechanisms=1 [65535]
  max_div_err=0.0012%  max_inc_err=0.0015%  L1/2_div=0.0011%  within_0.01%=True
   UID  ChainDiv%  ReplayDiv%   Err(pp)  Hotkey
    14    70.5446     70.5437   0.00096  5CwL7enV3rXBRQai6nsP...
   124    20.8658     20.8664   0.00057  5HKykn7m2seLxAzUoo8V...
    92     0.0488      0.0494   0.00055  5EtUYRu7sFqs9obCrN6J...
     5     8.5407      8.5406   0.00016  5FAC51a9Jc3BoHcpGT28...
```

---

## Full 143-Subnet Mainnet Sweep (`2026-12-24`, `v0.4.0`)

Every non-root subnet on Finney (`TotalNetworks=144`, `143` attempted, `0` RPC errors) was replayed directly from on-chain SCALE storage and compared directly against floor-truncated on-chain `u16 / 65535` `Dividends` and `Incentive` (zero re-normalization bias):

| Scope | Within `0.01%` Max Div Error | Rate |
| --- | --- | --- |
| **All Yuma subnets (single + multi-mech)** | **`132 / 132`** | **`100.0%`** |
| Yuma single-mechanism subnets | `123 / 123` | `100.0%` |
| Yuma multi-mechanism subnets (`MechanismCountCurrent >= 2`) | `9 / 9` | `100.0%` |
| `EpochConsensus::Null` subnets (w/ `TotalHotkeyAlpha` tail recovery) | `6 / 11` | `54.55%` |
| **All non-root mainnet subnets** | **`138 / 143`** | **`96.50%`** |

**All 5 remaining residuals (`>= 0.01%`, every single one is `EpochConsensus::Null`, max error across all 143 subnets is `0.0916%`):**

| NetUID | Consensus | Max Div Err | Cause |
| --- | --- | --- | --- |
| `SN3` | `null` | `0.0916%` | Single active `ChildKey`-delegated UID; safely falls back to `StakeWeight` |
| `SN46` | `null` | `0.0234%` | Residual `ChildKey` / `min_stake` rounding |
| `SN58` | `null` | `0.0222%` | Residual `ChildKey` / `min_stake` rounding (down 15× from `0.3249%`) |
| `SN37` | `null` | `0.0138%` | Residual `ChildKey` / `min_stake` rounding |
| `SN120` | `null` | `0.0107%` | Residual `ChildKey` / `min_stake` rounding |

Full table: [`docs/MAINNET_REPLAY_REPORT.md`](docs/MAINNET_REPLAY_REPORT.md) and [`artifacts/mainnet_replay_sweep.json`](artifacts/mainnet_replay_sweep.json).

---

## Real Mainnet Config Lint Findings (`2026-12-24`)

`prooftensor lint` emits **no arbitrary numeric risk score** — every finding cites exact chain storage items and `raofoundation/subtensor` Rust source logic. Full output: [`docs/MAINNET_LINT_REPORT.md`](docs/MAINNET_LINT_REPORT.md).

| Rule ID | Severity | Count | Mainnet Subnets |
| --- | --- | --- | --- |
| `LA_WITHOUT_YUMA3` | `warning` | `2` | `SN74, SN111` (`LiquidAlphaOn=true` while `Yuma3On=false`, inactive on-chain) |
| `NULL_CONSENSUS_WITH_YUMA_FLAGS` | `warning` | `5` | `SN46, SN57, SN58, SN116, SN135` (`SubnetEpochConsensus=Null` bypasses `Yuma3On`/`LiquidAlphaOn`) |
| `ZERO_EMISSION_MECHANISM` | `info` | `3` | `SN12, SN44, SN87` (mechanism slot with `0` emission split) |
| `BONDS_PENALTY_MAX_PREV_CONSENSUS` | `info` | `6` | `SN2, SN15, SN96, SN106, SN117, SN133` (`BondsPenalty=65535` uses prior-epoch consensus) |
| `CR_DISABLED` | `info` | `100` | Plaintext weights visible before epoch close (`CommitRevealWeightsEnabled=false`) |

---

## Three 8-Epoch `whatif` Case Studies (`2026-12-24`, Warmup Excluded)

Each simulation replays **8 consecutive real mainnet epochs**, excludes the first **3 warmup epochs** so cold-start zeros never distort ROI, measures true same-epoch `lag=0` (`C_honest(t)`) vs delayed `lag=1..3` copying, reports **zero-override baseline drift**, and explicitly states the fixed-behavior assumption. Raw JSON: [`artifacts/whatif_case_studies.json`](artifacts/whatif_case_studies.json).

| Subnet | Override & Regime | 8-Ep Baseline Drift | Mean Miner Turnover (`L1/2`) | 10% Copier Avg ROI/Stake (`lag 0 → 1 → 2 → 3`) | Key Finding |
| --- | --- | --- | --- | --- | --- |
| **`SN28`** *(Volatile, `bma=0`)* | `yuma3_enabled=true` | **`0.0032 pp`** | **`0.4138`** | **`1.0211x → 0.6154x → 0.5277x → 0.3724x`** | **1-epoch lag cuts copier ROI by `-39.7%`; 3-epoch lag cuts it by `-63.5%`!** |
| **`SN2`** *(Y3+LA)* | `bonds_penalty=0` | **`0.0015 pp`** | `0.0114` | `0.9872x → 0.9650x → 0.9251x → 0.8381x`* | Top validator shifts `-0.3745 pp`; `*`includes EMA bond warmup (`final_epoch_roi_per_stake` in JSON) |
| **`SN74`** *(LA off)* | `yuma3_enabled=true` | `0.0195 pp` | `0.0000` | `1.0022x → 0.9974x → 0.9812x → 0.9256x`* | Activating Yuma3 shifts top validator `+0.3924 pp`; `*`zero-turnover lag gap is EMA bond warmup |

> *Note on EMA bond warmup (`SN2`, `SN74`):* Delayed copiers (`lag >= 1`) start with `B0=0` after waiting `lag` epochs. On `bma > 0` or Liquid Alpha subnets, post-warmup averages blend EMA bond buildup with weight staleness — inspect `final_epoch_roi_per_stake` and `bond_warmup_note` in the JSON output (or pass `--warmup-epochs`). `SN28` has `bma=0` and zero EMA cold-start bias.

---

## GitHub Actions CI Integration

Copy [`.github/workflows/prooftensor-whatif.yml`](.github/workflows/prooftensor-whatif.yml) and [`examples/ci_config_change.json`](examples/ci_config_change.json) into your subnet repo to automatically run `replay`, `lint`, and `whatif` on every pull request touching subnet parameters.

## Tests & Verification (`29 / 29 PASS`)

```bash
pytest tests/test_replay_lint_whatif.py -v
```

- Covers **13 real mainnet epoch fixtures** (`tests/fixtures/epochs/`): Yuma3+LA (`SN2`, incl. historical `--block`), Yuma3 (`SN96`, `SN106`), Yuma2 (`SN1`, `SN4` incl. historical `--block`, `SN8`, `SN19`), `LA_WITHOUT_YUMA3` (`SN74`, `SN111`), **multi-mechanism (`SN44`)**, and **`EpochConsensus::Null` (`SN57`)**.
- Includes mutation test (`yuma3_on=False` on `SN2` breaks error `> 1.0%`), `whatif` zero-drift checks on `Null` (`SN57`) & multi-mech (`SN44`), volatile `SN28` copier lag-decay monotonicity (`lag 0 > lag 3`), all 7 linter rules, override bounds validation, pure-Python SCALE decoders, SS58 checksum roundtrip, and CLI error handling.
- Earlier proof-mining prototype files and artifacts are isolated under `examples/legacy_proof_mining/` and excluded from the `prooftensor` package.

## Known Limitations (Honest Disclosure)

- **Fixed-behavior assumption:** `whatif` holds historical validator weights and stakes fixed across epochs; it does not predict strategic re-optimization after a parameter change.
- **5 `EpochConsensus::Null` dividend residuals (`0.0107%–0.0916%`):** Sub-threshold stake recovery omits full `ParentKeys`/`ChildKeys` graph traversal; `SN3` falls back cleanly to `StakeWeight` when fewer than 3 non-outlier peers exist.
- **4 Yuma `max_inc_err > 0.10%` outliers (`SN75: 0.2086%`, `SN13: 0.1407%`, `SN105: 0.1178%`, `SN123: 0.1001%`):** All 4 match `Dividends` within `< 0.003%`. Root cause of the incentive discrepancy is uninvestigated (`추정`: weighted-median tie-breaking / fixed-point precision; full raw snapshots are not stored in the repo).
- **EMA bond warmup on `bma > 0` / Liquid Alpha `whatif`:** Delayed copiers (`lag >= 1`) initialize `B0=0` after waiting `lag` epochs. `whatif` now emits `bond_warmup_note`, `final_epoch_roi_per_stake`, and supports `--warmup-epochs`.
- **`BondsResetOn`:** Exposed in snapshots/linter metadata; exact intra-epoch non-active reset transitions inside `run_epoch.rs` are not yet separately toggled in `whatif`.
- **Environment verification:** Verified on Windows 11 + Python `3.13.17` (`numpy 2.5.5`, `pytest 9.2.0`) and **Ubuntu Linux + Python `3.11.18`** via GitHub Actions CI. macOS, Firefox/Safari, and physical mobile devices are untested.

## License

Apache License 2.0 — see [`LICENSE`](LICENSE).
