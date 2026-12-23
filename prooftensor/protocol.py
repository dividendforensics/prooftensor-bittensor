# Copyright 2026 Antigravity Clean-Room Contributors
# Licensed under the Apache License, Version 2.0
#
# ProofTensor protocol:
# - ProofChallengeSynapse (bittensor.Synapse-compatible with standalone fallback)
# - 5 parameterized, nonce-salted formal verification challenge families (SAT + UNSAT mix)
# - Length-prefixed SHA-256 Commit-Reveal helpers (prevents front-running & weight copying)

from __future__ import annotations

import hashlib
import json
import random
from dataclasses import dataclass, field
from typing import Any, Literal

try:
    import bittensor as bt  # type: ignore

    _HAS_BT = True
except Exception:
    bt = None  # type: ignore
    _HAS_BT = False

FamilyName = Literal[
    "amm_drain",
    "vault_inflation",
    "reentrancy_guard",
    "yuma_fixed_point",
    "modular_arith",
]

ALL_FAMILIES: tuple[FamilyName, ...] = (
    "amm_drain",
    "vault_inflation",
    "reentrancy_guard",
    "yuma_fixed_point",
    "modular_arith",
)


def _lp(s: str) -> bytes:
    """Length-prefixed UTF-8 encoding to prevent hash concatenation ambiguity."""
    b = s.encode("utf-8")
    return len(b).to_bytes(4, "big") + b


def canonical_payload(status: str, witness: dict[str, int] | None, proof_digest: str) -> str:
    """Canonical deterministic JSON serialization of a miner solution."""
    clean_w = {k: int(v) for k, v in sorted((witness or {}).items())}
    return json.dumps(
        {
            "status": status.upper(),
            "witness": clean_w,
            "proof_digest": proof_digest.lower(),
        },
        separators=(",", ":"),
        sort_keys=True,
    )


def compute_commitment(
    hotkey_ss58: str,
    challenge_id: str,
    salt_hex: str,
    status: str,
    witness: dict[str, int] | None = None,
    proof_digest: str = "",
) -> str:
    """Computes SHA-256 commitment bound to hotkey, challenge, salt, and canonical solution."""
    payload = canonical_payload(status, witness, proof_digest)
    h = hashlib.sha256()
    h.update(b"PROOFTENSOR_COMMIT_V1")
    h.update(_lp(hotkey_ss58))
    h.update(_lp(challenge_id))
    h.update(_lp(salt_hex.lower()))
    h.update(_lp(payload))
    return h.hexdigest()


def verify_commitment(
    commitment_hex: str,
    hotkey_ss58: str,
    challenge_id: str,
    salt_hex: str,
    status: str,
    witness: dict[str, int] | None = None,
    proof_digest: str = "",
) -> bool:
    if not commitment_hex or len(commitment_hex) != 64:
        return False
    expected = compute_commitment(hotkey_ss58, challenge_id, salt_hex, status, witness, proof_digest)
    return hashlib.sha256(expected.encode()).digest() == hashlib.sha256(commitment_hex.lower().encode()).digest()


@dataclass
class ChallengeBundle:
    """Self-contained SMT-LIB2 formal verification challenge."""

    challenge_id: str
    family: FamilyName
    nonce: int
    smtlib2: str
    variables: list[str]
    bit_width: int
    timeout_ms: int = 2000
    # Ground truth is ONLY for testing/benchmarking; verifier NEVER reads this field.
    expected_status: str = ""


def _challenge_id(family: str, nonce: int, smtlib2: str) -> str:
    h = hashlib.sha256()
    h.update(_lp(family))
    h.update(nonce.to_bytes(8, "big", signed=False))
    h.update(_lp(smtlib2))
    return f"pt-{family[:4]}-{h.hexdigest()[:16]}"


def generate_challenge(
    family: FamilyName,
    nonce: int,
    *,
    expect_sat: bool | None = None,
) -> ChallengeBundle:
    """Generates a deterministic, nonce-salted SMT-LIB2 challenge (safe=UNSAT, buggy=SAT)."""
    rng = random.Random(f"prooftensor:{family}:{nonce}")
    if expect_sat is None:
        expect_sat = bool(rng.randint(0, 1))

    if family == "amm_drain":
        # Constant-product AMM swap invariant: x0*y0 <= x1*y1 with fee_bps in [10, 50]
        min_x = rng.randint(100, 10_000)
        max_x = min_x + rng.randint(50_000, 200_000)
        fee_bps = rng.randint(10, 50)
        dx_max = rng.randint(100, 10_000)
        if not expect_sat:
            # SAFE (UNSAT): dy = floor(y0 * dx * (10000 - fee) / (x0 * 10000 + dx * (10000 - fee)))
            # Negate invariant: try to find swap that strictly reduces k = x*y
            smt = "\n".join([
                f"; challenge_nonce={nonce} family=amm_drain",
                "(set-logic QF_NIA)",
                "(declare-const x0 Int)",
                "(declare-const y0 Int)",
                "(declare-const dx Int)",
                "(declare-const dy Int)",
                f"(assert (and (>= x0 {min_x}) (<= x0 {max_x})))",
                f"(assert (and (>= y0 {min_x}) (<= y0 {max_x})))",
                f"(assert (and (>= dx 1) (<= dx {dx_max})))",
                f"(assert (= dy (div (* y0 (* dx {10000 - fee_bps})) (+ (* x0 10000) (* dx {10000 - fee_bps})))))",
                "(assert (< (* (+ x0 dx) (- y0 dy)) (* x0 y0)))",
                "(check-sat)",
            ])
        else:
            # BUGGY (SAT): developer forgot floor and rounded UP (+1) when computing dy!
            smt = "\n".join([
                f"; challenge_nonce={nonce} family=amm_drain",
                "(set-logic QF_NIA)",
                "(declare-const x0 Int)",
                "(declare-const y0 Int)",
                "(declare-const dx Int)",
                "(declare-const dy Int)",
                f"(assert (and (>= x0 {min_x}) (<= x0 {max_x})))",
                f"(assert (and (>= y0 {min_x}) (<= y0 {max_x})))",
                f"(assert (and (>= dx 1) (<= dx {dx_max})))",
                "(assert (= dy (+ 1 (div (* y0 dx) (+ x0 dx)))))",
                "(assert (< (* (+ x0 dx) (- y0 dy)) (* x0 y0)))",
                "(check-sat)",
            ])
        vars_ = ["x0", "y0", "dx", "dy"]
        bit_w = 64

    elif family == "vault_inflation":
        # ERC-4626 share-inflation rounding invariant:
        # Attacker deposits `deposit` after donating `donation` to an empty vault.
        # Exploit exists if attacker gets 0 shares while depositing > 0 (or steals > deposit on redeem).
        offset = rng.choice([1000, 10_000])
        max_dep = rng.randint(500, 5_000)
        if not expect_sat:
            # SAFE (UNSAT): virtual shares/assets offset ensures minted > 0 when deposit >= donation/offset
            smt = "\n".join([
                f"; challenge_nonce={nonce} family=vault_inflation",
                "(set-logic QF_NIA)",
                "(declare-const donation Int)",
                "(declare-const deposit Int)",
                "(declare-const shares Int)",
                f"(assert (and (>= donation 0) (<= donation {max_dep})))",
                f"(assert (and (>= deposit 1) (<= deposit {max_dep})))",
                f"(assert (>= (* deposit (+ 1 {offset})) (+ donation {offset})))",
                f"(assert (= shares (div (* deposit (+ 1 {offset})) (+ donation {offset}))))",
                "(assert (<= shares 0))",
                "(check-sat)",
            ])
        else:
            # BUGGY (SAT): no virtual offset! With total_supply=1, total_assets=1+donation,
            # deposit < 1+donation mints 0 shares -> classic ERC-4626 donation drain.
            smt = "\n".join([
                f"; challenge_nonce={nonce} family=vault_inflation",
                "(set-logic QF_NIA)",
                "(declare-const donation Int)",
                "(declare-const deposit Int)",
                "(declare-const shares Int)",
                f"(assert (and (>= donation 1) (<= donation {max_dep})))",
                f"(assert (and (>= deposit 1) (<= deposit {max_dep})))",
                "(assert (= shares (div deposit (+ 1 donation))))",
                "(assert (<= shares 0))",
                "(check-sat)",
            ])
        vars_ = ["donation", "deposit", "shares"]
        bit_w = 32

    elif family == "reentrancy_guard":
        # Two-step withdrawal CEI invariant: can bal1 + bal2 > init_bal?
        init_bal = rng.randint(100, 5_000)
        if not expect_sat:
            # SAFE (UNSAT): state updated to 0 before external call; second call sees 0
            smt = "\n".join([
                f"; challenge_nonce={nonce} family=reentrancy_guard",
                "(set-logic QF_LIA)",
                "(declare-const bal0 Int)",
                "(declare-const w1 Int)",
                "(declare-const w2 Int)",
                "(declare-const bal_after1 Int)",
                f"(assert (= bal0 {init_bal}))",
                "(assert (and (>= w1 0) (<= w1 bal0)))",
                "(assert (= bal_after1 (- bal0 w1)))",
                "(assert (and (>= w2 0) (<= w2 bal_after1)))",
                "(assert (> (+ w1 w2) bal0))",
                "(check-sat)",
            ])
        else:
            # BUGGY (SAT): external call before state update -> second call still reads bal0
            smt = "\n".join([
                f"; challenge_nonce={nonce} family=reentrancy_guard",
                "(set-logic QF_LIA)",
                "(declare-const bal0 Int)",
                "(declare-const w1 Int)",
                "(declare-const w2 Int)",
                "(declare-const bal_after1 Int)",
                f"(assert (= bal0 {init_bal}))",
                "(assert (and (>= w1 1) (<= w1 bal0)))",
                "(assert (= bal_after1 bal0))",
                "(assert (and (>= w2 1) (<= w2 bal_after1)))",
                "(assert (> (+ w1 w2) bal0))",
                "(check-sat)",
            ])
        vars_ = ["bal0", "w1", "w2", "bal_after1"]
        bit_w = 32

    elif family == "yuma_fixed_point":
        # U16F16 emission conservation: sum of floor-scaled payouts <= emission
        emission = rng.randint(10_000, 1_000_000)
        scale = 65535
        if not expect_sat:
            smt = "\n".join([
                f"; challenge_nonce={nonce} family=yuma_fixed_point",
                "(set-logic QF_LIA)",
                "(declare-const w1 Int)",
                "(declare-const w2 Int)",
                "(declare-const w3 Int)",
                "(declare-const p1 Int)",
                "(declare-const p2 Int)",
                "(declare-const p3 Int)",
                f"(assert (and (>= w1 0) (>= w2 0) (>= w3 0) (<= (+ w1 w2 w3) {scale})))",
                f"(assert (= p1 (div (* w1 {emission}) {scale})))",
                f"(assert (= p2 (div (* w2 {emission}) {scale})))",
                f"(assert (= p3 (div (* w3 {emission}) {scale})))",
                f"(assert (> (+ p1 p2 p3) {emission}))",
                "(check-sat)",
            ])
        else:
            # BUGGY (SAT): naive +1 rounding per miner leaks > emission!
            smt = "\n".join([
                f"; challenge_nonce={nonce} family=yuma_fixed_point",
                "(set-logic QF_LIA)",
                "(declare-const w1 Int)",
                "(declare-const w2 Int)",
                "(declare-const w3 Int)",
                "(declare-const p1 Int)",
                "(declare-const p2 Int)",
                "(declare-const p3 Int)",
                f"(assert (and (>= w1 1) (>= w2 1) (>= w3 1) (= (+ w1 w2 w3) {scale})))",
                f"(assert (= p1 (+ 1 (div (* w1 {emission}) {scale}))))",
                f"(assert (= p2 (+ 1 (div (* w2 {emission}) {scale}))))",
                f"(assert (= p3 (+ 1 (div (* w3 {emission}) {scale}))))",
                f"(assert (> (+ p1 p2 p3) {emission}))",
                "(check-sat)",
            ])
        vars_ = ["w1", "w2", "w3", "p1", "p2", "p3"]
        bit_w = 64

    elif family == "modular_arith":
        # Bounded modular-arithmetic overflow check over uint16 range [0, 65535]
        cap = rng.randint(20_000, 32_000)
        if not expect_sat:
            # SAFE (UNSAT): precondition ensures a + b <= 65535, so (a + b) mod 65536 >= a
            smt = "\n".join([
                f"; challenge_nonce={nonce} family=modular_arith",
                "(set-logic QF_LIA)",
                "(declare-const a Int)",
                "(declare-const b Int)",
                "(declare-const s Int)",
                f"(assert (and (>= a 0) (<= a {cap})))",
                f"(assert (and (>= b 0) (<= b {cap})))",
                "(assert (= s (mod (+ a b) 65536)))",
                "(assert (< s a))",
                "(check-sat)",
            ])
        else:
            # BUGGY (SAT): missing upper-bound check allows uint16 wraparound s < a
            hi = 65535
            smt = "\n".join([
                f"; challenge_nonce={nonce} family=modular_arith",
                "(set-logic QF_LIA)",
                "(declare-const a Int)",
                "(declare-const b Int)",
                "(declare-const s Int)",
                f"(assert (and (>= a {cap}) (<= a {hi})))",
                f"(assert (and (>= b 1) (<= b {hi})))",
                "(assert (= s (mod (+ a b) 65536)))",
                "(assert (< s a))",
                "(check-sat)",
            ])
        vars_ = ["a", "b", "s"]
        bit_w = 32

    else:
        raise ValueError(f"Unknown challenge family: {family}")

    cid = _challenge_id(family, nonce, smt)
    return ChallengeBundle(
        challenge_id=cid,
        family=family,
        nonce=nonce,
        smtlib2=smt,
        variables=vars_,
        bit_width=bit_w,
        timeout_ms=2000,
        expected_status="SAT" if expect_sat else "UNSAT",
    )


if _HAS_BT:
    class ProofChallengeSynapse(bt.Synapse):  # type: ignore[misc]
        """Bittensor Wire Synapse for Commit-Reveal formal verification proofs."""

        challenge_id: str = ""
        family: str = ""
        smtlib2: str = ""
        phase: str = "commit"  # "commit" | "reveal"
        commitment_hex: str = ""
        salt_hex: str = ""
        status: str = ""
        witness: dict[str, int] = {}
        proof_digest: str = ""
        solve_ms: float = 0.0
else:
    @dataclass
    class ProofChallengeSynapse:  # type: ignore[no-redef]
        """Standalone fallback matching bittensor.Synapse fields."""

        challenge_id: str = ""
        family: str = ""
        smtlib2: str = ""
        phase: str = "commit"
        commitment_hex: str = ""
        salt_hex: str = ""
        status: str = ""
        witness: dict[str, int] = field(default_factory=dict)
        proof_digest: str = ""
        solve_ms: float = 0.0


def deserialize_result_dict(res: Any) -> dict[str, Any]:
    if isinstance(res, dict):
        return res
    return {
        "challenge_id": getattr(res, "challenge_id", ""),
        "status": getattr(res, "status", ""),
        "witness": getattr(res, "witness", {}) or {},
        "proof_digest": getattr(res, "proof_digest", ""),
        "salt_hex": getattr(res, "salt_hex", ""),
        "commitment_hex": getattr(res, "commitment_hex", ""),
        "solve_ms": float(getattr(res, "solve_ms", 0.0)),
    }
