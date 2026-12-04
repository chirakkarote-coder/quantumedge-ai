/* Research Lab and related pages: backtests, signal validation, mistakes, trade research,
 * strategy builder, event risk, user alert rules and operational logs. Paper and display only. */
import React, { useEffect, useMemo, useState } from "react";
import { fmt, get, inr, istTime, post, usePoll } from "./api";
import { LineChart, timeFmtS } from "./charts";
import { Badge, Card, Empty, Tile, reasonText } from "./ui";
import { SortTable } from "./board";

const pct = (v?: number | null) => (v == null ? "—" : `${fmt(v * 100, 1)}%`);
const Sample = ({ s }: { s?: string }) => (s ? <Badge kind={s === "OK" ? "ok" : "warn"}>{s === "OK" ? "SAMPLE OK" : "INSUFFICIENT SAMPLE"}</Badge> : null);
const PaperBadge = () => <Badge kind="info" title="Research results never change configuration or the running session">PAPER · RESEARCH ONLY</Badge>;

function Stats({ a }: { a: any }) {
  if (!a) return <Empty>No closed trades.</Empty>;
  return (
    <div className="tiles four">
      <Tile label="Closed trades" value={a.closed_trades} sub={<Sample s={a.sample} />} />
      <Tile label="Net P&L" value={inr(a.net_pnl)} cls={(a.net_pnl ?? 0) < 0 ? "neg" : "pos"} />
      <Tile label="Win rate" value={pct(a.win_rate)} sub={`PF ${fmt(a.profit_factor, 2)}`} />
      <Tile label="Expectancy / trade" value={inr(a.expectancy)} sub={a.expectancy_ci95 ? `95% CI ${inr(a.expectancy_ci95[0])} to ${inr(a.expectancy_ci95[1])}` : "—"} />
      <Tile label="Max drawdown" value={inr(a.max_drawdown)} cls="neg" />
      <Tile label="Avg winner" value={inr(a.avg_winner)} />
      <Tile label="Avg loser" value={inr(a.avg_loser)} />
    </div>
  );
}

export function SignalTable({ s }: { s: any }) {
  if (!s) return <Empty>No regime evaluations with a forward window yet.</Empty>;
  const rows = Object.entries(s.by_regime ?? {}).map(([k, v]: any) => ({ name: k, ...v }));
  return (
    <>
      <p className="small">Overall: <b>{pct(s.overall?.hit_rate)}</b> of {s.overall?.n ?? 0} directional evaluations matched the next {s.horizon_min} minutes <Sample s={s.overall?.sample} /></p>
      <SortTable rows={rows} cols={[
        { k: "name", label: "Regime" }, { k: "n", label: "Evaluations", num: true },
        { k: "hit_rate", label: "Hit rate", num: true, r: (r) => pct(r.hit_rate) },
        { k: "avg_fwd_bps", label: `Avg move next ${s.horizon_min} min (bps)`, num: true, r: (r) => fmt(r.avg_fwd_bps, 1) },
        { k: "sample", label: "Sample", r: (r) => <Sample s={r.sample} /> },
      ]} />
      <p className="small muted">{s.method}</p>
    </>
  );
}

export function MistakeView({ m }: { m: any }) {
  if (!m) return <Empty>No trades.</Empty>;
  const rows = Object.entries(m.by_exit_reason ?? {}).map(([k, v]: any) => ({ name: k, reason: reasonText(k), ...v }));
  return (
    <>
      <p className="small">{m.losers} losing of {m.closed} closed trades <Sample s={m.sample} /></p>
      {m.patterns?.length ? <ul className="reasons">{m.patterns.map((p: string) => <li key={p}>{p}</li>)}</ul> : <p className="small muted">No recurring loss pattern found.</p>}
      {rows.length > 0 && <SortTable rows={rows} cols={[{ k: "reason", label: "How losers exited" }, { k: "n", label: "Trades", num: true }, { k: "total", label: "Total loss", num: true, r: (r) => inr(r.total) }]} />}
    </>
  );
}


/* ---------- Per-strategy, per-regime study (each strategy tested on its own, whatever the gates) ---------- */
const Verdict = ({ v }: { v?: string }) => !v ? null : <Badge kind={v.startsWith("POSITIVE") ? "ok" : v === "NEGATIVE" ? "bad" : "warn"}>{v.replace("_", " ")}</Badge>;
const statCols = (unit: string) => [
  { k: "n", label: "Trades", num: true }, { k: "days", label: "Days", num: true },
  { k: "win_pct", label: "Win %", num: true, r: (r: any) => fmt(r.win_pct, 1) },
  { k: "mean", label: `Avg ${unit}`, num: true, r: (r: any) => unit === "R" ? fmt(r.mean, 2) : inr(r.mean) },
  { k: "total", label: `Total ${unit}`, num: true, r: (r: any) => unit === "R" ? fmt(r.total, 1) : inr(r.total) },
  { k: "profit_factor", label: "PF", num: true, r: (r: any) => fmt(r.profit_factor, 2) },
  { k: "t_stat", label: "t", num: true, r: (r: any) => fmt(r.t_stat, 2) },
  { k: "verdict", label: "Verdict", r: (r: any) => <Verdict v={r.verdict} /> },
];

function studyComment(st: any): string {
  const rows: string[] = [];
  let best: any = null, worst: any = null;
  for (const s of st.strategies ?? []) for (const u of s.units ?? []) {
    const e = u.eligible;
    if (!e?.n) continue;
    const x = { sid: s.sid, name: s.name, u: u.underlying, ...e };
    if (!best || e.mean > best.mean) best = x;
    if (!worst || e.mean < worst.mean) worst = x;
  }
  if (!best) return "No strategy was opened in its own regimes yet, so there is nothing to compare.";
  rows.push(`In their own regimes, ${best.sid} ${best.name} on ${best.u} did best (avg ${inr(best.mean)} per lot over ${best.n} trades, ${best.verdict.replace("_", " ").toLowerCase()}), and ${worst.sid} on ${worst.u} did worst (avg ${inr(worst.mean)}).`);
  const pos = (st.strategies ?? []).flatMap((s: any) => (s.units ?? []).filter((u: any) => u.eligible?.verdict?.startsWith("POSITIVE")).map((u: any) => `${s.sid} ${u.underlying}`));
  rows.push(pos.length ? `Rows that pass the evidence rule: ${pos.join(", ")}. They still need confirming on recorded quotes.` : "No strategy passes the evidence rule yet (30+ trades, 5+ days, t ≥ 2).");
  if (st.label === "ESTIMATED") rows.push("Bid/ask on history days is modelled, so these rupee figures are estimates.");
  return rows.join(" ");
}

export function StrategyStudyView({ st }: { st: any }) {
  const [open, setOpen] = useState<string | null>(null);
  if (!st) return <Empty>No study yet: run a backtest.</Empty>;
  const lab = st.label === "SYNTHETIC" ? "synthetic" : st.label === "ESTIMATED" ? "warn" : "info";
  const rows = (st.strategies ?? []).flatMap((s: any) => s.testable === false
    ? [{ key: s.sid, sid: s.sid, name: s.name, u: "—", why: s.why, n: null }]
    : (s.units ?? []).map((u: any) => ({ key: `${s.sid}/${u.underlying}`, sid: s.sid, name: s.name, u: u.underlying, twins: s.same_trade_as, focus: s.focus, variant: s.variant,
        e_n: u.eligible.n, e_mean: u.eligible.mean, e_win: u.eligible.win_pct, e_v: u.eligible.verdict,
        o_n: u.other.n, o_mean: u.other.mean, a_mean: u.all.mean, n: u.all.n, unit: u })));
  const cur = rows.find((r: any) => r.key === open);
  return (
    <>
      <p className="small"><Badge kind={lab}>{st.label}</Badge> {st.days?.length ?? 0} day(s). {studyComment(st)}</p>
      <SortTable rows={rows} cols={[
        { k: "sid", label: "Strategy", r: (r: any) => <><button className="link" onClick={() => setOpen(r.key === open ? null : r.key)} title="Show by regime">{r.sid} {r.name}</button>{r.focus ? <> <Badge kind="info">FOCUS</Badge></> : null}{r.variant ? <> <Badge kind="warn" title="Study-only variant; the engine and catalogue are unchanged">RESEARCH VARIANT</Badge></> : null}</> },
        { k: "u", label: "Index" },
        { k: "e_n", label: "Trades*", num: true },
        { k: "e_mean", label: "Avg ₹/lot*", num: true, r: (r: any) => r.why ? <span className="small muted" title={r.why}>{r.sid === "S00" ? "baseline (₹0)" : "not testable"}</span> : inr(r.e_mean) },
        { k: "e_win", label: "Win %", num: true, r: (r: any) => fmt(r.e_win, 1) },
        { k: "e_v", label: "Verdict", r: (r: any) => <Verdict v={r.e_v} /> },
        { k: "o_mean", label: "Other regimes", num: true, r: (r: any) => r.o_n ? `${inr(r.o_mean)} (${r.o_n})` : "—" },
        { k: "twins", label: "Same as", r: (r: any) => r.twins?.join(", ") ?? "" },
      ]} />
      <p className="small muted">* in the strategy's own eligible regimes. "Other regimes" is avg ₹/lot (trades) when opened outside them. Click a strategy for the regime-by-regime table.</p>
      {cur?.unit && <>
        <h4>{cur.sid} {cur.name} · {cur.u} · by regime at entry</h4>
        <SortTable rows={cur.unit.by_regime.map((x: any) => ({ ...x, name: `${x.regime ?? "—"} ${x.name}${x.eligible ? " ✓" : ""}` }))}
          cols={[{ k: "name", label: "Regime (✓ = eligible)" }, ...statCols("₹")]} />
      </>}
      <p className="small muted">{(st.strategies ?? []).filter((s: any) => s.testable === false && s.sid !== "S00").map((s: any) => s.sid).join(", ")} are PHASE2 structures with no engine rules yet, so they cannot be back-tested. S00 (no trade) is the ₹0 baseline every row is compared with.</p>
      <p className="small muted">{st.method} {st.verdict_rule}{st.skipped && Object.keys(st.skipped).length ? ` Skipped entries: ${Object.entries(st.skipped).map(([k, v]) => `${k} ${v}`).join(", ")}.` : ""}</p>
      <h4>Scalping setups SC01–SC10 by regime</h4>
      <SortTable rows={(st.scalping ?? []).map((x: any) => ({ key: x.sid, label: `${x.sid} ${x.name}`, ...x.all, by: x.by_regime, focus: x.focus, byU: x.by_underlying }))}
        cols={[{ k: "label", label: "Setup", r: (r: any) => <>{r.label}{r.focus ? <> <Badge kind="info">FOCUS</Badge></> : null}</> }, ...statCols("R"),
          { k: "byU", label: "By index", r: (r: any) => Object.entries(r.byU ?? {}).map(([u, v]: any) => `${u} ${fmt(v.mean, 2)}R (${v.n})`).join(" · ") || "—" },
          { k: "by", label: "Best regime (n ≥ 5)", r: (r: any) => { const b = (r.by ?? []).filter((x: any) => x.n >= 5).sort((a: any, c: any) => c.mean - a.mean)[0]; return b ? `${b.regime} ${b.name}: ${fmt(b.mean, 2)}R (${b.n})` : "—"; } }]} />
      <p className="small muted">{st.scalping_method}</p>
    </>
  );
}

/* ---------- Backtesting ---------- */
export function BacktestPage() {
  const { data: ss } = usePoll<any>("/api/sessions", 30000);
  const { data: list } = usePoll<any>("/api/backtest", 3000);
  const [pick, setPick] = useState<string[]>([]);
  const [script, setScript] = useState("");
  const [seed, setSeed] = useState(7);
  const [sel, setSel] = useState<string | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const jid = sel ?? list?.jobs?.[0]?.id ?? null;
  const { data: job } = usePoll<any>(jid ? `/api/backtest/${jid}` : "/api/backtest", 3000);
  const sessions: any[] = (ss?.sessions ?? []).filter((x: any) => !x.recording && !String(x.source ?? "").startsWith("DHANHQ_HISTORY_"));
  const run = async (sims: any[]) => {
    try { const j = await post("/api/backtest", { sessions: pick, sims }); setSel(j.id); setMsg(null); } catch (e: any) { setMsg(String(e.message || e)); }
  };
  return (
    <div className="stack">
      <Card title="Backtest on recorded sessions" className="span2" right={<PaperBadge />}>
        <p className="small">Replays each session through the full paper pipeline (same gates, fills, costs and exits) in a separate engine. The running session is not touched.</p>
        {sessions.length ? <div className="picker">{sessions.map((x) => (
          <button key={x.name} className={pick.includes(x.name) ? "on" : ""} aria-pressed={pick.includes(x.name)} onClick={() => setPick(pick.includes(x.name) ? pick.filter((p) => p !== x.name) : [...pick, x.name])}>
            {pick.includes(x.name) ? "✓ " : ""}{x.name}{x.simulated ? " (sim)" : x.source === "DHANHQ_HISTORY" ? " (history)" : ""}</button>))}</div>
          : <p className="small muted">No finished days yet in {ss?.data_dir ?? "the data folder"}. Days record themselves in market hours; past days can be built from DhanHQ history in Administration › Data Library.</p>}
        <div className="picker">
          <button className="chip" onClick={() => setPick(sessions.filter((x) => x.source === "DHANHQ_HISTORY").map((x) => x.name))}>Pick all history days</button>
          <button className="chip" onClick={() => setPick(sessions.map((x) => x.name))}>Pick all</button>
          <button className="chip" disabled={!pick.length} onClick={() => run([])}>Run on {pick.length} session(s)</button>
          <label>or a simulated day <select value={script} onChange={(e) => setScript(e.target.value)}><option value="">script…</option>{(list?.scripts ?? []).map((s: string) => <option key={s}>{s}</option>)}</select></label>
          <label>seed <input type="number" value={seed} onChange={(e) => setSeed(Number(e.target.value))} style={{ width: 70 }} /></label>
          <button className="chip" disabled={!script} onClick={() => run([{ script, seed }])}>Run simulated (tests the machinery only)</button>
        </div>
        {msg && <p className="small neg">{msg}</p>}
        {list?.jobs?.length > 0 && <div className="picker">{list.jobs.map((j: any) => <button key={j.id} className={j.id === jid ? "on" : ""} onClick={() => setSel(j.id)}>{istTime(j.started * 1000)} · {j.state} {j.done}/{j.total}</button>)}</div>}
      </Card>
      {job?.id && <>
        <Card title={`Backtest ${job.id} · ${job.state}`} className="span2" right={job.state === "RUNNING" ? <button className="link" onClick={() => post(`/api/backtest/${job.id}/stop`, {})}>Stop</button> : <PaperBadge />}>
          {job.error && <p className="neg small">{job.error}</p>}
          {job.state === "RUNNING" && <p className="small">Running {job.done + 1} of {job.total}…</p>}
          {job.summary ? <Stats a={job.summary.analytics.portfolio} /> : <Empty>No finished runs yet.</Empty>}
          <p className="small"><Badge kind={job.summary?.synthetic_runs ? "synthetic" : "info"}>{job.summary?.synthetic_runs ? "INCLUDES SYNTHETIC DAYS" : "RECORDED DATA"}</Badge> {job.note}</p>
          {job.runs?.length > 0 && <SortTable rows={job.runs.map((r: any) => ({ name: r.label, ...r.analytics.portfolio, events: r.events }))} cols={[
            { k: "name", label: "Run" }, { k: "events", label: "Events", num: true, r: (r) => fmt(r.events, 0) },
            { k: "closed_trades", label: "Trades", num: true }, { k: "net_pnl", label: "Net P&L", num: true, r: (r) => inr(r.net_pnl) },
            { k: "win_rate", label: "Win rate", num: true, r: (r) => pct(r.win_rate) }, { k: "max_drawdown", label: "Max DD", num: true, r: (r) => inr(r.max_drawdown) },
          ]} />}
        </Card>
        {job.summary && <Card title="Each strategy on its own, by regime (S00–S15, SC01–SC10)" className="span2" right={<PaperBadge />}>
          <StrategyStudyView st={job.summary.strategy_study} />
        </Card>}
        {job.summary && <div className="grid two">
          <Card title="Signal validation (this backtest)"><SignalTable s={job.summary.signals} /></Card>
          <Card title="Mistake analytics (this backtest)"><MistakeView m={job.summary.mistakes} /></Card>
          <Card title="Why no trade (this backtest)" className="span2">
            <SortTable rows={Object.entries(job.summary.analytics.no_trade?.by_reason ?? {}).slice(0, 15).map(([k, v]) => ({ name: k, reason: reasonText(k), n: v }))} cols={[{ k: "reason", label: "Reason" }, { k: "name", label: "Code" }, { k: "n", label: "Times", num: true }]} />
          </Card>
        </div>}
      </>}
    </div>
  );
}

/* ---------- Signal validation and mistakes for the running session ---------- */
export function SignalValidationPage() {
  const { data } = usePoll<any>("/api/research/current", 15000);
  return (
    <div className="grid two">
      <Card title="Signal validation · this session" className="span2" right={<PaperBadge />}>{!data ? <Empty>No session running.</Empty> : <SignalTable s={data.signals} />}</Card>
      <p className="small muted span2">Run Strategy Center › Backtesting over several recorded days for a sample large enough to judge. ORACLE accuracy is in AI Analysis › Forecast Center.</p>
    </div>
  );
}

export function MistakePage() {
  const { data } = usePoll<any>("/api/research/current", 15000);
  return (
    <div className="grid two">
      <Card title="Mistake analytics · this session" className="span2" right={<PaperBadge />}>{!data ? <Empty>No session running.</Empty> : <MistakeView m={data.mistakes} />}</Card>
      <p className="small muted span2">For more trades, run a backtest over recorded sessions; its mistake analysis appears with the results.</p>
    </div>
  );
}

/* ---------- Trade research ---------- */
export function TradeResearch() {
  const { data } = usePoll<any>("/api/research/trades", 10000);
  const [f, setF] = useState({ source: "All", u: "All", s: "All", o: "All" });
  const all: any[] = data?.trades ?? [];
  const opts = (k: string) => ["All", ...Array.from(new Set(all.map((t) => t[k]).filter(Boolean)))];
  const rows = all.filter((t) => (f.source === "All" || t.source === f.source) && (f.u === "All" || t.underlying === f.u) && (f.s === "All" || t.strategy_id === f.s)
    && (f.o === "All" || (f.o === "Winners" ? (t.net_pnl ?? 0) > 0 : f.o === "Losers" ? (t.net_pnl ?? 0) <= 0 && t.status === "CLOSED" : t.status !== "CLOSED")));
  const sel = (k: keyof typeof f, label: string, xs: string[]) => <label>{label} <select value={f[k]} onChange={(e) => setF({ ...f, [k]: e.target.value })}>{xs.map((x) => <option key={x}>{x}</option>)}</select></label>;
  const net = rows.reduce((a, t) => a + (t.net_pnl ?? 0), 0);
  return (
    <Card title="Trade research" className="span2" right={<PaperBadge />}>
      <div className="picker">{sel("source", "Source", opts("source"))}{sel("u", "Index", opts("underlying"))}{sel("s", "Strategy", opts("strategy_id"))}{sel("o", "Outcome", ["All", "Winners", "Losers", "Open or unfilled"])}</div>
      <p className="small">{rows.length} trades · net {inr(net)}</p>
      <SortTable rows={rows.map((t) => ({ ...t, name: t.trade_id }))} cols={[
        { k: "source", label: "Source" }, { k: "underlying", label: "Index" }, { k: "strategy_id", label: "Strategy" },
        { k: "regime_code", label: "Regime", r: (t) => (t.regime_code ? `REG${String(t.regime_code).padStart(2, "0")}` : "—") },
        { k: "status", label: "Status" }, { k: "net_pnl", label: "Net P&L", num: true, r: (t) => inr(t.net_pnl) },
        { k: "held_min", label: "Held (min)", num: true, r: (t) => fmt(t.held_min, 1) },
        { k: "exit_reason", label: "Exit", r: (t) => (t.exit_reason ? reasonText(t.exit_reason) : "—") },
        { k: "mfe", label: "MFE", num: true, r: (t) => fmt(t.mfe, 0) }, { k: "mae", label: "MAE", num: true, r: (t) => fmt(t.mae, 0) },
      ]} />
    </Card>
  );
}

/* ---------- Strategy builder ---------- */
type Leg = { side: string; kind: string; strike: number; entry: number; iv: number | string };
export function StrategyBuilder({ focus }: { focus: string }) {
  const [u, setU] = useState(focus);
  const { data: opt } = usePoll<any>(`/api/options/${u}`, 15000);
  const ch = opt?.chains?.[0];
  const [lots, setLots] = useState(1);
  const [legs, setLegs] = useState<Leg[]>([]);
  const [pf, setPf] = useState<any>(null);
  const [err, setErr] = useState<string | null>(null);
  const [lot, setLot] = useState(75);
  const row = (k: number) => (ch?.rows ?? []).find((r: any) => r.strike === k);
  const quote = (l: Leg) => {
    const r = row(l.strike); const p = l.kind.toLowerCase();
    if (!r) return {};
    const mid = r[`${p}_bid`] && r[`${p}_ask`] ? Math.round(((r[`${p}_bid`] + r[`${p}_ask`]) / 2) * 20) / 20 : r[`${p}_ltp`];
    return { entry: mid, iv: r[`${p}_iv`] != null ? Math.round(r[`${p}_iv`] * 10) / 10 : undefined };
  };
  useEffect(() => {
    if (ch && !legs.length) setLegs([{ side: "BUY", kind: "CE", strike: ch.atm, entry: 0, iv: "" }].map((l) => ({ ...l, ...clean(quote(l)) })));
  }, [ch?.atm]);  // eslint-disable-line react-hooks/exhaustive-deps
  const clean = (q: any) => ({ entry: q.entry ?? 0, iv: q.iv ?? "" });
  useEffect(() => {
    if (!ch || !legs.length) { setPf(null); return; }
    post("/api/research/payoff", { spot: ch.spot, qty: lots * lot, legs: legs.map((l) => ({ ...l, expiry: ch.expiry })) })
      .then((r) => { setPf(r); setErr(null); }).catch((e) => setErr(String(e.message || e)));
  }, [JSON.stringify(legs), lots, ch?.expiry, ch?.spot]);  // eslint-disable-line react-hooks/exhaustive-deps
  const set = (i: number, patch: Partial<Leg>) => setLegs(legs.map((l, j) => {
    if (j !== i) return l;
    const n = { ...l, ...patch };
    return ("strike" in patch || "kind" in patch) ? { ...n, ...clean(quote(n)) } : n;
  }));
  const strikes: number[] = (ch?.rows ?? []).map((r: any) => r.strike);
  return (
    <div className="stack">
      <Card title="Strategy builder" className="span2" right={<span className="chips"><PaperBadge /><Badge kind="warn">NOT AN ORDER</Badge></span>}>
        <div className="picker">
          {["NIFTY", "BANKNIFTY"].map((x) => <button key={x} className={x === u ? "on" : ""} onClick={() => { setU(x); setLegs([]); }}>{x}</button>)}
          {ch && <span className="small muted">expiry {ch.expiry} · spot {fmt(ch.spot, 1)} · ATM {ch.atm}</span>}
          <label>Lots <input type="number" min={1} max={50} value={lots} onChange={(e) => setLots(Math.max(1, Number(e.target.value)))} style={{ width: 60 }} /></label>
          <label title="Check the current NSE lot size">Lot size <input type="number" min={1} value={lot} onChange={(e) => setLot(Math.max(1, Number(e.target.value)))} style={{ width: 70 }} /></label>
        </div>
        {!ch ? <Empty>No option chain loaded. Start a session first.</Empty> : <>
          <div className="table-wrap"><table className="dense"><thead><tr><th>Side</th><th>Type</th><th>Strike</th><th className="num">Premium</th><th className="num">IV %</th><th></th></tr></thead>
            <tbody>{legs.map((l, i) => (
              <tr key={i}>
                <td><select value={l.side} onChange={(e) => set(i, { side: e.target.value })}><option>BUY</option><option>SELL</option></select></td>
                <td><select value={l.kind} onChange={(e) => set(i, { kind: e.target.value })}><option>CE</option><option>PE</option></select></td>
                <td><select value={l.strike} onChange={(e) => set(i, { strike: Number(e.target.value) })}>{strikes.map((s) => <option key={s} value={s}>{s}</option>)}</select></td>
                <td className="num"><input type="number" step="0.05" value={l.entry} onChange={(e) => set(i, { entry: Number(e.target.value) })} style={{ width: 80 }} /></td>
                <td className="num"><input type="number" step="0.1" value={l.iv} onChange={(e) => set(i, { iv: e.target.value === "" ? "" : Number(e.target.value) })} style={{ width: 60 }} /></td>
                <td><button className="link" onClick={() => setLegs(legs.filter((_, j) => j !== i))}>Remove</button></td>
              </tr>))}</tbody></table></div>
          <div className="picker">
            <button className="chip" disabled={legs.length >= 6} onClick={() => setLegs([...legs, { side: "SELL", kind: "CE", strike: ch.atm + (ch.rows[1]?.strike - ch.rows[0]?.strike || 50) * 2, entry: 0, iv: "" }].map((l, j) => (j === legs.length ? { ...l, ...clean(quote(l)) } : l)))}>Add leg</button>
            <span className="small muted">Premiums and IV start from the latest chain mid; edit them freely.</span>
          </div>
          {err && <p className="neg small">{err}</p>}
          {pf?.points && <>
            {pf.undefined_risk && <p className="small"><Badge kind="bad">UNDEFINED RISK</Badge> More sold than bought options: the platform never trades this, even on paper.</p>}
            <LineChart height={240} xFmt={(v) => fmt(v, 0)} yFmt={(v) => inr(v)} zero refs={[{ x: ch.spot, label: "spot", color: "var(--ink)", dash: false }, ...pf.breakevens.map((b: number) => ({ x: b, label: "BE", color: "var(--muted)" }))]} series={[
              { name: "At expiry", color: "var(--c2)", points: pf.points.map((p: any) => ({ x: p.S, y: p.expiry })) },
              { name: "Now (model)", color: "var(--c5)", points: pf.points.filter((p: any) => p.now != null).map((p: any) => ({ x: p.S, y: p.now })) },
            ]} />
            <div className="tiles four">
              <Tile label="Net premium" value={inr(pf.net_premium_per_unit * pf.qty)} sub={`${fmt(pf.net_premium_per_unit, 2)} per unit × ${pf.qty}`} />
              <Tile label="Max loss" value={pf.max_loss == null ? `${inr(pf.max_loss_in_range)} in range` : inr(pf.max_loss)} cls="neg" />
              <Tile label="Max profit" value={pf.max_profit == null ? "Unlimited above range" : inr(pf.max_profit)} cls="pos" />
              <Tile label="Breakevens" value={pf.breakevens.length ? pf.breakevens.map((b: number) => fmt(b, 0)).join(" · ") : "—"} sub={`${fmt(pf.minutes_to_expiry / 60, 1)} h to expiry`} />
            </div>
            <p className="small muted">{pf.now_curve_label}. Costs are not included. This builder only draws payoffs; it cannot place or propose an order.</p>
          </>}
        </>}
      </Card>
    </div>
  );
}

/* ---------- Event risk ---------- */
const HIGH = /policy|rate|cpi|inflation|gdp|budget|fomc|payroll|employment|election|rbi|mpc|ecb/i;
export function EventRisk() {
  const { data } = usePoll<any>("/api/context/calendar", 600000);
  const ev: any[] = (data?.events ?? []).filter((e: any) => e.status !== "PAST" && e.days_away <= 7);
  const today = ev.filter((e) => e.status === "TODAY");
  const high = ev.filter((e) => HIGH.test(`${e.event} ${e.category}`));
  return (
    <div className="grid two">
      <Card title="Event risk · next 7 days" className="span2" right={<Badge kind="info">OFFICIAL SCHEDULES</Badge>}>
        <div className="tiles four">
          <Tile label="Events today" value={today.length} cls={today.length ? "neg" : undefined} />
          <Tile label="Next 7 days" value={ev.length} />
          <Tile label="High-impact (keyword)" value={high.length} sub="policy, CPI, GDP, budget…" />
          <Tile label="Next event" value={ev[0] ? `${ev[0].country} · ${ev[0].days_away === 0 ? "today" : `in ${ev[0].days_away} d`}` : "—"} sub={ev[0]?.event} />
        </div>
        <SortTable rows={ev.map((e) => ({ ...e, name: `${e.date}${e.event}`, impact: HIGH.test(`${e.event} ${e.category}`) ? "HIGH" : "NORMAL" }))} cols={[
          { k: "date", label: "Date" }, { k: "time", label: "Time", r: (e) => e.time ?? "—" }, { k: "country", label: "Country" },
          { k: "event", label: "Event" }, { k: "impact", label: "Impact", r: (e) => <Badge kind={e.impact === "HIGH" ? "warn" : "muted"}>{e.impact}</Badge> },
        ]} />
        <p className="small"><Badge kind="warn">NOT CONNECTED TO ENTRY GATES</Badge> The entry validator has an event-blackout gate (ENT_EVENT_BLACKOUT), but no event feed drives it yet. Wiring the calendar into it changes trading behaviour, so it needs your approval as a separate change.</p>
      </Card>
    </div>
  );
}

/* ---------- User alert rules ---------- */
export function RulesPage() {
  const { data } = usePoll<any>("/api/rules", 5000);
  const [draft, setDraft] = useState({ name: "", underlying: "NIFTY", metric: "spot", op: ">", value: "" });
  const [msg, setMsg] = useState<string | null>(null);
  const save = async (rules: any[]) => { try { await post("/api/rules", { rules }); setMsg(null); } catch (e: any) { setMsg(String(e.message || e).replace(/^\d+ /, "")); } };
  const rules: any[] = data?.rules ?? [];
  const strip = (r: any) => ({ id: r.id, name: r.name, underlying: r.underlying, metric: r.metric, op: r.op, value: r.value, enabled: r.enabled });
  return (
    <div className="grid two">
      <Card title="Alert rules" className="span2" right={<Badge kind="info" title="Rules never place, change or block an order">DISPLAY ONLY</Badge>}>
        <div className="picker">
          <label>Name <input value={draft.name} onChange={(e) => setDraft({ ...draft, name: e.target.value })} placeholder="e.g. NIFTY above 26k" /></label>
          <label>Index <select value={draft.underlying} onChange={(e) => setDraft({ ...draft, underlying: e.target.value })}><option>NIFTY</option><option>BANKNIFTY</option></select></label>
          <label>When <select value={draft.metric} onChange={(e) => setDraft({ ...draft, metric: e.target.value })}>{Object.entries(data?.metrics ?? {}).map(([k, v]: any) => <option key={k} value={k}>{v}</option>)}</select></label>
          <label>is <select value={draft.op} onChange={(e) => setDraft({ ...draft, op: e.target.value })}>{(data?.ops ?? []).map((o: string) => <option key={o}>{o}</option>)}</select></label>
          <label>value <input value={draft.value} onChange={(e) => setDraft({ ...draft, value: e.target.value })} style={{ width: 90 }} /></label>
          <button className="chip" onClick={() => save([...rules.map(strip), { ...draft, enabled: true }]).then(() => setDraft({ ...draft, name: "", value: "" }))}>Add rule</button>
        </div>
        {msg && <p className="neg small">{msg}</p>}
        {!rules.length ? <Empty>No rules yet.</Empty> : <SortTable rows={rules} cols={[
          { k: "name", label: "Rule" }, { k: "underlying", label: "Index" },
          { k: "cond", label: "Condition", r: (r) => `${data.metrics[r.metric]} ${r.op} ${fmt(r.value, 2)}` },
          { k: "current", label: "Now", num: true, r: (r) => fmt(r.current, 2) },
          { k: "state", label: "State", r: (r) => <Badge kind={r.state === "TRIGGERED" ? "warn" : r.state === "NOT MET" ? "ok" : "muted"}>{r.state}</Badge> },
          { k: "x", label: "", r: (r) => <><button className="link" onClick={() => save(rules.map((x) => strip(x.id === r.id ? { ...x, enabled: !x.enabled } : x)))}>{r.enabled ? "Turn off" : "Turn on"}</button> · <button className="link" onClick={() => save(rules.filter((x) => x.id !== r.id).map(strip))}>Delete</button></> },
        ]} />}
        <p className="small muted">Checked every 5 seconds against the running session. Saved in data/user_rules.json. The trading gates (G04 to G09) are fixed rules and are shown in Strategy Center.</p>
      </Card>
    </div>
  );
}

/* ---------- Operational logs ---------- */
export function LogsPage() {
  const { data } = usePoll<any>("/api/logs?limit=400", 5000);
  const [lv, setLv] = useState("All");
  const [q, setQ] = useState("");
  const app = useMemo(() => (data?.app ?? []).filter((r: any) => (lv === "All" || r.level === lv) && (!q || r.message.toLowerCase().includes(q.toLowerCase()))), [data, lv, q]);
  return (
    <div className="stack">
      <Card title="App log" className="span2" right={<span className="small muted">{app.length} records</span>}>
        <div className="picker">{["All", "INFO", "WARNING", "ERROR"].map((x) => <button key={x} className={x === lv ? "on" : ""} onClick={() => setLv(x)}>{x}</button>)}
          <label>Search <input value={q} onChange={(e) => setQ(e.target.value)} /></label></div>
        {!app.length ? <Empty>No records.</Empty> : <div className="table-wrap logbox"><table className="dense"><tbody>
          {app.slice(0, 300).map((r: any, i: number) => <tr key={i}><td className="small">{timeFmtS(r.t)}</td><td><Badge kind={r.level === "ERROR" ? "bad" : r.level === "WARNING" ? "warn" : "muted"}>{r.level}</Badge></td><td className="small muted">{r.logger}</td><td className="small mono">{r.message}</td></tr>)}
        </tbody></table></div>}
      </Card>
      <Card title={`Recorder events${data?.session ? ` · ${data.session}` : ""}`} className="span2">
        {!data?.recorder?.length ? <Empty>No recorder session is being followed (simulated runs have no recorder events).</Empty> :
          <div className="table-wrap logbox"><table className="dense"><tbody>
            {data.recorder.slice(0, 300).map((r: any, i: number) => {
              const { ts_ms, event, ...rest } = r;
              return <tr key={i}><td className="small">{timeFmtS(ts_ms)}</td><td><code>{event}</code></td><td className="small mono">{JSON.stringify(rest).slice(0, 300)}</td></tr>;
            })}</tbody></table></div>}
        <p className="small muted">{data?.note}</p>
      </Card>
    </div>
  );
}
