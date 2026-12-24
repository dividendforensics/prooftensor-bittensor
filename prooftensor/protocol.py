# Copyright 2026 Antigravity Clean-Room Contributors
# Licensed under the Apache License, Version 2.0
#
# ProofTensor protocol (SDK-agnostic; zero dependency on removed Bittensor v10 Synapse/Axon/Dendrite):
# - ProofChallengeMessage (pure stdlib dataclass; compatible with Bittensor v11 HTTP JSON + btauth/1)
# - 5 parameterized SMT-LIB2 families with CSPRNG secret seeds, zero nonce/family comments,
#   opaque randomized variable renaming (v0..vN), and entangled decoy assertions
# - External standalone .smt2 benchmark loader (`load_external_smtlib2_challenge`)
# - Length-prefixed SHA-256 Commit-Reveal helpers (PROOFTENSOR_COMMIT_V2)

from __future__ import annotations

import hashlib
import hmac
import json
import random
import re
import secrets
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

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

NUM_ENTANGLED_DECOYS = 3
NUM_SIBLING_DECOYS = 3
_HEX_RE_64 = re.compile(r"^[0-9a-fA-F]{64}$")
_HEX_RE_SALT = re.compile(r"^[0-9a-fA-F]{16,128}$")
_DECL_INT_RE = re.compile(r"\(declare-const\s+([A-Za-z_][A-Za-z0-9_]*)\s+Int\)")
_IDENT_RE = re.compile(r"\b([A-Za-z_][A-Za-z0-9_]*)\b")
_SMT_KEYWORDS = frozenset({
    "set", "logic", "QF_NIA", "QF_LIA", "declare", "const", "Int", "Bool",
    "assert", "and", "or", "not", "div", "mod", "check", "sat", "unsat",
    "true", "false",
})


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
    family: str
    nonce: int
    smtlib2: str
    variables: list[str]
    bit_width: int
    timeout_ms: int = 2500
    total_assertions: int = 0
    # Ground truth is ONLY for testing/benchmarking; verifier NEVER reads this field.
    expected_status: str = ""


def _challenge_id(smtlib2: str, tag: str = "") -> str:
    h = hashlib.sha256()
    h.update(b"PROOFTENSOR_CID_V3:")
    h.update(_lp(tag))
    h.update(_lp(smtlib2))
    return f"pt-{h.hexdigest()[:16]}"


def _rename_vars_in_expr(expr: str, rename_map: dict[str, str]) -> str:
    """Replaces declared SMT variable identifiers using exact word-boundary substitution."""
    def _sub(match: re.Match[str]) -> str:
        tok = match.group(1)
        return rename_map.get(tok, tok)

    return _IDENT_RE.sub(_sub, expr)


def _obfuscate_and_entangle(
    logic_line: str,
    core_vars: list[str],
    core_asserts: list[str],
    rng: random.Random,
    num_entangled: int = NUM_ENTANGLED_DECOYS,
    num_sibling: int = NUM_SIBLING_DECOYS,
) -> tuple[str, list[str], int]:
    """Obfuscates all variables to opaque shuffled names (v0..vN) and interleaves decoys.

    Security properties:
    - ZERO comments leaking nonce, family, or expected SAT/UNSAT status.
    - ZERO predictable prefixes like `aux_` (all core and sibling variables share `v{k}`).
    - Entangled decoys reference the EXACT SAME core variables using strictly implied loose
      bounds so neither regex filtering nor connected-component graph slicing can isolate
      the minimal UNSAT core without running a solver.
    """
    sibling_raw_names = [f"__sib_{k}" for k in range(num_sibling)]
    all_raw = list(core_vars) + sibling_raw_names
    shuffled_indices = list(range(len(all_raw)))
    rng.shuffle(shuffled_indices)
    rename_map = {raw: f"v{idx}" for raw, idx in zip(all_raw, shuffled_indices)}

    renamed_core_vars = [rename_map[v] for v in core_vars]
    renamed_decls = [f"(declare-const v{i} Int)" for i in range(len(all_raw))]
    rng.shuffle(renamed_decls)

    obf_asserts = [_rename_vars_in_expr(line, rename_map) for line in core_asserts]

    # Entangled loose bounds referencing the exact core variables (always satisfied by valid core vars)
    BIG_BOUND = 10**9
    for k in range(num_entangled):
        v_a = renamed_core_vars[k % len(renamed_core_vars)]
        v_b = renamed_core_vars[(k + 1) % len(renamed_core_vars)]
        kind = k % 3
        if kind == 0:
            slack = rng.randint(100, 100_000)
            obf_asserts.append(f"(assert (>= {v_a} {-BIG_BOUND - slack}))")
        elif kind == 1:
            slack = rng.randint(100, 100_000)
            obf_asserts.append(f"(assert (<= (- {v_a} {v_b}) {BIG_BOUND + slack}))")
        else:
            slack = rng.randint(100, 100_000)
            obf_asserts.append(f"(assert (>= (+ {v_a} {v_b}) {-2 * BIG_BOUND - slack}))")

    # Satisfiable sibling constraints sharing identical opaque `v{k}` naming
    for raw_s in sibling_raw_names:
        vs = rename_map[raw_s]
        lo = rng.randint(1, 5_000)
        hi = lo + rng.randint(50, 50_000)
        obf_asserts.append(f"(assert (and (>= {vs} {lo}) (<= {vs} {hi})))")

    rng.shuffle(obf_asserts)
    smt = "\n".join([logic_line] + renamed_decls + obf_asserts + ["(check-sat)"])
    return smt, renamed_core_vars, len(obf_asserts)


def generate_challenge(
    family: FamilyName,
    nonce: int | None = None,
    *,
    expect_sat: bool | None = None,
    secret_seed: bytes | None = None,
) -> ChallengeBundle:
    """Generates an unpredictable SMT-LIB2 challenge with zero header leaks and opaque naming.

    When `secret_seed` is omitted, fresh CSPRNG entropy (`secrets.token_bytes(32)`) is mixed
    in on every call so callers cannot reproduce the challenge or predict SAT/UNSAT from any
    public nonce or block number.
    """
    entropy = secret_seed if secret_seed is not None else secrets.token_bytes(32)
    h = hashlib.sha256()
    h.update(b"PROOFTENSOR_GEN_V3:")
    h.update(_lp(family))
    h.update(_lp(str(nonce if nonce is not None else -1)))
    h.update(_lp(entropy.hex()))
    rng = random.Random(int.from_bytes(h.digest(), "big"))

    if expect_sat is None:
        expect_sat = bool(rng.randint(0, 1))

    if family == "amm_drain":
        min_x = rng.randint(100, 10_000)
        max_x = min_x + rng.randint(50_000, 200_000)
        fee_bps = rng.randint(10, 50)
        dx_max = rng.randint(100, 10_000)
        logic = "(set-logic QF_NIA)"
        vars_ = ["x0", "y0", "dx", "dy"]
        if not expect_sat:
            core_asserts = [
                f"(assert (and (>= x0 {min_x}) (<= x0 {max_x})))",
                f"(assert (and (>= y0 {min_x}) (<= y0 {max_x})))",
                f"(assert (and (>= dx 1) (<= dx {dx_max})))",
                f"(assert (= dy (div (* y0 (* dx {10000 - fee_bps})) (+ (* x0 10000) (* dx {10000 - fee_bps})))))",
                "(assert (< (* (+ x0 dx) (- y0 dy)) (* x0 y0)))",
            ]
        else:
            core_asserts = [
                f"(assert (and (>= x0 {min_x}) (<= x0 {max_x})))",
                f"(assert (and (>= y0 {min_x}) (<= y0 {max_x})))",
                f"(assert (and (>= dx 1) (<= dx {dx_max})))",
                "(assert (= dy (+ 1 (div (* y0 dx) (+ x0 dx)))))",
                "(assert (< (* (+ x0 dx) (- y0 dy)) (* x0 y0)))",
            ]
        bit_w = 64

    elif family == "vault_inflation":
        offset = rng.choice([1000, 10_000])
        max_dep = rng.randint(500, 5_000)
        logic = "(set-logic QF_NIA)"
        vars_ = ["donation", "deposit", "shares"]
        if not expect_sat:
            core_asserts = [
                f"(assert (and (>= donation 0) (<= donation {max_dep})))",
                f"(assert (and (>= deposit 1) (<= deposit {max_dep})))",
                f"(assert (>= (* deposit (+ 1 {offset})) (+ donation {offset})))",
                f"(assert (= shares (div (* deposit (+ 1 {offset})) (+ donation {offset}))))",
                "(assert (<= shares 0))",
            ]
        else:
            core_asserts = [
                f"(assert (and (>= donation 1) (<= donation {max_dep})))",
                f"(assert (and (>= deposit 1) (<= deposit {max_dep})))",
                "(assert (= shares (div deposit (+ 1 donation))))",
                "(assert (<= shares 0))",
            ]
        bit_w = 32

    elif family == "reentrancy_guard":
        init_bal = rng.randint(100, 5_000)
        logic = "(set-logic QF_LIA)"
        vars_ = ["bal0", "w1", "w2", "bal_after1"]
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
        bit_w = 32

    elif family == "yuma_fixed_point":
        emission = rng.randint(10_000, 1_000_000)
        scale = 65535
        logic = "(set-logic QF_LIA)"
        vars_ = ["w1", "w2", "w3", "p1", "p2", "p3"]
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
        bit_w = 64

    elif family == "modular_arith":
        cap = rng.randint(20_000, 32_000)
        logic = "(set-logic QF_LIA)"
        vars_ = ["a", "b", "s"]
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
        bit_w = 32

    else:
        raise ValueError(f"Unknown challenge family: {family}")

    smt, obf_vars, total_asserts = _obfuscate_and_entangle(logic, vars_, core_asserts, rng)
    cid = _challenge_id(smt, entropy.hex()[:16])
    return ChallengeBundle(
        challenge_id=cid,
        family="smt2_opaque",
        nonce=0,
        smtlib2=smt,
        variables=obf_vars,
        bit_width=bit_w,
        timeout_ms=6000 if family == "amm_drain" else 2500,
        total_assertions=total_asserts,
        expected_status="SAT" if expect_sat else "UNSAT",
    )


def load_external_smtlib2_challenge(
    path_or_smt: str | Path,
    *,
    timeout_ms: int = 2500,
    bit_width: int = 64,
    family_label: str = "external_smt2",
) -> ChallengeBundle:
    """Loads an arbitrary external SMT-LIB2 benchmark file or text without template assumptions."""
    p = Path(path_or_smt)
    if p.exists() and p.is_file():
        smt = p.read_text(encoding="utf-8")
        tag = p.stem
    else:
        smt = str(path_or_smt)
        tag = "inline"

    # Strip comment lines to prevent accidental leakage
    lines = [ln for ln in smt.splitlines() if not ln.lstrip().startswith(";")]
    clean_smt = "\n".join(lines).strip()
    vars_found = [m.group(1) for m in _DECL_INT_RE.finditer(clean_smt)]
    total_asserts = sum(1 for ln in lines if ln.lstrip().startswith("(assert"))
    if not vars_found or total_asserts == 0:
        raise ValueError("External SMT-LIB2 benchmark must declare at least one Int var and assertion.")

    cid = _challenge_id(clean_smt, f"ext:{tag}")
    return ChallengeBundle(
        challenge_id=cid,
        family=family_label,
        nonce=0,
        smtlib2=clean_smt,
        variables=vars_found,
        bit_width=bit_width,
        timeout_ms=timeout_ms,
        total_assertions=total_asserts,
        expected_status="",
    )


@dataclass
class ProofChallengeMessage:
    """Pure-stdlib wire payload for Bittensor v11 HTTP + btauth/1 signed requests."""

    challenge_id: str = ""
    family: str = ""
    smtlib2: str = ""
    phase: str = "commit"  # "commit" | "reveal"
    commitment_hex: str = ""
    salt_hex: str = ""
    status: str = ""
    witness: dict[str, int] = field(default_factory=dict)
    unsat_core_indices: list[int] = field(default_factory=list)
    proof_digest: str = ""


# Backwards-compatible alias for existing tests/callers (no removed v10 bt.Synapse inheritance)
ProofChallengeSynapse = ProofChallengeMessage


def deserialize_result_dict(res: Any) -> dict[str, Any]:
    if isinstance(res, dict):
        return res
    return {
        "challenge_id": getattr(res, "challenge_id", ""),
        "status": getattr(res, "status", ""),
        "witness": getattr(res, "witness", {}) or {},
        "unsat_core_indices": getattr(res, "unsat_core_indices", []) or [],
        "proof_digest": getattr(res, "proof_digest", ""),
        "salt_hex": getattr(res, "salt_hex", ""),
        "commitment_hex": getattr(res, "commitment_hex", ""),
    }
