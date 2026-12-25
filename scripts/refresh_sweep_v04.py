# Copyright 2026 Antigravity Clean-Room Contributors
# Licensed under the Apache License, Version 2.0
#
# Refreshes the 15 previously residual subnets (11 Null + 4 Yuma multi-mechanism:
# 3, 23, 24, 37, 42, 44, 46, 57, 58, 87, 93, 107, 116, 120, 135) plus SN8/SN75 check
# using the v0.4.0 replay/chain_reader fixes:
#   - Multi-mech prev_step_block fallback to mech 0
#   - Un-normalized on-chain u16 floor-truncated Dividends/Incentive comparison
#   - Null sub-threshold stake recovery via TotalHotkeyAlpha + TaoWeight

from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from prooftensor.chain_reader import ARCHIVE_RPC, FINNEY_RPC, load_subnet_epoch, save_snapshot
from prooftensor.linter import lint_snapshot
from prooftensor.replay import replay_snapshot

REFRESH_NETUIDS = (3, 23, 24, 37, 42, 44, 46, 57, 58, 87, 93, 107, 116, 120, 135)


def _fetch(netuid: int) -> dict[str, Any]:
    last_exc: Exception | None = None
    for url in (FINNEY_RPC, ARCHIVE_RPC):
        try:
            return load_subnet_epoch(netuid, rpc_url=url)
        except Exception as exc:
            last_exc = exc
            time.sleep(0.8)
    raise RuntimeError(f"Failed SN{netuid}: {last_exc}")


def main() -> None:
    sweep_path = ROOT / "artifacts" / "mainnet_replay_sweep.json"
    lint_path = ROOT / "artifacts" / "mainnet_lint_report.json"

    sweep = json.loads(sweep_path.read_text(encoding="utf-8"))
    lint_doc = json.loads(lint_path.read_text(encoding="utf-8"))

    subnets_by_id = {int(s["netuid"]): s for s in sweep["subnets"]}
    lints_by_id = {int(lr["netuid"]): lr for lr in lint_doc["reports"]}

    # First refresh any saved fixtures in tests/fixtures/epochs/ cleanly without RPC
    # (updates SN8 max_inc_err etc. with v0.4.0 un-normalized u16 comparison)
    epoch_dir = ROOT / "tests" / "fixtures" / "epochs"
    for fp in sorted(epoch_dir.glob("sn*.json")):
        if fp.stem.startswith(("sn44_", "sn57_")):
            continue
        snap = json.loads(fp.read_text(encoding="utf-8"))
        rep = replay_snapshot(snap).to_dict()
        nid = int(rep["netuid"])
        if nid in subnets_by_id and int(rep["epoch_block"]) == int(subnets_by_id[nid]["epoch_block"]):
            subnets_by_id[nid]["max_div_err_pct"] = rep["max_div_err_pct"]
            subnets_by_id[nid]["max_inc_err_pct"] = rep["max_inc_err_pct"]
            subnets_by_id[nid]["l1_half_div_pct"] = rep["l1_half_div_pct"]
            subnets_by_id[nid]["within_001_pct"] = rep["within_001_pct"]
            print(f"  [fixture] SN{nid:3d} div={rep['max_div_err_pct']:.4f}% inc={rep['max_inc_err_pct']:.4f}% ok={rep['within_001_pct']}", flush=True)

    print(f"Refreshing {len(REFRESH_NETUIDS)} subnets on Finney/Archive RPC (v0.4.0 fixes)...", flush=True)
    for netuid in REFRESH_NETUIDS:
        snap = _fetch(netuid)
        rep = replay_snapshot(snap).to_dict()
        lint = lint_snapshot(snap).to_dict()

        if netuid in (44, 57):
            # Remove older fixture for same netuid so CI stays clean
            for old in epoch_dir.glob(f"sn{netuid}_*.json"):
                old.unlink()
            save_snapshot(snap, epoch_dir / f"sn{netuid}_{snap['epoch_block']}.json")

        subnets_by_id[netuid] = {
            "netuid": rep["netuid"],
            "epoch_block": rep["epoch_block"],
            "n_uids": rep["n_uids"],
            "active_validators": rep["active_validators"],
            "mechanism_count": rep["mechanism_count"],
            "mechanism_emission_split": rep["mechanism_emission_split"],
            "yuma3_on": rep["yuma3_on"],
            "liquid_alpha_on": rep["liquid_alpha_on"],
            "epoch_consensus": rep["epoch_consensus"],
            "kappa": rep["kappa"],
            "bonds_penalty": rep["bonds_penalty"],
            "bonds_moving_average": rep["bonds_moving_average"],
            "max_div_err_pct": rep["max_div_err_pct"],
            "max_inc_err_pct": rep["max_inc_err_pct"],
            "l1_half_div_pct": rep["l1_half_div_pct"],
            "within_001_pct": rep["within_001_pct"],
        }
        lints_by_id[netuid] = lint
        tag = "PASS" if rep["within_001_pct"] else "RESIDUAL"
        print(
            f"  SN{netuid:3d} {tag:8s} mode={rep['epoch_consensus']:4s} mech={rep['mechanism_count']} "
            f"div={rep['max_div_err_pct']:.4f}% inc={rep['max_inc_err_pct']:.4f}%",
            flush=True,
        )
        time.sleep(0.5)

    subnets_sorted = [subnets_by_id[k] for k in sorted(subnets_by_id)]
    lints_sorted = [lints_by_id[k] for k in sorted(lints_by_id)]

    all_ok = [r for r in subnets_sorted if r["within_001_pct"]]
    single = [r for r in subnets_sorted if r["mechanism_count"] == 1]
    single_ok = [r for r in single if r["within_001_pct"]]
    yuma_all = [r for r in subnets_sorted if r["epoch_consensus"] == "yuma"]
    yuma_ok = [r for r in yuma_all if r["within_001_pct"]]
    yuma_single = [r for r in single if r["epoch_consensus"] == "yuma"]
    yuma_single_ok = [r for r in yuma_single if r["within_001_pct"]]
    yuma_multi = [r for r in subnets_sorted if r["mechanism_count"] >= 2 and r["epoch_consensus"] == "yuma"]
    yuma_multi_ok = [r for r in yuma_multi if r["within_001_pct"]]
    null_all = [r for r in subnets_sorted if r["epoch_consensus"] == "null"]
    null_ok = [r for r in null_all if r["within_001_pct"]]
    multi = [r for r in subnets_sorted if r["mechanism_count"] >= 2]
    multi_ok = [r for r in multi if r["within_001_pct"]]
    failed_all = [r for r in subnets_sorted if not r["within_001_pct"]]

    sweep["version"] = "0.4.0"
    sweep["captured_at_utc"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    sweep["replayed_ok"] = len(subnets_sorted)
    sweep["all_within_001_pct"] = len(all_ok)
    sweep["yuma_all_total"] = len(yuma_all)
    sweep["yuma_all_within_001_pct"] = len(yuma_ok)
    sweep["single_mech_total"] = len(single)
    sweep["single_mech_within_001_pct"] = len(single_ok)
    sweep["single_mech_pass_rate_pct"] = round(100.0 * len(single_ok) / max(1, len(single)), 2)
    sweep["yuma_single_mech_total"] = len(yuma_single)
    sweep["yuma_single_mech_within_001_pct"] = len(yuma_single_ok)
    sweep["yuma_single_mech_pass_rate_pct"] = round(100.0 * len(yuma_single_ok) / max(1, len(yuma_single)), 2)
    sweep["yuma_multi_mech_total"] = len(yuma_multi)
    sweep["yuma_multi_mech_within_001_pct"] = len(yuma_multi_ok)
    sweep["null_consensus_total"] = len(null_all)
    sweep["null_consensus_within_001_pct"] = len(null_ok)
    sweep["multi_mech_total"] = len(multi)
    sweep["multi_mech_within_001_pct"] = len(multi_ok)
    sweep["subnets"] = subnets_sorted
    sweep_path.write_text(json.dumps(sweep, indent=2), encoding="utf-8")

    by_rule: dict[str, list[int]] = {}
    for lr in lints_sorted:
        for f in lr["findings"]:
            by_rule.setdefault(f["rule_id"], []).append(lr["netuid"])
    lint_summary = {
        "version": "0.4.0",
        "captured_at_utc": sweep["captured_at_utc"],
        "captured_date": sweep["captured_date"],
        "subnets_checked": len(lints_sorted),
        "counts_by_rule": {k: len(v) for k, v in sorted(by_rule.items())},
        "subnets_by_rule": {k: sorted(v) for k, v in sorted(by_rule.items())},
        "reports": lints_sorted,
    }
    lint_path.write_text(json.dumps(lint_summary, indent=2), encoding="utf-8")

    captured_at = sweep["captured_date"]
    md = [
        f"# Mainnet Epoch Replay Report ({captured_at}, v0.4.0)",
        "",
        f"- Non-root subnets attempted: **{sweep['attempted_non_root']}** (replayed: **{len(subnets_sorted)}**, RPC errors: **{sweep['rpc_errors']}**)",
        f"- All subnets within `0.01%` max dividend error: **{len(all_ok)} / {len(subnets_sorted)}** ({round(100.0 * len(all_ok) / max(1, len(subnets_sorted)), 2)}%)",
        f"- **All Yuma subnets (single + multi-mech):** **{len(yuma_ok)} / {len(yuma_all)}** ({round(100.0 * len(yuma_ok) / max(1, len(yuma_all)), 2)}%)",
        f"- Yuma single-mechanism: **{len(yuma_single_ok)} / {len(yuma_single)} ({sweep['yuma_single_mech_pass_rate_pct']}%)**",
        f"- Yuma multi-mechanism: **{len(yuma_multi_ok)} / {len(yuma_multi)}**",
        f"- `EpochConsensus::Null` (with `TotalHotkeyAlpha` tail recovery): **{len(null_ok)} / {len(null_all)}**",
        "",
        "## Subnets >= 0.01% Error (Transparent Disclosure)",
        "",
        "| NetUID | Block | Mech | Consensus | Yuma3 | LA | Max Div Err | Max Inc Err | L1/2 | Note |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for r in sorted(failed_all, key=lambda x: -x["max_div_err_pct"]):
        note = (
            "Null: residual child-key / `min_stake` rounding"
            if r["epoch_consensus"] == "null"
            else "Multi-mechanism residual"
        )
        md.append(
            f"| {r['netuid']} | {r['epoch_block']} | {r['mechanism_count']} | {r['epoch_consensus']} | "
            f"{r['yuma3_on']} | {r['liquid_alpha_on']} | {r['max_div_err_pct']:.4f}% | "
            f"{r['max_inc_err_pct']:.4f}% | {r['l1_half_div_pct']:.4f}% | {note} |"
        )
    md += [
        "",
        "## Full Results Table",
        "",
        "| NetUID | Block | N | Mech | Consensus | Yuma3 | LA | Max Div Err | Max Inc Err | Pass (<0.01%) |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for r in subnets_sorted:
        md.append(
            f"| {r['netuid']} | {r['epoch_block']} | {r['n_uids']} | {r['mechanism_count']} | {r['epoch_consensus']} | "
            f"{r['yuma3_on']} | {r['liquid_alpha_on']} | {r['max_div_err_pct']:.4f}% | {r['max_inc_err_pct']:.4f}% | "
            f"{'PASS' if r['within_001_pct'] else 'FAIL'} |"
        )
    (ROOT / "docs" / "MAINNET_REPLAY_REPORT.md").write_text("\n".join(md) + "\n", encoding="utf-8")

    lmd = [
        f"# Mainnet Configuration Lint Report ({captured_at}, v0.4.0)",
        "",
        f"Subnets checked: **{len(lints_sorted)}**. Zero arbitrary risk scores — every finding cites `raofoundation/subtensor` Rust code.",
        "",
        "## Summary by Rule",
        "",
        "| Rule | Count | Subnets |",
        "| --- | --- | --- |",
    ]
    for rule_id, sn_list in sorted(by_rule.items()):
        lmd.append(f"| `{rule_id}` | {len(sn_list)} | {', '.join(str(x) for x in sorted(sn_list))} |")
    (ROOT / "docs" / "MAINNET_LINT_REPORT.md").write_text("\n".join(lmd) + "\n", encoding="utf-8")

    print(
        f"\nV0.4.0 SWEEP: all={len(all_ok)}/{len(subnets_sorted)}, "
        f"yuma_all={len(yuma_ok)}/{len(yuma_all)}, "
        f"yuma_single={len(yuma_single_ok)}/{len(yuma_single)}, "
        f"yuma_multi={len(yuma_multi_ok)}/{len(yuma_multi)}, "
        f"null={len(null_ok)}/{len(null_all)}",
        flush=True,
    )
    if failed_all:
        print("RESIDUALS:", [(r["netuid"], r["epoch_consensus"], r["max_div_err_pct"]) for r in sorted(failed_all, key=lambda x: -x["max_div_err_pct"])], flush=True)


if __name__ == "__main__":
    main()
