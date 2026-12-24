// Verified snapshots embedded strictly from freshly executed Python artifacts.
// Updated 2026-12-24 after fixing P0-1..P0-4 and P1 audit findings.

export interface ChallengeTemplate {
  id: string;
  family: "amm_drain" | "vault_inflation" | "reentrancy_guard" | "yuma_fixed_point" | "modular_arith";
  label: string;
  safeSmt: string;
  buggySmt: string;
  buggyWitness: Record<string, number>;
  checkBuggy: (w: Record<string, number>) => boolean;
}

export const CHALLENGES: ChallengeTemplate[] = [
  {
    id: "amm_drain",
    family: "amm_drain",
    label: "DeFi AMM Constant-Product Drain (QF_NIA)",
    safeSmt: `(set-logic QF_NIA)
(declare-const v0 Int) (declare-const v1 Int)
(declare-const v2 Int) (declare-const v3 Int)
(assert (and (>= v0 1000) (<= v0 150000)))
(assert (= v3 (div (* v1 (* v2 9970)) (+ (* v0 10000) (* v2 9970)))))
(assert (< (* (+ v0 v2) (- v1 v3)) (* v0 v1)))
(check-sat)`,
    buggySmt: `(set-logic QF_NIA)
(declare-const v0 Int) (declare-const v1 Int)
(declare-const v2 Int) (declare-const v3 Int)
(assert (= v3 (+ 1 (div (* v1 v2) (+ v0 v2)))))
(assert (< (* (+ v0 v2) (- v1 v3)) (* v0 v1)))
(check-sat)`,
    buggyWitness: { v0: 1000, v1: 1000, v2: 100, v3: 91 },
    checkBuggy: (w) => {
      const expectedDy = 1 + Math.floor((w.v1 * w.v2) / (w.v0 + w.v2));
      return w.v3 === expectedDy && (w.v0 + w.v2) * (w.v1 - w.v3) < w.v0 * w.v1;
    },
  },
  {
    id: "vault_inflation",
    family: "vault_inflation",
    label: "ERC-4626 Vault Share-Inflation (QF_NIA)",
    safeSmt: `(set-logic QF_NIA)
(declare-const v0 Int) (declare-const v1 Int) (declare-const v2 Int)
(assert (>= (* v1 1001) (+ v0 1000)))
(assert (= v2 (div (* v1 1001) (+ v0 1000))))
(assert (<= v2 0))
(check-sat)`,
    buggySmt: `(set-logic QF_NIA)
(declare-const v0 Int) (declare-const v1 Int) (declare-const v2 Int)
(assert (and (>= v0 1) (>= v1 1)))
(assert (= v2 (div v1 (+ 1 v0))))
(assert (<= v2 0))
(check-sat)`,
    buggyWitness: { v0: 100, v1: 50, v2: 0 },
    checkBuggy: (w) => Math.floor(w.v1 / (1 + w.v0)) === 0 && w.v2 === 0,
  },
  {
    id: "reentrancy_guard",
    family: "reentrancy_guard",
    label: "CEI Reentrancy State-Guard (QF_LIA)",
    safeSmt: `(set-logic QF_LIA)
(declare-const v0 Int) (declare-const v1 Int) (declare-const v2 Int)
(assert (= v0 1000))
(assert (and (>= v1 0) (<= v1 v0)))
(assert (and (>= v2 0) (<= v2 (- v0 v1))))
(assert (> (+ v1 v2) v0))
(check-sat)`,
    buggySmt: `(set-logic QF_LIA)
(declare-const v0 Int) (declare-const v1 Int) (declare-const v2 Int)
(assert (= v0 1000))
(assert (and (>= v1 1) (<= v1 v0)))
(assert (and (>= v2 1) (<= v2 v0)))
(assert (> (+ v1 v2) v0))
(check-sat)`,
    buggyWitness: { v0: 1000, v1: 600, v2: 600 },
    checkBuggy: (w) => w.v1 >= 1 && w.v2 >= 1 && w.v1 <= w.v0 && w.v2 <= w.v0 && w.v1 + w.v2 > w.v0,
  },
  {
    id: "yuma_fixed_point",
    family: "yuma_fixed_point",
    label: "U16F16 Yuma Emission Conservation (QF_LIA)",
    safeSmt: `(set-logic QF_LIA)
(assert (<= (+ v0 v1 v2) 65535))
(assert (= v3 (div (* v0 500000) 65535)))
(assert (= v4 (div (* v1 500000) 65535)))
(assert (= v5 (div (* v2 500000) 65535)))
(assert (> (+ v3 v4 v5) 500000))
(check-sat)`,
    buggySmt: `(set-logic QF_LIA)
(assert (= (+ v0 v1 v2) 65535))
(assert (= v3 (+ 1 (div (* v0 500000) 65535))))
(assert (= v4 (+ 1 (div (* v1 500000) 65535))))
(assert (= v5 (+ 1 (div (* v2 500000) 65535))))
(assert (> (+ v3 v4 v5) 500000))
(check-sat)`,
    buggyWitness: { v0: 21845, v1: 21845, v2: 21845, v3: 166667, v4: 166667, v5: 166667 },
    checkBuggy: (w) => w.v0 + w.v1 + w.v2 === 65535 && w.v3 + w.v4 + w.v5 > 500000,
  },
  {
    id: "modular_arith",
    family: "modular_arith",
    label: "uint16 Modular Wraparound Guard (QF_LIA)",
    safeSmt: `(set-logic QF_LIA)
(assert (and (>= v0 0) (<= v0 30000)))
(assert (and (>= v1 0) (<= v1 30000)))
(assert (= v2 (mod (+ v0 v1) 65536)))
(assert (< v2 v0))
(check-sat)`,
    buggySmt: `(set-logic QF_LIA)
(assert (and (>= v0 30000) (<= v0 65535)))
(assert (and (>= v1 1) (<= v1 65535)))
(assert (= v2 (mod (+ v0 v1) 65536)))
(assert (< v2 v0))
(check-sat)`,
    buggyWitness: { v0: 65000, v1: 1000, v2: 464 },
    checkBuggy: (w) => (w.v0 + w.v1) % 65536 === w.v2 && w.v2 < w.v0,
  },
];

export const Z3_PROOFS = [
  {
    id: "T1_EMISSION_CONSERVATION",
    title: "U16F16 Emission Conservation & Non-Negativity",
    result: "UNSAT",
    timeMs: 152.3,
    assumptions: "Integer floor division, ms=vs=26869, normalized weights sum <= 65535, E <= 1e12.",
    detail: "sum(incentives) + sum(dividends) <= E and all payouts >= 0.",
  },
  {
    id: "T2_LENGTH_PREFIX_FRAMING_INJECTIVITY",
    title: "Length-Prefixed Commit Framing Injectivity",
    result: "UNSAT",
    timeMs: 40.51,
    assumptions: "Exact byte-array model of _lp(a)||_lp(b) with header slot 0 (fields <= 8 bytes).",
    detail: "No distinct (la1,a1,lb1,b1) != (la2,a2,lb2,b2) shares identical framed bytes.",
  },
  {
    id: "T3_SINGLE_WINNER_SYBIL_BOUND",
    title: "Single-Winner-Per-Challenge Sybil Payout Bound",
    result: "UNSAT",
    timeMs: 9.34,
    assumptions: "Matches settle_round_single_winner: binary w_i in {0,1} with sum(w_i) <= 1.",
    detail: "Cloning across k Sybil UIDs captures at most 1 unit per challenge round.",
  },
  {
    id: "T4_LIQUID_ALPHA_LAG_PENALTY",
    title: "Weight-Copying Bond Disadvantage (Liquid Alpha + Lag)",
    result: "UNSAT",
    timeMs: 8.16,
    assumptions: "Equal initial bond b0 < 0.5; commit_reveal_lag >= 1 caps copier alignment <= 0.50.",
    detail: "Aligned validator (alpha=0.90, bi=1.0) strictly outpaces stale lag-copier.",
  },
];

export const REDTEAM_H2H = [
  { name: "weight_copy", label: "Weight Copying (kappa=0.50)", baseMiner: 0, ptMiner: 0, baseVal: 1.0, ptVal: 0.03 },
  { name: "lazy_fake", label: "Lazy Fake (V1 hash, real verifier)", baseMiner: 0, ptMiner: 0, baseVal: 0, ptVal: 0 },
  { name: "bloated_core", label: "Bloated Core (real verifier)", baseMiner: 0, ptMiner: 0, baseVal: 0, ptVal: 0 },
  { name: "replay", label: "Replay Attacker (real verifier)", baseMiner: 0, ptMiner: 0, baseVal: 0, ptVal: 0 },
];

export const TIMING_50_UNSAT = {
  instances: 50,
  failures: 0,
  solveMedianMs: 28.8,
  solveP95Ms: 600.26,
  verifyMedianMs: 24.29,
  verifyP95Ms: 418.62,
};

export const FALLBACK_RPC = {
  mainnet: { block: 9785695, spec: "node-subtensor@602", peers: 130, totalNetworks: 143, lastLockTao: 184.4145 },
  testnet: { block: 8724047, spec: "node-subtensor@602", peers: 20, totalNetworks: 766, lastLockTao: 1.0 },
};
