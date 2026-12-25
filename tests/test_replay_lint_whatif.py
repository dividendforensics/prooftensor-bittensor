# Copyright 2026 Antigravity Clean-Room Contributors
# Licensed under the Apache License, Version 2.0

from __future__ import annotations

import copy
import json
import struct
from pathlib import Path

import pytest

from prooftensor import __version__
from prooftensor.chain_reader import (
    _read_compact,
    decode_i16,
    decode_u8,
    decode_u16,
    decode_u64,
    decode_vec_pairs_u16,
    load_snapshot,
)
from prooftensor.cli import main as cli_main
from prooftensor.linter import lint_snapshot
from prooftensor.replay import replay_snapshot
from prooftensor.subtensor_rpc import pubkey_to_ss58, ss58_to_pubkey
from prooftensor.whatif import parse_override_pairs, run_whatif

ROOT = Path(__file__).resolve().parent.parent
EPOCH_DIR = ROOT / "tests" / "fixtures" / "epochs"
WHATIF_DIR = ROOT / "tests" / "fixtures" / "whatif"


def _fixture_files() -> list[Path]:
    return sorted(EPOCH_DIR.glob("sn*.json"))


# ---------------------------------------------------------------------------
# 1. Fixture presence & real mainnet replay accuracy (single + multi-mech + Null)
# ---------------------------------------------------------------------------

def test_real_mainnet_fixtures_present() -> None:
    files = _fixture_files()
    assert len(files) >= 12, f"Expected >= 12 real mainnet epoch fixtures, found {len(files)}"


def test_all_single_mech_fixtures_replay_within_001_pct() -> None:
    checked = 0
    for f in _fixture_files():
        snap = load_snapshot(f)
        if snap["mechanism_count"] != 1:
            continue
        res = replay_snapshot(snap)
        checked += 1
        assert res.max_div_err_pct < 0.01, (
            f"SN{res.netuid}@{res.epoch_block} exceeded 0.01%: {res.max_div_err_pct:.5f}%"
        )
    assert checked >= 11


def test_multi_mech_fixture_sn44_replays_within_001_pct() -> None:
    sn44_files = sorted(EPOCH_DIR.glob("sn44_*.json"))
    assert sn44_files, "SN44 multi-mechanism fixture missing"
    snap = load_snapshot(sn44_files[0])
    assert snap["mechanism_count"] >= 2
    res = replay_snapshot(snap)
    assert res.max_div_err_pct < 0.01, f"SN44 multi-mech err: {res.max_div_err_pct:.5f}%"
    assert res.within_001_pct is True


def test_historical_block_fixtures_present_and_accurate() -> None:
    sn2_files = sorted(EPOCH_DIR.glob("sn2_*.json"))
    sn4_files = sorted(EPOCH_DIR.glob("sn4_*.json"))
    assert len(sn2_files) >= 2 and len(sn4_files) >= 2
    for f in sn2_files + sn4_files:
        res = replay_snapshot(load_snapshot(f))
        assert res.within_001_pct is True


def test_mutation_breaks_replay_accuracy() -> None:
    """Proves tests genuinely verify chain math: flipping Yuma3 on SN2 breaks accuracy."""
    sn2 = load_snapshot(sorted(EPOCH_DIR.glob("sn2_*.json"))[-1])
    good = replay_snapshot(sn2)
    mutated = replay_snapshot(sn2, overrides={"yuma3_on": False})
    assert good.max_div_err_pct < 0.01
    assert mutated.max_div_err_pct > 1.0


def test_incentive_error_without_renorm_distortion() -> None:
    sn8 = load_snapshot(sorted(EPOCH_DIR.glob("sn8_*.json"))[0])
    res = replay_snapshot(sn8)
    assert res.max_div_err_pct < 0.01
    assert res.max_inc_err_pct < 0.01, f"SN8 max_inc_err={res.max_inc_err_pct:.5f}%"


# ---------------------------------------------------------------------------
# 2. All 7 chain-grounded linter rules
# ---------------------------------------------------------------------------

def test_linter_detects_real_mainnet_inactive_configs() -> None:
    sn74 = load_snapshot(sorted(EPOCH_DIR.glob("sn74_*.json"))[0])
    sn111 = load_snapshot(sorted(EPOCH_DIR.glob("sn111_*.json"))[0])
    sn44 = load_snapshot(sorted(EPOCH_DIR.glob("sn44_*.json"))[0])
    sn57 = load_snapshot(sorted(EPOCH_DIR.glob("sn57_*.json"))[0])
    sn2 = load_snapshot(sorted(EPOCH_DIR.glob("sn2_*.json"))[-1])

    r74 = {f.rule_id for f in lint_snapshot(sn74).findings}
    r111 = {f.rule_id for f in lint_snapshot(sn111).findings}
    r44 = {f.rule_id for f in lint_snapshot(sn44).findings}
    r57 = {f.rule_id for f in lint_snapshot(sn57).findings}
    r2 = {f.rule_id for f in lint_snapshot(sn2).findings}

    assert "LA_WITHOUT_YUMA3" in r74
    assert "LA_WITHOUT_YUMA3" in r111
    assert "CR_DISABLED" in r74
    assert "ZERO_EMISSION_MECHANISM" in r44
    assert "NULL_CONSENSUS_WITH_YUMA_FLAGS" in r57
    assert "BONDS_PENALTY_MAX_PREV_CONSENSUS" in r2
    assert "LA_WITHOUT_YUMA3" not in r2


def test_linter_low_kappa_and_degenerate_alpha_rules() -> None:
    base = copy.deepcopy(load_snapshot(sorted(EPOCH_DIR.glob("sn2_*.json"))[-1]))
    base["params"]["kappa"] = 20000
    base["params"]["alpha_values"] = [60000, 40000]
    base["params"]["alpha_sigmoid_steepness"] = 0
    rules = {f.rule_id for f in lint_snapshot(base).findings}
    assert "LOW_KAPPA" in rules
    assert "DEGENERATE_ALPHA_RANGE" in rules


def test_linter_null_does_not_double_report_yuma_only_rules() -> None:
    sn57 = copy.deepcopy(load_snapshot(sorted(EPOCH_DIR.glob("sn57_*.json"))[0]))
    sn57["params"]["liquid_alpha_on"] = True
    sn57["params"]["yuma3_on"] = False
    rules = {f.rule_id for f in lint_snapshot(sn57).findings}
    assert "NULL_CONSENSUS_WITH_YUMA_FLAGS" in rules
    assert "LA_WITHOUT_YUMA3" not in rules
    assert "DEGENERATE_ALPHA_RANGE" not in rules


# ---------------------------------------------------------------------------
# 3. `whatif` correctness: Null, multi-mech, warmup exclusion & lag decay
# ---------------------------------------------------------------------------

def test_whatif_handles_null_consensus_zero_drift() -> None:
    sn57 = load_snapshot(sorted(EPOCH_DIR.glob("sn57_*.json"))[0])
    res = run_whatif([sn57], {})
    assert res["baseline_multi_epoch_drift"]["max_div_err_pp"] < 0.01


def test_whatif_handles_multi_mechanism_zero_drift() -> None:
    sn44 = load_snapshot(sorted(EPOCH_DIR.glob("sn44_*.json"))[0])
    res = run_whatif([sn44], {})
    assert res["baseline_multi_epoch_drift"]["max_div_err_pp"] < 0.01


def test_whatif_override_and_copier_warmup_exclusion() -> None:
    sn74_dir = WHATIF_DIR / "sn74"
    epochs = [load_snapshot(p) for p in sorted(sn74_dir.glob("*.json"))]
    res = run_whatif(
        epochs,
        parse_override_pairs(["yuma3_enabled=true"]),
        add_copier=True,
        copier_stake_frac=0.10,
        copier_lags=(0, 1, 2, 3),
    )
    assert res["baseline_multi_epoch_drift"]["max_div_err_pp"] < 0.1
    assert len(res["virtual_copier_sweep"]) == 4
    assert res["warmup_epochs_excluded"] == 3
    assert "fixed" in res["assumption"].lower()


def test_whatif_volatile_sn28_copier_lag_decay() -> None:
    sn28_dir = WHATIF_DIR / "sn28"
    if not sn28_dir.exists() or len(list(sn28_dir.glob("*.json"))) < 6:
        pytest.skip("SN28 volatile fixtures not fetched yet")
    epochs = [load_snapshot(p) for p in sorted(sn28_dir.glob("*.json"))]
    res = run_whatif(
        epochs,
        {"yuma3_on": True},
        add_copier=True,
        copier_stake_frac=0.10,
        copier_lags=(0, 1, 2, 3),
    )
    assert res["mean_miner_turnover_l1_half"] >= 0.05
    rois = {c["lag_epochs"]: c["roi_per_stake"] for c in res["virtual_copier_sweep"]}
    assert rois[0] > rois[3], f"Expected same-epoch lag=0 to beat lag=3 on volatile SN28, got {rois}"


@pytest.mark.parametrize(
    "bad_args",
    [
        ["kappa"],
        ["unknown_param=1"],
        ["yuma3_enabled=maybe"],
        ["kappa=not_an_int"],
        ["kappa=-1"],
        ["kappa=70000"],
        ["bonds_penalty=65536"],
        ["bonds_moving_average=1000001"],
    ],
)
def test_parse_override_pairs_rejects_invalid_inputs(bad_args: list[str]) -> None:
    with pytest.raises(ValueError):
        parse_override_pairs(bad_args)


def test_whatif_rejects_invalid_copier_stake_frac() -> None:
    sn2 = load_snapshot(sorted(EPOCH_DIR.glob("sn2_*.json"))[-1])
    for bad in (0.0, -0.1, 1.0, 1.5):
        with pytest.raises(ValueError):
            run_whatif([sn2], {}, add_copier=True, copier_stake_frac=bad)


# ---------------------------------------------------------------------------
# 4. Pure-Python SCALE decoder & SS58 roundtrip unit tests
# ---------------------------------------------------------------------------

def test_scale_compact_modes_0_to_3() -> None:
    assert _read_compact(bytes([42 << 2])) == (42, 1)
    b1 = struct.pack("<H", (500 << 2) | 1)
    assert _read_compact(b1) == (500, 2)
    b2 = struct.pack("<I", (100_000 << 2) | 2)
    assert _read_compact(b2) == (100_000, 4)
    val3 = 1 << 40
    b3 = bytes([((6 - 4) << 2) | 3]) + val3.to_bytes(6, "little")
    assert _read_compact(b3) == (val3, 7)


def test_scale_primitive_decoders() -> None:
    assert decode_u8("0x01") == 1
    assert decode_u16("0xffff") == 65535
    assert decode_i16(struct.pack("<h", -250).hex()) == -250
    assert decode_u64(struct.pack("<Q", 9_792_105).hex()) == 9_792_105
    enc = bytes([2 << 2]) + struct.pack("<HHHH", 3, 500, 7, 1200)
    assert decode_vec_pairs_u16("0x" + enc.hex()) == [[3, 500], [7, 1200]]


def test_ss58_roundtrip_and_checksum_validation() -> None:
    pk = bytes(range(32))
    addr = pubkey_to_ss58(pk, prefix=42)
    assert ss58_to_pubkey(addr) == pk
    with pytest.raises(ValueError):
        ss58_to_pubkey(addr[:-1] + ("A" if addr[-1] != "A" else "B"))


# ---------------------------------------------------------------------------
# 5. CLI integration, version, and clean error exit codes
# ---------------------------------------------------------------------------

def test_cli_version_and_help(capsys) -> None:
    assert cli_main(["--version"]) == 0
    out = capsys.readouterr().out.strip()
    assert f"prooftensor {__version__}" == out
    assert cli_main(["--help"]) == 0


def test_cli_replay_lint_whatif_and_clean_errors(capsys) -> None:
    sn2_path = sorted(EPOCH_DIR.glob("sn2_*.json"))[-1]
    sn74_path = sorted(EPOCH_DIR.glob("sn74_*.json"))[0]
    sn74_wi = WHATIF_DIR / "sn74"

    assert cli_main(["replay", "--from-snapshot", str(sn2_path), "--json"]) == 0
    rep = json.loads(capsys.readouterr().out)
    assert rep["netuid"] == 2 and rep["within_001_pct"] is True

    assert cli_main(["lint", "--from-snapshot", str(sn74_path), "--json"]) == 0
    lint = json.loads(capsys.readouterr().out)
    assert any(f["rule_id"] == "LA_WITHOUT_YUMA3" for f in lint["findings"])

    assert cli_main([
        "whatif",
        "--from-snapshots", str(sn74_wi),
        "--set", "yuma3_enabled=true",
        "--add-copier",
        "--json",
    ]) == 0
    wi = json.loads(capsys.readouterr().out)
    assert wi["netuid"] == 74
    assert len(wi["virtual_copier_sweep"]) == 4
    assert wi["warmup_epochs_excluded"] == 3

    # Bad path & netuid 0 return exit code 1 cleanly without unhandled Traceback
    assert cli_main(["replay", "--from-snapshot", "nonexistent_file_xyz.json"]) == 1
    err1 = capsys.readouterr().err
    assert "ERROR:" in err1 and "Traceback" not in err1

    assert cli_main(["replay", "--netuid", "0"]) == 1
    err2 = capsys.readouterr().err
    assert "ERROR:" in err2 and "Traceback" not in err2

    assert cli_main(["whatif", "--from-snapshots", str(sn74_wi), "--epochs", "0"]) == 1
    err3 = capsys.readouterr().err
    assert "ERROR:" in err3 and "Traceback" not in err3


def test_null_consensus_copier_exact_stake_share() -> None:
    sn57_path = sorted(EPOCH_DIR.glob("sn57_*.json"))[0]
    sn57 = load_snapshot(sn57_path)
    wi = run_whatif([sn57], {}, add_copier=True, copier_stake_frac=0.10, copier_lags=(0, 1))
    assert wi["baseline_multi_epoch_drift"]["max_div_err_pp"] < 0.01
    assert wi["warmup_epochs_excluded"] == 0
    assert wi["bond_warmup_note"] is None
    for row in wi["virtual_copier_sweep"]:
        assert abs(row["copier_avg_div_share_pct"] - 10.0) < 1e-3
        assert abs(row["roi_per_stake"] - 1.0) < 1e-3
        assert abs(row["final_epoch_roi_per_stake"] - 1.0) < 1e-3


def test_whatif_bond_warmup_note_and_validation() -> None:
    import pytest
    from prooftensor.whatif import parse_override_pairs

    with pytest.raises(ValueError, match="alpha_low"):
        parse_override_pairs(["alpha_low=50000", "alpha_high=40000"])

    sn74_eps = [load_snapshot(p) for p in sorted((WHATIF_DIR / "sn74").glob("*.json"))]
    wi_short = run_whatif(sn74_eps[:2], {"yuma3_on": True}, add_copier=True, copier_lags=(0, 1, 2, 3))
    assert wi_short["warmup_epochs_excluded"] == 1
    assert wi_short["bond_warmup_note"] is not None

    wi_full = run_whatif(sn74_eps, {"yuma3_on": True}, add_copier=True, copier_lags=(0, 1, 2, 3))
    assert wi_full["bond_warmup_note"] is not None
    assert "final_epoch_roi_per_stake" in wi_full["virtual_copier_sweep"][0]

    sn28_eps = [load_snapshot(p) for p in sorted((WHATIF_DIR / "sn28").glob("*.json"))]
    wi_sn28 = run_whatif(sn28_eps, {"yuma3_on": True}, add_copier=True, copier_lags=(0, 1, 2, 3))
    assert wi_sn28["bond_warmup_note"] is None
