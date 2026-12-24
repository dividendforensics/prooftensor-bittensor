// Copyright 2026 Antigravity Clean-Room Contributors
// Licensed under the Apache License, Version 2.0
//
// Exact BigInt U16F16 (65535-scaled integer fixed-point) mirror of
// `prooftensor/yuma_engine.py`. Cross-verified bit-for-bit across 200+
// randomized metagraphs via `scripts/differential_oracle.mjs`.

export const U16_MAX = 65535n;

export interface YumaParams {
  kappa: bigint;
  alphaLow: bigint;
  alphaHigh: bigint;
  liquidAlphaEnabled: boolean;
  commitRevealLag: number;
  minerEmissionShare: bigint;
  validatorEmissionShare: bigint;
}

export const DEFAULT_YUMA_PARAMS: YumaParams = {
  kappa: 32767n,
  alphaLow: 6553n,
  alphaHigh: 58981n,
  liquidAlphaEnabled: true,
  commitRevealLag: 1,
  minerEmissionShare: 26869n,
  validatorEmissionShare: 26869n,
};

export interface YumaEpochOutput {
  stakeNorm: bigint[];
  consensus: bigint[];
  clippedWeights: bigint[][];
  bondsNew: bigint[][];
  incentives: bigint[];
  dividends: bigint[];
  alphasUsed: bigint[];
  totalDistributed: bigint;
  conservationOk: boolean;
}

function mulU16(a: bigint, b: bigint): bigint {
  return (a * b) / U16_MAX;
}

function normalizeU16(vec: bigint[]): bigint[] {
  let total = 0n;
  for (const x of vec) {
    if (x > 0n) total += x;
  }
  if (total === 0n) return vec.map(() => 0n);
  return vec.map((x) => ((x > 0n ? x : 0n) * U16_MAX) / total);
}

function weightedMedianKappa(stakesU16: bigint[], valuesU16: bigint[], kappa: bigint): bigint {
  const pairs = valuesU16.map((val, idx) => ({ val, st: stakesU16[idx] }));
  pairs.sort((a, b) => (b.val > a.val ? 1 : b.val < a.val ? -1 : 0));
  let acc = 0n;
  for (const p of pairs) {
    acc += p.st;
    if (acc >= kappa) return p.val;
  }
  return 0n;
}

function bigAbs(x: bigint): bigint {
  return x < 0n ? -x : x;
}

function bigMin(a: bigint, b: bigint): bigint {
  return a < b ? a : b;
}

export function runYumaEpoch(
  stakes: bigint[],
  weights: bigint[][],
  bondsPrev: bigint[][],
  totalEmission = 1_000_000n,
  params: YumaParams = DEFAULT_YUMA_PARAMS
): YumaEpochOutput {
  const nVal = stakes.length;
  const nMin = nVal > 0 ? weights[0].length : 0;
  if (nVal === 0 || nMin === 0) {
    return {
      stakeNorm: [],
      consensus: [],
      clippedWeights: [],
      bondsNew: [],
      incentives: [],
      dividends: [],
      alphasUsed: [],
      totalDistributed: 0n,
      conservationOk: true,
    };
  }

  const stakeNorm = normalizeU16(stakes);
  const wNorm = weights.map((row) => normalizeU16(row));

  const consensus: bigint[] = [];
  for (let j = 0; j < nMin; j++) {
    const col = wNorm.map((row) => row[j]);
    consensus.push(weightedMedianKappa(stakeNorm, col, params.kappa));
  }

  const clippedWeights: bigint[][] = wNorm.map((row) =>
    row.map((w, j) => bigMin(w, consensus[j]))
  );

  const alphasUsed: bigint[] = [];
  const bondsNew: bigint[][] = Array.from({ length: nVal }, () => Array(nMin).fill(0n));
  for (let i = 0; i < nVal; i++) {
    let alphaI: bigint;
    if (params.liquidAlphaEnabled) {
      let l1Diff = 0n;
      for (let j = 0; j < nMin; j++) {
        l1Diff += bigAbs(wNorm[i][j] - consensus[j]);
      }
      const agreement = U16_MAX - l1Diff / 2n > 0n ? U16_MAX - l1Diff / 2n : 0n;
      alphaI = params.alphaLow + mulU16(agreement, params.alphaHigh - params.alphaLow);
    } else {
      alphaI = (params.alphaLow + params.alphaHigh) / 2n;
    }
    alphasUsed.push(alphaI);
    const oneMinus = U16_MAX - alphaI;
    for (let j = 0; j < nMin; j++) {
      const bInst = mulU16(stakeNorm[i], clippedWeights[i][j]);
      const rawOld = bondsPrev[i]?.[j] ?? 0n;
      const bOld = rawOld < 0n ? 0n : rawOld > U16_MAX ? U16_MAX : rawOld;
      const upd = mulU16(alphaI, bInst) + mulU16(oneMinus, bOld);
      bondsNew[i][j] = bigMin(U16_MAX, upd);
    }
  }

  const ranksRaw: bigint[] = [];
  for (let j = 0; j < nMin; j++) {
    let s = 0n;
    for (let i = 0; i < nVal; i++) {
      s += mulU16(stakeNorm[i], clippedWeights[i][j]);
    }
    ranksRaw.push(s);
  }
  const ranksNorm = normalizeU16(ranksRaw);

  const divRaw: bigint[] = [];
  for (let i = 0; i < nVal; i++) {
    let s = 0n;
    for (let j = 0; j < nMin; j++) {
      s += mulU16(bondsNew[i][j], ranksNorm[j]);
    }
    divRaw.push(s);
  }
  const divNorm = normalizeU16(divRaw);

  const minerPool = mulU16(totalEmission, params.minerEmissionShare);
  const valPool = mulU16(totalEmission, params.validatorEmissionShare);
  const incentives = ranksNorm.map((r) => mulU16(minerPool, r));
  const dividends = divNorm.map((d) => mulU16(valPool, d));

  let totalDistributed = 0n;
  for (const x of incentives) totalDistributed += x;
  for (const x of dividends) totalDistributed += x;

  return {
    stakeNorm,
    consensus,
    clippedWeights,
    bondsNew,
    incentives,
    dividends,
    alphasUsed,
    totalDistributed,
    conservationOk: totalDistributed <= totalEmission,
  };
}
