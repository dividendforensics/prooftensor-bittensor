# Copyright 2026 Antigravity Clean-Room Contributors
# Licensed under the Apache License, Version 2.0
#
# Multi-epoch counterfactual simulator (`prooftensor whatif`).
# Replays consecutive real mainnet epochs with user-specified parameter overrides,
# always reporting:
#   1. Zero-override multi-epoch baseline drift vs actual on-chain dividends.
#   2. Per-validator dividend delta (percentage points) under counterfactual settings.
#   3. Optional virtual weight-copier ROI across delay lags (0, 1, 2, 3 epochs).
#   4. Explicit fixed-behavior assumption disclosure.

from __future__ import annotations

from typing import Any

import numpy as np

from prooftensor.replay import U16, _norm, _sparse_to_dense, replay_mechanism_arrays

FIXED_BEHAVIOR_ASSUMPTION = (
    "Holds historical validator weights and stakes fixed across epochs; "
    "does not predict strategic re-optimization after a parameter change."
)

# Canonical override aliases accepted by CLI `--set key=value`
OVERRIDE_ALIASES = {
    "yuma3_enabled": "yuma3_on",
    "yuma3": "yuma3_on",
    "yuma3_on": "yuma3_on",
    "liquid_alpha_enabled": "liquid_alpha_on",
    "liquid_alpha": "liquid_alpha_on",
    "liquid_alpha_on": "liquid_alpha_on",
    "kappa": "kappa",
    "bonds_penalty": "bonds_penalty",
    "bonds_moving_average": "bonds_moving_average",
    "alpha_low": "alpha_low",
    "alpha_high": "alpha_high",
    "alpha_steepness": "alpha_sigmoid_steepness",
    "alpha_sigmoid_steepness": "alpha_sigmoid_steepness",
}


def parse_override_pairs(pairs: list[str]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for raw in pairs:
        if "=" not in raw:
            raise ValueError(f"Invalid --set override '{raw}'; expected key=value.")
        k, v = raw.split("=", 1)
        key = k.strip().lower()
        if key not in OVERRIDE_ALIASES:
            valid = ", ".join(sorted(OVERRIDE_ALIASES))
            raise ValueError(f"Unknown override '{key}'. Supported: {valid}")
        canon = OVERRIDE_ALIASES[key]
        vs = v.strip().lower()
        if canon in ("yuma3_on", "liquid_alpha_on"):
            if vs in ("true", "1", "yes", "on"):
                out[canon] = True
            elif vs in ("false", "0", "no", "off"):
                out[canon] = False
            else:
                raise ValueError(f"Boolean value expected for '{key}', got '{v}'.")
        else:
            out[canon] = int(v.strip())
    return out


def _apply_overrides(base_params: dict[str, Any], overrides: dict[str, Any]) -> dict[str, Any]:
    p = dict(base_params)
    av = list(p["alpha_values"])
    for k, v in overrides.items():
        if k == "alpha_low":
            av[0] = int(v)
        elif k == "alpha_high":
            av[1] = int(v)
        else:
            p[k] = v
    p["alpha_values"] = av
    return p


def _chain_epochs(
    epochs: list[dict[str, Any]],
    overrides: dict[str, Any] | None,
    *,
    mechid: int = 0,
    copier_stake_frac: float = 0.0,
    copier_lag: int = 0,
) -> tuple[np.ndarray, np.ndarray, float | None, float]:
    """Chains consecutive real epochs forward carrying simulated B0 and prev_consensus.

    Returns `(avg_div_share, final_div_share, final_copier_avg_share, miner_turnover_mean)`.
    """
    # Use hotkey-indexed tracking across epochs to handle UID changes cleanly
    all_hotkeys: list[str] = []
    hk_to_idx: dict[str, int] = {}
    for ep in epochs:
        for u, hk in enumerate(ep.get("hotkeys") or []):
            key = hk or f"uid:{u}"
            if key not in hk_to_idx:
                hk_to_idx[key] = len(all_hotkeys)
                all_hotkeys.append(key)

    add_copier = copier_stake_frac > 0.0
    copier_idx = len(all_hotkeys) if add_copier else -1
    if add_copier:
        all_hotkeys.append("__virtual_copier__")

    M = len(all_hotkeys)
    div_accum = np.zeros(M, dtype=float)
    last_div = np.zeros(M, dtype=float)
    prev_B0_hk = np.zeros((M, M), dtype=float)
    prev_con_hk = np.zeros(M, dtype=float)
    con_history: list[np.ndarray] = []
    inc_history: list[np.ndarray] = []

    for t, ep in enumerate(epochs):
        n = int(ep["n"])
        m = ep["mechanisms"][min(mechid, len(ep["mechanisms"]) - 1)]
        p = _apply_overrides(ep["params"], overrides or {})
        av = p["alpha_values"]

        hks = [hk or f"uid:{u}" for u, hk in enumerate(ep.get("hotkeys") or [f"uid:{u}" for u in range(n)])]
        local_idx = [hk_to_idx[h] for h in hks]

        W_local = _sparse_to_dense(m["weights_sparse"], n, scale=1.0)
        S_local = np.asarray(ep["stake_weight"], dtype=float) / U16
        active_local = np.asarray(ep["active"], dtype=float)
        permit_local = np.asarray(ep["validator_permit_pre"], dtype=float)
        lu_local = np.asarray(m["last_update"], dtype=float)
        reg_local = np.asarray(ep["block_at_registration"], dtype=float)

        if t == 0:
            B0_local = _sparse_to_dense(m["bonds_pre_sparse"], n, scale=U16)
            prev_con_local = np.asarray(m["prev_consensus"], dtype=float) / U16
            # Seed global history with chain state from epoch 0
            for i_l, i_g in enumerate(local_idx):
                prev_con_hk[i_g] = prev_con_local[i_l]
                for j_l, j_g in enumerate(local_idx):
                    prev_B0_hk[i_g, j_g] = B0_local[i_l, j_l]
        else:
            B0_local = np.zeros((n, n), dtype=float)
            prev_con_local = np.zeros(n, dtype=float)
            for i_l, i_g in enumerate(local_idx):
                prev_con_local[i_l] = prev_con_hk[i_g]
                for j_l, j_g in enumerate(local_idx):
                    B0_local[i_l, j_l] = prev_B0_hk[i_g, j_g]

        if add_copier:
            # Append virtual copier validator with copier_stake_frac of active stake
            n_aug = n + 1
            W_aug = np.zeros((n_aug, n_aug), dtype=float)
            W_aug[:n, :n] = W_local
            B0_aug = np.zeros((n_aug, n_aug), dtype=float)
            B0_aug[:n, :n] = B0_local
            for j_l, j_g in enumerate(local_idx):
                B0_aug[n, j_l] = prev_B0_hk[copier_idx, j_g]
            # Copy delayed consensus vector from `lag` epochs earlier
            if con_history:
                src_idx = max(0, len(con_history) - 1 - copier_lag)
                src_con = con_history[src_idx]
                for j_l, j_g in enumerate(local_idx):
                    W_aug[n, j_l] = src_con[j_g]
            active_stake = float((S_local * active_local * permit_local).sum())
            copier_s = active_stake * (copier_stake_frac / max(1e-9, 1.0 - copier_stake_frac))
            S_aug = np.concatenate([S_local, [copier_s]])
            active_aug = np.concatenate([active_local, [1.0]])
            permit_aug = np.concatenate([permit_local, [1.0]])
            lu_aug = np.concatenate([lu_local, [float(ep["epoch_block"])]])
            reg_aug = np.concatenate([reg_local, [0.0]])
            prev_con_aug = np.concatenate([prev_con_local, [0.0]])
            ext_idx = local_idx + [copier_idx]
        else:
            W_aug, B0_aug, S_aug = W_local, B0_local, S_local
            active_aug, permit_aug, lu_aug, reg_aug = active_local, permit_local, lu_local, reg_local
            prev_con_aug = prev_con_local
            ext_idx = local_idx

        C_out, inc_out, div_out, E_out = replay_mechanism_arrays(
            W_raw=W_aug,
            B0_raw=B0_aug,
            S=S_aug,
            active=active_aug,
            permit_pre=permit_aug,
            last_update=lu_aug,
            block_at_reg=reg_aug,
            prev_consensus=prev_con_aug,
            prev_step_block=int(m["prev_step_block"]),
            owner_uid=ep.get("owner_uid"),
            yuma3_on=bool(p["yuma3_on"]),
            liquid_alpha_on=bool(p["liquid_alpha_on"]),
            kappa_u16=int(p["kappa"]),
            bonds_ma=int(p["bonds_moving_average"]),
            bonds_penalty_u16=int(p["bonds_penalty"]),
            alpha_low_u16=int(av[0]),
            alpha_high_u16=int(av[1]),
            alpha_steepness=int(p["alpha_sigmoid_steepness"]),
            bonds_reset_on=bool(p.get("bonds_reset_on", False)),
        )

        # Persist state into global hotkey maps
        inc_g = np.zeros(M, dtype=float)
        con_g = np.zeros(M, dtype=float)
        step_div = np.zeros(M, dtype=float)
        for i_l, i_g in enumerate(ext_idx):
            prev_con_hk[i_g] = C_out[i_l]
            con_g[i_g] = C_out[i_l]
            inc_g[i_g] = inc_out[i_l]
            step_div[i_g] = div_out[i_l]
            for j_l, j_g in enumerate(ext_idx):
                prev_B0_hk[i_g, j_g] = E_out[i_l, j_l]

        con_history.append(con_g)
        inc_history.append(inc_g)
        div_accum += step_div
        last_div = step_div

    # Measure mean miner incentive L1/2 turnover between consecutive epochs
    turnovers = [
        float(0.5 * np.abs(inc_history[i] - inc_history[i - 1]).sum())
        for i in range(1, len(inc_history))
    ]
    mean_turnover = float(np.mean(turnovers)) if turnovers else 0.0
    avg_div = div_accum / max(1, len(epochs))
    copier_avg = float(avg_div[copier_idx]) if add_copier else None
    return avg_div, last_div, copier_avg, mean_turnover


def run_whatif(
    epochs: list[dict[str, Any]],
    overrides: dict[str, Any] | None = None,
    *,
    add_copier: bool = False,
    copier_stake_frac: float = 0.10,
    copier_lags: tuple[int, ...] = (0, 1, 2, 3),
    top_k: int = 10,
) -> dict[str, Any]:
    """Executes baseline drift check, counterfactual override replay, and optional copier sweep."""
    if not epochs:
        raise ValueError("epochs must contain at least one epoch snapshot.")

    overrides = overrides or {}
    netuid = int(epochs[0]["netuid"])
    blocks = [int(ep["epoch_block"]) for ep in epochs]
    last_ep = epochs[-1]
    last_n = int(last_ep["n"])
    last_m = last_ep["mechanisms"][0]
    chain_last_div = _norm(np.asarray(last_m["dividends"], dtype=float) / U16)

    # Global hotkey ordering matching _chain_epochs
    all_hotkeys: list[str] = []
    hk_to_idx: dict[str, int] = {}
    for ep in epochs:
        for u, hk in enumerate(ep.get("hotkeys") or []):
            key = hk or f"uid:{u}"
            if key not in hk_to_idx:
                hk_to_idx[key] = len(all_hotkeys)
                all_hotkeys.append(key)

    base_avg, base_last, _, mean_turnover = _chain_epochs(epochs, None)
    cf_avg, cf_last, _, _ = _chain_epochs(epochs, overrides)

    # Multi-epoch zero-override baseline drift vs actual chain dividends at final epoch
    chain_last_g = np.zeros(len(all_hotkeys), dtype=float)
    last_hks = last_ep.get("hotkeys") or [f"uid:{u}" for u in range(last_n)]
    for u in range(last_n):
        key = last_hks[u] or f"uid:{u}"
        chain_last_g[hk_to_idx[key]] = chain_last_div[u]

    drift_max_pp = float(100.0 * np.abs(base_last - chain_last_g).max())
    drift_l1_half = float(50.0 * np.abs(base_last - chain_last_g).sum())

    # Top validator dividend deltas (average across replayed epochs)
    deltas = []
    for i, hk in enumerate(all_hotkeys):
        b_pct = float(100.0 * base_avg[i])
        c_pct = float(100.0 * cf_avg[i])
        if b_pct > 0.001 or c_pct > 0.001:
            deltas.append({
                "hotkey": hk,
                "baseline_div_pct": round(b_pct, 4),
                "counterfactual_div_pct": round(c_pct, 4),
                "delta_pp": round(c_pct - b_pct, 4),
            })
    deltas.sort(key=lambda d: (-abs(d["delta_pp"]), -d["baseline_div_pct"]))

    copier_results: list[dict[str, Any]] = []
    if add_copier:
        for lag in copier_lags:
            _, _, c_avg, _ = _chain_epochs(
                epochs,
                overrides,
                copier_stake_frac=copier_stake_frac,
                copier_lag=lag,
            )
            share_pct = 100.0 * (c_avg or 0.0)
            copier_results.append({
                "lag_epochs": int(lag),
                "copier_stake_pct": round(100.0 * copier_stake_frac, 2),
                "copier_avg_div_share_pct": round(share_pct, 4),
                "roi_per_stake": round((c_avg or 0.0) / max(1e-9, copier_stake_frac), 4),
            })

    return {
        "netuid": netuid,
        "epochs_count": len(epochs),
        "start_block": blocks[0],
        "end_block": blocks[-1],
        "overrides": overrides,
        "original_params_start": epochs[0]["params"],
        "mean_miner_turnover_l1_half": round(mean_turnover, 4),
        "baseline_multi_epoch_drift": {
            "final_block": blocks[-1],
            "max_div_err_pp": round(drift_max_pp, 5),
            "l1_half_div_err_pct": round(drift_l1_half, 5),
        },
        "top_validator_deltas": deltas[:top_k],
        "virtual_copier_sweep": copier_results,
        "assumption": FIXED_BEHAVIOR_ASSUMPTION,
    }
