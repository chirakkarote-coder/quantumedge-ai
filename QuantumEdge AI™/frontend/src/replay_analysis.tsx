import { useState } from "react";
import { fmt, inr, post, usePoll } from "./api";
import { Badge, Card, Codes, Empty, Table, reasonText } from "./ui";

/* Complete trade analysis of the replayed day: what the engine did, every possible trade with the engine's
   verdict on it, scalping setups, and why decisions ended in NO TRADE. UNVALIDATED research. */

const pnl = (v: any) => <b className={v == null ? "muted" : v > 0 ? "pos" : v < 0 ? "neg" : ""}>{v == null ? "open" : inr(v)}</b>;
const VK: Record<string, string> = { "ENGINE TRADED": "ok", PASSED: "info", BLOCKED: "bad", "NOT A CANDIDATE": "muted" };
const heat = (v: number | null | undefined) => (v == null ? "" : v > 0 ? "heat-pos" : v < 0 ? "heat-neg" : "");

function Bars({ rows, max = 10 }: { rows: { code: string; n: number }[]; max?: number }) {
  const top = rows.slice(0, max);
  const m = Math.max(1, ...top.map((r) => r.n));
  if (!top.length) return <Empty>None.</Empty>;
  return (
    <div className="ra-bars">
      {top.map((r) => (
        <div key={r.code} title={r.code}><span>{reasonText(r.code)}</span><i style={{ width: `${(r.n / m) * 100}%` }} /><b>{r.n}</b></div>
      ))}
    </div>
  );
}

export function ReplayTradeAnalysis() {
  const { data: a, error } = usePoll<any>("/api/replay/analysis", 3000);
  const [u, setU] = useState("ALL");
  const [v, setV] = useState("ALL");
  const [variants, setVariants] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);
  if (!a) return <Card title="Trade analysis of this day" className="span2"><Empty>{error?.includes("409") ? "Open a past day to see its trade analysis." : error ?? "Loading…"}</Empty></Card>;
  const s = a.summary ?? {};
  const pt = (a.possible_trades ?? []).filter((r: any) => (u === "ALL" || r.u === u) && (v === "ALL" || r.verdict === v) && (variants || !r.variant));
  const bs = (a.by_strategy ?? []).filter((r: any) => (u === "ALL" || r.u === u) && (variants || !r.variant));
  const exp = async () => { try { const r = await post("/api/replay/analysis/export", {}); setMsg(`Saved to ${r.folder}`); } catch (e: any) { setMsg(String(e.message || e)); } };
  const dc = s.decision_counts ?? {};
  return (
    <>
      <Card title="Trade analysis of this day" className="span2" right={<span className="row"><Badge kind="warn">UNVALIDATED</Badge><Badge kind={a.fidelity === "RECORDED" ? "ok" : "warn"}>{a.money}</Badge></span>}>
        <p className="small muted">Every trade the platform could have taken on this day up to the replay clock, built from the replayed quotes. It updates as the day plays. No order is placed by this analysis.</p>
        <div className="tiles six">
          <div><span>5-minute decisions</span><b>{s.decisions ?? 0}</b><small className="muted">{Object.entries(dc).map(([k, n]) => `${String(k).replace(/_/g, " ").toLowerCase()} ${n}`).join(" · ")}</small></div>
          <div className={heat(s.engine?.total)}><span>Engine paper trades</span><b>{s.engine?.placed ?? 0}</b><small>{s.engine?.n ? <>net {inr(s.engine.total)} · {s.engine.wins}/{s.engine.n} won</> : "none closed"}</small></div>
          <div className={heat(s.possible?.total)}><span>Possible trades (all strategies)</span><b>{s.possible?.n ?? 0}</b><small>{s.possible?.n ? <>net {inr(s.possible.total)} · {fmt(s.possible.win_pct, 0)}% won</> : ""}{s.possible?.open ? ` · ${s.possible.open} open` : ""}</small></div>
          <div className={heat(s.possible_passed?.total)}><span>…that passed the engine's gates</span><b>{s.possible_passed?.n ?? 0}</b><small>{s.possible_passed?.n ? <>net {inr(s.possible_passed.total)} · {fmt(s.possible_passed.win_pct, 0)}% won</> : "none"}</small></div>
          <div className={heat(s.possible_blocked?.total)}><span>…that the gates blocked</span><b>{s.possible_blocked?.n ?? 0}</b><small>{s.possible_blocked?.n ? <>net {inr(s.possible_blocked.total)} · {fmt(s.possible_blocked.win_pct, 0)}% won</> : "none"}</small></div>
          <div className={heat(s.scalps?.total_r)}><span>Scalping setups</span><b>{s.scalps?.n ?? 0}</b><small>{s.scalps?.closed ? <>{fmt(s.scalps.total_r, 2)} R total · {s.scalps.wins}/{s.scalps.closed} won</> : "none closed"}</small></div>
        </div>
        <div className="row small" style={{ gap: 16, marginTop: 8 }}>
          {s.best && <span>Best: <b className="pos">{s.best.sid} {s.best.u} {s.best.entry}→{s.best.exit} {inr(s.best.net)}</b></span>}
          {s.worst && <span>Worst: <b className="neg">{s.worst.sid} {s.worst.u} {s.worst.entry}→{s.worst.exit} {inr(s.worst.net)}</b></span>}
          <span className="spacer" />
          <button className="ghost sm" onClick={exp}>Save as CSV</button>{msg && <span className="muted">{msg}</span>}
        </div>
      </Card>
      <Card title="Why decisions ended in NO TRADE"><Bars rows={a.no_trade_reasons ?? []} /></Card>
      <Card title="Gates that blocked the possible trades"><Bars rows={a.gate_blocks ?? []} /></Card>
      <Card title="Paper trades the engine placed" className="span2">
        {!(a.engine_trades ?? []).length ? <Empty>The engine placed no paper trade on this day so far. The possible trades below show what each strategy would have done.</Empty> :
          <Table dense cols={[
            { k: "entry", label: "Entry" }, { k: "exit", label: "Exit", r: (r) => r.exit ?? "open" }, { k: "u", label: "Index" },
            { k: "sid", label: "Strategy" }, { k: "trigger", label: "Trigger" }, { k: "regime", label: "Regime" },
            { k: "ev", label: "Entry → last value", r: (r) => `${fmt(r.entry_value)} → ${fmt(r.last_value)}` },
            { k: "net", label: "Net P&L", num: true, r: (r) => pnl(r.net) }, { k: "exit_reason", label: "Exit reason", r: (r) => r.exit_reason ? reasonText(r.exit_reason) : "—" },
          ]} rows={a.engine_trades} />}
      </Card>
      <Card title="Result by strategy" className="span2" right={<span className="row small">
        <select value={u} onChange={(e) => setU(e.target.value)}><option value="ALL">Both indices</option><option value="NIFTY">NIFTY</option><option value="BANKNIFTY">BANK NIFTY</option></select>
        <label><input type="checkbox" checked={variants} onChange={(e) => setVariants(e.target.checked)} /> research variants</label></span>}>
        {!bs.length ? <Empty>No priced strategy could be opened yet (needs an option chain: index-only days have none).</Empty> :
          <Table dense cols={[
            { k: "name", label: "Strategy", r: (r) => <>{r.sid} · {r.name}</> }, { k: "u", label: "Index" }, { k: "n", label: "Trades", num: true },
            { k: "win_pct", label: "Won", num: true, r: (r) => r.n ? `${fmt(r.win_pct, 0)}%` : "—" },
            { k: "total", label: "Net total", num: true, r: (r) => pnl(r.total ?? null) }, { k: "avg", label: "Avg", num: true, r: (r) => inr(r.avg) },
            { k: "best", label: "Best", num: true, r: (r) => inr(r.best) }, { k: "worst", label: "Worst", num: true, r: (r) => inr(r.worst) },
            { k: "pb", label: "Gates passed / blocked", r: (r) => `${r.passed} / ${r.blocked}` },
          ]} rows={bs} />}
      </Card>
      <Card title={`Every possible trade (${pt.length})`} className="span2" right={<span className="row small">
        <select value={v} onChange={(e) => setV(e.target.value)}>{["ALL", "ENGINE TRADED", "PASSED", "BLOCKED", "NOT A CANDIDATE"].map((x) => <option key={x} value={x}>{x === "ALL" ? "Any verdict" : x}</option>)}</select></span>}>
        {!pt.length ? <Empty>None for this filter.</Empty> :
          <div className="ra-scroll"><Table dense cols={[
            { k: "entry", label: "Entry" }, { k: "exit", label: "Exit", r: (r) => r.exit ?? "open" }, { k: "u", label: "Index" },
            { k: "sid", label: "Strategy", r: (r) => <span title={r.name}>{r.sid}</span> }, { k: "regime", label: "Regime at entry" },
            { k: "strikes", label: "Strikes", r: (r) => `${(r.strikes ?? []).join(" / ")} · ${r.expiry?.slice(5) ?? ""}` },
            { k: "px", label: "Debit → exit", r: (r) => `${fmt(r.debit)} → ${fmt(r.exit_value)}` },
            { k: "net", label: "Net / lot", num: true, r: (r) => pnl(r.net) },
            { k: "verdict", label: "Engine verdict", r: (r) => <Badge kind={VK[r.verdict] ?? "muted"}>{r.verdict}</Badge> },
            { k: "reasons", label: "Why", r: (r) => r.reasons?.length ? <Codes codes={r.reasons.slice(0, 3)} /> : <span className="muted">—</span> },
          ]} rows={pt} /></div>}
      </Card>
      <Card title={`Scalping setups (${(a.scalps ?? []).length})`} className="span2">
        {!(a.scalps ?? []).length ? <Empty>No scalping setup triggered so far.</Empty> :
          <Table dense cols={[
            { k: "entry", label: "Entry" }, { k: "exit", label: "Exit", r: (r) => r.exit ?? "open" }, { k: "u", label: "Index" }, { k: "sid", label: "Setup" },
            { k: "direction", label: "Side" }, { k: "lv", label: "Entry / stop / target", r: (r) => `${fmt(r.entry_px)} / ${fmt(r.stop)} / ${fmt(r.target)}` },
            { k: "r", label: "Result", num: true, r: (r) => <b className={r.r == null ? "muted" : r.r > 0 ? "pos" : "neg"}>{r.r == null ? "open" : `${fmt(r.r, 2)} R`}</b> },
            { k: "mm", label: "MAE / MFE", r: (r) => `${fmt(r.mae_r, 2)} / ${fmt(r.mfe_r, 2)} R` }, { k: "exit_reason", label: "Exit" },
          ]} rows={a.scalps} />}
      </Card>
      <Card title="How this analysis is built" className="span2">
        <ul className="small">{(a.method ?? []).map((m: string, i: number) => <li key={i}>{m}</li>)}</ul>
        {Object.keys(a.skipped ?? {}).length > 0 && <p className="small muted">Not priced: {Object.entries(a.skipped).map(([k, n]) => `${reasonText(k)} ${n}`).join(" · ")}</p>}
        <p className="small muted">Saved automatically as CSV when a chosen day finishes playing: data/csv/replay/{a.day}/.</p>
      </Card>
    </>
  );
}
