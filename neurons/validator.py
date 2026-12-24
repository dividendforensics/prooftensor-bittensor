# Copyright 2026 Antigravity Clean-Room Contributors
# Licensed under the Apache License, Version 2.0
#
# ProofTensor Validator (Bittensor SDK v11 compatible):
# - --mode localnet      : zero-cost in-process commit-reveal epoch (single-winner per challenge)
# - --mode localnet-http : real TCP HTTP socket E2E across 3 live miner servers
# - --mode testnet       : Bittensor v11 Wallet + Subtensor + Metagraph + bt.http_auth.sign
#                          HTTP commit/reveal + minimal UNSAT core verification + SetWeights intent
#
# SECURITY INVARIANTS:
# - Challenge entropy ALWAYS uses CSPRNG (`secrets.token_bytes(32)`), never public block numbers.
# - Latency is ALWAYS measured by validator wall-clock around the commit round-trip.
# - Round reward uses `settle_round_single_winner` so cloning one solution across k UIDs never
#   multiplies attacker share.

from __future__ import annotations

import argparse
import json
import secrets
import sys
import threading
import time
import urllib.request
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from neurons.miner import ProofTensorMiner, create_http_axon_server
from prooftensor.protocol import ALL_FAMILIES, generate_challenge
from prooftensor.verifier import settle_round_single_winner
from prooftensor.yuma_engine import U16_MAX, YumaParams, run_yuma_epoch


def _normalize_u16_weights(totals: list[float]) -> list[int]:
    s_sum = sum(totals)
    if s_sum <= 0.0:
        return [0] * len(totals)
    return [int(round(t / s_sum * U16_MAX)) for t in totals]


def _http_post_json(
    url: str,
    payload: dict,
    *,
    headers: dict[str, str] | None = None,
    timeout_s: float = 10.0,
) -> dict:
    raw = json.dumps(payload).encode("utf-8")
    req_headers = {"Content-Type": "application/json"}
    if headers:
        req_headers.update(headers)
    req = urllib.request.Request(url, data=raw, headers=req_headers, method="POST")
    with urllib.request.urlopen(req, timeout=timeout_s) as resp:
        return json.loads(resp.read().decode("utf-8"))


def run_localnet_epoch(rounds: int = 5) -> dict:
    """Runs an end-to-end commit-reveal epoch with 3 miners (honest, lazy_fake, replay)."""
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
        ch = generate_challenge(fam, expect_sat=(r_idx % 2 == 1))

        # Phase 1: Commit (validator measures wall-clock latency per miner!)
        commits: list[dict] = []
        measured_ms: list[float] = []
        for m in miners:
            t0 = time.perf_counter()
            c = m.handle_commit(ch)
            dt_ms = (time.perf_counter() - t0) * 1000.0
            commits.append(c)
            measured_ms.append(dt_ms)

        # Phase 2: Reveal & single-winner settlement
        reveals = [m.handle_reveal(ch.challenge_id) for m in miners]
        subs = [
            {
                "hotkey_ss58": m.hotkey_ss58,
                "commitment_hex": commits[i]["commitment_hex"],
                "salt_hex": reveals[i].get("salt_hex", ""),
                "status": reveals[i].get("status", ""),
                "witness": reveals[i].get("witness"),
                "unsat_core_indices": reveals[i].get("unsat_core_indices"),
                "proof_digest": reveals[i].get("proof_digest", ""),
                "validator_measured_ms": measured_ms[i],
            }
            for i, m in enumerate(miners)
        ]
        scores, verdicts, vrs = settle_round_single_winner(
            ch,
            subs,
            used_commitments=used_commits,
            tie_break_seed=secrets.token_bytes(16),
        )
        for i in range(len(miners)):
            totals[i] += scores[i]
        round_logs.append({
            "round": r_idx,
            "challenge_id": ch.challenge_id,
            "expected": ch.expected_status,
            "total_assertions": ch.total_assertions,
            "validator_measured_ms": [round(x, 2) for x in measured_ms],
            "verify_ms": [round(vr.verify_ms, 2) for vr in vrs],
            "scores": scores,
            "verdicts": verdicts,
        })

    norm_w = _normalize_u16_weights(totals)
    yuma = run_yuma_epoch(
        stakes=[100_000],
        weights=[norm_w],
        bonds_prev=[[0] * len(miners)],
        total_emission=1_000_000,
        params=YumaParams(),
    )
    return {
        "transport": "in_process_localnet",
        "settlement": "single_winner_per_challenge",
        "miners": ["honest", "lazy_fake", "replay"],
        "rounds": rounds,
        "totals": [round(t, 4) for t in totals],
        "weights_u16": norm_w,
        "incentives": yuma.incentives,
        "conservation_ok": yuma.conservation_ok,
        "round_logs": round_logs,
    }


def run_localnet_http_epoch(rounds: int = 5) -> dict:
    """Boots 3 real TCP HTTP miner servers and executes full Commit-Reveal-Verify-Settle-Yuma."""
    miners = [
        ProofTensorMiner("5HonestHttpMiner000000000000000000000000000001", behavior="honest"),
        ProofTensorMiner("5LazyHttpMiner00000000000000000000000000000002", behavior="lazy_fake"),
        ProofTensorMiner("5ReplayHttpMiner000000000000000000000000000003", behavior="replay"),
    ]
    servers = [create_http_axon_server(m, host="127.0.0.1", port=0) for m in miners]
    threads = [threading.Thread(target=s.serve_forever, daemon=True) for s in servers]
    for t in threads:
        t.start()

    try:
        base_urls = [f"http://127.0.0.1:{s.server_address[1]}" for s in servers]
        used_commits: set[str] = set()
        totals = [0.0] * len(miners)
        round_logs = []

        for r_idx in range(rounds):
            fam = ALL_FAMILIES[r_idx % len(ALL_FAMILIES)]
            ch = generate_challenge(fam, expect_sat=(r_idx % 2 == 1))
            commit_req = {
                "challenge_id": ch.challenge_id,
                "family": ch.family,
                "smtlib2": ch.smtlib2,
                "variables": ch.variables,
                "bit_width": ch.bit_width,
                "timeout_ms": ch.timeout_ms,
                "total_assertions": ch.total_assertions,
            }

            commits: list[dict] = []
            measured_ms: list[float] = []
            for url in base_urls:
                t0 = time.perf_counter()
                c = _http_post_json(f"{url}/prooftensor/commit", commit_req)
                dt_ms = (time.perf_counter() - t0) * 1000.0
                commits.append(c)
                measured_ms.append(dt_ms)

            reveals = [
                _http_post_json(f"{url}/prooftensor/reveal", {"challenge_id": ch.challenge_id})
                for url in base_urls
            ]
            subs = [
                {
                    "hotkey_ss58": m.hotkey_ss58,
                    "commitment_hex": commits[i]["commitment_hex"],
                    "salt_hex": reveals[i].get("salt_hex", ""),
                    "status": reveals[i].get("status", ""),
                    "witness": reveals[i].get("witness"),
                    "unsat_core_indices": reveals[i].get("unsat_core_indices"),
                    "proof_digest": reveals[i].get("proof_digest", ""),
                    "validator_measured_ms": measured_ms[i],
                }
                for i, m in enumerate(miners)
            ]
            scores, verdicts, vrs = settle_round_single_winner(
                ch,
                subs,
                used_commitments=used_commits,
                tie_break_seed=secrets.token_bytes(16),
            )
            for i in range(len(miners)):
                totals[i] += scores[i]
            round_logs.append({
                "round": r_idx,
                "challenge_id": ch.challenge_id,
                "expected": ch.expected_status,
                "total_assertions": ch.total_assertions,
                "validator_measured_rtt_ms": [round(x, 2) for x in measured_ms],
                "verify_ms": [round(vr.verify_ms, 2) for vr in vrs],
                "scores": scores,
                "verdicts": verdicts,
            })

        norm_w = _normalize_u16_weights(totals)
        yuma = run_yuma_epoch(
            stakes=[100_000],
            weights=[norm_w],
            bonds_prev=[[0] * len(miners)],
            total_emission=1_000_000,
            params=YumaParams(),
        )
        return {
            "transport": "live_tcp_http_axon",
            "settlement": "single_winner_per_challenge",
            "endpoints": base_urls,
            "miners": ["honest", "lazy_fake", "replay"],
            "rounds": rounds,
            "totals": [round(t, 4) for t in totals],
            "weights_u16": norm_w,
            "incentives": yuma.incentives,
            "conservation_ok": yuma.conservation_ok,
            "round_logs": round_logs,
        }
    finally:
        for s in servers:
            s.shutdown()
            s.server_close()


def run_testnet_validator_v11(
    *,
    netuid: int,
    wallet_name: str,
    wallet_hotkey: str,
    network: str,
    rounds: int,
    max_epochs: int = 0,
) -> None:
    """Full Bittensor SDK v11 validator loop: http_auth signed commit/reveal + SetWeights intent."""
    import bittensor as bt  # type: ignore

    wallet = bt.Wallet(name=wallet_name, hotkey=wallet_hotkey)
    sub = bt.Subtensor(network=network)
    my_hotkey = wallet.hotkey.ss58_address
    used_commits: set[str] = set()
    epoch = 0

    print(f"[ProofTensor v11 Validator] netuid={netuid} network={network} hotkey={my_hotkey}")

    while True:
        epoch += 1
        metagraph = sub.subnets.metagraph(netuid)
        active_neurons: list[Any] = [
            n for n in metagraph.neurons
            if getattr(n, "axon", None) and n.hotkey != my_hotkey
        ]
        if not active_neurons:
            print(f"[epoch={epoch}] No active serving miners found; waiting 12s...")
            if max_epochs > 0 and epoch >= max_epochs:
                break
            time.sleep(12)
            continue

        totals = [0.0] * len(active_neurons)
        for r_idx in range(rounds):
            fam = ALL_FAMILIES[(epoch * rounds + r_idx) % len(ALL_FAMILIES)]
            ch = generate_challenge(fam)  # CSPRNG entropy; never uses public block number!
            commit_body = {
                "challenge_id": ch.challenge_id,
                "family": ch.family,
                "smtlib2": ch.smtlib2,
                "variables": ch.variables,
                "bit_width": ch.bit_width,
                "timeout_ms": ch.timeout_ms,
                "total_assertions": ch.total_assertions,
            }
            commit_bytes = json.dumps(commit_body).encode("utf-8")

            commits: list[dict] = []
            measured_ms: list[float] = []
            for n in active_neurons:
                url = f"http://{n.axon}/prooftensor/commit"
                auth_headers = bt.http_auth.sign(
                    wallet,
                    method="POST",
                    path="/prooftensor/commit",
                    body=commit_bytes,
                    receiver_ss58=n.hotkey,
                )
                t0 = time.perf_counter()
                try:
                    c = _http_post_json(
                        url,
                        commit_body,
                        headers=auth_headers,
                        timeout_s=max(3.0, ch.timeout_ms / 1000.0 + 1.5),
                    )
                except Exception:
                    c = {"commitment_hex": ""}
                dt_ms = (time.perf_counter() - t0) * 1000.0
                commits.append(c)
                measured_ms.append(dt_ms)

            reveal_body = {"challenge_id": ch.challenge_id}
            reveal_bytes = json.dumps(reveal_body).encode("utf-8")
            subs: list[dict[str, Any]] = []
            for i, n in enumerate(active_neurons):
                url = f"http://{n.axon}/prooftensor/reveal"
                auth_headers = bt.http_auth.sign(
                    wallet,
                    method="POST",
                    path="/prooftensor/reveal",
                    body=reveal_bytes,
                    receiver_ss58=n.hotkey,
                )
                try:
                    rev = _http_post_json(url, reveal_body, headers=auth_headers, timeout_s=5.0)
                except Exception:
                    rev = {}
                subs.append({
                    "hotkey_ss58": n.hotkey,
                    "commitment_hex": commits[i].get("commitment_hex", ""),
                    "salt_hex": rev.get("salt_hex", ""),
                    "status": rev.get("status", ""),
                    "witness": rev.get("witness"),
                    "unsat_core_indices": rev.get("unsat_core_indices"),
                    "proof_digest": rev.get("proof_digest", ""),
                    "validator_measured_ms": measured_ms[i],
                })

            scores, _, _ = settle_round_single_winner(
                ch,
                subs,
                used_commitments=used_commits,
                tie_break_seed=secrets.token_bytes(16),
            )
            for i in range(len(active_neurons)):
                totals[i] += scores[i]

        s_sum = sum(totals)
        if s_sum > 0:
            active_uids = [int(n.uid) for n in active_neurons]
            norm_floats = [t / s_sum for t in totals]
            intent = bt.SetWeights(netuid=netuid, uids=active_uids, weights=norm_floats)
            res = sub.execute(intent, wallet)
            print(f"[epoch={epoch}] SetWeights uids={active_uids} ok={res.success}")

        if max_epochs > 0 and epoch >= max_epochs:
            break
        time.sleep(12)


def main() -> None:
    parser = argparse.ArgumentParser(description="ProofTensor Bittensor v11 Validator")
    parser.add_argument(
        "--mode",
        choices=["localnet", "localnet-http", "testnet"],
        default="localnet",
    )
    parser.add_argument("--netuid", type=int, default=0)
    parser.add_argument("--wallet.name", dest="wallet_name", default="prooftensor_test")
    parser.add_argument("--wallet.hotkey", dest="wallet_hotkey", default="validator")
    parser.add_argument("--subtensor.network", dest="network", default="test")
    parser.add_argument("--rounds", type=int, default=5)
    parser.add_argument("--max-epochs", type=int, default=0)
    args = parser.parse_args()

    if args.mode == "localnet":
        res = run_localnet_epoch(rounds=args.rounds)
        out = ROOT / "artifacts" / "localnet_epoch.json"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(res, indent=2), encoding="utf-8")
        print("=== PROOFTENSOR LOCALNET EPOCH RESULT ===")
        print(f"  settlement : {res['settlement']}")
        print(f"  miners     : {res['miners']}")
        print(f"  totals     : {res['totals']}")
        print(f"  weights_u16: {res['weights_u16']}")
        print(f"  incentives : {res['incentives']}")
        print(f"  conserved  : {res['conservation_ok']}")
        print(f"Saved: {out}")
        return

    if args.mode == "localnet-http":
        res = run_localnet_http_epoch(rounds=args.rounds)
        out = ROOT / "artifacts" / "localnet_http_epoch.json"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(res, indent=2), encoding="utf-8")
        print("=== PROOFTENSOR LIVE TCP HTTP EPOCH RESULT ===")
        print(f"  settlement : {res['settlement']}")
        print(f"  miners     : {res['miners']}")
        print(f"  totals     : {res['totals']}")
        print(f"  weights_u16: {res['weights_u16']}")
        print(f"  incentives : {res['incentives']}")
        print(f"  conserved  : {res['conservation_ok']}")
        print(f"Saved: {out}")
        return

    if args.netuid <= 0:
        raise SystemExit("ERROR: --netuid > 0 is required for --mode testnet.")
    run_testnet_validator_v11(
        netuid=args.netuid,
        wallet_name=args.wallet_name,
        wallet_hotkey=args.wallet_hotkey,
        network=args.network,
        rounds=args.rounds,
        max_epochs=args.max_epochs,
    )


if __name__ == "__main__":
    main()
