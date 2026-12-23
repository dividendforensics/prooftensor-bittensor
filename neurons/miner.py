# Copyright 2026 Antigravity Clean-Room Contributors
# Licensed under the Apache License, Version 2.0
#
# ProofTensor Miner (supports --mode localnet loopback & --mode testnet Bittensor axon).

from __future__ import annotations

import argparse
import hashlib
import secrets
import time
from typing import Literal

from prooftensor.protocol import ChallengeBundle, compute_commitment
from prooftensor.verifier import solve_challenge_honest

MinerBehavior = Literal["honest", "lazy_fake", "replay"]


class ProofTensorMiner:
    """Runnable ProofTensor miner supporting honest Z3 solving and red-team behaviors."""

    def __init__(self, hotkey_ss58: str, behavior: MinerBehavior = "honest") -> None:
        self.hotkey_ss58 = hotkey_ss58
        self.behavior = behavior
        self._pending: dict[str, tuple[str, str, dict[str, int], str, float]] = {}
        self._last_revealed: tuple[str, str, dict[str, int], str] | None = None

    def handle_commit(self, challenge: ChallengeBundle) -> dict:
        salt = secrets.token_hex(16)
        if self.behavior == "honest":
            status, witness, pdig, dt = solve_challenge_honest(challenge)
        elif self.behavior == "lazy_fake":
            # Always guesses UNSAT with bogus proof digest (zero Z3 work)
            status, witness, pdig, dt = "UNSAT", {}, hashlib.sha256(b"fake").hexdigest(), 0.5
        elif self.behavior == "replay":
            if self._last_revealed is not None:
                status, witness, pdig, _ = self._last_revealed
                dt = 0.2
            else:
                status, witness, pdig, dt = "SAT", {"x0": 1, "y0": 1, "dx": 1, "dy": 1}, "", 0.2
        else:
            raise ValueError(f"Unknown miner behavior: {self.behavior}")

        commit = compute_commitment(self.hotkey_ss58, challenge.challenge_id, salt, status, witness, pdig)
        self._pending[challenge.challenge_id] = (salt, status, witness, pdig, dt)
        return {
            "hotkey": self.hotkey_ss58,
            "challenge_id": challenge.challenge_id,
            "phase": "commit",
            "commitment_hex": commit,
        }

    def handle_reveal(self, challenge_id: str) -> dict:
        if challenge_id not in self._pending:
            return {"hotkey": self.hotkey_ss58, "challenge_id": challenge_id, "phase": "reveal", "status": "MISSING"}
        salt, status, witness, pdig, dt = self._pending.pop(challenge_id)
        self._last_revealed = (status, witness, pdig, salt)
        return {
            "hotkey": self.hotkey_ss58,
            "challenge_id": challenge_id,
            "phase": "reveal",
            "salt_hex": salt,
            "status": status,
            "witness": witness,
            "proof_digest": pdig,
            "solve_ms": dt,
        }


def main() -> None:
    parser = argparse.ArgumentParser(description="ProofTensor Bittensor Miner")
    parser.add_argument("--mode", choices=["localnet", "testnet"], default="localnet")
    parser.add_argument("--netuid", type=int, default=0)
    parser.add_argument("--wallet.name", dest="wallet_name", default="prooftensor_test")
    parser.add_argument("--wallet.hotkey", dest="wallet_hotkey", default="miner")
    parser.add_argument("--subtensor.network", dest="network", default="test")
    parser.add_argument("--behavior", choices=["honest", "lazy_fake", "replay"], default="honest")
    args = parser.parse_args()

    if args.mode == "localnet":
        from prooftensor.protocol import generate_challenge
        m = ProofTensorMiner("5HonestLocalMinerDemoKey000000000000000000000001", behavior=args.behavior)
        ch = generate_challenge("amm_drain", nonce=42, expect_sat=False)
        c = m.handle_commit(ch)
        r = m.handle_reveal(ch.challenge_id)
        print({"commit": c["commitment_hex"][:16] + "...", "status": r["status"], "solve_ms": round(r["solve_ms"], 2)})
        return

    import bittensor as bt  # type: ignore

    if args.netuid <= 0:
        raise SystemExit("ERROR: --netuid > 0 is required for --mode testnet.")
    wallet = bt.wallet(name=args.wallet_name, hotkey=args.wallet_hotkey)
    subtensor = bt.subtensor(network=args.network)
    axon = bt.axon(wallet=wallet)
    miner = ProofTensorMiner(wallet.hotkey.ss58_address, behavior=args.behavior)
    print(f"[ProofTensor Miner] Serving testnet netuid={args.netuid} hotkey={wallet.hotkey.ss58_address}")
    axon.start()
    try:
        while True:
            time.sleep(12)
            _ = subtensor.get_current_block()
    except KeyboardInterrupt:
        axon.stop()


if __name__ == "__main__":
    main()
