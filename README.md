# ProofTensor

**Replay any Bittensor subnet's real epoch, then test a setting change before you make it on-chain.**

Open-source Python CLI and web inspector built for **2026 Bittensor Global Hackathon — Track 2 (Tools and Infrastructure)**. Zero Bittensor wallet, zero `Testnet NetUID`, zero `bittensor-core` C-extension, and zero `z3-solver` required. Runs natively on Windows, Linux, and macOS with Python `3.10+` and `numpy`.

- **Live Web Inspector:** https://dividendforensics.github.io/prooftensor-bittensor/
- **Repository (Apache-2.0):** https://github.com/dividendforensics/prooftensor-bittensor
- **Algorithm Attribution:** Epoch replay follows the order of operations in [`raofoundation/subtensor`](https://github.com/raofoundation/subtensor) `pallets/subtensor/src/epoch/run_epoch.rs` (Apache-2.0).

---

## Install (60-second quickstart)

```bash
git clone https://github.com/dividendforensics/prooftensor-bittensor.git
cd prooftensor-bittensor
pip install .
```

## Three Core CLI Commands

```bash
# 1. Replay any mainnet subnet epoch (latest or historical --block)
python -m prooftensor replay --netuid 2 --save-snapshot sn2.json
python -m prooftensor replay --from-snapshot sn2.json --json

# 2. Lint subnet settings against chain rules (zero arbitrary risk scores)
python -m prooftensor lint --netuid 74
python -m prooftensor lint --from-snapshot tests/fixtures/epochs/sn74_9792033.json

# 3. Simulate a setting change across consecutive real epochs + virtual weight-copier
python -m prooftensor whatif --netuid 74 --epochs 6 --set yuma3_enabled=true --add-copier
python -m prooftensor whatif --from-snapshots tests/fixtures/whatif/sn2 --set bonds_penalty=0 --add-copier
```

### Real CLI Output (`SN2 @ block 9792105`, Yuma3 + Liquid Alpha)

```text
=== ProofTensor Replay: SN2 @ block 9792105 (Yuma3 + Liquid Alpha) ===
  n_uids=256  active_validators=4  mechanisms=1 [65535]
  max_div_err=0.0010%  max_inc_err=0.0024%  L1/2_div=0.0011%  within_0.01%=True
   UID  ChainDiv%  ReplayDiv%   Err(pp)  Hotkey
    14    70.5446     70.5437   0.00096  5CwL7enV3rXBRQai6nsP...
   124    20.8658     20.8664   0.00057  5HKykn7m2seLxAzUoo8V...
    92     0.0488      0.0494   0.00055  5EtUYRu7sFqs9obCrN6J...
     5     8.5407      8.5406   0.00016  5FAC51a9Jc3BoHcpGT28...
```

---

## Full 143-Subnet Mainnet Sweep (2026-12-24)

Every non-root subnet on Finney (`TotalNetworks=144`, `143` attempted, `0` RPC errors) was replayed directly from on-chain SCALE storage and compared against on-chain `Dividends`:

| Scope | Within `0.01%` Max Div Error | Rate |
| --- | --- | --- |
| **Yuma single-mechanism subnets** | **`123 / 123`** | **`100.0%`** |
| All single-mechanism subnets (Yuma + Null) | `126 / 133` | `94.74%` |
| `EpochConsensus::Null` subnets | `3 / 11` | `27.27%` |
| Multi-mechanism subnets (`MechanismCountCurrent >= 2`) | `5 / 10` | `50.0%` |
| **All non-root mainnet subnets** | **`131 / 143`** | **`91.61%`** |

Every subnet with `>= 0.01%` error (all 12, max `0.3249%`) is openly listed in [`docs/MAINNET_REPLAY_REPORT.md`](docs/MAINNET_REPLAY_REPORT.md) and [`artifacts/mainnet_replay_sweep.json`](artifacts/mainnet_replay_sweep.json).

- **8 `EpochConsensus::Null` residuals** (`SN3, 24, 37, 42, 46, 58, 116, 120`, `0.0217%–0.3249%`): on-chain `StakeWeight` is `min_stake`-filtered (`run_epoch.rs:755`), while `Null` dividends use unfiltered `total_stake` (`run_epoch.rs:933`).
- **4 multi-mechanism residuals** (`SN44: 0.2477%`, `SN87: 0.1433%`, `SN107: 0.0386%`, `SN93: 0.0224%`): small aggregation/clearing residuals under active multi-mechanism setups.

---

## Real Mainnet Config Lint Findings (2026-12-24)

`prooftensor lint` emits **no arbitrary numeric risk score** — every finding cites exact chain storage items and `raofoundation/subtensor` Rust source logic. Full output: [`docs/MAINNET_LINT_REPORT.md`](docs/MAINNET_LINT_REPORT.md).

| Rule ID | Severity | Count | Mainnet Subnets |
| --- | --- | --- | --- |
| `LA_WITHOUT_YUMA3` | `warning` | `2` | `SN74, SN111` (`LiquidAlphaOn=true` while `Yuma3On=false`, inactive on-chain) |
| `NULL_CONSENSUS_WITH_YUMA_FLAGS` | `warning` | `5` | `SN46, SN57, SN58, SN116, SN135` (`SubnetEpochConsensus=Null` bypasses `Yuma3On`/`LiquidAlphaOn`) |
| `ZERO_EMISSION_MECHANISM` | `info` | `3` | `SN12, SN44, SN87` (mechanism slot with `0` emission split) |
| `BONDS_PENALTY_MAX_PREV_CONSENSUS` | `info` | `6` | `SN2, SN15, SN96, SN106, SN117, SN133` (`BondsPenalty=65535` uses prior-epoch consensus) |
| `CR_DISABLED` | `info` | `100` | Plaintext weights visible before epoch close (`CommitRevealWeightsEnabled=false`) |

---

## Three Multi-Epoch `whatif` Case Studies (2026-12-24)

Each simulation replays **6 consecutive real mainnet epochs**, reports **zero-override baseline drift**, and discloses the fixed-behavior assumption. Raw JSON: [`artifacts/whatif_case_studies.json`](artifacts/whatif_case_studies.json).

1. **SN74 (`9790233 → 9792033`, `--set yuma3_enabled=true --add-copier`)**
   - Baseline 6-epoch drift: `0.0198 pp` (mean miner turnover `L1/2 = 0.0000`).
   - Top validator `5Gjr7Vu...` shifts **`+0.5308 pp`** (`91.0997% → 91.6305%`); smaller validators drop `-0.0093 pp` to `-0.2493 pp`.
   - 10% virtual copier ROI/stake: `0.7726x` across lags `0–3` (flat because miner turnover was `0.0000`).
2. **SN2 (`9790305 → 9792105`, `--set bonds_penalty=0 --add-copier`)**
   - Baseline 6-epoch drift: **`0.0010 pp`** (mean miner turnover `L1/2 = 0.0098`).
   - Top validator `5CwL7en...` shifts **`-0.3578 pp`** (`70.9300% → 70.5721%`); `5HKykn7...` gains `+0.2527 pp`.
   - 10% virtual copier ROI/stake decays with delay: `0.6995x` (lag `0`) → `0.6926x` (lag `1`) → `0.6918x` (lag `2`) → `0.6909x` (lag `3`).
3. **SN4 (`9790303 → 9792103`, `--set yuma3_enabled=true --add-copier`)**
   - Baseline 6-epoch drift: **`0.0017 pp`** (mean miner turnover `L1/2 = 0.0000`).
   - Dividend delta: `0.0000 pp` (with `BondsMovingAverage=1` and static weights, Yuma2 and Yuma3 produce identical shares).
   - 10% virtual copier ROI/stake: `0.8333x` across lags `0–3`.

---

## GitHub Actions CI Integration

Copy [`.github/workflows/prooftensor-whatif.yml`](.github/workflows/prooftensor-whatif.yml) and [`examples/ci_config_change.json`](examples/ci_config_change.json) into your subnet repo to automatically run `replay`, `lint`, and `whatif` on every pull request touching subnet parameters.

## Tests & Verification

```bash
pytest tests/test_replay_lint_whatif.py -v
```

- **13 real mainnet epoch fixtures** in `tests/fixtures/epochs/` covering Yuma3+LA (`SN2`, incl. historical `--block`), Yuma3 (`SN106`, `SN96`), Yuma2 (`SN1`, `SN4`, incl. historical `--block`, `SN8`, `SN19`), `LA_WITHOUT_YUMA3` (`SN74`, `SN111`), multi-mechanism (`SN44`), and `EpochConsensus::Null` (`SN57`).
- Includes a **mutation test** verifying that flipping `yuma3_on=False` on `SN2` breaks replay accuracy (`> 1.0%` error), proving the suite enforces real chain math.
- Earlier proof-mining prototype files are preserved cleanly under `examples/legacy_proof_mining/` and are excluded from the `prooftensor` CLI.

## Known Limitations (Honest Disclosure)

- **Fixed-behavior assumption:** `whatif` holds historical validator weights and stakes constant; it does not model strategic re-optimization after a parameter change.
- **Unfiltered `total_stake` on `Null` subnets:** On-chain `StakeWeight` is `min_stake`-filtered (`run_epoch.rs:755`), while `EpochConsensus::Null` dividends use unfiltered `total_stake` (`run_epoch.rs:933`), causing `0.02%–0.32%` residuals on 8 of 11 `Null` subnets.
- **Multi-mechanism residual:** 4 of 9 Yuma multi-mechanism subnets (`SN44, SN87, SN93, SN107`) remain between `0.0224%` and `0.2477%`.
- **Environment verification:** Verified on Windows 11 + Python `3.13.17` (`numpy 2.5.5`, `pytest 9.2.0`) AND **Ubuntu Linux + Python `3.11.18`** via GitHub Actions (`pip install ".[dev]"`, `pytest 6/6`, `prooftensor replay/lint/whatif` — [Run #51581568088](https://github.com/dividendforensics/prooftensor-bittensor/actions/runs/51581568088), commit `78160ff`).

## License

Apache License 2.0 — see [`LICENSE`](LICENSE).
