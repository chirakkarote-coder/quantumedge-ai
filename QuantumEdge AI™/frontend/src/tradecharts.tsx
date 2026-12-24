/* Charts of one paper trade (Manoj, 22 Dec 2026): ratchet entry/exit, P&L over time, and payoff.
 * Everything comes from the saved trade: its 10-second marks, fills, ratchet steps and entry snapshot. Missing data is
 * said, never filled in. Paper only. */
import React, { useState } from "react";
import { fmt, inr, usePoll } from "./api";
import { Dot, LineChart, RefLine, Series, timeFmtS } from "./charts";
import { Badge, Card, Empty } from "./ui";

const REASON: Record<string, string> = {
  EXIT_HARD_STOP: "Initial stop hit", EXIT_RATCHET_STOP: "Ratchet stop hit", EXIT_TARGET: "Target reached",
  EXIT_TIME: "Time limit", EXIT_MANUAL: "Manual exit", EXIT_TIME_MAX_HOLD: "Time limit", EXIT_REGIME_FLIP: "Regime flipped",
  EXIT_THESIS_INVALIDATION: "Setup invalidated", EXIT_INVALIDATION: "Setup invalidated", EXIT_EOD: "End of day", EXIT_OUTAGE: "Data outage",
};
export const exitReason = (r?: string | null) => (r ? REASON[r] ?? r.replace(/^EXIT_/, "").replace(/_/g, " ").toLowerCase() : "—");

type Row = { t: number; value: number | null; stop: number };

/** The trade as one time line: entry fill, 10-second marks, ratchet steps at their own time, exit fill. */
export function tradeRows(tr: any): Row[] {
  const steps: any[] = [...(tr.ratchet_steps ?? [])].sort((a, b) => a.ms - b.ms);
  const stopAt = (ms: number, saved?: number | null) => {
    if (!steps.length) return saved ?? tr.initial_stop;
    let s = tr.initial_stop;
    for (const x of steps) if (x.ms <= ms) s = x.stop_to;
    return s;
  };
  const at = new Map<number, number | null>();
  for (const m of tr.marks ?? []) at.set(m.t, m.value);
  for (const s of steps) if (!at.has(s.ms)) at.set(s.ms, s.value ?? null);
  if (tr.entry_ms && tr.entry_value != null) at.set(tr.entry_ms, tr.entry_value);
  if (tr.exit_ms && tr.exit_value != null) at.set(tr.exit_ms, tr.exit_value);
  const saved = new Map<number, number>((tr.marks ?? []).map((m: any) => [m.t, m.stop]));
  return [...at.entries()].filter(([t]) => !tr.exit_ms || t <= tr.exit_ms).sort((a, b) => a[0] - b[0])
    .map(([t, value]) => ({ t, value, stop: stopAt(t, saved.get(t)) }));
}

const NoMarks = () => <Empty>Not enough saved prices to draw this trade yet (a price is saved every 10 seconds).</Empty>;
/** Empty room right of the last point, so the exit label fits. */
const room = (rows: Row[]) => { const a = rows[0].t, b = rows[rows.length - 1].t; return b + Math.max(10_000, (b - a) * 0.12); };

/** Option price with the entry, every ratchet step (numbered on the stop line) and the exit. */
export function RatchetChart({ tr, height = 320 }: { tr: any; height?: number }) {
  const rows = tradeRows(tr);
  if (rows.length < 2) return <NoMarks />;
  const steps: any[] = [...(tr.ratchet_steps ?? [])].sort((a, b) => a.ms - b.ms);
  const won = (tr.net_pnl ?? 0) >= 0;
  const series: Series[] = [
    { name: (tr.legs?.length ?? 1) > 1 ? "Position value (bid)" : "Option price (bid)", color: "var(--c1)", points: rows.map((r) => ({ x: r.t, y: r.value })) },
    { name: steps.length ? "Stop, moved up by the ratchet" : "Stop (never moved)", color: "var(--c3)", step: true, points: rows.map((r) => ({ x: r.t, y: r.stop })) },
    { name: "", color: "transparent", points: [{ x: room(rows), y: tr.entry_value }], hidden: true },
  ];
  // named on the line itself, so target and stop are not told apart by red and green alone
  const refs: RefLine[] = [
    ...(tr.target != null ? [{ y: tr.target, label: `target ${fmt(tr.target, 2)}`, color: "var(--pos)" }] : []),
    ...(tr.entry_value != null ? [{ y: tr.entry_value, label: "entry price", color: "var(--muted)" }] : []),
    ...(steps.length ? [{ y: tr.initial_stop, label: `initial stop ${fmt(tr.initial_stop, 2)}`, color: "var(--neg)" }] : []),
  ];
  const dots: Dot[] = steps.map((s, i) => ({
    x: s.ms, y: s.stop_to, color: "var(--c3)", label: String(i + 1), small: true,
    title: `Ratchet step ${i + 1} at ${timeFmtS(s.ms)}: stop ${fmt(s.stop_from, 2)} → ${fmt(s.stop_to, 2)} (option at ${fmt(s.value, 2)})`,
  }));
  if (tr.entry_ms && tr.entry_value != null) dots.push({ x: tr.entry_ms, y: tr.entry_value, color: "var(--c1)", label: `ENTRY ${fmt(tr.entry_value, 2)}`, below: true });
  if (tr.exit_ms && tr.exit_value != null) dots.push({ x: tr.exit_ms, y: tr.exit_value, color: won ? "var(--pos)" : "var(--neg)", label: `EXIT ${fmt(tr.exit_value, 2)}`, end: true, below: !won });
  const first = steps[0];
  const r = (v: number) => (tr.R ? `${v >= 0 ? "+" : ""}${fmt(v / tr.R, 2)}R` : "");
  return (
    <>
      <LineChart series={series} dots={dots} height={height} fullDay={false} xFmt={timeFmtS} yFmt={(v) => fmt(v, 2)}
        refs={refs}
        aria={`Option price, stop, ${steps.length} ratchet steps, entry and exit`} />
      <p className="small">
        Entered {timeFmtS(tr.entry_ms)} at <b>{fmt(tr.entry_value, 2)}</b>.{" "}
        {first
          ? <>The ratchet started at {timeFmtS(first.ms)}, with the option at {fmt(first.value, 2)} ({r(first.value - tr.entry_value)}), and moved the stop {steps.length} time{steps.length > 1 ? "s" : ""}: {fmt(tr.initial_stop, 2)} → {fmt(steps[steps.length - 1].stop_to, 2)}.</>
          : <>The ratchet never started, so the stop stayed at {fmt(tr.initial_stop, 2)}.{tr.mfe != null && <> The best move was {r(tr.mfe)}.</>}</>}{" "}
        {tr.exit_ms && tr.exit_value != null ? <>Exited {timeFmtS(tr.exit_ms)} at <b>{fmt(tr.exit_value, 2)}</b>: {exitReason(tr.exit_reason).toLowerCase()}.</> : <>Not exited{tr.status === "INTERRUPTED" ? " (the app stopped while it was open)" : " yet"}.</>}
      </p>
    </>
  );
}

/** P&L in rupees from entry to exit, with the P&L the stop had locked at each moment. */
export function TradePnlChart({ tr, height = 260 }: { tr: any; height?: number }) {
  const rows = tradeRows(tr).filter((r) => r.value != null);
  if (rows.length < 2 || !tr.qty || tr.entry_value == null) return <NoMarks />;
  const pnl = (v: number) => (v - tr.entry_value) * tr.qty;
  const pts = rows.map((r) => ({ x: r.t, y: pnl(r.value as number) }));
  const best = pts.reduce((a, b) => (b.y > a.y ? b : a)), worst = pts.reduce((a, b) => (b.y < a.y ? b : a));
  const last = pts[pts.length - 1];
  const span = last.x - pts[0].x, tall = best.y - worst.y || 1;
  // a best or worst mark right next to the exit would only print over its label
  const apart = (p: { x: number; y: number }) => !tr.exit_ms || last.x - p.x > span * 0.2 || Math.abs(last.y - p.y) > tall * 0.25;
  const dots: Dot[] = [];
  if (best.y > 0 && best !== last && apart(best)) dots.push({ ...best, color: "var(--pos)", label: `best ${inr(best.y)}` });
  if (worst.y < 0 && worst !== last && apart(worst)) dots.push({ ...worst, color: "var(--neg)", label: `worst ${inr(worst.y)}`, below: true });
  if (tr.exit_ms) dots.push({ ...last, color: last.y >= 0 ? "var(--pos)" : "var(--neg)", label: `exit ${inr(tr.gross_pnl ?? last.y)}`, end: true, below: last.y < 0 });
  const refs: RefLine[] = tr.costs ? [{ y: tr.costs, label: `costs ${inr(tr.costs)}`, color: "var(--muted)" }] : [];
  return (
    <>
      <LineChart zero series={[
        { name: "P&L before costs", color: "var(--c1)", fillZero: true, points: pts },
        { name: "P&L locked by the stop", color: "var(--c3)", step: true, width: 1.6, points: rows.map((r) => ({ x: r.t, y: pnl(r.stop) })) },
        { name: "", color: "transparent", points: [{ x: room(rows), y: 0 }], hidden: true },
      ]} dots={dots} refs={refs} height={height} fullDay={false} xFmt={timeFmtS} yFmt={(v) => inr(v)} aria="Trade P&L from entry to exit" />
      <p className="small">{tr.net_pnl != null && tr.gross_pnl != null
        ? <>P&L at exit {inr(tr.gross_pnl)} − costs {inr(tr.costs)} = <b className={tr.net_pnl >= 0 ? "pos" : "neg"}>net {inr(tr.net_pnl)}</b>. The trade makes money only above the costs line.</>
        : <>Not closed, so costs are not deducted yet.</>}</p>
    </>
  );
}

/** Payoff of the option bought, by index level: at expiry, and at the moment of entry (model). */
export function TradePayoffChart({ tr, height = 260 }: { tr: any; height?: number }) {
  const p = tr.payoff;
  if (!p?.points?.length) return <Empty>Payoff not available: {p?.why ?? "restart the app to load this build's payoff"}.</Empty>;
  const dots: Dot[] = [], refs: RefLine[] = [
    { x: p.spot, label: `index at entry ${fmt(p.spot, 0)}`, color: "var(--ink)", left: (p.breakevens?.[0] ?? 0) > p.spot },
    ...(p.breakevens ?? []).map((b: number) => ({ x: b, label: `breakeven ${fmt(b, 0)}`, color: "var(--muted)", left: b < p.spot })),
  ];
  const a = p.actual;
  if (a?.spot != null) dots.push({ x: a.spot, y: a.net_pnl, color: a.net_pnl >= 0 ? "var(--pos)" : "var(--neg)", label: `actual exit ${inr(a.net_pnl)}` });
  else if (a) refs.push({ y: a.net_pnl, label: `actual net ${inr(a.net_pnl)}`, color: a.net_pnl >= 0 ? "var(--pos)" : "var(--neg)" });
  const model = p.points.some((q: any) => q.now != null);
  return (
    <>
      <LineChart zero height={height} refs={refs} dots={dots} fullDay={false} xFmt={(v) => fmt(v, 0)} yFmt={(v) => inr(v)} aria="Payoff by index level"
        series={[
          { name: "If held to expiry", color: "var(--c1)", fillZero: true, points: p.points.map((q: any) => ({ x: q.S, y: q.expiry })) },
          ...(model ? [{ name: "At entry time (model)", color: "var(--c4)", dash: true, points: p.points.map((q: any) => ({ x: q.S, y: q.now })) }] : []),
        ]} />
      <p className="small">Most it could lose: <b className="neg">{inr(p.max_loss ?? p.max_loss_in_range)}</b>{p.costs_known ? " including this trade's costs" : " before costs"}. Breakeven if held to expiry: <b>{(p.breakevens ?? []).map((b: number) => fmt(b, 0)).join(", ") || "outside this range"}</b>.{a && a.spot == null ? " The index level at the exit was not saved with this trade, so the result is drawn as a line." : ""}</p>
      {model && <p className="small muted">Dashed line: {p.now_curve_label}.</p>}
    </>
  );
}

export type ChartKind = "ratchet" | "pnl" | "payoff";
const ALL: ChartKind[] = ["ratchet", "pnl", "payoff"];

/** The charts of one trade. All three by default; a Trading sub-tab shows the ones that answer its own question. */
export function TradeCharts({ tr, show = ALL }: { tr: any; show?: ChartKind[] }) {
  const part: Record<ChartKind, React.ReactNode> = {
    ratchet: <section key="r"><h4>Ratchet entry and exit</h4><RatchetChart tr={tr} height={show.length === 2 ? 260 : 320} /></section>,
    pnl: <section key="p"><h4>P&L during the trade</h4><TradePnlChart tr={tr} /></section>,
    payoff: <section key="o"><h4>Payoff</h4><TradePayoffChart tr={tr} /></section>,
  };
  if (show.length === 1) return <div className="tc">{part[show[0]]}</div>;
  if (show.length === 2) return <div className="tc grid two tight">{show.map((k) => part[k])}</div>;
  return <div className="tc">{part.ratchet}<div className="grid two tight">{part.pnl}{part.payoff}</div></div>;
}

/** Loads one trade (saved, or of the running session) and draws its charts. */
export function TradeChartsById({ id, show }: { id: string; show?: ChartKind[] }) {
  const { data: t, error } = usePoll<any>(`/api/jbook/trade/${id}`, 10000);
  if (!t || t.trade_id !== id) return <Empty>{error ? `Charts unavailable: ${error}` : "Loading…"}</Empty>;
  return <TradeCharts tr={t} show={show} />;
}

export type TradePick = { trade_id: string; label: string; pnl?: number | null; status?: string };

/** Card used in the Trading sub-tabs: pick one of the trades on the page and see its charts there. */
export function TradeChartsCard({ title, trades, show, sel, onSel, empty = "No paper trades on this day." }: {
  title: string; trades: TradePick[]; show?: ChartKind[]; sel?: string | null; onSel?: (id: string) => void; empty?: string;
}) {
  const [own, setOwn] = useState<string | null>(null);
  const want = sel ?? own;
  const cur = trades.find((x) => x.trade_id === want) ?? trades[0];
  const pick = (id: string) => { setOwn(id); onSel?.(id); };
  return (
    <Card title={title} right={<Badge kind="warn">PAPER ONLY</Badge>}>
      {!cur ? <Empty>{empty}</Empty> : <>
        <div className="tc-pick" role="group" aria-label="Trade shown">
          {trades.map((x) => (
            <button key={x.trade_id} className={x.trade_id === cur.trade_id ? "on" : ""} aria-pressed={x.trade_id === cur.trade_id} onClick={() => pick(x.trade_id)}>
              {x.label} <b className={x.pnl == null ? "muted" : x.pnl >= 0 ? "pos" : "neg"}>{x.pnl == null ? x.status ?? "" : inr(x.pnl)}</b>
            </button>))}
        </div>
        <TradeChartsById key={cur.trade_id} id={cur.trade_id} show={show} />
      </>}
    </Card>
  );
}
