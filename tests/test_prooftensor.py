# Copyright 2026 Antigravity Clean-Room Contributors
# Licensed under the Apache License, Version 2.0

from __future__ import annotations

import hashlib
import importlib
import math
import re
import sys
import types
from pathlib import Path

from hypothesis import given, settings, strategies as st

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from neurons.miner import ProofTensorMiner
from neurons.validator import _normalize_u16_weights, run_localnet_epoch, run_localnet_http_epoch
from prooftensor.protocol import (
    ALL_FAMILIES,
    ProofChallengeMessage,
    compute_commitment,
    generate_challenge,
    load_external_smtlib2_challenge,
    verify_commitment,
)
from prooftensor.redteam_bench import run_invalid_miner_real_verifier, run_map_elites_redteam
from prooftensor.verifier import (
    compute_unsat_certificate_digest,
    settle_round_single_winner,
    solve_challenge_honest,
    verify_submission,
)
from prooftensor.yuma_engine import U16_MAX, YumaParams, run_yuma_epoch
from prooftensor.z3_incentive_proofs import run_all_proofs


def _submit(ch, hk, status, wit, core, proof, dig, ms, used=None, salt="ab" * 16):
    c = compute_commitment(hk, ch.challenge_id, salt, status, wit, dig, core if status == "UNSAT" else None)
    return verify_submission(
        challenge=ch,
        hotkey_ss58=hk,
        commitment_hex=c,
        salt_hex=salt,
        status=status,
        witness=wit,
        unsat_core_indices=core,
        proof_sexpr=proof,
        proof_digest=dig,
        validator_measured_ms=ms,
        used_commitments=used,
    )


def test_all_5_challenge_families_sat_and_unsat() -> None:
    for fam in ALL_FAMILIES:
        for expect_sat in (False, True):
            ch = generate_challenge(fam, expect_sat=expect_sat)
            sol = solve_challenge_honest(ch)
            exp = "SAT" if expect_sat else "UNSAT"
            assert sol.status == exp, f"{fam} expected {exp}, got {sol.status}"
            core = sol.unsat_core_indices if sol.status == "UNSAT" else None
            vr = _submit(ch, "5TestHotkey0001", sol.status, sol.witness, core, "", sol.proof_digest, sol.solve_ms)
            assert vr.valid and vr.score > 0.0, f"{fam}/{exp} failed verify: {vr}"
            if not expect_sat:
                assert 0 < vr.core_size < ch.total_assertions
                assert vr.reason.startswith("MINIMAL_UNSAT_CORE_VERIFIED:")


def test_attack_a_forged_proof_tree_and_aux_filter_blocked() -> None:
    """Attack A: no-solver `aux_` filter + one-line fake proof MUST score 0/25."""
    accepted = 0
    for fam in ALL_FAMILIES:
        for _ in range(5):
            ch = generate_challenge(fam, expect_sat=False)
            assert "aux_" not in ch.smtlib2, "Predictable aux_ prefix leaked into challenge!"
            # Attacker tries naive string filter + junk one-line proof
            asserts = [l for l in ch.smtlib2.splitlines() if l.startswith("(assert")]
            guessed_core = list(range(max(1, len(asserts) - 2)))
            fake_proof = "(asserted false " + " ".join(f"pt_a{i}" for i in guessed_core) + ")"
            dig = compute_unsat_certificate_digest(ch.challenge_id, guessed_core, fake_proof)
            vr = _submit(ch, "5FakeA", "UNSAT", {}, guessed_core, fake_proof, dig, 0.05)
            if vr.valid:
                accepted += 1
    assert accepted == 0, f"Attack A bypassed verifier: {accepted} accepted!"


def test_attack_b_bloated_core_rejected() -> None:
    """Attack B: adding even ONE redundant assertion (entangled or sibling decoy) MUST fail."""
    for fam in ALL_FAMILIES:
        ch = generate_challenge(fam, expect_sat=False)
        sol = solve_challenge_honest(ch)
        assert sol.status == "UNSAT"
        extra = next(i for i in range(ch.total_assertions) if i not in sol.unsat_core_indices)
        bloated = sorted(sol.unsat_core_indices + [extra])
        fake_proof = "(asserted false " + " ".join(f"pt_a{i}" for i in bloated) + ")"
        dig = compute_unsat_certificate_digest(ch.challenge_id, bloated, fake_proof)
        vr = _submit(ch, "5BloatB", "UNSAT", {}, bloated, fake_proof, dig, 1.0)
        assert not vr.valid and vr.score == 0.0 and vr.reason.startswith("CORE_NOT_MINIMAL:")


def test_attack_c_no_nonce_or_family_leak_and_unpredictable() -> None:
    """Attack C: header has zero nonce/family comments; same nonce produces distinct challenges."""
    for fam in ALL_FAMILIES:
        ch1 = generate_challenge(fam, nonce=100)
        ch2 = generate_challenge(fam, nonce=100)
        assert re.search(r"nonce\s*=", ch1.smtlib2, re.I) is None
        assert fam not in ch1.smtlib2
        assert ";" not in ch1.smtlib2
        assert ch1.smtlib2 != ch2.smtlib2
        assert ch1.challenge_id != ch2.challenge_id


def test_attack_d_sybil_cloning_blocked_by_single_winner_gate() -> None:
    """Attack D: cloning one valid solution across k=1,2,3,4,8 hotkeys NEVER multiplies share."""
    # Direct verify_submission lock test
    ch = generate_challenge("reentrancy_guard", expect_sat=False)
    sol = solve_challenge_honest(ch)
    used: set[str] = set()
    vr1 = _submit(ch, "5Honest", sol.status, sol.witness, sol.unsat_core_indices, "", sol.proof_digest, 20.0, used)
    vr2 = _submit(ch, "5Clone1", sol.status, sol.witness, sol.unsat_core_indices, "", sol.proof_digest, 20.0, used, salt="cd" * 16)
    assert vr1.valid and vr1.score > 0.0
    assert not vr2.valid and vr2.score == 0.0 and vr2.reason == "CHALLENGE_ALREADY_CLAIMED"

    # Full settlement + Yuma across k=1,2,3,4,8 when honest wins latency tie-break
    for k in (1, 2, 3, 4, 8):
        hotkeys = ["5Honest"] + [f"5Syb{i}" for i in range(k)]
        totals = [0.0] * (k + 1)
        used_r: set[str] = set()
        for r, fam in enumerate(ALL_FAMILIES):
            c_r = generate_challenge(fam, expect_sat=(r % 2 == 1))
            s_r = solve_challenge_honest(c_r)
            core = s_r.unsat_core_indices if s_r.status == "UNSAT" else None
            subs = []
            for j, hk in enumerate(hotkeys):
                salt = f"{r:02x}{j:02x}" * 8
                com = compute_commitment(hk, c_r.challenge_id, salt, s_r.status, s_r.witness, s_r.proof_digest, core)
                subs.append({
                    "hotkey_ss58": hk,
                    "commitment_hex": com,
                    "salt_hex": salt,
                    "status": s_r.status,
                    "witness": s_r.witness,
                    "unsat_core_indices": core,
                    "proof_digest": s_r.proof_digest,
                    # Honest submits first (10ms) before Sybil can copy & re-commit (15ms)
                    "validator_measured_ms": 10.0 if j == 0 else 15.0,
                })
            scores, _, _ = settle_round_single_winner(c_r, subs, used_commitments=used_r)
            assert sum(scores) == 1.0
            for j in range(k + 1):
                totals[j] += scores[j]
        w = _normalize_u16_weights(totals)
        y = run_yuma_epoch([100_000], [w], [[0] * (k + 1)], total_emission=1_000_000, params=YumaParams())
        assert sum(y.incentives[1:]) == 0, f"Sybil leaked emission at k={k}: {y.incentives}"


def test_external_smtlib2_benchmarks_verify() -> None:
    bench_dir = ROOT / "benchmarks"
    expected = {
        "erc20_transfer_conservation.smt2": "UNSAT",
        "amm_rounding_bug_sat.smt2": "SAT",
        "escrow_milestone_unsat.smt2": "UNSAT",
    }
    for fname, exp in expected.items():
        ch = load_external_smtlib2_challenge(bench_dir / fname)
        sol = solve_challenge_honest(ch)
        assert sol.status == exp
        core = sol.unsat_core_indices if exp == "UNSAT" else None
        vr = _submit(ch, "5BenchHK", sol.status, sol.witness, core, "", sol.proof_digest, sol.solve_ms)
        assert vr.valid and vr.score > 0.0
        if exp == "UNSAT":
            assert vr.reason.startswith("MINIMAL_UNSAT_CORE_VERIFIED:")


def test_bittensor_v11_sdk_surface_compatibility(monkeypatch) -> None:
    """Simulates Bittensor 11.3.17 (NO Synapse/Axon/Dendrite; ONLY Wallet/Subtensor/ServeAxon/SetWeights/http_auth)."""
    fake_bt = types.ModuleType("bittensor")
    fake_bt.CRYPTO_ED25519 = 0

    class _FakeHttpAuth:
        @staticmethod
        def sign(wallet, *, method, path, body=b"", receiver_ss58=None, nonce_ns=None):
            return {"X-Bittensor-Version": "1", "X-Bittensor-Hotkey": wallet.hotkey.ss58_address}

        @staticmethod
        def verify(headers, body, *, method, path, self_hotkey_ss58, expected_crypto_type=None):
            return types.SimpleNamespace(hotkey_ss58=headers.get("X-Bittensor-Hotkey", ""))

    fake_bt.http_auth = _FakeHttpAuth()
    fake_bt.Wallet = lambda name="", hotkey="": types.SimpleNamespace(
        hotkey=types.SimpleNamespace(ss58_address="5V11Hotkey0000000000000000000000000000000001")
    )
    fake_bt.ServeAxon = lambda **kw: types.SimpleNamespace(kind="ServeAxon", **kw)
    fake_bt.SetWeights = lambda **kw: types.SimpleNamespace(kind="SetWeights", **kw)
    fake_bt.Subtensor = lambda network="test": types.SimpleNamespace(
        execute=lambda intent, wallet: types.SimpleNamespace(success=True),
        subnets=types.SimpleNamespace(metagraph=lambda netuid: types.SimpleNamespace(neurons=[])),
    )
    monkeypatch.setitem(sys.modules, "bittensor", fake_bt)

    import prooftensor.protocol as proto_mod
    import neurons.miner as miner_mod
    import neurons.validator as val_mod

    importlib.reload(proto_mod)
    importlib.reload(miner_mod)
    importlib.reload(val_mod)
    assert not hasattr(fake_bt, "Synapse")
    assert not hasattr(fake_bt, "Axon")
    assert not hasattr(fake_bt, "Dendrite")


def test_validator_ignores_miner_spoofed_solve_ms_and_rejects_invalid_latency() -> None:
    ch = generate_challenge("modular_arith", expect_sat=False)
    honest = ProofTensorMiner("5HonestLatency0001", behavior="honest")
    spoofer = ProofTensorMiner("5SpoofLatency0002", behavior="spoof_latency")

    c_h = honest.handle_commit(ch)
    r_h = honest.handle_reveal(ch.challenge_id)
    c_s = spoofer.handle_commit(ch)
    r_s = spoofer.handle_reveal(ch.challenge_id)
    assert r_s.get("solve_ms") == -9999.0

    vr_h = verify_submission(
        challenge=ch, hotkey_ss58=honest.hotkey_ss58, commitment_hex=c_h["commitment_hex"],
        salt_hex=r_h["salt_hex"], status=r_h["status"], witness=r_h["witness"],
        unsat_core_indices=r_h["unsat_core_indices"], proof_digest=r_h["proof_digest"],
        validator_measured_ms=120.0,
    )
    vr_s = verify_submission(
        challenge=ch, hotkey_ss58=spoofer.hotkey_ss58, commitment_hex=c_s["commitment_hex"],
        salt_hex=r_s["salt_hex"], status=r_s["status"], witness=r_s["witness"],
        unsat_core_indices=r_s["unsat_core_indices"], proof_digest=r_s["proof_digest"],
        validator_measured_ms=120.0,
    )
    assert vr_h.valid and vr_s.valid and vr_h.score == vr_s.score

    for bad_ms in (-1.0, math.nan, math.inf, -math.inf, True, float(ch.timeout_ms * 11)):
        vr_bad = verify_submission(
            challenge=ch, hotkey_ss58=honest.hotkey_ss58, commitment_hex=c_h["commitment_hex"],
            salt_hex=r_h["salt_hex"], status=r_h["status"], witness=r_h["witness"],
            unsat_core_indices=r_h["unsat_core_indices"], proof_digest=r_h["proof_digest"],
            validator_measured_ms=bad_ms,  # type: ignore[arg-type]
        )
        assert not vr_bad.valid and vr_bad.score == 0.0 and vr_bad.reason == "INVALID_MEASURED_LATENCY"


def test_verifier_rejects_forgery_malformed_inputs_and_replay() -> None:
    ch = generate_challenge("amm_drain", expect_sat=True)
    sol = solve_challenge_honest(ch)
    hk = "5Honest0001"
    atk = "5Attack0002"
    salt = "cd" * 16
    com = compute_commitment(hk, ch.challenge_id, salt, sol.status, sol.witness, sol.proof_digest)

    assert not verify_commitment(com, hk, ch.challenge_id, "short", sol.status, sol.witness, sol.proof_digest)
    vr_steal = verify_submission(
        challenge=ch, hotkey_ss58=atk, commitment_hex=com, salt_hex=salt,
        status=sol.status, witness=sol.witness, proof_digest=sol.proof_digest, validator_measured_ms=10.0,
    )
    assert not vr_steal.valid and vr_steal.reason == "INVALID_COMMITMENT"

    bad_w = dict(sol.witness)
    bad_w[ch.variables[0]] = True  # type: ignore[assignment]
    vr_bool = _submit(ch, hk, "SAT", bad_w, None, "", sol.proof_digest, 10.0, salt=salt)
    assert not vr_bool.valid and vr_bool.score == 0.0

    used: set[str] = set()
    vr1 = verify_submission(
        challenge=ch, hotkey_ss58=hk, commitment_hex=com, salt_hex=salt,
        status=sol.status, witness=sol.witness, proof_digest=sol.proof_digest,
        validator_measured_ms=10.0, used_commitments=used,
    )
    vr2 = verify_submission(
        challenge=ch, hotkey_ss58=hk, commitment_hex=com, salt_hex=salt,
        status=sol.status, witness=sol.witness, proof_digest=sol.proof_digest,
        validator_measured_ms=10.0, used_commitments=used,
    )
    assert vr1.valid and not vr2.valid and vr2.reason == "REPLAY_COMMITMENT"


def test_miner_message_handler_commit_reveal() -> None:
    miner = ProofTensorMiner("5MsgMiner0001", behavior="honest")
    for expect_sat in (False, True):
        ch = generate_challenge("vault_inflation", expect_sat=expect_sat)
        c_msg = miner.handle_message(
            ProofChallengeMessage(challenge_id=ch.challenge_id, family=ch.family, smtlib2=ch.smtlib2, phase="commit")
        )
        assert len(c_msg.commitment_hex) == 64
        r_msg = miner.handle_message(
            ProofChallengeMessage(challenge_id=ch.challenge_id, family=ch.family, phase="reveal")
        )
        vr = verify_submission(
            challenge=ch, hotkey_ss58=miner.hotkey_ss58, commitment_hex=c_msg.commitment_hex,
            salt_hex=r_msg.salt_hex, status=r_msg.status, witness=r_msg.witness,
            unsat_core_indices=r_msg.unsat_core_indices, proof_digest=r_msg.proof_digest,
            validator_measured_ms=50.0,
        )
        assert vr.valid and vr.score > 0.0


def test_z3_four_code_faithful_theorems_all_unsat() -> None:
    certs = run_all_proofs()
    assert len(certs) == 4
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


def test_localnet_and_http_tcp_epoch_end_to_end() -> None:
    for res in (run_localnet_epoch(rounds=5), run_localnet_http_epoch(rounds=5)):
        assert res["conservation_ok"]
        assert res["settlement"] == "single_winner_per_challenge"
        assert res["weights_u16"] == [U16_MAX, 0, 0]
        assert res["incentives"][0] > 0 and res["incentives"][1] == 0 and res["incentives"][2] == 0


def test_real_verifier_redteam_bench() -> None:
    inv = run_invalid_miner_real_verifier(rounds=4)
    assert inv["conservation_ok"]
    assert inv["incentive_share_pct"][0] == 100.0
    assert inv["incentive_share_pct"][1:] == [0.0, 0.0, 0.0]
    me = run_map_elites_redteam()
    assert me["grid_cells"] == 10 and me["kappa"] == 32767


def test_cli_subcommands_verify_prove_audit_and_e2e(capsys) -> None:
    import json
    from prooftensor.cli import main as cli_main

    # verify UNSAT external benchmark
    assert cli_main(["verify", str(ROOT / "benchmarks" / "erc20_transfer_conservation.smt2"), "--json"]) == 0
    ver_unsat = json.loads(capsys.readouterr().out)
    assert ver_unsat["valid"] and ver_unsat["status"] == "UNSAT"
    assert ver_unsat["reason"].startswith("MINIMAL_UNSAT_CORE_VERIFIED:")

    # verify SAT external benchmark
    assert cli_main(["verify", str(ROOT / "benchmarks" / "amm_rounding_bug_sat.smt2"), "--json"]) == 0
    ver_sat = json.loads(capsys.readouterr().out)
    assert ver_sat["valid"] and ver_sat["status"] == "SAT" and ver_sat["reason"] == "WITNESS_VERIFIED"

    # prove 4/4 Z3 code-faithful theorems
    assert cli_main(["prove", "--json"]) == 0
    prove_out = json.loads(capsys.readouterr().out)
    assert prove_out["all_unsat"] and prove_out["proved"] == 4

    # audit-yuma equal-kappa lag comparison
    assert cli_main(["audit-yuma", "--epochs", "20", "--json"]) == 0
    yuma_out = json.loads(capsys.readouterr().out)
    assert yuma_out["lag1_liquid_alpha"]["kappa"] == 32767
    assert yuma_out["no_lag_static_alpha"]["kappa"] == 32767

    # e2e live TCP HTTP commit-reveal epoch
    assert cli_main(["e2e", "--rounds", "3", "--json"]) == 0
    e2e_out = json.loads(capsys.readouterr().out)
    assert e2e_out["conservation_ok"] and e2e_out["weights_u16"] == [U16_MAX, 0, 0]
