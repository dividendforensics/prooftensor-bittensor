# Copyright 2026 Antigravity Clean-Room Contributors
# Licensed under the Apache License, Version 2.0
#
# Full Mainnet Replay & Config Lint Sweep across all non-root Bittensor subnets.
# Saves:
#   artifacts/mainnet_replay_sweep.json
#   artifacts/mainnet_lint_report.json
#   docs/MAINNET_REPLAY_REPORT.md
#   docs/MAINNET_LINT_REPORT.md
#   tests/fixtures/epochs/*.json (curated real epoch fixtures)

from __future__ import annotations

import concurrent.futures
import json
import sys
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from prooftensor.chain_reader import ARCHIVE_RPC, FINNEY_RPC, get_total_networks, load_subnet_epoch, save_snapshot
from prooftensor.linter import lint_snapshot
from prooftensor.replay import replay_snapshot

FIXTURE_NETUIDS = {1, 2, 4, 8, 19, 44, 74, 96, 106, 111}


def _worker(netuid: int) -> tuple[int, dict[str, Any] | None, dict[str, Any] | None, str | None]:
    # Prefer FINNEY_RPC for latest epochs (high rate limit), fallback to ARCHIVE_RPC if needed
    last_exc: Exception | None = None
    for url in (FINNEY_RPC, ARCHIVE_RPC):
        try:
            snap = load_subnet_epoch(netuid, rpc_url=url)
            rep = replay_snapshot(snap)
            lint = lint_snapshot(snap)
            if netuid in FIXTURE_NETUIDS:
                save_snapshot(snap, ROOT / "tests" / "fixtures" / "epochs" / f"sn{netuid}_{snap['epoch_block']}.json")
            time.sleep(0.25)
            return netuid, rep.to_dict(), lint.to_dict(), None
        except Exception as exc:
            last_exc = exc
            time.sleep(0.6)
    return netuid, None, None, f"{type(last_exc).__name__}: {str(last_exc)[:180]}"


def main() -> None:
    t0 = time.perf_counter()
    total_nets = get_total_networks()
    netuids = list(range(1, total_nets))
    print(f"Sweeping {len(netuids)} non-root mainnet subnets (TotalNetworks={total_nets}, workers=2)...", flush=True)

    replays: list[dict[str, Any]] = []
    lints: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []

    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as ex:
        for netuid, rep, lint, err in ex.map(_worker, netuids):
            if err is not None:
                errors.append({"netuid": netuid, "error": err})
                print(f"  SN{netuid:3d} ERR {err}", flush=True)
            else:
                assert rep is not None and lint is not None
                replays.append(rep)
                lints.append(lint)
                tag = "PASS" if rep["within_001_pct"] else "FAIL"
                print(
                    f"  SN{netuid:3d} {tag} mech={rep['mechanism_count']} y3={int(rep['yuma3_on'])} la={int(rep['liquid_alpha_on'])} "
                    f"div={rep['max_div_err_pct']:.4f}% inc={rep['max_inc_err_pct']:.4f}% lint={len(lint['findings'])}",
                    flush=True,
                )

    single = [r for r in replays if r["mechanism_count"] == 1]
    multi = [r for r in replays if r["mechanism_count"] >= 2]
    single_ok = [r for r in single if r["within_001_pct"]]
    multi_ok = [r for r in multi if r["within_001_pct"]]
    all_ok = [r for r in replays if r["within_001_pct"]]
    failed_all = [r for r in replays if not r["within_001_pct"]]

    captured_at = time.strftime("%Y-%m-%d", time.gmtime())
    sweep_summary = {
        "captured_at_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "captured_date": captured_at,
        "total_networks_on_chain": total_nets,
        "attempted_non_root": len(netuids),
        "replayed_ok": len(replays),
        "rpc_errors": len(errors),
        "all_within_001_pct": len(all_ok),
        "single_mech_total": len(single),
        "single_mech_within_001_pct": len(single_ok),
        "single_mech_pass_rate_pct": round(100.0 * len(single_ok) / max(1, len(single)), 2),
        "multi_mech_total": len(multi),
        "multi_mech_within_001_pct": len(multi_ok),
        "elapsed_sec": round(time.perf_counter() - t0, 1),
        "errors": errors,
        "subnets": [
            {
                "netuid": r["netuid"],
                "epoch_block": r["epoch_block"],
                "n_uids": r["n_uids"],
                "active_validators": r["active_validators"],
                "mechanism_count": r["mechanism_count"],
                "mechanism_emission_split": r["mechanism_emission_split"],
                "yuma3_on": r["yuma3_on"],
                "liquid_alpha_on": r["liquid_alpha_on"],
                "epoch_consensus": r.get("epoch_consensus", "yuma"),
                "kappa": r["kappa"],
                "bonds_penalty": r["bonds_penalty"],
                "bonds_moving_average": r["bonds_moving_average"],
                "max_div_err_pct": r["max_div_err_pct"],
                "max_inc_err_pct": r["max_inc_err_pct"],
                "l1_half_div_pct": r["l1_half_div_pct"],
                "within_001_pct": r["within_001_pct"],
            }
            for r in sorted(replays, key=lambda x: x["netuid"])
        ],
    }

    (ROOT / "artifacts").mkdir(parents=True, exist_ok=True)
    (ROOT / "docs").mkdir(parents=True, exist_ok=True)
    (ROOT / "artifacts" / "mainnet_replay_sweep.json").write_text(
        json.dumps(sweep_summary, indent=2), encoding="utf-8"
    )

    # Lint summary grouped by rule
    by_rule: dict[str, list[int]] = {}
    for lr in lints:
        for f in lr["findings"]:
            by_rule.setdefault(f["rule_id"], []).append(lr["netuid"])
    lint_summary = {
        "captured_at_utc": sweep_summary["captured_at_utc"],
        "captured_date": captured_at,
        "subnets_checked": len(lints),
        "counts_by_rule": {k: len(v) for k, v in sorted(by_rule.items())},
        "subnets_by_rule": {k: sorted(v) for k, v in sorted(by_rule.items())},
        "reports": sorted(lints, key=lambda x: x["netuid"]),
    }
    (ROOT / "artifacts" / "mainnet_lint_report.json").write_text(
        json.dumps(lint_summary, indent=2), encoding="utf-8"
    )

    # Markdown Replay Report
    md = [
        f"# Mainnet Epoch Replay Report ({captured_at})",
        "",
        f"- Non-root subnets attempted: **{len(netuids)}** (replayed: **{len(replays)}**, RPC errors: **{len(errors)}**)",
        f"- All subnets within `0.01%` max dividend error: **{len(all_ok)} / {len(replays)}**",
        f"- Single-mechanism within `0.01%`: **{len(single_ok)} / {len(single)} ({sweep_summary['single_mech_pass_rate_pct']}%)**",
        f"- Multi-mechanism within `0.01%`: **{len(multi_ok)} / {len(multi)}**",
        "",
        "## Subnets >= 0.01% Error (Transparent Disclosure)",
        "",
        "| NetUID | Block | Mech | Yuma3 | LA | Max Div Err | Max Inc Err | L1/2 |",
        "| --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for r in sorted(failed_all, key=lambda x: -x["max_div_err_pct"]):
        md.append(f"| {r['netuid']} | {r['epoch_block']} | {r['mechanism_count']} | {r['yuma3_on']} | {r['liquid_alpha_on']} | {r['max_div_err_pct']:.4f}% | {r['max_inc_err_pct']:.4f}% | {r['l1_half_div_pct']:.4f}% |")
    if errors:
        md += ["", "## RPC Errors", ""]
        for e in errors:
            md.append(f"- SN{e['netuid']}: `{e['error']}`")
    md += [
        "",
        "## Full Results Table",
        "",
        "| NetUID | Block | N | Mech | Yuma3 | LA | Max Div Err | Max Inc Err | Pass (<0.01%) |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for r in sweep_summary["subnets"]:
        md.append(
            f"| {r['netuid']} | {r['epoch_block']} | {r['n_uids']} | {r['mechanism_count']} | "
            f"{r['yuma3_on']} | {r['liquid_alpha_on']} | {r['max_div_err_pct']:.4f}% | {r['max_inc_err_pct']:.4f}% | "
            f"{'PASS' if r['within_001_pct'] else 'FAIL'} |"
        )
    (ROOT / "docs" / "MAINNET_REPLAY_REPORT.md").write_text("\n".join(md) + "\n", encoding="utf-8")

    # Markdown Lint Report
    lmd = [
        f"# Mainnet Configuration Lint Report ({captured_at})",
        "",
        f"Subnets checked: **{len(lints)}**. Zero arbitrary risk scores — every finding cites `raofoundation/subtensor` Rust code.",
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
        f"\nDONE in {sweep_summary['elapsed_sec']}s: "
        f"single={len(single_ok)}/{len(single)} ({sweep_summary['single_mech_pass_rate_pct']}%), "
        f"multi={len(multi_ok)}/{len(multi)}, errors={len(errors)}",
        flush=True,
    )


if __name__ == "__main__":
    main()
