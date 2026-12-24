# Copyright 2026 Antigravity Clean-Room Contributors
# Licensed under the Apache License, Version 2.0

from __future__ import annotations

import hashlib
import math
import sys
from pathlib import Path

from hypothesis import given, settings, strategies as st

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from neurons.miner import ProofTensorMiner
from neurons.validator import run_localnet_epoch, run_localnet_http_epoch
from prooftensor.protocol import (
    ALL_FAMILIES,
    ProofChallengeSynapse,
    compute_commitment,
    generate_challenge,
    verify_commitment,
)
from prooftensor.redteam_bench import run_map_elites_redteam
from prooftensor.verifier import (
    compute_unsat_certificate_digest,
    solve_challenge_honest,
    verify_submission,
)
from prooftensor.yuma_engine import U16_MAX, YumaParams, run_yuma_epoch
from prooftensor.z3_incentive_proofs import run_all_proofs


def test_all_5_challenge_families_sat_and_unsat() -> None:
    for fam in ALL_FAMILIES:
        for expect_sat in (False, True):
            ch = generate_challenge(fam, nonce=1234, expect_sat=expect_sat)
            sol = solve_challenge_honest(ch)
            exp = "SAT" if expect_sat else "UNSAT"
            assert sol.status == exp, f"{fam} expected {exp}, got {sol.status}"
            hk = "5TestHotkey000000000000000000000000000000000001"
            salt = "ab" * 16
            core = sol.unsat_core_indices if sol.status == "UNSAT" else None
            com = compute_commitment(
                hk, ch.challenge_id, salt, sol.status, sol.witness, sol.proof_digest, core
            )
            vr = verify_submission(
                challenge=ch,
                hotkey_ss58=hk,
                commitment_hex=com,
                salt_hex=salt,
                status=sol.status,
                witness=sol.witness,
                unsat_core_indices=sol.unsat_core_indices,
                proof_sexpr=sol.proof_sexpr,
                proof_digest=sol.proof_digest,
                validator_measured_ms=sol.solve_ms,
            )
            assert vr.valid and vr.score > 0.0, f"{fam}/{exp} failed verify: {vr}"
            if not expect_sat:
                assert 0 < vr.core_size < ch.total_assertions
                assert vr.reason.startswith("UNSAT_CORE_VERIFIED:")


def test_verifier_rejects_forgery_wrong_witness_and_replay() -> None:
    ch = generate_challenge("amm_drain", nonce=99, expect_sat=True)
    sol = solve_challenge_honest(ch)
    hk = "5Honest0000000000000000000000000000000000000001"
    atk = "5Attack0000000000000000000000000000000000000002"
    salt = "cd" * 16
    com = compute_commitment(hk, ch.challenge_id, salt, sol.status, sol.witness, sol.proof_digest)

    # 1. Wrong hotkey stealing commitment
    vr_steal = verify_submission(
        challenge=ch,
        hotkey_ss58=atk,
        commitment_hex=com,
        salt_hex=salt,
        status=sol.status,
        witness=sol.witness,
        proof_digest=sol.proof_digest,
        validator_measured_ms=sol.solve_ms,
    )
    assert not vr_steal.valid and vr_steal.score == 0.0 and vr_steal.reason == "INVALID_COMMITMENT"

    # 2. Tampered witness
    bad_w = dict(sol.witness)
    bad_w["dy"] = 0
    bad_com = compute_commitment(hk, ch.challenge_id, salt, "SAT", bad_w, sol.proof_digest)
    vr_bad = verify_submission(
        challenge=ch,
        hotkey_ss58=hk,
        commitment_hex=bad_com,
        salt_hex=salt,
        status="SAT",
        witness=bad_w,
        proof_digest=sol.proof_digest,
        validator_measured_ms=sol.solve_ms,
    )
    assert not vr_bad.valid and vr_bad.score == 0.0

    # 3. Replay detection
    used: set[str] = set()
    vr1 = verify_submission(
        challenge=ch,
        hotkey_ss58=hk,
        commitment_hex=com,
        salt_hex=salt,
        status=sol.status,
        witness=sol.witness,
        proof_digest=sol.proof_digest,
        validator_measured_ms=sol.solve_ms,
        used_commitments=used,
    )
    vr2 = verify_submission(
        challenge=ch,
        hotkey_ss58=hk,
        commitment_hex=com,
        salt_hex=salt,
        status=sol.status,
        witness=sol.witness,
        proof_digest=sol.proof_digest,
        validator_measured_ms=sol.solve_ms,
        used_commitments=used,
    )
    assert vr1.valid and not vr2.valid and vr2.reason == "REPLAY_COMMITMENT"

    # 4. Commitment helper sanity
    assert verify_commitment(com, hk, ch.challenge_id, salt, sol.status, sol.witness, sol.proof_digest)
    assert not verify_commitment(com, hk, ch.challenge_id, "00" * 16, sol.status, sol.witness, sol.proof_digest)


def test_unsat_rejects_challenge_hash_forgery_and_bloated_core() -> None:
    ch = generate_challenge("reentrancy_guard", nonce=777, expect_sat=False)
    sol = solve_challenge_honest(ch)
    hk = "5ProofAuditor0000000000000000000000000000000001"
    salt = "ef" * 16

    # (a) Old-style challenge-text SHA-256 with empty core / missing proof tree
    old_hash = hashlib.sha256(
        f"PROOFTENSOR_UNSAT_CERT_V1:{ch.challenge_id}:{ch.smtlib2}".encode("utf-8")
    ).hexdigest()
    com_old = compute_commitment(hk, ch.challenge_id, salt, "UNSAT", {}, old_hash, [])
    vr_old = verify_submission(
        challenge=ch,
        hotkey_ss58=hk,
        commitment_hex=com_old,
        salt_hex=salt,
        status="UNSAT",
        unsat_core_indices=[],
        proof_sexpr="",
        proof_digest=old_hash,
        validator_measured_ms=10.0,
    )
    assert not vr_old.valid and vr_old.score == 0.0 and vr_old.reason == "EMPTY_UNSAT_CORE"

    # (b) Bloated core dumping ALL assertion indices including decoys
    all_idx = list(range(ch.total_assertions))
    bloat_proof = "(unit-resolution (asserted false))"
    bloat_dig = compute_unsat_certificate_digest(ch.challenge_id, all_idx, bloat_proof)
    com_bloat = compute_commitment(hk, ch.challenge_id, salt, "UNSAT", {}, bloat_dig, all_idx)
    vr_bloat = verify_submission(
        challenge=ch,
        hotkey_ss58=hk,
        commitment_hex=com_bloat,
        salt_hex=salt,
        status="UNSAT",
        unsat_core_indices=all_idx,
        proof_sexpr=bloat_proof,
        proof_digest=bloat_dig,
        validator_measured_ms=10.0,
    )
    assert not vr_bloat.valid and vr_bloat.score == 0.0 and vr_bloat.reason == "BLOATED_UNSAT_CORE"

    # (c) Subset core that is actually SAT (drop last index from true core)
    sat_subset = sol.unsat_core_indices[:-1]
    fake_proof = (
        "(mp "
        + " ".join(f"(asserted pt_a{i})" for i in sat_subset)
        + " false)"
    )
    sub_dig = compute_unsat_certificate_digest(ch.challenge_id, sat_subset, fake_proof)
    com_sub = compute_commitment(hk, ch.challenge_id, salt, "UNSAT", {}, sub_dig, sat_subset)
    vr_sub = verify_submission(
        challenge=ch,
        hotkey_ss58=hk,
        commitment_hex=com_sub,
        salt_hex=salt,
        status="UNSAT",
        unsat_core_indices=sat_subset,
        proof_sexpr=fake_proof,
        proof_digest=sub_dig,
        validator_measured_ms=10.0,
    )
    assert not vr_sub.valid and vr_sub.score == 0.0 and vr_sub.reason.startswith("CORE_NOT_UNSAT:")

    # (d) Unbalanced proof S-expression
    bad_sexpr = "((asserted false)"
    bad_dig = compute_unsat_certificate_digest(ch.challenge_id, sol.unsat_core_indices, bad_sexpr)
    com_unbal = compute_commitment(hk, ch.challenge_id, salt, "UNSAT", {}, bad_dig, sol.unsat_core_indices)
    vr_unbal = verify_submission(
        challenge=ch,
        hotkey_ss58=hk,
        commitment_hex=com_unbal,
        salt_hex=salt,
        status="UNSAT",
        unsat_core_indices=sol.unsat_core_indices,
        proof_sexpr=bad_sexpr,
        proof_digest=bad_dig,
        validator_measured_ms=10.0,
    )
    assert not vr_unbal.valid and vr_unbal.score == 0.0 and vr_unbal.reason == "UNBALANCED_PROOF_SEXPR"

    # (e) Balanced proof S-expression missing required pt_a{i} label
    miss_label_sexpr = "(unit-resolution (asserted false))"
    miss_dig = compute_unsat_certificate_digest(ch.challenge_id, sol.unsat_core_indices, miss_label_sexpr)
    com_miss = compute_commitment(hk, ch.challenge_id, salt, "UNSAT", {}, miss_dig, sol.unsat_core_indices)
    vr_miss = verify_submission(
        challenge=ch,
        hotkey_ss58=hk,
        commitment_hex=com_miss,
        salt_hex=salt,
        status="UNSAT",
        unsat_core_indices=sol.unsat_core_indices,
        proof_sexpr=miss_label_sexpr,
        proof_digest=miss_dig,
        validator_measured_ms=10.0,
    )
    assert not vr_miss.valid and vr_miss.score == 0.0 and vr_miss.reason.startswith("PROOF_MISSING_CORE_LABEL:")


def test_validator_ignores_miner_spoofed_solve_ms_and_rejects_invalid_latency() -> None:
    ch = generate_challenge("modular_arith", nonce=555, expect_sat=False)
    honest = ProofTensorMiner("5HonestLatency00000000000000000000000000000001", behavior="honest")
    spoofer = ProofTensorMiner("5SpoofLatency00000000000000000000000000000002", behavior="spoof_latency")

    c_h = honest.handle_commit(ch)
    r_h = honest.handle_reveal(ch.challenge_id)
    c_s = spoofer.handle_commit(ch)
    r_s = spoofer.handle_reveal(ch.challenge_id)
    assert r_s.get("solve_ms") == -9999.0  # malicious self-report present

    # When validator measures the same wall-clock RTT for both, scores must match identically!
    vr_h = verify_submission(
        challenge=ch,
        hotkey_ss58=honest.hotkey_ss58,
        commitment_hex=c_h["commitment_hex"],
        salt_hex=r_h["salt_hex"],
        status=r_h["status"],
        witness=r_h["witness"],
        unsat_core_indices=r_h["unsat_core_indices"],
        proof_sexpr=r_h["proof_sexpr"],
        proof_digest=r_h["proof_digest"],
        validator_measured_ms=120.0,
    )
    vr_s = verify_submission(
        challenge=ch,
        hotkey_ss58=spoofer.hotkey_ss58,
        commitment_hex=c_s["commitment_hex"],
        salt_hex=r_s["salt_hex"],
        status=r_s["status"],
        witness=r_s["witness"],
        unsat_core_indices=r_s["unsat_core_indices"],
        proof_sexpr=r_s["proof_sexpr"],
        proof_digest=r_s["proof_digest"],
        validator_measured_ms=120.0,
    )
    assert vr_h.valid and vr_s.valid and vr_h.score == vr_s.score

    # Direct invalid validator_measured_ms values must be strictly rejected
    for bad_ms in (-1.0, math.nan, math.inf, -math.inf, True, float(ch.timeout_ms * 11)):
        vr_bad = verify_submission(
            challenge=ch,
            hotkey_ss58=honest.hotkey_ss58,
            commitment_hex=c_h["commitment_hex"],
            salt_hex=r_h["salt_hex"],
            status=r_h["status"],
            witness=r_h["witness"],
            unsat_core_indices=r_h["unsat_core_indices"],
            proof_sexpr=r_h["proof_sexpr"],
            proof_digest=r_h["proof_digest"],
            validator_measured_ms=bad_ms,  # type: ignore[arg-type]
        )
        assert not vr_bad.valid and vr_bad.score == 0.0 and vr_bad.reason == "INVALID_MEASURED_LATENCY"


def test_verifier_rejects_malformed_witness_and_salt_inputs() -> None:
    ch = generate_challenge("amm_drain", nonce=321, expect_sat=True)
    sol = solve_challenge_honest(ch)
    hk = "5MalformedCheck0000000000000000000000000000001"
    good_salt = "12" * 16

    # Invalid salt formats
    for bad_salt in ("short", "zz" * 16, ""):
        assert not verify_commitment("aa" * 32, hk, ch.challenge_id, bad_salt, "SAT", sol.witness, sol.proof_digest)

    # Boolean witness value rejected
    bool_w = dict(sol.witness)
    bool_w["dx"] = True  # type: ignore[assignment]
    com_bool = compute_commitment(hk, ch.challenge_id, good_salt, "SAT", bool_w, sol.proof_digest)
    vr_bool = verify_submission(
        challenge=ch,
        hotkey_ss58=hk,
        commitment_hex=com_bool,
        salt_hex=good_salt,
        status="SAT",
        witness=bool_w,
        proof_digest=sol.proof_digest,
        validator_measured_ms=10.0,
    )
    assert not vr_bool.valid and vr_bool.score == 0.0

    # Oversized witness value rejected
    big_w = dict(sol.witness)
    big_w["x0"] = (1 << ch.bit_width) + 999
    com_big = compute_commitment(hk, ch.challenge_id, good_salt, "SAT", big_w, sol.proof_digest)
    vr_big = verify_submission(
        challenge=ch,
        hotkey_ss58=hk,
        commitment_hex=com_big,
        salt_hex=good_salt,
        status="SAT",
        witness=big_w,
        proof_digest=sol.proof_digest,
        validator_measured_ms=10.0,
    )
    assert not vr_big.valid and vr_big.score == 0.0 and vr_big.reason.startswith("WITNESS_OUT_OF_RANGE:")


def test_miner_synapse_handler_commit_reveal() -> None:
    miner = ProofTensorMiner("5SynapseMiner000000000000000000000000000000001", behavior="honest")
    for expect_sat in (False, True):
        ch = generate_challenge("vault_inflation", nonce=808, expect_sat=expect_sat)
        c_syn = miner.handle_synapse(
            ProofChallengeSynapse(
                challenge_id=ch.challenge_id,
                family=ch.family,
                smtlib2=ch.smtlib2,
                phase="commit",
            )
        )
        assert len(c_syn.commitment_hex) == 64
        r_syn = miner.handle_synapse(
            ProofChallengeSynapse(
                challenge_id=ch.challenge_id,
                family=ch.family,
                phase="reveal",
            )
        )
        vr = verify_submission(
            challenge=ch,
            hotkey_ss58=miner.hotkey_ss58,
            commitment_hex=c_syn.commitment_hex,
            salt_hex=r_syn.salt_hex,
            status=r_syn.status,
            witness=r_syn.witness,
            unsat_core_indices=r_syn.unsat_core_indices,
            proof_sexpr=r_syn.proof_sexpr,
            proof_digest=r_syn.proof_digest,
            validator_measured_ms=50.0,
        )
        assert vr.valid and vr.score > 0.0


def test_z3_six_incentive_theorems_all_unsat() -> None:
    certs = run_all_proofs()
    assert len(certs) == 6
    for c in certs:
        assert c.proved and c.result == "UNSAT", f"Theorem failed: {c.id} -> {c.detail}"


@settings(max_examples=200, deadline=None)
@given(
    stakes=st.lists(st.integers(min_value=0, max_value=10**7), min_size=1, max_size=6),
    n_min=st.integers(min_value=1, max_value=6),
    emission=st.integers(min_value=0, max_value=10**9),
    data=st.data(),
)
def test_yuma_fixed_point_conservation_fuzz(stakes, n_min, emission, data) -> None:
    n_val = len(stakes)
    weights = [
        data.draw(st.lists(st.integers(min_value=0, max_value=U16_MAX), min_size=n_min, max_size=n_min))
        for _ in range(n_val)
    ]
    bonds_prev = [
        data.draw(st.lists(st.integers(min_value=0, max_value=U16_MAX), min_size=n_min, max_size=n_min))
        for _ in range(n_val)
    ]
    out = run_yuma_epoch(stakes, weights, bonds_prev, total_emission=emission, params=YumaParams())
    assert out.conservation_ok
    assert out.total_distributed <= emission
    assert all(x >= 0 for x in out.incentives)
    assert all(x >= 0 for x in out.dividends)
    assert all(0 <= b <= U16_MAX for row in out.bonds_new for b in row)


def test_localnet_epoch_end_to_end() -> None:
    res = run_localnet_epoch(rounds=5)
    assert res["conservation_ok"]
    assert res["weights_u16"][0] == U16_MAX, f"Honest miner should win 100%, got {res['weights_u16']}"
    assert res["weights_u16"][1] == 0
    assert res["weights_u16"][2] == 0
    assert res["incentives"][0] > 0 and res["incentives"][1] == 0 and res["incentives"][2] == 0


def test_localnet_http_tcp_epoch_end_to_end() -> None:
    res = run_localnet_http_epoch(rounds=5)
    assert res["transport"] == "live_tcp_http_axon"
    assert res["conservation_ok"]
    assert res["weights_u16"] == [U16_MAX, 0, 0]
    assert res["incentives"][0] > 0 and res["incentives"][1] == 0 and res["incentives"][2] == 0
    for rlog in res["round_logs"]:
        if rlog["expected"] == "UNSAT":
            assert rlog["verdicts"][0].startswith("UNSAT_CORE_VERIFIED:")


def test_redteam_benchmark_cuts_attacker_roi() -> None:
    me = run_map_elites_redteam()
    assert me["grid_cells"] == 20
    # Under ProofTensor, sub-kappa cartels and lazy/replay miners cannot capture miner emission
    for cell in me["archive"]:
        assert cell["prooftensor"]["conservation_all_ok"]
        if cell["strategy"] in ("cartel_inflate", "lazy_replay", "weight_copy"):
            assert cell["prooftensor"]["atk_miner_share_pct"] == 0.0, f"Leak in {cell}"
