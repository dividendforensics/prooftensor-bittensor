# Copyright 2026 Antigravity Clean-Room Contributors
# Licensed under the Apache License, Version 2.0
#
# Patches the 11 EpochConsensus::Null subnets discovered on Finney into the
# existing 143-subnet sweep & lint artifacts, saves SN57 as a fixture, and
# regenerates docs/MAINNET_REPLAY_REPORT.md and docs/MAINNET_LINT_REPORT.md.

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

NULL_NETUIDS = (3, 23, 24, 37, 42, 46, 57, 58, 116, 120, 135)


def _fetch_subnet(netuid: int) -> dict[str, Any]:
    last_exc: Exception | None = None
    for url in (FINNEY_RPC, ARCHIVE_RPC):
        try:
            snap = load_subnet_epoch(netuid, rpc_url=url)
            return snap
        except Exception as exc:
            last_exc = exc
            time.sleep(0.8)
    raise RuntimeError(f"Failed to fetch SN{netuid}: {last_exc}")


def main() -> None:
    sweep_path = ROOT / "artifacts" / "mainnet_replay_sweep.json"
    lint_path = ROOT / "artifacts" / "mainnet_lint_report.json"

    sweep = json.loads(sweep_path.read_text(encoding="utf-8"))
    lint_doc = json.loads(lint_path.read_text(encoding="utf-8"))

    # Default existing records to "yuma" before patching the 11 Null subnets
    subnets_by_id: dict[int, dict[str, Any]] = {}
    for s in sweep["subnets"]:
        s.setdefault("epoch_consensus", "yuma")
        subnets_by_id[int(s["netuid"])] = s

    lints_by_id: dict[int, dict[str, Any]] = {}
    for lr in lint_doc["reports"]:
        lints_by_id[int(lr["netuid"])] = lr

    print(f"Patching {len(NULL_NETUIDS)} EpochConsensus::Null subnets sequentially...", flush=True)
    for netuid in NULL_NETUIDS:
        snap = _fetch_subnet(netuid)
        rep = replay_snapshot(snap).to_dict()
        lint = lint_snapshot(snap).to_dict()

        if netuid == 57:
            save_snapshot(snap, ROOT / "tests" / "fixtures" / "epochs" / f"sn57_{snap['epoch_block']}.json")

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
            f"  SN{netuid:3d} {tag} mode={rep['epoch_consensus']} mech={rep['mechanism_count']} "
            f"y3={int(rep['yuma3_on'])} la={int(rep['liquid_alpha_on'])} "
            f"div={rep['max_div_err_pct']:.4f}% inc={rep['max_inc_err_pct']:.4f}% "
            f"lint={[f['rule_id'] for f in lint['findings']]}",
            flush=True,
        )
        time.sleep(0.5)

    subnets_sorted = [subnets_by_id[k] for k in sorted(subnets_by_id)]
    lints_sorted = [lints_by_id[k] for k in sorted(lints_by_id)]

    all_ok = [r for r in subnets_sorted if r["within_001_pct"]]
    single = [r for r in subnets_sorted if r["mechanism_count"] == 1]
    single_ok = [r for r in single if r["within_001_pct"]]
    yuma_single = [r for r in single if r["epoch_consensus"] == "yuma"]
    yuma_single_ok = [r for r in yuma_single if r["within_001_pct"]]
    null_all = [r for r in subnets_sorted if r["epoch_consensus"] == "null"]
    null_ok = [r for r in null_all if r["within_001_pct"]]
    multi = [r for r in subnets_sorted if r["mechanism_count"] >= 2]
    multi_ok = [r for r in multi if r["within_001_pct"]]
    failed_all = [r for r in subnets_sorted if not r["within_001_pct"]]

    sweep["captured_at_utc"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    sweep["replayed_ok"] = len(subnets_sorted)
    sweep["all_within_001_pct"] = len(all_ok)
    sweep["single_mech_total"] = len(single)
    sweep["single_mech_within_001_pct"] = len(single_ok)
    sweep["single_mech_pass_rate_pct"] = round(100.0 * len(single_ok) / max(1, len(single)), 2)
    sweep["yuma_single_mech_total"] = len(yuma_single)
    sweep["yuma_single_mech_within_001_pct"] = len(yuma_single_ok)
    sweep["yuma_single_mech_pass_rate_pct"] = round(100.0 * len(yuma_single_ok) / max(1, len(yuma_single)), 2)
    sweep["null_consensus_total"] = len(null_all)
    sweep["null_consensus_within_001_pct"] = len(null_ok)
    sweep["multi_mech_total"] = len(multi)
    sweep["multi_mech_within_001_pct"] = len(multi_ok)
    sweep["subnets"] = subnets_sorted
    sweep_path.write_text(json.dumps(sweep, indent=2), encoding="utf-8")

    # Rebuild lint summary grouped by rule
    by_rule: dict[str, list[int]] = {}
    for lr in lints_sorted:
        for f in lr["findings"]:
            by_rule.setdefault(f["rule_id"], []).append(lr["netuid"])
    lint_summary = {
        "captured_at_utc": sweep["captured_at_utc"],
        "captured_date": sweep["captured_date"],
        "subnets_checked": len(lints_sorted),
        "counts_by_rule": {k: len(v) for k, v in sorted(by_rule.items())},
        "subnets_by_rule": {k: sorted(v) for k, v in sorted(by_rule.items())},
        "reports": lints_sorted,
    }
    lint_path.write_text(json.dumps(lint_summary, indent=2), encoding="utf-8")

    # Regenerate docs/MAINNET_REPLAY_REPORT.md
    captured_at = sweep["captured_date"]
    md = [
        f"# Mainnet Epoch Replay Report ({captured_at})",
        "",
        f"- Non-root subnets attempted: **{sweep['attempted_non_root']}** (replayed: **{len(subnets_sorted)}**, RPC errors: **{sweep['rpc_errors']}**)",
        f"- All subnets within `0.01%` max dividend error: **{len(all_ok)} / {len(subnets_sorted)}** ({round(100.0 * len(all_ok) / max(1, len(subnets_sorted)), 2)}%)",
        f"- Yuma single-mechanism within `0.01%`: **{len(yuma_single_ok)} / {len(yuma_single)} ({sweep['yuma_single_mech_pass_rate_pct']}%)**",
        f"- All single-mechanism (Yuma + Null) within `0.01%`: **{len(single_ok)} / {len(single)} ({sweep['single_mech_pass_rate_pct']}%)**",
        f"- `EpochConsensus::Null` subnets within `0.01%`: **{len(null_ok)} / {len(null_all)}** (residual arises because on-chain `StakeWeight` is `min_stake`-filtered at `run_epoch.rs:755` while Null dividends use unfiltered `total_stake` at `run_epoch.rs:933`)",
        f"- Multi-mechanism within `0.01%`: **{len(multi_ok)} / {len(multi)}**",
        "",
        "## Subnets >= 0.01% Error (Transparent Disclosure)",
        "",
        "| NetUID | Block | Mech | Consensus | Yuma3 | LA | Max Div Err | Max Inc Err | L1/2 | Note |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for r in sorted(failed_all, key=lambda x: -x["max_div_err_pct"]):
        if r["epoch_consensus"] == "null":
            note = "Null: unfiltered `total_stake` vs `min_stake`-filtered `StakeWeight`"
        else:
            note = "Multi-mechanism aggregation / clearing residual"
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

    # Regenerate docs/MAINNET_LINT_REPORT.md
    lmd = [
        f"# Mainnet Configuration Lint Report ({captured_at})",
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
        f"\nPATCHED SUMMARY: all={len(all_ok)}/{len(subnets_sorted)}, "
        f"yuma_single={len(yuma_single_ok)}/{len(yuma_single)} ({sweep['yuma_single_mech_pass_rate_pct']}%), "
        f"single_all={len(single_ok)}/{len(single)} ({sweep['single_mech_pass_rate_pct']}%), "
        f"null={len(null_ok)}/{len(null_all)}, multi={len(multi_ok)}/{len(multi)}",
        flush=True,
    )
    print(f"LINT COUNTS: {lint_summary['counts_by_rule']}", flush=True)


if __name__ == "__main__":
    main()
