/* 06 · Trading (Manoj, 9 Dec 2026): 12 sub-tabs consolidated into five.
 *   Live Desk              what is open and how the session is doing right now (the only real-time health check)
 *   Orders & Fills         every paper order with its fills, slippage and quote age (one ledger, one set of KPIs)
 *   Entry & Exit Decisions why the engine entered, was rejected or found no setup; exits and ratchet as a timeline
 *   Trading Journal        the saved history (jbook.tsx, unchanged features)
 *   Reconciliation         independent checks of each trade against its saved fills, and of the session total
 * Each sub-tab also draws the trade charts that fit it (Manoj, 23 Dec 2026): Live Desk all three, Orders & Fills the
 *   entry/exit prices and P&L, Decisions the payoff (why enter) and ratchet (why exit), Reconciliation the P&L to net.
 * Orders & Fills, Decisions and Reconciliation read what the app saves to the journal folder, so they still show earlier
 * runs after a restart. Anything with no source says so. Paper trading only; live execution stays locked. */
import React, { useEffect, useMemo, useState } from "react";
import { fmt, inr, istTime, usePoll } from "./api";
import { Bars, Columns, LineChart, timeFmt, timeFmtS } from "./charts";
import { HeatTile, SourcePicker, Src, StatusBadge, Tone, toneSign } from "./jbook";
import { UNDERLYINGS } from "./pages";
import { TradeChartsById, TradeChartsCard } from "./tradecharts";
import { Badge, Card, Empty, reasonText } from "./ui";
import { PnlChart, PositionRow, RealtimeCheck } from "./views";

type Go = (section: string, item: string) => void;
const NAME: Record<string, string> = { NIFTY: "NIFTY", BANKNIFTY: "BANK NIFTY" };
const nm = (u?: string) => (u ? NAME[u] ?? u : "—");
const pnlCls = (v?: number | null) => (v == null ? undefined : v > 0 ? "pos" : v < 0 ? "neg" : undefined);
const sec = (ms?: number | null) => (ms == null ? "—" : `${fmt(ms / 1000, 1)} s`);
const pct = (v?: number | null, d = 0) => (v == null ? "—" : `${fmt(v * 100, d)}%`);
const iid = (s?: string) => (s ?? "").replace(/^NSE_OPT_/, "").replace(/_/g, " ");
const dLabel = (d: string) => new Date(`${d}T12:00:00+05:30`).toLocaleDateString("en-IN", { timeZone: "Asia/Kolkata", weekday: "short", day: "2-digit", month: "short" });
const reasonTxt = (r?: string | null) => (r ? r.replace(/^EXIT_/, "").replace(/_/g, " ").toLowerCase() : "—");

/** Source (Live paper / Replays / All) is shared with the Trading Journal. */
function useSrc(): [Src, (s: Src) => void] {
  const [src, setSrc] = useState<Src>(() => (localStorage.getItem("qe.jb.src2") as Src) || "all");
  useEffect(() => { try { localStorage.setItem("qe.jb.src2", src); } catch { /* private mode */ } }, [src]);
  return [src, setSrc];
}

/** Opens a trade in Trading › Trading Journal › Trade Review. */
export function openInJournal(go: Go, tradeId: string) {
  try { localStorage.setItem("qe.jb.open", tradeId); localStorage.setItem("qe.jb.tab", "Trade Review"); } catch { /* ignore */ }
  go("trading", "Trading Journal");
}

const STATUS_TONE: Record<string, Tone> = { MATCHED: "good", MISMATCH: "bad", OPEN: "info", INTERRUPTED: "mid", INCOMPLETE: "mid", "NOT CHECKABLE": "none", PASS: "good", FAIL: "bad" };
const STATUS_KIND: Record<string, string> = { MATCHED: "ok", PASS: "ok", MISMATCH: "bad", FAIL: "bad", OPEN: "info", INTERRUPTED: "warn", INCOMPLETE: "warn", "NOT CHECKABLE": "muted", "NOT APPLICABLE": "muted" };
const RBadge = ({ s, title }: { s?: string | null; title?: string }) => (s ? <Badge kind={STATUS_KIND[s] ?? "muted"} title={title}>{s}</Badge> : <span className="muted">—</span>);

function Head({ title, children }: { title: string; children?: React.ReactNode }) {
  return (
    <div className="card td-head">
      <b>{title}</b>
      <span className="td-head-right">{children}<Badge kind="warn">PAPER ONLY · LIVE EXECUTION LOCKED</Badge></span>
    </div>
  );
}

function DayPicker({ day, days, setDay }: { day?: string; days?: string[]; setDay: (d: string) => void }) {
  if (!days?.length) return null;
  return (
    <select value={day} onChange={(e) => setDay(e.target.value)} aria-label="Day">
      {days.map((d) => <option key={d} value={d}>{dLabel(d)}</option>)}
    </select>
  );
}

/* =========================================================================== 01 LIVE DESK */
export function LiveDesk({ st, go }: { st: any; go: Go }) {
  const { data: ex, error } = usePoll<any>("/api/execution", 2000);
  const { data: sg } = usePoll<any>("/api/strategy", 5000);
  const { data: feed } = usePoll<any>("/api/feed", 3000);
  const { data: mk } = usePoll<any>("/api/market/status/all", 15000);
  const { data: rec } = usePoll<any>("/api/jbook/reconciliation?source=all&period=today", 15000);
  const [showRt, setShowRt] = useState(false);
  const [chart, setChart] = useState<string | null>(null);
  if (!ex) return <Card title="Live Desk"><Empty>{error ?? "Loading…"}</Empty></Card>;
  const run = st?.run ?? {};
  const pos: any[] = ex.positions ?? [];
  const open = pos.filter((p) => p.status !== "CLOSED");
  const last = ex.pnl_series?.[ex.pnl_series.length - 1];
  const lim = st?.risk_limits ?? {}, rb = st?.risk ?? {};
  const openPrem = open.reduce((a, p) => a + (p.entry_value ?? 0) * (p.legs?.[0]?.qty ?? 0), 0);
  const use = {
    daily: lim.daily ? Math.max(0, -(rb.realised_today ?? 0)) / lim.daily : null,
    prem: lim.premium_at_risk ? openPrem / lim.premium_at_risk : null,
    pos: st?.max_positions ? open.length / st.max_positions : null,
  };
  const usage = Math.max(...[use.daily, use.prem, use.pos].map((x) => x ?? 0));
  const fo = (mk?.segments ?? []).find((s: any) => s.segment === "NSE_EQUITY_DERIVATIVES");
  const age = feed?.last_data_age_s;
  const rt = ex.realtime;
  const health = !rt ? "UNAVAILABLE" : rt.ok ? "PASS" : "FAIL";
  const recBy: Record<string, any> = Object.fromEntries((rec?.trades ?? []).map((t: any) => [t.trade_id, t]));
  // Closed today = this session's closed positions, with each one's reconciliation status when it is saved.
  const closedToday = pos.filter((p) => p.status === "CLOSED").map((p) => ({
    trade_id: p.trade_id, underlying: p.underlying, strategy: `${p.strategy_id} · ${p.engine_id}`, opened_ms: p.opened_ms,
    closed_ms: p.closed_ms ?? p.last_value_ms, net_pnl: recBy[p.trade_id]?.net_pnl ?? null, exit_reason: p.exit_reason,
  })).sort((a, b) => (b.opened_ms ?? 0) - (a.opened_ms ?? 0));
  const interrupted = (rec?.trades ?? []).filter((t: any) => t.status === "INTERRUPTED");
  return (
    <div className="stack td">
      <Head title="Live Desk" />
      <div className="card">
        <div className="jb-tiles td-ten">
          <HeatTile label="Market (F&O)" value={fo?.status ?? "—"} sub={fo?.session_name} tone={fo?.status === "OPEN" ? "good" : fo ? "none" : "none"} status={fo ? null : "NO SOURCE"} />
          <HeatTile label="Data mode" value={run.mode === "live" ? "LIVE" : run.mode === "replay" ? "REPLAY" : run.mode === "simulate" ? "SIMULATED" : "NONE"} sub={run.label} tone={run.mode === "live" ? "good" : run.mode ? "info" : "none"} />
          <HeatTile label="Feed age" value={age == null ? "—" : `${fmt(age, 0)} s`} sub={feed?.last_data_ms ? `last ${istTime(feed.last_data_ms)} IST` : "no data yet"} tone={age == null ? "none" : age <= 10 ? "good" : age <= 30 ? "mid" : "bad"} title="Seconds since the last record reached the engine (actual timestamps)" />
          <HeatTile label="Execution" value={st?.live_lock === "ENGAGED" ? "PAPER ONLY" : "CHECK"} sub="live execution locked" tone={st?.live_lock === "ENGAGED" ? "good" : "bad"} />
          <HeatTile label="Open positions" value={`${open.length} / ${st?.max_positions ?? "—"}`} tone={open.length ? "info" : "none"} />
          <HeatTile label="Realised today" value={inr(last?.realised ?? rb.realised_today)} tone={toneSign(last?.realised ?? rb.realised_today)} />
          <HeatTile label="Open P&L" value={inr(last?.unrealised)} tone={last?.unrealised ? toneSign(last.unrealised) : "none"} sub="at the executable bid" />
          <HeatTile label="Net session P&L" value={inr(last?.total)} tone={toneSign(last?.total)} sub="realised + open" />
          <HeatTile label="Risk usage" value={pct(usage)} sub="highest of daily loss, premium, positions" tone={usage >= 0.8 ? "bad" : usage >= 0.5 ? "mid" : "good"} />
          <div onClick={() => setShowRt(!showRt)} style={{ cursor: "pointer" }} title="Click for the detail">
            <HeatTile label="Real-time health" value={health} sub={rt ? `quotes ≤ ${rt.limit_ms / 1000} s · detail ${showRt ? "▲" : "▼"}` : "no paper fills or positions yet"} tone={health === "PASS" ? "good" : health === "FAIL" ? "bad" : "none"} />
          </div>
        </div>
      </div>
      {showRt && <div className="grid two"><RealtimeCheck rt={rt} /></div>}

      <div className="g12">
        <Card title="Session P&L (realised, open, total; marked every 10 s)" className="c8"><PnlChart series={ex.pnl_series ?? []} /></Card>
        <Card title="Risk consumption against limits" className="c4">
          <Bars max={1} valueFmt={(v) => `${fmt(v * 100, 0)}%`} items={[
            { label: `Daily loss (limit ${inr(lim.daily)})`, value: use.daily, hint: `realised ${inr(rb.realised_today)}` },
            { label: `Premium at risk (cap ${inr(lim.premium_at_risk)})`, value: use.prem, hint: `open premium ${inr(openPrem)}` },
            { label: `Open positions (max ${st?.max_positions ?? "—"})`, value: use.pos },
          ]} />
          <p className="small"><b>Margin consumption</b> <StatusBadge s="NO SOURCE" title="Paper mode does not call DhanHQ account or margin APIs" /> <span className="muted">Paper mode does not call DhanHQ account or margin APIs, so it is not shown as 0.</span></p>
          <p className="small muted">Risk use is the share of each limit in use, not an actual loss. Paper capital {inr(rb.capital)} · 1R per trade {inr(lim.R_trade)}.</p>
        </Card>
      </div>

      <div className="g12">
        {UNDERLYINGS.map((u) => <Proposal key={u} u={u} sg={sg} />)}
      </div>

      <Card title={`Open positions (${open.length})`}>
        {!open.length ? <Empty>No open paper positions. NO TRADE is a valid outcome.</Empty> : open.map((p) => <PositionRow key={p.position_id} p={p} />)}
        {interrupted.length > 0 && <div className="jb-note small">
          {interrupted.length} trade(s) were still open when the app stopped: {interrupted.map((t: any) => `${nm(t.underlying)} ${t.strategy} (${t.entry_ist?.slice(11, 16) ?? ""})`).join(" · ")}.
          They show their last saved value in the Trading Journal as INTERRUPTED. The engine does not take them over after a restart.
        </div>}
      </Card>

      <div id="td-live-charts"><TradeChartsCard title="Trade charts · ratchet, P&L and payoff" sel={chart} onSel={setChart} empty="No paper trade in this session yet."
        trades={[...open.map((p) => ({ trade_id: p.trade_id, label: `${istTime(p.opened_ms).slice(0, 5)} ${nm(p.underlying)} ${p.strategy_id}`, status: p.status })),
          ...closedToday.map((t: any) => ({ trade_id: t.trade_id, label: `${istTime(t.opened_ms).slice(0, 5)} ${nm(t.underlying)} ${t.strategy.split(" ")[0]}`, pnl: t.net_pnl, status: "CLOSED" }))]} /></div>

      <Card title={`Closed today (${closedToday.length})`} right={<span className="small muted">session summary · full history in Trading Journal</span>}>
        {!closedToday.length ? <Empty>No closed paper trades today.</Empty> :
          <div className="table-wrap"><table className="dense"><thead><tr>
            <th>Time</th><th>Trade</th><th>Instrument</th><th>Strategy</th><th className="num">Net P&L</th><th>Exit reason</th><th>Reconciliation</th><th></th>
          </tr></thead><tbody>{closedToday.map((t: any) => (
            <tr key={t.trade_id}>
              <td>{istTime(t.opened_ms).slice(0, 5)}–{t.closed_ms ? istTime(t.closed_ms).slice(0, 5) : "…"}</td>
              <td><code className="small">{String(t.trade_id).slice(0, 8)}</code></td>
              <td>{nm(t.underlying)}</td><td>{t.strategy}</td>
              <td className={`num ${pnlCls(t.net_pnl)}`}>{t.net_pnl == null ? <span className="muted small">see journal</span> : inr(t.net_pnl)}</td>
              <td>{reasonTxt(t.exit_reason)}</td>
              <td>{recBy[t.trade_id] ? <RBadge s={recBy[t.trade_id].overall} title={recBy[t.trade_id].failure_reason} /> : <span className="small muted" title="Simulated sessions are never saved to the journal">not saved{run.mode === "simulate" ? " (simulated)" : ""}</span>}</td>
              <td><button className="link" onClick={() => { setChart(t.trade_id); document.getElementById("td-live-charts")?.scrollIntoView({ behavior: "smooth", block: "center" }); }}>Charts</button>
                {recBy[t.trade_id] && <> · <button className="link" onClick={() => openInJournal(go, t.trade_id)}>Review</button></>}</td>
            </tr>))}</tbody></table></div>}
      </Card>
    </div>
  );
}

function Proposal({ u, sg }: { u: string; sg: any }) {
  const sel = (sg?.selections ?? []).find((s: any) => s.underlying === u);
  const cands: any[] = sg?.candidates?.[u] ?? [];
  const best = cands.find((c) => c.candidate_id === sel?.best);
  const e = best?.economics ?? {};
  const rr = e.net_rr ?? (e.target_premium != null && e.entry_ref != null && e.initial_stop_premium != null && e.entry_ref !== e.initial_stop_premium
    ? (e.target_premium - e.entry_ref) / (e.entry_ref - e.initial_stop_premium) : null);
  const dec = sel?.decision ?? "—";
  return (
    <Card title={`${nm(u)} · engine proposal`} className="c6" right={<Badge kind={dec === "SELECTED" ? "ok" : dec === "NO_TRADE" ? "muted" : "warn"} title="A proposal is not an order">{dec.replace(/_/g, " ")}</Badge>}>
      {!sel ? <Empty>No 5-minute decision yet for {nm(u)}.</Empty> : <div className="kv small">
        <div><span>Market regime</span><b>{sel.regime_name ?? "—"}</b></div>
        <div><span>Decision time</span><b>{istTime(sel.ts_ms)} IST · {sel.n_candidates ?? 0} candidates, {sel.n_passing ?? 0} passed</b></div>
        {best ? <>
          <div><span>Strategy</span><b>{best.strategy_id} {best.strategy_name}</b></div>
          <div><span>Direction · legs</span><b>{best.direction > 0 ? "Bullish" : best.direction < 0 ? "Bearish" : "Neutral"} · {(best.legs ?? []).map((l: any) => `${l.side} ${fmt(l.strike, 0)} ${l.kind}`).join(" / ")}</b></div>
          <div><span>Entry · qty</span><b>{fmt(e.entry_ref, 2)} · {fmt(e.qty, 0)}</b></div>
          <div><span>Stop · target</span><b>{fmt(e.initial_stop_premium ?? best.design?.initial_stop_premium, 2)} · {fmt(e.target_premium ?? best.design?.target_premium, 2)}</b></div>
          <div><span>Expected R:R (net)</span><b>{rr == null ? "—" : `1 : ${fmt(rr, 2)}`}</b></div>
          <div><span>Risk check</span><b className={best.gates?.RISK_FIT?.pass ? "pos" : "neg"}>{best.gates?.RISK_FIT ? (best.gates.RISK_FIT.pass ? "within limits" : reasonText(best.gates.RISK_FIT.code)) : "—"}</b></div>
          <div><span>Score</span><b>{best.score == null ? "—" : fmt(best.score, 0)}</b></div>
          <div><span>State</span><b>{String(best.state ?? "").replace(/_/g, " ").toLowerCase()}</b></div>
        </> : <div><span>NO TRADE because</span><b>{(sel.no_trade_reasons ?? []).map(reasonText).join("; ") || "no candidate passed"}</b></div>}
      </div>}
      <p className="small muted">A proposal is what the engine would do. It becomes a paper order only after entry validation, risk approval and supervisor authorisation (see Entry &amp; Exit Decisions), and a trade only when it fills (see Orders &amp; Fills).</p>
    </Card>
  );
}

/* =========================================================================== 02 ORDERS & FILLS */
export function OrdersFills() {
  const [src, setSrc] = useSrc();
  const [day, setDay] = useState<string | undefined>();
  const { data: d, error } = usePoll<any>(`/api/trading/orders?source=${src}${day ? `&day=${day}` : ""}`, 5000);
  const { data: cnt } = usePoll<any>("/api/jbook/counts", 30000);
  const [openO, setOpenO] = useState<Record<string, boolean>>({});
  const [q, setQ] = useState("");
  const fills: any[] = useMemo(() => (d?.orders ?? []).flatMap((o: any) => o.fills).sort((a: any, b: any) => (a.fill_ms ?? 0) - (b.fill_ms ?? 0)), [d]);
  const k = d?.kpi ?? {};
  const orders: any[] = (d?.orders ?? []).filter((o: any) => !q || `${o.order_id} ${o.trade_id} ${o.instruments.join(" ")} ${o.underlying} ${o.strategy}`.toLowerCase().includes(q.toLowerCase()));
  // one entry per trade that has fills on this day, newest first, plus older trades saved without orders
  const charted = useMemo(() => {
    const m = new Map<string, any>();
    for (const o of d?.orders ?? []) if (o.purpose === "ENTRY" && o.fills.length) m.set(o.trade_id, { trade_id: o.trade_id, ms: o.fills[0].fill_ms, label: `${istTime(o.fills[0].fill_ms).slice(0, 5)} ${o.instruments.map(iid).join(" / ")}` });
    for (const t of d?.no_evidence ?? []) m.set(t.trade_id, { trade_id: t.trade_id, ms: t.entry_ist ? Date.parse(t.entry_ist) : 0, label: `${t.entry_ist?.slice(11, 16) ?? ""} ${nm(t.underlying)}`, pnl: t.net_pnl });
    return [...m.values()].sort((a, b) => b.ms - a.ms);
  }, [d]);
  const hist = useMemo(() => {
    const xs = fills.map((f) => f.slippage_pts).filter((v) => v != null) as number[];
    const b = [["≤ 0 (at or better than mid)", (v: number) => v <= 0], ["0 – 0.25", (v: number) => v > 0 && v <= 0.25], ["0.25 – 0.5", (v: number) => v > 0.25 && v <= 0.5],
      ["0.5 – 1", (v: number) => v > 0.5 && v <= 1], ["> 1", (v: number) => v > 1]] as [string, (v: number) => boolean][];
    return b.map(([label, f]) => ({ label, value: xs.filter(f).length }));
  }, [fills]);
  return (
    <div className="stack td">
      <Head title="Orders & Fills"><DayPicker day={d?.day} days={d?.days} setDay={setDay} /><SourcePicker src={src} setSrc={setSrc} counts={cnt?.counts} /></Head>
      {!d ? <Card title="Orders & Fills"><Empty>{error ?? "Loading…"}</Empty></Card> : <>
        <div className="card">
          <div className="jb-tiles eight">
            <HeatTile label="Orders" value={fmt(k.orders, 0)} sub={`${k.orders_partial ?? 0} partial · ${k.orders_unfilled ?? 0} unfilled`} />
            <HeatTile label="Orders filled" value={fmt(k.orders_filled, 0)} sub={`${fmt(k.fills, 0)} fills`} />
            <HeatTile label="Fill rate" value={pct(k.fill_rate)} sub="filled orders ÷ all orders" tone={k.fill_rate == null ? "none" : k.fill_rate >= 0.95 ? "good" : k.fill_rate >= 0.8 ? "mid" : "bad"} />
            <HeatTile label="Avg slippage" value={k.avg_slippage_pts == null ? "—" : `${fmt(k.avg_slippage_pts, 2)} pts`} sub={`worst ${k.worst_slippage_pts == null ? "—" : fmt(k.worst_slippage_pts, 2)} pts · per fill vs mid`} />
            <HeatTile label="Total slippage" value={inr(k.total_slippage_inr)} sub="Σ slippage × qty" tone={k.total_slippage_inr == null ? "none" : "mid"} />
            <HeatTile label="Median quote age" value={sec(k.median_quote_age_ms)} sub="per fill" />
            <HeatTile label="Worst quote age" value={sec(k.worst_quote_age_ms)} sub={`limit entry ${sec(d.limit_ms?.ENTRY)} · exit ${sec(d.limit_ms?.EXIT)}`} tone={k.worst_quote_age_ms == null ? "none" : k.stale_fills ? "bad" : "good"} />
            <HeatTile label="Stale · fast market" value={`${k.stale_fills ?? 0} · ${k.fast_market_fills ?? 0}`} sub="fills over the limit · fills in a fast market" tone={(k.stale_fills ?? 0) > 0 ? "bad" : k.fills ? "good" : "none"} />
          </div>
          <p className="small muted">{d.note} Basis: {Object.values(k.basis ?? {}).join(" · ")}.</p>
        </div>

        <div className="g12">
          <Card title="Slippage per fill (₹, + = paid away from mid)" className="c6">
            {!fills.length ? <Empty>No fills saved for this day.</Empty> :
              <Columns valueFmt={(v) => inr(v)} items={fills.map((f) => ({ label: timeFmt(f.fill_ms), a: f.slippage_inr ?? 0 }))} />}
          </Card>
          <Card title="Slippage distribution (pts per unit)" className="c3"><Bars items={hist} valueFmt={(v) => fmt(v, 0)} /></Card>
          <Card title="Quote age at each fill" className="c3">
            {!fills.length ? <Empty>No fills saved for this day.</Empty> :
              <LineChart height={170} fullDay={false} xFmt={timeFmtS} yFmt={(v) => `${fmt(v / 1000, 1)} s`}
                refs={[{ y: d.limit_ms?.ENTRY, label: `entry limit ${sec(d.limit_ms?.ENTRY)}`, color: "var(--warn)", dash: true },
                  ...(d.limit_ms?.EXIT !== d.limit_ms?.ENTRY ? [{ y: d.limit_ms?.EXIT, label: `exit limit ${sec(d.limit_ms?.EXIT)}`, color: "var(--neg)", dash: true }] : [])]}
                series={[{ name: "Quote age", color: "var(--c1)", points: fills.map((f) => ({ x: f.fill_ms, y: f.quote_age_ms })) }]} />}
            <p className="small muted">The limit is a monitoring reference. A quote under it is not proof the price was valid.</p>
          </Card>
        </div>

        <TradeChartsCard title="Entry and exit of each trade" show={["ratchet", "pnl"]} trades={charted} />

        <Card title={`Order and fill ledger · ${dLabel(d.day)}`} right={<input placeholder="Search order, trade, contract…" value={q} onChange={(e) => setQ(e.target.value)} />}>
          {!orders.length ? <Empty>No paper orders saved for this day{d.no_evidence?.length ? "" : "."}</Empty> :
            <div className="table-wrap"><table className="dense td-ledger"><thead><tr>
              <th></th><th>Time</th><th>Order</th><th>Trade</th><th>Purpose</th><th>Instrument</th><th className="num">Requested</th><th className="num">Filled</th><th className="num">Remaining</th><th>Status</th><th>Reason</th>
            </tr></thead><tbody>{orders.map((o) => (
              <React.Fragment key={o.order_id}>
                <tr className="td-parent" onClick={() => setOpenO({ ...openO, [o.order_id]: !openO[o.order_id] })}>
                  <td>{openO[o.order_id] ? "▾" : "▸"}</td><td>{istTime(o.created_ms)}</td>
                  <td><code className="small">{String(o.order_id).slice(0, 8)}</code></td><td><code className="small">{String(o.trade_id).slice(0, 8)}</code></td>
                  <td><Badge kind={o.purpose === "ENTRY" ? "info" : "muted"}>{o.purpose}</Badge></td>
                  <td>{nm(o.underlying)} · {o.instruments.map(iid).join(" / ")}</td>
                  <td className="num">{o.requested_qty}</td><td className="num">{o.filled_qty}</td>
                  <td className={`num ${o.remaining_qty ? "neg" : ""}`}>{o.remaining_qty}</td>
                  <td><Badge kind={o.status === "FILLED" ? "ok" : o.status === "PARTIAL" ? "warn" : o.status === "UNFILLED" ? "bad" : "info"}>{o.status}</Badge></td>
                  <td className="small">{o.reason ? reasonText(o.reason) : (o.rejections?.length ? `${o.rejections.length} fill attempts refused` : "")}</td>
                </tr>
                {openO[o.order_id] && <tr className="td-child"><td></td><td colSpan={10}>
                  {!o.fills.length ? <span className="muted small">No fills for this order.</span> :
                    <table className="dense"><thead><tr>
                      <th>Fill</th><th>Time</th><th>Side</th><th className="num">Qty</th><th className="num">Fill price</th><th className="num">Bid</th><th className="num">Ask</th><th className="num">Mid</th>
                      <th className="num">Slippage</th><th className="num">Quote age</th><th>Fast market</th><th>Data</th>
                    </tr></thead><tbody>{o.fills.map((f: any) => (
                      <tr key={f.fill_id}>
                        <td><code className="small">{String(f.fill_id).slice(0, 8)}</code></td><td>{istTime(f.fill_ms)}</td><td>{f.side}</td>
                        <td className="num">{f.qty}</td><td className="num"><b>{fmt(f.price, 2)}</b></td><td className="num">{fmt(f.bid, 2)}</td><td className="num">{fmt(f.ask, 2)}</td><td className="num">{fmt(f.mid, 2)}</td>
                        <td className={`num ${(f.slippage_pts ?? 0) > 0 ? "neg" : ""}`}>{fmt(f.slippage_pts, 2)} · {inr(f.slippage_inr)}</td>
                        <td className={`num ${f.stale ? "neg" : ""}`}>{sec(f.quote_age_ms)}{f.stale ? " STALE" : ""}</td>
                        <td>{f.fast_market ? <Badge kind="warn">YES</Badge> : "no"}</td>
                        <td><Badge kind={f.data_label === "REAL" ? "ok" : f.data_label === "UNAVAILABLE" ? "bad" : "warn"}>{f.data_label}</Badge></td>
                      </tr>))}</tbody></table>}
                </td></tr>}
              </React.Fragment>))}</tbody></table></div>}
          {d.no_evidence?.length > 0 && <p className="small muted">{d.no_evidence.length} trade(s) on this day were saved before orders and fills were kept (9 Dec 2026 build): their execution records are UNAVAILABLE. Their totals are in the Trading Journal.</p>}
        </Card>
      </>}
    </div>
  );
}

/* =========================================================================== 03 ENTRY & EXIT DECISIONS */
const CAT_TONE: Record<string, string> = { ENTERED: "ok", AUTHORISED_NOT_FILLED: "warn", REJECTED_RISK: "bad", REJECTED_ENTRY: "bad", BLOCKED_REENTRY: "warn", BLOCKED_SUPERVISOR: "warn", WAITING: "info", NO_SETUP: "muted" };

export function Decisions() {
  const [src, setSrc] = useSrc();
  const [day, setDay] = useState<string | undefined>();
  const { data: d, error } = usePoll<any>(`/api/trading/decisions?source=${src}${day ? `&day=${day}` : ""}`, 10000);
  const { data: cnt } = usePoll<any>("/api/jbook/counts", 30000);
  const [q, setQ] = useState("");
  const [cat, setCat] = useState("ACTION");
  const [openR, setOpenR] = useState<Record<string, boolean>>({});
  const [openT, setOpenT] = useState<string | null>(null);
  const rows: any[] = (d?.rows ?? []).filter((r: any) => (cat === "ALL" || (cat === "ACTION" ? !["NO_SETUP", "WAITING"].includes(r.category) : r.category === cat)) &&
    (!q || `${r.underlying} ${r.strategy_id} ${r.strategy_name} ${r.regime} ${r.category_text} ${r.reason_codes.join(" ")} ${r.reason_codes.map(reasonText).join(" ")}`.toLowerCase().includes(q.toLowerCase())));
  const rc = d?.ratchet ?? {};
  return (
    <div className="stack td">
      <Head title="Entry & Exit Decisions"><DayPicker day={d?.day} days={d?.days} setDay={setDay} /><SourcePicker src={src} setSrc={setSrc} counts={cnt?.counts} /></Head>
      {!d ? <Card title="Decisions"><Empty>{error ?? "Loading…"}</Empty></Card> : <>
        {!d.saved && <div className="card jb-note">No decision records are saved for {dLabel(d.day)}. Decisions are saved from the 9 Dec 2026 build onwards; earlier days were kept in memory only and are not reconstructed.</div>}
        <div className="g12">
          <Card title={`Evaluations by final outcome · ${dLabel(d.day)}`} className="c6">
            <Bars valueFmt={(v) => fmt(v, 0)} items={Object.entries(d.counts ?? {}).map(([k, v]: any) => ({ label: d.category_text[k], value: v, color: k === "ENTERED" ? "var(--pos)" : k.startsWith("REJECTED") ? "var(--neg)" : undefined }))} />
            <p className="small muted">One final outcome per evaluation (each 5-minute bar per index, each 10-second re-check entry and each scalp entry). A NO TRADE is a valid outcome.</p>
          </Card>
          <Card title="Top reasons for not entering" className="c6">
            {!(d.top_reasons ?? []).length ? <Empty>None.</Empty> :
              <Bars valueFmt={(v) => fmt(v, 0)} items={d.top_reasons.map(([c, n]: [string, number]) => ({ label: reasonText(c), value: n, hint: c }))} />}
          </Card>
        </div>

        <Card title={`Decision audit (${rows.length})`} right={<span className="row">
          <select value={cat} onChange={(e) => setCat(e.target.value)} aria-label="Outcome"><option value="ACTION">Entries, rejections and blocks</option><option value="ALL">All evaluations</option>{Object.entries(d.category_text).map(([k, v]: any) => <option key={k} value={k}>{v}</option>)}</select>
          <input placeholder="Search index, strategy, reason…" value={q} onChange={(e) => setQ(e.target.value)} /></span>}>
          {!rows.length ? <Empty>No decisions match{cat === "ACTION" ? " (no entries, rejections or blocks; choose All evaluations to see each NO TRADE)" : ""}.</Empty> :
            <div className="table-wrap td-scroll"><table className="dense"><thead><tr>
              <th></th><th>Time</th><th>Index</th><th>Trigger</th><th>Regime</th><th>Strategy</th><th>Direction</th><th className="num">Score</th><th>Outcome</th><th className="num">Lots</th><th>Reason</th><th>Trade</th>
            </tr></thead><tbody>{rows.slice(0, 400).map((r) => (
              <React.Fragment key={r.correlation_id}>
                <tr className="td-parent" onClick={() => setOpenR({ ...openR, [r.correlation_id]: !openR[r.correlation_id] })}>
                  <td>{openR[r.correlation_id] ? "▾" : "▸"}</td><td>{istTime(r.ts_ms)}</td><td>{nm(r.underlying)}</td>
                  <td className="small">{r.trigger === "10S_RECHECK" ? "10 s re-check" : r.trigger === "SCALP_TRIGGER" ? "scalp" : "5-min bar"}</td>
                  <td className="small">{r.regime ?? "—"}</td><td className="small">{r.strategy_id ? `${r.strategy_id} ${r.strategy_name ?? ""}` : "—"}</td>
                  <td>{r.direction > 0 ? "CE / bullish" : r.direction < 0 ? "PE / bearish" : "—"}</td>
                  <td className="num" title="Strategy score (0-100), not a calibrated probability">{r.score == null ? "—" : fmt(r.score, 0)}</td>
                  <td><Badge kind={CAT_TONE[r.category]}>{r.category_text}</Badge></td><td className="num">{r.lots ?? "—"}</td>
                  <td className="small">{r.reason_codes.slice(0, 2).map(reasonText).join("; ")}{r.reason_codes.length > 2 ? ` +${r.reason_codes.length - 2}` : ""}</td>
                  <td>{r.trade_id ? <code className="small">{r.trade_id.slice(0, 8)}</code> : ""}</td>
                </tr>
                {openR[r.correlation_id] && <tr className="td-child"><td></td><td colSpan={11}>
                  <div className="grid two tight">
                    <div className="small">
                      <p><b>Selection:</b> {r.selection ?? "—"} · {r.n_candidates ?? 0} candidates · correlation <code>{String(r.correlation_id).slice(0, 12)}</code></p>
                      {r.oracle && Object.keys(r.oracle).length ? <p><b>ORACLE at entry:</b> {Object.entries(r.oracle).map(([h, o]: any) => `${h} ${o.direction} (conf ${o.confidence})`).join(" · ")}</p> :
                        <p className="muted">{r.trade_id ? "No ORACLE validation forecast was available at entry." : "Forecast confidence is saved only for trades that were entered (entry snapshot)."}</p>}
                      <p><b>All reasons:</b></p>
                      <ul className="reasons">{r.reason_codes.map((c: string) => <li key={c}>{reasonText(c)} <code className="small">{c}</code></li>)}{!r.reason_codes.length && <li className="muted">none</li>}</ul>
                    </div>
                    <div>
                      <table className="dense"><thead><tr><th>Step</th><th>Time</th><th>Outcome</th><th>Reason codes</th></tr></thead><tbody>
                        <tr><td>Strategy selection</td><td>{istTime(r.ts_ms)}</td><td>{r.selection ?? "—"}</td><td className="small">{r.category === "NO_SETUP" || r.category === "WAITING" ? r.reason_codes.join(", ") : ""}</td></tr>
                        {r.steps.map((s: any) => <tr key={s.decision_id}><td>{s.type === "ENTRY" ? "Entry validation" : s.type === "RISK" ? "Risk approval" : "Supervisor"}</td><td>{istTime(s.ts_ms)}</td>
                          <td><Badge kind={["ENTRY_VALID", "APPROVED", "REDUCED", "AUTHORISED_FOR_PAPER"].includes(s.outcome) ? "ok" : "bad"}>{s.outcome}</Badge></td><td className="small">{s.reason_codes.join(", ")}</td></tr>)}
                        <tr><td>Paper trade</td><td></td><td>{r.trade_id ? <Badge kind="ok">OPENED</Badge> : <span className="muted">none</span>}</td><td></td></tr>
                      </tbody></table>
                    </div>
                  </div>
                </td></tr>}
              </React.Fragment>))}</tbody></table></div>}
          {rows.length > 400 && <p className="small muted">Showing the newest 400 of {rows.length}. Use the outcome filter or search to narrow.</p>}
        </Card>

        <TradeChartsCard title="Why it entered and how it exited" show={["payoff", "ratchet"]} sel={openT} onSel={setOpenT}
          trades={(d.exits ?? []).map((t: any) => ({ trade_id: t.trade_id, label: `${istTime(t.entry_ms).slice(0, 5)} ${nm(t.underlying)} ${t.strategy}`, pnl: t.net_pnl, status: t.status }))} />

        <div className="g12">
          <Card title="Ratchet settings in use" className="c4" right={<span className="small muted">read from the app settings</span>}>
            <div className="kv small">
              <div><span>Ratchet starts at</span><b>+{fmt(rc.activate_r, 2)} R</b></div>
              <div><span>Then a step every</span><b>+{fmt(rc.step_r, 2)} R of peak gain, keeping {pct(rc.step_keep_share)} of it</b></div>
              <div><span>Profit locked at</span><b>+{fmt(rc.lock_r, 2)} R (stop to +{fmt(rc.lock_stop_r, 2)} R)</b></div>
              <div><span>Strong protection at</span><b>+{fmt(rc.strong_r, 2)} R, keeping {pct(rc.strong_keep_share)}</b></div>
            </div>
            <p className="small muted">Source: {rc.source}. The stop only moves up. A change to these settings shows here after a restart.</p>
          </Card>
          <Card title={`Exit and ratchet timeline · ${(d.exits ?? []).length} trade(s)`} className="c8">
            {!(d.exits ?? []).length ? <Empty>No paper trades on this day.</Empty> :
              <ul className="td-exits">{d.exits.map((t: any) => (
                <li key={t.trade_id}>
                  <button className="link" onClick={() => setOpenT(openT === t.trade_id ? null : t.trade_id)}>
                    {openT === t.trade_id ? "▾" : "▸"} {istTime(t.entry_ms)} · {nm(t.underlying)} · {t.strategy} · <span className={pnlCls(t.net_pnl)}>{t.net_pnl == null ? t.status : inr(t.net_pnl)}</span> · {reasonTxt(t.exit_reason)}
                  </button>
                  {openT === t.trade_id && <ol className="td-timeline">{t.timeline.map((e: any, i: number) => (
                    <li key={i}><span className="mono small">{e.ms ? istTime(e.ms) : "—"}</span> <b>{e.event}</b> <span className="small muted">{e.detail}</span></li>))}</ol>}
                </li>))}</ul>}
            <p className="small muted">An exit condition, the exit decision (the paper exit order) and the exit fills are separate events: only the fills establish what was closed.</p>
          </Card>
        </div>
      </>}
    </div>
  );
}

/* =========================================================================== 05 RECONCILIATION */
const PERIODS = [["today", "Today"], ["week", "This week"], ["month", "This month"], ["30d", "30 days"], ["all", "All"]] as const;
const CAL_COLOR: Record<string, string> = { MATCHED: "var(--pos)", MISMATCH: "var(--neg)", INCOMPLETE: "var(--warn)", "NOT CHECKABLE": "var(--muted)", OPEN: "var(--accent)" };

export function Reconciliation() {
  const [src, setSrc] = useSrc();
  const [period, setPeriod] = useState("all");
  const { data: d, error } = usePoll<any>(`/api/jbook/reconciliation?source=${src}&period=${period}`, 15000);
  const { data: cnt } = usePoll<any>("/api/jbook/counts", 30000);
  const [openR, setOpenR] = useState<Record<string, boolean>>({});
  const [stat, setStat] = useState("ALL");
  const trades: any[] = (d?.trades ?? []).filter((t: any) => stat === "ALL" || t.overall === stat);
  const c = d?.counts ?? {}, tot = d?.totals ?? {}, cp = d?.cost_parts ?? {};
  const shares = (d?.trades ?? []).filter((t: any) => t.cost_share_pct != null).slice().reverse();
  const noShare = (d?.trades ?? []).filter((t: any) => t.net_pnl != null && t.cost_share_pct == null).length;
  return (
    <div className="stack td">
      <Head title="Reconciliation">
        <span className="seg" role="group" aria-label="Period">{PERIODS.map(([v, l]) => <button key={v} className={period === v ? "on" : ""} onClick={() => setPeriod(v)}>{l}</button>)}</span>
        <SourcePicker src={src} setSrc={setSrc} counts={cnt?.counts} />
      </Head>
      {!d ? <Card title="Reconciliation"><Empty>{error ?? "Loading…"}</Empty></Card> : <>
        <div className="card">
          <div className="jb-tiles eight">
            {["MATCHED", "MISMATCH", "OPEN", "INTERRUPTED", "NOT CHECKABLE"].map((s) => (
              <div key={s} onClick={() => setStat(stat === s ? "ALL" : s)} style={{ cursor: "pointer" }} title="Click to filter the table">
                <HeatTile label={s} value={fmt(c[s] ?? 0, 0)} sub={stat === s ? "filtered ✓" : "trades"} tone={(c[s] ?? 0) ? STATUS_TONE[s] : "none"} />
              </div>))}
            <HeatTile label="Gross P&L" value={inr(tot.gross)} tone={toneSign(tot.gross)} sub={`${tot.n ?? 0} closed trades`} />
            <HeatTile label="Costs" value={inr(tot.costs)} tone={tot.costs ? "mid" : "none"} sub={tot.gross > 0 ? `${fmt((tot.costs / tot.gross) * 100, 0)}% of gross` : "gross not positive"} />
            <HeatTile label="Net P&L" value={inr(tot.net)} tone={toneSign(tot.net)} />
          </div>
        </div>

        <div className="g12">
          <Card title="Session total (this app run)" className="c6" right={<RBadge s={d.session_check?.status} />}>
            <p className="small">{d.session_check?.detail}</p>
            {d.missing_from_journal?.length > 0 && <p className="small neg">Closed in the engine but missing from the journal: {d.missing_from_journal.map((x: string) => x.slice(0, 8)).join(", ")}</p>}
            <p className="small muted">Compares the saved net P&L of this run's closed trades with the risk book's realised P&L for the day: it catches missing, duplicate or unrecorded trades and wrong P&L.</p>
          </Card>
          <Card title="Broker statement" className="c6" right={<RBadge s={d.broker?.status} />}>
            <p className="small">{d.broker?.why}</p>
          </Card>
        </div>

        <div className="g12">
          <Card title="Gross → costs → net" className="c4">
            <Bars valueFmt={(v) => inr(v)} items={[
              { label: "Gross P&L", value: tot.gross },
              ...["brokerage", "stt", "exchange", "gst", "stamp", "sebi"].map((k) => ({ label: `− ${k.toUpperCase()}`, value: -(cp[k] ?? 0), color: "var(--neg)" })),
              { label: "Net P&L", value: tot.net, color: (tot.net ?? 0) >= 0 ? "var(--pos)" : "var(--neg)" },
            ]} />
          </Card>
          <Card title="Cost components" className="c4">
            <Bars valueFmt={(v) => inr(v)} items={Object.entries(cp).filter(([, v]) => (v as number) > 0).sort((a: any, b: any) => b[1] - a[1]).map(([k, v]) => ({ label: k.toUpperCase(), value: v as number }))} />
            <p className="small muted">Rates version {d.cost_version}. Only charges in the paper cost model are included.</p>
          </Card>
          <Card title="Costs as % of gross P&L, per trade" className="c4">
            {!shares.length ? <Empty>No closed trade with a positive gross P&L.</Empty> :
              <Columns valueFmt={(v) => `${fmt(v, 0)}%`} items={shares.map((t: any) => ({ label: `${t.day?.slice(5)} ${t.entry_ist?.slice(11, 16) ?? ""}`, a: t.cost_share_pct }))} />}
            {noShare > 0 && <p className="small muted">{noShare} trade(s) with zero or negative gross P&L have no percentage (it would mislead).</p>}
          </Card>
        </div>

        <Card title="Reconciliation calendar" right={<span className="small muted">green matched · red mismatch · amber incomplete/interrupted · grey not checkable · blue open</span>}>
          {!(d.days ?? []).length ? <Empty>No trades in this period.</Empty> :
            <div className="td-cal">{d.days.slice().reverse().map((x: any) => (
              <div key={x.day} className="td-calday" style={{ background: `color-mix(in srgb, ${CAL_COLOR[x.status] ?? "var(--muted)"} 32%, var(--panel))` }}
                title={`${x.day}: ${x.status}\n${x.n} trades · ${x.matched} matched · ${x.mismatch} mismatch · ${x.open} open · ${x.interrupted} interrupted · ${x.not_checkable} not checkable\nnet ${inr(x.net)}`}>
                <b>{dLabel(x.day)}</b><span>{x.status}</span><small className={pnlCls(x.net)}>{inr(x.net)} · {x.n} tr</small>
              </div>))}</div>}
        </Card>

        <Card title={`Trades (${trades.length}${stat !== "ALL" ? ` · ${stat}` : ""})`} right={<span className="row">
          {stat !== "ALL" && <button className="link" onClick={() => setStat("ALL")}>Show all</button>}
          <a className="link" href={`/api/jbook/reconciliation.csv?source=${src}&period=${period}`}>Download reconciliation.csv</a></span>}>
          {!trades.length ? <Empty>No trades.</Empty> :
            <div className="table-wrap td-rec"><table className="dense"><thead><tr>
              <th></th><th>Day</th><th>Time</th><th>Trade</th><th>Instrument</th><th className="num">Gross</th><th className="num">Costs</th><th className="num">Net</th>
              <th>Quantity</th><th>Price</th><th>Costs</th><th>Ledger</th><th>Status</th><th className="num">Difference</th>
            </tr></thead><tbody>{trades.map((t) => {
              const by: Record<string, any> = Object.fromEntries(t.checks.map((x: any) => [x.check, x]));
              return <React.Fragment key={t.trade_id}>
                <tr className="td-parent" onClick={() => setOpenR({ ...openR, [t.trade_id]: !openR[t.trade_id] })}>
                  <td>{openR[t.trade_id] ? "▾" : "▸"}</td><td>{t.day}</td><td>{t.entry_ist?.slice(11, 16)}–{t.exit_ist?.slice(11, 16) ?? "…"}</td>
                  <td><code className="small">{t.trade_id.slice(0, 8)}</code></td><td>{nm(t.underlying)} · {t.strategy}</td>
                  <td className={`num ${pnlCls(t.gross_pnl)}`}>{inr(t.gross_pnl)}</td><td className="num">{inr(t.costs)}</td><td className={`num ${pnlCls(t.net_pnl)}`}><b>{inr(t.net_pnl)}</b></td>
                  {["Quantity", "Price", "Costs", "Ledger"].map((k) => <td key={k}><RBadge s={by[k]?.status} title={by[k]?.detail} /></td>)}
                  <td><RBadge s={t.overall} title={t.failure_reason} /></td>
                  <td className={`num ${t.difference ? "neg" : ""}`}>{t.difference == null ? "—" : inr(t.difference)}</td>
                </tr>
                {openR[t.trade_id] && <tr className="td-child"><td></td><td colSpan={13}>
                  <TradeChartsById id={t.trade_id} show={["pnl"]} />
                  <table className="dense"><thead><tr><th>Check</th><th>Result</th><th>Evidence</th><th className="num">Difference</th></tr></thead><tbody>
                    {t.checks.map((x: any) => <tr key={x.check}><td>{x.check}</td><td><RBadge s={x.status} /></td><td className="small">{x.detail}</td><td className="num">{x.diff == null ? "—" : fmt(x.diff, 2)}</td></tr>)}
                  </tbody></table>
                  {t.legs_from_fills && <p className="small muted">Legs from fills: {t.legs_from_fills.map((l: any) => `${l.side} ${iid(l.instrument_id)}: in ${l.entry_qty} @ ${fmt(l.avg_entry, 2)}, out ${l.exit_qty} @ ${fmt(l.avg_exit, 2)}, open ${l.open_qty}, gross ${inr(l.gross_pnl)}`).join(" · ")}</p>}
                  {t.failure_reason && <p className="small"><b>{t.overall === "MISMATCH" ? "Why it failed:" : "Why:"}</b> {t.failure_reason}</p>}
                </td></tr>}
              </React.Fragment>;
            })}</tbody></table></div>}
          <details className="small muted"><summary>How each check works</summary><ul>{(d.checks_text ?? []).map((x: string) => <li key={x}>{x}</li>)}</ul></details>
          {d.csv_file && <p className="small muted">Saved to {d.csv_file} at {d.generated}.</p>}
        </Card>
      </>}
    </div>
  );
}
