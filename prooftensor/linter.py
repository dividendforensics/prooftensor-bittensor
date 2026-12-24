# Copyright 2026 Antigravity Clean-Room Contributors
# Licensed under the Apache License, Version 2.0
#
# Chain-grounded configuration linter for Bittensor subnets (`prooftensor lint`).
# Every rule cites exact chain storage items and `raofoundation/subtensor` Rust source logic.
# Intentionally emits NO arbitrary numeric "risk score".

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

U16_MAX = 65535
RUN_EPOCH_REF = "https://github.com/raofoundation/subtensor/blob/main/pallets/subtensor/src/epoch/run_epoch.rs"
PALLET_LIB_REF = "https://github.com/raofoundation/subtensor/blob/main/pallets/subtensor/src/lib.rs"


@dataclass
class LintFinding:
    rule_id: str
    severity: str  # "warning" | "info"
    title: str
    observed: dict[str, Any]
    explanation: str
    source_ref: str


@dataclass
class LintReport:
    netuid: int
    epoch_block: int
    mechanism_count: int
    findings: list[LintFinding]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def lint_snapshot(snap: dict[str, Any]) -> LintReport:
    """Runs chain-grounded configuration checks against a loaded subnet epoch snapshot."""
    netuid = int(snap["netuid"])
    epoch_block = int(snap["epoch_block"])
    p = snap["params"]
    mc = int(snap.get("mechanism_count", 1))
    split = [int(x) for x in snap.get("mechanism_emission_split", [])]
    y3 = bool(p.get("yuma3_on", False))
    la = bool(p.get("liquid_alpha_on", False))
    kappa = int(p.get("kappa", 32767))
    pen = int(p.get("bonds_penalty", 0))
    av = [int(x) for x in p.get("alpha_values", [58982, 58982])]
    steep = int(p.get("alpha_sigmoid_steepness", 1000))
    cr = bool(p.get("commit_reveal_enabled", False))
    ec = str(p.get("epoch_consensus", "yuma")).lower()
    active_vals = sum(1 for x in snap.get("validator_permit_pre", []) if x)

    findings: list[LintFinding] = []

    # 0. Null consensus bypasses Yuma3 / Liquid Alpha settings
    if ec == "null" and (y3 or la):
        findings.append(LintFinding(
            rule_id="NULL_CONSENSUS_WITH_YUMA_FLAGS",
            severity="warning",
            title="SubnetEpochConsensus is Null; Yuma3On / LiquidAlphaOn are bypassed on-chain",
            observed={"SubnetEpochConsensus": "Null", "Yuma3On": y3, "LiquidAlphaOn": la},
            explanation=(
                "In run_epoch.rs (lines 740, 930), EpochConsensus::Null skips the Yuma algorithm "
                "completely, assigning incentive from the largest-stake validator and stake-proportional "
                "dividends. Yuma3On and LiquidAlphaOn flags have no effect while Null consensus is active."
            ),
            source_ref=RUN_EPOCH_REF,
        ))

    # 1. Liquid Alpha enabled while Yuma3 is disabled (no effect on-chain)
    if ec == "yuma" and la and not y3:
        findings.append(LintFinding(
            rule_id="LA_WITHOUT_YUMA3",
            severity="warning",
            title="LiquidAlphaOn is enabled while Yuma3On is disabled (inactive on-chain)",
            observed={"LiquidAlphaOn": la, "Yuma3On": y3, "AlphaValues": av, "AlphaSigmoidSteepness": steep},
            explanation=(
                "In run_epoch.rs, the Liquid Alpha EMA branch executes only when Yuma3On is true. "
                "When Yuma3On is false, the classic Yuma path uses BondsMovingAverage instead, so "
                "LiquidAlphaOn, AlphaValues, and AlphaSigmoidSteepness have no effect on dividends."
            ),
            source_ref=RUN_EPOCH_REF,
        ))

    # 2. Multi-mechanism subnet with a zero-emission mechanism slot
    if mc >= 2 and any(x == 0 for x in split):
        zero_mechs = [idx for idx, val in enumerate(split) if val == 0]
        findings.append(LintFinding(
            rule_id="ZERO_EMISSION_MECHANISM",
            severity="info",
            title="One or more subnet mechanisms have zero emission split",
            observed={"MechanismCountCurrent": mc, "MechanismEmissionSplit": split, "zero_mech_ids": zero_mechs},
            explanation=(
                f"Mechanism ID(s) {zero_mechs} receive 0/{sum(split) or 0} of mechanism emission "
                "split. Weights submitted on zero-emission mechanisms do not alter aggregate subnet dividends."
            ),
            source_ref=RUN_EPOCH_REF,
        ))

    # 3. Commit-Reveal disabled with active validator permits
    if not cr and active_vals > 0:
        findings.append(LintFinding(
            rule_id="CR_DISABLED",
            severity="info",
            title="CommitRevealWeightsEnabled is false (plaintext weights visible before epoch close)",
            observed={"CommitRevealWeightsEnabled": cr, "validator_permit_count": active_vals},
            explanation=(
                "With commit-reveal disabled, validator weights are written in plaintext prior to "
                "epoch resolution, allowing peers to read and copy weights within the same epoch."
            ),
            source_ref=PALLET_LIB_REF,
        ))

    # 4. Yuma3 + Liquid Alpha with BondsPenalty == 65535 (uses prev_consensus)
    if ec == "yuma" and y3 and la and pen == U16_MAX:
        findings.append(LintFinding(
            rule_id="BONDS_PENALTY_MAX_PREV_CONSENSUS",
            severity="info",
            title="BondsPenalty is maxed (65535); Liquid Alpha references previous-epoch consensus",
            observed={"Yuma3On": y3, "LiquidAlphaOn": la, "BondsPenalty": pen},
            explanation=(
                "When Yuma3On and LiquidAlphaOn are both enabled and BondsPenalty equals 65535, "
                "the alpha sigmoid compares penalized weights against the prior epoch's consensus "
                "vector rather than the current epoch's consensus vector."
            ),
            source_ref=RUN_EPOCH_REF,
        ))

    # 5. Low kappa (< 50% clip threshold)
    if kappa < 32767:
        findings.append(LintFinding(
            rule_id="LOW_KAPPA",
            severity="warning",
            title="Kappa is below 50% (32767 / 65535)",
            observed={"Kappa": kappa, "kappa_pct": round(100.0 * kappa / U16_MAX, 2)},
            explanation=(
                "Lower kappa reduces the stake fraction required to lift weighted-median consensus "
                "for a miner, making consensus clipping thresholds easier for coordinated stake to reach."
            ),
            source_ref=RUN_EPOCH_REF,
        ))

    # 6. Degenerate Liquid Alpha range or non-positive steepness
    if ec == "yuma" and y3 and la and (av[0] >= av[1] or steep <= 0):
        findings.append(LintFinding(
            rule_id="DEGENERATE_ALPHA_RANGE",
            severity="warning",
            title="Liquid Alpha bounds are flat/inverted or sigmoid steepness is non-positive",
            observed={"AlphaValues": av, "AlphaSigmoidSteepness": steep},
            explanation=(
                "When AlphaLow >= AlphaHigh, the sigmoid output collapses to a single constant value. "
                "When AlphaSigmoidSteepness <= 0, the steepness curve no longer increases toward consensus alignment."
            ),
            source_ref=RUN_EPOCH_REF,
        ))

    return LintReport(
        netuid=netuid,
        epoch_block=epoch_block,
        mechanism_count=mc,
        findings=findings,
    )
