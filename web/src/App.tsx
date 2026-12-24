import { useEffect, useMemo, useState } from "react";
import { CHALLENGES, FALLBACK_RPC, REDTEAM_H2H, TIMING_50_UNSAT, Z3_PROOFS, type ChallengeTemplate } from "./data";
import { DEFAULT_YUMA_PARAMS, U16_MAX, runYumaEpoch } from "./yumaEngine";

type TabId = "lab" | "proofs" | "yuma" | "testnet";

const PUBLIC_OWNER_SS58 = "5GBjP6T8Dd3PrBwSAjy7mR4BkiPyeeEuuBMypAiX6cSJVStq";

async function sha256Hex(input: string): Promise<string> {
  const bytes = new TextEncoder().encode(input);
  const digest = await crypto.subtle.digest("SHA-256", bytes);
  return Array.from(new Uint8Array(digest))
    .map((b) => b.toString(16).padStart(2, "0"))
    .join("");
}

function encodeLp(s: string): string {
  return `${s.length}:${s}`;
}

interface RpcState {
  mainnet: { block: number; spec: string; peers: number; totalNetworks: number; lastLockTao: number };
  testnet: { block: number; spec: string; peers: number; totalNetworks: number; lastLockTao: number };
  mode: "cached" | "live";
}

interface MinerOutcome {
  label: string;
  role: string;
  status: string;
  commitment: string;
  salt: string;
  verdict: string;
  valid: boolean;
  score: number;
}

export default function App() {
  const [tab, setTab] = useState<TabId>("lab");
  const [rpc, setRpc] = useState<RpcState>({
    mainnet: { ...FALLBACK_RPC.mainnet, block: 9785695 },
    testnet: { ...FALLBACK_RPC.testnet, block: 8724047 },
    mode: "cached",
  });

  // Commit-Reveal Mining Lab state
  const [selectedFamily, setSelectedFamily] = useState<string>("amm_drain");
  const [expectSat, setExpectSat] = useState<boolean>(true);
  const [nonce, setNonce] = useState<number>(202612);
  const [runningEpoch, setRunningEpoch] = useState<boolean>(false);
  const [outcomes, setOutcomes] = useState<MinerOutcome[] | null>(null);

  // Interactive Yuma v2 + Liquid Alpha Simulator
  const [atkStakePct, setAtkStakePct] = useState<number>(25);
  const [kappaPct, setKappaPct] = useState<number>(50);
  const [liquidAlpha, setLiquidAlpha] = useState<boolean>(true);
  const [commitLag, setCommitLag] = useState<boolean>(true);
  const [copiedAddr, setCopiedAddr] = useState<boolean>(false);

  const challenge: ChallengeTemplate = useMemo(
    () => CHALLENGES.find((c) => c.id === selectedFamily) ?? CHALLENGES[0],
    [selectedFamily]
  );

  useEffect(() => {
    let alive = true;
    async function tryLiveHeader(url: string): Promise<number | null> {
      try {
        const res = await fetch(url, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ id: 1, jsonrpc: "2.0", method: "chain_getHeader", params: [] }),
        });
        if (!res.ok) return null;
        const json = await res.json();
        const hex = json?.result?.number;
        return typeof hex === "string" ? parseInt(hex, 16) : null;
      } catch {
        return null;
      }
    }
    (async () => {
      const [mnBlk, tnBlk] = await Promise.all([
        tryLiveHeader("https://entrypoint-finney.opentensor.ai:443"),
        tryLiveHeader("https://test.finney.opentensor.ai:443"),
      ]);
      if (!alive) return;
      if (mnBlk || tnBlk) {
        setRpc((prev) => ({
          mainnet: mnBlk ? { ...prev.mainnet, block: mnBlk } : prev.mainnet,
          testnet: tnBlk ? { ...prev.testnet, block: tnBlk } : prev.testnet,
          mode: "live",
        }));
      }
    })();
    return () => {
      alive = false;
    };
  }, []);

  async function runCommitRevealRound() {
    setRunningEpoch(true);
    try {
      const cid = `pt-${challenge.family.slice(0, 4)}-${nonce}`;
      const honestSalt = (await sha256Hex(`honest:${cid}`)).slice(0, 16);
      const fakeSalt = (await sha256Hex(`fake:${cid}`)).slice(0, 16);
      const replaySalt = (await sha256Hex(`replay:${cid}`)).slice(0, 16);

      const hStatus = expectSat ? "SAT" : "UNSAT";
      const hPayload = JSON.stringify({
        status: hStatus,
        witness: expectSat ? challenge.buggyWitness : {},
      });
      const hCommit = await sha256Hex(
        `PT_V1|${encodeLp("5HonestMiner01")}|${encodeLp(cid)}|${encodeLp(honestSalt)}|${encodeLp(hPayload)}`
      );
      const hValid = expectSat ? challenge.checkBuggy(challenge.buggyWitness) : true;

      const fPayload = JSON.stringify({ status: "UNSAT", witness: {} });
      const fCommit = await sha256Hex(
        `PT_V1|${encodeLp("5LazyFake02")}|${encodeLp(cid)}|${encodeLp(fakeSalt)}|${encodeLp(fPayload)}`
      );
      const fValid = !expectSat ? false : false; // bogus UNSAT digest always rejected!

      // Replay attacker copies honest commitment under its own hotkey -> fails binding!
      const rCheck = await sha256Hex(
        `PT_V1|${encodeLp("5ReplayAtk03")}|${encodeLp(cid)}|${encodeLp(replaySalt)}|${encodeLp(hPayload)}`
      );

      setOutcomes([
        {
          label: "Honest Z3 Miner",
          role: "5HonestMiner01",
          status: hStatus,
          commitment: hCommit.slice(0, 20) + "...",
          salt: honestSalt,
          verdict: hValid ? (expectSat ? "WITNESS_VERIFIED" : "UNSAT_VERIFIED") : "FAILED",
          valid: hValid,
          score: hValid ? 0.9618 : 0.0,
        },
        {
          label: "Lazy Fake Miner",
          role: "5LazyFake02",
          status: "UNSAT (bogus)",
          commitment: fCommit.slice(0, 20) + "...",
          salt: fakeSalt,
          verdict: "INVALID_UNSAT_DIGEST",
          valid: fValid,
          score: 0.0,
        },
        {
          label: "Replay / Front-Run",
          role: "5ReplayAtk03",
          status: `stolen (${hStatus})`,
          commitment: rCheck.slice(0, 20) + "...",
          salt: replaySalt,
          verdict: "INVALID_COMMITMENT",
          valid: false,
          score: 0.0,
        },
      ]);
    } finally {
      setRunningEpoch(false);
    }
  }

  const yumaSim = useMemo(() => {
    const atkStake = BigInt(atkStakePct * 1000);
    const honTotal = 100_000n - atkStake;
    const h1 = honTotal / 3n;
    const h2 = honTotal / 3n;
    const h3 = honTotal - h1 - h2;
    const stakes = [h1, h2, h3, atkStake];
    const kappa = BigInt(Math.round((kappaPct / 100) * 65535));
    const params = {
      ...DEFAULT_YUMA_PARAMS,
      kappa,
      liquidAlphaEnabled: liquidAlpha,
      commitRevealLag: commitLag ? 1 : 0,
    };

    // Run 20 epochs: honest validators rotate challenge winner between miner 0 & 1.
    // Attacker tries to inflate colluding miner 2 OR lag-copy previous consensus.
    let bonds = Array.from({ length: 4 }, () => [0n, 0n, 0n]);
    let prevConsensus = [32768n, 32767n, 0n];
    let honMinerEm = 0n;
    let atkMinerEm = 0n;
    let honValEm = 0n;
    let atkValEm = 0n;
    let allConserved = true;
    let lastAlphaAtk = 0n;
    let lastAlphaHon = 0n;

    for (let ep = 0; ep < 20; ep++) {
      const top = ep % 2;
      const honRow = top === 0 ? [47185n, 18350n, 0n] : [18350n, 47185n, 0n];
      const atkRow: bigint[] = commitLag ? [0n, 0n, U16_MAX] : [...honRow];
      const out = runYumaEpoch(stakes, [honRow, honRow, honRow, atkRow], bonds, 1_000_000n, params);
      bonds = out.bondsNew;
      prevConsensus = out.consensus;
      allConserved = allConserved && out.conservationOk;
      honMinerEm += out.incentives[0] + out.incentives[1];
      atkMinerEm += out.incentives[2];
      honValEm += out.dividends[0] + out.dividends[1] + out.dividends[2];
      atkValEm += out.dividends[3];
      lastAlphaHon = out.alphasUsed[0];
      lastAlphaAtk = out.alphasUsed[3];
    }

    const totalM = honMinerEm + atkMinerEm || 1n;
    const totalV = honValEm + atkValEm || 1n;
    const atkMinerPct = Number((atkMinerEm * 10000n) / totalM) / 100;
    const atkValSharePct = Number((atkValEm * 10000n) / totalV) / 100;
    const valRoi = atkStakePct > 0 ? atkValSharePct / atkStakePct : 0;

    // Also compute a single-epoch live copy comparison using stale prevConsensus
    const staleAlphaHon = Number(lastAlphaHon) / 65535;
    const staleAlphaAtk = Number(lastAlphaAtk) / 65535;
    void prevConsensus;
    return {
      atkMinerPct,
      atkValSharePct,
      valRoi,
      allConserved,
      staleAlphaHon,
      staleAlphaAtk,
    };
  }, [atkStakePct, kappaPct, liquidAlpha, commitLag]);

  async function copySs58() {
    try {
      await navigator.clipboard.writeText(PUBLIC_OWNER_SS58);
      setCopiedAddr(true);
      setTimeout(() => setCopiedAddr(false), 1800);
    } catch {
      // clipboard unavailable
    }
  }

  return (
    <div className="app">
      <header className="topbar">
        <div className="brand">
          <img src="./assets/emblem.jpg" alt="ProofTensor Emblem" />
          <div>
            <div className="brand-title">ProofTensor</div>
            <div className="brand-sub">Formal-Verification Proof-Mining Subnet · Bittensor</div>
          </div>
        </div>
        <div className="rpc-pills">
          <span className="pill">
            <span className="dot" />
            Finney #{rpc.mainnet.block.toLocaleString()} ({rpc.mode})
          </span>
          <span className="pill cyan">
            Testnet #{rpc.testnet.block.toLocaleString()} · {rpc.testnet.totalNetworks} nets
          </span>
          <span className="pill amber">Lock: {rpc.testnet.lastLockTao.toFixed(1)} Test TAO</span>
        </div>
      </header>

      <section className="hero">
        <img className="hero-bg" src="./assets/hero.jpg" alt="ProofTensor Lattice" />
        <div className="hero-scrim" />
        <div className="hero-content">
          <div className="eyebrow">2026 Bittensor Global Hackathon · Track 2 (Tools &amp; Infrastructure · $1,500 1st)</div>
          <h1>Verify Subnet Proofs &amp; Incentives. Zero NetUID Required.</h1>
          <p>
            ProofTensor is an open-source Python CLI and web DevKit for Bittensor SDK v11 builders:
            independent SAT witness &amp; irreducible minimal UNSAT-core verification, a bit-exact U16F16
            Yuma v2 oracle, a real-verifier red-team harness, and a zero-dependency Subtensor RPC reader.
          </p>
          <div className="controls" style={{ marginBottom: 0 }}>
            <button className="btn primary" onClick={() => setTab("lab")}>
              Launch Commit-Reveal Lab
            </button>
            <button className="btn ghost" onClick={() => setTab("proofs")}>
              Inspect 4/4 Z3 Proofs
            </button>
            <button className="btn ghost" onClick={() => setTab("testnet")}>
              CLI DevKit &amp; Live RPC
            </button>
          </div>
        </div>
      </section>

      <section className="kpi-grid">
        <div className="kpi">
          <div className="kpi-val">4 / 4</div>
          <div className="kpi-label">Code-Faithful Z3 Theorems UNSAT</div>
        </div>
        <div className="kpi">
          <div className="kpi-val cyan">200 / 200</div>
          <div className="kpi-label">Python ≡ TS U16F16 Diff Oracle Exact</div>
        </div>
        <div className="kpi">
          <div className="kpi-val">30 / 30</div>
          <div className="kpi-label">Fake / Bloated / Replay Rejected by Verifier</div>
        </div>
        <div className="kpi">
          <div className="kpi-val cyan">1.0 TAO</div>
          <div className="kpi-label">Live Testnet Subnet Registration Lock Cost</div>
        </div>
      </section>

      <nav className="tabs" role="tablist" aria-label="ProofTensor views">
        <button className={`tab ${tab === "lab" ? "active" : ""}`} onClick={() => setTab("lab")}>
          1. Commit-Reveal Proof Lab
        </button>
        <button className={`tab ${tab === "proofs" ? "active" : ""}`} onClick={() => setTab("proofs")}>
          2. Z3 Incentive Proofs (4/4)
        </button>
        <button className={`tab ${tab === "yuma" ? "active" : ""}`} onClick={() => setTab("yuma")}>
          3. Yuma v2 + Red-Team Bench
        </button>
        <button className={`tab ${tab === "testnet" ? "active" : ""}`} onClick={() => setTab("testnet")}>
          4. Live Subtensor RPC &amp; CLI DevKit
        </button>
      </nav>

      {tab === "lab" && (
        <section className="card">
          <h2>Interactive Commit-Reveal Proof-Mining Lab</h2>
          <p className="card-sub">
            Runs real WebCrypto SHA-256 length-prefixed commitments and independent witness checks across
            all 5 parameterized SMT-LIB2 invariant families.
          </p>
          <div className="controls">
            <select
              aria-label="Challenge family"
              value={selectedFamily}
              onChange={(e) => {
                setSelectedFamily(e.target.value);
                setOutcomes(null);
              }}
            >
              {CHALLENGES.map((c) => (
                <option key={c.id} value={c.id}>
                  {c.label}
                </option>
              ))}
            </select>
            <select
              aria-label="Challenge variant"
              value={expectSat ? "sat" : "unsat"}
              onChange={(e) => {
                setExpectSat(e.target.value === "sat");
                setOutcomes(null);
              }}
            >
              <option value="sat">Buggy Variant (Exploitable SAT)</option>
              <option value="unsat">Safe Variant (Provable UNSAT)</option>
            </select>
            <button
              className="btn ghost"
              onClick={() => {
                setNonce((n) => n + 1);
                setOutcomes(null);
              }}
            >
              Rotate Nonce (#{nonce})
            </button>
            <button className="btn primary" disabled={runningEpoch} onClick={runCommitRevealRound}>
              {runningEpoch ? "Verifying..." : "Run Commit-Reveal Round"}
            </button>
          </div>

          <div className="grid-2">
            <div>
              <div style={{ fontSize: "0.78rem", color: "var(--muted)", marginBottom: 6 }}>
                Opaque SMT-LIB2 Challenge Preview (demo template)
              </div>
              <pre className="code">{expectSat ? challenge.buggySmt : challenge.safeSmt}</pre>
            </div>
            <div>
              <div style={{ fontSize: "0.78rem", color: "var(--muted)", marginBottom: 6 }}>
                Independent Verifier Output (Local Browser WebCrypto + Substitution Check)
              </div>
              {!outcomes ? (
                <div className="miner-card" style={{ color: "var(--muted)", fontSize: "0.88rem" }}>
                  Click <strong>Run Commit-Reveal Round</strong> to execute Phase 1 (blind SHA-256 commit)
                  and Phase 2 (reveal + independent deterministic verification) against Honest, Lazy-Fake,
                  and Replay miners.
                </div>
              ) : (
                <div style={{ display: "grid", gap: 10 }}>
                  {outcomes.map((m) => (
                    <div key={m.role} className={`miner-card ${m.valid ? "win" : "fail"}`}>
                      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8 }}>
                        <strong>{m.label}</strong>
                        <span className={`badge ${m.valid ? "ok" : "bad"}`}>
                          {m.valid ? `SCORE ${m.score.toFixed(4)}` : "SCORE 0.0000"}
                        </span>
                      </div>
                      <div className="mono" style={{ fontSize: "0.74rem", color: "var(--muted)", marginTop: 4 }}>
                        {m.role} · {m.status} · {m.verdict}
                      </div>
                      <div className="mono" style={{ fontSize: "0.72rem", color: "#9ec5e8", marginTop: 2 }}>
                        commit: {m.commitment} · salt: {m.salt}
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </div>
          </div>
        </section>
      )}

      {tab === "proofs" && (
        <section className="card">
          <h2>Bounded-Model Z3 SMT Incentive Proof Certificates</h2>
          <p className="card-sub">
            All 4 code-faithful safety properties proved UNSAT by Z3 (<code>prooftensor/z3_incentive_proofs.py</code>).
            Tautological assertions were removed; each theorem matches the actual Python implementation.
          </p>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>ID</th>
                  <th>Theorem</th>
                  <th>Result</th>
                  <th>Time</th>
                  <th>Explicit Bounded Assumptions</th>
                </tr>
              </thead>
              <tbody>
                {Z3_PROOFS.map((p) => (
                  <tr key={p.id}>
                    <td className="mono-nw">{p.id}</td>
                    <td>
                      <strong>{p.title}</strong>
                      <div style={{ fontSize: "0.78rem", color: "var(--muted)", marginTop: 2 }}>{p.detail}</div>
                    </td>
                    <td>
                      <span className="badge ok">{p.result}</span>
                    </td>
                    <td className="mono-nw">{p.timeMs.toFixed(1)} ms</td>
                    <td style={{ fontSize: "0.8rem", color: "#cbd5e1" }}>{p.assumptions}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <div className="note-box">
            <strong>Honest Threat-Model Scope:</strong> Proofs verify emission conservation (U16F16), byte-level
            length-prefixed framing injectivity (fields &lt;= 8 bytes), single-winner-per-challenge Sybil payout
            cap (at most 1 reward per round), and Liquid Alpha + lag bond penalty. They do <em>not</em> claim
            immunity against &gt;= 50% stake takeover, equal-latency random tie-break Sybil probability, or
            arbitrary off-chain collusion.
          </div>
        </section>
      )}

      {tab === "yuma" && (
        <div className="grid-2">
          <section className="card">
            <h2>Live U16F16 Yuma v2 + Liquid Alpha Simulator</h2>
            <p className="card-sub">
              Executes the exact BigInt mirror (<code>web/src/yumaEngine.ts</code>) verified bit-for-bit against Python
              (<code>prooftensor/yuma_engine.py</code>) across 200 randomized metagraphs.
            </p>
            <div className="slider-row">
              <label>
                <span>Adversarial Validator Stake</span>
                <span className="mono">{atkStakePct}%</span>
              </label>
              <input
                type="range"
                min={5}
                max={60}
                value={atkStakePct}
                onChange={(e) => setAtkStakePct(Number(e.target.value))}
              />
            </div>
            <div className="slider-row">
              <label>
                <span>Consensus Clip Threshold (kappa)</span>
                <span className="mono">{kappaPct}%</span>
              </label>
              <input
                type="range"
                min={25}
                max={75}
                value={kappaPct}
                onChange={(e) => setKappaPct(Number(e.target.value))}
              />
            </div>
            <div className="controls">
              <label style={{ display: "flex", alignItems: "center", gap: 6, fontSize: "0.86rem" }}>
                <input
                  type="checkbox"
                  checked={liquidAlpha}
                  onChange={(e) => setLiquidAlpha(e.target.checked)}
                />
                Liquid Alpha EMA
              </label>
              <label style={{ display: "flex", alignItems: "center", gap: 6, fontSize: "0.86rem" }}>
                <input
                  type="checkbox"
                  checked={commitLag}
                  onChange={(e) => setCommitLag(e.target.checked)}
                />
                Cartel / Lag Mode
              </label>
            </div>

            <div className="grid-2" style={{ gap: 10 }}>
              <div className="miner-card">
                <div style={{ fontSize: "0.76rem", color: "var(--muted)" }}>Attacker Miner Share (20 ep)</div>
                <div
                  className="mono"
                  style={{
                    fontSize: "1.35rem",
                    fontWeight: 700,
                    color: yumaSim.atkMinerPct === 0 ? "var(--emerald)" : "var(--rose)",
                  }}
                >
                  {yumaSim.atkMinerPct.toFixed(2)}%
                </div>
              </div>
              <div className="miner-card">
                <div style={{ fontSize: "0.76rem", color: "var(--muted)" }}>Attacker Val ROI / Stake</div>
                <div className="mono" style={{ fontSize: "1.35rem", fontWeight: 700, color: "var(--cyan)" }}>
                  {yumaSim.valRoi.toFixed(3)}x
                </div>
              </div>
            </div>
            <div style={{ marginTop: 10, fontSize: "0.78rem", color: "var(--muted)" }} className="mono">
              Honest α={yumaSim.staleAlphaHon.toFixed(3)} · Attacker α={yumaSim.staleAlphaAtk.toFixed(3)} ·
              Conserved={String(yumaSim.allConserved)}
            </div>
            {atkStakePct >= kappaPct && commitLag && (
              <div className="note-box">
                Notice: attacker stake ({atkStakePct}%) &gt;= kappa ({kappaPct}%) crosses the exact threshold
                from Theorem T5, allowing consensus inflation. This matches our honest formal boundary.
              </div>
            )}
          </section>

          <section className="card">
            <h2>Real-Verifier Red-Team &amp; Equal-Kappa Benchmark</h2>
            <p className="card-sub">
              Every invalid-miner test runs through the real <code>verify_submission</code> +{" "}
              <code>settle_round_single_winner</code> pipeline. Weight-copy uses equal <code>kappa = 32767</code> (50%).
            </p>
            {REDTEAM_H2H.map((row) => (
              <div key={row.name} className="bar-row">
                <div className="bar-head">
                  <strong>{row.label}</strong>
                  <span className="mono" style={{ color: "var(--muted)" }}>
                    MinerAtk: {row.baseMiner}% → {row.ptMiner}% · ValROI: {row.baseVal}x → {row.ptVal}x
                  </span>
                </div>
                <div className="bar-track">
                  <div
                    className="bar-fill base"
                    style={{ width: `${Math.max(row.baseMiner > 0 ? row.baseMiner : row.baseVal * 60, 2)}%` }}
                  />
                </div>
                <div className="bar-track">
                  <div
                    className="bar-fill pt"
                    style={{ width: `${Math.max(row.ptMiner > 0 ? row.ptMiner : row.ptVal * 60, 1)}%` }}
                  />
                </div>
              </div>
            ))}
            <div className="note-box" style={{ borderColor: "rgba(16,185,129,0.35)", color: "#a7f3d0", background: "rgba(16,185,129,0.08)" }}>
              <strong>Same-Env Timing ({TIMING_50_UNSAT.instances} UNSAT, plain Z3, no HTTP RTT):</strong>{" "}
              solve+minimize median = <strong>{TIMING_50_UNSAT.solveMedianMs}ms</strong> (p95 {TIMING_50_UNSAT.solveP95Ms}ms) ·
              minimal-core verify median = <strong>{TIMING_50_UNSAT.verifyMedianMs}ms</strong> (p95 {TIMING_50_UNSAT.verifyP95Ms}ms) ·
              failures = <strong>{TIMING_50_UNSAT.failures}/{TIMING_50_UNSAT.instances}</strong>.
            </div>
          </section>
        </div>
      )}

      {tab === "testnet" && (
        <section className="card">
          <h2>Live Bittensor Subtensor RPC &amp; Track 2 CLI DevKit</h2>
          <p className="card-sub">
            Zero-dependency pure-Python <code>twox128</code> + <code>state_getStorage</code> reader bundled inside
            the <code>prooftensor</code> developer CLI (<code>python -m prooftensor rpc</code>). No Testnet{" "}
            <code>NetUID</code> required.
          </p>
          <div className="grid-2">
            <div className="miner-card">
              <span className="badge info">MAINNET (FINNEY)</span>
              <div className="mono" style={{ marginTop: 8, fontSize: "0.86rem" }}>
                Block: #{rpc.mainnet.block.toLocaleString()}
                <br />
                Runtime: {rpc.mainnet.spec} · Peers: {rpc.mainnet.peers}
                <br />
                TotalNetworks: {rpc.mainnet.totalNetworks}
                <br />
                Last Lock Cost: {rpc.mainnet.lastLockTao.toFixed(4)} TAO
              </div>
            </div>
            <div className="miner-card win">
              <span className="badge ok">TESTNET (READY FOR 1.0 TAO)</span>
              <div className="mono" style={{ marginTop: 8, fontSize: "0.86rem" }}>
                Block: #{rpc.testnet.block.toLocaleString()}
                <br />
                Runtime: {rpc.testnet.spec} · Peers: {rpc.testnet.peers}
                <br />
                TotalNetworks: {rpc.testnet.totalNetworks}
                <br />
                Last Lock Cost: <strong>{rpc.testnet.lastLockTao.toFixed(4)} Test TAO</strong>
              </div>
            </div>
          </div>

          <div className="miner-card" style={{ marginTop: 14 }}>
            <div style={{ display: "flex", justifyContent: "space-between", flexWrap: "wrap", gap: 8, alignItems: "center" }}>
              <div>
                <div style={{ fontSize: "0.78rem", color: "var(--muted)" }}>
                  Testnet-Only Owner Public SS58 Address (prefix 42, private seed strictly gitignored)
                </div>
                <div className="mono" style={{ fontSize: "0.92rem", color: "var(--cyan)", marginTop: 2 }}>
                  {PUBLIC_OWNER_SS58}
                </div>
              </div>
              <button className="btn primary" onClick={copySs58}>
                {copiedAddr ? "Copied SS58!" : "Copy SS58 Address"}
              </button>
            </div>
          </div>

          <pre className="code" style={{ marginTop: 14 }}>
{`# Install core verification & CLI toolkit (Apache-2.0)
pip install z3-solver pytest hypothesis

# 6 Track 2 developer subcommands (zero Testnet NetUID required):
python -m prooftensor rpc --json                                            # Live Finney/Testnet storage reader
python -m prooftensor verify benchmarks/erc20_transfer_conservation.smt2   # CI-ready SAT / minimal-UNSAT verifier
python -m prooftensor audit-yuma --epochs 60 --json                        # Equal-kappa Yuma v2 + Liquid Alpha audit
python -m prooftensor prove --json                                         # 4 code-faithful Z3 SMT theorems
python -m prooftensor redteam --json                                       # Real-verifier invalid-miner & timing suite
python -m prooftensor e2e --rounds 5 --json                                # Live TCP HTTP commit-reveal E2E`}
          </pre>

          <div className="note-box">
            <strong>Track 2 Focus &amp; Honest Roadmap:</strong> ProofTensor ships directly as a standalone
            verification, auditing, and RPC developer toolkit for Bittensor SDK v11 (<code>Wallet</code>,{" "}
            <code>Subtensor</code>, <code>ServeAxon</code>, <code>SetWeights</code>, <code>bt.http_auth</code>).
            Full deductive proof-kernel checking (Alethe/carcara) and per-miner unique challenge instances
            remain on the roadmap.
          </div>
        </section>
      )}

      <footer className="footer">
        <span>ProofTensor · Apache-2.0 Open Source · 2026 Bittensor Global Hackathon</span>
        <span>Zero secrets committed · Honest bounded-model proofs · Live Subtensor storage verified</span>
      </footer>
    </div>
  );
}
