# Copyright 2026 Antigravity Clean-Room Contributors
# Licensed under the Apache License, Version 2.0
#
# ProofTensor Developer Toolkit CLI (Track 2 — Tools and Infrastructure).
# Subcommands:
#   prooftensor rpc [--network both|mainnet|testnet] [--json]
#   prooftensor verify <smt2_path> [--timeout-ms 2500] [--json]
#   prooftensor audit-yuma [--stake-frac 0.25] [--epochs 60] [--json]
#   prooftensor prove [--json]
#   prooftensor redteam [--rounds 5] [--per-family 4] [--json]
#   prooftensor e2e [--rounds 5] [--json]

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Sequence

from neurons.validator import run_localnet_http_epoch
from prooftensor.protocol import compute_commitment, load_external_smtlib2_challenge
from prooftensor.redteam_bench import (
    run_invalid_miner_real_verifier,
    run_same_env_timing_benchmark,
    run_weight_copy_lag_comparison,
)
from prooftensor.subtensor_rpc import fetch_live_network_snapshot
from prooftensor.verifier import solve_challenge_honest, verify_submission
from prooftensor.z3_incentive_proofs import run_all_proofs


def _emit(payload: dict[str, Any], as_json: bool, title: str) -> None:
    if as_json:
        print(json.dumps(payload, indent=2))
        return
    print(f"=== {title} ===")
    for k, v in payload.items():
        if isinstance(v, (dict, list)):
            print(f"  {k}: {json.dumps(v)}")
        else:
            print(f"  {k}: {v}")


def _cmd_rpc(args: argparse.Namespace) -> int:
    nets = ["mainnet", "testnet"] if args.network == "both" else [args.network]
    out: dict[str, Any] = {}
    for net in nets:
        out[net] = fetch_live_network_snapshot(net)
    _emit(out, args.json, "PROOFTENSOR SUBTENSOR RPC SNAPSHOT")
    return 0


def _cmd_verify(args: argparse.Namespace) -> int:
    smt_path = Path(args.smt2_path)
    if not smt_path.exists():
        print(f"ERROR: SMT-LIB2 file not found: {smt_path}", file=sys.stderr)
        return 2
    ch = load_external_smtlib2_challenge(smt_path, timeout_ms=args.timeout_ms)
    sol = solve_challenge_honest(ch)
    if sol.status not in ("SAT", "UNSAT"):
        _emit(
            {
                "file": str(smt_path),
                "challenge_id": ch.challenge_id,
                "status": sol.status,
                "valid": False,
                "reason": "SOLVER_UNKNOWN",
                "solve_ms": round(sol.solve_ms, 2),
            },
            args.json,
            "PROOFTENSOR SMT-LIB2 VERIFY",
        )
        return 1
    core = sol.unsat_core_indices if sol.status == "UNSAT" else None
    salt = "ab" * 16
    hk = "5CliVerifier000000000000000000000000000000000001"
    com = compute_commitment(hk, ch.challenge_id, salt, sol.status, sol.witness, sol.proof_digest, core)
    vr = verify_submission(
        challenge=ch,
        hotkey_ss58=hk,
        commitment_hex=com,
        salt_hex=salt,
        status=sol.status,
        witness=sol.witness,
        unsat_core_indices=core,
        proof_digest=sol.proof_digest,
        validator_measured_ms=sol.solve_ms,
    )
    payload: dict[str, Any] = {
        "file": str(smt_path),
        "challenge_id": ch.challenge_id,
        "status": sol.status,
        "valid": vr.valid,
        "reason": vr.reason,
        "core_size": vr.core_size,
        "total_assertions": ch.total_assertions,
        "solve_ms": round(sol.solve_ms, 2),
        "verify_ms": round(vr.verify_ms, 2),
    }
    if sol.status == "SAT":
        payload["witness"] = sol.witness
    else:
        payload["minimal_unsat_core_indices"] = sol.unsat_core_indices
    _emit(payload, args.json, "PROOFTENSOR SMT-LIB2 VERIFY")
    return 0 if vr.valid else 1


def _cmd_audit_yuma(args: argparse.Namespace) -> int:
    res = run_weight_copy_lag_comparison(epochs=args.epochs, attacker_stake_frac=args.stake_frac)
    _emit(res, args.json, "PROOFTENSOR EQUAL-KAPPA YUMA v2 AUDIT")
    return 0


def _cmd_prove(args: argparse.Namespace) -> int:
    certs = run_all_proofs()
    proved_n = sum(1 for c in certs if c.proved)
    payload = {
        "total": len(certs),
        "proved": proved_n,
        "all_unsat": proved_n == len(certs),
        "theorems": [
            {"id": c.id, "result": c.result, "proved": c.proved, "time_ms": c.time_ms, "title": c.title}
            for c in certs
        ],
    }
    _emit(payload, args.json, "PROOFTENSOR Z3 CODE-FAITHFUL PROOFS")
    return 0 if payload["all_unsat"] else 1


def _cmd_redteam(args: argparse.Namespace) -> int:
    payload = {
        "invalid_miners": run_invalid_miner_real_verifier(rounds=args.rounds),
        "weight_copy_equal_kappa": run_weight_copy_lag_comparison(epochs=30, attacker_stake_frac=0.25),
        "timing_unsat": run_same_env_timing_benchmark(per_family=args.per_family),
    }
    _emit(payload, args.json, "PROOFTENSOR REAL-VERIFIER RED-TEAM")
    return 0


def _cmd_e2e(args: argparse.Namespace) -> int:
    res = run_localnet_http_epoch(rounds=args.rounds)
    _emit(res, args.json, "PROOFTENSOR LIVE TCP HTTP E2E")
    return 0 if res["conservation_ok"] and res["weights_u16"][0] == 65535 else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="prooftensor",
        description="ProofTensor — Bittensor v11 formal-verification & incentive-auditing DevKit.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_rpc = sub.add_parser("rpc", help="Read live Mainnet/Testnet Subtensor storage via pure Python RPC.")
    p_rpc.add_argument("--network", choices=["both", "mainnet", "testnet"], default="both")
    p_rpc.add_argument("--json", action="store_true")
    p_rpc.set_defaults(func=_cmd_rpc)

    p_ver = sub.add_parser("verify", help="Verify an external SMT-LIB2 file (SAT witness or minimal UNSAT core).")
    p_ver.add_argument("smt2_path", help="Path to .smt2 benchmark or contract invariant file.")
    p_ver.add_argument("--timeout-ms", type=int, default=2500)
    p_ver.add_argument("--json", action="store_true")
    p_ver.set_defaults(func=_cmd_verify)

    p_yuma = sub.add_parser("audit-yuma", help="Run equal-kappa Yuma v2 + Liquid Alpha weight-copy audit.")
    p_yuma.add_argument("--stake-frac", type=float, default=0.25)
    p_yuma.add_argument("--epochs", type=int, default=60)
    p_yuma.add_argument("--json", action="store_true")
    p_yuma.set_defaults(func=_cmd_audit_yuma)

    p_prove = sub.add_parser("prove", help="Run the 4 code-faithful bounded-model Z3 SMT theorems.")
    p_prove.add_argument("--json", action="store_true")
    p_prove.set_defaults(func=_cmd_prove)

    p_rt = sub.add_parser("redteam", help="Run real-verifier invalid-miner, lag, and timing harness.")
    p_rt.add_argument("--rounds", type=int, default=5)
    p_rt.add_argument("--per-family", type=int, default=4)
    p_rt.add_argument("--json", action="store_true")
    p_rt.set_defaults(func=_cmd_redteam)

    p_e2e = sub.add_parser("e2e", help="Run live TCP HTTP commit-reveal E2E across 3 local miner servers.")
    p_e2e.add_argument("--rounds", type=int, default=5)
    p_e2e.add_argument("--json", action="store_true")
    p_e2e.set_defaults(func=_cmd_e2e)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    code = int(args.func(args))
    if argv is None and code != 0:
        raise SystemExit(code)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
