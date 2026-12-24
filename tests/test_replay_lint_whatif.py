# Copyright 2026 Antigravity Clean-Room Contributors
# Licensed under the Apache License, Version 2.0

from __future__ import annotations

import json
from pathlib import Path

import pytest

from prooftensor.chain_reader import load_snapshot
from prooftensor.cli import main as cli_main
from prooftensor.linter import lint_snapshot
from prooftensor.replay import replay_snapshot
from prooftensor.whatif import parse_override_pairs, run_whatif

ROOT = Path(__file__).resolve().parent.parent
EPOCH_DIR = ROOT / "tests" / "fixtures" / "epochs"
WHATIF_DIR = ROOT / "tests" / "fixtures" / "whatif"


def _fixture_files() -> list[Path]:
    return sorted(EPOCH_DIR.glob("sn*.json"))


def test_real_mainnet_fixtures_present() -> None:
    files = _fixture_files()
    assert len(files) >= 12, f"Expected >= 12 real mainnet epoch fixtures, found {len(files)}"


def test_single_mech_fixtures_replay_within_001_pct() -> None:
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
    assert checked >= 6


def test_mutation_breaks_replay_accuracy() -> None:
    """Proves tests genuinely verify chain math: flipping Yuma3 on SN2 breaks accuracy."""
    sn2_files = sorted(EPOCH_DIR.glob("sn2_*.json"))
    assert sn2_files, "SN2 fixture missing"
    snap = load_snapshot(sn2_files[0])
    good = replay_snapshot(snap)
    mutated = replay_snapshot(snap, overrides={"yuma3_on": False})
    assert good.max_div_err_pct < 0.01
    assert mutated.max_div_err_pct > 1.0, (
        f"Expected mutation to break SN2 replay, got {mutated.max_div_err_pct:.5f}%"
    )


def test_linter_detects_real_mainnet_inactive_configs() -> None:
    sn74 = load_snapshot(sorted(EPOCH_DIR.glob("sn74_*.json"))[0])
    sn111 = load_snapshot(sorted(EPOCH_DIR.glob("sn111_*.json"))[0])
    sn44 = load_snapshot(sorted(EPOCH_DIR.glob("sn44_*.json"))[0])
    sn57 = load_snapshot(sorted(EPOCH_DIR.glob("sn57_*.json"))[0])
    sn2 = load_snapshot(sorted(EPOCH_DIR.glob("sn2_*.json"))[0])

    r74 = {f.rule_id for f in lint_snapshot(sn74).findings}
    r111 = {f.rule_id for f in lint_snapshot(sn111).findings}
    r44 = {f.rule_id for f in lint_snapshot(sn44).findings}
    r57 = {f.rule_id for f in lint_snapshot(sn57).findings}
    r2 = {f.rule_id for f in lint_snapshot(sn2).findings}

    assert "LA_WITHOUT_YUMA3" in r74
    assert "LA_WITHOUT_YUMA3" in r111
    assert "ZERO_EMISSION_MECHANISM" in r44
    assert "NULL_CONSENSUS_WITH_YUMA_FLAGS" in r57
    assert "LA_WITHOUT_YUMA3" not in r2


def test_whatif_override_and_copier_sweep() -> None:
    sn74_dir = WHATIF_DIR / "sn74"
    if sn74_dir.exists():
        epochs = [load_snapshot(p) for p in sorted(sn74_dir.glob("*.json"))]
    else:
        epochs = [load_snapshot(sorted(EPOCH_DIR.glob("sn74_*.json"))[0])]
    res = run_whatif(
        epochs,
        parse_override_pairs(["yuma3_enabled=true"]),
        add_copier=True,
        copier_stake_frac=0.10,
        copier_lags=(0, 1, 2, 3),
    )
    assert res["baseline_multi_epoch_drift"]["max_div_err_pp"] >= 0.0
    assert len(res["virtual_copier_sweep"]) == 4
    assert "fixed" in res["assumption"].lower()


def test_cli_replay_lint_whatif_and_clean_errors(capsys) -> None:
    sn2_path = sorted(EPOCH_DIR.glob("sn2_*.json"))[0]
    sn74_path = sorted(EPOCH_DIR.glob("sn74_*.json"))[0]

    assert cli_main(["replay", "--from-snapshot", str(sn2_path), "--json"]) == 0
    rep = json.loads(capsys.readouterr().out)
    assert rep["netuid"] == 2 and rep["within_001_pct"] is True

    assert cli_main(["lint", "--from-snapshot", str(sn74_path), "--json"]) == 0
    lint = json.loads(capsys.readouterr().out)
    assert any(f["rule_id"] == "LA_WITHOUT_YUMA3" for f in lint["findings"])

    sn74_wi = WHATIF_DIR / "sn74"
    assert sn74_wi.exists(), "SN74 whatif fixtures missing"
    assert cli_main([
        "whatif",
        "--from-snapshots",
        str(sn74_wi),
        "--set",
        "yuma3_enabled=true",
        "--add-copier",
        "--json",
    ]) == 0
    wi = json.loads(capsys.readouterr().out)
    assert wi["netuid"] == 74
    assert len(wi["virtual_copier_sweep"]) == 4
    assert "baseline_multi_epoch_drift" in wi

    # Bad path returns exit code 1 cleanly (no raw unhandled traceback)
    assert cli_main(["replay", "--from-snapshot", "nonexistent_file_xyz.json"]) == 1
    err_txt = capsys.readouterr().err
    assert "ERROR:" in err_txt
    assert "Traceback" not in err_txt
