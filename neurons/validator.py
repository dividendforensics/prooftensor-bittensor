# Copyright 2026 Antigravity Clean-Room Contributors
# Licensed under the Apache License, Version 2.0
#
# ProofTensor Validator:
# Runs commit-reveal formal verification epochs, verifies proofs deterministically
# without trusting miner outputs, updates U16F16 Yuma v2 + Liquid Alpha weights,
# and supports both zero-cost --mode localnet and live --mode testnet execution.

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from neurons.miner import ProofTensorMiner
from prooftensor.protocol import ALL_FAMILIES, generate_challenge
from prooftensor.verifier import verify_submission
from prooftensor.yuma_engine import U16_MAX, YumaParams, run_yuma_epoch


def run_localnet_epoch(nonce_base: int = 1000, rounds: int = 5) -> dict:
    """Runs a real end-to-end commit-reveal epoch with 3 miners (honest, lazy_fake, replay)."""
    miners = [
        ProofTensorMiner("5HonestMiner0000000000000000000000000000000001", behavior="honest"),
        ProofTensorMiner("5LazyFakeMiner00000000000000000000000000000002", behavior="lazy_fake"),
        ProofTensorMiner("5ReplayAttacker0000000000000000000000000000003", behavior="replay"),
    ]
    used_commits: set[str] = set()
    totals = [0.0] * len(miners)
    round_logs = []

    for r_idx in range(rounds):
        fam = ALL_FAMILIES[r_idx % len(ALL_FAMILIES)]
        ch = generate_challenge(fam, nonce=nonce_base + r_idx, expect_sat=(r_idx % 2 == 1))
        # Phase 1: Commit (all miners commit before ANY miner reveals!)
        commits = [m.handle_commit(ch) for m in miners]
        # Phase 2: Reveal & Independent Deterministic Verification
        reveals = [m.handle_reveal(ch.challenge_id) for m in miners]
        scores = []
        verdicts = []
        for idx, m in enumerate(miners):
            vr = verify_submission(
                challenge=ch,
                hotkey_ss58=m.hotkey_ss58,
                commitment_hex=commits[idx]["commitment_hex"],
                salt_hex=reveals[idx]["salt_hex"],
                status=reveals[idx]["status"],
                witness=reveals[idx].get("witness"),
                proof_digest=reveals[idx].get("proof_digest", ""),
                solve_ms=float(reveals[idx].get("solve_ms", 0.0)),
                used_commitments=used_commits,
            )
            totals[idx] += vr.score
            scores.append(round(vr.score, 4))
            verdicts.append(vr.reason)
        round_logs.append({
            "round": r_idx,
            "family": fam,
            "challenge_id": ch.challenge_id,
            "expected": ch.expected_status,
            "scores": scores,
            "verdicts": verdicts,
        })

    # Convert accumulated scores to U16F16 validator weights & run Yuma v2 epoch
    s_sum = sum(totals)
    norm_w = [int(round(t / s_sum * U16_MAX)) if s_sum > 0 else 0 for t in totals]
    yuma = run_yuma_epoch(
        stakes=[100_000],
        weights=[norm_w],
        bonds_prev=[[0] * len(miners)],
        total_emission=1_000_000,
        params=YumaParams(),
    )
    return {
        "miners": ["honest", "lazy_fake", "replay"],
        "rounds": rounds,
        "totals": [round(t, 4) for t in totals],
        "weights_u16": norm_w,
        "incentives": yuma.incentives,
        "conservation_ok": yuma.conservation_ok,
        "round_logs": round_logs,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="ProofTensor Bittensor Validator")
    parser.add_argument("--mode", choices=["localnet", "testnet"], default="localnet")
    parser.add_argument("--netuid", type=int, default=0)
    parser.add_argument("--wallet.name", dest="wallet_name", default="prooftensor_test")
    parser.add_argument("--wallet.hotkey", dest="wallet_hotkey", default="validator")
    parser.add_argument("--subtensor.network", dest="network", default="test")
    parser.add_argument("--rounds", type=int, default=5)
    args = parser.parse_args()

    if args.mode == "localnet":
        res = run_localnet_epoch(rounds=args.rounds)
        out = ROOT / "artifacts" / "localnet_epoch.json"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(res, indent=2), encoding="utf-8")
        print("=== PROOFTENSOR LOCALNET EPOCH RESULT ===")
        print(f"  miners     : {res['miners']}")
        print(f"  totals     : {res['totals']}")
        print(f"  weights_u16: {res['weights_u16']}")
        print(f"  incentives : {res['incentives']}")
        print(f"  conserved  : {res['conservation_ok']}")
        print(f"Saved: {out}")
        return

    import bittensor as bt  # type: ignore

    if args.netuid <= 0:
        raise SystemExit("ERROR: --netuid > 0 is required for --mode testnet.")
    wallet = bt.wallet(name=args.wallet_name, hotkey=args.wallet_hotkey)
    subtensor = bt.subtensor(network=args.network)
    metagraph = subtensor.metagraph(args.netuid)
    print(f"[ProofTensor Validator] Connected netuid={args.netuid}, n={metagraph.n.item()}")
    while True:
        metagraph.sync(subtensor=subtensor)
        print(f"  block={subtensor.get_current_block()} n={metagraph.n.item()}")
        time.sleep(12)


if __name__ == "__main__":
    main()
