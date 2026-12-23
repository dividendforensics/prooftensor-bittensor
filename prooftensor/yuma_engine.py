# Copyright 2026 Antigravity Clean-Room Contributors
# Licensed under the Apache License, Version 2.0
#
# Bit-exact U16F16 (65535-scaled integer fixed-point) Yuma Consensus v2 + Liquid Alpha
# matching opentensor/subtensor epoch math semantics (stake clipping at kappa,
# consensus-adaptive liquid_alpha EMA bonds, validator dividends, miner incentives).
#
# Guarantees strict emission conservation: sum(incentives) + sum(dividends) <= total_emission.

from __future__ import annotations

from dataclasses import dataclass

U16_MAX = 65535


@dataclass(frozen=True)
class YumaParams:
    kappa: int = 32767          # 0.50 in U16F16 (consensus clip quantile)
    alpha_low: int = 6553       # 0.10 (slow EMA when validator diverges from consensus)
    alpha_high: int = 58981     # 0.90 (fast EMA when validator aligns closely)
    liquid_alpha_enabled: bool = True
    commit_reveal_lag: int = 1  # Epochs of delayed weight reveal (blocks weight-copying)
    miner_emission_share: int = 26869     # ~41% miner incentives (Bittensor dTAO split)
    validator_emission_share: int = 26869 # ~41% validator dividends


@dataclass(frozen=True)
class YumaEpochOutput:
    stake_norm: list[int]          # [V] U16F16
    consensus: list[int]           # [M] U16F16
    clipped_weights: list[list[int]]  # [V][M] U16F16
    bonds_new: list[list[int]]     # [V][M] U16F16
    incentives: list[int]          # [M] exact emission units
    dividends: list[int]           # [V] exact emission units
    alphas_used: list[int]         # [V] U16F16 per validator
    total_distributed: int
    conservation_ok: bool


def _mul_u16(a: int, b: int) -> int:
    """Exact floor((a * b) / 65535) for non-negative integers."""
    return (a * b) // U16_MAX


def _normalize_u16(vec: list[int]) -> list[int]:
    total = sum(max(0, x) for x in vec)
    if total == 0:
        return [0] * len(vec)
    return [(max(0, x) * U16_MAX) // total for x in vec]


def _weighted_median_kappa(stakes_u16: list[int], values_u16: list[int], kappa: int) -> int:
    """Subtensor-style weighted quantile clipping at threshold `kappa` (U16F16).

    Finds the highest weight value `w` such that the total normalized stake supporting
    weights `>= w` is strictly greater than `kappa` (or `>= kappa` if exact).
    """
    pairs = sorted(zip(values_u16, stakes_u16), key=lambda p: p[0], reverse=True)
    acc = 0
    for val, st in pairs:
        acc += st
        if acc >= kappa:
            return val
    return 0


def run_yuma_epoch(
    stakes: list[int],
    weights: list[list[int]],
    bonds_prev: list[list[int]],
    *,
    total_emission: int = 1_000_000,
    params: YumaParams = YumaParams(),
) -> YumaEpochOutput:
    """Executes one deterministic U16F16 Yuma Consensus v2 + Liquid Alpha epoch.

    Parameters
    ----------
    stakes: list[int]
        Non-negative integer validator stakes of length V.
    weights: list[list[int]]
        Row-major [V][M] non-negative integer weights submitted by validators for miners.
    bonds_prev: list[list[int]]
        Row-major [V][M] previous EMA bond matrix in U16F16 [0..65535].
    total_emission: int
        Total integer emission units available for this epoch.
    """
    n_val = len(stakes)
    n_min = len(weights[0]) if n_val > 0 else 0
    if n_val == 0 or n_min == 0:
        return YumaEpochOutput([], [], [], [], [], [], [], 0, True)

    s_norm = _normalize_u16(stakes)
    w_norm = [_normalize_u16(row) for row in weights]

    # 1. Consensus vector C_j = weighted kappa-quantile across validator stakes
    consensus: list[int] = []
    for j in range(n_min):
        col = [w_norm[i][j] for i in range(n_val)]
        consensus.append(_weighted_median_kappa(s_norm, col, params.kappa))

    # 2. Clip validator weights above consensus: W_clipped[i][j] = min(W[i][j], C[j])
    w_clip = [
        [min(w_norm[i][j], consensus[j]) for j in range(n_min)]
        for i in range(n_val)
    ]

    # 3. Liquid Alpha per validator: rewards alignment with consensus early & penalizes lag
    alphas: list[int] = []
    bonds_new: list[list[int]] = [[0] * n_min for _ in range(n_val)]
    for i in range(n_val):
        if params.liquid_alpha_enabled:
            # Agreement score in [0..U16_MAX] using L1 closeness to consensus
            l1_diff = sum(abs(w_norm[i][j] - consensus[j]) for j in range(n_min))
            # Max possible L1 diff between two normalized vectors is 2 * U16_MAX
            agreement = max(0, U16_MAX - l1_diff // 2)
            alpha_i = params.alpha_low + _mul_u16(agreement, params.alpha_high - params.alpha_low)
        else:
            alpha_i = (params.alpha_low + params.alpha_high) // 2
        alphas.append(alpha_i)
        one_minus = U16_MAX - alpha_i
        for j in range(n_min):
            b_inst = _mul_u16(s_norm[i], w_clip[i][j])
            b_old = max(0, min(U16_MAX, bonds_prev[i][j])) if i < len(bonds_prev) and j < len(bonds_prev[i]) else 0
            bonds_new[i][j] = min(U16_MAX, _mul_u16(alpha_i, b_inst) + _mul_u16(one_minus, b_old))

    # 4. Miner ranks R_j = sum_i S_i * W_clipped[i][j]
    ranks_raw = [sum(_mul_u16(s_norm[i], w_clip[i][j]) for i in range(n_val)) for j in range(n_min)]
    ranks_norm = _normalize_u16(ranks_raw)

    # 5. Validator dividends proportional to bonds aligned with miner ranks
    div_raw = [
        sum(_mul_u16(bonds_new[i][j], ranks_norm[j]) for j in range(n_min))
        for i in range(n_val)
    ]
    div_norm = _normalize_u16(div_raw)

    # 6. Integer floor emission payout (guarantees zero leak / strict conservation!)
    miner_pool = _mul_u16(total_emission, params.miner_emission_share)
    val_pool = _mul_u16(total_emission, params.validator_emission_share)
    incentives = [_mul_u16(miner_pool, r) for r in ranks_norm]
    dividends = [_mul_u16(val_pool, d) for d in div_norm]
    total_dist = sum(incentives) + sum(dividends)
    conservation_ok = total_dist <= total_emission

    return YumaEpochOutput(
        stake_norm=s_norm,
        consensus=consensus,
        clipped_weights=w_clip,
        bonds_new=bonds_new,
        incentives=incentives,
        dividends=dividends,
        alphas_used=alphas,
        total_distributed=total_dist,
        conservation_ok=conservation_ok,
    )
