# Copyright 2026 Antigravity Clean-Room Contributors
# Licensed under the Apache License, Version 2.0

from __future__ import annotations

import sys
from pathlib import Path

from hypothesis import given, settings, strategies as st

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from neurons.validator import run_localnet_epoch
from prooftensor.protocol import (
    ALL_FAMILIES,
    compute_commitment,
    generate_challenge,
    verify_commitment,
)
from prooftensor.redteam_bench import run_map_elites_redteam
from prooftensor.verifier import solve_challenge_honest, verify_submission
from prooftensor.yuma_engine import U16_MAX, YumaParams, run_yuma_epoch
from prooftensor.z3_incentive_proofs import run_all_proofs


def test_all_5_challenge_families_sat_and_unsat() -> None:
    for fam in ALL_FAMILIES:
        for expect_sat in (False, True):
            ch = generate_challenge(fam, nonce=1234, expect_sat=expect_sat)
            status, witness, pdig, dt = solve_challenge_honest(ch)
            exp = "SAT" if expect_sat else "UNSAT"
            assert status == exp, f"{fam} expected {exp}, got {status}"
            hk = "5TestHotkey000000000000000000000000000000000001"
            salt = "ab" * 16
            com = compute_commitment(hk, ch.challenge_id, salt, status, witness, pdig)
            vr = verify_submission(
                challenge=ch,
                hotkey_ss58=hk,
                commitment_hex=com,
                salt_hex=salt,
                status=status,
                witness=witness,
                proof_digest=pdig,
                solve_ms=dt,
            )
            assert vr.valid and vr.score > 0.0, f"{fam}/{exp} failed verify: {vr}"


def test_verifier_rejects_forgery_wrong_witness_and_replay() -> None:
    ch = generate_challenge("amm_drain", nonce=99, expect_sat=True)
    status, witness, pdig, dt = solve_challenge_honest(ch)
    hk = "5Honest0000000000000000000000000000000000000001"
    atk = "5Attack0000000000000000000000000000000000000002"
    salt = "cd" * 16
    com = compute_commitment(hk, ch.challenge_id, salt, status, witness, pdig)

    # 1. Wrong hotkey stealing commitment
    vr_steal = verify_submission(
        challenge=ch, hotkey_ss58=atk, commitment_hex=com, salt_hex=salt,
        status=status, witness=witness, proof_digest=pdig, solve_ms=dt,
    )
    assert not vr_steal.valid and vr_steal.score == 0.0 and vr_steal.reason == "INVALID_COMMITMENT"

    # 2. Tampered witness
    bad_w = dict(witness)
    bad_w["dy"] = 0
    bad_com = compute_commitment(hk, ch.challenge_id, salt, "SAT", bad_w, pdig)
    vr_bad = verify_submission(
        challenge=ch, hotkey_ss58=hk, commitment_hex=bad_com, salt_hex=salt,
        status="SAT", witness=bad_w, proof_digest=pdig, solve_ms=dt,
    )
    assert not vr_bad.valid and vr_bad.score == 0.0

    # 3. Replay detection
    used: set[str] = set()
    vr1 = verify_submission(
        challenge=ch, hotkey_ss58=hk, commitment_hex=com, salt_hex=salt,
        status=status, witness=witness, proof_digest=pdig, solve_ms=dt, used_commitments=used,
    )
    vr2 = verify_submission(
        challenge=ch, hotkey_ss58=hk, commitment_hex=com, salt_hex=salt,
        status=status, witness=witness, proof_digest=pdig, solve_ms=dt, used_commitments=used,
    )
    assert vr1.valid and not vr2.valid and vr2.reason == "REPLAY_COMMITMENT"

    # 4. Commitment helper sanity
    assert verify_commitment(com, hk, ch.challenge_id, salt, status, witness, pdig)
    assert not verify_commitment(com, hk, ch.challenge_id, "00" * 16, status, witness, pdig)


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


def test_redteam_benchmark_cuts_attacker_roi() -> None:
    me = run_map_elites_redteam()
    assert me["grid_cells"] == 20
    # Under ProofTensor, sub-kappa cartels and lazy/replay miners cannot capture miner emission
    for cell in me["archive"]:
        assert cell["prooftensor"]["conservation_all_ok"]
        if cell["strategy"] in ("cartel_inflate", "lazy_replay", "weight_copy"):
            assert cell["prooftensor"]["atk_miner_share_pct"] == 0.0, f"Leak in {cell}"
