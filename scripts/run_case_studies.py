# Copyright 2026 Antigravity Clean-Room Contributors
# Licensed under the Apache License, Version 2.0
#
# Generates 3 real mainnet `prooftensor whatif` case studies (8 consecutive epochs each;
# warmup_epochs_excluded = 3 so copier ROI is measured strictly over 5 post-warmup epochs):
#   1. SN74 (`LA_WITHOUT_YUMA3`): simulate `--set yuma3_enabled=true`
#   2. SN2  (Yuma3 + Liquid Alpha): simulate `--set bonds_penalty=0`
#   3. SN28 (HIGH-TURNOVER volatile Yuma2 subnet): compare true lag=0 vs delayed lag=1..3 copier ROI!

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from prooftensor.chain_reader import load_consecutive_epochs, load_snapshot, save_snapshot
from prooftensor.whatif import run_whatif


def _load_or_fetch(netuid: int, num_epochs: int) -> list[dict]:
    d = ROOT / "tests" / "fixtures" / "whatif" / f"sn{netuid}"
    existing = sorted(d.glob("*.json")) if d.exists() else []
    if len(existing) >= num_epochs:
        eps = [load_snapshot(p) for p in existing[-num_epochs:]]
        eps.sort(key=lambda e: int(e["epoch_block"]))
        return eps
    print(f"Fetching {num_epochs} consecutive epochs for SN{netuid}...", flush=True)
    eps = load_consecutive_epochs(netuid, num_epochs=num_epochs)
    if d.exists():
        for old in d.glob("*.json"):
            old.unlink()
    for ep in eps:
        save_snapshot(ep, d / f"block_{ep['epoch_block']}.json")
    return eps


def main() -> None:
    sn74_eps = _load_or_fetch(74, 8)
    cs_sn74 = run_whatif(sn74_eps, {"yuma3_on": True}, add_copier=True, copier_stake_frac=0.10, copier_lags=(0, 1, 2, 3))
    print(f"SN74: drift={cs_sn74['baseline_multi_epoch_drift']['max_div_err_pp']:.4f}pp turnover={cs_sn74['mean_miner_turnover_l1_half']:.4f} copier={[c['roi_per_stake'] for c in cs_sn74['virtual_copier_sweep']]}", flush=True)

    sn2_eps = _load_or_fetch(2, 8)
    cs_sn2 = run_whatif(sn2_eps, {"bonds_penalty": 0}, add_copier=True, copier_stake_frac=0.10, copier_lags=(0, 1, 2, 3))
    print(f"SN2 : drift={cs_sn2['baseline_multi_epoch_drift']['max_div_err_pp']:.4f}pp turnover={cs_sn2['mean_miner_turnover_l1_half']:.4f} copier={[c['roi_per_stake'] for c in cs_sn2['virtual_copier_sweep']]}", flush=True)

    sn28_eps = _load_or_fetch(28, 8)
    cs_sn28 = run_whatif(sn28_eps, {"yuma3_on": True}, add_copier=True, copier_stake_frac=0.10, copier_lags=(0, 1, 2, 3))
    print(f"SN28: drift={cs_sn28['baseline_multi_epoch_drift']['max_div_err_pp']:.4f}pp turnover={cs_sn28['mean_miner_turnover_l1_half']:.4f} copier={[c['roi_per_stake'] for c in cs_sn28['virtual_copier_sweep']]}", flush=True)

    out_data = {
        "version": "0.4.0",
        "captured_date": time.strftime("%Y-%m-%d", time.gmtime()),
        "captured_at_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "cases": [
            {
                "id": "sn74_enable_yuma3",
                "title": "SN74: Activate Yuma3 (LiquidAlphaOn was inactive)",
                "command": "prooftensor whatif --netuid 74 --epochs 8 --set yuma3_enabled=true --add-copier",
                "result": cs_sn74,
            },
            {
                "id": "sn2_bonds_penalty_zero",
                "title": "SN2: Lower BondsPenalty from 65535 to 0 (Yuma3 + Liquid Alpha)",
                "command": "prooftensor whatif --netuid 2 --epochs 8 --set bonds_penalty=0 --add-copier",
                "result": cs_sn2,
            },
            {
                "id": "sn28_volatile_copier_sweep",
                "title": "SN28: High-Turnover Volatile Subnet — Copier Lag Decay (lag 0 vs 1..3)",
                "command": "prooftensor whatif --netuid 28 --epochs 8 --set yuma3_enabled=true --add-copier",
                "result": cs_sn28,
            },
        ],
    }
    out = ROOT / "artifacts" / "whatif_case_studies.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(out_data, indent=2), encoding="utf-8")
    print(f"Saved: {out}", flush=True)


if __name__ == "__main__":
    main()
