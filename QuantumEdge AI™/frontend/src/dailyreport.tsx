/* Daily report (Manoj, 9 Dec 2026: "one consolidated report also based on each date").
 * Data: /api/jbook/daily_report — every day in one table, then the chosen day's summary, breakdowns, ratchet
 * behaviour, warning tags and every trade. Built from the saved trades only (rule-based, nothing estimated). */
import React, { useState } from "react";
import { fmt, inr, usePoll } from "./api";
import { TradeChartsCard } from "./tradecharts";
import { Badge, Card, Empty, Table } from "./ui";

const pct = (v: any) => (v == null ? "—" : `${fmt(100 * v, 0)}%`);
const money = (v: any) => <span className={v > 0 ? "pos" : v < 0 ? "neg" : ""}>{inr(v)}</span>;
const exitTxt = (s: any) => String(s ?? "—").replace("EXIT_", "").replace(/_/g, " ").toLowerCase();

function Curve({ pts }: { pts: { time: string; net: number }[] }) {
  if (pts.length < 1) return null;
  const vals = [0, ...pts.map((p) => p.net)];
  const lo = Math.min(...vals), hi = Math.max(...vals), span = hi - lo || 1;
  const W = 640, H = 120, step = W / Math.max(1, vals.length - 1);
  const y = (v: number) => H - 8 - ((v - lo) / span) * (H - 16);
  const d = vals.map((v, i) => `${i ? "L" : "M"}${(i * step).toFixed(1)},${y(v).toFixed(1)}`).join(" ");
  return (
    <svg viewBox={`0 0 ${W} ${H}`} style={{ width: "100%", height: H }} role="img" aria-label="Cumulative net P&L through the day">
      <line x1={0} x2={W} y1={y(0)} y2={y(0)} stroke="currentColor" strokeOpacity={0.25} strokeDasharray="4 4" />
      <path d={d} fill="none" stroke={vals[vals.length - 1] >= 0 ? "#22c55e" : "#ef4444"} strokeWidth={2} />
      {vals.slice(1).map((v, i) => <circle key={i} cx={(i + 1) * step} cy={y(v)} r={3} fill={v >= 0 ? "#22c55e" : "#ef4444"}><title>{`${pts[i].time}: ${inr(v)}`}</title></circle>)}
    </svg>
  );
}

const GROUP_COLS = [
  { k: "key", label: "" }, { k: "trades", label: "Trades", num: true }, { k: "wins", label: "Won", num: true },
  { k: "losses", label: "Lost", num: true }, { k: "avg_net_R", label: "Avg R", num: true, r: (r: any) => fmt(r.avg_net_R) },
  { k: "net", label: "Net", num: true, r: (r: any) => money(r.net) },
];

export function DailyReport({ src, onOpen }: { src: string; onOpen?: (id: string) => void }) {
  const [day, setDay] = useState<string | null>(null);
  const { data, error } = usePoll<any>(`/api/jbook/daily_report?source=${src}${day ? `&day=${day}` : ""}`, 30000);
  if (error) return <Empty>Could not load the daily report: {error}</Empty>;
  if (!data) return <Empty>Loading…</Empty>;
  if (!data.days?.length) return <Empty>No saved trade for this choice yet.</Empty>;
  const rep = data.report || {};
  const s = rep.summary || {};
  const rt = rep.ratchet || {};
  const tags = data.tags || {};
  const tagRows = Object.keys(s.tags_in_losses || {}).concat(Object.keys(s.tags_in_wins || {}))
    .filter((k, i, a) => a.indexOf(k) === i)
    .map((k) => ({ k, l: s.tags_in_losses?.[k] ?? 0, w: s.tags_in_wins?.[k] ?? 0, text: tags[k]?.text, kind: tags[k]?.kind }))
    .sort((a, b) => (b.l - b.w) - (a.l - a.w));
  return (
    <div className="stack">
      <Card title="All days — consolidated" right={<span className="row" style={{ gap: 6 }}>
        <Badge kind="info">RULE-BASED</Badge>
        {data.all_days?.sample === "SMALL SAMPLE" && <Badge kind="warn">SMALL SAMPLE · {data.all_days.closed}</Badge>}
        <button className="link" onClick={() => window.print()}>Print</button>
      </span>}>
        <Table dense cols={[
          { k: "day", label: "Day", r: (r) => <button className="link" onClick={() => setDay(r.day)}>{r.day === data.day ? <b>{r.day}</b> : r.day}</button> },
          { k: "sources", label: "Source", r: (r) => r.sources.join(", ").replace(/_/g, " ").toLowerCase() },
          { k: "trades", label: "Trades", num: true }, { k: "wins", label: "Won", num: true }, { k: "losses", label: "Lost", num: true },
          { k: "win_rate", label: "Win rate", num: true, r: (r) => pct(r.win_rate) },
          { k: "avg_win", label: "Avg win", num: true, r: (r) => inr(r.avg_win) }, { k: "avg_loss", label: "Avg loss", num: true, r: (r) => inr(r.avg_loss) },
          { k: "payoff", label: "Payoff", num: true, r: (r) => fmt(r.payoff) },
          { k: "costs", label: "Costs", num: true, r: (r) => inr(r.costs) },
          { k: "net", label: "Net", num: true, r: (r) => money(r.net) },
          { k: "cumulative_net", label: "Running total", num: true, r: (r) => money(r.cumulative_net) },
        ]} rows={[...data.days].reverse()} />
        {data.all_days && <p className="small muted">All days: {data.all_days.closed} closed, {pct(data.all_days.win_rate)} won, net {inr(data.all_days.net_total)} after {inr(data.all_days.costs_total)} costs; average win {inr(data.all_days.avg_win)} vs average loss {inr(data.all_days.avg_loss)} (needs {pct(data.all_days.breakeven_win_rate)} wins to break even).</p>}
      </Card>

      {data.day && <>
        <Card title={`Day report — ${data.day}`} right={<span className="row" style={{ gap: 6 }}>
          <select value={data.day} onChange={(e) => setDay(e.target.value)}>{[...data.days].reverse().map((d: any) => <option key={d.day} value={d.day}>{d.day}</option>)}</select>
          <a className="btn" href={`/api/jbook/review360.csv?source=${src}&day=${data.day}`}>Download CSV</a>
        </span>}>
          <div className="grid three">
            <div><div className="muted small">Trades</div><b>{s.closed}</b> closed ({s.wins} won, {s.losses} lost)</div>
            <div><div className="muted small">Net after costs</div><b>{money(s.net_total)}</b> <span className="muted small">gross {inr(s.gross_total)} · costs {inr(s.costs_total)}</span></div>
            <div><div className="muted small">Win rate / needed to break even</div><b>{pct(s.win_rate)}</b> / {pct(s.breakeven_win_rate)}</div>
            <div><div className="muted small">Average win / loss</div><b>{inr(s.avg_win)} / {inr(s.avg_loss)}</b> <span className="muted small">{fmt(s.avg_win_R)}R / {fmt(s.avg_loss_R)}R</span></div>
            <div><div className="muted small">Ratchet activated</div><b>{rt.ratchet_activated} of {rt.closed}</b> <span className="muted small">winners kept {pct(rt.avg_capture_of_peak)} of their peak</span></div>
            <div><div className="muted small">Reached 1R / never in favour</div><b>{rt.reached_1R}</b> ({rt.reached_1R_but_lost} of them lost) / <b>{rt.never_in_favour}</b></div>
          </div>
          <h4>Net P&amp;L through the day</h4>
          <Curve pts={rep.pnl_curve || []} />
          <p className="small muted">Exits: {Object.entries(rt.exits || {}).map(([k, v]) => `${exitTxt(k)} ${v}`).join(" · ") || "—"}. Winners gave back {fmt(rt.avg_given_back_R)}R from their best point on average.</p>
        </Card>
        <div className="grid two">
          <Card title="By strategy"><Table dense cols={GROUP_COLS} rows={rep.by_strategy || []} /></Card>
          <Card title="By exit"><Table dense cols={[{ ...GROUP_COLS[0], r: (r: any) => exitTxt(r.key) }, ...GROUP_COLS.slice(1)]} rows={rep.by_exit || []} /></Card>
          <Card title="By regime at entry"><Table dense cols={GROUP_COLS} rows={rep.by_regime || []} /></Card>
          <Card title="By index and entry path"><Table dense cols={GROUP_COLS} rows={[...(rep.by_underlying || []), ...(rep.by_entry_path || [])]} /></Card>
        </div>
        {tagRows.length > 0 && <Card title="Warning signs this day (rule-based)">
          <Table dense cols={[
            { k: "k", label: "Tag", r: (r) => <Badge kind={r.kind === "good" ? "ok" : "bad"}>{r.k.replace(/_/g, " ")}</Badge> },
            { k: "l", label: "In losers", num: true }, { k: "w", label: "In winners", num: true }, { k: "text", label: "Meaning" },
          ]} rows={tagRows} />
        </Card>}
        <TradeChartsCard title="Trade charts this day · ratchet, P&L and payoff"
          trades={(rep.trades || []).map((t: any) => ({ trade_id: t.id.trade_id, label: `${t.timing.entry ?? "—"} ${t.id.underlying} ${t.id.strategy_id}`, pnl: t.outcome.net_pnl, status: t.id.status }))} />
        <Card title="Every trade this day">
          <Table dense cols={[
            { k: "e", label: "In → out", r: (t) => `${t.timing.entry ?? "—"} → ${t.timing.exit ?? "—"}` },
            { k: "s", label: "Trade", r: (t) => `${t.id.underlying} ${t.id.strategy_id} ${t.id.direction === "BULLISH" ? "▲" : "▼"} ${t.id.strategy_name ?? ""}` },
            { k: "rg", label: "Regime", r: (t) => t.regime.name ?? "—" },
            { k: "rk", label: "Risk", num: true, r: (t) => inr(t.plan.risk_rupees) },
            { k: "mfe", label: "Best (R)", num: true, r: (t) => fmt(t.path.mfe_R) },
            { k: "rs", label: "Ratchet steps", num: true, r: (t) => fmt(t.path.ratchet_steps, 0) },
            { k: "cap", label: "Kept of peak", num: true, r: (t) => pct(t.outcome.capture_of_peak) },
            { k: "x", label: "Exit", r: (t) => exitTxt(t.outcome.exit_reason) },
            { k: "nr", label: "Net R", num: true, r: (t) => fmt(t.outcome.net_R) },
            { k: "net", label: "Net", num: true, r: (t) => money(t.outcome.net_pnl) },
            { k: "v", label: "Verdict", r: (t) => <span className="small">{t.verdict}</span> },
            { k: "o", label: "", r: (t) => onOpen ? <button className="link" onClick={() => onOpen(t.id.trade_id)}>chart</button> : null },
          ]} rows={rep.trades || []} />
        </Card>
      </>}
    </div>
  );
}
