# Copyright 2026 Antigravity Clean-Room Contributors
# Licensed under the Apache License, Version 2.0
#
# ProofTensor Miner:
# - --mode localnet : standalone loopback demonstration
# - --mode http     : live TCP HTTP Axon server (/prooftensor/commit, /prooftensor/reveal)
# - --mode testnet  : live Bittensor Axon attached with forward/blacklist/priority handlers
#                     and registered via subtensor.serve_axon(netuid=..., axon=axon)

from __future__ import annotations

import argparse
import hashlib
import json
import secrets
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Literal

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from prooftensor.protocol import (
    ChallengeBundle,
    ProofChallengeSynapse,
    compute_commitment,
    generate_challenge,
)
from prooftensor.verifier import solve_challenge_honest

MinerBehavior = Literal["honest", "lazy_fake", "replay", "spoof_latency", "bloated_core"]


class ProofTensorMiner:
    """Runnable ProofTensor miner supporting honest Z3 solving and adversarial test behaviors."""

    def __init__(self, hotkey_ss58: str, behavior: MinerBehavior = "honest") -> None:
        self.hotkey_ss58 = hotkey_ss58
        self.behavior = behavior
        self._pending: dict[
            str, tuple[str, str, dict[str, int], list[int], str, str, float]
        ] = {}
        self._last_revealed: tuple[str, dict[str, int], list[int], str, str, str] | None = None

    def handle_commit(self, challenge: ChallengeBundle) -> dict:
        salt = secrets.token_hex(16)
        if self.behavior in ("honest", "spoof_latency"):
            sol = solve_challenge_honest(challenge)
            status = sol.status
            witness = sol.witness
            core_indices = sol.unsat_core_indices
            proof_sexpr = sol.proof_sexpr
            pdig = sol.proof_digest
            dt = -9999.0 if self.behavior == "spoof_latency" else sol.solve_ms
        elif self.behavior == "lazy_fake":
            # Attempts old challenge-text SHA-256 forgery with zero Z3 work
            status = "UNSAT"
            witness = {}
            core_indices = []
            proof_sexpr = ""
            pdig = hashlib.sha256(
                f"PROOFTENSOR_UNSAT_CERT_V1:{challenge.challenge_id}:{challenge.smtlib2}".encode("utf-8")
            ).hexdigest()
            dt = 0.0
        elif self.behavior == "bloated_core":
            # Dumps ALL assertion indices including decoys without isolating minimal core
            n_asserts = max(1, challenge.total_assertions)
            status = "UNSAT"
            witness = {}
            core_indices = list(range(n_asserts))
            proof_sexpr = "(asserted false)"
            pdig = hashlib.sha256(b"bloated").hexdigest()
            dt = 0.1
        elif self.behavior == "replay":
            if self._last_revealed is not None:
                status, witness, core_indices, proof_sexpr, pdig, _ = self._last_revealed
                dt = 0.0
            else:
                status = "SAT"
                witness = {"x0": 1, "y0": 1, "dx": 1, "dy": 1}
                core_indices = []
                proof_sexpr = ""
                pdig = ""
                dt = 0.0
        else:
            raise ValueError(f"Unknown miner behavior: {self.behavior}")

        commit = compute_commitment(
            self.hotkey_ss58,
            challenge.challenge_id,
            salt,
            status,
            witness,
            pdig,
            core_indices if status == "UNSAT" else None,
        )
        self._pending[challenge.challenge_id] = (
            salt,
            status,
            witness,
            core_indices,
            proof_sexpr,
            pdig,
            dt,
        )
        return {
            "hotkey": self.hotkey_ss58,
            "challenge_id": challenge.challenge_id,
            "phase": "commit",
            "commitment_hex": commit,
        }

    def handle_reveal(self, challenge_id: str) -> dict:
        if challenge_id not in self._pending:
            return {
                "hotkey": self.hotkey_ss58,
                "challenge_id": challenge_id,
                "phase": "reveal",
                "status": "MISSING",
            }
        salt, status, witness, core_indices, proof_sexpr, pdig, dt = self._pending.pop(challenge_id)
        self._last_revealed = (status, witness, core_indices, proof_sexpr, pdig, salt)
        resp: dict = {
            "hotkey": self.hotkey_ss58,
            "challenge_id": challenge_id,
            "phase": "reveal",
            "salt_hex": salt,
            "status": status,
            "witness": witness,
            "unsat_core_indices": core_indices,
            "proof_sexpr": proof_sexpr,
            "proof_digest": pdig,
        }
        if self.behavior == "spoof_latency":
            # Maliciously injects bogus self-reported solve_ms (must be ignored by validator)
            resp["solve_ms"] = dt
        return resp

    def handle_synapse(self, synapse: ProofChallengeSynapse) -> ProofChallengeSynapse:
        """Bittensor Axon forward_fn handler for both Phase 1 (commit) and Phase 2 (reveal)."""
        phase = (getattr(synapse, "phase", "commit") or "commit").lower()
        if phase == "commit":
            ch = ChallengeBundle(
                challenge_id=synapse.challenge_id,
                family=synapse.family or "amm_drain",  # type: ignore[arg-type]
                nonce=0,
                smtlib2=synapse.smtlib2,
                variables=_infer_variables_from_smt(synapse.smtlib2),
                bit_width=64,
                timeout_ms=2000,
                total_assertions=synapse.smtlib2.count("(assert "),
            )
            res = self.handle_commit(ch)
            synapse.commitment_hex = res["commitment_hex"]
            return synapse
        if phase == "reveal":
            res = self.handle_reveal(synapse.challenge_id)
            synapse.salt_hex = res.get("salt_hex", "")
            synapse.status = res.get("status", "MISSING")
            synapse.witness = res.get("witness", {}) or {}
            synapse.unsat_core_indices = res.get("unsat_core_indices", []) or []
            synapse.proof_sexpr = res.get("proof_sexpr", "") or ""
            synapse.proof_digest = res.get("proof_digest", "") or ""
            return synapse
        synapse.status = "UNKNOWN_PHASE"
        return synapse


def _infer_variables_from_smt(smtlib2: str) -> list[str]:
    """Extracts non-decoy declared Int variable names from raw SMT-LIB2 wire payloads."""
    vars_found: list[str] = []
    for line in smtlib2.splitlines():
        s = line.strip()
        if s.startswith("(declare-const ") and s.endswith(" Int)"):
            name = s[len("(declare-const ") : -len(" Int)")].strip()
            if name and not name.startswith("aux_"):
                vars_found.append(name)
    return vars_found


def create_http_axon_server(
    miner: ProofTensorMiner,
    host: str = "127.0.0.1",
    port: int = 0,
) -> ThreadingHTTPServer:
    """Creates a live TCP HTTP Axon server exposing /prooftensor/commit and /prooftensor/reveal."""

    class _Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:  # noqa: A002
            return

        def _send_json(self, code: int, payload: dict) -> None:
            raw = json.dumps(payload).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_POST(self) -> None:  # noqa: N802
            length = int(self.headers.get("Content-Length", "0"))
            body = self.rfile.read(length).decode("utf-8") if length > 0 else "{}"
            data = json.loads(body)
            if self.path == "/prooftensor/commit":
                ch = ChallengeBundle(
                    challenge_id=data["challenge_id"],
                    family=data["family"],
                    nonce=int(data.get("nonce", 0)),
                    smtlib2=data["smtlib2"],
                    variables=list(data["variables"]),
                    bit_width=int(data.get("bit_width", 64)),
                    timeout_ms=int(data.get("timeout_ms", 2000)),
                    total_assertions=int(data.get("total_assertions", 0)),
                )
                self._send_json(200, miner.handle_commit(ch))
            elif self.path == "/prooftensor/reveal":
                self._send_json(200, miner.handle_reveal(str(data["challenge_id"])))
            else:
                self._send_json(404, {"error": "not_found"})

    return ThreadingHTTPServer((host, port), _Handler)


def main() -> None:
    parser = argparse.ArgumentParser(description="ProofTensor Bittensor Miner")
    parser.add_argument("--mode", choices=["localnet", "http", "testnet"], default="localnet")
    parser.add_argument("--netuid", type=int, default=0)
    parser.add_argument("--wallet.name", dest="wallet_name", default="prooftensor_test")
    parser.add_argument("--wallet.hotkey", dest="wallet_hotkey", default="miner")
    parser.add_argument("--subtensor.network", dest="network", default="test")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8091)
    parser.add_argument(
        "--behavior",
        choices=["honest", "lazy_fake", "replay", "spoof_latency", "bloated_core"],
        default="honest",
    )
    args = parser.parse_args()

    if args.mode == "localnet":
        m = ProofTensorMiner("5HonestLocalMinerDemoKey000000000000000000000001", behavior=args.behavior)
        ch = generate_challenge("amm_drain", nonce=42, expect_sat=False)
        c = m.handle_commit(ch)
        r = m.handle_reveal(ch.challenge_id)
        print({
            "commit": c["commitment_hex"][:16] + "...",
            "status": r["status"],
            "core_len": len(r.get("unsat_core_indices", [])),
            "total_assertions": ch.total_assertions,
        })
        return

    if args.mode == "http":
        m = ProofTensorMiner(f"5HttpMiner{args.port:04d}00000000000000000000000000000001", behavior=args.behavior)
        srv = create_http_axon_server(m, host=args.host, port=args.port)
        actual_port = srv.server_address[1]
        print(f"[ProofTensor HTTP Miner] Listening on http://{args.host}:{actual_port} behavior={args.behavior}")
        try:
            srv.serve_forever()
        except KeyboardInterrupt:
            srv.shutdown()
            srv.server_close()
        return

    import bittensor as bt  # type: ignore

    if args.netuid <= 0:
        raise SystemExit("ERROR: --netuid > 0 is required for --mode testnet.")
    wallet = bt.wallet(name=args.wallet_name, hotkey=args.wallet_hotkey)
    subtensor = bt.subtensor(network=args.network)
    metagraph = subtensor.metagraph(args.netuid)
    miner = ProofTensorMiner(wallet.hotkey.ss58_address, behavior=args.behavior)

    def blacklist_fn(synapse: ProofChallengeSynapse) -> tuple[bool, str]:
        caller = getattr(getattr(synapse, "dendrite", None), "hotkey", None)
        if not caller or caller not in metagraph.hotkeys:
            return True, "UNREGISTERED_HOTKEY"
        return False, "OK"

    def priority_fn(synapse: ProofChallengeSynapse) -> float:
        caller = getattr(getattr(synapse, "dendrite", None), "hotkey", None)
        if caller and caller in metagraph.hotkeys:
            uid = metagraph.hotkeys.index(caller)
            return float(metagraph.S[uid])
        return 0.0

    axon = bt.axon(wallet=wallet, port=args.port)
    axon.attach(
        forward_fn=miner.handle_synapse,
        blacklist_fn=blacklist_fn,
        priority_fn=priority_fn,
    )
    subtensor.serve_axon(netuid=args.netuid, axon=axon)
    axon.start()
    print(
        f"[ProofTensor Miner] Serving testnet netuid={args.netuid} "
        f"hotkey={wallet.hotkey.ss58_address} port={args.port}"
    )
    try:
        while True:
            time.sleep(12)
            metagraph.sync(subtensor=subtensor)
    except KeyboardInterrupt:
        axon.stop()


if __name__ == "__main__":
    main()
