# Copyright 2026 Antigravity Clean-Room Contributors
# Licensed under the Apache License, Version 2.0
#
# Multi-epoch counterfactual simulator (`prooftensor whatif`).
# Replays consecutive real mainnet epochs with user-specified parameter overrides,
# supporting Classic Yuma, Yuma3, Liquid Alpha, EpochConsensus::Null, and
# multi-mechanism subnets.
#
# Always reports:
#   1. Zero-override multi-epoch baseline drift vs actual on-chain u16 dividends.
#   2. Per-validator dividend delta (percentage points) under counterfactual settings.
#   3. Optional virtual weight-copier ROI across delay lags (0, 1, 2, 3 epochs),
#      excluding warmup epochs so cold-start zeros never distort ROI.
#      - lag == 0: same-epoch plaintext copying of honest consensus C_honest(t).
#      - lag >= 1: delayed copying of consensus C(t - lag).
#   4. Explicit fixed-behavior assumption disclosure.

from __future__ import annotations

from typing import Any

import numpy as np

from prooftensor.replay import U16, _norm, _sparse_to_dense, replay_mechanism_arrays

FIXED_BEHAVIOR_ASSUMPTION = (
    "Holds historical validator weights and stakes fixed across epochs; "
    "does not predict strategic re-optimization after a parameter change."
)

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

_INT_BOUNDS = {
    "kappa": (0, 65535),
    "bonds_penalty": (0, 65535),
    "alpha_low": (0, 65535),
    "alpha_high": (0, 65535),
    "bonds_moving_average": (0, 1_000_000),
    "alpha_sigmoid_steepness": (-32768, 32767),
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
            try:
                iv = int(v.strip())
            except ValueError as exc:
                raise ValueError(f"Integer value expected for '{key}', got '{v}'.") from exc
            lo, hi = _INT_BOUNDS[canon]
            if not (lo <= iv <= hi):
                raise ValueError(f"Override '{key}'={iv} out of allowed range [{lo}, {hi}].")
            out[canon] = iv
    if "alpha_low" in out and "alpha_high" in out and out["alpha_low"] > out["alpha_high"]:
        raise ValueError(f"alpha_low ({out['alpha_low']}) must be <= alpha_high ({out['alpha_high']}).")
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
    if ("alpha_low" in overrides or "alpha_high" in overrides) and av[0] > av[1]:
        raise ValueError(f"alpha_low ({av[0]}) must be <= alpha_high ({av[1]}).")
    p["alpha_values"] = av
    return p


def _chain_epochs(
    epochs: list[dict[str, Any]],
    overrides: dict[str, Any] | None,
    *,
    copier_stake_frac: float = 0.0,
    copier_lag: int = 0,
    warmup_epochs: int = 0,
) -> tuple[np.ndarray, np.ndarray, float | None, float | None, float]:
    """Chains consecutive real epochs forward across ALL mechanisms carrying B0 & prev_consensus.

    Returns `(avg_div_share, final_div_share, copier_post_warmup_avg_share, copier_final_div_share, miner_turnover_mean)`.
    """
    all_hotkeys: list[str] = []
    hk_to_idx: dict[str, int] = {}
    max_mechs = max(len(ep.get("mechanisms") or []) for ep in epochs)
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
    copier_accum = 0.0
    copier_cnt = 0
    last_div = np.zeros(M, dtype=float)

    prev_B0_hk = [np.zeros((M, M), dtype=float) for _ in range(max_mechs)]
    prev_con_hk = [np.zeros(M, dtype=float) for _ in range(max_mechs)]
    con_history: list[list[np.ndarray]] = []
    inc_history: list[np.ndarray] = []

    for t, ep in enumerate(epochs):
        n = int(ep["n"])
        mechs = ep["mechanisms"]
        p = _apply_overrides(ep["params"], overrides or {})
        av = p["alpha_values"]
        ec = str(p.get("epoch_consensus", "yuma"))

        hks = [hk or f"uid:{u}" for u, hk in enumerate(ep.get("hotkeys") or [f"uid:{u}" for u in range(n)])]
        local_idx = [hk_to_idx[h] for h in hks]

        S_local = np.asarray(ep["stake_weight"], dtype=float) / U16
        active_local = np.asarray(ep["active"], dtype=float)
        permit_local = np.asarray(ep["validator_permit_pre"], dtype=float)
        reg_local = np.asarray(ep["block_at_registration"], dtype=float)
        null_ov_local = (
            np.asarray(ep["null_stake_est"], dtype=float)
            if "null_stake_est" in ep and len(ep["null_stake_est"]) == n
            else None
        )

        split_raw = np.asarray(ep.get("mechanism_emission_split", [U16] * len(mechs)), dtype=float)
        split_w = _norm(split_raw) if float(split_raw.sum()) > 0 else np.full(len(mechs), 1.0 / max(1, len(mechs)))

        step_div = np.zeros(M, dtype=float)
        step_inc = np.zeros(M, dtype=float)
        ep_cons: list[np.ndarray] = []

        for midx, m in enumerate(mechs):
            W_local = _sparse_to_dense(m["weights_sparse"], n, scale=1.0)
            lu_local = np.asarray(m["last_update"], dtype=float)
            if t == 0:
                B0_local = _sparse_to_dense(m["bonds_pre_sparse"], n, scale=U16)
                prev_con_local = np.asarray(m["prev_consensus"], dtype=float) / U16
                for i_l, i_g in enumerate(local_idx):
                    prev_con_hk[midx][i_g] = prev_con_local[i_l]
                    for j_l, j_g in enumerate(local_idx):
                        prev_B0_hk[midx][i_g, j_g] = B0_local[i_l, j_l]
            else:
                B0_local = np.zeros((n, n), dtype=float)
                prev_con_local = np.zeros(n, dtype=float)
                for i_l, i_g in enumerate(local_idx):
                    prev_con_local[i_l] = prev_con_hk[midx][i_g]
                    for j_l, j_g in enumerate(local_idx):
                        B0_local[i_l, j_l] = prev_B0_hk[midx][i_g, j_g]

            # Honest consensus for true same-epoch copying (lag == 0)
            c_honest_local: np.ndarray | None = None
            if add_copier and copier_lag == 0:
                c_honest_local, _, _, _ = replay_mechanism_arrays(
                    W_raw=W_local,
                    B0_raw=B0_local,
                    S=S_local,
                    active=active_local,
                    permit_pre=permit_local,
                    last_update=lu_local,
                    block_at_reg=reg_local,
                    prev_consensus=prev_con_local,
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
                    epoch_consensus=ec,
                    null_div_override=null_ov_local,
                )

            if add_copier:
                n_aug = n + 1
                W_aug = np.zeros((n_aug, n_aug), dtype=float)
                W_aug[:n, :n] = W_local
                B0_aug = np.zeros((n_aug, n_aug), dtype=float)
                B0_aug[:n, :n] = B0_local
                for j_l, j_g in enumerate(local_idx):
                    B0_aug[n, j_l] = prev_B0_hk[midx][copier_idx, j_g]
                if copier_lag == 0 and c_honest_local is not None:
                    W_aug[n, :n] = c_honest_local
                elif copier_lag >= 1 and len(con_history) >= copier_lag:
                    src_con = con_history[t - copier_lag][midx]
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
                null_base_sum = float(null_ov_local.sum()) if null_ov_local is not None else 0.0
                copier_null = null_base_sum * (copier_stake_frac / max(1e-9, 1.0 - copier_stake_frac))
                null_ov_aug = (
                    np.concatenate([null_ov_local, [copier_null]])
                    if null_ov_local is not None
                    else None
                )
                ext_idx = local_idx + [copier_idx]
            else:
                W_aug, B0_aug, S_aug = W_local, B0_local, S_local
                active_aug, permit_aug, lu_aug, reg_aug = active_local, permit_local, lu_local, reg_local
                prev_con_aug = prev_con_local
                null_ov_aug = null_ov_local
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
                epoch_consensus=ec,
                null_div_override=null_ov_aug,
            )

            con_g = np.zeros(M, dtype=float)
            mw = float(split_w[midx])
            for i_l, i_g in enumerate(ext_idx):
                prev_con_hk[midx][i_g] = C_out[i_l]
                con_g[i_g] = C_out[i_l]
                step_inc[i_g] += mw * inc_out[i_l]
                step_div[i_g] += mw * div_out[i_l]
                for j_l, j_g in enumerate(ext_idx):
                    prev_B0_hk[midx][i_g, j_g] = E_out[i_l, j_l]
            ep_cons.append(con_g)

        step_div = _norm(step_div)
        step_inc = _norm(step_inc)
        con_history.append(ep_cons)
        inc_history.append(step_inc)
        div_accum += step_div
        last_div = step_div

        if add_copier and t >= warmup_epochs:
            copier_accum += float(step_div[copier_idx])
            copier_cnt += 1

    turnovers = [
        float(0.5 * np.abs(inc_history[i] - inc_history[i - 1]).sum())
        for i in range(1, len(inc_history))
    ]
    mean_turnover = float(np.mean(turnovers)) if turnovers else 0.0
    avg_div = div_accum / max(1, len(epochs))
    copier_avg = (copier_accum / copier_cnt) if (add_copier and copier_cnt > 0) else None
    copier_final = float(last_div[copier_idx]) if add_copier else None
    return avg_div, last_div, copier_avg, copier_final, mean_turnover


def run_whatif(
    epochs: list[dict[str, Any]],
    overrides: dict[str, Any] | None = None,
    *,
    add_copier: bool = False,
    copier_stake_frac: float = 0.10,
    copier_lags: tuple[int, ...] = (0, 1, 2, 3),
    warmup_epochs: int | None = None,
    top_k: int = 10,
) -> dict[str, Any]:
    """Executes baseline drift check, counterfactual override replay, and optional copier sweep."""
    if not epochs:
        raise ValueError("epochs must contain at least one epoch snapshot.")
    if add_copier and not (0.0 < copier_stake_frac < 1.0):
        raise ValueError(f"copier_stake_frac must be in (0, 1), got {copier_stake_frac}.")
    if warmup_epochs is not None and not (0 <= warmup_epochs < len(epochs)):
        raise ValueError(f"warmup_epochs must be in [0, {len(epochs) - 1}], got {warmup_epochs}.")

    overrides = overrides or {}
    netuid = int(epochs[0]["netuid"])
    blocks = [int(ep["epoch_block"]) for ep in epochs]
    last_ep = epochs[-1]
    last_n = int(last_ep["n"])
    last_m = last_ep["mechanisms"][0]
    chain_last_div = np.asarray(last_m["dividends"], dtype=float) / U16

    all_hotkeys: list[str] = []
    hk_to_idx: dict[str, int] = {}
    for ep in epochs:
        for u, hk in enumerate(ep.get("hotkeys") or []):
            key = hk or f"uid:{u}"
            if key not in hk_to_idx:
                hk_to_idx[key] = len(all_hotkeys)
                all_hotkeys.append(key)

    base_avg, base_last, _, _, mean_turnover = _chain_epochs(epochs, None)
    cf_avg, cf_last, _, _, _ = _chain_epochs(epochs, overrides)

    chain_last_g = np.zeros(len(all_hotkeys), dtype=float)
    last_hks = last_ep.get("hotkeys") or [f"uid:{u}" for u in range(last_n)]
    for u in range(last_n):
        key = last_hks[u] or f"uid:{u}"
        chain_last_g[hk_to_idx[key]] = chain_last_div[u]

    drift_max_pp = float(100.0 * np.abs(base_last - chain_last_g).max())
    drift_l1_half = float(50.0 * np.abs(base_last - chain_last_g).sum())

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

    max_lag = max(copier_lags) if copier_lags else 0
    if warmup_epochs is not None:
        warmup_ep = int(warmup_epochs)
    elif len(epochs) > max_lag:
        warmup_ep = int(max_lag)
    else:
        warmup_ep = max(0, len(epochs) - 1)

    eff_params = _apply_overrides(epochs[0]["params"], overrides)
    has_bond_ema = (
        str(eff_params.get("epoch_consensus", "yuma")) != "null"
        and (int(eff_params.get("bonds_moving_average", 0)) > 0 or bool(eff_params.get("liquid_alpha_on", False)))
    )
    bond_warmup_note = (
        "This subnet uses EMA bonds (bonds_moving_average > 0 or Liquid Alpha). "
        "Delayed copiers (lag >= 1) start with B0=0 after waiting `lag` epochs, so post-warmup "
        "avg ROI blends EMA bond buildup with weight staleness. Inspect final_epoch_roi_per_stake "
        "for the most converged epoch (or pass a longer window / higher --warmup-epochs)."
        if (add_copier and has_bond_ema)
        else None
    )

    copier_results: list[dict[str, Any]] = []
    if add_copier:
        for lag in copier_lags:
            eff_warmup = warmup_ep if warmup_epochs is not None or len(epochs) > max_lag else min(lag, max(0, len(epochs) - 1))
            _, _, c_avg, c_final, _ = _chain_epochs(
                epochs,
                overrides,
                copier_stake_frac=copier_stake_frac,
                copier_lag=lag,
                warmup_epochs=eff_warmup,
            )
            share_pct = 100.0 * (c_avg or 0.0)
            copier_results.append({
                "lag_epochs": int(lag),
                "copier_stake_pct": round(100.0 * copier_stake_frac, 2),
                "copier_avg_div_share_pct": round(share_pct, 4),
                "roi_per_stake": round((c_avg or 0.0) / max(1e-9, copier_stake_frac), 4),
                "final_epoch_roi_per_stake": round((c_final or 0.0) / max(1e-9, copier_stake_frac), 4),
                "warmup_epochs_excluded": int(eff_warmup),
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
        "warmup_epochs_excluded": int(warmup_ep),
        "bond_warmup_note": bond_warmup_note,
        "assumption": FIXED_BEHAVIOR_ASSUMPTION,
    }
