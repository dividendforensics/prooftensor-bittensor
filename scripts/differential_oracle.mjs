// Copyright 2026 Antigravity Clean-Room Contributors
// Licensed under the Apache License, Version 2.0
//
// Differential Oracle: verifies TypeScript (`web/src/yumaEngine.ts`) === Python
// (`prooftensor/yuma_engine.py`) BIT-FOR-BIT across 200 randomized metagraphs,
// plus 200 fast-check property fuzz tests for emission conservation & bounds.

import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { execFileSync } from "node:child_process";
import { createRequire } from "node:module";

const root = path.resolve(import.meta.dirname, "..");
const pyExe = "D:\\Tools\\py-championship\\Scripts\\python.exe";
const req = createRequire(import.meta.url);
const tsxPath = "D:\\Tools\\node-championship\\node_modules\\tsx\\dist\\cli.mjs";
void req;

// 1. Generate 200 randomized metagraphs & Python ground truth
const pyScript = `
import json, random, sys
sys.path.insert(0, r"${root.replaceAll("\\", "\\\\")}")
from prooftensor.yuma_engine import U16_MAX, YumaParams, run_yuma_epoch

rng = random.Random(20261223)
cases = []
for idx in range(200):
    nv = rng.randint(1, 6)
    nm = rng.randint(1, 6)
    stakes = [rng.randint(0, 10_000_000) for _ in range(nv)]
    weights = [[rng.randint(0, U16_MAX) for _ in range(nm)] for _ in range(nv)]
    bonds_prev = [[rng.randint(0, U16_MAX) for _ in range(nm)] for _ in range(nv)]
    emission = rng.randint(0, 1_000_000_000)
    kappa = rng.randint(10_000, 55_000)
    la = bool(idx % 2 == 0)
    params = YumaParams(kappa=kappa, liquid_alpha_enabled=la)
    out = run_yuma_epoch(stakes, weights, bonds_prev, total_emission=emission, params=params)
    cases.append({
        "stakes": stakes,
        "weights": weights,
        "bondsPrev": bonds_prev,
        "emission": emission,
        "kappa": kappa,
        "liquidAlphaEnabled": la,
        "py": {
            "stakeNorm": out.stake_norm,
            "consensus": out.consensus,
            "clippedWeights": out.clipped_weights,
            "bondsNew": out.bonds_new,
            "incentives": out.incentives,
            "dividends": out.dividends,
            "alphasUsed": out.alphas_used,
            "totalDistributed": out.total_distributed,
            "conservationOk": out.conservation_ok,
        }
    })
print(json.dumps(cases))
`;

const casesRaw = execFileSync(pyExe, ["-c", pyScript], { maxBuffer: 50 * 1024 * 1024, encoding: "utf8" });
const cases = JSON.parse(casesRaw);

// 2. Run identical 200 cases in TypeScript yumaEngine.ts via tsx
const runnerCode = `
import assert from "node:assert/strict";
import fs from "node:fs";
import { DEFAULT_YUMA_PARAMS, runYumaEpoch } from "../web/src/yumaEngine.ts";

const cases = JSON.parse(fs.readFileSync(process.argv[2], "utf8"));
let mismatches = 0;
for (let i = 0; i < cases.length; i++) {
  const c = cases[i];
  const out = runYumaEpoch(
    c.stakes.map(BigInt),
    c.weights.map((r) => r.map(BigInt)),
    c.bondsPrev.map((r) => r.map(BigInt)),
    BigInt(c.emission),
    { ...DEFAULT_YUMA_PARAMS, kappa: BigInt(c.kappa), liquidAlphaEnabled: c.liquidAlphaEnabled }
  );
  const ts = {
    stakeNorm: out.stakeNorm.map(Number),
    consensus: out.consensus.map(Number),
    clippedWeights: out.clippedWeights.map((r) => r.map(Number)),
    bondsNew: out.bondsNew.map((r) => r.map(Number)),
    incentives: out.incentives.map(Number),
    dividends: out.dividends.map(Number),
    alphasUsed: out.alphasUsed.map(Number),
    totalDistributed: Number(out.totalDistributed),
    conservationOk: out.conservationOk,
  };
  try {
    assert.deepStrictEqual(ts, c.py);
  } catch (e) {
    mismatches++;
    console.error("Mismatch at case", i, e.message);
  }
}
console.log(JSON.stringify({ total: cases.length, mismatches }));
if (mismatches > 0) process.exit(1);
`;

const tmpCases = path.join("D:\\tmp", "pt_oracle_cases.json");
const tmpRunner = path.join(root, "scripts", "_oracle_runner.mjs");
fs.writeFileSync(tmpCases, casesRaw, "utf8");
fs.writeFileSync(tmpRunner, runnerCode, "utf8");
let diffRes;
try {
  const tsOut = execFileSync(process.execPath, [tsxPath, tmpRunner, tmpCases], { cwd: root, encoding: "utf8" });
  diffRes = JSON.parse(tsOut.trim());
} finally {
  if (fs.existsSync(tmpRunner)) fs.unlinkSync(tmpRunner);
  if (fs.existsSync(tmpCases)) fs.unlinkSync(tmpCases);
}

// 3. Also run 200 fast-check property fuzz tests directly on TS engine
const fuzzRunner = `
import assert from "node:assert/strict";
import * as fc from "file:///D:/Tools/node-championship/node_modules/fast-check/lib/fast-check.js";
import { DEFAULT_YUMA_PARAMS, U16_MAX, runYumaEpoch } from "../web/src/yumaEngine.ts";
let runs = 0;
fc.assert(
  fc.property(
    fc.integer({ min: 1, max: 6 }),
    fc.integer({ min: 1, max: 6 }),
    fc.integer({ min: 0, max: 1_000_000_000 }),
    fc.array(fc.integer({ min: 0, max: 10_000_000 }), { minLength: 6, maxLength: 6 }),
    fc.array(fc.integer({ min: 0, max: 65535 }), { minLength: 36, maxLength: 36 }),
    fc.array(fc.integer({ min: 0, max: 65535 }), { minLength: 36, maxLength: 36 }),
    (nv, nm, em, stRaw, wRaw, bRaw) => {
      const stakes = stRaw.slice(0, nv).map(BigInt);
      const weights = Array.from({ length: nv }, (_, i) => wRaw.slice(i * 6, i * 6 + nm).map(BigInt));
      const bonds = Array.from({ length: nv }, (_, i) => bRaw.slice(i * 6, i * 6 + nm).map(BigInt));
      const out = runYumaEpoch(stakes, weights, bonds, BigInt(em), DEFAULT_YUMA_PARAMS);
      assert.equal(out.conservationOk, true);
      assert.ok(out.totalDistributed <= BigInt(em));
      for (const x of out.incentives) assert.ok(x >= 0n);
      for (const x of out.dividends) assert.ok(x >= 0n);
      for (const row of out.bondsNew) for (const b of row) assert.ok(b >= 0n && b <= U16_MAX);
      runs++;
    }
  ),
  { numRuns: 200 }
);
console.log(JSON.stringify({ fastCheckRuns: runs }));
`;
const tmpFuzz = path.join(root, "scripts", "_fuzz_runner.mjs");
fs.writeFileSync(tmpFuzz, fuzzRunner, "utf8");
let fuzzRes;
try {
  const fOut = execFileSync(process.execPath, [tsxPath, tmpFuzz], { cwd: root, encoding: "utf8" });
  fuzzRes = JSON.parse(fOut.trim());
} finally {
  if (fs.existsSync(tmpFuzz)) fs.unlinkSync(tmpFuzz);
}

const report = {
  oracle: "Python (prooftensor/yuma_engine.py) === TypeScript (web/src/yumaEngine.ts)",
  differential_cases: diffRes.total,
  mismatches: diffRes.mismatches,
  fast_check_runs: fuzzRes.fastCheckRuns,
  status: diffRes.mismatches === 0 ? "EXACT_MATCH" : "FAILED",
};
const outPath = path.join(root, "artifacts", "differential_oracle_report.json");
fs.mkdirSync(path.dirname(outPath), { recursive: true });
fs.writeFileSync(outPath, JSON.stringify(report, null, 2), "utf8");
console.log("=== DIFFERENTIAL ORACLE RESULT ===");
console.log(JSON.stringify(report, null, 2));
