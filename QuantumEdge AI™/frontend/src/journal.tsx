/* Trading journal (Manoj, 7 Dec 2026): every paper trade with entry/exit time and price, stop, target,
 * each ratchet step and the P&L it locked, gross, costs and net P&L; and one chart per trade from entry
 * to exit with the entry price, initial stop, ratchet stop (stepped), target and the exit. Paper only. */
import React, { useState } from "react";
import { fmt, inr, post, usePoll } from "./api";
import { LineChart, timeFmtS } from "./charts";
import { Badge, Card, Empty, Table, Tile } from "./ui";

const t = (iso?: string | null) => (iso ? iso.slice(11, 19) : "—");
const pnlCls = (v?: number | null) => (v == null ? undefined : v >= 0 ? "pos" : "neg");
const REASON: Record<string, string> = {
  EXIT_HARD_STOP: "Initial stop hit", EXIT_RATCHET_STOP: "Ratchet stop hit", EXIT_TARGET: "Target reached",
  EXIT_TIME: "Time limit", EXIT_MANUAL: "Manual exit", EXIT_TIME_MAX_HOLD: "Time limit", EXIT_REGIME_FLIP: "Regime flipped",
  EXIT_THESIS_INVALIDATION: "Setup invalidated", EXIT_INVALIDATION: "Setup invalidated", EXIT_EOD: "End of day", EXIT_OUTAGE: "Data outage",
};
const reasonTxt = (r?: string | null) => (r ? REASON[r] ?? r.replace(/^EXIT_/, "").replace(/_/g, " ").toLowerCase() : "—");
const stateTxt = (s: string) => s.replace(/^R\d_/, "").replace(/_/g, " ").toLowerCase();

export function TradeChart({ tr, height = 300 }: { tr: any; height?: number }) {
  // A trade that closed within seconds has 0-1 ten-second marks: draw it from its entry and exit fills (9 Dec 2026).
  const m: any[] = [...(tr.marks ?? [])];
  if (tr.entry_ms && tr.entry_value != null && (!m.length || tr.entry_ms < m[0].t))
    m.unshift({ t: tr.entry_ms, value: tr.entry_value, stop: tr.initial_stop });
  if (tr.exit_ms && tr.exit_value != null && tr.exit_ms > m[m.length - 1].t)
    m.push({ t: tr.exit_ms, value: tr.exit_value, stop: tr.final_stop ?? m[m.length - 1]?.stop ?? tr.initial_stop });
  if (m.length < 2) return <Empty>Not enough 10-second marks to draw this trade yet.</Empty>;
  const x0 = tr.entry_ms ?? m[0].t;
  const x1 = tr.exit_ms ?? m[m.length - 1].t;
  const pts = (f: (r: any) => number | null) => m.map((r) => ({ x: r.t, y: f(r) }));
  const xa = Math.min(x0, m[0].t), xb = Math.max(x1, m[m.length - 1].t);
  const xr = xb + Math.max(20_000, (xb - xa) * 0.16);          // room on the right for the exit label
  const flat = (y: number) => [{ x: xa, y }, { x: xr, y }];
  const value = pts((r) => r.value);
  if (tr.exit_ms && tr.exit_value != null && tr.exit_ms > m[m.length - 1].t) value.push({ x: tr.exit_ms, y: tr.exit_value });
  const series = [
    { name: "Position value (bid)", color: "#60a5fa", points: value, width: 2 },
    { name: "Ratchet stop", color: "#f59e0b", points: pts((r) => r.stop), step: true, width: 2.2 },
    { name: "Initial stop", color: "#ef4444", points: flat(tr.initial_stop), dash: true, width: 1.4 },
    { name: "Target", color: "#22c55e", points: flat(tr.target), dash: true, width: 1.4 },
    { name: "Entry", color: "#a78bfa", points: flat(tr.entry_value), dash: true, width: 1.2 },
  ];
  const refs: any[] = [{ x: x0, label: `Entry ${fmt(tr.entry_value, 2)} at ${t(tr.entry_ist)}`, color: "#a78bfa" }];
  (tr.ratchet_steps ?? []).forEach((s: any, i: number) => refs.push({ x: s.ms, label: `R${i + 1} stop → ${fmt(s.stop_to, 2)}`, color: "#f59e0b" }));
  if (tr.exit_ms) refs.push({ x: tr.exit_ms, label: `Exit ${tr.exit_value == null ? "" : fmt(tr.exit_value, 2)} · ${reasonTxt(tr.exit_reason)}`, color: (tr.net_pnl ?? 0) >= 0 ? "#22c55e" : "#ef4444", dash: false });
  return <LineChart series={series} refs={refs} height={height} fullDay={false} xFmt={timeFmtS} yFmt={(v) => fmt(v, 2)}
    aria={`Trade ${tr.strategy}: value, stops and target from entry to exit`} />;
}

/** Manual exit of an open PAPER position (Manoj, 8 Dec 2026), next to the ratchet and automatic exits. It places a
 *  paper exit order at once, filled at the executable bid like every other exit. No live order is ever sent. */
export function ManualExitButton({ tradeId, status, onDone }: { tradeId: string; status: string; onDone?: () => void }) {
  const [state, setState] = useState<"idle" | "busy" | "done" | string>("idle");
  if (status !== "OPEN" && state !== "done") return null;
  const go = async () => {
    if (!window.confirm("Exit this paper position now at the current bid?")) return;
    setState("busy");
    try {
      await post(`/api/trades/${tradeId}/exit`, {});
      setState("done");
      onDone?.();
    } catch (e: any) {
      setState(`Could not exit: ${e.message || e}`);
    }
  };
  if (state === "done") return <Badge kind="warn">EXIT REQUESTED</Badge>;
  return (
    <span>
      <button className="danger" onClick={go} disabled={state === "busy"} title="Close this paper position now (paper only)">
        {state === "busy" ? "Exiting…" : "Exit now (manual)"}
      </button>
      {state !== "idle" && state !== "busy" && <span className="small neg"> {state}</span>}
    </span>
  );
}

function TradeDetail({ tr }: { tr: any }) {
  const cd = tr.cost_detail ?? {};
  return (
    <div className="jr-detail">
      {tr.status === "OPEN" && <p><ManualExitButton tradeId={tr.trade_id} status={tr.status} /> <span className="small muted">The ratchet and automatic exits keep running until you press it.</span></p>}
      <div className="tiles four">
        <Tile label="Entry" value={fmt(tr.entry_value, 2)} sub={`${t(tr.entry_ist)} · ${tr.entry_trigger ?? ""}`} />
        <Tile label="Exit" value={tr.exit_value == null ? (tr.status === "CLOSED" ? "—" : "open") : fmt(tr.exit_value, 2)} sub={`${t(tr.exit_ist)} · ${reasonTxt(tr.exit_reason)}`} />
        <Tile label="Initial stop / target" value={`${fmt(tr.initial_stop, 2)} / ${fmt(tr.target, 2)}`} sub={`risk 1R = ${fmt(tr.R, 2)} per unit`} />
        <Tile label="Final ratchet stop" value={fmt(tr.final_stop, 2)} sub={`${tr.ratchet_steps?.length ?? 0} ratchet steps`} />
        <Tile label="Gross P&L" value={inr(tr.gross_pnl ?? tr.open_pnl)} cls={pnlCls(tr.gross_pnl ?? tr.open_pnl)} sub={tr.gross_pnl == null ? "open, at the bid" : `${tr.qty} units`} />
        <Tile label="Costs" value={inr(tr.costs)} sub="brokerage, STT, exchange, GST, stamp" />
        <Tile label="Net P&L" value={inr(tr.net_pnl)} cls={pnlCls(tr.net_pnl)} sub={tr.held_min != null ? `held ${fmt(tr.held_min, 1)} min` : ""} />
        <Tile label="Best / worst move" value={`+${fmt(tr.mfe, 2)} / ${fmt(tr.mae, 2)}`} sub="per unit (MFE / MAE)" />
      </div>
      <h4 className="small">Entry to exit</h4>
      <TradeChart tr={tr} />
      <h4 className="small">Ratchet steps</h4>
      <RatchetSteps tr={tr} />
      {cd.total != null && <p className="small muted">Costs: {Object.entries(cd).filter(([k, v]) => typeof v === "number" && k !== "total").map(([k, v]) => `${k.replace(/_/g, " ")} ${inr(v)}`).join(" · ")}.</p>}
    </div>
  );
}

/** Each ratchet step with the stop it set and the P&L it locked (moved here from the Session log, 9 Dec 2026). */
export function RatchetSteps({ tr }: { tr: any }) {
  return (
    <>
      {!tr.ratchet_steps?.length ? <p className="small muted">The ratchet never activated: the position did not gain enough (it starts at the configured share of 1R) before it closed.</p> :
        <Table dense rows={[
          { k: "entry", t: t(tr.entry_ist), from: "—", to: "entry", stop: tr.initial_stop, value: tr.entry_value, locked: (tr.initial_stop - tr.entry_value) * tr.qty, reason: "initial stop" },
          ...tr.ratchet_steps.map((s: any, i: number) => ({ k: i, t: t(s.t), from: stateTxt(s.from), to: stateTxt(s.to), stop: s.stop_to, prev: s.stop_from, value: s.value, locked: s.locked_pnl, reason: s.reason })),
          ...(tr.exit_ms ? [{ k: "exit", t: t(tr.exit_ist), from: "", to: "closed (realised, before costs)", stop: tr.final_stop, value: tr.exit_value, locked: tr.gross_pnl, reason: reasonTxt(tr.exit_reason) }] : []),
        ]} cols={[
          { k: "t", label: "Time (IST)" }, { k: "from", label: "From" }, { k: "to", label: "To" },
          { k: "stop", label: "Stop", num: true, r: (r) => <>{r.prev != null && <span className="muted small">{fmt(r.prev, 2)} → </span>}{fmt(r.stop, 2)}</> },
          { k: "value", label: "Value then", num: true, r: (r) => fmt(r.value, 2) },
          { k: "locked", label: "P&L locked by the stop", num: true, r: (r) => <span className={pnlCls(r.locked)}>{inr(r.locked)}</span> },
          { k: "reason", label: "Why", r: (r) => <span className="small">{r.reason}</span> },
        ]} />}
    </>
  );
}

export function TradeJournal() {
  const { data: j, error } = usePoll<any>("/api/journal", 5000);
  const [open, setOpen] = useState<string | null>(null);
  if (!j) return <Card title="Trading journal"><Empty>{error ? `Journal unavailable: ${error}` : "Loading…"}</Empty></Card>;
  const trades: any[] = j.trades ?? [];
  const sel = trades.find((x) => x.trade_id === open) ?? trades[trades.length - 1];
  const tot = j.totals ?? {};
  return (
    <div className="grid">
      <Card title="Trading journal" className="span2" right={<Badge kind="warn">PAPER ONLY</Badge>}>
        <p className="small">Session: {j.session ?? "—"}</p>
        <div className="tiles four">
          <Tile label="Trades" value={tot.trades ?? 0} sub={`${tot.closed ?? 0} closed · ${tot.wins ?? 0} won`} />
          <Tile label="Gross P&L (closed)" value={inr(tot.gross)} cls={pnlCls(tot.gross)} />
          <Tile label="Costs" value={inr(tot.costs)} />
          <Tile label="Net P&L (closed)" value={inr(tot.net)} cls={pnlCls(tot.net)} />
        </div>
        {!trades.length ? <Empty>No paper trade in this session yet. The engine trades only when a candidate passes every gate; see Strategy › candidates for why each one was passed or blocked.</Empty> :
          <Table dense rows={trades} cols={[
            { k: "sel", label: "", r: (r) => <button className="link" onClick={() => setOpen(r.trade_id)}>{sel?.trade_id === r.trade_id ? "▶ shown" : "Show"}</button> },
            { k: "u", label: "Index", r: (r) => r.underlying },
            { k: "s", label: "Strategy", r: (r) => <span className="small">{r.strategy}</span> },
            { k: "legs", label: "Legs", r: (r) => <span className="small">{r.legs.join(" / ")}</span> },
            { k: "in", label: "Entry time", r: (r) => t(r.entry_ist) },
            { k: "ep", label: "Entry", num: true, r: (r) => fmt(r.entry_value, 2) },
            { k: "sl", label: "Stop → ratchet", num: true, r: (r) => `${fmt(r.initial_stop, 2)} → ${fmt(r.final_stop, 2)}` },
            { k: "tg", label: "Target", num: true, r: (r) => fmt(r.target, 2) },
            { k: "out", label: "Exit time", r: (r) => (r.exit_ist ? t(r.exit_ist) : <Badge kind="info">OPEN</Badge>) },
            { k: "xp", label: "Exit", num: true, r: (r) => (r.exit_value == null ? "—" : fmt(r.exit_value, 2)) },
            { k: "why", label: "Exit reason", r: (r) => <span className="small">{reasonTxt(r.exit_reason)}</span> },
            { k: "rs", label: "Ratchet", num: true, r: (r) => r.ratchet_steps.length },
            { k: "g", label: "Gross", num: true, r: (r) => <span className={pnlCls(r.gross_pnl ?? r.open_pnl)}>{inr(r.gross_pnl ?? r.open_pnl)}</span> },
            { k: "c", label: "Costs", num: true, r: (r) => inr(r.costs) },
            { k: "n", label: "Net", num: true, r: (r) => <b className={pnlCls(r.net_pnl)}>{inr(r.net_pnl)}</b> },
          ]} />}
        <p className="small muted">{j.note}</p>
      </Card>
      {sel && <Card title={`Trade ${t(sel.entry_ist)} · ${sel.underlying} · ${sel.strategy}`} className="span2"
        right={<Badge kind={sel.net_pnl == null ? "info" : sel.net_pnl >= 0 ? "ok" : "bad"}>{sel.net_pnl == null ? "OPEN" : `NET ${inr(sel.net_pnl)}`}</Badge>}>
        <TradeDetail tr={sel} />
      </Card>}
    </div>
  );
}
