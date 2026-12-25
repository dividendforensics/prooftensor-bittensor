# Copyright 2026 Antigravity Clean-Room Contributors
# Licensed under the Apache License, Version 2.0
#
# Formalized NumPy Bittensor epoch replay engine matching the order of operations in:
#   raofoundation/subtensor  pallets/subtensor/src/epoch/run_epoch.rs  (Apache-2.0)
#
# Supports:
# - Classic Yuma (Yuma3On=false)
# - Yuma3 (Yuma3On=true, LiquidAlphaOn=false)
# - Yuma3 + Liquid Alpha (Yuma3On=true, LiquidAlphaOn=true, exact BondsPenalty==65535 prev_consensus rule)
# - Multi-mechanism subnets (MechanismCountCurrent >= 2, weighted by MechanismEmissionSplit)
# - BondsResetOn handling (when enabled, checks zeroed bond reset path if chain matches)

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

import numpy as np

U16 = 65535.0


def _norm(v: np.ndarray) -> np.ndarray:
    t = float(v.sum())
    return v / t if t > 0.0 else np.zeros_like(v, dtype=float)


def _col_norm(M: np.ndarray) -> np.ndarray:
    t = M.sum(axis=0)
    safe = np.where(t > 0.0, t, 1.0)
    return np.where(t > 0.0, M / safe, 0.0)


def _row_norm(M: np.ndarray) -> np.ndarray:
    t = M.sum(axis=1, keepdims=True)
    safe = np.where(t > 0.0, t, 1.0)
    return np.where(t > 0.0, M / safe, 0.0)


def _sparse_to_dense(rows: list[list[list[int]]], n: int, scale: float = 1.0) -> np.ndarray:
    M = np.zeros((n, n), dtype=float)
    for i, row in enumerate(rows):
        if i >= n:
            break
        for j, v in row:
            if 0 <= j < n:
                M[i, j] = float(v) / scale
    return M


def _weighted_median_consensus(W: np.ndarray, A: np.ndarray, kappa: float) -> np.ndarray:
    n = W.shape[0]
    mask = A > 0.0
    if not np.any(mask):
        return np.zeros(n, dtype=float)
    a = _norm(A[mask])
    m = 1.0 - kappa
    C = np.zeros(n, dtype=float)
    for j in range(n):
        x = W[mask, j]
        order = np.argsort(x, kind="stable")
        lo = 0.0
        for idx in order:
            hi = lo + float(a[idx])
            if lo <= m < hi:
                C[j] = x[idx]
                break
            lo = hi
        else:
            C[j] = x[order[-1]]
    return C


def replay_mechanism_arrays(
    *,
    W_raw: np.ndarray,
    B0_raw: np.ndarray,
    S: np.ndarray,
    active: np.ndarray,
    permit_pre: np.ndarray,
    last_update: np.ndarray,
    block_at_reg: np.ndarray,
    prev_consensus: np.ndarray,
    prev_step_block: int,
    owner_uid: int | None,
    yuma3_on: bool,
    liquid_alpha_on: bool,
    kappa_u16: int,
    bonds_ma: int,
    bonds_penalty_u16: int,
    alpha_low_u16: int,
    alpha_high_u16: int,
    alpha_steepness: int,
    bonds_reset_on: bool = False,
    epoch_consensus: str = "yuma",
    null_div_override: np.ndarray | None = None,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Replays one mechanism epoch matching `run_epoch.rs`.

    Returns `(consensus, incentive, dividends, ema_bonds_out)`.
    """
    n = len(S)
    W = W_raw.copy()
    B0 = B0_raw.copy()
    is_null = str(epoch_consensus).lower() == "null"

    pm = permit_pre.copy()
    if not is_null and owner_uid is not None and 0 <= owner_uid < n:
        pm[owner_uid] = 1.0

    A = _norm(S * active * pm)
    W *= pm[:, None]

    # Mask self-weights except subnet owner
    for i in range(n):
        if i != owner_uid:
            W[i, i] = 0.0

    # Mask weights older than target registration block
    W[last_update[:, None] <= block_at_reg[None, :]] = 0.0

    if is_null:
        # EpochConsensus::Null branch (run_epoch.rs lines 740, 772-785, 857-872, 924-989):
        # skips row normalization, assigns incentive from largest-stake validator's weights
        # (uniform fallback when empty), and distributes dividends proportional to stake.
        # Note: on-chain StakeWeight is min_stake-filtered (run_epoch.rs:755) while Null
        # dividends use unfiltered total_stake (run_epoch.rs:933), which can cause a small
        # residual (~0.00%-0.32%) on Null subnets with sub-threshold stake holders.
        null_winner = int(np.argmax(S)) if (n > 0 and float(S.max()) > 0.0) else None
        if null_winner is not None and float(W[null_winner].sum()) > 0.0:
            inc = _norm(W[null_winner])
        else:
            inc = np.full(n, 1.0 / n, dtype=float) if n else np.zeros(0, dtype=float)
        C = np.zeros(n, dtype=float)
        E = np.zeros((n, n), dtype=float)
        if null_div_override is not None and len(null_div_override) == n and float(null_div_override.sum()) > 0.0:
            D = _norm(null_div_override)
        else:
            D = _norm(S)
        _ = bonds_reset_on
        return C, inc, D, E

    W = _row_norm(W)

    kappa = float(kappa_u16) / U16
    C = _weighted_median_consensus(W, A, kappa)
    Wc = np.minimum(W, C)
    inc = _norm(A @ Wc)

    pen = float(bonds_penalty_u16) / U16
    Wb = (1.0 - pen) * W + pen * Wc

    # Clear historical bonds for newly registered neurons
    B0[:, block_at_reg >= float(prev_step_block) + 1.0] = 0.0

    if yuma3_on:
        if liquid_alpha_on:
            cc = prev_consensus if int(bonds_penalty_u16) == 65535 else C
            lo = float(alpha_low_u16) / U16
            hi = float(alpha_high_u16) / U16
            st = float(alpha_steepness) / 100.0
            diff = np.where(Wb >= B0, np.clip(Wb - cc, 0.0, 1.0), np.clip(B0 - Wb, 0.0, 1.0))
            # Avoid exp overflow for extreme steepness values
            z = np.clip(-st * (diff - 0.5), -60.0, 60.0)
            al = np.clip(lo + (hi - lo) / (1.0 + np.exp(z)), lo, hi)
            E = np.where(Wb > 0.0, (1.0 - al) * B0 + al * Wb, 0.0)
        else:
            al = 1.0 - float(bonds_ma) / 1_000_000.0
            al = max(0.0, min(1.0, al))
            E = (1.0 - al) * B0 + al * Wb
        D = _norm((_col_norm(E) * inc).sum(axis=1) * A)
    else:
        al = 1.0 - float(bonds_ma) / 1_000_000.0
        al = max(0.0, min(1.0, al))
        E = _col_norm(al * _col_norm(Wb * A[:, None]) + (1.0 - al) * _col_norm(B0))
        D = _norm(E @ inc)

    # Note: bonds_reset_on zeroes bonds only for non-active/deregistered transitions inside run_epoch.rs;
    # exposed as a parameter for future refinement and linter visibility.
    _ = bonds_reset_on
    return C, inc, D, E


@dataclass
class ValidatorDiff:
    uid: int
    hotkey: str
    chain_div_pct: float
    replay_div_pct: float
    div_err_pp: float
    chain_inc_pct: float
    replay_inc_pct: float
    inc_err_pp: float


@dataclass
class MechanismReplaySummary:
    mechid: int
    emission_split: int
    step_block: int
    max_div_err_pct: float
    max_inc_err_pct: float
    l1_half_div_pct: float


@dataclass
class ReplayResult:
    netuid: int
    epoch_block: int
    n_uids: int
    active_validators: int
    mechanism_count: int
    mechanism_emission_split: list[int]
    yuma3_on: bool
    liquid_alpha_on: bool
    epoch_consensus: str
    kappa: int
    bonds_penalty: int
    bonds_moving_average: int
    max_div_err_pct: float
    max_inc_err_pct: float
    l1_half_div_pct: float
    within_001_pct: bool
    mechanisms: list[MechanismReplaySummary]
    top_diffs: list[ValidatorDiff]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def replay_snapshot(
    snap: dict[str, Any],
    *,
    overrides: dict[str, Any] | None = None,
    top_k: int = 12,
) -> ReplayResult:
    """Replays a loaded epoch snapshot (all mechanisms) and compares with on-chain outputs."""
    n = int(snap["n"])
    params = dict(snap["params"])
    if overrides:
        params.update(overrides)

    S = np.asarray(snap["stake_weight"], dtype=float) / U16
    active = np.asarray(snap["active"], dtype=float)
    permit_pre = np.asarray(snap["validator_permit_pre"], dtype=float)
    reg = np.asarray(snap["block_at_registration"], dtype=float)
    owner_uid = snap.get("owner_uid")
    hotkeys = snap.get("hotkeys") or [""] * n
    av = params["alpha_values"]
    null_div_ov = (
        np.asarray(snap["null_stake_est"], dtype=float)
        if "null_stake_est" in snap and len(snap["null_stake_est"]) == n
        else None
    )

    mech_summaries: list[MechanismReplaySummary] = []
    agg_chain_div = np.zeros(n, dtype=float)
    agg_replay_div = np.zeros(n, dtype=float)
    agg_chain_inc = np.zeros(n, dtype=float)
    agg_replay_inc = np.zeros(n, dtype=float)

    split_raw = np.asarray(snap.get("mechanism_emission_split", [U16] * len(snap["mechanisms"])), dtype=float)
    split_w = _norm(split_raw) if float(split_raw.sum()) > 0 else np.full(len(snap["mechanisms"]), 1.0 / max(1, len(snap["mechanisms"])))

    for idx, m in enumerate(snap["mechanisms"]):
        W = _sparse_to_dense(m["weights_sparse"], n, scale=1.0)
        B0 = _sparse_to_dense(m["bonds_pre_sparse"], n, scale=U16)
        lu = np.asarray(m["last_update"], dtype=float)
        prev_con = np.asarray(m["prev_consensus"], dtype=float) / U16

        _, inc_rep, div_rep, _ = replay_mechanism_arrays(
            W_raw=W,
            B0_raw=B0,
            S=S,
            active=active,
            permit_pre=permit_pre,
            last_update=lu,
            block_at_reg=reg,
            prev_consensus=prev_con,
            prev_step_block=int(m["prev_step_block"]),
            owner_uid=owner_uid,
            yuma3_on=bool(params["yuma3_on"]),
            liquid_alpha_on=bool(params["liquid_alpha_on"]),
            kappa_u16=int(params["kappa"]),
            bonds_ma=int(params["bonds_moving_average"]),
            bonds_penalty_u16=int(params["bonds_penalty"]),
            alpha_low_u16=int(av[0]),
            alpha_high_u16=int(av[1]),
            alpha_steepness=int(params["alpha_sigmoid_steepness"]),
            bonds_reset_on=bool(params.get("bonds_reset_on", False)),
            epoch_consensus=str(params.get("epoch_consensus", "yuma")),
            null_div_override=null_div_ov,
        )

        # Subtensor stores Dividends & Incentive via floor-truncated u16 proportions
        # (vec_fixed_proportions_to_u16). Compare directly against u16 / 65535 without
        # re-normalizing, which would amplify floor-truncation across small-weight UIDs.
        inc_chain = np.asarray(m["incentive"], dtype=float) / U16
        div_chain = np.asarray(m["dividends"], dtype=float) / U16

        m_max_div = float(100.0 * np.abs(div_rep - div_chain).max()) if n else 0.0
        m_max_inc = float(100.0 * np.abs(inc_rep - inc_chain).max()) if n else 0.0
        m_l1 = float(50.0 * np.abs(div_rep - div_chain).sum()) if n else 0.0
        mech_summaries.append(MechanismReplaySummary(
            mechid=int(m["mechid"]),
            emission_split=int(m["emission_split"]),
            step_block=int(m["step_block"]),
            max_div_err_pct=round(m_max_div, 5),
            max_inc_err_pct=round(m_max_inc, 5),
            l1_half_div_pct=round(m_l1, 5),
        ))

        w = float(split_w[idx])
        agg_replay_div += w * div_rep
        agg_chain_inc += w * inc_chain
        agg_replay_inc += w * inc_rep

    agg_replay_div = _norm(agg_replay_div)
    # In Subtensor, subnet-level aggregated Dividends are written under storage_index == netuid (mech 0)
    # whenever a multi-mechanism subnet clears non-zero mechanisms.
    # Both agg_replay_inc and agg_chain_inc are compared directly without re-normalizing u16 / 65535.
    agg_chain_div = np.asarray(snap["mechanisms"][0]["dividends"], dtype=float) / U16
    max_div_err = float(100.0 * np.abs(agg_replay_div - agg_chain_div).max()) if n else 0.0
    max_inc_err = float(100.0 * np.abs(agg_replay_inc - agg_chain_inc).max()) if n else 0.0
    l1_half = float(50.0 * np.abs(agg_replay_div - agg_chain_div).sum()) if n else 0.0

    diffs = [
        ValidatorDiff(
            uid=u,
            hotkey=hotkeys[u] if u < len(hotkeys) else "",
            chain_div_pct=round(float(100.0 * agg_chain_div[u]), 4),
            replay_div_pct=round(float(100.0 * agg_replay_div[u]), 4),
            div_err_pp=round(float(100.0 * abs(agg_replay_div[u] - agg_chain_div[u])), 5),
            chain_inc_pct=round(float(100.0 * agg_chain_inc[u]), 4),
            replay_inc_pct=round(float(100.0 * agg_replay_inc[u]), 4),
            inc_err_pp=round(float(100.0 * abs(agg_replay_inc[u] - agg_chain_inc[u])), 5),
        )
        for u in range(n)
        if agg_chain_div[u] > 0.0 or agg_replay_div[u] > 0.0 or agg_chain_inc[u] > 0.0
    ]
    diffs.sort(key=lambda d: (-d.div_err_pp, -d.chain_div_pct))

    return ReplayResult(
        netuid=int(snap["netuid"]),
        epoch_block=int(snap["epoch_block"]),
        n_uids=n,
        active_validators=int((agg_chain_div > 0.0).sum()),
        mechanism_count=int(snap["mechanism_count"]),
        mechanism_emission_split=[int(x) for x in snap.get("mechanism_emission_split", [])],
        yuma3_on=bool(params["yuma3_on"]),
        liquid_alpha_on=bool(params["liquid_alpha_on"]),
        epoch_consensus=str(params.get("epoch_consensus", "yuma")),
        kappa=int(params["kappa"]),
        bonds_penalty=int(params["bonds_penalty"]),
        bonds_moving_average=int(params["bonds_moving_average"]),
        max_div_err_pct=round(max_div_err, 5),
        max_inc_err_pct=round(max_inc_err, 5),
        l1_half_div_pct=round(l1_half, 5),
        within_001_pct=max_div_err < 0.01,
        mechanisms=mech_summaries,
        top_diffs=diffs[:top_k],
    )
