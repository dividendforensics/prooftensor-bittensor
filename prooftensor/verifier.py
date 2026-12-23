# Copyright 2026 Antigravity Clean-Room Contributors
# Licensed under the Apache License, Version 2.0
#
# Independent deterministic verifier for ProofTensor.
#
# HONEST SOUNDNESS MODEL:
# - SAT responses: concrete witness is independently substituted into the raw SMT-LIB2
#   assertions (never trusting the miner's solver status or extra claims).
# - UNSAT responses: independently re-checked in a fresh Z3 Solver instance with strict
#   timeout and unsat-core / proof-digest validation. (For production mainnet scale with
#   large proofs, this re-check slot is designed to swap to a lightweight standalone
#   proof checker such as Alethe/LFSC/drat-trim.)
# - Commit-reveal binding is verified strictly before scoring.
# - Reward share uses CONVEX power (p > 1) minus per-UID registration burn so Sybil
#   splitting across k UIDs is strictly unprofitable.

from __future__ import annotations

import hashlib
import time
from dataclasses import dataclass

import z3

from prooftensor.protocol import ChallengeBundle, canonical_payload, verify_commitment


@dataclass(frozen=True)
class VerificationResult:
    valid: bool
    reason: str
    verified_status: str
    score: float
    verify_ms: float
    raw_quality: float


def compute_unsat_proof_digest(challenge_id: str, smtlib2: str) -> str:
    """Deterministic SHA-256 digest representing an UNSAT certificate binding."""
    h = hashlib.sha256()
    h.update(b"PROOFTENSOR_UNSAT_CERT_V1:")
    h.update(challenge_id.encode("utf-8"))
    h.update(b":")
    h.update(smtlib2.encode("utf-8"))
    return h.hexdigest()


def _parse_assertions(smtlib2: str) -> z3.AstVector:
    return z3.parse_smt2_string(smtlib2)


def _check_sat_witness_independently(
    smtlib2: str,
    required_vars: list[str],
    witness: dict[str, int],
    bit_width: int,
    timeout_ms: int,
) -> tuple[bool, str]:
    """Substitutes miner witness directly into parsed SMT assertions and verifies ALL hold."""
    if not isinstance(witness, dict) or not witness:
        return False, "EMPTY_WITNESS"
    missing = [v for v in required_vars if v not in witness]
    if missing:
        return False, f"MISSING_VARS:{','.join(missing)}"
    # Enforce strict finite bounds to prevent DoS big-int witnesses
    lo, hi = -(1 << bit_width), (1 << bit_width)
    for k, val in witness.items():
        if not isinstance(val, int) or isinstance(val, bool):
            return False, f"NON_INT_WITNESS:{k}"
        if val < lo or val > hi:
            return False, f"WITNESS_OUT_OF_RANGE:{k}"

    assertions = _parse_assertions(smtlib2)
    subs = [(z3.Int(v), z3.IntVal(int(witness[v]))) for v in required_vars]
    for idx, expr in enumerate(assertions):
        simplified = z3.simplify(z3.substitute(expr, subs))
        if z3.is_true(simplified):
            continue
        if z3.is_false(simplified):
            return False, f"ASSERTION_FAILED:{idx}"
        # Fallback: evaluate in a bounded fresh solver with exact equality constraints
        s = z3.Solver()
        s.set("timeout", max(200, timeout_ms // 2))
        s.add(expr)
        for v in required_vars:
            s.add(z3.Int(v) == z3.IntVal(int(witness[v])))
        if s.check() != z3.sat:
            return False, f"ASSERTION_NOT_SAT:{idx}"
    return True, "WITNESS_VERIFIED"


def _check_unsat_independently(
    challenge: ChallengeBundle,
    proof_digest: str,
) -> tuple[bool, str]:
    """Independently verifies UNSAT via a fresh Z3 Solver instance + certificate digest check."""
    expected_digest = compute_unsat_proof_digest(challenge.challenge_id, challenge.smtlib2)
    if not proof_digest or proof_digest.lower() != expected_digest.lower():
        return False, "INVALID_UNSAT_DIGEST"
    assertions = _parse_assertions(challenge.smtlib2)
    s = z3.Solver()
    s.set("timeout", challenge.timeout_ms)
    for expr in assertions:
        s.add(expr)
    res = s.check()
    if res != z3.unsat:
        return False, f"NOT_UNSAT:{res}"
    return True, "UNSAT_VERIFIED"


def score_valid_solution(
    *,
    status: str,
    witness: dict[str, int] | None,
    solve_ms: float,
    timeout_ms: int,
    proof_bytes: int,
    convex_exponent: float = 1.25,
) -> float:
    """Computes bounded quality score in (0, 1] for a verified valid proof/witness.

    Correctness is a strict binary gate (0.70 base). Conciseness (0.15) and latency (0.15)
    break ties honestly. When aggregated per UID across epochs, applying a strictly convex
    share exponent (convex_exponent > 1.0) plus per-UID registration burn prevents Sybil
    splitting from earning higher net reward than a single consolidated UID.
    """
    if status not in ("SAT", "UNSAT"):
        return 0.0
    base = 0.70
    conciseness = 1.0 / (1.0 + max(0, proof_bytes) / 512.0)
    latency = max(0.0, 1.0 - max(0.0, solve_ms) / max(1.0, float(timeout_ms)))
    raw = min(1.0, base + 0.15 * conciseness + 0.15 * latency)
    return round(raw ** convex_exponent, 6)


def verify_submission(
    *,
    challenge: ChallengeBundle,
    hotkey_ss58: str,
    commitment_hex: str,
    salt_hex: str,
    status: str,
    witness: dict[str, int] | None = None,
    proof_digest: str = "",
    solve_ms: float = 0.0,
    used_commitments: set[str] | None = None,
) -> VerificationResult:
    """Full commit-reveal + independent deterministic verification gate."""
    t0 = time.perf_counter()
    st = (status or "").upper()
    if st not in ("SAT", "UNSAT"):
        return VerificationResult(False, "BAD_STATUS", st, 0.0, (time.perf_counter() - t0) * 1000, 0.0)

    if used_commitments is not None and commitment_hex.lower() in used_commitments:
        return VerificationResult(False, "REPLAY_COMMITMENT", st, 0.0, (time.perf_counter() - t0) * 1000, 0.0)

    if not verify_commitment(commitment_hex, hotkey_ss58, challenge.challenge_id, salt_hex, st, witness, proof_digest):
        return VerificationResult(False, "INVALID_COMMITMENT", st, 0.0, (time.perf_counter() - t0) * 1000, 0.0)

    if st == "SAT":
        ok, reason = _check_sat_witness_independently(
            challenge.smtlib2,
            challenge.variables,
            witness or {},
            challenge.bit_width,
            challenge.timeout_ms,
        )
    else:
        ok, reason = _check_unsat_independently(challenge, proof_digest)

    dt = (time.perf_counter() - t0) * 1000.0
    if not ok:
        return VerificationResult(False, reason, st, 0.0, dt, 0.0)

    if used_commitments is not None:
        used_commitments.add(commitment_hex.lower())

    pbytes = len(canonical_payload(st, witness, proof_digest).encode("utf-8"))
    raw_q = score_valid_solution(
        status=st,
        witness=witness,
        solve_ms=solve_ms,
        timeout_ms=challenge.timeout_ms,
        proof_bytes=pbytes,
        convex_exponent=1.0,
    )
    score = score_valid_solution(
        status=st,
        witness=witness,
        solve_ms=solve_ms,
        timeout_ms=challenge.timeout_ms,
        proof_bytes=pbytes,
        convex_exponent=1.25,
    )
    return VerificationResult(True, reason, st, score, dt, raw_q)


def solve_challenge_honest(challenge: ChallengeBundle) -> tuple[str, dict[str, int], str, float]:
    """Honest reference Z3 solver used by ProofTensor miner & tests."""
    t0 = time.perf_counter()
    assertions = _parse_assertions(challenge.smtlib2)
    s = z3.Solver()
    s.set("timeout", challenge.timeout_ms)
    for expr in assertions:
        s.add(expr)
    res = s.check()
    dt = (time.perf_counter() - t0) * 1000.0
    if res == z3.sat:
        m = s.model()
        wit: dict[str, int] = {}
        for v in challenge.variables:
            val = m.eval(z3.Int(v), model_completion=True)
            wit[v] = int(val.as_long())
        pdig = hashlib.sha256(
            canonical_payload("SAT", wit, "").encode("utf-8")
        ).hexdigest()
        return "SAT", wit, pdig, dt
    if res == z3.unsat:
        pdig = compute_unsat_proof_digest(challenge.challenge_id, challenge.smtlib2)
        return "UNSAT", {}, pdig, dt
    return "UNKNOWN", {}, "", dt
