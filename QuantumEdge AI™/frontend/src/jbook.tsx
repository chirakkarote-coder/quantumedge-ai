/* Trade journal (Manoj, 8 Dec 2026): Trading › Trading Journal with sub-tabs
 *   Executive    daily command centre (KPI heat tiles, regime, ORACLE, risk, equity, strategies, hours, open trades)
 *   Analytics    performance intelligence (strategy, regime matrix, forecast vs actual, time/day, attribution, MFE/MAE,
 *                execution, risk ratios, psychology, grades, daily/weekly/monthly tables)
 *   Trade Review one trade in depth (5 layers, checklist, options metrics, quality scores, chart, review, psychology,
 *                screenshots)
 *   (Session log removed 9 Dec 2026: its ratchet steps table is in Trade Review; Trading › Live Desk lists today's trades)
 *   Daily check-in, Formulas, Schema; 360° Review (9 Dec 2026, review360.tsx)
 * Every number comes from saved paper trades, the engine's own snapshot at entry, ORACLE validation records or
 * Manoj's own entries. Missing sources and small samples are shown as statuses, never as made-up values.
 * Paper trading only; live execution stays locked. */
import React, { useEffect, useMemo, useState } from "react";
import { fmt, inr, post, usePoll } from "./api";
import { Bars, Columns, LineChart, timeFmt } from "./charts";
import { ManualExitButton, RatchetSteps } from "./journal";
import { TradeCharts } from "./tradecharts";
import { Badge, Card, Empty, Table } from "./ui";
import { Review360 } from "./review360";
import { DailyReport } from "./dailyreport";

export type Src = "live" | "replay" | "all";
export const SRC_LABEL: Record<Src, string> = { live: "Live paper", replay: "Replays", all: "All" };
const SRC_KEYS: Record<Src, string[]> = { live: ["LIVE_PAPER"], replay: ["REPLAY_RECORDED", "REPLAY_HISTORICAL"], all: ["LIVE_PAPER", "REPLAY_RECORDED", "REPLAY_HISTORICAL"] };
const TABS = ["Executive", "Analytics", "Daily Report", "Trade Review", "360° Review", "Daily check-in", "Formulas", "Schema"] as const;
type Tab = typeof TABS[number];
const PERIODS = [["today", "Today"], ["week", "This week"], ["month", "This month"], ["30d", "30 days"], ["all", "All"]] as const;

const pnlCls = (v?: number | null) => (v == null ? undefined : v > 0 ? "pos" : v < 0 ? "neg" : undefined);
const pct = (v: any, d = 1) => (v == null ? "—" : `${fmt(v, d)}%`);
const tIST = (ms?: number | null) => (ms ? timeFmt(ms) : "—");
const dIST = (ms?: number | null) => (ms ? new Date(ms).toLocaleDateString("en-IN", { timeZone: "Asia/Kolkata", day: "2-digit", month: "short" }) : "—");
const dtFmt = (ms: number) => `${dIST(ms)} ${timeFmt(ms)}`;
const rFmt = (v: any) => (v == null ? "—" : `${v > 0 ? "+" : ""}${fmt(v, 2)}R`);
const safe = (s: any) => (s == null || s === "" ? "—" : String(s));
const reasonTxt = (r?: string | null) => (r ? r.replace(/^EXIT_/, "").replace(/_/g, " ").toLowerCase() : "—");

/* ---------------------------------------------------------------- shared pieces */
export type Tone = "good" | "mid" | "bad" | "none" | "info";
const TONE_VAR: Record<Tone, string> = { good: "--pos", mid: "--warn", bad: "--neg", none: "--muted", info: "--accent" };
export function HeatTile({ label, value, sub, tone = "none", status, title }: { label: string; value: React.ReactNode; sub?: React.ReactNode; tone?: Tone; status?: string | null; title?: string }) {
  const strength = tone === "none" ? 0 : tone === "info" ? 18 : 34;
  return (
    <div className={`jb-tile tone-${tone}`} title={title} style={{ background: `color-mix(in srgb, var(${TONE_VAR[tone]}) ${strength}%, var(--panel))` }}>
      <span>{label}</span>
      <b>{value}</b>
      {sub != null && <small>{sub}</small>}
      {status && status !== "OK" && <StatusBadge s={status} />}
    </div>
  );
}

export function StatusBadge({ s, title }: { s?: string | null; title?: string }) {
  if (!s) return null;
  const kind = s === "OK" ? "ok" : s === "SMALL SAMPLE" ? "warn" : s === "NO SOURCE" || s === "NOT COMPUTED" ? "muted" : s === "NOT ENTERED" ? "info" : "bad";
  return <Badge kind={kind} title={title}>{s}</Badge>;
}

function Say({ lines }: { lines?: string[] }) {
  if (!lines?.length) return null;
  return <ul className="jb-say">{lines.map((l, i) => <li key={i}>{l}</li>)}</ul>;
}

/** A metric object {value, status, n, need, why}: shows the value only when the status allows it. */
function MetricTile({ label, m, fmtv = (v: any) => fmt(v, 2), good, bad }: { label: string; m: any; fmtv?: (v: any) => string; good?: (v: number) => boolean; bad?: (v: number) => boolean }) {
  if (!m) return <HeatTile label={label} value="—" />;
  if (m.value == null) return <HeatTile label={label} value={m.status === "INSUFFICIENT SAMPLE" ? `${m.n ?? 0} / ${m.need}` : "—"} sub={m.why} status={m.status} />;
  const tone: Tone = good?.(m.value) ? "good" : bad?.(m.value) ? "bad" : "mid";
  return <HeatTile label={label} value={fmtv(m.value)} sub={m.n != null ? `n = ${m.n} days` : undefined} tone={tone} status={m.status} />;
}

const toneWR = (v?: number | null): Tone => (v == null ? "none" : v >= 60 ? "good" : v >= 45 ? "mid" : "bad");
const tonePF = (v?: number | null): Tone => (v == null ? "none" : v >= 1.5 ? "good" : v >= 1 ? "mid" : "bad");
export const toneSign = (v?: number | null): Tone => (v == null ? "none" : v > 0 ? "good" : v < 0 ? "bad" : "mid");
const toneDD = (v?: number | null): Tone => (v == null ? "none" : v > -2 ? "good" : v > -5 ? "mid" : "bad");
const toneAcc = (v?: number | null, base?: number | null): Tone => (v == null ? "none" : base != null ? (v > base + 3 ? "good" : v >= base ? "mid" : "bad") : v >= 55 ? "good" : v >= 45 ? "mid" : "bad");

function cellBg(v: number | null | undefined, scale: number): React.CSSProperties {
  if (v == null || !Number.isFinite(v)) return { background: "var(--bg)", color: "var(--muted)" };
  const p = Math.round(Math.min(1, Math.abs(v) / (scale || 1)) * 80);
  return { background: `color-mix(in srgb, var(${v >= 0 ? "--pos" : "--neg"}) ${p}%, var(--panel))`, color: p > 55 ? "#fff" : undefined };
}

/** Stats table for any grouping (strategy, regime, hour, weekday, grade ...). */
function StatsTable({ rows, keyLabel, money = true }: { rows: any[]; keyLabel: string; money?: boolean }) {
  const xs = (rows ?? []).filter((r) => r.n);
  if (!xs.length) return <Empty>No closed trades in this group yet.</Empty>;
  const scale = Math.max(1, ...xs.map((r) => Math.abs(r.net ?? 0)));
  return <Table dense rows={xs} cols={[
    { k: "key", label: keyLabel, r: (r) => <b>{r.key}</b> },
    { k: "n", label: "Trades", num: true },
    { k: "win_rate", label: "Win %", num: true, r: (r) => pct(r.win_rate) },
    { k: "profit_factor", label: "PF", num: true, r: (r) => (r.profit_factor == null ? <span className="muted small">{r.pf_note ?? "—"}</span> : fmt(r.profit_factor, 2)) },
    { k: "expectancy_r", label: "Avg R", num: true, r: (r) => rFmt(r.expectancy_r) },
    ...(money ? [{ k: "expectancy", label: "Expectancy ₹", num: true, r: (r: any) => inr(r.expectancy) }] : []),
    { k: "net", label: "Net P&L", num: true, r: (r) => <span className="jb-cell" style={cellBg(r.net, scale)}>{inr(r.net)}</span> },
    { k: "sample", label: "Sample", r: (r) => <StatusBadge s={r.sample} /> },
  ]} />;
}

export function SourcePicker({ src, setSrc, counts }: { src: Src; setSrc: (s: Src) => void; counts?: Record<string, number> }) {
  return (
    <span className="seg" role="group" aria-label="Trades shown">
      {(Object.keys(SRC_LABEL) as Src[]).map((s) => (
        <button key={s} className={src === s ? "on" : ""} onClick={() => setSrc(s)} title={s === "replay" ? "Trades the engine took while replaying past days" : s === "live" ? "Trades taken on real-time DhanHQ data" : "Everything saved"}>
          {SRC_LABEL[s]} <span className="muted small">{SRC_KEYS[s].reduce((a, k) => a + (counts?.[k] ?? 0), 0)}</span>
        </button>
      ))}
    </span>
  );
}

/* ---------------------------------------------------------------- hub */
export function JournalHub() {
  const [tab, setTab] = useState<Tab>(() => { const t = localStorage.getItem("qe.jb.tab") as Tab; return TABS.includes(t) ? t : "Executive"; });
  const [src, setSrc] = useState<Src>(() => (localStorage.getItem("qe.jb.src2") as Src) || "all");
  // A trade opened from Trading › Live Desk ("Review"): read once, then forgotten.
  const [trade, setTrade] = useState<string | null>(() => { const id = localStorage.getItem("qe.jb.open"); try { localStorage.removeItem("qe.jb.open"); } catch { /* ignore */ } return id; });
  useEffect(() => { try { localStorage.setItem("qe.jb.tab", tab); localStorage.setItem("qe.jb.src2", src); } catch { /* private mode */ } }, [tab, src]);
  const open = (id: string) => { setTrade(id); setTab("Trade Review"); };
  const { data: cnt } = usePoll<any>("/api/jbook/counts", 30000);
  return (
    <div className="stack jb">
      <div className="card jb-head">
        <nav className="subtabs inline" aria-label="Trading journal">
          {TABS.map((t) => <button key={t} className={t === tab ? "on" : ""} onClick={() => setTab(t)}>{t}</button>)}
        </nav>
        <div className="jb-head-right">
          {tab !== "Formulas" && tab !== "Schema" && tab !== "Daily check-in" && <SourcePicker src={src} setSrc={setSrc} counts={cnt?.counts} />}
          <Badge kind="warn">PAPER ONLY · LIVE EXECUTION LOCKED</Badge>
        </div>
      </div>
      {src === "live" && ((cnt?.counts?.REPLAY_RECORDED ?? 0) + (cnt?.counts?.REPLAY_HISTORICAL ?? 0)) > 0 &&
        <div className="card jb-note">Showing live paper trades only ({cnt?.counts?.LIVE_PAPER ?? 0}). {(cnt?.counts?.REPLAY_RECORDED ?? 0) + (cnt?.counts?.REPLAY_HISTORICAL ?? 0)} more trade(s) from replays are saved and hidden by this choice. <button className="link" onClick={() => setSrc("all")}>Show all trades</button></div>}
      {tab === "Executive" && <Executive src={src} onOpen={open} />}
      {tab === "Analytics" && <Analytics src={src} />}
      {tab === "Trade Review" && <TradeReview src={src} id={trade} setId={setTrade} />}
      {tab === "Daily Report" && <DailyReport src={src} onOpen={open} />}
      {tab === "360° Review" && <Review360 src={src} onOpen={open} />}
      {tab === "Daily check-in" && <DailyCheckIn />}
      {tab === "Formulas" && <Formulas />}
      {tab === "Schema" && <Schema />}
    </div>
  );
}

/* ---------------------------------------------------------------- 1. Executive */
function Executive({ src, onOpen }: { src: Src; onOpen: (id: string) => void }) {
  const { data: d, error } = usePoll<any>(`/api/jbook/executive?source=${src}`, 10000);
  const { data: cx } = usePoll<any>("/api/jbook/context", 10000);
  if (!d) return <Card title="Trade journal · Executive"><Empty>{error ? `Journal unavailable: ${error}` : "Loading…"}</Empty></Card>;
  const kt = d.kpi_today, ka = d.kpi_all, eq = d.equity, r = d.risk, fc = d.forecast, rt = d.ratios;
  const e5 = fc.engines?.["5M"] ?? {};
  const counts = d.counts ?? {};
  return (
    <div className="g12">
      <div className="card c12 jb-banner">
        <div><span>Date</span><b>{new Date(d.today).toLocaleDateString("en-IN", { weekday: "short", day: "2-digit", month: "short", year: "numeric" })}</b></div>
        <div><span>Capital</span><b>{inr(d.capital)}</b></div>
        <div><span>Equity</span><b>{inr(eq.equity)}</b><small className={pnlCls(eq.return_pct)}>{eq.return_pct == null ? "" : `${eq.return_pct >= 0 ? "+" : ""}${fmt(eq.return_pct, 2)}%`}</small></div>
        <div><span>P&L today</span><b className={pnlCls(kt.net)}>{inr(kt.net ?? 0)}</b></div>
        <div><span>Win rate (all)</span><b>{pct(ka.win_rate)}</b></div>
        <div><span>Open trades</span><b>{r.open_trades}</b></div>
        <div><span>ORACLE 5M accuracy</span><b>{e5.status === "OK" ? pct(e5.accuracy) : "—"}</b><small>{e5.status === "OK" ? `n ${e5.n}` : `${e5.n ?? 0} / ${fc.need} validated`}</small></div>
        <div><span>Showing</span><b>{SRC_LABEL[src]}</b><small>{Object.entries(counts).map(([k, v]) => `${k.replace("_", " ").toLowerCase()} ${v}`).join(" · ") || "nothing saved yet"}</small></div>
      </div>

      <Card title="Today at a glance" className="c12">
        <div className="jb-tiles eight">
          <HeatTile label="Net P&L today" value={inr(kt.net ?? 0)} sub={`${kt.n} closed · ${kt.wins ?? 0} won`} tone={kt.n ? toneSign(kt.net) : "none"} />
          <HeatTile label="Win rate" value={pct(ka.win_rate)} sub={`${ka.wins ?? 0} of ${ka.n} (all saved)`} tone={toneWR(ka.win_rate)} status={ka.n ? ka.sample : "NO TRADES"} />
          <HeatTile label="Profit factor" value={ka.profit_factor == null ? "—" : fmt(ka.profit_factor, 2)} sub={ka.pf_note ?? "gross win ÷ gross loss"} tone={tonePF(ka.profit_factor)} status={ka.n ? ka.sample : null} />
          <HeatTile label="Expectancy" value={rFmt(ka.expectancy_r)} sub={ka.expectancy == null ? "" : `${inr(ka.expectancy)} per trade`} tone={toneSign(ka.expectancy_r)} status={ka.n ? ka.sample : null} />
          <HeatTile label="Max drawdown" value={eq.points?.length ? `${fmt(eq.max_dd_pct, 2)}%` : "—"} sub={eq.points?.length ? `${inr(eq.max_dd)} · now ${fmt(eq.current_dd_pct, 2)}%` : "no closed trade"} tone={eq.points?.length ? toneDD(eq.max_dd_pct) : "none"} />
          <MetricTile label="Sharpe (annualised)" m={rt.sharpe} good={(v) => v >= 1.5} bad={(v) => v < 0.5} />
          <HeatTile label="Best strategy today" value={d.best_strategy_today ?? "—"} sub={d.top_strategies_today?.[0] ? `${inr(d.top_strategies_today[0].net)} · ${d.top_strategies_today[0].n} trades` : "no profitable setup today"} tone={d.best_strategy_today ? "good" : "none"} />
          <HeatTile label="Forecast accuracy (5M)" value={e5.status === "OK" ? pct(e5.accuracy) : `${e5.n ?? 0} / ${fc.need}`} sub={e5.status === "OK" ? `baseline ${pct(e5.baseline)}` : e5.why} tone={e5.status === "OK" ? toneAcc(e5.accuracy, e5.baseline) : "none"} status={e5.status} />
        </div>
        <Say lines={d.commentary?.kpi} />
      </Card>

      <Card title="Market regime engine" className="c4">
        <RegimePanel cx={cx} />
      </Card>
      <Card title="ORACLE forecast engine" className="c4" right={<StatusBadge s={e5.status} />}>
        <ForecastMini fc={fc} />
        <Say lines={d.commentary?.forecast} />
      </Card>
      <Card title="Risk engine" className="c4">
        <RiskPanel r={r} />
        <Say lines={d.commentary?.risk} />
      </Card>

      <Card title="Equity curve and drawdown" className="c12">
        <EquityCharts eq={eq} capital={d.capital} />
        <Say lines={d.commentary?.equity} />
      </Card>

      <Card title="Top strategies" className="c4">
        {d.top_strategies?.filter((x: any) => x.n).length ? <Bars items={d.top_strategies.filter((x: any) => x.n).map((x: any) => ({ label: x.key, value: x.net, hint: `${x.n} trades · win ${pct(x.win_rate)} · PF ${x.profit_factor ?? "—"}` }))} valueFmt={(v) => inr(v)} /> : <Empty>No saved trades yet.</Empty>}
      </Card>
      <Card title="Time of day (all saved)" className="c4">
        {d.hours?.filter((x: any) => x.n).length ? <Bars items={d.hours.filter((x: any) => x.n).map((x: any) => ({ label: x.key, value: x.net, hint: `${x.n} trades · win ${pct(x.win_rate)}` }))} valueFmt={(v) => inr(v)} /> : <Empty>No saved trades yet.</Empty>}
      </Card>
      <Card title="Market internals now" className="c4">
        <Internals cx={cx} />
      </Card>

      <Card title="Active trade analysis" className="c12">
        {!d.open_trades?.length ? <Empty>No open paper position{src === "live" ? " in the live session" : ""}.</Empty> :
          <div className="jb-open">{d.open_trades.map((t: any) => <OpenTrade key={t.trade_id} t={t} onOpen={onOpen} />)}</div>}
      </Card>

      <Card title="Psychology today" className="c6">
        <PsychToday p={d.psychology_today} daily={d.daily} />
      </Card>
      <Card title="Recent trades" className="c6">
        <TradeGrid rows={d.recent} onOpen={onOpen} compact />
      </Card>
    </div>
  );
}

function RegimePanel({ cx }: { cx: any }) {
  if (!cx) return <Empty>Loading…</Empty>;
  if (cx.status !== "OK") return <Empty>No session running: start the app with the live recorder (run.bat option 2) or open a replay.</Empty>;
  return (
    <div className="jb-kv">
      {Object.entries(cx.indices ?? {}).map(([u, x]: any) => (
        <div key={u} className="jb-reg">
          <div className="jb-reg-h"><b>{u}</b><span className="jb-pill" style={cellBg(x.regime_code == null ? null : [1, 2, 3, 4, 5, 18].includes(x.regime_code) ? 1 : [7, 8, 9, 10, 11, 19].includes(x.regime_code) ? -1 : 0.0001, 1)}>{x.regime ?? "Unclassified"}</span></div>
          <dl>
            <dt>Family</dt><dd>{x.family}</dd>
            <dt>Status</dt><dd>{safe(x.status)}</dd>
            <dt>Confidence</dt><dd>{x.confidence == null ? "—" : `${fmt(100 * x.confidence, 0)}% (${safe(x.band)})`}</dd>
            <dt>Trend (5-min structure)</dt><dd>{safe(x.trend)}</dd>
            <dt>Maturity</dt><dd>{safe(x.maturity)}</dd>
          </dl>
        </div>
      ))}
      <p className="small muted">From the app's regime engine at {cx.indices && Object.values(cx.indices)[0] ? tIST((Object.values(cx.indices)[0] as any).as_of_ms) : "—"} · {cx.session}</p>
    </div>
  );
}

function Internals({ cx }: { cx: any }) {
  if (!cx || cx.status !== "OK") return <Empty>No session running.</Empty>;
  const us = Object.keys(cx.indices ?? {});
  const row = (label: string, f: (x: any) => React.ReactNode) => <tr key={label}><th>{label}</th>{us.map((u) => <td key={u}>{f(cx.indices[u])}</td>)}</tr>;
  return (
    <>
      <table className="jb-int">
        <thead><tr><th></th>{us.map((u) => <th key={u}>{u}</th>)}</tr></thead>
        <tbody>
          {row("PCR (OI)", (x) => (x.pcr == null ? "—" : fmt(x.pcr, 2)))}
          {row("OI build-up (futures)", (x) => safe(x.buildup).replace(/_/g, " ").toLowerCase())}
          {row("Spot vs VWAP", (x) => (x.spot == null || x.vwap == null ? "—" : <span className={pnlCls(x.spot - x.vwap)}>{fmt(x.spot - x.vwap, 1)}</span>))}
          {row("ATM IV", (x) => (x.atm_iv == null ? "—" : fmt(x.atm_iv, 2)))}
          {row("IV Rank", (x) => (x.iv_rank?.status === "DERIVED" ? fmt(x.iv_rank.iv_rank, 0) : <StatusBadge s="NOT COMPUTED" title={x.iv_rank?.why} />))}
          {row("Max pain", (x) => (x.max_pain == null ? "—" : fmt(x.max_pain, 0)))}
          {row("ADX", (x) => (x.adx == null ? "—" : fmt(x.adx, 1)))}
          {row("Relative volume", (x) => (x.rvol == null ? "—" : `${fmt(x.rvol, 2)}×`))}
          {row("Support / resistance", (x) => `${x.support == null ? "—" : fmt(x.support, 0)} / ${x.resistance == null ? "—" : fmt(x.resistance, 0)}`)}
          {row("India VIX", () => <StatusBadge s="NO SOURCE" title={cx.no_source?.vix} />)}
          {row("FII / DII intraday", () => <StatusBadge s="NO SOURCE" title={cx.no_source?.fii_activity} />)}
        </tbody>
      </table>
      <p className="small muted">GEX / DEX / VEX are not shown here: they stay on the analytics pages as "OI-derived gross exposure — ESTIMATED" and never drive a trade.</p>
    </>
  );
}

function ForecastMini({ fc }: { fc: any }) {
  const engines = ["1M", "3M", "5M", "15M"];
  return (
    <>
      <table className="jb-int">
        <thead><tr><th>Horizon</th><th>Accuracy</th><th>Today</th><th>Stability</th><th>Validated</th></tr></thead>
        <tbody>{engines.map((k) => {
          const e = fc.engines?.[k] ?? {};
          return <tr key={k}><th>{k}</th>
            <td style={e.status === "OK" ? cellBg((e.accuracy ?? 50) - (e.baseline ?? 50), 15) : undefined}>{e.status === "OK" ? pct(e.accuracy) : <StatusBadge s={e.status} title={e.why} />}</td>
            <td>{e.today_accuracy == null ? "—" : `${pct(e.today_accuracy)} of ${e.today_n}`}</td>
            <td>{pct(e.stability)}</td><td>{e.n ?? 0}</td></tr>;
        })}</tbody>
      </table>
      {fc.largest_error && <p className="small">Largest miss today: {tIST(fc.largest_error.t)} {fc.largest_error.index} {fc.largest_error.engine} forecast <b>{fc.largest_error.forecast}</b>, actual <b>{fc.largest_error.actual}</b> (error {fmt(fc.largest_error.error, 1)} pts).</p>}
      <p className="small muted">Regime detection accuracy: <StatusBadge s={fc.regime_accuracy?.status} /> {fc.regime_accuracy?.why}</p>
    </>
  );
}

function RiskPanel({ r }: { r: any }) {
  const used = r.used_pct ?? 0;
  return (
    <>
      <div className="jb-meter"><i style={{ width: `${Math.min(100, used)}%`, background: used < 50 ? "var(--pos)" : used < 80 ? "var(--warn)" : "var(--neg)" }} /></div>
      <dl className="jb-dl">
        <dt>Daily loss limit</dt><dd>{inr(r.daily_limit)}</dd>
        <dt>Loss today (incl. open)</dt><dd className={r.loss_today ? "neg" : ""}>{inr(r.loss_today)}</dd>
        <dt>Daily risk used</dt><dd>{pct(r.used_pct, 0)}</dd>
        <dt>Risk remaining</dt><dd>{inr(r.remaining)}</dd>
        <dt>Weekly limit used</dt><dd>{pct(r.weekly_used_pct, 0)} of {inr(r.weekly_limit)}</dd>
        <dt>Open trade risk</dt><dd>{inr(r.open_risk)} · heat {pct(r.heat_pct, 2)}</dd>
        <dt>Consecutive losses</dt><dd>{r.consecutive_losses} (cool-down at {r.cooldown_after})</dd>
      </dl>
    </>
  );
}

function EquityCharts({ eq, capital }: { eq: any; capital: number }) {
  if (!eq?.points?.length) return <Empty>The equity curve starts with the first saved closed trade.</Empty>;
  const pts = [{ x: eq.points[0].x - 60_000, y: capital }, ...eq.points];
  return (
    <div className="grid two">
      <LineChart height={220} fullDay={false} xFmt={dtFmt} yFmt={(v) => inr(v)} aria="Equity curve"
        series={[{ name: "Equity", color: "#60a5fa", points: pts, width: 2 }]} refs={[{ y: capital, label: "starting capital", color: "#94a3b8", dash: true }]} />
      <LineChart height={220} fullDay={false} xFmt={dtFmt} yFmt={(v) => `${fmt(v, 2)}%`} zero aria="Drawdown from the running peak"
        series={[{ name: "Drawdown %", color: "#ef4444", points: [{ x: pts[0].x, y: 0 }, ...eq.drawdown], width: 1.6, fillZero: true }]} />
    </div>
  );
}

function OpenTrade({ t, onOpen }: { t: any; onOpen: (id: string) => void }) {
  const cur = t.last_value, gain = cur == null ? null : cur - t.entry_value;
  const eff = gain != null && t.mfe > 0 ? gain / t.mfe : null;
  return (
    <div className="jb-otrade">
      <header><b>{t.underlying} · {t.strategy_name ?? t.strategy}</b><span className="muted small">{t.legs?.join(" / ")}</span></header>
      <div className="jb-tiles four">
        <HeatTile label="Entry → now" value={`${fmt(t.entry_value, 2)} → ${cur == null ? "—" : fmt(cur, 2)}`} sub={`since ${tIST(t.entry_ms)}`} />
        <HeatTile label="Open P&L" value={inr(t.open_pnl)} tone={toneSign(t.open_pnl)} sub={gain == null ? "" : `${gain >= 0 ? "+" : ""}${fmt(gain, 2)} per unit`} />
        <HeatTile label="MFE / MAE" value={`+${fmt(t.mfe, 2)} / ${fmt(t.mae, 2)}`} sub="per unit" />
        <HeatTile label="Efficiency so far" value={eff == null ? "—" : pct(100 * eff, 0)} sub={`stop ${fmt(t.final_stop, 2)} · target ${fmt(t.target, 2)}`} tone={eff == null ? "none" : eff >= 0.6 ? "good" : eff >= 0.3 ? "mid" : "bad"} />
      </div>
      <p><ManualExitButton tradeId={t.trade_id} status={t.status} /> <button className="link" onClick={() => onOpen(t.trade_id)}>Open review</button></p>
    </div>
  );
}

function PsychToday({ p, daily }: { p: any; daily: any }) {
  const has = daily && (daily.sleep || daily.stress || daily.focus);
  return (
    <>
      <div className="jb-tiles four">
        <HeatTile label="Sleep" value={has && daily.sleep ? `${daily.sleep}/5` : "—"} tone={!daily?.sleep ? "none" : +daily.sleep >= 4 ? "good" : +daily.sleep >= 3 ? "mid" : "bad"} status={has ? null : "NOT ENTERED"} />
        <HeatTile label="Stress" value={has && daily.stress ? `${daily.stress}/5` : "—"} tone={!daily?.stress ? "none" : +daily.stress <= 2 ? "good" : +daily.stress <= 3 ? "mid" : "bad"} />
        <HeatTile label="Focus" value={has && daily.focus ? `${daily.focus}/5` : "—"} tone={!daily?.focus ? "none" : +daily.focus >= 4 ? "good" : +daily.focus >= 3 ? "mid" : "bad"} />
        <HeatTile label="Discipline" value={p?.discipline == null ? "—" : pct(p.discipline, 0)} sub={`violations ${p?.rule_violations ?? 0} · FOMO ${p?.fomo ?? 0} · revenge ${p?.revenge ?? 0}`} tone={p?.discipline == null ? "none" : p.discipline >= 90 ? "good" : p.discipline >= 75 ? "mid" : "bad"} status={p?.annotated ? null : "NOT ENTERED"} />
      </div>
      <p className="small muted">These are your own entries (Daily check-in tab and each trade's review). Nothing here is estimated.</p>
    </>
  );
}

function TradeGrid({ rows, onOpen, compact }: { rows: any[]; onOpen: (id: string) => void; compact?: boolean }) {
  if (!rows?.length) return <Empty>No saved trades for this view yet.</Empty>;
  return <Table dense rows={rows} cols={[
    { k: "d", label: "Date", r: (r) => dIST(r.entry_ms) },
    { k: "t", label: "Time", r: (r) => tIST(r.entry_ms) },
    { k: "u", label: "Index", r: (r) => r.underlying },
    { k: "s", label: "Strategy", r: (r) => <span className="small">{r.setup ?? r.strategy_name}</span> },
    ...(compact ? [] : [{ k: "k", label: "Side", r: (r: any) => r.option_kind ?? "—" }, { k: "rg", label: "Regime", r: (r: any) => <span className="small">{r.regime_name ?? r.regime_family}</span> },
      { k: "e", label: "Entry", num: true, r: (r: any) => fmt(r.entry_value, 2) }, { k: "x", label: "Exit", num: true, r: (r: any) => (r.exit_value == null ? "open" : fmt(r.exit_value, 2)) },
      { k: "why", label: "Exit reason", r: (r: any) => <span className="small">{reasonTxt(r.exit_reason)}</span> }]),
    { k: "n", label: "Net", num: true, r: (r) => (r.net_pnl == null && r.status !== "OPEN" && r.status !== "EXITING"
      ? <span title="Open when the app stopped; last saved open P&L, not realised"><Badge kind="warn">{r.status}</Badge> <span className="muted small">last {inr(r.open_pnl)}</span></span>
      : <b className={pnlCls(r.net_pnl ?? r.open_pnl)}>{r.net_pnl == null ? <><Badge kind="info">OPEN</Badge> </> : null}{inr(r.net_pnl ?? r.open_pnl)}</b>) },
    { k: "r", label: "R", num: true, r: (r) => rFmt(r.r_multiple) },
    { k: "g", label: "Grade", r: (r) => (r.grade && r.grade !== "Ungraded" ? <b>{r.grade}</b> : <span className="muted small">—</span>) },
    { k: "o", label: "", r: (r) => <button className="link" onClick={() => onOpen(r.trade_id)}>Review</button> },
  ]} />;
}

/* ---------------------------------------------------------------- 2. Analytics */
function Analytics({ src }: { src: Src }) {
  const [period, setPeriod] = useState<string>("all");
  const { data: a, error } = usePoll<any>(`/api/jbook/analytics?source=${src}&period=${period}`, 30000);
  const [sec, setSec] = useState("All");
  const SECS = ["All", "Strategy & regime", "Forecast", "Time & day", "Attribution", "MFE / MAE & execution", "Risk", "Psychology & grades", "Reports"];
  if (!a) return <Card title="Performance analytics"><Empty>{error ? `Analytics unavailable: ${error}` : "Loading…"}</Empty></Card>;
  const show = (s: string) => sec === "All" || sec === s;
  const k = a.kpi, c = a.commentary ?? {};
  return (
    <div className="g12">
      <div className="card c12">
        <div className="jb-row">
          <span className="seg" role="group" aria-label="Period">{PERIODS.map(([v, l]) => <button key={v} className={period === v ? "on" : ""} onClick={() => setPeriod(v)}>{l}</button>)}</span>
          <nav className="subtabs inline" aria-label="Analytics section">{SECS.map((s) => <button key={s} className={sec === s ? "on" : ""} onClick={() => setSec(s)}>{s}</button>)}</nav>
        </div>
        <div className="jb-tiles eight">
          <HeatTile label="Closed trades" value={a.n} sub={`${k.wins ?? 0} won · ${k.losses ?? 0} lost`} status={a.n ? k.sample : "NO TRADES"} />
          <HeatTile label="Net P&L" value={inr(k.net)} tone={a.n ? toneSign(k.net) : "none"} sub={`gross ${inr(k.gross)} · costs ${inr(k.costs)}`} />
          <HeatTile label="Win rate" value={pct(k.win_rate)} tone={toneWR(k.win_rate)} />
          <HeatTile label="Profit factor" value={k.profit_factor == null ? "—" : fmt(k.profit_factor, 2)} sub={k.pf_note} tone={tonePF(k.profit_factor)} />
          <HeatTile label="Expectancy" value={rFmt(k.expectancy_r)} sub={k.expectancy == null ? "" : `${inr(k.expectancy)} / trade`} tone={toneSign(k.expectancy_r)} />
          <HeatTile label="Avg win / loss" value={`${inr(k.avg_win)} / ${inr(k.avg_loss)}`} sub={`largest ${inr(k.largest_win)} / ${inr(k.largest_loss)}`} />
          <HeatTile label="Max drawdown" value={a.equity.points?.length ? `${fmt(a.equity.max_dd_pct, 2)}%` : "—"} sub={inr(a.equity.max_dd)} tone={a.equity.points?.length ? toneDD(a.equity.max_dd_pct) : "none"} />
          <HeatTile label="Avg hold" value={k.avg_hold == null ? "—" : `${fmt(k.avg_hold, 1)} min`} />
        </div>
      </div>

      {show("Strategy & regime") && <>
        <Card title="Strategy leaderboard" className="c6"><StatsTable rows={a.by_strategy} keyLabel="Setup" /><Say lines={c.strategy} /></Card>
        <Card title="Market regime performance" className="c6"><StatsTable rows={a.by_regime} keyLabel="Regime family" /><Say lines={c.regime} /></Card>
        <Card title="Regime profitability matrix" className="c12"><Matrix m={a.matrix} /></Card>
      </>}

      {show("Forecast") && <Card title="ORACLE forecast vs actual" className="c12"><ForecastFull fc={a.forecast} byConf={a.by_confidence} byScore={a.by_score} /></Card>}

      {show("Time & day") && <>
        <Card title="Profit by hour (entry time)" className="c6">
          <Columns items={(a.by_hour ?? []).filter((x: any) => x.n).map((x: any) => ({ label: x.key.slice(0, 5), a: x.net ?? 0 }))} valueFmt={(v) => inr(v)} />
          <StatsTable rows={a.by_hour} keyLabel="Window" /><Say lines={c.hour} /></Card>
        <Card title="Profit by weekday" className="c6">
          <Columns items={(a.by_weekday ?? []).filter((x: any) => x.n).map((x: any) => ({ label: x.key.slice(0, 3), a: x.net ?? 0 }))} valueFmt={(v) => inr(v)} />
          <StatsTable rows={a.by_weekday} keyLabel="Day" /><Say lines={c.weekday} /></Card>
        <Card title="CE vs PE" className="c6"><StatsTable rows={a.by_kind} keyLabel="Side" /><Say lines={c.kind} /></Card>
        <Card title="NIFTY vs BANK NIFTY" className="c6"><StatsTable rows={a.by_index} keyLabel="Index" /></Card>
      </>}

      {show("Attribution") && <Card title="Signal attribution (scores recorded at entry)" className="c12" right={<StatusBadge s={a.attribution.status} />}><Attribution at={a.attribution} /><Say lines={c.attribution} /></Card>}

      {show("MFE / MAE & execution") && <>
        <Card title="MFE / MAE" className="c6"><MfeMae m={a.mfe_mae} /><Say lines={c.mfe} /></Card>
        <Card title="R-multiple distribution" className="c6">
          <Columns items={(a.r_dist ?? []).map((x: any) => ({ label: x.label, a: x.count }))} valueFmt={(v) => fmt(v, 0)} />
          <p className="small muted">Shows whether profit comes from a few big trades or many steady ones.</p></Card>
        <Card title="Execution quality" className="c6"><Execution x={a.execution} /><Say lines={c.execution} /></Card>
        <Card title="Exit reasons" className="c6"><StatsTable rows={a.by_exit?.map((x: any) => ({ ...x, key: reasonTxt(x.key) }))} keyLabel="Exit" /></Card>
      </>}

      {show("Risk") && <>
        <Card title="Risk-adjusted returns" className="c6">
          <div className="jb-tiles three">
            <MetricTile label="Sharpe" m={a.ratios.sharpe} good={(v) => v >= 1.5} bad={(v) => v < 0.5} />
            <MetricTile label="Sortino" m={a.ratios.sortino} good={(v) => v >= 2} bad={(v) => v < 0.7} />
            <MetricTile label="Calmar" m={a.ratios.calmar} good={(v) => v >= 2} bad={(v) => v < 0.5} />
          </div>
          <Say lines={c.ratios} />
        </Card>
        <Card title="Rolling Sharpe (per trade, not annualised)" className="c6"><Rolling rs={a.rolling_sharpe} /></Card>
        <Card title="Equity and drawdown" className="c12"><EquityCharts eq={a.equity} capital={a.capital} /></Card>
      </>}

      {show("Psychology & grades") && <>
        <Card title="Psychology & discipline" className="c6"><Psych p={a.psychology} /><Say lines={c.psychology} /></Card>
        <Card title="Win rate by grade" className="c6"><StatsTable rows={a.by_grade} keyLabel="Grade" /><Say lines={c.grade} /></Card>
      </>}

      {show("Reports") && <>
        <Card title="Daily summary" className="c12"><SummaryTable rows={a.daily} label="Day" /></Card>
        <Card title="Weekly" className="c6"><SummaryTable rows={a.weekly} label="Week" /></Card>
        <Card title="Monthly executive report" className="c6"><SummaryTable rows={a.monthly} label="Month" /><MonthlyReport a={a} /></Card>
      </>}
    </div>
  );
}

function Matrix({ m }: { m: any }) {
  if (!m?.rows?.length) return <Empty>No closed trades yet to fill the matrix.</Empty>;
  const vals = Object.values(m.cells ?? {}).map((x: any) => Math.abs(x.expectancy_r ?? 0));
  const scale = Math.max(0.5, ...vals);
  return (
    <>
      <table className="heatgrid jb-matrix">
        <thead><tr><th>Setup \ regime</th>{m.cols.map((c: string) => <th key={c}>{c}</th>)}</tr></thead>
        <tbody>{m.rows.map((r: string) => <tr key={r}><th title={r}>{r}</th>{m.cols.map((c: string) => {
          const x = m.cells[`${r}|${c}`];
          return <td key={c} style={cellBg(x ? x.expectancy_r : null, scale)} title={x ? `${x.n} trades · win ${pct(x.win_rate)} · PF ${x.profit_factor ?? "—"} · net ${inr(x.net)}` : "no trades"}>
            {x ? <>{rFmt(x.expectancy_r)}<small> n{x.n}</small></> : "·"}</td>;
        })}</tr>)}</tbody>
      </table>
      <p className="small muted">Cell = average R of that setup in that regime family (regime at entry). Green pays, red costs; hover for trades, win rate and PF. Cells with few trades are descriptive only.</p>
    </>
  );
}

function ForecastFull({ fc, byConf, byScore }: { fc: any; byConf: any[]; byScore: any[] }) {
  const engines = ["1M", "3M", "5M", "15M"];
  return (
    <div className="grid two">
      <div>
        <Table dense rows={engines.map((k) => ({ k, ...(fc.engines?.[k] ?? {}) }))} cols={[
          { k: "k", label: "Horizon", r: (r) => <b>{r.k}</b> },
          { k: "s", label: "Status", r: (r) => <StatusBadge s={r.status} title={r.why} /> },
          { k: "acc", label: "Accuracy", num: true, r: (r) => (r.status === "OK" ? pct(r.accuracy) : <span className="muted small">{r.accuracy_descriptive == null ? "—" : `(${pct(r.accuracy_descriptive)} so far)`}</span>) },
          { k: "b", label: "Baseline", num: true, r: (r) => pct(r.baseline) },
          { k: "p", label: "Precision", num: true, r: (r) => pct(r.precision) },
          { k: "rc", label: "Recall", num: true, r: (r) => pct(r.recall) },
          { k: "f1", label: "F1", num: true, r: (r) => pct(r.f1) },
          { k: "st", label: "Stability", num: true, r: (r) => pct(r.stability) },
          { k: "n", label: "Validated", num: true, r: (r) => r.n ?? 0 },
        ]} />
        <p className="small muted">Accuracy, precision, recall and F1 appear once a horizon has {fc.need} validated forecasts; before that the running figure is shown in brackets as a description only. ORACLE validation issues 1M, 3M, 5M and 15M forecasts (3M from 11 Dec 2026). Regime detection accuracy: {fc.regime_accuracy?.why}.</p>
        <h4 className="small">Win rate by ORACLE 5M confidence at entry</h4>
        <StatsTable rows={byConf} keyLabel="Confidence" money={false} />
        <h4 className="small">Win rate by strategy score at entry</h4>
        <StatsTable rows={byScore} keyLabel="Score" money={false} />
      </div>
      <div>
        <h4 className="small">Forecast vs actual today ({fc.today?.length ?? 0} validated, {fc.failures_today ?? 0} missed)</h4>
        {!fc.today?.length ? <Empty>No forecast validated today yet (ORACLE records are written by the live app).</Empty> :
          <Table dense rows={[...fc.today].reverse()} cols={[
            { k: "t", label: "Issued", r: (r) => tIST(r.t) },
            { k: "i", label: "Index", r: (r) => r.index },
            { k: "e", label: "H", r: (r) => r.engine },
            { k: "f", label: "Forecast", r: (r) => r.forecast },
            { k: "a", label: "Actual", r: (r) => r.actual },
            { k: "ok", label: "", r: (r) => (r.ok ? <span className="pos">✔</span> : <span className="neg">✘</span>) },
            { k: "c", label: "Conf.", num: true, r: (r) => r.conf ?? "—" },
            { k: "er", label: "Error pts", num: true, r: (r) => fmt(r.error, 1) },
          ]} />}
      </div>
    </div>
  );
}

function Attribution({ at }: { at: any }) {
  if (at.status !== "OK") {
    return <>
      <p>Attribution needs <b>{at.need}</b> closed trades with an entry snapshot; <b>{at.n}</b> so far. Values stay hidden until then so a handful of trades cannot look like an edge.</p>
      {at.signals?.length ? <p className="small muted">Signals being recorded at every entry: {at.signals.map((s: any) => s.label).join(", ")}.</p> : null}
    </>;
  }
  const ok = at.signals.filter((s: any) => s.status === "OK");
  return (
    <div className="grid two">
      <Bars items={ok.slice(0, 14).map((s: any) => ({ label: s.label, value: s.corr_r, hint: `n ${s.n} · win% high ${s.wr_high} vs low ${s.wr_low}` }))} valueFmt={(v) => fmt(v, 2)} note="Correlation of the signal value at entry with the trade's R-multiple." />
      <Table dense rows={ok} cols={[
        { k: "l", label: "Signal", r: (r) => r.label },
        { k: "c", label: "Contribution", num: true, r: (r) => pct(r.contribution_pct) },
        { k: "w", label: "Mean (winners)", num: true, r: (r) => fmt(r.mean_winners, 2) },
        { k: "lz", label: "Mean (losers)", num: true, r: (r) => fmt(r.mean_losers, 2) },
        { k: "h", label: "Win% high / low", num: true, r: (r) => `${pct(r.wr_high, 0)} / ${pct(r.wr_low, 0)}` },
        { k: "n", label: "n", num: true },
      ]} />
    </div>
  );
}

function MfeMae({ m }: { m: any }) {
  if (!m?.n) return <Empty>No closed trades yet.</Empty>;
  return (
    <>
      <div className="jb-tiles four">
        <HeatTile label="Average MFE" value={`+${fmt(m.avg_mfe, 2)}`} sub="best move, per unit" />
        <HeatTile label="Average MAE" value={fmt(m.avg_mae, 2)} sub="worst move, per unit" />
        <HeatTile label="Captured profit" value={pct(m.captured_pct)} tone={m.captured_pct == null ? "none" : m.captured_pct >= 60 ? "good" : m.captured_pct >= 35 ? "mid" : "bad"} sub={`missed ${pct(m.missed_pct)}`} status={m.sample} />
        <HeatTile label="Warnings" value={`${m.gave_back_after_1r} / ${m.mae_beyond_1r}`} sub="gave back a 1R gain / went past 1R against" tone={m.gave_back_after_1r + m.mae_beyond_1r ? "mid" : "good"} />
      </div>
      <Table dense rows={[...(m.points ?? [])].reverse().slice(0, 12)} cols={[
        { k: "mfe", label: "MFE", num: true, r: (r) => `+${fmt(r.mfe, 2)}` }, { k: "mae", label: "MAE", num: true, r: (r) => fmt(r.mae, 2) },
        { k: "R", label: "1R", num: true, r: (r) => fmt(r.R, 2) }, { k: "eff", label: "Efficiency", num: true, r: (r) => (r.eff == null ? "—" : pct(100 * r.eff, 0)) },
        { k: "net", label: "Net", num: true, r: (r) => <span className={pnlCls(r.net)}>{inr(r.net)}</span> },
      ]} />
    </>
  );
}

function Execution({ x }: { x: any }) {
  if (!x?.n) return <Empty>No closed trades yet.</Empty>;
  return <dl className="jb-dl">
    <dt>Average entry slippage</dt><dd>{x.avg_slippage == null ? "—" : `${fmt(x.avg_slippage, 2)} per unit`}</dd>
    <dt>Average entry delay</dt><dd>{x.avg_entry_delay_s == null ? "—" : `${fmt(x.avg_entry_delay_s, 1)} s`}</dd>
    <dt>Average exit delay</dt><dd>{x.avg_exit_delay_s == null ? "—" : `${fmt(x.avg_exit_delay_s, 1)} s`}</dd>
    <dt>Average half-spread paid</dt><dd>{x.avg_half_spread == null ? "—" : `₹${fmt(x.avg_half_spread, 2)}`}</dd>
    <dt>Fill efficiency</dt><dd>{pct(x.fill_efficiency_pct)}</dd>
    <dt>Average costs per trade</dt><dd>{inr(x.avg_costs)} ({pct(x.cost_share_pct)} of gross moved)</dd>
  </dl>;
}

function Rolling({ rs }: { rs: any }) {
  const colors: Record<string, string> = { "30": "#60a5fa", "60": "#a78bfa", "120": "#f59e0b" };
  const ok = Object.entries(rs ?? {}).filter(([, v]: any) => v.status === "OK");
  if (!ok.length) return <Empty>Needs {Object.values(rs ?? {})[0] ? `${(Object.values(rs)[0] as any).need}` : "30"} closed trades for the first window ({(Object.values(rs ?? {})[0] as any)?.n ?? 0} so far).</Empty>;
  return <LineChart height={200} fullDay={false} xFmt={dtFmt} yFmt={(v) => fmt(v, 2)} zero aria="Rolling Sharpe"
    series={ok.map(([w, v]: any) => ({ name: `${w}-trade`, color: colors[w] ?? "#888", points: v.points, width: 1.6 }))} />;
}

function Psych({ p }: { p: any }) {
  if (p.status === "NOT ENTERED") return <Empty>No psychology entries for this period yet. Fill in the Daily check-in tab and each trade's review.</Empty>;
  return (
    <>
      <div className="jb-tiles four">
        <HeatTile label="Discipline" value={pct(p.discipline, 0)} tone={p.discipline == null ? "none" : p.discipline >= 90 ? "good" : p.discipline >= 75 ? "mid" : "bad"} />
        <HeatTile label="Rule adherence" value={pct(p.rule_adherence, 0)} tone={p.rule_adherence == null ? "none" : p.rule_adherence >= 90 ? "good" : p.rule_adherence >= 70 ? "mid" : "bad"} />
        <HeatTile label="Emotional stability" value={pct(p.emotional_stability, 0)} sub={`sleep ${safe(p.sleep)} · stress ${safe(p.stress)} · focus ${safe(p.focus)}`} />
        <HeatTile label="FOMO / revenge / impulsive" value={`${p.fomo} / ${p.revenge} / ${p.impulsive}`} tone={p.fomo + p.revenge + p.impulsive ? "bad" : "good"} sub={`${p.rule_violations} rule violations`} />
      </div>
      <Table dense rows={[{ k: "Followed plan", ...p.followed_plan }, { k: "Did not follow plan", ...p.off_plan }]} cols={[
        { k: "k", label: "" }, { k: "n", label: "Trades", num: true }, { k: "w", label: "Win %", num: true, r: (r) => pct(r.win_rate) },
        { k: "e", label: "Avg R", num: true, r: (r) => rFmt(r.expectancy_r) }, { k: "net", label: "Net", num: true, r: (r) => inr(r.net) },
      ]} />
      <StatsTable rows={p.by_emotion} keyLabel="Emotional state" />
    </>
  );
}

function SummaryTable({ rows, label }: { rows: any[]; label: string }) {
  if (!rows?.length) return <Empty>No closed trades yet.</Empty>;
  return <Table dense rows={rows} cols={[
    { k: "key", label }, { k: "n", label: "Trades", num: true }, { k: "w", label: "Won / lost", num: true, r: (r) => `${r.wins} / ${r.losses}` },
    { k: "wr", label: "Win %", num: true, r: (r) => pct(r.win_rate) }, { k: "net", label: "Net", num: true, r: (r) => <b className={pnlCls(r.net)}>{inr(r.net)}</b> },
    { k: "e", label: "Expectancy", num: true, r: (r) => rFmt(r.expectancy_r) }, { k: "pf", label: "PF", num: true, r: (r) => (r.profit_factor == null ? "—" : fmt(r.profit_factor, 2)) },
    { k: "lw", label: "Largest win", num: true, r: (r) => inr(r.largest_win) }, { k: "ll", label: "Largest loss", num: true, r: (r) => inr(r.largest_loss) },
  ]} />;
}

function MonthlyReport({ a }: { a: any }) {
  const best = (xs: any[]) => xs?.filter((x) => x.n).sort((p, q) => (q.net ?? 0) - (p.net ?? 0));
  const s = best(a.by_strategy), r = best(a.by_regime), h = best(a.by_hour);
  if (!s?.length) return null;
  const e5 = a.forecast?.engines?.["5M"];
  return <dl className="jb-dl">
    <dt>Best / worst strategy</dt><dd>{s[0].key} / {s[s.length - 1].key}</dd>
    <dt>Best / worst regime</dt><dd>{r[0]?.key} / {r[r.length - 1]?.key}</dd>
    <dt>Most profitable hour</dt><dd>{h?.[0]?.key ?? "—"}</dd>
    <dt>Forecast accuracy (5M)</dt><dd>{e5?.status === "OK" ? pct(e5.accuracy) : <StatusBadge s={e5?.status} />}</dd>
    <dt>Largest mistake</dt><dd>{a.kpi.largest_loss == null ? "—" : `largest loss ${inr(a.kpi.largest_loss)}`}</dd>
    <dt>Top improvement area</dt><dd>{a.mfe_mae?.missed_pct != null && a.mfe_mae.missed_pct > 40 ? `exits: ${pct(a.mfe_mae.missed_pct)} of the best moves were left` : a.psychology?.fomo + a.psychology?.revenge ? "discipline: FOMO / revenge trades marked" : "keep collecting trades"}</dd>
  </dl>;
}

/* ---------------------------------------------------------------- 3. Trade Review */
function TradeList({ trades, cur, pick, src }: { trades: any[]; cur: string | null; pick: (id: string) => void; src: Src }) {
  return (
    <Card title="Trades" className="jb-list">
      {!trades.length ? <Empty>No saved trades in "{SRC_LABEL[src]}" yet.</Empty> :
        <ul className="jb-tlist">{trades.map((x) => (
          <li key={x.trade_id} className={x.trade_id === cur ? "on" : ""}><button className="link" onClick={() => pick(x.trade_id)}>
            <span>{dIST(x.entry_ms)} {tIST(x.entry_ms)} · {x.underlying} {x.option_kind ?? ""}</span>
            <b className={pnlCls(x.net_pnl ?? x.open_pnl)}>{inr(x.net_pnl ?? x.open_pnl)}</b>
            <small>{x.setup ?? x.strategy_name} {x.grade && x.grade !== "Ungraded" ? `· ${x.grade}` : ""}{x.net_pnl == null ? ` · ${x.status}` : ""}</small>
          </button></li>))}</ul>}
    </Card>
  );
}

/** Advanced Charts › Trade Charts: the three charts of any saved trade, also after a restart (22 Dec 2026). */
export function SavedTradeCharts() {
  const [src, setSrc] = useState<Src>(() => (localStorage.getItem("qe.jb.src2") as Src) || "all");
  const [id, setId] = useState<string | null>(null);
  const { data: list, error: listErr } = usePoll<any>(`/api/jbook/trades?source=${src}&period=all`, 15000);
  const { data: cnt } = usePoll<any>("/api/jbook/counts", 30000);
  const trades: any[] = list?.trades ?? [];
  const cur = id && trades.some((x) => x.trade_id === id) ? id : trades[0]?.trade_id ?? null;
  const { data: t, error } = usePoll<any>(cur ? `/api/jbook/trade/${cur}` : "/api/jbook/reference", 10000);
  return (
    <div className="stack jb">
      <div className="card jb-head"><b>Payoff, P&L and ratchet of each paper trade</b><div className="jb-head-right"><SourcePicker src={src} setSrc={setSrc} counts={cnt?.counts} /><Badge kind="warn">PAPER ONLY</Badge></div></div>
      <div className="jb-review">
        <TradeList trades={trades} cur={cur} pick={setId} src={src} />
        {!t?.trade_id || t.trade_id !== cur ? <Card title="Trade charts"><Empty>{listErr || error ? `Unavailable: ${listErr || error}` : cur ? "Loading…" : list ? "No saved trade yet." : "Loading…"}</Empty></Card> :
          <Card title={`${dIST(t.entry_ms)} ${tIST(t.entry_ms)} · ${t.underlying} · ${t.legs?.join(" / ")}`} right={<Badge kind={t.net_pnl == null ? "info" : t.net_pnl >= 0 ? "ok" : "bad"}>{t.net_pnl == null ? t.status : `NET ${inr(t.net_pnl)}`}</Badge>}>
            <TradeCharts tr={t} />
          </Card>}
      </div>
    </div>
  );
}

function TradeReview({ src, id, setId }: { src: Src; id: string | null; setId: (s: string) => void }) {
  const { data: list } = usePoll<any>(`/api/jbook/trades?source=${src}&period=all`, 15000);
  const trades: any[] = list?.trades ?? [];
  const cur = id ?? trades[0]?.trade_id ?? null;
  const { data: t, error, reload } = usePoll<any>(cur ? `/api/jbook/trade/${cur}` : "/api/jbook/reference", 10000);
  return (
    <div className="jb-review">
      <TradeList trades={trades} cur={cur} pick={setId} src={src} />
      <div className="stack">
        {!cur ? <Card title="Trade review"><Empty>Pick a trade.</Empty></Card> :
          !t || !t.trade_id ? <Card title="Trade review"><Empty>{error ? `Unavailable: ${error}` : "Loading…"}</Empty></Card> :
            <TradeDeep t={t} reload={reload} />}
      </div>
    </div>
  );
}

function TradeDeep({ t, reload }: { t: any; reload: () => void }) {
  const s = t.entry_snapshot ?? {};
  const rv = t.review ?? {};
  const reg = s.regime ?? {}, mk = s.market ?? {}, leg = (s.legs ?? [])[0] ?? {};
  const rr = t.R && t.target != null ? (t.target - t.entry_value) / t.R : null;
  const ann = t.annotation ?? {};
  return (
    <>
      <Card title={<>Trade {t.trade_id.slice(0, 8)} · {t.underlying} · {t.setup}</>} right={<span className="jb-row">
        <Badge kind={t.net_pnl == null ? (t.status === "INTERRUPTED" ? "warn" : "info") : t.net_pnl >= 0 ? "ok" : "bad"}>{t.net_pnl == null ? (t.status ?? "OPEN") : `NET ${inr(t.net_pnl)}`}</Badge>
        {/* Manual exit beside NET (Manoj, 9 Dec 2026): only for an OPEN paper trade of the running session; it calls the
            same paper exit endpoint as Open Positions. Live execution stays locked. */}
        {t.status === "OPEN" && <ManualExitButton key={t.trade_id} tradeId={t.trade_id} status={t.status} onDone={reload} />}
        <Badge kind="muted">{t.source}</Badge>{t.grade !== "Ungraded" && <Badge kind="info">GRADE {t.grade}</Badge>}</span>}>
        {t.status === "INTERRUPTED" && <p className="jb-note">This trade was still open when the app stopped (restart or a new session). Shown with its last saved value; its open P&L of {inr(t.open_pnl)} is not counted as realised.</p>}
        <div className="jb-tiles six">
          <HeatTile label="Result" value={inr(t.net_pnl ?? t.open_pnl)} tone={toneSign(t.net_pnl ?? t.open_pnl)} sub={t.r_multiple == null ? "" : rFmt(t.r_multiple)} />
          <HeatTile label="Entry quality" value={rv.entry_quality == null ? "—" : `${rv.entry_quality}%`} tone={rv.entry_quality == null ? "none" : rv.entry_quality >= 75 ? "good" : rv.entry_quality >= 55 ? "mid" : "bad"} sub="v1 heuristic, uncalibrated" />
          <HeatTile label="Exit quality" value={rv.exit_quality == null ? "—" : `${rv.exit_quality}%`} tone={rv.exit_quality == null ? "none" : rv.exit_quality >= 60 ? "good" : rv.exit_quality >= 35 ? "mid" : "bad"} sub="share of the best move kept" />
          <HeatTile label="Management" value={rv.management == null ? "—" : `${rv.management}%`} tone={rv.management == null ? "none" : rv.management >= 70 ? "good" : rv.management >= 40 ? "mid" : "bad"} sub="1 − adverse move ÷ 1R" />
          <HeatTile label="Execution score" value={rv.execution_score == null ? "—" : `${rv.execution_score}%`} tone={rv.execution_score == null ? "none" : rv.execution_score >= 70 ? "good" : rv.execution_score >= 50 ? "mid" : "bad"} />
          <HeatTile label="Capture efficiency" value={t.efficiency == null ? "—" : pct(100 * t.efficiency, 0)} sub={`potential ${inr(t.potential_pnl)}`} />
        </div>
        <TradeCharts tr={t} />
        <h4 className="small">Ratchet history (each stop move and the P&L it locked)</h4>
        <RatchetSteps tr={t} />
      </Card>

      <div className="grid two">
        <Card title="Layer 1 · Trade identification">
          <dl className="jb-dl">
            <dt>Trade ID</dt><dd className="small">{t.trade_id}</dd>
            <dt>Date / day</dt><dd>{t.day} · {t.weekday}</dd>
            <dt>Time in / out</dt><dd>{tIST(t.entry_ms)} → {t.exit_ms ? tIST(t.exit_ms) : "open"}{t.held_min != null ? ` (${fmt(t.held_min, 1)} min)` : ""}</dd>
            <dt>Symbol / instrument</dt><dd>{t.underlying} · {t.option_kind ?? "—"} option{leg.strike ? ` · ${leg.strike} ${leg.kind}` : ""}</dd>
            <dt>Expiry</dt><dd>{leg.expiry ?? "—"}</dd>
            <dt>Position / legs</dt><dd>{t.direction > 0 ? "Bullish" : "Bearish"} · {t.legs?.join(" / ")}</dd>
            <dt>Quantity</dt><dd>{t.qty}{t.ordered_qty && t.ordered_qty !== t.qty ? ` of ${t.ordered_qty} ordered` : ""}</dd>
            <dt>Risk ₹ (1R)</dt><dd>{inr(t.risk_rupees)}</dd>
            <dt>Strategy / engine</dt><dd>{t.strategy_name ?? t.strategy_id} · {t.engine_id}{t.validation ? <span className="muted small"> · {t.validation}</span> : null}</dd>
          </dl>
        </Card>
        <Card title="Layer 2 · Market context at entry">
          {!s.version ? <Empty>No entry snapshot for this trade (taken before the 8 Dec build).</Empty> : <dl className="jb-dl">
            <dt>Market regime</dt><dd>{reg.name} · {reg.family} · {safe(reg.status)}</dd>
            <dt>Regime confidence</dt><dd>{reg.confidence == null ? "—" : `${fmt(100 * reg.confidence, 0)}% (${safe(reg.band)})`}</dd>
            <dt>Spot / VWAP</dt><dd>{fmt(mk.spot, 2)} / {fmt(mk.vwap, 2)}</dd>
            <dt>PCR</dt><dd>{mk.pcr == null ? "—" : fmt(mk.pcr, 2)}</dd>
            <dt>OI structure (futures)</dt><dd>{safe(mk.buildup).replace(/_/g, " ").toLowerCase()}</dd>
            <dt>Trend (5-min structure)</dt><dd>{safe(mk.structure_trend)}</dd>
            <dt>ADX · relative volume</dt><dd>{fmt(mk.adx, 1)} · {mk.rvol == null ? "—" : `${fmt(mk.rvol, 2)}×`}</dd>
            <dt>Liquidity</dt><dd>{safe(mk.liquidity)}</dd>
            <dt>Pre-market forecast</dt><dd>{t.daily?.premarket_forecast || <StatusBadge s="NOT ENTERED" />}</dd>
            <dt>Actual open · global cues</dt><dd>{t.daily?.actual_open || "—"} · {t.daily?.global_cues || "—"}</dd>
            <dt>VIX regime</dt><dd><StatusBadge s="NO SOURCE" title={s.no_source?.vix} /></dd>
            <dt>FII / DII activity</dt><dd><StatusBadge s="NO SOURCE" title={s.no_source?.fii_activity} /></dd>
            <dt>Sector leader</dt><dd><StatusBadge s="NO SOURCE" title={s.no_source?.sector_leader} /></dd>
          </dl>}
        </Card>

        <Card title="Layer 3 · Entry setup and checklist">
          {!s.checklist ? <Empty>No entry snapshot.</Empty> : <>
            <p>Strategy <b>{s.strategy?.strategy_name}</b> ({s.strategy?.structure}) · entry trigger {t.entry_trigger ?? "—"} · confidence score <b>{s.strategy?.score == null ? "—" : `${fmt(s.strategy.score, 0)}/100`}</b></p>
            <table className="jb-int"><tbody>{s.checklist.map((c: any) => (
              <tr key={c.key}><th>{c.label}</th><td>{c.status !== "OK" ? <StatusBadge s={c.status} /> : c.pass == null ? <span className="muted">no data</span> : c.pass ? <span className="pos">Yes</span> : <span className="neg">No</span>}</td>
                <td className="small muted">{c.value == null ? "" : String(c.value).replace(/_/g, " ").toLowerCase()}</td><td className="small muted">{c.rule}</td></tr>))}</tbody></table>
            {s.oracle && Object.keys(s.oracle).length ? <p className="small">ORACLE at entry: {Object.entries(s.oracle).map(([k, o]: any) => `${k} ${o.direction} (conf ${o.confidence})`).join(" · ")}</p> : <p className="small muted">No ORACLE validation forecast was available at entry.</p>}
          </>}
        </Card>
        <Card title="Layer 4 · Trade management">
          <dl className="jb-dl">
            <dt>Initial SL</dt><dd>{fmt(t.initial_stop, 2)} ({fmt(t.R, 2)} below entry)</dd>
            <dt>Target</dt><dd>{fmt(t.target, 2)} ({t.target != null ? fmt(t.target - t.entry_value, 2) : "—"} above entry)</dd>
            <dt>Planned R:R</dt><dd>{rr == null ? "—" : `1 : ${fmt(rr, 2)}`}</dd>
            <dt>Trailing stop used</dt><dd>{t.ratchet_steps?.length ? `Yes, ${t.ratchet_steps.length} ratchet step(s), final stop ${fmt(t.final_stop, 2)}` : "No (ratchet never activated)"}</dd>
            <dt>Scale in / out · hedge</dt><dd>{ann.scale_in || "—"} / {ann.scale_out || "—"} · {ann.hedge || "—"} <span className="muted small">(your entries)</span></dd>
            <dt>Max adverse (MAE)</dt><dd className="neg">{fmt(t.mae, 2)} per unit · {inr((t.mae ?? 0) * (t.qty ?? 0))}</dd>
            <dt>Max favourable (MFE)</dt><dd className="pos">+{fmt(t.mfe, 2)} per unit · {inr(t.potential_pnl)}</dd>
          </dl>
        </Card>

        <Card title="Layer 5 · Exit analysis">
          <dl className="jb-dl">
            <dt>Exit type</dt><dd>{reasonTxt(t.exit_reason)}</dd>
            <dt>Exit price</dt><dd>{t.exit_value == null ? "open" : fmt(t.exit_value, 2)}</dd>
            <dt>Gross P&L</dt><dd className={pnlCls(t.gross_pnl)}>{inr(t.gross_pnl)}</dd>
            <dt>Costs</dt><dd>{inr(t.costs)}{t.cost_detail ? <span className="muted small"> ({Object.entries(t.cost_detail).filter(([k, v]) => typeof v === "number" && k !== "total").map(([k, v]) => `${k.replace(/_/g, " ")} ${inr(v)}`).join(" · ")})</span> : null}</dd>
            <dt>Net P&L</dt><dd className={pnlCls(t.net_pnl)}><b>{inr(t.net_pnl)}</b></dd>
            <dt>R-multiple</dt><dd>{rFmt(t.r_multiple)}</dd>
            <dt>Slippage · delays</dt><dd>{t.entry_slippage == null ? "—" : fmt(t.entry_slippage, 2)} per unit · entry {safe(t.entry_delay_s)} s · exit {safe(t.exit_delay_s)} s</dd>
          </dl>
        </Card>
        <Card title="Option-specific metrics at entry">
          {!leg.instrument_id ? <Empty>No entry snapshot.</Empty> : <dl className="jb-dl">
            <dt>IV · IV Rank</dt><dd>{fmt(leg.iv, 2)} · {s.iv_rank?.status === "DERIVED" ? fmt(s.iv_rank.iv_rank, 0) : <StatusBadge s="NOT COMPUTED" title={s.iv_rank?.why} />}</dd>
            <dt>Delta · Gamma</dt><dd>{fmt(leg.delta, 3)} · {fmt(leg.gamma, 4)}</dd>
            <dt>Theta · Vega</dt><dd>{fmt(leg.theta, 2)} · {fmt(leg.vega, 2)} <span className="muted small">({leg.greeks_source ?? "—"})</span></dd>
            <dt>OI · volume</dt><dd>{leg.oi == null ? "—" : fmt(leg.oi, 0)} · {leg.volume == null ? "—" : fmt(leg.volume, 0)}</dd>
            <dt>Bid / ask at decision</dt><dd>{fmt(leg.ref_bid, 2)} / {fmt(leg.ref_ask, 2)} (spread {s.spread_at_decision?.pct == null ? "—" : `${fmt(s.spread_at_decision.pct, 2)}%`})</dd>
            <dt>Max pain · ATM IV</dt><dd>{fmt(mk.max_pain, 0)} · {fmt(mk.atm_iv, 2)}</dd>
            <dt>GEX / DEX / VEX</dt><dd className="muted small">not stored per trade (ESTIMATED, never a trade driver)</dd>
          </dl>}
        </Card>

        <Card title="Trade review" right={<Badge kind="muted">{rv.label}</Badge>}>
          <h4 className="small pos">Strengths</h4>
          {rv.strengths?.length ? <ul className="jb-say">{rv.strengths.map((x: string, i: number) => <li key={i}>✔ {x}</li>)}</ul> : <p className="small muted">None found from the recorded facts.</p>}
          <h4 className="small neg">Weaknesses</h4>
          {rv.weaknesses?.length ? <ul className="jb-say">{rv.weaknesses.map((x: string, i: number) => <li key={i}>✘ {x}</li>)}</ul> : <p className="small muted">None found from the recorded facts.</p>}
          <dl className="jb-dl">
            <dt>Potential profit (MFE × qty)</dt><dd>{inr(rv.potential)}</dd>
            <dt>Actual gross</dt><dd>{inr(rv.actual)}</dd>
            <dt>Improvement opportunity</dt><dd>{rv.improvement_pct == null ? "—" : `+${rv.improvement_pct}%`}</dd>
          </dl>
          <p className="small muted">Built only from this trade's numbers and your entries; it is a checklist, not a model.</p>
        </Card>
        <Card title="Signal scores at entry (attribution data)">
          <SignalList s={s} />
        </Card>
      </div>
      <Annotate t={t} reload={reload} />
      <Shots t={t} reload={reload} />
    </>
  );
}

function SignalList({ s }: { s: any }) {
  const sub = s.strategy?.sub_scores ?? {};
  const feats = s.features ?? {};
  if (!Object.keys(sub).length && !Object.keys(feats).length) return <Empty>No signal scores recorded.</Empty>;
  return <>
    {Object.keys(sub).length > 0 && <Bars items={Object.entries(sub).map(([k, v]: any) => ({ label: k.replace(/_/g, " "), value: v }))} max={1} valueFmt={(v) => fmt(v, 2)} note="Strategy sub-scores (0 to 1)." />}
    <Bars items={Object.entries(feats).filter(([, v]) => v != null).map(([k, v]: any) => ({ label: k.replace(/_/g, " "), value: v }))} max={10} valueFmt={(v) => fmt(v, 1)} note="Feature evidence (−10 bearish to +10 bullish)." />
  </>;
}

function Annotate({ t, reload }: { t: any; reload: () => void }) {
  const [f, setF] = useState<Record<string, any>>(t.annotation ?? {});
  const [msg, setMsg] = useState("");
  useEffect(() => { setF(t.annotation ?? {}); setMsg(""); }, [t.trade_id]);
  const set = (k: string, v: any) => setF((x) => ({ ...x, [k]: v }));
  const yn = (k: string, label: string) => (
    <label className="jb-yn"><span>{label}</span>
      <select value={f[k] ?? ""} onChange={(e) => set(k, e.target.value)}><option value="">—</option><option value="Y">Yes</option><option value="N">No</option></select></label>
  );
  const save = async () => {
    try { await post(`/api/jbook/trade/${t.trade_id}/annotate`, { fields: f }); setMsg("Saved."); reload(); } catch (e: any) { setMsg(`Not saved: ${e.message ?? e}`); }
  };
  return (
    <Card title="Your review: grade, setup, psychology, notes" right={<span className="small muted">saved to journal/annotations.csv</span>}>
      <div className="jb-form">
        <label><span>Grade</span><select value={f.grade ?? ""} onChange={(e) => set("grade", e.target.value)}>
          <option value="">—</option>{["A+", "A", "B", "C", "D", "F"].map((g) => <option key={g}>{g}</option>)}</select>
          <small>A+ perfect setup + execution · A good setup · B minor mistakes · C significant mistakes · D emotional · F rule violation</small></label>
        <label><span>Setup name</span><input list="jb-setups" value={f.setup_tag ?? ""} onChange={(e) => set("setup_tag", e.target.value)} placeholder={t.strategy_name} />
          <datalist id="jb-setups">{["ATM Gamma Scalping", "VWAP Pullback", "Opening Range Breakout", "Volume Explosion", "Option Chain Breakout", "Market Regime Trend Following"].map((x) => <option key={x} value={x} />)}</datalist></label>
        <label><span>Emotional state</span><select value={f.emotional_state ?? ""} onChange={(e) => set("emotional_state", e.target.value)}>
          <option value="">—</option>{["Calm", "Confident", "Fearful", "Greedy", "Anxious", "Frustrated", "Bored"].map((x) => <option key={x}>{x}</option>)}</select></label>
        <label><span>Confidence (1-10)</span><input type="number" min={1} max={10} value={f.confidence ?? ""} onChange={(e) => set("confidence", e.target.value)} /></label>
        {yn("followed_plan", "Followed plan?")}{yn("revenge", "Revenge trade?")}{yn("fomo", "FOMO?")}{yn("impulsive", "Impulsive?")}
        {yn("rule_violation", "Rule violation?")}{yn("scale_in", "Scaled in?")}{yn("scale_out", "Scaled out?")}{yn("hedge", "Hedge used?")}
        <label className="wide"><span>Mistakes</span><textarea rows={2} value={f.mistakes ?? ""} onChange={(e) => set("mistakes", e.target.value)} /></label>
        <label className="wide"><span>Lesson</span><textarea rows={2} value={f.lesson ?? ""} onChange={(e) => set("lesson", e.target.value)} /></label>
        <label className="wide"><span>Notes</span><textarea rows={2} value={f.notes ?? ""} onChange={(e) => set("notes", e.target.value)} /></label>
      </div>
      <p><button onClick={save}>Save review</button> <span className="small">{msg}</span></p>
    </Card>
  );
}

const SHOT_LABEL: Record<string, string> = { entry_chart: "Entry chart (before entry)", exit_chart: "Exit chart (after exit)", option_chain: "Option chain snapshot", regime: "Regime / dashboard snapshot", forecast: "Forecast snapshot", other: "Other" };
function Shots({ t, reload }: { t: any; reload: () => void }) {
  const [msg, setMsg] = useState("");
  const have: Record<string, any> = useMemo(() => Object.fromEntries((t.shots ?? []).map((s: any) => [s.kind, s])), [t.shots]);
  const upload = (kind: string, file?: File | null) => {
    if (!file) return;
    if (file.size > 8 * 1024 * 1024) { setMsg("Image is larger than 8 MB."); return; }
    const rd = new FileReader();
    rd.onload = async () => {
      try { await post(`/api/jbook/trade/${t.trade_id}/shot`, { kind, data_url: rd.result }); setMsg("Uploaded."); reload(); } catch (e: any) { setMsg(`Not uploaded: ${e.message ?? e}`); }
    };
    rd.readAsDataURL(file);
  };
  return (
    <Card title="Screenshots" right={<span className="small muted">saved to journal/screenshots/</span>}>
      <p className="small muted">The three charts above are drawn by the app from the trade's own saved data. Add your own screenshots here; paste a file or pick one.</p>
      <div className="jb-shots">{Object.entries(SHOT_LABEL).map(([k, label]) => (
        <div key={k} className="jb-shot">
          <b className="small">{label}</b>
          {have[k] ? <a href={`/api/jbook/shot/${t.trade_id}/${have[k].file}`} target="_blank" rel="noreferrer"><img src={`/api/jbook/shot/${t.trade_id}/${have[k].file}?v=${have[k].bytes}`} alt={label} /></a> : <div className="jb-noshot">none</div>}
          <input type="file" accept="image/png,image/jpeg,image/webp" onChange={(e) => upload(k, e.target.files?.[0])} />
        </div>))}</div>
      {msg && <p className="small">{msg}</p>}
    </Card>
  );
}

/* ---------------------------------------------------------------- daily check-in */
function DailyCheckIn() {
  const today = new Date().toLocaleDateString("en-CA", { timeZone: "Asia/Kolkata" });
  const [day, setDay] = useState(today);
  const { data } = usePoll<any>(`/api/jbook/daily/${day}`, 60000);
  const [f, setF] = useState<Record<string, any>>({});
  const [msg, setMsg] = useState("");
  useEffect(() => { if (data) setF(data); }, [data, day]);
  const set = (k: string, v: any) => setF((x) => ({ ...x, [k]: v }));
  const scale = (k: string, label: string, hint: string) => (
    <label><span>{label} (1-5)</span>
      <span className="seg">{[1, 2, 3, 4, 5].map((n) => <button key={n} className={String(f[k]) === String(n) ? "on" : ""} onClick={() => set(k, n)}>{n}</button>)}</span>
      <small>{hint}</small></label>
  );
  const save = async () => { try { await post(`/api/jbook/daily/${day}`, { fields: f }); setMsg("Saved."); } catch (e: any) { setMsg(`Not saved: ${e.message ?? e}`); } };
  return (
    <div className="grid two">
      <Card title="Daily check-in" right={<input type="date" value={day} onChange={(e) => setDay(e.target.value)} />}>
        <div className="jb-form">
          {scale("sleep", "Sleep quality", "1 poor · 5 excellent")}
          {scale("stress", "Stress level", "1 calm · 5 very stressed")}
          {scale("focus", "Focus", "1 distracted · 5 sharp")}
          <label><span>Pre-market forecast</span><select value={f.premarket_forecast ?? ""} onChange={(e) => set("premarket_forecast", e.target.value)}><option value="">—</option>{["Bullish", "Bearish", "Neutral", "Volatile"].map((x) => <option key={x}>{x}</option>)}</select></label>
          <label><span>Actual open</span><select value={f.actual_open ?? ""} onChange={(e) => set("actual_open", e.target.value)}><option value="">—</option>{["Gap up", "Gap down", "Flat"].map((x) => <option key={x}>{x}</option>)}</select></label>
          <label><span>Global cues</span><select value={f.global_cues ?? ""} onChange={(e) => set("global_cues", e.target.value)}><option value="">—</option>{["Positive", "Negative", "Mixed"].map((x) => <option key={x}>{x}</option>)}</select></label>
          <label className="wide"><span>Notes / plan for the day</span><textarea rows={4} value={f.notes ?? ""} onChange={(e) => set("notes", e.target.value)} /></label>
        </div>
        <p><button onClick={save}>Save check-in</button> <span className="small">{msg}</span></p>
      </Card>
      <Card title="Why this matters">
        <Say lines={["Your sleep, stress and focus feed the Psychology panels (emotional stability = mean of sleep ÷ 5, focus ÷ 5 and (6 − stress) ÷ 5).",
          "Pre-market forecast, actual open and global cues are shown in each trade's market context; the app has no source for them, so they come only from you.",
          "Saved to journal/daily.csv in the data folder; nothing is filled in for days you skip."]} />
      </Card>
    </div>
  );
}

/* ---------------------------------------------------------------- formulas and schema */
function Formulas() {
  const { data } = usePoll<any>("/api/jbook/reference", 600000);
  if (!data) return <Card title="Formulas"><Empty>Loading…</Empty></Card>;
  const groups = Array.from(new Set((data.formulas ?? []).map((f: any) => f.group))) as string[];
  return (
    <div className="grid two">
      {groups.map((g) => (
        <Card key={g} title={`${g} formulas`}>
          <Table dense rows={data.formulas.filter((f: any) => f.group === g)} cols={[
            { k: "name", label: "Metric", r: (r) => <b>{r.name}</b> },
            { k: "formula", label: "Formula", r: (r) => <><code className="jb-code">{r.formula}</code>{r.note && <div className="small muted">{r.note}</div>}</> },
            { k: "min", label: "Min sample", r: (r) => (r.min_sample == null ? "—" : r.min_sample) },
            { k: "src", label: "Source", r: (r) => <span className="small">{r.source}</span> },
          ]} />
        </Card>
      ))}
      <Card title="Status labels" className="span2">
        <dl className="jb-dl">
          <dt><StatusBadge s="SMALL SAMPLE" /></dt><dd>Computed from real trades, but fewer than {data.min?.reliable}: a description, not proof of an edge.</dd>
          <dt><StatusBadge s="INSUFFICIENT SAMPLE" /></dt><dd>Value withheld until the minimum sample exists (Sharpe/Sortino {data.min?.ratio_days} days, Calmar {data.min?.calmar_days} days, attribution {data.min?.attribution} trades, forecast accuracy {data.min?.forecast} validated forecasts per horizon).</dd>
          <dt><StatusBadge s="NOT ENTERED" /></dt><dd>A manual field you have not filled in.</dd>
          <dt><StatusBadge s="NO SOURCE" /></dt><dd>The app has no data source for it: {data.no_source?.map((x: any) => x.field).join(", ")}.</dd>
          <dt><StatusBadge s="NOT COMPUTED" /></dt><dd>No model or ground truth exists yet (e.g. regime detection accuracy, POP).</dd>
        </dl>
      </Card>
    </div>
  );
}

function Schema() {
  const { data } = usePoll<any>("/api/jbook/reference", 600000);
  if (!data) return <Card title="Schema"><Empty>Loading…</Empty></Card>;
  const sc = data.schema;
  return (
    <div className="grid two">
      <Card title="Journal storage" className="span2">
        <p>{sc.storage}</p>
        <p className="small">Folder on this PC: <code>{data.folder}</code></p>
        <Table dense rows={sc.files} cols={[
          { k: "name", label: "File", r: (r) => <code>{r.name}</code> }, { k: "kind", label: "Kind" }, { k: "key", label: "Key" },
          { k: "c", label: "Columns / contents", r: (r) => <span className="small">{r.columns ? r.columns.join(", ") : ""}{r.about ? <div className="muted">{r.about}</div> : null}</span> },
        ]} />
      </Card>
      <Card title="Same tables as PostgreSQL (reference)"><pre className="jb-pre">{sc.postgres}</pre></Card>
      <Card title="Fields with no data source">
        <Table dense rows={data.no_source} cols={[{ k: "field", label: "Field" }, { k: "why", label: "Why", r: (r) => <span className="small">{r.why}</span> }]} />
        <h4 className="small">Regime families (code → family)</h4>
        <p className="small">{Object.entries(sc.regime_families).map(([k, v]) => `${k}: ${v}`).join(" · ")}</p>
      </Card>
    </div>
  );
}
