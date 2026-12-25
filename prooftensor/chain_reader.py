# Copyright 2026 Antigravity Clean-Room Contributors
# Licensed under the Apache License, Version 2.0
#
# Pure-Python Bittensor Substrate SCALE JSON-RPC reader for `prooftensor replay/lint/whatif`.
# Zero C-extension wheels required (runs natively on Windows, Linux, and macOS).
#
# Storage hashers verified live against Finney (`node-subtensor@602`) and Archive RPC:
# - Identity(u16 LE): LastMechansimStepBlock, SubnetworkN, Kappa, BondsMovingAverage,
#   BondsPenalty, AlphaValues, AlphaSigmoidSteepness, BondsResetOn,
#   CommitRevealWeightsEnabled, Tempo, ActivityCutoff, SubnetOwnerHotkey,
#   Incentive, Dividends, Consensus, StakeWeight, ValidatorPermit, Active, LastUpdate,
#   and 2-key maps Weights, Bonds, BlockAtRegistration, Keys.
# - Blake2_128Concat(u16 LE): Yuma3On, LiquidAlphaOn.
# - Twox64Concat(u16 LE): MechanismCountCurrent, MechanismEmissionSplit.
#
# Mechanism storage index convention (from raofoundation/subtensor & bittensor SDK v11):
#   storage_index = mechid * GLOBAL_MAX_SUBNET_COUNT + netuid   (GLOBAL_MAX_SUBNET_COUNT = 4096)

from __future__ import annotations

import hashlib
import json
import struct
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from prooftensor.subtensor_rpc import pubkey_to_ss58, ss58_to_pubkey, twox128, xxhash64

FINNEY_RPC = "https://entrypoint-finney.opentensor.ai:443"
ARCHIVE_RPC = "https://archive.chain.opentensor.ai:443"
GLOBAL_MAX_SUBNET_COUNT = 4096
U16_MAX = 65535

# Runtime defaults matching raofoundation/subtensor pallet constants (verified on Finney node-subtensor@602)
DEFAULT_KAPPA = 32767
DEFAULT_BONDS_MOVING_AVERAGE = 900_000
DEFAULT_BONDS_PENALTY = 65535
DEFAULT_ALPHA_VALUES = (45875, 58982)  # (AlphaLow=0.70, AlphaHigh=0.90)
DEFAULT_ALPHA_STEEPNESS = 1000         # 10.00 scaled by 100
DEFAULT_TEMPO = 360
DEFAULT_ACTIVITY_CUTOFF = 5000


def _h_identity(b: bytes) -> bytes:
    return b


def _h_twox64_concat(b: bytes) -> bytes:
    return struct.pack("<Q", xxhash64(b, 0)) + b


def _h_blake2_128_concat(b: bytes) -> bytes:
    return hashlib.blake2b(b, digest_size=16).digest() + b


def _storage_key(item: str, *args: bytes, hasher: str = "identity") -> str:
    h_fn = {
        "identity": _h_identity,
        "twox64": _h_twox64_concat,
        "blake128": _h_blake2_128_concat,
    }[hasher]
    key = twox128("SubtensorModule") + twox128(item)
    for arg in args:
        key += h_fn(arg).hex()
    return "0x" + key


def _u16(n: int) -> bytes:
    return struct.pack("<H", int(n))


# ---------------------------------------------------------------------------
# Minimal pure-Python SCALE decoders
# ---------------------------------------------------------------------------

def _read_compact(buf: bytes, offset: int = 0) -> tuple[int, int]:
    mode = buf[offset] & 0x03
    if mode == 0:
        return buf[offset] >> 2, offset + 1
    if mode == 1:
        val = struct.unpack_from("<H", buf, offset)[0] >> 2
        return val, offset + 2
    if mode == 2:
        val = struct.unpack_from("<I", buf, offset)[0] >> 2
        return val, offset + 4
    byte_len = (buf[offset] >> 2) + 4
    val = int.from_bytes(buf[offset + 1 : offset + 1 + byte_len], "little")
    return val, offset + 1 + byte_len


def _hex_to_bytes(val: str | None) -> bytes | None:
    if not val or val == "0x":
        return None
    return bytes.fromhex(val[2:] if val.startswith("0x") else val)


def decode_u8(hex_val: str | None, default: int | None = None) -> int | None:
    b = _hex_to_bytes(hex_val)
    if b is None or len(b) < 1:
        return default
    return int(b[0])


def decode_u16(hex_val: str | None, default: int | None = None) -> int | None:
    b = _hex_to_bytes(hex_val)
    if b is None or len(b) < 2:
        return default
    return struct.unpack_from("<H", b, 0)[0]


def decode_i16(hex_val: str | None, default: int | None = None) -> int | None:
    b = _hex_to_bytes(hex_val)
    if b is None or len(b) < 2:
        return default
    return struct.unpack_from("<h", b, 0)[0]


def decode_u64(hex_val: str | None, default: int | None = None) -> int | None:
    b = _hex_to_bytes(hex_val)
    if b is None or len(b) < 8:
        return default
    return struct.unpack_from("<Q", b, 0)[0]


def decode_bool(hex_val: str | None, default: bool = False) -> bool:
    b = _hex_to_bytes(hex_val)
    if b is None or len(b) < 1:
        return default
    return bool(b[0])


def decode_u16_pair(hex_val: str | None, default: tuple[int, int] | None = None) -> tuple[int, int] | None:
    b = _hex_to_bytes(hex_val)
    if b is None or len(b) < 4:
        return default
    return struct.unpack_from("<HH", b, 0)


def decode_vec_u16(hex_val: str | None) -> list[int]:
    b = _hex_to_bytes(hex_val)
    if b is None:
        return []
    count, off = _read_compact(b, 0)
    return list(struct.unpack_from(f"<{count}H", b, off)) if count > 0 else []


def decode_vec_u64(hex_val: str | None) -> list[int]:
    b = _hex_to_bytes(hex_val)
    if b is None:
        return []
    count, off = _read_compact(b, 0)
    return list(struct.unpack_from(f"<{count}Q", b, off)) if count > 0 else []


def decode_vec_bool(hex_val: str | None) -> list[int]:
    b = _hex_to_bytes(hex_val)
    if b is None:
        return []
    count, off = _read_compact(b, 0)
    return [1 if b[off + i] else 0 for i in range(count)]


def decode_vec_pairs_u16(hex_val: str | None) -> list[list[int]]:
    b = _hex_to_bytes(hex_val)
    if b is None:
        return []
    count, off = _read_compact(b, 0)
    out: list[list[int]] = []
    for _ in range(count):
        j, v = struct.unpack_from("<HH", b, off)
        off += 4
        out.append([int(j), int(v)])
    return out


def decode_ss58(hex_val: str | None) -> str | None:
    b = _hex_to_bytes(hex_val)
    if b is None or len(b) < 32:
        return None
    return pubkey_to_ss58(b[:32], prefix=42)


# ---------------------------------------------------------------------------
# RPC client with retries and chunked batch storage queries
# ---------------------------------------------------------------------------

def rpc_call_retry(
    url: str,
    method: str,
    params: list[Any] | None = None,
    *,
    timeout: int = 20,
    retries: int = 4,
) -> Any:
    body = json.dumps({"id": 1, "jsonrpc": "2.0", "method": method, "params": params or []}).encode("utf-8")
    last_err: Exception | None = None
    for attempt in range(retries):
        req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
            if "error" in payload:
                raise RuntimeError(f"RPC error ({method}): {payload['error']}")
            return payload.get("result")
        except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError, RuntimeError) as exc:
            last_err = exc
            if isinstance(exc, urllib.error.HTTPError) and exc.code in (400, 404):
                raise
            if attempt + 1 < retries:
                time.sleep(0.5 * (2 ** attempt))
    raise RuntimeError(f"RPC failed after {retries} attempts ({url}, {method}): {last_err}")


def batch_get_storage(
    url: str,
    keys: list[str],
    block_hash: str,
    *,
    chunk_size: int = 512,
) -> dict[str, str | None]:
    """Fetches many storage keys at a specific block hash using state_queryStorageAt."""
    out: dict[str, str | None] = {}
    for i in range(0, len(keys), chunk_size):
        chunk = keys[i : i + chunk_size]
        res = rpc_call_retry(url, "state_queryStorageAt", [chunk, block_hash])
        if res and isinstance(res, list) and "changes" in res[0]:
            for k, v in res[0]["changes"]:
                out[k.lower()] = v
        else:
            for k in chunk:
                out[k.lower()] = None
    return out


def _get_block_hash(url: str, block: int | None) -> tuple[int, str]:
    if block is None:
        hdr = rpc_call_retry(url, "chain_getHeader")
        bnum = int(hdr["number"], 16)
        bhash = rpc_call_retry(url, "chain_getBlockHash", [bnum])
        return bnum, bhash
    bhash = rpc_call_retry(url, "chain_getBlockHash", [int(block)])
    if not bhash:
        raise RuntimeError(f"Block hash not found for block {block} on {url}")
    return int(block), bhash


def _get_sparse_matrix(
    url: str,
    item: str,
    storage_index: int,
    n: int,
    block_hash: str,
) -> list[list[list[int]]]:
    """Returns dense-indexed list of sparse rows: rows[uid] = [[target_uid, u16_val], ...]."""
    keys = [_storage_key(item, _u16(storage_index), _u16(u)) for u in range(n)]
    vals = batch_get_storage(url, keys, block_hash)
    rows: list[list[list[int]]] = []
    for k in keys:
        rows.append(decode_vec_pairs_u16(vals.get(k.lower())))
    return rows


def get_total_networks(rpc_url: str = FINNEY_RPC) -> int:
    key = "0x" + twox128("SubtensorModule") + twox128("TotalNetworks")
    raw = rpc_call_retry(rpc_url, "state_getStorage", [key])
    val = decode_u16(raw)
    return int(val or 0)


def _pad_list(xs: list[int], n: int) -> list[int]:
    if len(xs) >= n:
        return xs[:n]
    return xs + [0] * (n - len(xs))


def load_subnet_epoch(
    netuid: int,
    block: int | None = None,
    *,
    rpc_url: str = ARCHIVE_RPC,
    include_keys: bool = True,
) -> dict[str, Any]:
    """Loads a complete real mainnet epoch snapshot (supports multi-mechanism subnets)."""
    if netuid < 1:
        raise ValueError(f"netuid must be >= 1 (root subnet 0 excluded), got {netuid}")

    # Resolve target epoch block B (if block is None, use LastMechansimStepBlock of mechanism 0)
    _, latest_hash = _get_block_hash(rpc_url, block)
    step_k0 = _storage_key("LastMechansimStepBlock", _u16(netuid))
    mech_cnt_k = _storage_key("MechanismCountCurrent", _u16(netuid), hasher="twox64")
    mech_split_k = _storage_key("MechanismEmissionSplit", _u16(netuid), hasher="twox64")
    init_vals = batch_get_storage(rpc_url, [step_k0, mech_cnt_k, mech_split_k], latest_hash)

    step_b = decode_u64(init_vals.get(step_k0.lower()))
    if step_b is None:
        raise RuntimeError(f"Subnet {netuid} has no LastMechansimStepBlock at block={block or 'latest'}")
    epoch_block = int(step_b)
    pre_block = epoch_block - 1

    _, b_hash = _get_block_hash(rpc_url, epoch_block)
    _, pre_hash = _get_block_hash(rpc_url, pre_block)

    # Read subnet-level metadata at B and pre (B-1)
    nb = _u16(netuid)
    k_n = _storage_key("SubnetworkN", nb)
    k_mc = _storage_key("MechanismCountCurrent", nb, hasher="twox64")
    k_ms = _storage_key("MechanismEmissionSplit", nb, hasher="twox64")
    k_owner = _storage_key("SubnetOwnerHotkey", nb)
    k_stake = _storage_key("StakeWeight", nb)
    k_active = _storage_key("Active", nb)
    b_keys = [k_n, k_mc, k_ms, k_owner, k_stake, k_active]

    k_permit = _storage_key("ValidatorPermit", nb)
    k_y3 = _storage_key("Yuma3On", nb, hasher="blake128")
    k_la = _storage_key("LiquidAlphaOn", nb, hasher="blake128")
    k_kappa = _storage_key("Kappa", nb)
    k_ma = _storage_key("BondsMovingAverage", nb)
    k_pen = _storage_key("BondsPenalty", nb)
    k_av = _storage_key("AlphaValues", nb)
    k_steep = _storage_key("AlphaSigmoidSteepness", nb)
    k_reset = _storage_key("BondsResetOn", nb)
    k_cr = _storage_key("CommitRevealWeightsEnabled", nb)
    k_tempo = _storage_key("Tempo", nb)
    k_cutoff = _storage_key("ActivityCutoff", nb)
    k_ec = _storage_key("SubnetEpochConsensus", nb)
    pre_keys = [k_permit, k_y3, k_la, k_kappa, k_ma, k_pen, k_av, k_steep, k_reset, k_cr, k_tempo, k_cutoff, k_ec]

    b_map = batch_get_storage(rpc_url, b_keys, b_hash)
    pre_map = batch_get_storage(rpc_url, pre_keys, pre_hash)

    n = decode_u16(b_map.get(k_n.lower()), 0) or 0
    if n == 0:
        raise RuntimeError(f"Subnet {netuid} has SubnetworkN=0 at block {epoch_block}")

    mech_count = decode_u16(b_map.get(k_mc.lower()))
    # Note: MechanismCountCurrent is a single u8 byte on some runtimes; fall back cleanly!
    if mech_count is None:
        raw_mc = _hex_to_bytes(b_map.get(k_mc.lower()))
        mech_count = int(raw_mc[0]) if raw_mc else 1
    if mech_count < 1:
        mech_count = 1

    raw_split = decode_vec_u16(b_map.get(k_ms.lower()))
    if len(raw_split) == mech_count and sum(raw_split) > 0:
        mech_split = raw_split
    else:
        mech_split = [U16_MAX // mech_count] * mech_count

    owner_hotkey = decode_ss58(b_map.get(k_owner.lower()))
    stake_weight = _pad_list(decode_vec_u16(b_map.get(k_stake.lower())), n)
    active = _pad_list(decode_vec_bool(b_map.get(k_active.lower())), n)
    permit = _pad_list(decode_vec_bool(pre_map.get(k_permit.lower())), n)

    reg_keys = [_storage_key("BlockAtRegistration", nb, _u16(u)) for u in range(n)]
    reg_map = batch_get_storage(rpc_url, reg_keys, b_hash)
    block_at_reg = [int(decode_u64(reg_map.get(k.lower()), 0) or 0) for k in reg_keys]

    hotkeys: list[str] = []
    owner_uid: int | None = None
    if include_keys or owner_hotkey is not None:
        hk_keys = [_storage_key("Keys", nb, _u16(u)) for u in range(n)]
        hk_map = batch_get_storage(rpc_url, hk_keys, b_hash)
        for u, k in enumerate(hk_keys):
            hk = decode_ss58(hk_map.get(k.lower())) or ""
            hotkeys.append(hk)
            if owner_hotkey and hk == owner_hotkey:
                owner_uid = u

    yuma3_on = decode_bool(pre_map.get(k_y3.lower()), False)
    liquid_alpha_on = decode_bool(pre_map.get(k_la.lower()), False)
    kappa = decode_u16(pre_map.get(k_kappa.lower()), DEFAULT_KAPPA)
    bonds_ma = decode_u64(pre_map.get(k_ma.lower()), DEFAULT_BONDS_MOVING_AVERAGE)
    bonds_penalty = decode_u16(pre_map.get(k_pen.lower()), DEFAULT_BONDS_PENALTY)
    alpha_values = list(decode_u16_pair(pre_map.get(k_av.lower()), DEFAULT_ALPHA_VALUES) or DEFAULT_ALPHA_VALUES)
    alpha_steepness = decode_i16(pre_map.get(k_steep.lower()), DEFAULT_ALPHA_STEEPNESS)
    bonds_reset_on = decode_bool(pre_map.get(k_reset.lower()), False)
    cr_enabled = decode_bool(pre_map.get(k_cr.lower()), False)
    tempo = decode_u16(pre_map.get(k_tempo.lower()), DEFAULT_TEMPO)
    activity_cutoff = decode_u16(pre_map.get(k_cutoff.lower()), DEFAULT_ACTIVITY_CUTOFF)
    epoch_consensus = "null" if decode_u8(pre_map.get(k_ec.lower()), 0) == 1 else "yuma"

    # Fetch per-mechanism state using storage_index = mechid * 4096 + netuid
    mechanisms: list[dict[str, Any]] = []
    mech0_prev_step = 0
    for mechid in range(mech_count):
        sidx = mechid * GLOBAL_MAX_SUBNET_COUNT + netuid
        sb = _u16(sidx)
        m_step_k = _storage_key("LastMechansimStepBlock", sb)
        m_lu_k = _storage_key("LastUpdate", sb)
        m_inc_k = _storage_key("Incentive", sb)
        m_div_k = _storage_key("Dividends", sb)
        m_con_k = _storage_key("Consensus", sb)
        mb_map = batch_get_storage(rpc_url, [m_step_k, m_lu_k, m_inc_k, m_div_k, m_con_k], b_hash)
        mp_map = batch_get_storage(rpc_url, [m_step_k, m_con_k], pre_hash)

        m_step = int(decode_u64(mb_map.get(m_step_k.lower()), epoch_block) or epoch_block)
        m_prev_step = int(decode_u64(mp_map.get(m_step_k.lower()), 0) or 0)
        # Note: use pre_block=m_step-1 if this mechanism stepped at a slightly different block
        m_pre_hash = pre_hash
        if m_step > 1 and m_step != epoch_block:
            _, m_pre_hash = _get_block_hash(rpc_url, m_step - 1)
            mp_map2 = batch_get_storage(rpc_url, [m_step_k, m_con_k], m_pre_hash)
            m_prev_step = int(decode_u64(mp_map2.get(m_step_k.lower()), 0) or 0)
            m_prev_con = _pad_list(decode_vec_u16(mp_map2.get(m_con_k.lower())), n)
        else:
            m_prev_con = _pad_list(decode_vec_u16(mp_map.get(m_con_k.lower())), n)
        # On-chain LastMechansimStepBlock is keyed by subnet netuid (mech 0); secondary
        # mechanisms return None/0, which would otherwise wipe all historical bonds B0!
        if mechid == 0:
            mech0_prev_step = m_prev_step
        elif m_prev_step == 0 and mech0_prev_step > 0:
            m_prev_step = mech0_prev_step

        m_b_hash = b_hash
        if m_step != epoch_block:
            _, m_b_hash = _get_block_hash(rpc_url, m_step)

        weights_sparse = _get_sparse_matrix(rpc_url, "Weights", sidx, n, m_b_hash)
        bonds_pre_sparse = _get_sparse_matrix(rpc_url, "Bonds", sidx, n, m_pre_hash)
        bonds_post_sparse = _get_sparse_matrix(rpc_url, "Bonds", sidx, n, m_b_hash)

        mechanisms.append({
            "mechid": mechid,
            "storage_index": sidx,
            "emission_split": int(mech_split[mechid]),
            "step_block": m_step,
            "prev_step_block": m_prev_step,
            "last_update": _pad_list(decode_vec_u64(mb_map.get(m_lu_k.lower())), n),
            "incentive": _pad_list(decode_vec_u16(mb_map.get(m_inc_k.lower())), n),
            "dividends": _pad_list(decode_vec_u16(mb_map.get(m_div_k.lower())), n),
            "consensus": _pad_list(decode_vec_u16(mb_map.get(m_con_k.lower())), n),
            "prev_consensus": m_prev_con,
            "weights_sparse": weights_sparse,
            "bonds_pre_sparse": bonds_pre_sparse,
            "bonds_post_sparse": bonds_post_sparse,
        })

    # For EpochConsensus::Null subnets, recover sub-threshold stake tail from TotalHotkeyAlpha
    # because StakeWeight is min_stake-filtered (run_epoch.rs:755) while Null dividends use
    # unfiltered total_stake (run_epoch.rs:933).
    null_stake_est: list[float] | None = None
    if epoch_consensus == "null" and hotkeys:
        k_tw = "0x" + twox128("SubtensorModule") + twox128("TaoWeight")
        k_ms = "0x" + twox128("SubtensorModule") + twox128("StakeThreshold")
        idxs: list[int] = []
        keys_an: list[str] = []
        keys_a0: list[str] = []
        for u, hk in enumerate(hotkeys):
            if not hk:
                continue
            try:
                pk = ss58_to_pubkey(hk)
            except ValueError:
                continue
            idxs.append(u)
            base_k = _storage_key("TotalHotkeyAlpha", pk, hasher="blake128")
            keys_an.append(base_k + _u16(netuid).hex())
            keys_a0.append(base_k + _u16(0).hex())
        if idxs:
            a_map = batch_get_storage(rpc_url, [k_tw, k_ms] + keys_an + keys_a0, b_hash)
            tw_raw = decode_u64(a_map.get(k_tw.lower()), 0) or 0
            tw_f = float(tw_raw) / float(2**64)
            min_stake_rao = float(decode_u64(a_map.get(k_ms.lower()), 1_000_000_000_000) or 1_000_000_000_000)
            tot = [0.0] * n
            for u, kn, k0 in zip(idxs, keys_an, keys_a0):
                an = float(decode_u64(a_map.get(kn.lower()), 0) or 0)
                a0 = float(decode_u64(a_map.get(k0.lower()), 0) or 0)
                tot[u] = an + tw_f * a0
            ratios_hi = [tot[u] / float(stake_weight[u]) for u in range(n) if stake_weight[u] >= 10 and tot[u] > 0.0]
            ratios_any = [tot[u] / float(stake_weight[u]) for u in range(n) if stake_weight[u] > 0 and tot[u] > 0.0]
            rlist = sorted(ratios_hi or ratios_any)
            if len(rlist) >= 3:
                ratio = rlist[len(rlist) // 2]
                # Only recover truly sub-threshold stake (0 < tot < StakeThreshold).
                # UIDs with stake_weight == 0 and tot >= StakeThreshold have delegated
                # their stake via ChildKeys; adding raw tot would double-count them!
                est = [
                    float(stake_weight[u]) * ratio
                    if stake_weight[u] > 0
                    else (tot[u] if 0.0 < tot[u] < min_stake_rao else 0.0)
                    for u in range(n)
                ]
                est_sum = sum(est)
                if est_sum > 0.0:
                    null_stake_est = [round(v / est_sum, 8) for v in est]

    # Also read subnet-level aggregated Dividends/Incentive (for multi-mechanism check)
    # In Subtensor, mechanism 0 shares storage_index == netuid.
    snap_out: dict[str, Any] = {
        "schema": "prooftensor_epoch_snapshot_v1",
        "netuid": int(netuid),
        "epoch_block": epoch_block,
        "pre_block": pre_block,
        "captured_at_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "rpc_url": rpc_url,
        "n": n,
        "mechanism_count": mech_count,
        "mechanism_emission_split": mech_split,
        "owner_hotkey": owner_hotkey,
        "owner_uid": owner_uid,
        "params": {
            "yuma3_on": bool(yuma3_on),
            "liquid_alpha_on": bool(liquid_alpha_on),
            "kappa": int(kappa if kappa is not None else DEFAULT_KAPPA),
            "bonds_moving_average": int(bonds_ma if bonds_ma is not None else DEFAULT_BONDS_MOVING_AVERAGE),
            "bonds_penalty": int(bonds_penalty if bonds_penalty is not None else DEFAULT_BONDS_PENALTY),
            "alpha_values": [int(alpha_values[0]), int(alpha_values[1])],
            "alpha_sigmoid_steepness": int(alpha_steepness if alpha_steepness is not None else DEFAULT_ALPHA_STEEPNESS),
            "bonds_reset_on": bool(bonds_reset_on),
            "commit_reveal_enabled": bool(cr_enabled),
            "tempo": int(tempo if tempo is not None else DEFAULT_TEMPO),
            "activity_cutoff": int(activity_cutoff if activity_cutoff is not None else DEFAULT_ACTIVITY_CUTOFF),
            "epoch_consensus": epoch_consensus,
        },
        "stake_weight": stake_weight,
        "active": active,
        "validator_permit_pre": permit,
        "block_at_registration": block_at_reg,
        "hotkeys": hotkeys,
        "mechanisms": mechanisms,
    }
    if null_stake_est is not None:
        snap_out["null_stake_est"] = null_stake_est
    return snap_out


def load_consecutive_epochs(
    netuid: int,
    num_epochs: int = 10,
    end_block: int | None = None,
    *,
    rpc_url: str = ARCHIVE_RPC,
) -> list[dict[str, Any]]:
    """Steps backwards via `prev_step_block` to load consecutive real mainnet epochs (oldest -> newest)."""
    epochs: list[dict[str, Any]] = []
    cursor: int | None = end_block
    for i in range(num_epochs):
        if i > 0:
            time.sleep(0.35)
        snap = load_subnet_epoch(netuid, block=cursor, rpc_url=rpc_url)
        epochs.append(snap)
        prev = int(snap["mechanisms"][0]["prev_step_block"])
        if prev <= 0 or prev >= snap["epoch_block"]:
            break
        cursor = prev
    epochs.reverse()
    return epochs


def save_snapshot(data: dict[str, Any], path: str | Path) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data, separators=(",", ":")), encoding="utf-8")
    return p


def load_snapshot(path: str | Path) -> dict[str, Any]:
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(f"Snapshot file not found: {p}")
    return json.loads(p.read_text(encoding="utf-8"))
