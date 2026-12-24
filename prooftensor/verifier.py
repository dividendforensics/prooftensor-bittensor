# Copyright 2026 Antigravity Clean-Room Contributors
# Licensed under the Apache License, Version 2.0
#
# Independent deterministic verifier for ProofTensor.
#
# HONEST SOUNDNESS MODEL:
# - SAT responses: concrete witness is independently substituted into ALL SMT assertions
#   mentioning declared core variables (never trusting miner status claims).
# - UNSAT responses: NO fake proof-tree string inspection is performed. Instead, miners must
#   submit an IRREDUCIBLE MINIMAL `unsat_core_indices` subset bound by SHA-256 V3 digest.
#   The validator independently verifies:
#     (1) The submitted core subset is genuinely UNSAT in a fresh Z3 solver.
#     (2) TRUE deletion-based minimality: removing ANY single index from `unsat_core_indices`
#         makes the remaining subset SAT (so bloated/decoy cores are strictly rejected).
#   Note: Full standalone deductive proof-kernel verification (e.g., Alethe + carcara) is
#   explicitly marked as future mainnet work rather than faked with string checks.
# - Sybil resistance (single-winner per challenge): `settle_round_single_winner` awards the
#   round strictly to ONE valid submission (lowest validator-measured latency, deterministic
#   tie-break), and `verify_submission` locks `winner:{challenge_id}` when `used_commitments`
#   is supplied so cloning one solution across k hotkeys never increases reward share.
# - Latency tie-break uses strictly `validator_measured_ms` (wall-clock measured by the
#   validator around the commit round-trip). `proof_sexpr` is ignored and yields zero bonus.

from __future__ import annotations

import hashlib
import hmac
import json
import math
import time
from dataclasses import dataclass
from typing import Any

import z3
from z3.z3util import get_vars

from prooftensor.protocol import ChallengeBundle, _lp, verify_commitment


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
    proof_sexpr: str = "",  # deprecated & intentionally ignored; retained for API compatibility
) -> str:
    """Deterministic SHA-256 digest binding `(challenge_id, sorted(unsat_core_indices))`."""
    del proof_sexpr
    sorted_core = sorted(int(i) for i in unsat_core_indices)
    h = hashlib.sha256()
    h.update(b"PROOFTENSOR_UNSAT_CORE_V3:")
    h.update(_lp(challenge_id))
    h.update(_lp(json.dumps(sorted_core, separators=(",", ":"))))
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
            # Independent sibling constraint disjoint from core witness variables
            continue
        simplified = z3.simplify(z3.substitute(expr, subs))
        if z3.is_true(simplified):
            continue
        if z3.is_false(simplified):
            return False, f"ASSERTION_FAILED:{idx}"
        s = z3.Solver()
        s.set("timeout", max(200, timeout_ms // 2))
        s.add(expr)
        for v in required_vars:
            s.add(z3.Int(v) == z3.IntVal(int(witness[v])))
        if s.check() != z3.sat:
            return False, f"ASSERTION_NOT_SAT:{idx}"
    return True, "WITNESS_VERIFIED"


def _check_unsat_core_independently(
    challenge: ChallengeBundle,
    unsat_core_indices: list[int] | None,
    proof_digest: str,
) -> tuple[bool, str, int, int]:
    """Independently verifies that `unsat_core_indices` is UNSAT AND truly irreducible minimal."""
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

    expected_digest = compute_unsat_certificate_digest(
        challenge.challenge_id, unsat_core_indices
    )
    if not isinstance(proof_digest, str) or not hmac.compare_digest(
        proof_digest.lower(), expected_digest.lower()
    ):
        return False, "INVALID_UNSAT_DIGEST", len(unsat_core_indices), total_n

    # (1) Confirm submitted subset is genuinely UNSAT
    s_full = z3.Solver()
    s_full.set("timeout", min(2000, max(400, challenge.timeout_ms)))
    for idx in unsat_core_indices:
        s_full.add(assertions[idx])
    res_full = s_full.check()
    if res_full != z3.unsat:
        return False, f"CORE_NOT_UNSAT:{res_full}", len(unsat_core_indices), total_n

    # (2) TRUE deletion-based minimality: removing ANY single assertion must make subset SAT!
    drop_timeout = min(2500, max(400, challenge.timeout_ms // 2))
    for drop_pos, drop_idx in enumerate(unsat_core_indices):
        s_sub = z3.Solver()
        s_sub.set("timeout", drop_timeout)
        for pos, idx in enumerate(unsat_core_indices):
            if pos != drop_pos:
                s_sub.add(assertions[idx])
        res_sub = s_sub.check()
        if res_sub == z3.unknown:
            # Soundness-preserving bounded witness search: if S \ {drop} is SAT inside a
            # finite box, it is strictly SAT overall (extra bounds never create fake models).
            s_box = z3.Solver()
            s_box.set("timeout", drop_timeout)
            for pos, idx in enumerate(unsat_core_indices):
                if pos != drop_pos:
                    s_box.add(assertions[idx])
            for v in challenge.variables:
                s_box.add(z3.Int(v) >= -250_000, z3.Int(v) <= 250_000)
            res_sub = s_box.check()
        if res_sub == z3.unsat:
            return False, f"CORE_NOT_MINIMAL:redundant_{drop_idx}", len(unsat_core_indices), total_n
        if res_sub != z3.sat:
            return False, f"CORE_MINIMALITY_INCONCLUSIVE:{res_sub}_{drop_idx}", len(unsat_core_indices), total_n

    return True, f"MINIMAL_UNSAT_CORE_VERIFIED:{len(unsat_core_indices)}/{total_n}", len(unsat_core_indices), total_n


def score_valid_solution(
    *,
    status: str,
    witness: dict[str, int] | None,
    validator_measured_ms: float,
    timeout_ms: int,
    proof_bytes: int = 0,  # deprecated & ignored so shorter fake strings never beat honest work
    convex_exponent: float = 1.0,
) -> float:
    """Computes bounded quality score in (0, 1] for a verified solution.

    Correctness is a binary gate (0.85 base). Validator-measured latency (0.15) breaks ties.
    String/proof length is intentionally excluded from scoring.
    """
    del witness, proof_bytes
    if status not in ("SAT", "UNSAT"):
        return 0.0
    base = 0.85
    clamped_ms = min(float(timeout_ms), max(0.0, float(validator_measured_ms)))
    latency = max(0.0, 1.0 - clamped_ms / max(1.0, float(timeout_ms)))
    raw = min(1.0, base + 0.15 * latency)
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
    proof_sexpr: str = "",  # deprecated & ignored
    proof_digest: str = "",
    validator_measured_ms: float = 0.0,
    used_commitments: set[str] | None = None,
    enforce_single_winner: bool = True,
) -> VerificationResult:
    """Full commit-reveal + independent deterministic verification + single-winner claim gate."""
    del proof_sexpr
    t0 = time.perf_counter()
    st = (status or "").upper() if isinstance(status, str) else ""
    if st not in ("SAT", "UNSAT"):
        return VerificationResult(False, "BAD_STATUS", st, 0.0, (time.perf_counter() - t0) * 1000, 0.0)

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

    claim_key = f"winner:{challenge.challenge_id}"
    if used_commitments is not None:
        if not isinstance(commitment_hex, str) or commitment_hex.lower() in used_commitments:
            return VerificationResult(False, "REPLAY_COMMITMENT", st, 0.0, (time.perf_counter() - t0) * 1000, 0.0)
        if enforce_single_winner and claim_key in used_commitments:
            return VerificationResult(False, "CHALLENGE_ALREADY_CLAIMED", st, 0.0, (time.perf_counter() - t0) * 1000, 0.0)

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
        ok, reason, core_sz, total_n = _check_unsat_core_independently(
            challenge,
            unsat_core_indices,
            proof_digest,
        )

    dt = (time.perf_counter() - t0) * 1000.0
    if not ok:
        return VerificationResult(False, reason, st, 0.0, dt, 0.0, core_sz, total_n)

    if used_commitments is not None:
        used_commitments.add(commitment_hex.lower())
        if enforce_single_winner:
            used_commitments.add(claim_key)

    score = score_valid_solution(
        status=st,
        witness=witness,
        validator_measured_ms=validator_measured_ms,
        timeout_ms=challenge.timeout_ms,
    )
    return VerificationResult(True, reason, st, score, dt, score, core_sz, total_n)


def settle_round_single_winner(
    challenge: ChallengeBundle,
    submissions: list[dict[str, Any]],
    *,
    used_commitments: set[str] | None = None,
    tie_break_seed: bytes = b"PROOFTENSOR_TIEBREAK",
) -> tuple[list[float], list[str], list[VerificationResult]]:
    """Awards the round reward (1.0) strictly to ONE valid miner (fastest validator-measured RTT).

    Evaluates submissions in ascending `(validator_measured_ms, tie_break_hash)` order and locks
    `winner:{challenge.challenge_id}` immediately upon verifying the first valid solution so
    slower clones across k Sybil UIDs cannot steal the win or waste verifier Z3 budget.
    """
    n = len(submissions)
    scores = [0.0] * n
    verdicts = ["UNVERIFIED"] * n
    placeholder = VerificationResult(False, "UNVERIFIED", "", 0.0, 0.0, 0.0)
    results: list[VerificationResult] = [placeholder] * n

    order = sorted(
        range(n),
        key=lambda idx: (
            float(submissions[idx]["validator_measured_ms"]),
            hashlib.sha256(
                tie_break_seed + str(submissions[idx].get("commitment_hex", "")).lower().encode("utf-8")
            ).hexdigest(),
        ),
    )

    winner_found = False
    for idx in order:
        sub = submissions[idx]
        if winner_found:
            verdicts[idx] = "CHALLENGE_ALREADY_CLAIMED"
            results[idx] = VerificationResult(
                False, "CHALLENGE_ALREADY_CLAIMED", str(sub.get("status", "")).upper(), 0.0, 0.0, 0.0
            )
            continue
        vr = verify_submission(
            challenge=challenge,
            hotkey_ss58=sub["hotkey_ss58"],
            commitment_hex=sub["commitment_hex"],
            salt_hex=sub.get("salt_hex", ""),
            status=sub.get("status", ""),
            witness=sub.get("witness"),
            unsat_core_indices=sub.get("unsat_core_indices"),
            proof_digest=sub.get("proof_digest", ""),
            validator_measured_ms=float(sub["validator_measured_ms"]),
            used_commitments=used_commitments,
            enforce_single_winner=True,
        )
        results[idx] = vr
        verdicts[idx] = vr.reason
        if vr.valid:
            scores[idx] = 1.0
            winner_found = True

    return scores, verdicts, results


def _minimize_unsat_core(assertions: z3.AstVector, core: list[int], timeout_ms: int) -> list[int]:
    """Deletion-based deterministic core minimization producing an irreducible UNSAT core."""
    current = list(sorted(set(core)))
    sub_timeout = min(800, max(250, timeout_ms // 2))
    for candidate in list(current):
        trial = [i for i in current if i != candidate]
        if not trial:
            continue
        s = z3.Solver()
        s.set("timeout", sub_timeout)
        for i in trial:
            s.add(assertions[i])
        if s.check() == z3.unsat:
            current = trial
    return sorted(current)


def solve_challenge_honest(challenge: ChallengeBundle) -> SolverOutput:
    """Honest reference Z3 solver returning either a SAT witness or irreducible minimal UNSAT core.

    Runs plain Z3 first (preserving full QF_NIA simplification/tactics), then invokes
    `assert_and_track` + deletion-based minimization only when the formula is confirmed UNSAT.
    """
    t0 = time.perf_counter()
    assertions = _parse_assertions(challenge.smtlib2)
    s_plain = z3.Solver()
    s_plain.set("timeout", challenge.timeout_ms)
    for expr in assertions:
        s_plain.add(expr)
    res = s_plain.check()
    if res == z3.sat:
        m = s_plain.model()
        wit: dict[str, int] = {}
        for v in challenge.variables:
            val = m.eval(z3.Int(v), model_completion=True)
            wit[v] = int(val.as_long())
        pdig = hashlib.sha256(
            json.dumps(
                {"status": "SAT", "witness": {k: int(v) for k, v in sorted(wit.items())}},
                separators=(",", ":"),
                sort_keys=True,
            ).encode("utf-8")
        ).hexdigest()
        dt = (time.perf_counter() - t0) * 1000.0
        return SolverOutput("SAT", wit, [], "", pdig, dt)
    if res == z3.unsat:
        s_track = z3.Solver()
        s_track.set("timeout", challenge.timeout_ms)
        for idx, expr in enumerate(assertions):
            s_track.assert_and_track(expr, z3.Bool(f"pt_a{idx}"))
        if s_track.check() == z3.unsat:
            raw_core = sorted(
                int(str(u)[4:]) for u in s_track.unsat_core() if str(u).startswith("pt_a")
            )
        else:
            raw_core = list(range(len(assertions)))
        min_core = _minimize_unsat_core(assertions, raw_core, challenge.timeout_ms)
        pdig = compute_unsat_certificate_digest(challenge.challenge_id, min_core)
        dt = (time.perf_counter() - t0) * 1000.0
        return SolverOutput("UNSAT", {}, min_core, "", pdig, dt)
    dt = (time.perf_counter() - t0) * 1000.0
    return SolverOutput("UNKNOWN", {}, [], "", "", dt)
