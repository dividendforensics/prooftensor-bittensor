// Copyright 2026 Antigravity Clean-Room Contributors
// Licensed under the Apache License, Version 2.0
//
// Ready-to-run Bittensor Testnet deployment script for ProofTensor Track 1.
// Reads the Testnet-only Ed25519 seed from gitignored `.testnet_wallets/prooftensor_owner.json`,
// checks free balance against live `NetworkLastLockCost`, and registers a live NetUID
// on `wss://test.finney.opentensor.ai:443`.
//
// Install once on D: drive cache before running:
//   npm_config_cache=D:\tmp\npm-cache npm.cmd --prefix D:\tmp\polkadot-cli install @polkadot/api @polkadot/keyring @polkadot/util
// Usage:
//   node scripts/deploy_testnet_subnet.mjs --check     # read-only balance & lock cost check
//   node scripts/deploy_testnet_subnet.mjs --register  # submit registerNetwork extrinsic

import fs from "node:fs";
import path from "node:path";
import { createRequire } from "node:module";

const root = path.resolve(import.meta.dirname, "..");
const walletPath = path.join(root, ".testnet_wallets", "prooftensor_owner.json");
const doRegister = process.argv.includes("--register");

if (!fs.existsSync(walletPath)) {
  console.error("Wallet file not found. Run: python prooftensor/subtensor_rpc.py");
  process.exit(1);
}

const walletMeta = JSON.parse(fs.readFileSync(walletPath, "utf8"));
const require = createRequire(import.meta.url);

let ApiPromise, WsProvider, Keyring;
try {
  ({ ApiPromise, WsProvider } = require("@polkadot/api"));
  ({ Keyring } = require("@polkadot/keyring"));
} catch {
  console.log(
    JSON.stringify(
      {
        status: "POLKADOT_API_NOT_INSTALLED",
        owner_ss58: walletMeta.ss58_address,
        install_hint:
          "npm.cmd --prefix D:\\tmp\\polkadot-cli install @polkadot/api @polkadot/keyring",
      },
      null,
      2
    )
  );
  process.exit(0);
}

const ws = new WsProvider("wss://test.finney.opentensor.ai:443");
const api = await ApiPromise.create({ provider: ws });

try {
  const acct = await api.query.system.account(walletMeta.ss58_address);
  const freeRao = BigInt(acct.data.free.toString());
  const lockCostRaw = await api.query.subtensorModule.networkLastLockCost();
  const lockCostRao = BigInt(lockCostRaw.toString());
  const totalNetworks = Number((await api.query.subtensorModule.totalNetworks()).toString());

  console.log(
    JSON.stringify(
      {
        owner_ss58: walletMeta.ss58_address,
        free_tao: Number(freeRao) / 1e9,
        lock_cost_tao: Number(lockCostRao) / 1e9,
        total_networks: totalNetworks,
        can_register: freeRao > lockCostRao + 100_000_000n,
      },
      null,
      2
    )
  );

  if (doRegister) {
    if (freeRao <= lockCostRao + 100_000_000n) {
      throw new Error("Insufficient Test TAO balance for registerNetwork + tx fee.");
    }
    const keyring = new Keyring({ type: "ed25519", ss58Format: 42 });
    const pair = keyring.addFromSeed(Buffer.from(walletMeta.private_seed_hex, "hex"));
    const tx = api.tx.subtensorModule.registerNetwork(pair.address);
    await new Promise((resolve, reject) => {
      tx.signAndSend(pair, ({ status, events, dispatchError }) => {
        if (dispatchError) {
          reject(new Error(dispatchError.toString()));
          return;
        }
        if (status.isInBlock || status.isFinalized) {
          console.log("Finalized block:", status.asInBlock?.toString() || status.asFinalized?.toString());
          const evs = events.map((e) => `${e.event.section}.${e.event.method}`);
          console.log("Events:", evs);
          resolve();
        }
      }).catch(reject);
    });
  }
} finally {
  await api.disconnect();
}
