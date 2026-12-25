import { useEffect, useMemo, useState } from "react";
import { LINT_COUNTS, LINT_REPORTS, SWEEP_META, SWEEP_SUBNETS, WHATIF_CASES } from "./data";

type TabId = "replay" | "lint" | "whatif" | "cli";

export default function App() {
  const [tab, setTab] = useState<TabId>("replay");
  const [search, setSearch] = useState<string>("");
  const [filter, setFilter] = useState<"all" | "pass" | "fail" | "yuma3" | "multi">("all");
  const [selectedNet, setSelectedNet] = useState<number>(2);
  const [ruleFilter, setRuleFilter] = useState<string>("all");
  const [caseIdx, setCaseIdx] = useState<number>(0);
  const [liveBlock, setLiveBlock] = useState<number | null>(null);

  useEffect(() => {
    let alive = true;
    (async () => {
      try {
        const res = await fetch("https://entrypoint-finney.opentensor.ai:443", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ id: 1, jsonrpc: "2.0", method: "chain_getHeader", params: [] }),
        });
        if (!res.ok) return;
        const j = await res.json();
        const hex = j?.result?.number;
        if (alive && typeof hex === "string") setLiveBlock(parseInt(hex, 16));
      } catch {
        // leave null
      }
    })();
    return () => {
      alive = false;
    };
  }, []);

  const filteredSubnets = useMemo(() => {
    const q = search.trim();
    return SWEEP_SUBNETS.filter((s) => {
      if (q && !String(s.netuid).includes(q)) return false;
      if (filter === "pass") return s.within_001_pct;
      if (filter === "fail") return !s.within_001_pct;
      if (filter === "yuma3") return s.yuma3_on;
      if (filter === "multi") return s.mechanism_count >= 2;
      return true;
    });
  }, [search, filter]);

  const currentSubnet = useMemo(
    () => SWEEP_SUBNETS.find((s) => s.netuid === selectedNet) ?? SWEEP_SUBNETS[0],
    [selectedNet]
  );

  const filteredLint = useMemo(() => {
    if (ruleFilter === "all") return LINT_REPORTS;
    return LINT_REPORTS.filter((r) => r.findings.some((f) => f.rule_id === ruleFilter));
  }, [ruleFilter]);

  const activeCase = WHATIF_CASES[caseIdx] ?? WHATIF_CASES[0];

  return (
    <div className="app">
      <header className="topbar">
        <div className="brand">
          <img src="./assets/emblem.jpg" alt="ProofTensor Emblem" />
          <div>
            <div className="brand-title">ProofTensor</div>
            <div className="brand-sub">Bittensor Epoch Replay, Config Lint &amp; What-If Simulator</div>
          </div>
        </div>
        <div className="rpc-pills">
          <span className="pill">
            <span className="dot" />
            {liveBlock ? `Finney #${liveBlock.toLocaleString()} (live)` : `Measured ${SWEEP_META.captured_date}`}
          </span>
          <span className="pill cyan">
            {SWEEP_META.replayed_ok} / {SWEEP_META.attempted_non_root} subnets replayed
          </span>
          <span className="pill amber">Track 2 · Tools &amp; Infra</span>
        </div>
      </header>

      <section className="hero">
        <img className="hero-bg" src="./assets/hero.jpg" alt="ProofTensor" />
        <div className="hero-scrim" />
        <div className="hero-content">
          <div className="eyebrow">2026 Bittensor Global Hackathon · Track 2 (Tools and Infrastructure)</div>
          <h1>Replay Any Subnet Epoch. Test Changes Before Going On-Chain.</h1>
          <p>
            Open-source Python CLI and visual inspector following <code>raofoundation/subtensor</code>{" "}
            <code>run_epoch.rs</code>. Replay real mainnet epochs, catch inactive settings (like{" "}
            <code>LiquidAlphaOn</code> without <code>Yuma3On</code>), and run counterfactual parameter
            sweeps with explicit baseline drift.
          </p>
          <div className="controls" style={{ marginBottom: 0 }}>
            <button className="btn primary" onClick={() => setTab("replay")}>
              Inspect {SWEEP_META.replayed_ok} Subnets
            </button>
            <button className="btn ghost" onClick={() => setTab("lint")}>
              View Config Lint Findings
            </button>
            <button className="btn ghost" onClick={() => setTab("whatif")}>
              Explore What-If Cases
            </button>
          </div>
        </div>
      </section>

      <section className="kpi-grid">
        <div className="kpi">
          <div className="kpi-val">
            {SWEEP_META.yuma_all_within_001_pct} / {SWEEP_META.yuma_all_total}
          </div>
          <div className="kpi-label">All Yuma Subnets (&lt;0.01%) · {SWEEP_META.captured_date}</div>
        </div>
        <div className="kpi">
          <div className="kpi-val cyan">
            {SWEEP_META.all_within_001_pct} / {SWEEP_META.replayed_ok}
          </div>
          <div className="kpi-label">All Replayed Subnets Within 0.01%</div>
        </div>
        <div className="kpi">
          <div className="kpi-val">
            {LINT_COUNTS.LA_WITHOUT_YUMA3 ?? 0}
          </div>
          <div className="kpi-label">Mainnet Subnets: LA On, Yuma3 Off</div>
        </div>
        <div className="kpi">
          <div className="kpi-val cyan">3 cmds</div>
          <div className="kpi-label">replay · lint · whatif (Zero Wallet Required)</div>
        </div>
      </section>

      <nav className="tabs" role="tablist" aria-label="ProofTensor views">
        <button className={`tab ${tab === "replay" ? "active" : ""}`} onClick={() => setTab("replay")}>
          1. Epoch Replay ({SWEEP_META.replayed_ok} Subnets)
        </button>
        <button className={`tab ${tab === "lint" ? "active" : ""}`} onClick={() => setTab("lint")}>
          2. Config Linter
        </button>
        <button className={`tab ${tab === "whatif" ? "active" : ""}`} onClick={() => setTab("whatif")}>
          3. What-If &amp; Copier Lab
        </button>
        <button className={`tab ${tab === "cli" ? "active" : ""}`} onClick={() => setTab("cli")}>
          4. CLI Quickstart &amp; CI
        </button>
      </nav>

      {tab === "replay" && (
        <section className="card">
          <h2>Mainnet Epoch Replay Sweep ({SWEEP_META.captured_date})</h2>
          <p className="card-sub">
            Pre-computed from real Finney chain state using pure-Python SCALE RPC and NumPy (zero Bittensor
            wallet required). Every subnet &gt;= 0.01% error is shown openly below.
          </p>
          <div className="controls">
            <input
              type="text"
              placeholder="Filter netuid (e.g. 2, 44, 74)..."
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              style={{
                background: "#0b1522",
                color: "#e6edf3",
                border: "1px solid rgba(148,163,184,0.28)",
                borderRadius: 8,
                padding: "8px 12px",
                minWidth: 200,
              }}
            />
            {(["all", "pass", "fail", "yuma3", "multi"] as const).map((f) => (
              <button
                key={f}
                className={`btn ${filter === f ? "primary" : "ghost"}`}
                onClick={() => setFilter(f)}
              >
                {f === "all" && "All"}
                {f === "pass" && "Pass (<0.01%)"}
                {f === "fail" && "Err (>=0.01%)"}
                {f === "yuma3" && "Yuma3"}
                {f === "multi" && "Multi-Mech"}
              </button>
            ))}
          </div>

          {currentSubnet && (
            <div className="miner-card" style={{ marginBottom: 14 }}>
              <div style={{ display: "flex", justifyContent: "space-between", flexWrap: "wrap", gap: 8 }}>
                <strong>
                  SN{currentSubnet.netuid} @ block #{currentSubnet.epoch_block.toLocaleString()}
                </strong>
                <span className={`badge ${currentSubnet.within_001_pct ? "ok" : "bad"}`}>
                  {currentSubnet.within_001_pct ? "WITHIN 0.01%" : `${currentSubnet.max_div_err_pct.toFixed(4)}% ERR`}
                </span>
              </div>
              <div className="mono" style={{ fontSize: "0.8rem", color: "#cbd5e1", marginTop: 6 }}>
                N={currentSubnet.n_uids} · ActiveVals={currentSubnet.active_validators} · Mech={currentSubnet.mechanism_count} [{currentSubnet.mechanism_emission_split.join(", ")}] · Consensus={currentSubnet.epoch_consensus === "null" ? "Null" : "Yuma"} · Yuma3={String(currentSubnet.yuma3_on)} · LiquidAlpha={String(currentSubnet.liquid_alpha_on)} · Kappa={currentSubnet.kappa} · BondsPenalty={currentSubnet.bonds_penalty}
              </div>
              <div className="mono" style={{ fontSize: "0.8rem", color: "var(--cyan)", marginTop: 4 }}>
                Max Div Err: {currentSubnet.max_div_err_pct.toFixed(4)}% · Max Inc Err: {currentSubnet.max_inc_err_pct.toFixed(4)}% · L1/2 Div: {currentSubnet.l1_half_div_pct.toFixed(4)}%
              </div>
            </div>
          )}

          <div className="table-wrap" style={{ maxHeight: 420, overflowY: "auto" }}>
            <table>
              <thead>
                <tr>
                  <th>NetUID</th>
                  <th>Block</th>
                  <th>Mech</th>
                  <th>Mode</th>
                  <th>Max Div Err</th>
                  <th>Max Inc Err</th>
                  <th>L1/2</th>
                  <th>Status</th>
                </tr>
              </thead>
              <tbody>
                {filteredSubnets.map((s) => (
                  <tr
                    key={s.netuid}
                    style={{ cursor: "pointer", background: s.netuid === selectedNet ? "rgba(16,185,129,0.08)" : undefined }}
                    onClick={() => setSelectedNet(s.netuid)}
                  >
                    <td className="mono-nw">SN{s.netuid}</td>
                    <td className="mono-nw">{s.epoch_block}</td>
                    <td className="mono-nw">{s.mechanism_count}</td>
                    <td className="mono-nw">
                      {s.epoch_consensus === "null"
                        ? (s.yuma3_on || s.liquid_alpha_on ? "Null (Y3/LA off)" : "Null")
                        : (s.yuma3_on ? (s.liquid_alpha_on ? "Y3+LA" : "Y3") : s.liquid_alpha_on ? "Y2 (LA off)" : "Y2")}
                    </td>
                    <td className="mono-nw">{s.max_div_err_pct.toFixed(4)}%</td>
                    <td className="mono-nw">{s.max_inc_err_pct.toFixed(4)}%</td>
                    <td className="mono-nw">{s.l1_half_div_pct.toFixed(4)}%</td>
                    <td>
                      <span className={`badge ${s.within_001_pct ? "ok" : "bad"}`}>
                        {s.within_001_pct ? "PASS" : "FAIL"}
                      </span>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}

      {tab === "lint" && (
        <section className="card">
          <h2>Chain-Grounded Configuration Linter ({SWEEP_META.captured_date})</h2>
          <p className="card-sub">
            Zero arbitrary risk scores. Every finding cites exact storage values and{" "}
            <code>raofoundation/subtensor</code> Rust source logic.
          </p>
          <div className="controls">
            <button
              className={`btn ${ruleFilter === "all" ? "primary" : "ghost"}`}
              onClick={() => setRuleFilter("all")}
            >
              All Rules ({LINT_REPORTS.length} subnets)
            </button>
            {Object.entries(LINT_COUNTS).map(([rule, cnt]) => (
              <button
                key={rule}
                className={`btn ${ruleFilter === rule ? "primary" : "ghost"}`}
                onClick={() => setRuleFilter(rule)}
              >
                {rule} ({cnt})
              </button>
            ))}
          </div>
          <div style={{ display: "grid", gap: 10, maxHeight: 480, overflowY: "auto" }}>
            {filteredLint.map((r) => (
              <div key={r.netuid} className="miner-card">
                <div style={{ display: "flex", justifyContent: "space-between", flexWrap: "wrap", gap: 6 }}>
                  <strong>
                    SN{r.netuid} @ block #{r.epoch_block.toLocaleString()}
                  </strong>
                  <span className="mono" style={{ fontSize: "0.78rem", color: "var(--muted)" }}>
                    {r.findings.length} finding(s) · mech={r.mechanism_count}
                  </span>
                </div>
                {r.findings.map((f, idx) => (
                  <div key={idx} style={{ marginTop: 8, paddingTop: 8, borderTop: "1px solid rgba(148,163,184,0.14)" }}>
                    <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
                      <span className={`badge ${f.severity === "warning" ? "bad" : "info"}`}>{f.rule_id}</span>
                      <span style={{ fontSize: "0.86rem", fontWeight: 600 }}>{f.title}</span>
                    </div>
                    <div style={{ fontSize: "0.8rem", color: "#cbd5e1", marginTop: 4 }}>{f.explanation}</div>
                    <div className="mono" style={{ fontSize: "0.74rem", color: "var(--muted)", marginTop: 4 }}>
                      observed: {JSON.stringify(f.observed)}
                    </div>
                  </div>
                ))}
              </div>
            ))}
          </div>
        </section>
      )}

      {tab === "whatif" && (
        <section className="card">
          <h2>Multi-Epoch Counterfactual What-If &amp; Virtual Copier Lab</h2>
          <p className="card-sub">
            Real consecutive mainnet epochs replayed with parameter overrides. Multi-epoch zero-override
            baseline drift is always reported alongside counterfactual deltas.
          </p>
          {!activeCase ? (
            <div className="note-box">No pre-computed what-if case studies loaded yet.</div>
          ) : (
            <>
              <div className="controls">
                {WHATIF_CASES.map((c, idx) => (
                  <button
                    key={c.id}
                    className={`btn ${caseIdx === idx ? "primary" : "ghost"}`}
                    onClick={() => setCaseIdx(idx)}
                  >
                    {c.title.split(":")[0]}
                  </button>
                ))}
              </div>
              <div className="miner-card" style={{ marginBottom: 14 }}>
                <strong>{activeCase.title}</strong>
                <div className="mono" style={{ fontSize: "0.78rem", color: "var(--cyan)", marginTop: 4 }}>
                  {activeCase.command}
                </div>
                <div className="mono" style={{ fontSize: "0.8rem", color: "#cbd5e1", marginTop: 6 }}>
                  SN{activeCase.result.netuid} · {activeCase.result.epochs_count} epochs ({activeCase.result.start_block} → {activeCase.result.end_block}) · Mean miner turnover L1/2: {activeCase.result.mean_miner_turnover_l1_half.toFixed(4)}
                </div>
                <div className="mono" style={{ fontSize: "0.8rem", color: "#a7f3d0", marginTop: 4 }}>
                  Baseline multi-epoch drift (0 overrides): max {activeCase.result.baseline_multi_epoch_drift.max_div_err_pp.toFixed(4)}pp · L1/2 {activeCase.result.baseline_multi_epoch_drift.l1_half_div_err_pct.toFixed(4)}%
                  {typeof activeCase.result.warmup_epochs_excluded === "number" && activeCase.result.warmup_epochs_excluded > 0
                    ? ` · Warmup excluded: ${activeCase.result.warmup_epochs_excluded} epoch(s)`
                    : ""}
                </div>
              </div>

              <div className="grid-2">
                <div className="table-wrap">
                  <table>
                    <thead>
                      <tr>
                        <th>Hotkey</th>
                        <th>Base%</th>
                        <th>New%</th>
                        <th>Delta (pp)</th>
                      </tr>
                    </thead>
                    <tbody>
                      {activeCase.result.top_validator_deltas.slice(0, 8).map((d) => (
                        <tr key={d.hotkey}>
                          <td className="mono-nw">{d.hotkey.slice(0, 12)}...</td>
                          <td className="mono-nw">{d.baseline_div_pct.toFixed(4)}</td>
                          <td className="mono-nw">{d.counterfactual_div_pct.toFixed(4)}</td>
                          <td className="mono-nw" style={{ color: d.delta_pp >= 0 ? "var(--emerald)" : "var(--rose)" }}>
                            {d.delta_pp >= 0 ? "+" : ""}{d.delta_pp.toFixed(4)}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>

                <div className="table-wrap">
                  <table>
                    <thead>
                      <tr>
                        <th>Copier Lag</th>
                        <th>Stake%</th>
                        <th>Avg Div%</th>
                        <th>Avg ROI</th>
                        <th>Final Ep ROI</th>
                      </tr>
                    </thead>
                    <tbody>
                      {activeCase.result.virtual_copier_sweep.map((c) => (
                        <tr key={c.lag_epochs}>
                          <td className="mono-nw">{c.lag_epochs} epoch(s)</td>
                          <td className="mono-nw">{c.copier_stake_pct.toFixed(1)}%</td>
                          <td className="mono-nw">{c.copier_avg_div_share_pct.toFixed(4)}%</td>
                          <td className="mono-nw">{c.roi_per_stake.toFixed(4)}x</td>
                          <td className="mono-nw">{typeof c.final_epoch_roi_per_stake === "number" ? `${c.final_epoch_roi_per_stake.toFixed(4)}x` : "-"}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>

              {activeCase.result.bond_warmup_note && (
                <div className="note-box" style={{ marginBottom: 10 }}>
                  <strong>EMA Bond Warmup Note:</strong> {activeCase.result.bond_warmup_note}
                </div>
              )}

              <div className="note-box">
                <strong>Assumption:</strong> {activeCase.result.assumption}
              </div>
            </>
          )}
        </section>
      )}

      {tab === "cli" && (
        <section className="card">
          <h2>Developer Quickstart &amp; GitHub Actions CI</h2>
          <p className="card-sub">
            Zero wallet, zero <code>bittensor-core</code> C-extension, zero <code>z3-solver</code> required.
            Works on Windows, Linux, and macOS with Python 3.10+ and NumPy.
          </p>
          <pre className="code">
{`git clone https://github.com/dividendforensics/prooftensor-bittensor.git
cd prooftensor-bittensor
pip install ".[dev]"

# 1. Replay any mainnet subnet epoch (current or historical block)
prooftensor replay --netuid 2 --save-snapshot sn2.json
prooftensor replay --from-snapshot sn2.json --json

# 2. Lint subnet settings against chain rules (no arbitrary risk score)
prooftensor lint --netuid 74
prooftensor lint --from-snapshot tests/fixtures/epochs/sn74_*.json --json

# 3. Test a setting change across real consecutive epochs + virtual weight-copier
prooftensor whatif --netuid 28 --epochs 8 --set yuma3_enabled=true --add-copier`}
          </pre>
          <div className="note-box" style={{ marginTop: 12 }}>
            <strong>Attribution &amp; CI Workflow:</strong> Epoch math follows{" "}
            <code>raofoundation/subtensor</code> <code>pallets/subtensor/src/epoch/run_epoch.rs</code> (Apache-2.0).
            Copy <code>.github/workflows/prooftensor-whatif.yml</code> to automatically run <code>replay</code>,{" "}
            <code>lint</code>, and <code>whatif</code> on every subnet config pull request.
          </div>
        </section>
      )}

      <footer className="footer">
        <span>ProofTensor · Apache-2.0 · 2026 Bittensor Global Hackathon (Track 2)</span>
        <span>Measured {SWEEP_META.captured_date} · Failures disclosed openly · Zero wallet required</span>
      </footer>
    </div>
  );
}
