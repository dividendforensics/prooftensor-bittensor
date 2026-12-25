# Copyright 2026 Antigravity Clean-Room Contributors
# Licensed under the Apache License, Version 2.0
#
# ProofTensor CLI (Track 2 — Tools and Infrastructure):
#   prooftensor replay --netuid N [--block B] [--save-snapshot FILE] [--from-snapshot FILE] [--json]
#   prooftensor lint   --netuid N [--block B] [--from-snapshot FILE] [--json]
#   prooftensor whatif --netuid N [--epochs 6] [--set k=v ...] [--add-copier] [--from-snapshots DIR] [--json]

from __future__ import annotations

import argparse
import glob
import json
import sys
from pathlib import Path
from typing import Any, Sequence

from prooftensor import __version__
from prooftensor.chain_reader import (
    ARCHIVE_RPC,
    load_consecutive_epochs,
    load_snapshot,
    load_subnet_epoch,
    save_snapshot,
)
from prooftensor.linter import lint_snapshot
from prooftensor.replay import replay_snapshot
from prooftensor.whatif import parse_override_pairs, run_whatif


def _load_single_snapshot(args: argparse.Namespace) -> dict[str, Any]:
    if args.from_snapshot:
        matches = sorted(glob.glob(args.from_snapshot))
        if not matches:
            raise FileNotFoundError(f"Snapshot not found: {args.from_snapshot}")
        return load_snapshot(matches[0])
    if args.netuid is None or args.netuid < 1:
        raise ValueError("Provide either --netuid <>=1> or --from-snapshot <path>.")
    snap = load_subnet_epoch(args.netuid, block=args.block, rpc_url=args.rpc_url)
    if getattr(args, "save_snapshot", None):
        save_snapshot(snap, args.save_snapshot)
    return snap


def _cmd_replay(args: argparse.Namespace) -> int:
    snap = _load_single_snapshot(args)
    res = replay_snapshot(snap, top_k=args.top)
    if args.json:
        print(json.dumps(res.to_dict(), indent=2))
        return 0
    if res.epoch_consensus == "null":
        mode = "Null Consensus"
        if res.yuma3_on or res.liquid_alpha_on:
            mode += " (Yuma3On/LA INACTIVE)"
    else:
        mode = "Yuma3" if res.yuma3_on else "Yuma2"
        if res.yuma3_on and res.liquid_alpha_on:
            mode += " + Liquid Alpha"
        elif res.liquid_alpha_on:
            mode += " (LiquidAlphaOn=true, INACTIVE)"
    print(f"=== ProofTensor Replay: SN{res.netuid} @ block {res.epoch_block} ({mode}) ===")
    print(f"  n_uids={res.n_uids}  active_validators={res.active_validators}  mechanisms={res.mechanism_count} {res.mechanism_emission_split}")
    print(f"  max_div_err={res.max_div_err_pct:.4f}%  max_inc_err={res.max_inc_err_pct:.4f}%  L1/2_div={res.l1_half_div_pct:.4f}%  within_0.01%={res.within_001_pct}")
    print(f"  {'UID':>4}  {'ChainDiv%':>9}  {'ReplayDiv%':>10}  {'Err(pp)':>8}  {'Hotkey'}")
    for d in res.top_diffs:
        print(f"  {d.uid:4d}  {d.chain_div_pct:9.4f}  {d.replay_div_pct:10.4f}  {d.div_err_pp:8.5f}  {d.hotkey[:20]}...")
    return 0


def _cmd_lint(args: argparse.Namespace) -> int:
    snap = _load_single_snapshot(args)
    rep = lint_snapshot(snap)
    if args.json:
        print(json.dumps(rep.to_dict(), indent=2))
        return 0
    print(f"=== ProofTensor Config Lint: SN{rep.netuid} @ block {rep.epoch_block} (mechanisms={rep.mechanism_count}) ===")
    if not rep.findings:
        print("  No rule findings.")
        return 0
    for f in rep.findings:
        print(f"  [{f.severity.upper()}] {f.rule_id}: {f.title}")
        print(f"    observed: {json.dumps(f.observed)}")
        print(f"    source  : {f.source_ref}")
    return 0


def _cmd_whatif(args: argparse.Namespace) -> int:
    overrides = parse_override_pairs(args.set or [])
    if args.epochs < 1:
        raise ValueError(f"--epochs must be >= 1, got {args.epochs}.")
    if args.warmup_epochs is not None and args.warmup_epochs < 0:
        raise ValueError(f"--warmup-epochs must be >= 0, got {args.warmup_epochs}.")
    if args.from_snapshots:
        sdir = Path(args.from_snapshots)
        if not sdir.exists() or not sdir.is_dir():
            raise FileNotFoundError(f"Snapshots directory not found: {sdir}")
        files = sorted(sdir.glob("*.json"))
        if not files:
            raise FileNotFoundError(f"No JSON snapshots found in {sdir}")
        epochs = [load_snapshot(f) for f in files]
        epochs.sort(key=lambda e: int(e["epoch_block"]))
    else:
        if args.netuid is None or args.netuid < 1:
            raise ValueError("Provide either --netuid <>=1> or --from-snapshots <dir>.")
        epochs = load_consecutive_epochs(
            args.netuid, num_epochs=args.epochs, end_block=args.block, rpc_url=args.rpc_url
        )
        if getattr(args, "save_snapshots", None):
            out_dir = Path(args.save_snapshots)
            for ep in epochs:
                save_snapshot(ep, out_dir / f"block_{ep['epoch_block']}.json")

    res = run_whatif(
        epochs,
        overrides,
        add_copier=args.add_copier,
        copier_stake_frac=args.copier_stake_frac,
        warmup_epochs=args.warmup_epochs,
        top_k=args.top,
    )
    if args.json:
        print(json.dumps(res, indent=2))
        return 0
    drift = res["baseline_multi_epoch_drift"]
    print(f"=== ProofTensor What-If: SN{res['netuid']} ({res['epochs_count']} epochs: {res['start_block']} -> {res['end_block']}) ===")
    print(f"  overrides              : {json.dumps(res['overrides'])}")
    print(f"  baseline multi-ep drift: max_div_err={drift['max_div_err_pp']:.4f}pp  L1/2={drift['l1_half_div_err_pct']:.4f}%")
    print(f"  mean miner turnover    : {res['mean_miner_turnover_l1_half']:.4f} (L1/2)")
    print(f"  ASSUMPTION             : {res['assumption']}")
    print(f"  {'Hotkey':22}  {'Base%':>8}  {'New%':>8}  {'Delta(pp)':>9}")
    for d in res["top_validator_deltas"]:
        print(f"  {d['hotkey'][:22]:22}  {d['baseline_div_pct']:8.4f}  {d['counterfactual_div_pct']:8.4f}  {d['delta_pp']:+9.4f}")
    if res["virtual_copier_sweep"]:
        print("  Virtual Weight-Copier Sweep:")
        for c in res["virtual_copier_sweep"]:
            print(
                f"    lag={c['lag_epochs']}  stake={c['copier_stake_pct']:.1f}%  "
                f"div_share={c['copier_avg_div_share_pct']:.4f}%  "
                f"avg_roi={c['roi_per_stake']:.4f}x  final_ep_roi={c['final_epoch_roi_per_stake']:.4f}x"
            )
        if res.get("bond_warmup_note"):
            print(f"  NOTE                   : {res['bond_warmup_note']}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="prooftensor",
        description="Replay any Bittensor subnet's real epoch, lint settings, and test changes before going on-chain.",
    )
    parser.add_argument("--version", action="version", version=f"prooftensor {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    p_rep = sub.add_parser("replay", help="Replay a real mainnet epoch and compare against on-chain dividends.")
    p_rep.add_argument("--netuid", type=int, default=None, help="Non-root mainnet netuid (>= 1).")
    p_rep.add_argument("--block", type=int, default=None, help="Optional historical block number.")
    p_rep.add_argument("--rpc-url", default=ARCHIVE_RPC)
    p_rep.add_argument("--save-snapshot", default=None, help="Save fetched epoch JSON for offline replay.")
    p_rep.add_argument("--from-snapshot", default=None, help="Replay from a saved JSON snapshot (supports glob).")
    p_rep.add_argument("--top", type=int, default=12)
    p_rep.add_argument("--json", action="store_true")
    p_rep.set_defaults(func=_cmd_replay)

    p_lint = sub.add_parser("lint", help="Check subnet settings against chain rules (no arbitrary risk score).")
    p_lint.add_argument("--netuid", type=int, default=None)
    p_lint.add_argument("--block", type=int, default=None)
    p_lint.add_argument("--rpc-url", default=ARCHIVE_RPC)
    p_lint.add_argument("--from-snapshot", default=None)
    p_lint.add_argument("--json", action="store_true")
    p_lint.set_defaults(func=_cmd_lint)

    p_wi = sub.add_parser("whatif", help="Replay consecutive real epochs with counterfactual setting changes.")
    p_wi.add_argument("--netuid", type=int, default=None)
    p_wi.add_argument("--block", type=int, default=None, help="Optional ending block number.")
    p_wi.add_argument("--epochs", type=int, default=6)
    p_wi.add_argument("--rpc-url", default=ARCHIVE_RPC)
    p_wi.add_argument("--from-snapshots", default=None, help="Directory of saved consecutive epoch JSONs.")
    p_wi.add_argument("--save-snapshots", default=None, help="Save fetched consecutive epoch JSONs to directory.")
    p_wi.add_argument("--set", action="append", default=[], help="Override parameter (e.g., yuma3_enabled=true).")
    p_wi.add_argument("--add-copier", action="store_true", help="Sweep a virtual weight-copier across lags 0..3.")
    p_wi.add_argument("--copier-stake-frac", type=float, default=0.10)
    p_wi.add_argument("--warmup-epochs", type=int, default=None, help="Override post-start warmup epochs excluded from copier avg.")
    p_wi.add_argument("--top", type=int, default=10)
    p_wi.add_argument("--json", action="store_true")
    p_wi.set_defaults(func=_cmd_whatif)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    try:
        args = build_parser().parse_args(argv)
        code = int(args.func(args))
    except SystemExit as exc:
        if argv is not None:
            return int(exc.code) if isinstance(exc.code, int) else 2
        raise
    except (FileNotFoundError, ValueError, RuntimeError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        if argv is None:
            raise SystemExit(1)
        return 1
    if argv is None and code != 0:
        raise SystemExit(code)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
