# Copyright 2026 Antigravity Clean-Room Contributors
# Licensed under the Apache License, Version 2.0
#
# Pure-Python Bittensor Substrate JSON-RPC & SS58 utilities (read-only).
# Zero external dependencies beyond the Python standard library.

from __future__ import annotations

import hashlib
import json
import struct
import urllib.request
from typing import Any

P1 = 11400714785074694791
P2 = 14029467366897019727
P3 = 1609587929392839161
P4 = 9650029242287828579
P5 = 2870177450012600261
MASK64 = 0xFFFFFFFFFFFFFFFF

NETWORKS = {
    "mainnet": {
        "rpc": "https://entrypoint-finney.opentensor.ai:443",
        "ws": "wss://entrypoint-finney.opentensor.ai:443",
    },
    "testnet": {
        "rpc": "https://test.finney.opentensor.ai:443",
        "ws": "wss://test.finney.opentensor.ai:443",
    },
}

_B58_ALPHABET = b"123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
_B58_INDEX = {chr(c): i for i, c in enumerate(_B58_ALPHABET)}


def _rotl64(x: int, r: int) -> int:
    return ((x << r) | (x >> (64 - r))) & MASK64


def xxhash64(data: bytes, seed: int) -> int:
    n = len(data)
    p = 0
    if n >= 32:
        v1 = (seed + P1 + P2) & MASK64
        v2 = (seed + P2) & MASK64
        v3 = seed & MASK64
        v4 = (seed - P1) & MASK64
        while p <= n - 32:
            lanes = struct.unpack_from("<4Q", data, p)
            v1 = (_rotl64((v1 + lanes[0] * P2) & MASK64, 31) * P1) & MASK64
            v2 = (_rotl64((v2 + lanes[1] * P2) & MASK64, 31) * P1) & MASK64
            v3 = (_rotl64((v3 + lanes[2] * P2) & MASK64, 31) * P1) & MASK64
            v4 = (_rotl64((v4 + lanes[3] * P2) & MASK64, 31) * P1) & MASK64
            p += 32
        h = (_rotl64(v1, 1) + _rotl64(v2, 7) + _rotl64(v3, 12) + _rotl64(v4, 18)) & MASK64
        for v in (v1, v2, v3, v4):
            mv = (_rotl64((v * P2) & MASK64, 31) * P1) & MASK64
            h = (((h ^ mv) * P1) + P4) & MASK64
    else:
        h = (seed + P5) & MASK64
    h = (h + n) & MASK64
    while p <= n - 8:
        k = (_rotl64((struct.unpack_from("<Q", data, p)[0] * P2) & MASK64, 31) * P1) & MASK64
        h = ((_rotl64(h ^ k, 27) * P1) + P4) & MASK64
        p += 8
    while p <= n - 4:
        k = (struct.unpack_from("<I", data, p)[0] * P1) & MASK64
        h = ((_rotl64(h ^ k, 23) * P2) + P3) & MASK64
        p += 4
    while p < n:
        h = (_rotl64(h ^ ((data[p] * P5) & MASK64), 11) * P1) & MASK64
        p += 1
    h ^= h >> 33
    h = (h * P2) & MASK64
    h ^= h >> 29
    h = (h * P3) & MASK64
    h ^= h >> 32
    return h


def twox128(text: str) -> str:
    b = text.encode("utf-8")
    return struct.pack("<QQ", xxhash64(b, 0), xxhash64(b, 1)).hex()


def rpc_call(url: str, method: str, params: list[Any] | None = None, timeout: int = 12) -> Any:
    body = json.dumps({"id": 1, "jsonrpc": "2.0", "method": method, "params": params or []}).encode()
    req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        payload = json.loads(resp.read().decode())
    if "error" in payload:
        raise RuntimeError(f"RPC error: {payload['error']}")
    return payload.get("result")


def _read_u_storage(url: str, pallet: str, item: str) -> int | None:
    key = "0x" + twox128(pallet) + twox128(item)
    raw = rpc_call(url, "state_getStorage", [key])
    if not raw or raw == "0x":
        return None
    return int.from_bytes(bytes.fromhex(raw[2:]), "little")


def fetch_live_network_snapshot(network: str = "mainnet") -> dict[str, Any]:
    meta = NETWORKS[network]
    url = meta["rpc"]
    hdr = rpc_call(url, "chain_getHeader")
    ver = rpc_call(url, "state_getRuntimeVersion")
    hlth = rpc_call(url, "system_health")
    total_nets = _read_u_storage(url, "SubtensorModule", "TotalNetworks")
    min_lock = _read_u_storage(url, "SubtensorModule", "NetworkMinLockCost")
    last_lock = _read_u_storage(url, "SubtensorModule", "NetworkLastLockCost")
    rate_limit = _read_u_storage(url, "SubtensorModule", "NetworkRateLimit")
    issuance = _read_u_storage(url, "SubtensorModule", "TotalIssuance")
    return {
        "network": network,
        "rpc": url,
        "ws": meta["ws"],
        "block": int(hdr["number"], 16),
        "spec": f"{ver['specName']}@{ver['specVersion']}",
        "peers": int(hlth["peers"]),
        "syncing": bool(hlth["isSyncing"]),
        "total_networks": total_nets,
        "network_min_lock_cost_rao": min_lock,
        "network_min_lock_cost_tao": round(min_lock / 1e9, 4) if min_lock is not None else None,
        "network_last_lock_cost_rao": last_lock,
        "network_last_lock_cost_tao": round(last_lock / 1e9, 4) if last_lock is not None else None,
        "network_rate_limit_blocks": rate_limit,
        "total_issuance_tao": round(issuance / 1e9, 2) if issuance is not None else None,
    }


def _b58encode(data: bytes) -> str:
    num = int.from_bytes(data, "big")
    out = bytearray()
    while num > 0:
        num, rem = divmod(num, 58)
        out.append(_B58_ALPHABET[rem])
    pad = 0
    for byte in data:
        if byte == 0:
            pad += 1
        else:
            break
    return (b"1" * pad + bytes(reversed(out))).decode("ascii")


def _b58decode(text: str) -> bytes:
    num = 0
    for ch in text:
        if ch not in _B58_INDEX:
            raise ValueError(f"Invalid Base58 character {ch!r} in SS58 address")
        num = num * 58 + _B58_INDEX[ch]
    raw_len = (num.bit_length() + 7) // 8
    raw = num.to_bytes(raw_len, "big") if raw_len else b""
    pad = 0
    for ch in text:
        if ch == "1":
            pad += 1
        else:
            break
    return b"\x00" * pad + raw


def pubkey_to_ss58(pubkey32: bytes, prefix: int = 42) -> str:
    """Encodes a 32-byte Ed25519/Sr25519 public key into Substrate SS58 format (prefix 42)."""
    if len(pubkey32) != 32:
        raise ValueError("Expected 32-byte public key")
    pre = bytes([prefix]) + pubkey32
    chk = hashlib.blake2b(b"SS58PRE" + pre, digest_size=64).digest()[:2]
    return _b58encode(pre + chk)


def ss58_to_pubkey(addr: str) -> bytes:
    """Decodes and checksum-verifies a Substrate SS58 address (1-byte prefix) to its 32-byte pubkey."""
    raw = _b58decode(addr.strip())
    if len(raw) != 35:
        raise ValueError(f"Expected 35-byte decoded SS58 address, got {len(raw)}")
    pre, chk = raw[:33], raw[33:35]
    expected = hashlib.blake2b(b"SS58PRE" + pre, digest_size=64).digest()[:2]
    if chk != expected:
        raise ValueError("SS58 checksum mismatch")
    return pre[1:33]
