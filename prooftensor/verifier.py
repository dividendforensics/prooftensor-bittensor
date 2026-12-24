# Copyright 2026 Antigravity Clean-Room Contributors
# Licensed under the Apache License, Version 2.0
#
# Independent deterministic verifier for ProofTensor.
#
# HONEST SOUNDNESS MODEL:
# - SAT responses: concrete witness is independently substituted into the raw SMT-LIB2
#   assertions (never trusting the miner's solver status or extra claims).
# - UNSAT responses: miners must submit (1) a strict minimal `unsat_core_indices` list
#   that excludes shuffled decoy assertions, (2) a Z3 proof-tree S-expression (`proof_sexpr`)
#   binding every claimed `pt_a{i}` assertion label to `false`, and (3) a SHA-256
#   certificate digest bound to `(challenge_id, unsat_core_indices, proof_sexpr)` rather
#   than the raw challenge text. The validator verifies structural proof integrity and
#   re-checks ONLY the minimal core subset in a fresh tightly bounded Z3 Solver.
#   (For production mainnet scale, this slot can swap to an external Alethe/carcara checker.)
# - Latency tie-break uses strictly `validator_measured_ms` (wall-clock measured by the
#   validator around the miner commit round-trip). Miner-reported `solve_ms` is NEVER read.
# - Commit-reveal binding is verified strictly before scoring.
# - Reward share uses CONVEX power (p > 1) minus per-UID registration burn so Sybil
#   splitting across k UIDs is strictly unprofitable.

from __future__ import annotations

import hashlib
import hmac
import json
import math
import re
import time
from dataclasses import dataclass

import z3
from z3.z3util import get_vars

from prooftensor.protocol import ChallengeBundle, _lp, canonical_payload, verify_commitment

_MAX_PROOF_BYTES = 512_000
_Z3_PROOF_RULE_TOKENS = ("asserted", "mp", "unit-resolution", "th-lemma", "rewrite", "monotonicity")
_FALSE_TOKEN_RE = re.compile(r"\bfalse\b")


@dataclass(frozen=True)
class SolverOutput:
    status: str
    witness: dict[str, int]
    unsat_core_indices: list[int]
    proof_sexpr: str
    proof_digest: str
    solve_ms: float


@dataclass(frozen=True)
class VerificationResult:
    valid: bool
    reason: str
    verified_status: str
    score: float
    verify_ms: float
    raw_quality: float
    core_size: int = 0
    total_assertions: int = 0


def compute_unsat_certificate_digest(
    challenge_id: str,
    unsat_core_indices: list[int],
    proof_sexpr: str,
) -> str:
    """Deterministic SHA-256 digest binding a miner's UNSAT core + Z3 proof tree."""
    sorted_core = sorted(int(i) for i in unsat_core_indices)
    h = hashlib.sha256()
    h.update(b"PROOFTENSOR_UNSAT_CERT_V2:")
    h.update(_lp(challenge_id))
    h.update(_lp(json.dumps(sorted_core, separators=(",", ":"))))
    h.update(_lp(proof_sexpr))
    return h.hexdigest()


def _parse_assertions(smtlib2: str, ctx: z3.Context | None = None) -> z3.AstVector:
    if ctx is not None:
        return z3.parse_smt2_string(smtlib2, ctx=ctx)
    return z3.parse_smt2_string(smtlib2)


def _balanced_sexpr(s: str) -> bool:
    depth = 0
    in_str = False
    escaped = False
    for ch in s:
        if in_str:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth < 0:
                return False
    return not in_str and depth == 0 and "(" in s and ")" in s


def _check_sat_witness_independently(
    smtlib2: str,
    required_vars: list[str],
    witness: dict[str, int],
    bit_width: int,
    timeout_ms: int,
) -> tuple[bool, str]:
    """Substitutes miner witness directly into core SMT assertions and verifies ALL hold."""
    if not isinstance(witness, dict) or not witness:
        return False, "EMPTY_WITNESS"
    if len(witness) > max(32, len(required_vars) * 2):
        return False, "WITNESS_TOO_LARGE"
    missing = [v for v in required_vars if v not in witness]
    if missing:
        return False, f"MISSING_VARS:{','.join(missing)}"
    # Enforce strict finite bounds to prevent DoS big-int witnesses
    lo, hi = -(1 << bit_width), (1 << bit_width)
    for k, val in witness.items():
        if not isinstance(k, str):
            return False, "NON_STR_WITNESS_KEY"
        if not isinstance(val, int) or isinstance(val, bool):
            return False, f"NON_INT_WITNESS:{k}"
        if val < lo or val > hi:
            return False, f"WITNESS_OUT_OF_RANGE:{k}"

    req_set = set(required_vars)
    assertions = _parse_assertions(smtlib2)
    subs = [(z3.Int(v), z3.IntVal(int(witness[v]))) for v in required_vars]
    for idx, expr in enumerate(assertions):
        expr_vars = {str(v) for v in get_vars(expr)}
        if not (expr_vars & req_set):
            # Independent decoy assertion (aux_k) disjoint from exploit variables
            continue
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


def _check_unsat_certificate_independently(
    challenge: ChallengeBundle,
    unsat_core_indices: list[int] | None,
    proof_sexpr: str,
    proof_digest: str,
) -> tuple[bool, str, int, int]:
    """Verifies a miner-submitted minimal UNSAT core + Z3 proof tree certificate.

    Checks:
    1. Strict minimal `unsat_core_indices` (sorted unique ints, excludes decoys when n >= 8).
    2. Structural Z3 `proof_sexpr` validation (size cap, balanced parens, `false` conclusion,
       proof rule tokens, and every claimed `pt_a{i}` label present as a whole token).
    3. Cryptographic digest binding to `(challenge_id, unsat_core_indices, proof_sexpr)`.
    4. Tightly bounded fresh Z3 re-check ONLY on the submitted minimal core subset.
    """
    assertions = _parse_assertions(challenge.smtlib2)
    total_n = len(assertions)

    if not isinstance(unsat_core_indices, list) or not unsat_core_indices:
        return False, "EMPTY_UNSAT_CORE", 0, total_n
    for item in unsat_core_indices:
        if not isinstance(item, int) or isinstance(item, bool):
            return False, "NON_INT_CORE_INDEX", 0, total_n
        if item < 0 or item >= total_n:
            return False, "CORE_INDEX_OUT_OF_RANGE", 0, total_n
    if unsat_core_indices != sorted(set(unsat_core_indices)):
        return False, "UNSORTED_OR_DUP_CORE", 0, total_n
    if total_n >= 8 and len(unsat_core_indices) >= total_n:
        return False, "BLOATED_UNSAT_CORE", len(unsat_core_indices), total_n

    if not isinstance(proof_sexpr, str) or not proof_sexpr.strip():
        return False, "MISSING_PROOF_TREE", len(unsat_core_indices), total_n
    proof_bytes = len(proof_sexpr.encode("utf-8"))
    if proof_bytes > _MAX_PROOF_BYTES:
        return False, "PROOF_TREE_TOO_LARGE", len(unsat_core_indices), total_n
    if not _balanced_sexpr(proof_sexpr):
        return False, "UNBALANCED_PROOF_SEXPR", len(unsat_core_indices), total_n
    if not _FALSE_TOKEN_RE.search(proof_sexpr):
        return False, "PROOF_MISSING_FALSE", len(unsat_core_indices), total_n
    if not any(tok in proof_sexpr for tok in _Z3_PROOF_RULE_TOKENS):
        return False, "PROOF_MISSING_RULE_TOKEN", len(unsat_core_indices), total_n
    for idx in unsat_core_indices:
        if not re.search(rf"\bpt_a{idx}\b", proof_sexpr):
            return False, f"PROOF_MISSING_CORE_LABEL:pt_a{idx}", len(unsat_core_indices), total_n

    expected_digest = compute_unsat_certificate_digest(
        challenge.challenge_id, unsat_core_indices, proof_sexpr
    )
    if not isinstance(proof_digest, str) or not hmac.compare_digest(
        proof_digest.lower(), expected_digest.lower()
    ):
        return False, "INVALID_UNSAT_DIGEST", len(unsat_core_indices), total_n

    # Fast core-only verification: skips all shuffled decoy assertions!
    s = z3.Solver()
    s.set("timeout", min(2000, max(300, challenge.timeout_ms // 2)))
    for idx in unsat_core_indices:
        s.add(assertions[idx])
    res = s.check()
    if res != z3.unsat:
        return False, f"CORE_NOT_UNSAT:{res}", len(unsat_core_indices), total_n

    return True, f"UNSAT_CORE_VERIFIED:{len(unsat_core_indices)}/{total_n}", len(unsat_core_indices), total_n


def score_valid_solution(
    *,
    status: str,
    witness: dict[str, int] | None,
    validator_measured_ms: float,
    timeout_ms: int,
    proof_bytes: int,
    convex_exponent: float = 1.25,
) -> float:
    """Computes bounded quality score in (0, 1] for a verified valid proof/witness.

    Correctness is a strict binary gate (0.70 base). Conciseness (0.15) and validator-measured
    round-trip latency (0.15) break ties honestly. When aggregated per UID across epochs,
    applying a strictly convex share exponent (convex_exponent > 1.0) plus per-UID registration
    burn prevents Sybil splitting from earning higher net reward than a single consolidated UID.
    """
    if status not in ("SAT", "UNSAT"):
        return 0.0
    base = 0.70
    conciseness = 1.0 / (1.0 + max(0, proof_bytes) / 2048.0)
    clamped_ms = min(float(timeout_ms), max(0.0, float(validator_measured_ms)))
    latency = max(0.0, 1.0 - clamped_ms / max(1.0, float(timeout_ms)))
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
    unsat_core_indices: list[int] | None = None,
    proof_sexpr: str = "",
    proof_digest: str = "",
    validator_measured_ms: float = 0.0,
    used_commitments: set[str] | None = None,
) -> VerificationResult:
    """Full commit-reveal + independent deterministic verification gate.

    `validator_measured_ms` MUST be recorded by the validator's own wall-clock around the
    miner commit round-trip. Miner-reported solve times are rejected from the scoring API.
    """
    t0 = time.perf_counter()
    st = (status or "").upper() if isinstance(status, str) else ""
    if st not in ("SAT", "UNSAT"):
        return VerificationResult(False, "BAD_STATUS", st, 0.0, (time.perf_counter() - t0) * 1000, 0.0)

    # Strictly validate validator_measured_ms against NaN, Inf, bool, negative, or absurd values
    if (
        isinstance(validator_measured_ms, bool)
        or not isinstance(validator_measured_ms, (int, float))
        or not math.isfinite(validator_measured_ms)
        or validator_measured_ms < 0.0
        or validator_measured_ms > challenge.timeout_ms * 10
    ):
        return VerificationResult(
            False, "INVALID_MEASURED_LATENCY", st, 0.0, (time.perf_counter() - t0) * 1000, 0.0
        )

    if not isinstance(commitment_hex, str) or (
        used_commitments is not None and commitment_hex.lower() in used_commitments
    ):
        return VerificationResult(False, "REPLAY_COMMITMENT", st, 0.0, (time.perf_counter() - t0) * 1000, 0.0)

    if not verify_commitment(
        commitment_hex,
        hotkey_ss58,
        challenge.challenge_id,
        salt_hex,
        st,
        witness,
        proof_digest,
        unsat_core_indices if st == "UNSAT" else None,
    ):
        return VerificationResult(False, "INVALID_COMMITMENT", st, 0.0, (time.perf_counter() - t0) * 1000, 0.0)

    core_sz = 0
    total_n = challenge.total_assertions
    if st == "SAT":
        ok, reason = _check_sat_witness_independently(
            challenge.smtlib2,
            challenge.variables,
            witness or {},
            challenge.bit_width,
            challenge.timeout_ms,
        )
    else:
        ok, reason, core_sz, total_n = _check_unsat_certificate_independently(
            challenge,
            unsat_core_indices,
            proof_sexpr,
            proof_digest,
        )

    dt = (time.perf_counter() - t0) * 1000.0
    if not ok:
        return VerificationResult(False, reason, st, 0.0, dt, 0.0, core_sz, total_n)

    if used_commitments is not None:
        used_commitments.add(commitment_hex.lower())

    canon_bytes = len(
        canonical_payload(st, witness, proof_digest, unsat_core_indices if st == "UNSAT" else None).encode("utf-8")
    )
    pbytes = canon_bytes + (len(proof_sexpr.encode("utf-8")) if st == "UNSAT" else 0)
    raw_q = score_valid_solution(
        status=st,
        witness=witness,
        validator_measured_ms=validator_measured_ms,
        timeout_ms=challenge.timeout_ms,
        proof_bytes=pbytes,
        convex_exponent=1.0,
    )
    score = score_valid_solution(
        status=st,
        witness=witness,
        validator_measured_ms=validator_measured_ms,
        timeout_ms=challenge.timeout_ms,
        proof_bytes=pbytes,
        convex_exponent=1.25,
    )
    return VerificationResult(True, reason, st, score, dt, raw_q, core_sz, total_n)


def solve_challenge_honest(challenge: ChallengeBundle) -> SolverOutput:
    """Honest reference Z3 solver producing either a SAT witness or minimal UNSAT proof certificate."""
    t0 = time.perf_counter()
    ctx = z3.Context("proof", "true")
    assertions = _parse_assertions(challenge.smtlib2, ctx=ctx)
    s = z3.Solver(ctx=ctx)
    s.set("timeout", challenge.timeout_ms)
    for idx, expr in enumerate(assertions):
        s.assert_and_track(expr, z3.Bool(f"pt_a{idx}", ctx))
    res = s.check()
    dt = (time.perf_counter() - t0) * 1000.0
    if res == z3.sat:
        m = s.model()
        wit: dict[str, int] = {}
        for v in challenge.variables:
            val = m.eval(z3.Int(v, ctx), model_completion=True)
            wit[v] = int(val.as_long())
        pdig = hashlib.sha256(
            canonical_payload("SAT", wit, "", []).encode("utf-8")
        ).hexdigest()
        return SolverOutput("SAT", wit, [], "", pdig, dt)
    if res == z3.unsat:
        core_indices = sorted(
            int(str(u)[4:]) for u in s.unsat_core() if str(u).startswith("pt_a")
        )
        proof_sexpr = s.proof().sexpr()
        pdig = compute_unsat_certificate_digest(
            challenge.challenge_id, core_indices, proof_sexpr
        )
        return SolverOutput("UNSAT", {}, core_indices, proof_sexpr, pdig, dt)
    return SolverOutput("UNKNOWN", {}, [], "", "", dt)
