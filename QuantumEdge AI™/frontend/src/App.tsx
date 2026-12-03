import { useEffect, useState } from "react";
import { fmt, inr, istTime, post, usePoll } from "./api";
import { Badge, Card, Codes, Empty, Meter, Prov, Table } from "./ui";
import PriceChart from "./PriceChart";
import { Bars, Columns, LineChart, PayoffChart, timeFmt, timeFmtS } from "./charts";

const TABS = [
  "1 · Market data",
  "2 · Regime & ORACLE",
  "3 · Strategy",
  "4 · Execution",
  "5 · Reconciliation",
  "6 · AI learning",
];

export default function App() {
  const [tab, setTab] = useState(() => Number(safeGet("qe.tab") ?? 0));
  useEffect(() => safeSet("qe.tab", String(tab)), [tab]);
  const { data: st } = usePoll<any>("/api/status", 1500);
  return (
    <div className="app">
      <Header st={st} />
      <nav className="tabs" role="tablist">
        {TABS.map((t, i) => (
          <button key={t} role="tab" aria-selected={tab === i} className={tab === i ? "on" : ""} onClick={() => setTab(i)}>{t}</button>
        ))}
      </nav>
      <main>
        {tab === 0 && <MarketWs />}
        {tab === 1 && <RegimeWs />}
        {tab === 2 && <StrategyWs />}
        {tab === 3 && <ExecutionWs />}
        {tab === 4 && <AnalyticsWs />}
        {tab === 5 && <LearningWs />}
      </main>
      <footer>QuantumEdge AI™ · PAPER TRADING ONLY · LIVE EXECUTION LOCKED · Scores are evidence, not probabilities.</footer>
    </div>
  );
}

function safeGet(k: string) { try { return localStorage.getItem(k); } catch { return null; } }
function safeSet(k: string, v: string) { try { localStorage.setItem(k, v); } catch { /* ignore */ } }

/* ---------------- persistent header (spec 11) ---------------- */
function Header({ st }: { st: any }) {
  const [open, setOpen] = useState(false);
  const run = st?.run ?? {};
  const pnl = st?.daily_pnl ?? 0;
  const limit = st?.daily_loss_limit ?? 15000;
  const health = st?.data_health ?? {};
  return (
    <header className="top">
      <div className="brand">QuantumEdge AI™</div>
      <Badge kind="paper">PAPER</Badge>
      <Badge kind={st?.live_lock === "ENGAGED" ? "ok" : "bad"}>Live lock: {st?.live_lock ?? "…"}</Badge>
      <Badge kind={st?.platform?.state === "NORMAL" ? "ok" : st?.platform?.state === "HALTED" ? "bad" : "warn"}>{st?.platform?.state ?? "…"}</Badge>
      {["NIFTY", "BANKNIFTY"].map((u) => (
        <Badge key={u} kind={health[u]?.result === "PASS" ? "ok" : health[u] ? "warn" : "muted"} title={(health[u]?.reasons ?? []).join(", ")}>
          {u} data {health[u]?.result ?? "—"}
        </Badge>
      ))}
      <span className="stat">Day P&L <b className={pnl < 0 ? "neg" : "pos"}>{inr(pnl)}</b> / limit {inr(-limit)}</span>
      <span className="stat">Open {st?.open_positions ?? 0}</span>
      <span className="stat">{st?.now_ms ? `Market time ${istTime(st.now_ms)} IST` : ""}</span>
      {(st?.provenance_seen ?? []).includes("SYNTHETIC") && <Badge kind="synthetic">SYNTHETIC DATA</Badge>}
      <span className="spacer" />
      <span className="run" title={run.error}>{run.label ?? "No session"} · {run.state}</span>
      <button className="ghost" onClick={() => setOpen(!open)}>Session…</button>
      {open && <RunPanel onClose={() => setOpen(false)} />}
    </header>
  );
}

function RunPanel({ onClose }: { onClose: () => void }) {
  const { data } = usePoll<any>("/api/sessions", 10000);
  const [mode, setMode] = useState("simulate");
  const [script, setScript] = useState("staircase");
  const [session, setSession] = useState("");
  const [speed, setSpeed] = useState(120);
  const [err, setErr] = useState<string | null>(null);
  const start = async () => {
    try { await post("/api/run", { mode, script, session, speed }); onClose(); } catch (e: any) { setErr(String(e.message)); }
  };
  return (
    <div className="popover">
      <label>Source <select value={mode} onChange={(e) => setMode(e.target.value)}>
        <option value="simulate">Simulated day (synthetic)</option>
        <option value="replay">Recorded DhanHQ session</option>
      </select></label>
      {mode === "simulate" ? (
        <label>Script <select value={script} onChange={(e) => setScript(e.target.value)}>
          {(data?.scripts ?? ["staircase"]).map((s: string) => <option key={s}>{s}</option>)}
        </select></label>
      ) : (
        <label>Session <select value={session} onChange={(e) => setSession(e.target.value)}>
          <option value="">Choose…</option>
          {(data?.sessions ?? []).map((s: any) => <option key={s.name} value={s.name}>{s.name}{s.simulated ? " (simulated)" : ""}</option>)}
        </select></label>
      )}
      {mode === "replay" && !data?.sessions?.length && <p className="muted small">No sessions in {data?.data_dir}. Record one with the recorder first.</p>}
      <label>Speed <select value={speed} onChange={(e) => setSpeed(Number(e.target.value))}>
        {[1, 10, 60, 120, 600, 0].map((s) => <option key={s} value={s}>{s === 0 ? "As fast as possible" : `${s}×`}</option>)}
      </select></label>
      <div className="row"><button onClick={start}>Start</button><button className="ghost" onClick={() => post("/api/stop", {})}>Stop</button><button className="ghost" onClick={onClose}>Close</button></div>
      {err && <p className="neg small">{err}</p>}
    </div>
  );
}

/* ---------------- 1 market data ---------------- */
function MarketWs() {
  const { data, error } = usePoll<any>("/api/market", 2000);
  const { data: rg } = usePoll<any>("/api/regime", 4000);
  if (!data) return <Empty>{error ?? "Loading…"}</Empty>;
  return (
    <div className="grid two">
      {["NIFTY", "BANKNIFTY"].map((u) => (
        <Card key={u} title={`${u} · 5-minute candles and indicators`}>
          <PriceChart underlying={u} forecasts={rg?.forecasts?.[u]} />
        </Card>
      ))}
      <Card title="Quotes (CVMD)">
        <Table cols={[
          { k: "instrument_id", label: "Instrument" },
          { k: "ltp", label: "LTP", num: true, r: (r) => fmt(r.ltp) },
          { k: "bid", label: "Bid", num: true, r: (r) => fmt(r.bid) },
          { k: "ask", label: "Ask", num: true, r: (r) => fmt(r.ask) },
          { k: "oi", label: "OI", num: true, r: (r) => fmt(r.oi, 0) },
          { k: "age_ms", label: "Age", num: true, r: (r) => `${fmt(r.age_ms / 1000, 1)} s` },
          { k: "provenance", label: "Source", r: (r) => <Prov p={r.provenance} stale={r.age_ms > 10000} /> },
          { k: "quality", label: "Quality" },
        ]} rows={data.quotes} />
      </Card>
      <Card title="Evidence families (AIET/AUIDS)">
        {["NIFTY", "BANKNIFTY"].map((u) => {
          const f = data.features?.[u];
          if (!f) return <Empty key={u}>{u}: waiting for the first closed 5-minute bar.</Empty>;
          return (
            <div key={u} className="fam">
              <h4>{u} · D = {fmt(f.D, 1)} · coverage {fmt(f.coverage * 100, 0)}%</h4>
              <Bars max={10} valueFmt={(v) => fmt(v, 2)} items={Object.entries(f.families).map(([fam, v]: any) => ({ label: `${fam} (w ${v.weight})`, value: v.F, hint: `coverage ${fmt(v.coverage * 100, 0)}%` }))} />
              <Table dense cols={[
                { k: "fam", label: "Family" },
                { k: "F", label: "F (−10…+10)", num: true, r: (r) => <span className={r.F > 0 ? "pos" : r.F < 0 ? "neg" : ""}>{fmt(r.F, 2)}</span> },
                { k: "weight", label: "Weight", num: true },
                { k: "coverage", label: "Coverage", num: true, r: (r) => `${fmt(r.coverage * 100, 0)}%` },
              ]} rows={Object.entries(f.families).map(([fam, v]: any) => ({ fam, ...v }))} />
              <p className="small muted">Limitations: {(f.limitations ?? []).join(", ") || "none"}</p>
            </div>
          );
        })}
      </Card>
      {data.chains.map((ch: any) => (
        <Card key={`${ch.underlying}-${ch.expiry}`} title={`${ch.underlying} option chain · ${ch.expiry}`} right={<><Prov p={ch.provenance} stale={ch.age_ms > 20000} /> <span className="muted small">age {fmt(ch.age_ms / 1000, 0)} s</span></>}>
          <ChainCharts ch={ch} />
          <Chain ch={ch} />
        </Card>
      ))}
    </div>
  );
}

function ChainCharts({ ch }: { ch: any }) {
  const strikes = Array.from(new Set(ch.rows.map((r: any) => r.strike))).sort((a: any, b: any) => a - b) as number[];
  const by = (k: number, t: string) => ch.rows.find((r: any) => r.strike === k && r.kind === t) ?? {};
  const totCE = ch.rows.filter((r: any) => r.kind === "CE").reduce((a: number, r: any) => a + (r.oi ?? 0), 0);
  const totPE = ch.rows.filter((r: any) => r.kind === "PE").reduce((a: number, r: any) => a + (r.oi ?? 0), 0);
  return (
    <div className="grid two tight">
      <div>
        <h4>Open interest by strike <span className="muted small">PCR (shown strikes) {fmt(totCE ? totPE / totCE : null, 2)}</span></h4>
        <Columns pair={["CE OI", "PE OI"]} valueFmt={(v) => fmt(v / 1000, 0) + "k"} items={strikes.map((k) => ({ label: String(k), a: by(k, "CE").oi ?? 0, b: by(k, "PE").oi ?? 0 }))} />
      </div>
      <div>
        <h4>IV smile</h4>
        <LineChart height={180} yFmt={(v) => fmt(v, 1) + "%"} refs={ch.spot ? [{ x: ch.spot, label: "spot", color: "var(--ink)", dash: false }] : []}
          series={[
            { name: "CE IV", color: "var(--c2)", points: strikes.map((k) => ({ x: k, y: by(k, "CE").iv })) },
            { name: "PE IV", color: "var(--c5)", points: strikes.map((k) => ({ x: k, y: by(k, "PE").iv })) },
          ]} />
      </div>
    </div>
  );
}

function Chain({ ch }: { ch: any }) {
  const strikes = Array.from(new Set(ch.rows.map((r: any) => r.strike))).sort((a: any, b: any) => a - b) as number[];
  const by = (k: number, t: string) => ch.rows.find((r: any) => r.strike === k && r.kind === t) ?? {};
  return (
    <div className="table-wrap">
      <table className="dense chain">
        <thead><tr><th className="num">CE OI</th><th className="num">IV</th><th className="num">Δ</th><th className="num">Bid</th><th className="num">Ask</th><th className="strike">Strike</th><th className="num">Bid</th><th className="num">Ask</th><th className="num">Δ</th><th className="num">IV</th><th className="num">PE OI</th></tr></thead>
        <tbody>
          {strikes.map((k) => {
            const c = by(k, "CE"), p = by(k, "PE");
            const atm = ch.spot && Math.abs(k - ch.spot) === Math.min(...strikes.map((s) => Math.abs(s - ch.spot)));
            return (
              <tr key={k} className={atm ? "atm" : ""}>
                <td className="num">{fmt(c.oi, 0)}</td><td className="num">{fmt(c.iv, 1)}</td><td className="num">{fmt(c.delta, 2)}</td><td className="num">{fmt(c.bid)}</td><td className="num">{fmt(c.ask)}</td>
                <td className="strike">{k}</td>
                <td className="num">{fmt(p.bid)}</td><td className="num">{fmt(p.ask)}</td><td className="num">{fmt(p.delta, 2)}</td><td className="num">{fmt(p.iv, 1)}</td><td className="num">{fmt(p.oi, 0)}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

/* ---------------- 2 regime and ORACLE ---------------- */
function RegimeWs() {
  const { data, error } = usePoll<any>("/api/regime", 2500);
  const { data: mk } = usePoll<any>("/api/market", 4000);
  if (!data) return <Empty>{error ?? "Loading…"}</Empty>;
  return (
    <div className="grid two">
      {["NIFTY", "BANKNIFTY"].map((u) => {
        const r = data.regime?.[u];
        if (!r) return <Card key={u} title={u}><Empty>No regime yet: the first evaluation runs on the first closed 5-minute bar.</Empty></Card>;
        return (
          <Card key={u} title={<>{u} · <span className="regime">{r.regime_ref} {r.regime_name}</span></>} right={<Badge kind={r.status === "CLASSIFIED" ? "ok" : "warn"}>{r.status}</Badge>}>
            <div className="kv">
              <div><span>Confidence</span><b>{fmt(r.confidence, 2)}</b> <Badge kind={r.confidence_band === "HIGH" ? "ok" : r.confidence_band === "MODERATE" ? "info" : "warn"}>{r.confidence_band}</Badge><Meter value={r.confidence} /></div>
              <div><span>Composite D</span><b className={r.composite_D > 0 ? "pos" : r.composite_D < 0 ? "neg" : ""}>{fmt(r.composite_D, 1)}</b> <span className="muted small">(−100…+100, not a probability)</span></div>
              <div><span>Agreement · coverage · quality</span><b>{fmt(r.agreement, 2)} · {fmt(r.coverage, 2)} · {fmt(r.quality_factor, 1)}</b></div>
              <div><span>Maturity</span><b>{r.maturity ?? "—"}</b></div>
              <div><span>Remaining opportunity</span><b>{fmt(r.remaining_opportunity?.points, 0)} pts · {fmt(r.remaining_opportunity?.atr, 1)} ATR</b></div>
              <div><span>Invalidation</span><b>{fmt(r.invalidation?.level)}</b> <span className="muted small">{r.invalidation?.rule}</span></div>
            </div>
            <div className="dims">{Object.entries(r.dimensions).map(([k, v]: any) => <div key={k}><span>{k.replace(/_/g, " ")}</span><b>{v}</b></div>)}</div>
            <p><b>Supporting:</b> <Codes codes={r.supporting} /> <b>Conflicting:</b> <Codes codes={r.conflicting} /></p>
            {r.exhaustion_signs?.length > 0 && <p><b>Exhaustion signs:</b> <Codes codes={r.exhaustion_signs} /></p>}
            <ul className="explain">{r.explanation.map((x: string, i: number) => <li key={i}>{x}</li>)}</ul>
            <RegimeCalc r={r} f={mk?.features?.[u]} />
            <h4>Regime history: D and confidence</h4>
            <LineChart height={170} xFmt={timeFmt} zero yFmt={(v) => fmt(v, 0)}
              refs={[{ y: 65, label: "confidence gate 0.65 (×100)", color: "var(--warn)" }]}
              series={[
                { name: "D (−100…+100)", color: "var(--c1)", points: (data.history?.[u] ?? []).map((h: any) => ({ x: h.ts_ms, y: h.D })) },
                { name: "Confidence ×100", color: "var(--c3)", points: (data.history?.[u] ?? []).map((h: any) => ({ x: h.ts_ms, y: h.confidence == null ? null : h.confidence * 100 })), step: true },
              ]} />
            <h4>ORACLE fan <Badge kind="warn">UNCALIBRATED</Badge></h4>
            <LineChart height={170} xFmt={(v) => `${v} m`} yFmt={(v) => fmt(v, 0)}
              series={["p90", "p50", "p10"].map((k, i) => ({ name: k.toUpperCase(), color: "var(--c4)", dash: i !== 1, points: [{ x: 0, y: (data.forecasts?.[u] ?? [])[0]?.spot }, ...(data.forecasts?.[u] ?? []).filter((f: any) => f.horizon !== "close").map((f: any) => ({ x: f.horizon_min, y: f[k] }))] }))} />
            <h4>ORACLE forecast <Badge kind="warn">UNCALIBRATED</Badge> <span className="muted small">random-walk baseline</span></h4>
            <Table dense cols={[
              { k: "horizon", label: "Horizon", r: (f) => f.horizon === "close" ? "close" : `${f.horizon} m` },
              { k: "p10", label: "P10", num: true, r: (f) => fmt(f.p10, 1) },
              { k: "p50", label: "P50", num: true, r: (f) => fmt(f.p50, 1) },
              { k: "p90", label: "P90", num: true, r: (f) => fmt(f.p90, 1) },
              { k: "expected_move_pts", label: "Exp. move", num: true, r: (f) => fmt(f.expected_move_pts, 1) },
            ]} rows={data.forecasts?.[u] ?? []} />
            <h4>Transitions</h4>
            <div className="timeline">{(data.transitions?.[u] ?? []).slice(-12).map((h: any, i: number) => (
              <span key={i} title={`confidence ${fmt(h.confidence, 2)}`}>{istTime(h.ts_ms)} → REG{String(h.code ?? 0).padStart(2, "0")}</span>
            ))}</div>
          </Card>
        );
      })}
      <Card title="Forecast accuracy to date" className="span2">
        <Table dense cols={[
          { k: "h", label: "Horizon" }, { k: "n", label: "N", num: true },
          { k: "mae_p50", label: "MAE P50", num: true, r: (r) => fmt(r.mae_p50, 1) },
          { k: "pinball", label: "Pinball", num: true, r: (r) => fmt(r.pinball, 2) },
          { k: "coverage_80", label: "80% coverage (target 0.78–0.82)", num: true, r: (r) => fmt(r.coverage_80, 2) },
        ]} rows={Object.entries(data.forecast_accuracy ?? {}).map(([h, v]: any) => ({ h, ...v }))} />
      </Card>
    </div>
  );
}

function RegimeCalc({ r, f }: { r: any; f: any }) {
  if (!f) return null;
  const fams = Object.entries(f.families ?? {}).map(([fam, v]: any) => ({ fam, ...v, wf: v.F == null || !v.weight ? null : v.F * v.weight }));
  const used = fams.filter((x) => x.wf != null);
  const sw = used.reduce((a, x) => a + x.weight, 0), swf = used.reduce((a, x) => a + x.wf, 0);
  return (
    <details className="calc" open>
      <summary>How these numbers are calculated</summary>
      <p className="formula">D = 10 × Σ(w<sub>f</sub> × F<sub>f</sub>) ÷ Σ w<sub>f</sub> over families present = 10 × {fmt(swf, 2)} ÷ {fmt(sw, 0)} = <b>{fmt(sw ? (10 * swf) / sw : null, 1)}</b></p>
      <Table dense cols={[
        { k: "fam", label: "Family" },
        { k: "members", label: "Features OK", num: true },
        { k: "coverage", label: "Coverage", num: true, r: (x) => `${fmt(x.coverage * 100, 0)}%` },
        { k: "F", label: "F (−10…+10)", num: true, r: (x) => fmt(x.F, 2) },
        { k: "weight", label: "Weight", num: true },
        { k: "wf", label: "w × F", num: true, r: (x) => x.wf == null ? <span className="muted">excluded</span> : fmt(x.wf, 1) },
      ]} rows={fams} />
      <p className="formula">Confidence C = A × K × Q = {fmt(r.agreement, 2)} (agreement: weight share of families on D's side) × {fmt(r.coverage, 2)} (coverage) × {fmt(r.quality_factor, 1)} (data quality) = <b>{fmt(r.confidence, 2)}</b>. Gate G04 needs ≥ 0.65.</p>
      <p className="small muted">F per family = mean evidence of its features × min(1, coverage ÷ 0.60). Volatility weight is 0 (SDD default). Optional families with no data are excluded.</p>
      <details>
        <summary>Feature-level evidence ({Object.keys(f.values ?? {}).length} features)</summary>
        <Table dense cols={[
          { k: "family", label: "Family" }, { k: "name", label: "Feature" },
          { k: "value", label: "Value", num: true, r: (x) => fmt(x.value, 3) },
          { k: "evidence", label: "Evidence (−10…+10)", num: true, r: (x) => <span className={x.evidence > 0 ? "pos" : x.evidence < 0 ? "neg" : ""}>{fmt(x.evidence, 2)}</span> },
          { k: "status", label: "Status" }, { k: "provenance", label: "Source", r: (x) => <Prov p={x.provenance} /> },
        ]} rows={Object.values(f.values ?? {}).sort((a: any, b: any) => a.family.localeCompare(b.family))} />
      </details>
    </details>
  );
}

/* ---------------- 3 strategy ---------------- */
const SUBS = ["regime_suitability", "forecast_alignment", "market_structure", "momentum", "participation", "entry_quality", "remaining_opportunity", "option_suitability", "execution_feasibility", "net_risk_reward"];
const WEIGHTS: Record<string, number> = { regime_suitability: 15, forecast_alignment: 15, market_structure: 10, momentum: 10, participation: 10, entry_quality: 10, remaining_opportunity: 10, option_suitability: 10, execution_feasibility: 5, net_risk_reward: 5 };

function StrategyWs() {
  const { data, error } = usePoll<any>("/api/strategy", 2500);
  const [sel, setSel] = useState<any>(null);
  if (!data) return <Empty>{error ?? "Loading…"}</Empty>;
  const latest = (u: string) => data.selections.find((s: any) => s.underlying === u);
  return (
    <div className="grid two">
      {["NIFTY", "BANKNIFTY"].map((u) => {
        const s = latest(u);
        const cands = data.candidates?.[u] ?? [];
        return (
          <Card key={u} title={`${u} · latest decision`} right={s && <span className="muted small">{istTime(s.ts_ms)} · {s.regime_name}</span>}>
            {!s ? <Empty>No evaluation yet.</Empty> : (
              <div className={`decision ${s.decision === "SELECTED" ? "go" : "stop"}`}>
                <b>{s.decision.replace(/_/g, " ")}</b>
                {s.decision === "NO_TRADE" && <div>Why: <Codes codes={s.no_trade_reasons} /></div>}
                <div className="small muted">{s.n_candidates} candidates · {s.n_passing} passed every gate</div>
              </div>
            )}
            <Featured cands={cands} onDetail={setSel} />
            <Table dense cols={[
              { k: "engine_id", label: "Engine", r: (c) => c.engine_id.replace("_", " ").toLowerCase() },
              { k: "strategy", label: "Strategy", r: (c) => `${c.strategy_id} ${c.strategy_name}` },
              { k: "state", label: "State", r: (c) => <Badge kind={c.state === "SELECTED" ? "ok" : c.state === "REJECTED" ? "bad" : "info"}>{c.state}</Badge> },
              { k: "score", label: "Score", num: true, r: (c) => <ScoreBar c={c} /> },
              { k: "rr", label: "Net R:R", num: true, r: (c) => fmt(c.economics?.net_rr, 2) },
              { k: "gates", label: "Failed gates", r: (c) => <Codes codes={c.reasons} /> },
              { k: "x", label: "", r: (c) => <button className="link" onClick={() => setSel(c)}>Detail</button> },
            ]} rows={cands} />
          </Card>
        );
      })}
      {sel && <CandidateDetail c={sel} onClose={() => setSel(null)} />}
      <Card title="Decision log" className="span2">
        <Table dense cols={[
          { k: "ts", label: "Time", r: (s) => istTime(s.ts_ms) },
          { k: "underlying", label: "Underlying" },
          { k: "regime_name", label: "Regime" },
          { k: "decision", label: "Decision", r: (s) => <Badge kind={s.decision === "SELECTED" ? "ok" : s.decision === "NO_TRADE" ? "muted" : "info"}>{s.decision}</Badge> },
          { k: "why", label: "NO TRADE reasons", r: (s) => <Codes codes={s.no_trade_reasons} /> },
        ]} rows={data.selections} />
      </Card>
    </div>
  );
}

function pickFeatured(cands: any[]) {
  const priced = cands.filter((c) => c.payoff?.points?.length);
  return priced.find((c) => c.state === "SELECTED") ?? priced.filter((c) => c.state !== "REJECTED").sort((a, b) => (b.score ?? -1) - (a.score ?? -1))[0]
    ?? priced.sort((a, b) => (b.score ?? -1) - (a.score ?? -1))[0];
}

function Featured({ cands, onDetail }: { cands: any[]; onDetail: (c: any) => void }) {
  const c = pickFeatured(cands);
  if (!c) return <Empty>No candidate reached contract selection, so there is no payoff to draw.</Empty>;
  return (
    <div className="featured">
      <h4>{c.state === "SELECTED" ? "Chosen strategy" : "Best-scoring candidate (not selected)"}: {c.strategy_id} {c.strategy_name} <Badge kind={c.state === "SELECTED" ? "ok" : c.state === "REJECTED" ? "bad" : "info"}>{c.state}</Badge> <button className="link" onClick={() => onDetail(c)}>Full calculation</button></h4>
      <Legs legs={c.legs} />
      <PayoffChart payoff={c.payoff} />
    </div>
  );
}

function Legs({ legs }: { legs: any[] }) {
  return (
    <Table dense cols={[
      { k: "side", label: "Side", r: (l) => <Badge kind={l.side === "BUY" ? "ok" : "bad"}>{l.side}</Badge> },
      { k: "c", label: "Contract", r: (l) => `${l.strike} ${l.kind} · ${l.expiry}` },
      { k: "lot_size", label: "Lot", num: true },
      { k: "ref_bid", label: "Bid", num: true, r: (l) => fmt(l.ref_bid) }, { k: "ref_ask", label: "Ask", num: true, r: (l) => fmt(l.ref_ask) },
      { k: "px", label: "Entry at", num: true, r: (l) => <b>{fmt(l.side === "BUY" ? l.ref_ask : l.ref_bid)}</b> },
      { k: "delta", label: "Δ", num: true, r: (l) => fmt(l.delta, 2) }, { k: "iv", label: "IV %", num: true, r: (l) => fmt(l.iv, 1) },
    ]} rows={legs ?? []} />
  );
}

function ScoreBar({ c }: { c: any }) {
  if (c.score == null) return <span className="muted">—</span>;
  return (
    <span className="scorebar" title={SUBS.map((k) => `${k}: ${fmt(c.sub_scores?.[k], 2)}`).join("\n")}>
      <span className="stack">{SUBS.map((k, i) => <i key={k} className={`s${i % 5}`} style={{ width: `${(c.sub_scores?.[k] ?? 0) * WEIGHTS[k]}%` }} />)}</span>
      <b>{fmt(c.score, 1)}</b>
    </span>
  );
}

function CandidateDetail({ c, onClose }: { c: any; onClose: () => void }) {
  const e = c.economics ?? {};
  const g = c.calc?.geometry ?? {};
  const terms = c.calc?.score_terms ?? SUBS.map((k) => ({ k, weight: WEIGHTS[k], value: c.sub_scores?.[k], points: c.sub_scores?.[k] == null ? null : c.sub_scores[k] * WEIGHTS[k] }));
  const rules = c.calc?.sub_score_rules ?? {};
  return (
    <Card title={`${c.strategy_id} ${c.strategy_name} · ${c.engine_id}`} right={<button className="ghost" onClick={onClose}>Close</button>} className="span2">
      <div className="grid three">
        <div>
          <h4>Gates</h4>
          <Table dense cols={[{ k: "g", label: "Gate" }, { k: "pass", label: "Result", r: (r) => <Badge kind={r.pass ? "ok" : "bad"}>{r.pass ? "PASS" : r.code}</Badge> }]}
            rows={Object.entries(c.gates).map(([g, v]: any) => ({ g, ...v }))} />
        </div>
        <div>
          <h4>Sub-scores (0–1)</h4>
          <Table dense cols={[{ k: "k", label: "Dimension", r: (r) => r.k.replace(/_/g, " ") }, { k: "w", label: "Weight", num: true }, { k: "v", label: "Value", num: true, r: (r) => <>{fmt(r.v, 2)} <Meter value={r.v} /></> }]}
            rows={SUBS.map((k) => ({ k, w: WEIGHTS[k], v: c.sub_scores?.[k] }))} />
        </div>
        <div>
          <h4>Economics (ask in, bid out, per {e.sizing_basis_lots ?? 1} lot)</h4>
          <div className="kv small">
            <div><span>Entry reference</span><b>{fmt(e.entry_ref)}</b></div>
            <div><span>Target / stop premium</span><b>{fmt(e.target_premium)} / {fmt(e.initial_stop_premium)}</b></div>
            <div><span>Expected net reward</span><b className="pos">{inr(e.expected_net_reward)}</b></div>
            <div><span>Expected net loss</span><b className="neg">{inr(e.expected_net_loss)}</b></div>
            <div><span>Net R:R</span><b>{fmt(e.net_rr, 2)}</b></div>
            <div><span>Costs (placeholder rates)</span><b>{inr(e.costs?.total)}</b></div>
            <div><span>Underlying target / stop move</span><b>{fmt(e.underlying_target_move, 0)} / {fmt(e.underlying_stop_move, 0)} pts</b></div>
            <div><span>Invalidation level</span><b>{fmt(e.invalidation_level)}</b></div>
          </div>
        </div>
      </div>
      {c.legs?.length > 0 && <div className="grid two tight">
        <div><h4>Legs</h4><Legs legs={c.legs} /><h4>Payoff</h4><PayoffChart payoff={c.payoff} /></div>
        <div>
          <h4>Score = Σ weight × sub-score = <b>{fmt(c.score, 1)}</b> / 100</h4>
          <Bars max={15} valueFmt={(v) => fmt(v, 1) + " pts"} items={terms.map((t: any) => ({ label: `${t.k.replace(/_/g, " ")} (${t.weight} × ${fmt(t.value, 2)})`, value: t.points, hint: rules[t.k] }))} />
          <h4>Trade geometry</h4>
          <div className="calc-lines small">
            <div>Spot <b>{fmt(g.spot, 1)}</b> · ATR 14 <b>{fmt(g.atr, 1)}</b> · expected hold <b>{fmt(g.hold_min, 0)} min</b></div>
            <div>ORACLE expected move <b>{fmt(g.forecast_expected_move, 1)}</b> · remaining opportunity <b>{fmt(g.remaining_points, 1)}</b> pts</div>
            <div>Target move = {g.target_rule} = <b>{fmt(g.target_move, 1)} pts</b></div>
            <div>Stop move = {g.stop_rule} = <b>{fmt(g.stop_move, 1)} pts</b></div>
            <div>Invalidation level = spot ∓ stop move = <b>{fmt(g.invalidation, 1)}</b></div>
          </div>
          <h4>Economics, step by step</h4>
          <div className="calc-lines small">
            <div>Quantity = {e.sizing_basis_lots ?? 1} lot × lot size = <b>{e.qty}</b></div>
            <div>Entry = ask + slippage = <b>{fmt(e.entry_ref)}</b>{e.net_debit != null && <> (net debit of the spread)</>}</div>
            <div>Target premium (projected bid after the target move and decay, Δ·dS + ½Γ·dS² + θ·t − half spread) = <b>{fmt(e.target_premium)}</b></div>
            <div>Stop premium (same, after the stop move) = <b>{fmt(e.initial_stop_premium)}</b></div>
            <div>Gross reward = (target − entry) × qty = <b>{inr(e.expected_gross_reward)}</b></div>
            <div>Costs (round trip, placeholder rates) = <b>{inr(e.costs?.total)}</b>{e.cost_share != null && <> = {fmt(e.cost_share * 100, 1)}% of gross reward</>}</div>
            <div>Net reward = gross − costs = <b className="pos">{inr(e.expected_net_reward)}</b>; net loss = (entry − stop) × qty + costs = <b className="neg">{inr(e.expected_net_loss)}</b></div>
            <div>Net R:R = net reward ÷ net loss = <b>{fmt(e.net_rr, 2)}</b> (gate G09 needs the configured minimum)</div>
          </div>
          {e.costs && <><h4>Cost breakdown</h4><Bars valueFmt={(v) => inr(v)} items={["brokerage", "stt", "exchange", "sebi", "stamp", "gst"].map((k) => ({ label: k.toUpperCase(), value: e.costs[k] }))} note={`Cost table ${e.costs.version} (PLACEHOLDER rates)`} /></>}
        </div>
      </div>}
      <h4>Contract comparison</h4>
      <Table dense cols={[
        { k: "label", label: "" }, { k: "strike", label: "Strike", num: true },
        { k: "bid", label: "Bid", num: true, r: (r) => fmt(r.bid) }, { k: "ask", label: "Ask", num: true, r: (r) => fmt(r.ask) },
        { k: "spread_pct", label: "Spread %", num: true, r: (r) => fmt(r.spread_pct, 2) },
        { k: "delta", label: "Δ", num: true, r: (r) => fmt(r.delta, 2) }, { k: "iv", label: "IV", num: true, r: (r) => fmt(r.iv, 1) },
        { k: "contract_score", label: "Score", num: true, r: (r) => fmt(r.contract_score, 2) },
        { k: "src", label: "Source", r: (r) => <Prov p={r.provenance} /> },
        { k: "f", label: "Filters failed", r: (r) => <Codes codes={r.filters_failed} /> },
      ]} rows={c.contract_comparison} />
    </Card>
  );
}

/* ---------------- 4 execution ---------------- */
function ExecutionWs() {
  const { data, error } = usePoll<any>("/api/execution", 1500);
  if (!data) return <Empty>{error ?? "Loading…"}</Empty>;
  return (
    <div className="grid two">
      <Card title="Today's P&L (realised + open, marked at the executable bid)" className="span2">
        <PnlChart series={data.pnl_series} />
      </Card>
      <Card title="Positions (valued at executable bid)" className="span2">
        {data.positions.length === 0 ? <Empty>No paper positions yet. NO TRADE is a valid outcome.</Empty> : data.positions.map((p: any) => <PositionRow key={p.position_id} p={p} />)}
      </Card>
      <Card title="Paper orders">
        <Table dense cols={[
          { k: "created", label: "Time", r: (o) => o.created.slice(11, 19) }, { k: "purpose", label: "Purpose" },
          { k: "status", label: "Status", r: (o) => <Badge kind={o.status === "FILLED" ? "ok" : "warn"}>{o.status}</Badge> },
          { k: "legs", label: "Legs", r: (o) => o.legs.map((l: any) => `${l.side} ${l.filled}/${l.qty} ${l.instrument_id.replace("NSE_OPT_", "")}`).join(" · ") },
          { k: "reason", label: "Reason" },
        ]} rows={data.orders} />
      </Card>
      <Card title="Fills (PAPER_FILL)">
        <Table dense cols={[
          { k: "t", label: "Time", r: (f) => istTime(f.fill_ms) }, { k: "purpose", label: "Purpose" }, { k: "side", label: "Side" },
          { k: "qty", label: "Qty", num: true }, { k: "price", label: "Price", num: true, r: (f) => fmt(f.price) },
          { k: "q", label: "Quote bid/ask", r: (f) => f.quote ? `${fmt(f.quote.bid)} / ${fmt(f.quote.ask)}` : "—" },
          { k: "label", label: "Label", r: (f) => <Badge kind={f.label === "PAPER_FILL" ? "info" : "warn"}>{f.label}</Badge> },
        ]} rows={data.fills} />
      </Card>
      <Card title="Ratchet events">
        <Table dense cols={[
          { k: "t", label: "Time", r: (e) => istTime(e.ts_ms) }, { k: "from_state", label: "From" }, { k: "to_state", label: "To" },
          { k: "previous_stop", label: "Prev stop", num: true }, { k: "new_stop", label: "New stop", num: true }, { k: "reason", label: "Reason" },
        ]} rows={data.ratchet_events} />
      </Card>
      <Card title="Entry, risk and supervisor decisions">
        <Table dense cols={[
          { k: "t", label: "Time", r: (d) => istTime(d.ts_ms) }, { k: "type", label: "Type" },
          { k: "outcome", label: "Outcome", r: (d) => <Badge kind={["ENTRY_VALID", "APPROVED", "REDUCED", "AUTHORISED_FOR_PAPER"].includes(d.outcome) ? "ok" : "bad"}>{d.outcome}</Badge> },
          { k: "lots", label: "Lots", num: true }, { k: "codes", label: "Reason codes", r: (d) => <Codes codes={d.reason_codes} /> },
        ]} rows={data.decisions} />
      </Card>
    </div>
  );
}

function PositionRow({ p }: { p: any }) {
  const lo = Math.min(p.initial_stop, p.stop), hi = Math.max(p.target, p.peak_value, p.last_value ?? 0);
  const x = (v: number) => `${((v - lo) / (hi - lo || 1)) * 100}%`;
  return (
    <div className="position">
      <div className="ph">
        <b>{p.underlying} {p.strategy_id}</b> <Badge kind={p.status === "OPEN" ? "ok" : p.status === "EXITING" ? "warn" : "muted"}>{p.status}</Badge>
        <Badge kind="info">{p.ratchet}</Badge> {p.exit_reason && <code>{p.exit_reason}</code>} {p.exit_label && <Badge kind="warn">{p.exit_label}</Badge>}
        <span className="muted small"> opened {istTime(p.opened_ms)} · valuation {p.valuation_state}</span>
      </div>
      <div className="ladder" aria-label="stop and ratchet ladder">
        <i className="mk stop0" style={{ left: x(p.initial_stop) }} title={`initial stop ${p.initial_stop}`} />
        <i className="mk stop" style={{ left: x(p.stop) }} title={`stop ${p.stop}`} />
        <i className="mk entry" style={{ left: x(p.entry_value) }} title={`entry ${p.entry_value}`} />
        {p.last_value != null && <i className="mk now" style={{ left: x(p.last_value) }} title={`now ${p.last_value}`} />}
        <i className="mk tgt" style={{ left: x(p.target) }} title={`target ${p.target}`} />
      </div>
      <div className="grid two tight">
        <div>
          <h4>Position value vs stop and target</h4>
          <LineChart height={200} xFmt={timeFmtS} yFmt={(v) => fmt(v, 1)} refs={[{ y: p.entry_value, label: "entry", color: "var(--ink)" }]}
            series={[
              { name: "Value (bid)", color: "var(--c1)", points: (p.marks ?? []).map((m: any) => ({ x: m.t, y: m.value })) },
              { name: "Stop (ratchet)", color: "var(--neg)", step: true, points: (p.marks ?? []).map((m: any) => ({ x: m.t, y: m.stop })) },
              { name: "Target", color: "var(--pos)", dash: true, points: (p.marks ?? []).map((m: any) => ({ x: m.t, y: m.target })) },
            ]} />
          <h4>Position P&L</h4>
          <LineChart height={150} xFmt={timeFmtS} zero yFmt={(v) => inr(v)} series={[{ name: "Open P&L", color: "var(--c1)", fillZero: true, points: (p.marks ?? []).map((m: any) => ({ x: m.t, y: m.pnl })) }]} />
        </div>
        <div>
          <h4>Legs</h4>
          <Legs legs={p.leg_detail ?? []} />
          <h4>Payoff (from entry) with spot now</h4>
          <PayoffChart payoff={p.payoff} spotNow={p.spot} height={200} />
        </div>
      </div>
      <div className="small">Entry {fmt(p.entry_value)} · now {fmt(p.last_value)} · stop {fmt(p.stop)} (initial {fmt(p.initial_stop)}) · target {fmt(p.target)} · R {fmt(p.R)} · MFE {fmt(p.mfe)} · MAE {fmt(p.mae)} · open qty {Object.values(p.open_qty ?? {}).join("/")}</div>
    </div>
  );
}

function PnlChart({ series }: { series: any[] }) {
  if (!series?.length) return <Empty>No P&L yet.</Empty>;
  return (
    <LineChart height={200} xFmt={timeFmt} zero yFmt={(v) => inr(v)}
      series={[
        { name: "Total", color: "var(--c1)", fillZero: true, points: series.map((x) => ({ x: x.t, y: x.total })) },
        { name: "Realised", color: "var(--c3)", step: true, points: series.map((x) => ({ x: x.t, y: x.realised })) },
        { name: "Open", color: "var(--c4)", dash: true, points: series.map((x) => ({ x: x.t, y: x.unrealised })) },
      ]} />
  );
}

/* ---------------- 5 reconciliation and analytics ---------------- */
function AnalyticsWs() {
  const { data, error } = usePoll<any>("/api/analytics", 3000);
  if (!data) return <Empty>{error ?? "Loading…"}</Empty>;
  const a = data.analytics;
  const p = a.portfolio;
  const reasons = Object.entries(a.no_trade.by_reason) as [string, number][];
  const maxR = Math.max(1, ...reasons.map((r) => r[1]));
  const closed = (data.trades as any[]).filter((t) => t.status === "CLOSED" && t.net_pnl != null).sort((a, b) => a.closed_ms - b.closed_ms);
  let cum = 0, peak = 0;
  const eq = closed.map((t, i) => { cum += t.net_pnl; peak = Math.max(peak, cum); return { x: i + 1, y: cum, dd: cum - peak }; });
  const group = (key: (t: any) => string) => Object.entries(closed.reduce((m: any, t) => { const k = key(t); m[k] = (m[k] ?? 0) + t.net_pnl; return m; }, {})).map(([label, value]) => ({ label, value: value as number }));
  const costTot = closed.reduce((m: any, t) => { for (const k of ["brokerage", "stt", "exchange", "sebi", "stamp", "gst"]) m[k] = (m[k] ?? 0) + (t.costs?.[k] ?? 0); return m; }, {});
  return (
    <div className="grid two">
      <Card title="Equity curve (cumulative net P&L by closed trade)">
        <LineChart height={200} zero xFmt={(v) => Number.isInteger(v) ? `#${v}` : ""} yFmt={(v) => inr(v)} series={[
          { name: "Cumulative net P&L", color: "var(--c1)", fillZero: true, points: [{ x: 0, y: 0 }, ...eq.map((e) => ({ x: e.x, y: e.y }))] },
          { name: "Drawdown", color: "var(--neg)", dash: true, points: [{ x: 0, y: 0 }, ...eq.map((e) => ({ x: e.x, y: e.dd }))] },
        ]} />
      </Card>
      <Card title="Net P&L per trade">
        <Columns valueFmt={(v) => inr(v)} items={closed.map((t, i) => ({ label: `#${i + 1}`, a: t.net_pnl }))} />
      </Card>
      <Card title="Today's P&L curve" className="span2"><PnlChart series={data.pnl_series} /></Card>
      <Card title="Net P&L by strategy"><Bars valueFmt={(v) => inr(v)} items={group((t) => `${t.strategy_id} · ${t.engine_id ?? ""}`)} /></Card>
      <Card title="Net P&L by exit reason"><Bars valueFmt={(v) => inr(v)} items={group((t) => t.exit_reason ?? "—")} /></Card>
      <Card title="Gross → costs → net" className="span2">
        <div className="grid two tight">
          <Bars valueFmt={(v) => inr(v)} items={[
            { label: "Gross P&L", value: closed.reduce((a, t) => a + (t.gross_pnl ?? 0), 0) },
            { label: "Costs", value: -closed.reduce((a, t) => a + (t.costs?.total ?? 0), 0) },
            { label: "Net P&L", value: closed.reduce((a, t) => a + t.net_pnl, 0) },
          ]} />
          <Bars valueFmt={(v) => inr(v)} items={Object.entries(costTot).map(([k, v]) => ({ label: k.toUpperCase(), value: v as number }))} note="Cost components across closed trades (PLACEHOLDER rates)." />
        </div>
      </Card>
      <Card title="Portfolio (reconciled paper trades)" right={<Badge kind={p.sample === "OK" ? "ok" : "muted"}>{p.sample}</Badge>}>
        <div className="tiles">
          <div><span>Closed trades</span><b>{p.closed_trades}</b></div>
          <div><span>Net P&L</span><b className={p.net_pnl < 0 ? "neg" : "pos"}>{inr(p.net_pnl)}</b></div>
          <div><span>Win rate</span><b>{p.win_rate == null ? "—" : `${fmt(p.win_rate * 100, 0)}%`}</b></div>
          <div><span>Profit factor</span><b>{fmt(p.profit_factor)}</b></div>
          <div><span>Expectancy</span><b>{inr(p.expectancy)}</b></div>
          <div><span>Max drawdown</span><b className="neg">{inr(p.max_drawdown)}</b></div>
        </div>
        <p className="small muted">{a.note}</p>
      </Card>
      <Card title={`NO TRADE analytics · ${a.no_trade.count} decisions`}>
        {reasons.length === 0 ? <Empty>None yet.</Empty> : (
          <div className="bars">{reasons.slice(0, 12).map(([k, v]) => (
            <div key={k}><code>{k}</code><span className="bar"><i style={{ width: `${(v / maxR) * 100}%` }} /></span><b>{v}</b></div>
          ))}</div>
        )}
      </Card>
      <Card title="Trade ledger" className="span2">
        <Table dense cols={[
          { k: "t", label: "Closed", r: (t) => istTime(t.closed_ms) }, { k: "underlying", label: "Und." }, { k: "strategy_id", label: "Strategy" },
          { k: "engine_id", label: "Engine" }, { k: "status", label: "Status", r: (t) => <Badge kind={t.status === "CLOSED" ? "ok" : "warn"}>{t.status}</Badge> },
          { k: "quantity", label: "Qty", num: true }, { k: "gross_pnl", label: "Gross", num: true, r: (t) => inr(t.gross_pnl) },
          { k: "costs", label: "Costs", num: true, r: (t) => inr(t.costs?.total) },
          { k: "net_pnl", label: "Net", num: true, r: (t) => <b className={t.net_pnl < 0 ? "neg" : "pos"}>{inr(t.net_pnl)}</b> },
          { k: "exit_reason", label: "Exit" }, { k: "held_min", label: "Held (min)", num: true },
          { k: "prov", label: "Data", r: (t) => <Prov p={t.provenance} /> },
          { k: "rec", label: "Reconciliation", r: (t) => t.reconciliation?.invariant_ok ? <Badge kind="ok">invariant OK</Badge> : "—" },
        ]} rows={data.trades} />
      </Card>
      <Card title="Strategy × regime (cells under 30 trades are INSUFFICIENT_SAMPLE)" className="span2">
        <Table dense cols={[{ k: "k", label: "Strategy | regime" }, { k: "n", label: "Trades", num: true }, { k: "expectancy", label: "Expectancy", num: true, r: (r) => inr(r.expectancy) }, { k: "sample", label: "Sample", r: (r) => <Badge kind={r.sample === "OK" ? "ok" : "muted"}>{r.sample}</Badge> }]}
          rows={Object.entries(a.strategy_regime_matrix).map(([k, v]: any) => ({ k, ...v }))} />
      </Card>
    </div>
  );
}

/* ---------------- 6 learning and governance ---------------- */
function LearningWs() {
  const { data, error } = usePoll<any>("/api/learning", 5000);
  if (!data) return <Empty>{error ?? "Loading…"}</Empty>;
  return (
    <div className="grid two">
      <Card title="Learning eligibility (spec 8.1)">
        <Table dense cols={[{ k: "trade_id", label: "Trade", r: (r) => r.trade_id.slice(0, 8) }, { k: "class", label: "Class", r: (r) => <Badge kind={r.eligible ? "ok" : "muted"}>{r.class}</Badge> }, { k: "reasons", label: "Reasons", r: (r) => <Codes codes={r.reasons} /> }]} rows={data.eligibility} />
        <p className="small muted">Synthetic, estimated-exit and unreconciled outcomes never reach verified learning.</p>
      </Card>
      <Card title="Models">
        <Table dense cols={[{ k: "model", label: "Model" }, { k: "version", label: "Version" }, { k: "stage", label: "Stage" }]} rows={data.models} />
        <p className="small">Decision fingerprint <code>{data.decision_fingerprint}</code> (identical across replays of the same session).</p>
      </Card>
      <Card title="Promotion pipeline (human approval required)">
        <ol className="steps">{data.promotion_steps.map((s: string) => <li key={s}>{s.replace(/_/g, " ")}</li>)}</ol>
      </Card>
      <Card title="Never changed by the system itself">
        <Codes codes={data.never_self_changed} />
        <h4>Alerts</h4>
        <Table dense cols={[{ k: "t", label: "Time", r: (a) => istTime(a.ts_ms) }, { k: "severity", label: "Sev" }, { k: "code", label: "Code" }]} rows={data.alerts} />
      </Card>
    </div>
  );
}
