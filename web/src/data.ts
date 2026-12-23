// Verified snapshots embedded from Python artifacts so the static studio works
// cleanly even when a browser or RPC endpoint restricts CORS.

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
(declare-const x0 Int) (declare-const y0 Int)
(declare-const dx Int) (declare-const dy Int)
(assert (and (>= x0 1000) (<= x0 150000)))
(assert (= dy (div (* y0 (* dx 9970)) (+ (* x0 10000) (* dx 9970)))))
(assert (< (* (+ x0 dx) (- y0 dy)) (* x0 y0)))
(check-sat) ; => UNSAT (safe)`,
    buggySmt: `(set-logic QF_NIA)
(declare-const x0 Int) (declare-const y0 Int)
(declare-const dx Int) (declare-const dy Int)
(assert (= dy (+ 1 (div (* y0 dx) (+ x0 dx)))))
(assert (< (* (+ x0 dx) (- y0 dy)) (* x0 y0)))
(check-sat) ; => SAT (rounds up +1, drains k!)`,
    buggyWitness: { x0: 1000, y0: 1000, dx: 100, dy: 91 },
    checkBuggy: (w) => {
      const expectedDy = 1 + Math.floor((w.y0 * w.dx) / (w.x0 + w.dx));
      return w.dy === expectedDy && (w.x0 + w.dx) * (w.y0 - w.dy) < w.x0 * w.y0;
    },
  },
  {
    id: "vault_inflation",
    family: "vault_inflation",
    label: "ERC-4626 Vault Share-Inflation (QF_NIA)",
    safeSmt: `(set-logic QF_NIA)
(declare-const donation Int) (declare-const deposit Int) (declare-const shares Int)
(assert (>= (* deposit 1001) (+ donation 1000)))
(assert (= shares (div (* deposit 1001) (+ donation 1000))))
(assert (<= shares 0))
(check-sat) ; => UNSAT (safe with virtual offset)`,
    buggySmt: `(set-logic QF_NIA)
(declare-const donation Int) (declare-const deposit Int) (declare-const shares Int)
(assert (and (>= donation 1) (>= deposit 1)))
(assert (= shares (div deposit (+ 1 donation))))
(assert (<= shares 0))
(check-sat) ; => SAT (0 shares minted!)`,
    buggyWitness: { donation: 100, deposit: 50, shares: 0 },
    checkBuggy: (w) => Math.floor(w.deposit / (1 + w.donation)) === 0 && w.shares === 0,
  },
  {
    id: "reentrancy_guard",
    family: "reentrancy_guard",
    label: "CEI Reentrancy State-Guard (QF_LIA)",
    safeSmt: `(set-logic QF_LIA)
(declare-const bal0 Int) (declare-const w1 Int) (declare-const w2 Int)
(assert (= bal0 1000))
(assert (and (>= w1 0) (<= w1 bal0)))
(assert (and (>= w2 0) (<= w2 (- bal0 w1))))
(assert (> (+ w1 w2) bal0))
(check-sat) ; => UNSAT (effects before interactions)`,
    buggySmt: `(set-logic QF_LIA)
(declare-const bal0 Int) (declare-const w1 Int) (declare-const w2 Int)
(assert (= bal0 1000))
(assert (and (>= w1 1) (<= w1 bal0)))
(assert (and (>= w2 1) (<= w2 bal0))) ; stale balance!
(assert (> (+ w1 w2) bal0))
(check-sat) ; => SAT (double withdraw!)`,
    buggyWitness: { bal0: 1000, w1: 600, w2: 600, bal_after1: 1000 },
    checkBuggy: (w) => w.w1 >= 1 && w.w2 >= 1 && w.w1 <= w.bal0 && w.w2 <= w.bal_after1 && w.w1 + w.w2 > w.bal0,
  },
  {
    id: "yuma_fixed_point",
    family: "yuma_fixed_point",
    label: "U16F16 Yuma Emission Conservation (QF_LIA)",
    safeSmt: `(set-logic QF_LIA)
(assert (<= (+ w1 w2 w3) 65535))
(assert (= p1 (div (* w1 500000) 65535)))
(assert (= p2 (div (* w2 500000) 65535)))
(assert (= p3 (div (* w3 500000) 65535)))
(assert (> (+ p1 p2 p3) 500000))
(check-sat) ; => UNSAT (strict floor conservation)`,
    buggySmt: `(set-logic QF_LIA)
(assert (= (+ w1 w2 w3) 65535))
(assert (= p1 (+ 1 (div (* w1 500000) 65535))))
(assert (= p2 (+ 1 (div (* w2 500000) 65535))))
(assert (= p3 (+ 1 (div (* w3 500000) 65535))))
(assert (> (+ p1 p2 p3) 500000))
(check-sat) ; => SAT (ceiling leaks emission!)`,
    buggyWitness: { w1: 21845, w2: 21845, w3: 21845, p1: 166667, p2: 166667, p3: 166667 },
    checkBuggy: (w) => w.w1 + w.w2 + w.w3 === 65535 && w.p1 + w.p2 + w.p3 > 500000,
  },
  {
    id: "modular_arith",
    family: "modular_arith",
    label: "uint16 Modular Wraparound Guard (QF_LIA)",
    safeSmt: `(set-logic QF_LIA)
(assert (and (>= a 0) (<= a 30000)))
(assert (and (>= b 0) (<= b 30000)))
(assert (= s (mod (+ a b) 65536)))
(assert (< s a))
(check-sat) ; => UNSAT (no overflow wraparound)`,
    buggySmt: `(set-logic QF_LIA)
(assert (and (>= a 30000) (<= a 65535)))
(assert (and (>= b 1) (<= b 65535)))
(assert (= s (mod (+ a b) 65536)))
(assert (< s a))
(check-sat) ; => SAT (wraps below a!)`,
    buggyWitness: { a: 65000, b: 1000, s: 464 },
    checkBuggy: (w) => (w.a + w.b) % 65536 === w.s && w.s < w.a,
  },
];

export const Z3_PROOFS = [
  {
    id: "T1_EMISSION_CONSERVATION",
    title: "U16F16 Emission Conservation & Non-Negativity",
    result: "UNSAT",
    timeMs: 5199.1,
    assumptions: "Integer floor division, ms=vs=26869, normalized weights sum <= 65535, E <= 1e12.",
    detail: "sum(incentives) + sum(dividends) <= E and all payouts >= 0.",
  },
  {
    id: "T2_COMMIT_REVEAL_BINDING",
    title: "Commit-Reveal Hotkey Binding (No Front-Running)",
    result: "UNSAT",
    timeMs: 288.3,
    assumptions: "Length-prefixed SHA-256 modeled as injective binding oracle; distinct hotkeys.",
    detail: "No distinct hotkey can open another miner's commitment digest.",
  },
  {
    id: "T3_SYBIL_NON_PROFITABILITY",
    title: "Bounded Sybil Non-Profitability (p=1.25, k in {2,3,4})",
    result: "UNSAT",
    timeMs: 21.1,
    assumptions: "Divisible work share r in (0,1] split equally across k UIDs; convex p=5/4; c_reg >= 0.",
    detail: "(Sybil_gross)^4 = r^5 / k < r^5 = (Single_gross)^4 even at zero registration burn.",
  },
  {
    id: "T4_WEIGHT_COPY_DISADVANTAGE",
    title: "Weight-Copying Bond Disadvantage (Liquid Alpha + Lag)",
    result: "UNSAT",
    timeMs: 32.0,
    assumptions: "Equal initial stake/bond b0 < b_inst; commit_reveal_lag >= 1 caps copier alignment <= 0.50.",
    detail: "Stale weight-copier (alpha_c <= 0.50) strictly trails aligned validator (alpha_h = 0.90).",
  },
  {
    id: "T5_CARTEL_THRESHOLD_EXACT",
    title: "Exact Cartel Clipping Threshold (Sub-kappa Immunity)",
    result: "UNSAT",
    timeMs: 39.6,
    assumptions: "Honest stake votes 0; kappa = 32767/65535. Assumes cartel stake strictly < kappa.",
    detail: "Cartels below kappa cannot inflate consensus above 0. (Cartels >= kappa CAN.)",
  },
  {
    id: "T6_VERIFIER_SOUNDNESS_GATE",
    title: "Verifier Binary Soundness Gate",
    result: "UNSAT",
    timeMs: 4.9,
    assumptions: "Verifier enforces commit_ok AND not_replay AND independent proof/witness check.",
    detail: "Any failing gate strictly forces miner score == 0.0.",
  },
];

export const REDTEAM_H2H = [
  { name: "weight_copy", label: "Weight Copying", baseMiner: 0, ptMiner: 0, baseVal: 1.0, ptVal: 0.567 },
  { name: "sybil_split", label: "Sybil Split (3 UIDs)", baseMiner: 36.37, ptMiner: 0, baseVal: 0.174, ptVal: 0 },
  { name: "cartel_inflate", label: "Sub-Kappa Cartel", baseMiner: 0, ptMiner: 0, baseVal: 0, ptVal: 0 },
  { name: "lazy_replay", label: "Lazy / Replay Miner", baseMiner: 36.38, ptMiner: 0, baseVal: 0.389, ptVal: 0 },
];

export const FALLBACK_RPC = {
  mainnet: { block: 9785680, spec: "node-subtensor@602", peers: 130, totalNetworks: 143, lastLockTao: 184.4145 },
  testnet: { block: 8724032, spec: "node-subtensor@602", peers: 21, totalNetworks: 766, lastLockTao: 1.0 },
};
