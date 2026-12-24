# Copyright 2026 Antigravity Clean-Room Contributors
# Licensed under the Apache License, Version 2.0
#
# ProofTensor protocol:
# - ProofChallengeSynapse (bittensor.Synapse-compatible with standalone fallback)
# - 5 parameterized, nonce-salted formal verification challenge families (SAT + UNSAT mix)
#   interleaved with 10 deterministic decoy auxiliary assertions so UNSAT miners must
#   extract a genuine minimal unsat core + Z3 proof tree (not hash the raw challenge text).
# - Length-prefixed SHA-256 Commit-Reveal helpers (prevents front-running & weight copying)

from __future__ import annotations

import hashlib
import hmac
import json
import random
import re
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

NUM_DECOY_ASSERTIONS = 10
_HEX_RE_64 = re.compile(r"^[0-9a-fA-F]{64}$")
_HEX_RE_SALT = re.compile(r"^[0-9a-fA-F]{16,128}$")


def _lp(s: str) -> bytes:
    """Length-prefixed UTF-8 encoding to prevent hash concatenation ambiguity."""
    b = s.encode("utf-8")
    return len(b).to_bytes(4, "big") + b


def canonical_payload(
    status: str,
    witness: dict[str, int] | None,
    proof_digest: str,
    unsat_core_indices: list[int] | None = None,
) -> str:
    """Canonical deterministic JSON serialization of a miner solution."""
    clean_w = {k: int(v) for k, v in sorted((witness or {}).items())}
    clean_core = sorted(int(i) for i in (unsat_core_indices or []))
    return json.dumps(
        {
            "status": status.upper(),
            "witness": clean_w,
            "proof_digest": proof_digest.lower(),
            "unsat_core_indices": clean_core,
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
    unsat_core_indices: list[int] | None = None,
) -> str:
    """Computes SHA-256 commitment bound to hotkey, challenge, salt, and canonical solution."""
    payload = canonical_payload(status, witness, proof_digest, unsat_core_indices)
    h = hashlib.sha256()
    h.update(b"PROOFTENSOR_COMMIT_V2")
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
    unsat_core_indices: list[int] | None = None,
) -> bool:
    if not isinstance(commitment_hex, str) or not _HEX_RE_64.match(commitment_hex):
        return False
    if not isinstance(salt_hex, str) or not _HEX_RE_SALT.match(salt_hex):
        return False
    if not isinstance(hotkey_ss58, str) or not hotkey_ss58:
        return False
    try:
        expected = compute_commitment(
            hotkey_ss58,
            challenge_id,
            salt_hex,
            status,
            witness,
            proof_digest,
            unsat_core_indices,
        )
    except Exception:
        return False
    return hmac.compare_digest(expected.lower(), commitment_hex.lower())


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
    total_assertions: int = 0
    # Ground truth is ONLY for testing/benchmarking; verifier NEVER reads this field.
    expected_status: str = ""


def _challenge_id(family: str, nonce: int, smtlib2: str) -> str:
    h = hashlib.sha256()
    h.update(_lp(family))
    h.update(nonce.to_bytes(8, "big", signed=False))
    h.update(_lp(smtlib2))
    return f"pt-{family[:4]}-{h.hexdigest()[:16]}"


def _interleave_decoy_assertions(
    header_lines: list[str],
    decl_lines: list[str],
    core_asserts: list[str],
    rng: random.Random,
    num_decoys: int = NUM_DECOY_ASSERTIONS,
) -> tuple[str, int]:
    """Interleaves deterministic, nonce-shuffled satisfiable decoy assertions (aux_0..aux_{k-1}).

    Because decoy variables are disjoint from the core exploit variables, SAT/UNSAT semantics
    are strictly preserved while forcing miners to extract a genuine minimal UNSAT core rather
    than hashing the challenge text or dumping all assertions.
    """
    decoy_decls: list[str] = []
    decoy_asserts: list[str] = []
    for k in range(num_decoys):
        lo = rng.randint(1, 5_000)
        hi = lo + rng.randint(10, 50_000)
        decoy_decls.append(f"(declare-const aux_{k} Int)")
        decoy_asserts.append(f"(assert (and (>= aux_{k} {lo}) (<= aux_{k} {hi})))")

    all_asserts = list(core_asserts) + decoy_asserts
    rng.shuffle(all_asserts)

    smt = "\n".join(header_lines + decl_lines + decoy_decls + all_asserts + ["(check-sat)"])
    return smt, len(all_asserts)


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
        header = [f"; challenge_nonce={nonce} family=amm_drain", "(set-logic QF_NIA)"]
        decls = [
            "(declare-const x0 Int)",
            "(declare-const y0 Int)",
            "(declare-const dx Int)",
            "(declare-const dy Int)",
        ]
        if not expect_sat:
            # SAFE (UNSAT): dy = floor(y0 * dx * (10000 - fee) / (x0 * 10000 + dx * (10000 - fee)))
            core_asserts = [
                f"(assert (and (>= x0 {min_x}) (<= x0 {max_x})))",
                f"(assert (and (>= y0 {min_x}) (<= y0 {max_x})))",
                f"(assert (and (>= dx 1) (<= dx {dx_max})))",
                f"(assert (= dy (div (* y0 (* dx {10000 - fee_bps})) (+ (* x0 10000) (* dx {10000 - fee_bps})))))",
                "(assert (< (* (+ x0 dx) (- y0 dy)) (* x0 y0)))",
            ]
        else:
            # BUGGY (SAT): developer forgot floor and rounded UP (+1) when computing dy!
            core_asserts = [
                f"(assert (and (>= x0 {min_x}) (<= x0 {max_x})))",
                f"(assert (and (>= y0 {min_x}) (<= y0 {max_x})))",
                f"(assert (and (>= dx 1) (<= dx {dx_max})))",
                "(assert (= dy (+ 1 (div (* y0 dx) (+ x0 dx)))))",
                "(assert (< (* (+ x0 dx) (- y0 dy)) (* x0 y0)))",
            ]
        vars_ = ["x0", "y0", "dx", "dy"]
        bit_w = 64

    elif family == "vault_inflation":
        # ERC-4626 share-inflation rounding invariant
        offset = rng.choice([1000, 10_000])
        max_dep = rng.randint(500, 5_000)
        header = [f"; challenge_nonce={nonce} family=vault_inflation", "(set-logic QF_NIA)"]
        decls = [
            "(declare-const donation Int)",
            "(declare-const deposit Int)",
            "(declare-const shares Int)",
        ]
        if not expect_sat:
            # SAFE (UNSAT): virtual shares/assets offset ensures minted > 0 when deposit >= donation/offset
            core_asserts = [
                f"(assert (and (>= donation 0) (<= donation {max_dep})))",
                f"(assert (and (>= deposit 1) (<= deposit {max_dep})))",
                f"(assert (>= (* deposit (+ 1 {offset})) (+ donation {offset})))",
                f"(assert (= shares (div (* deposit (+ 1 {offset})) (+ donation {offset}))))",
                "(assert (<= shares 0))",
            ]
        else:
            # BUGGY (SAT): no virtual offset!
            core_asserts = [
                f"(assert (and (>= donation 1) (<= donation {max_dep})))",
                f"(assert (and (>= deposit 1) (<= deposit {max_dep})))",
                "(assert (= shares (div deposit (+ 1 donation))))",
                "(assert (<= shares 0))",
            ]
        vars_ = ["donation", "deposit", "shares"]
        bit_w = 32

    elif family == "reentrancy_guard":
        # Two-step withdrawal CEI invariant: can w1 + w2 > bal0?
        init_bal = rng.randint(100, 5_000)
        header = [f"; challenge_nonce={nonce} family=reentrancy_guard", "(set-logic QF_LIA)"]
        decls = [
            "(declare-const bal0 Int)",
            "(declare-const w1 Int)",
            "(declare-const w2 Int)",
            "(declare-const bal_after1 Int)",
        ]
        if not expect_sat:
            core_asserts = [
                f"(assert (= bal0 {init_bal}))",
                "(assert (and (>= w1 0) (<= w1 bal0)))",
                "(assert (= bal_after1 (- bal0 w1)))",
                "(assert (and (>= w2 0) (<= w2 bal_after1)))",
                "(assert (> (+ w1 w2) bal0))",
            ]
        else:
            core_asserts = [
                f"(assert (= bal0 {init_bal}))",
                "(assert (and (>= w1 1) (<= w1 bal0)))",
                "(assert (= bal_after1 bal0))",
                "(assert (and (>= w2 1) (<= w2 bal_after1)))",
                "(assert (> (+ w1 w2) bal0))",
            ]
        vars_ = ["bal0", "w1", "w2", "bal_after1"]
        bit_w = 32

    elif family == "yuma_fixed_point":
        # U16F16 emission conservation: sum of floor-scaled payouts <= emission
        emission = rng.randint(10_000, 1_000_000)
        scale = 65535
        header = [f"; challenge_nonce={nonce} family=yuma_fixed_point", "(set-logic QF_LIA)"]
        decls = [
            "(declare-const w1 Int)",
            "(declare-const w2 Int)",
            "(declare-const w3 Int)",
            "(declare-const p1 Int)",
            "(declare-const p2 Int)",
            "(declare-const p3 Int)",
        ]
        if not expect_sat:
            core_asserts = [
                f"(assert (and (>= w1 0) (>= w2 0) (>= w3 0) (<= (+ w1 w2 w3) {scale})))",
                f"(assert (= p1 (div (* w1 {emission}) {scale})))",
                f"(assert (= p2 (div (* w2 {emission}) {scale})))",
                f"(assert (= p3 (div (* w3 {emission}) {scale})))",
                f"(assert (> (+ p1 p2 p3) {emission}))",
            ]
        else:
            core_asserts = [
                f"(assert (and (>= w1 1) (>= w2 1) (>= w3 1) (= (+ w1 w2 w3) {scale})))",
                f"(assert (= p1 (+ 1 (div (* w1 {emission}) {scale}))))",
                f"(assert (= p2 (+ 1 (div (* w2 {emission}) {scale}))))",
                f"(assert (= p3 (+ 1 (div (* w3 {emission}) {scale}))))",
                f"(assert (> (+ p1 p2 p3) {emission}))",
            ]
        vars_ = ["w1", "w2", "w3", "p1", "p2", "p3"]
        bit_w = 64

    elif family == "modular_arith":
        # Bounded modular-arithmetic overflow check over uint16 range [0, 65535]
        cap = rng.randint(20_000, 32_000)
        header = [f"; challenge_nonce={nonce} family=modular_arith", "(set-logic QF_LIA)"]
        decls = [
            "(declare-const a Int)",
            "(declare-const b Int)",
            "(declare-const s Int)",
        ]
        if not expect_sat:
            core_asserts = [
                f"(assert (and (>= a 0) (<= a {cap})))",
                f"(assert (and (>= b 0) (<= b {cap})))",
                "(assert (= s (mod (+ a b) 65536)))",
                "(assert (< s a))",
            ]
        else:
            hi = 65535
            core_asserts = [
                f"(assert (and (>= a {cap}) (<= a {hi})))",
                f"(assert (and (>= b 1) (<= b {hi})))",
                "(assert (= s (mod (+ a b) 65536)))",
                "(assert (< s a))",
            ]
        vars_ = ["a", "b", "s"]
        bit_w = 32

    else:
        raise ValueError(f"Unknown challenge family: {family}")

    smt, total_asserts = _interleave_decoy_assertions(header, decls, core_asserts, rng)
    cid = _challenge_id(family, nonce, smt)
    return ChallengeBundle(
        challenge_id=cid,
        family=family,
        nonce=nonce,
        smtlib2=smt,
        variables=vars_,
        bit_width=bit_w,
        timeout_ms=4000 if family == "amm_drain" else 2000,
        total_assertions=total_asserts,
        expected_status="SAT" if expect_sat else "UNSAT",
    )


if _HAS_BT:
    class ProofChallengeSynapse(bt.Synapse):  # type: ignore[misc]
        """Bittensor Wire Synapse for Commit-Reveal formal verification proofs.

        Note: latency is ALWAYS measured by the validator wall-clock around the commit
        round-trip and never trusted from miner synapse fields.
        """

        challenge_id: str = ""
        family: str = ""
        smtlib2: str = ""
        phase: str = "commit"  # "commit" | "reveal"
        commitment_hex: str = ""
        salt_hex: str = ""
        status: str = ""
        witness: dict[str, int] = {}
        unsat_core_indices: list[int] = []
        proof_sexpr: str = ""
        proof_digest: str = ""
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
        unsat_core_indices: list[int] = field(default_factory=list)
        proof_sexpr: str = ""
        proof_digest: str = ""


def deserialize_result_dict(res: Any) -> dict[str, Any]:
    if isinstance(res, dict):
        return res
    return {
        "challenge_id": getattr(res, "challenge_id", ""),
        "status": getattr(res, "status", ""),
        "witness": getattr(res, "witness", {}) or {},
        "unsat_core_indices": getattr(res, "unsat_core_indices", []) or [],
        "proof_sexpr": getattr(res, "proof_sexpr", "") or "",
        "proof_digest": getattr(res, "proof_digest", ""),
        "salt_hex": getattr(res, "salt_hex", ""),
        "commitment_hex": getattr(res, "commitment_hex", ""),
    }
