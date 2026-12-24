# Copyright 2026 Antigravity Clean-Room Contributors
# Licensed under the Apache License, Version 2.0
#
# ProofTensor Validator:
# - --mode localnet      : zero-cost in-process commit-reveal epoch
# - --mode localnet-http : real TCP HTTP socket E2E across 3 live miner Axon servers
#                          (with optional --testnet-submit-via-node bridge for setWeights)
# - --mode testnet       : full Bittensor Dendrite commit -> reveal -> independent verify ->
#                          U16F16 Yuma v2 audit -> subtensor.set_weights() on-chain loop
#
# SECURITY INVARIANT: Latency is ALWAYS measured by the validator's own wall-clock around
# the commit RPC round-trip (`validator_measured_ms`). Miner-reported solve times are NEVER read.

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from neurons.miner import ProofTensorMiner, create_http_axon_server
from prooftensor.protocol import (
    ALL_FAMILIES,
    ProofChallengeSynapse,
    deserialize_result_dict,
    generate_challenge,
)
from prooftensor.verifier import verify_submission
from prooftensor.yuma_engine import U16_MAX, YumaParams, run_yuma_epoch


def _normalize_u16_weights(totals: list[float]) -> list[int]:
    s_sum = sum(totals)
    if s_sum <= 0.0:
        return [0] * len(totals)
    return [int(round(t / s_sum * U16_MAX)) for t in totals]


def run_localnet_epoch(nonce_base: int = 1000, rounds: int = 5) -> dict:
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
        ch = generate_challenge(fam, nonce=nonce_base + r_idx, expect_sat=(r_idx % 2 == 1))

        # Phase 1: Commit (validator measures wall-clock latency per miner!)
        commits: list[dict] = []
        measured_ms: list[float] = []
        for m in miners:
            t0 = time.perf_counter()
            c = m.handle_commit(ch)
            dt_ms = (time.perf_counter() - t0) * 1000.0
            commits.append(c)
            measured_ms.append(dt_ms)

        # Phase 2: Reveal & Independent Deterministic Verification
        reveals = [m.handle_reveal(ch.challenge_id) for m in miners]
        scores = []
        verdicts = []
        core_ratios = []
        for idx, m in enumerate(miners):
            vr = verify_submission(
                challenge=ch,
                hotkey_ss58=m.hotkey_ss58,
                commitment_hex=commits[idx]["commitment_hex"],
                salt_hex=reveals[idx].get("salt_hex", ""),
                status=reveals[idx].get("status", ""),
                witness=reveals[idx].get("witness"),
                unsat_core_indices=reveals[idx].get("unsat_core_indices"),
                proof_sexpr=reveals[idx].get("proof_sexpr", ""),
                proof_digest=reveals[idx].get("proof_digest", ""),
                validator_measured_ms=measured_ms[idx],
                used_commitments=used_commits,
            )
            totals[idx] += vr.score
            scores.append(round(vr.score, 4))
            verdicts.append(vr.reason)
            core_ratios.append(f"{vr.core_size}/{vr.total_assertions}" if vr.core_size else "-")
        round_logs.append({
            "round": r_idx,
            "family": fam,
            "challenge_id": ch.challenge_id,
            "expected": ch.expected_status,
            "total_assertions": ch.total_assertions,
            "validator_measured_ms": [round(x, 2) for x in measured_ms],
            "scores": scores,
            "verdicts": verdicts,
            "core_ratios": core_ratios,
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
        "miners": ["honest", "lazy_fake", "replay"],
        "rounds": rounds,
        "totals": [round(t, 4) for t in totals],
        "weights_u16": norm_w,
        "incentives": yuma.incentives,
        "conservation_ok": yuma.conservation_ok,
        "round_logs": round_logs,
    }


def _http_post_json(url: str, payload: dict, timeout_s: float = 10.0) -> dict:
    raw = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=raw,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout_s) as resp:
        return json.loads(resp.read().decode("utf-8"))


def run_localnet_http_epoch(nonce_base: int = 2000, rounds: int = 5) -> dict:
    """Boots 3 real TCP HTTP Axon servers and executes full network Commit-Reveal-Verify-Yuma."""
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
        unsat_commit_ms: list[float] = []
        unsat_verify_ms: list[float] = []

        for r_idx in range(rounds):
            fam = ALL_FAMILIES[r_idx % len(ALL_FAMILIES)]
            ch = generate_challenge(fam, nonce=nonce_base + r_idx, expect_sat=(r_idx % 2 == 1))
            commit_req = {
                "challenge_id": ch.challenge_id,
                "family": ch.family,
                "nonce": ch.nonce,
                "smtlib2": ch.smtlib2,
                "variables": ch.variables,
                "bit_width": ch.bit_width,
                "timeout_ms": ch.timeout_ms,
                "total_assertions": ch.total_assertions,
            }

            # Phase 1: Live TCP HTTP Commit with validator-side wall-clock RTT measurement
            commits: list[dict] = []
            measured_ms: list[float] = []
            for url in base_urls:
                t0 = time.perf_counter()
                c = _http_post_json(f"{url}/prooftensor/commit", commit_req)
                dt_ms = (time.perf_counter() - t0) * 1000.0
                commits.append(c)
                measured_ms.append(dt_ms)

            # Phase 2: Live TCP HTTP Reveal & Independent Deterministic Verification
            reveals = [
                _http_post_json(f"{url}/prooftensor/reveal", {"challenge_id": ch.challenge_id})
                for url in base_urls
            ]
            scores = []
            verdicts = []
            verify_times = []
            for idx, m in enumerate(miners):
                vr = verify_submission(
                    challenge=ch,
                    hotkey_ss58=m.hotkey_ss58,
                    commitment_hex=commits[idx]["commitment_hex"],
                    salt_hex=reveals[idx].get("salt_hex", ""),
                    status=reveals[idx].get("status", ""),
                    witness=reveals[idx].get("witness"),
                    unsat_core_indices=reveals[idx].get("unsat_core_indices"),
                    proof_sexpr=reveals[idx].get("proof_sexpr", ""),
                    proof_digest=reveals[idx].get("proof_digest", ""),
                    validator_measured_ms=measured_ms[idx],
                    used_commitments=used_commits,
                )
                totals[idx] += vr.score
                scores.append(round(vr.score, 4))
                verdicts.append(vr.reason)
                verify_times.append(round(vr.verify_ms, 2))
                if idx == 0 and ch.expected_status == "UNSAT" and vr.valid:
                    unsat_commit_ms.append(measured_ms[idx])
                    unsat_verify_ms.append(vr.verify_ms)

            round_logs.append({
                "round": r_idx,
                "family": fam,
                "challenge_id": ch.challenge_id,
                "expected": ch.expected_status,
                "total_assertions": ch.total_assertions,
                "validator_measured_rtt_ms": [round(x, 2) for x in measured_ms],
                "verify_ms": verify_times,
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
            "endpoints": base_urls,
            "miners": ["honest", "lazy_fake", "replay"],
            "rounds": rounds,
            "totals": [round(t, 4) for t in totals],
            "weights_u16": norm_w,
            "incentives": yuma.incentives,
            "conservation_ok": yuma.conservation_ok,
            "avg_unsat_full_solve_rtt_ms": round(
                sum(unsat_commit_ms) / max(1, len(unsat_commit_ms)), 2
            ),
            "avg_unsat_core_verify_ms": round(
                sum(unsat_verify_ms) / max(1, len(unsat_verify_ms)), 2
            ),
            "round_logs": round_logs,
        }
    finally:
        for s in servers:
            s.shutdown()
            s.server_close()


def _submit_weights_via_node(netuid: int, uids: list[int], weights_u16: list[int]) -> None:
    cmd = [
        "node",
        str(ROOT / "scripts" / "deploy_testnet_subnet.mjs"),
        "--set-weights",
        "--netuid",
        str(netuid),
        "--uids",
        ",".join(str(u) for u in uids),
        "--weights",
        ",".join(str(w) for w in weights_u16),
    ]
    subprocess.run(cmd, check=True)


def run_testnet_validator_loop(
    *,
    netuid: int,
    wallet_name: str,
    wallet_hotkey: str,
    network: str,
    rounds: int,
    max_epochs: int = 0,
) -> None:
    """Full live Bittensor Testnet Validator loop: query -> commit -> reveal -> verify -> set_weights."""
    import bittensor as bt  # type: ignore

    wallet = bt.wallet(name=wallet_name, hotkey=wallet_hotkey)
    subtensor = bt.subtensor(network=network)
    metagraph = subtensor.metagraph(netuid)
    dendrite = bt.dendrite(wallet=wallet)
    used_commits: set[str] = set()
    epoch = 0

    print(
        f"[ProofTensor Validator] Connected netuid={netuid} network={network} "
        f"hotkey={wallet.hotkey.ss58_address} n={metagraph.n.item()}"
    )

    while True:
        epoch += 1
        metagraph.sync(subtensor=subtensor)
        block = int(subtensor.get_current_block())
        active_uids = [
            uid for uid in range(int(metagraph.n.item()))
            if metagraph.axons[uid].is_serving and metagraph.hotkeys[uid] != wallet.hotkey.ss58_address
        ]
        if not active_uids:
            print(f"[epoch={epoch} block={block}] No active serving miners found; waiting 12s...")
            if max_epochs > 0 and epoch >= max_epochs:
                break
            time.sleep(12)
            continue

        totals = [0.0] * len(active_uids)
        for r_idx in range(rounds):
            fam = ALL_FAMILIES[(epoch * rounds + r_idx) % len(ALL_FAMILIES)]
            ch = generate_challenge(fam, nonce=block * 100 + r_idx)

            # Phase 1: Commit (validator measures wall-clock latency per UID!)
            commit_resps: list[dict] = []
            measured_ms: list[float] = []
            commit_syn = ProofChallengeSynapse(
                challenge_id=ch.challenge_id,
                family=ch.family,
                smtlib2=ch.smtlib2,
                phase="commit",
            )
            for uid in active_uids:
                t0 = time.perf_counter()
                resp_list = dendrite.query(
                    axons=[metagraph.axons[uid]],
                    synapse=commit_syn,
                    timeout=max(3.0, ch.timeout_ms / 1000.0 + 1.5),
                )
                dt_ms = (time.perf_counter() - t0) * 1000.0
                resp = resp_list[0] if isinstance(resp_list, list) and resp_list else resp_list
                commit_resps.append(deserialize_result_dict(resp))
                measured_ms.append(dt_ms)

            # Phase 2: Reveal (only after ALL miners have committed!)
            reveal_syn = ProofChallengeSynapse(
                challenge_id=ch.challenge_id,
                family=ch.family,
                phase="reveal",
            )
            reveal_resps = dendrite.query(
                axons=[metagraph.axons[uid] for uid in active_uids],
                synapse=reveal_syn,
                timeout=5.0,
            )

            for i, uid in enumerate(active_uids):
                rev = deserialize_result_dict(reveal_resps[i])
                vr = verify_submission(
                    challenge=ch,
                    hotkey_ss58=metagraph.hotkeys[uid],
                    commitment_hex=commit_resps[i].get("commitment_hex", ""),
                    salt_hex=rev.get("salt_hex", ""),
                    status=rev.get("status", ""),
                    witness=rev.get("witness"),
                    unsat_core_indices=rev.get("unsat_core_indices"),
                    proof_sexpr=rev.get("proof_sexpr", ""),
                    proof_digest=rev.get("proof_digest", ""),
                    validator_measured_ms=measured_ms[i],
                    used_commitments=used_commits,
                )
                totals[i] += vr.score

        weights_u16 = _normalize_u16_weights(totals)
        yuma_audit = run_yuma_epoch(
            stakes=[100_000],
            weights=[weights_u16],
            bonds_prev=[[0] * len(active_uids)],
            total_emission=1_000_000,
            params=YumaParams(),
        )
        print(
            f"[epoch={epoch} block={block}] uids={active_uids} weights_u16={weights_u16} "
            f"conserved={yuma_audit.conservation_ok}"
        )
        if sum(weights_u16) > 0:
            ok, msg = subtensor.set_weights(
                wallet=wallet,
                netuid=netuid,
                uids=active_uids,
                weights=weights_u16,
                wait_for_inclusion=True,
                wait_for_finalization=False,
            )
            print(f"[set_weights] ok={ok} msg={msg}")

        if max_epochs > 0 and epoch >= max_epochs:
            break
        time.sleep(12)


def main() -> None:
    parser = argparse.ArgumentParser(description="ProofTensor Bittensor Validator")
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
    parser.add_argument("--testnet-submit-via-node", action="store_true")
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

    if args.mode == "localnet-http":
        res = run_localnet_http_epoch(rounds=args.rounds)
        out = ROOT / "artifacts" / "localnet_http_epoch.json"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(res, indent=2), encoding="utf-8")
        print("=== PROOFTENSOR LIVE TCP HTTP EPOCH RESULT ===")
        print(f"  miners     : {res['miners']}")
        print(f"  totals     : {res['totals']}")
        print(f"  weights_u16: {res['weights_u16']}")
        print(f"  incentives : {res['incentives']}")
        print(f"  conserved  : {res['conservation_ok']}")
        print(f"  unsat rtt  : {res['avg_unsat_full_solve_rtt_ms']}ms vs core_verify {res['avg_unsat_core_verify_ms']}ms")
        print(f"Saved: {out}")
        if args.testnet_submit_via_node:
            if args.netuid <= 0:
                raise SystemExit("ERROR: --netuid > 0 is required with --testnet-submit-via-node.")
            _submit_weights_via_node(args.netuid, list(range(len(res["weights_u16"]))), res["weights_u16"])
        return

    if args.netuid <= 0:
        raise SystemExit("ERROR: --netuid > 0 is required for --mode testnet.")
    run_testnet_validator_loop(
        netuid=args.netuid,
        wallet_name=args.wallet_name,
        wallet_hotkey=args.wallet_hotkey,
        network=args.network,
        rounds=args.rounds,
        max_epochs=args.max_epochs,
    )


if __name__ == "__main__":
    main()
