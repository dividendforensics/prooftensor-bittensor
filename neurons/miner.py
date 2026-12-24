# Copyright 2026 Antigravity Clean-Room Contributors
# Licensed under the Apache License, Version 2.0
#
# ProofTensor Miner (Bittensor SDK v11 compatible):
# - --mode localnet : standalone loopback demonstration
# - --mode http     : live TCP HTTP server (/prooftensor/commit, /prooftensor/reveal)
# - --mode testnet  : Bittensor v11 ServeAxon intent + HTTP server authenticated via bt.http_auth.verify
#                     (no removed v10 bt.axon / bt.Synapse / bt.wallet / bt.subtensor APIs)

from __future__ import annotations

import argparse
import hashlib
import json
import secrets
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable, Literal

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from prooftensor.protocol import (
    ChallengeBundle,
    ProofChallengeMessage,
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
            str, tuple[str, str, dict[str, int], list[int], str, float]
        ] = {}
        self._last_revealed: tuple[str, dict[str, int], list[int], str, str] | None = None

    def handle_commit(self, challenge: ChallengeBundle) -> dict:
        salt = secrets.token_hex(16)
        if self.behavior in ("honest", "spoof_latency"):
            sol = solve_challenge_honest(challenge)
            status = sol.status
            witness = sol.witness
            core_indices = sol.unsat_core_indices
            pdig = sol.proof_digest
            dt = -9999.0 if self.behavior == "spoof_latency" else sol.solve_ms
        elif self.behavior == "lazy_fake":
            # Attempts old V1 challenge-text SHA-256 forgery with zero Z3 work
            status = "UNSAT"
            witness = {}
            core_indices = []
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
            pdig = hashlib.sha256(b"bloated").hexdigest()
            dt = 0.1
        elif self.behavior == "replay":
            if self._last_revealed is not None:
                status, witness, core_indices, pdig, _ = self._last_revealed
                dt = 0.0
            else:
                status = "SAT"
                witness = {"v0": 1, "v1": 1}
                core_indices = []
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
        salt, status, witness, core_indices, pdig, dt = self._pending.pop(challenge_id)
        self._last_revealed = (status, witness, core_indices, pdig, salt)
        resp: dict[str, Any] = {
            "hotkey": self.hotkey_ss58,
            "challenge_id": challenge_id,
            "phase": "reveal",
            "salt_hex": salt,
            "status": status,
            "witness": witness,
            "unsat_core_indices": core_indices,
            "proof_digest": pdig,
        }
        if self.behavior == "spoof_latency":
            # Maliciously injects bogus self-reported solve_ms (must be ignored by validator)
            resp["solve_ms"] = dt
        return resp

    def handle_message(self, msg: ProofChallengeMessage) -> ProofChallengeMessage:
        """SDK-agnostic message handler for commit/reveal round-trips."""
        phase = (msg.phase or "commit").lower()
        if phase == "commit":
            ch = ChallengeBundle(
                challenge_id=msg.challenge_id,
                family=msg.family or "smt2_opaque",
                nonce=0,
                smtlib2=msg.smtlib2,
                variables=_infer_variables_from_smt(msg.smtlib2),
                bit_width=64,
                timeout_ms=2500,
                total_assertions=msg.smtlib2.count("(assert "),
            )
            res = self.handle_commit(ch)
            msg.commitment_hex = res["commitment_hex"]
            return msg
        if phase == "reveal":
            res = self.handle_reveal(msg.challenge_id)
            msg.salt_hex = res.get("salt_hex", "")
            msg.status = res.get("status", "MISSING")
            msg.witness = res.get("witness", {}) or {}
            msg.unsat_core_indices = res.get("unsat_core_indices", []) or []
            msg.proof_digest = res.get("proof_digest", "") or ""
            return msg
        msg.status = "UNKNOWN_PHASE"
        return msg


def _infer_variables_from_smt(smtlib2: str) -> list[str]:
    """Extracts declared Int variable names from raw SMT-LIB2 payloads."""
    vars_found: list[str] = []
    for line in smtlib2.splitlines():
        s = line.strip()
        if s.startswith("(declare-const ") and s.endswith(" Int)"):
            name = s[len("(declare-const ") : -len(" Int)")].strip()
            if name:
                vars_found.append(name)
    return vars_found


def create_http_axon_server(
    miner: ProofTensorMiner,
    host: str = "127.0.0.1",
    port: int = 0,
    *,
    bt_verify_fn: Callable[[Any, bytes, str, str], Any] | None = None,
    allowed_senders: set[str] | None = None,
) -> ThreadingHTTPServer:
    """Creates a live TCP HTTP server exposing /prooftensor/commit and /prooftensor/reveal.

    In Bittensor v11 `--mode testnet`, `bt_verify_fn` wraps `bt.http_auth.verify` to enforce
    `btauth/1` hotkey-signed requests and reject unauthenticated/unregistered callers.
    """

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
            raw_body = self.rfile.read(length) if length > 0 else b"{}"

            if bt_verify_fn is not None:
                try:
                    caller = bt_verify_fn(self.headers, raw_body, "POST", self.path)
                except Exception as exc:
                    self._send_json(401, {"error": "unauthorized", "detail": str(exc)})
                    return
                sender_hk = getattr(caller, "hotkey_ss58", "")
                if allowed_senders is not None and sender_hk not in allowed_senders:
                    self._send_json(403, {"error": "unregistered_sender"})
                    return

            data = json.loads(raw_body.decode("utf-8"))
            if self.path == "/prooftensor/commit":
                ch = ChallengeBundle(
                    challenge_id=data["challenge_id"],
                    family=data.get("family", "smt2_opaque"),
                    nonce=0,
                    smtlib2=data["smtlib2"],
                    variables=list(data["variables"]),
                    bit_width=int(data.get("bit_width", 64)),
                    timeout_ms=int(data.get("timeout_ms", 2500)),
                    total_assertions=int(data.get("total_assertions", 0)),
                )
                self._send_json(200, miner.handle_commit(ch))
            elif self.path == "/prooftensor/reveal":
                self._send_json(200, miner.handle_reveal(str(data["challenge_id"])))
            else:
                self._send_json(404, {"error": "not_found"})

    return ThreadingHTTPServer((host, port), _Handler)


def run_testnet_miner_v11(
    *,
    netuid: int,
    wallet_name: str,
    wallet_hotkey: str,
    network: str,
    host: str,
    external_ip: str,
    port: int,
    behavior: MinerBehavior,
) -> None:
    """Serves a ProofTensor miner using Bittensor SDK v11 (`ServeAxon` + `bt.http_auth`)."""
    import bittensor as bt  # type: ignore

    wallet = bt.Wallet(name=wallet_name, hotkey=wallet_hotkey)
    sub = bt.Subtensor(network=network)
    metagraph = sub.subnets.metagraph(netuid)
    my_hotkey = wallet.hotkey.ss58_address
    allowed_hotkeys = {n.hotkey for n in metagraph.neurons}

    # Verify btauth/1 signatures using trusted scheme from config / metagraph
    def _verify_req(headers: Any, body: bytes, method: str, path: str) -> Any:
        return bt.http_auth.verify(
            headers,
            body,
            method=method,
            path=path,
            self_hotkey_ss58=my_hotkey,
            expected_crypto_type=bt.CRYPTO_ED25519,
        )

    miner = ProofTensorMiner(my_hotkey, behavior=behavior)
    srv = create_http_axon_server(
        miner,
        host=host,
        port=port,
        bt_verify_fn=_verify_req,
        allowed_senders=allowed_hotkeys,
    )
    actual_port = srv.server_address[1]

    intent = bt.ServeAxon(netuid=netuid, ip=external_ip, port=actual_port)
    res = sub.execute(intent, wallet)
    if not res.success:
        srv.server_close()
        raise SystemExit(f"ServeAxon failed: {getattr(res, 'error', res)}")

    print(
        f"[ProofTensor v11 Miner] netuid={netuid} hotkey={my_hotkey} "
        f"listening=http://{host}:{actual_port} advertised={external_ip}:{actual_port}"
    )
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        srv.shutdown()
        srv.server_close()


def main() -> None:
    parser = argparse.ArgumentParser(description="ProofTensor Bittensor v11 Miner")
    parser.add_argument("--mode", choices=["localnet", "http", "testnet"], default="localnet")
    parser.add_argument("--netuid", type=int, default=0)
    parser.add_argument("--wallet.name", dest="wallet_name", default="prooftensor_test")
    parser.add_argument("--wallet.hotkey", dest="wallet_hotkey", default="miner")
    parser.add_argument("--subtensor.network", dest="network", default="test")
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--external-ip", dest="external_ip", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8091)
    parser.add_argument(
        "--behavior",
        choices=["honest", "lazy_fake", "replay", "spoof_latency", "bloated_core"],
        default="honest",
    )
    args = parser.parse_args()

    if args.mode == "localnet":
        m = ProofTensorMiner("5HonestLocalMinerDemoKey000000000000000000000001", behavior=args.behavior)
        ch = generate_challenge("amm_drain", expect_sat=False)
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
        srv = create_http_axon_server(m, host="127.0.0.1", port=args.port)
        actual_port = srv.server_address[1]
        print(f"[ProofTensor HTTP Miner] Listening on http://127.0.0.1:{actual_port} behavior={args.behavior}")
        try:
            srv.serve_forever()
        except KeyboardInterrupt:
            srv.shutdown()
            srv.server_close()
        return

    if args.netuid <= 0:
        raise SystemExit("ERROR: --netuid > 0 is required for --mode testnet.")
    run_testnet_miner_v11(
        netuid=args.netuid,
        wallet_name=args.wallet_name,
        wallet_hotkey=args.wallet_hotkey,
        network=args.network,
        host=args.host,
        external_ip=args.external_ip,
        port=args.port,
        behavior=args.behavior,
    )


if __name__ == "__main__":
    main()
