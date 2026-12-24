# Copyright 2026 Antigravity Clean-Room Contributors
# Licensed under the Apache License, Version 2.0
#
# Generates 3 real mainnet `prooftensor whatif` case studies over consecutive historical epochs:
#   1. SN74 (`LA_WITHOUT_YUMA3`): simulate `--set yuma3_enabled=true`
#   2. Stable vs Volatile subnet weight-copier comparison across lags 0, 1, 2, 3
#   3. SN2 (Yuma3 + Liquid Alpha): simulate `--set bonds_penalty=0`
# Saves snapshots into `tests/fixtures/whatif/` and report into `artifacts/whatif_case_studies.json`.

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from prooftensor.chain_reader import load_consecutive_epochs, save_snapshot
from prooftensor.whatif import run_whatif


def _save_series(netuid: int, eps: list[dict]) -> None:
    d = ROOT / "tests" / "fixtures" / "whatif" / f"sn{netuid}"
    for ep in eps:
        save_snapshot(ep, d / f"block_{ep['epoch_block']}.json")


def main() -> None:
    # 1. SN74: LiquidAlphaOn=True, Yuma3On=False -> test yuma3_enabled=true
    print("Loading 6 consecutive epochs for SN74...", flush=True)
    sn74_eps = load_consecutive_epochs(74, num_epochs=6)
    _save_series(74, sn74_eps)
    cs_sn74 = run_whatif(sn74_eps, {"yuma3_on": True}, add_copier=True, copier_stake_frac=0.10, copier_lags=(0, 1, 2, 3))
    print(f"  SN74 drift={cs_sn74['baseline_multi_epoch_drift']['max_div_err_pp']:.4f}pp turnover={cs_sn74['mean_miner_turnover_l1_half']:.4f}", flush=True)

    # 2. SN2: Yuma3+LA active -> test bonds_penalty=0 + copier comparison
    print("Loading 6 consecutive epochs for SN2...", flush=True)
    sn2_eps = load_consecutive_epochs(2, num_epochs=6)
    _save_series(2, sn2_eps)
    cs_sn2 = run_whatif(sn2_eps, {"bonds_penalty": 0}, add_copier=True, copier_stake_frac=0.10, copier_lags=(0, 1, 2, 3))
    print(f"  SN2  drift={cs_sn2['baseline_multi_epoch_drift']['max_div_err_pp']:.4f}pp turnover={cs_sn2['mean_miner_turnover_l1_half']:.4f}", flush=True)

    # 3. SN4: Classic Yuma -> test yuma3_enabled=true + copier comparison
    print("Loading 6 consecutive epochs for SN4...", flush=True)
    sn4_eps = load_consecutive_epochs(4, num_epochs=6)
    _save_series(4, sn4_eps)
    cs_sn4 = run_whatif(sn4_eps, {"yuma3_on": True}, add_copier=True, copier_stake_frac=0.10, copier_lags=(0, 1, 2, 3))
    print(f"  SN4  drift={cs_sn4['baseline_multi_epoch_drift']['max_div_err_pp']:.4f}pp turnover={cs_sn4['mean_miner_turnover_l1_half']:.4f}", flush=True)

    out_data = {
        "captured_date": time.strftime("%Y-%m-%d", time.gmtime()),
        "captured_at_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "cases": [
            {
                "id": "sn74_enable_yuma3",
                "title": "SN74: Activate Yuma3 (LiquidAlphaOn was inactive)",
                "command": "prooftensor whatif --netuid 74 --epochs 6 --set yuma3_enabled=true --add-copier",
                "result": cs_sn74,
            },
            {
                "id": "sn2_bonds_penalty_zero",
                "title": "SN2: Lower BondsPenalty from 65535 to 0 (Yuma3 + Liquid Alpha)",
                "command": "prooftensor whatif --netuid 2 --epochs 6 --set bonds_penalty=0 --add-copier",
                "result": cs_sn2,
            },
            {
                "id": "sn4_enable_yuma3",
                "title": "SN4: Switch Classic Yuma to Yuma3 + Virtual Copier Sweep",
                "command": "prooftensor whatif --netuid 4 --epochs 6 --set yuma3_enabled=true --add-copier",
                "result": cs_sn4,
            },
        ],
    }
    out = ROOT / "artifacts" / "whatif_case_studies.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(out_data, indent=2), encoding="utf-8")
    print(f"Saved: {out}", flush=True)


if __name__ == "__main__":
    main()
