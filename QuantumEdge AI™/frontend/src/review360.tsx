/* 360° trade review (Manoj, 9 Dec 2026): every journal trade from every angle, with rule-based diagnosis tags.
 * Data: /api/jbook/review360 (built only from what each trade saved; nothing estimated). Also saved as
 * <data>/journal/review360.csv. Display only: nothing here changes a trading decision. */
import React, { useState } from "react";
import { fmt, inr, usePoll } from "./api";
import { TradeChartsById } from "./tradecharts";
import { Badge, Card, Empty, Table } from "./ui";

const SECTIONS: [string, string][] = [
  ["id", "Identity"], ["timing", "Timing"], ["market", "Market at entry"], ["regime", "Regime at entry"],
  ["signal", "Signal, ORACLE and checklist"], ["option", "Option and Greeks"], ["plan", "Plan (stop, target, risk, costs)"],
  ["path", "Path while open"], ["outcome", "Outcome"],
];

const LABEL: Record<string, string> = {
  R_points: "R (premium points)", R_pct_of_premium: "R as % of premium", R_in_index_points: "R in index points",
  planned_reward_to_risk: "Planned reward : risk", costs_pct_of_risk: "Costs % of risk", breakeven_move_R: "Move needed to cover costs (R)",
  mfe_R: "Best move in favour (R)", mae_R: "Worst move against (R)", min_to_mfe: "Minutes to best", min_to_mae: "Minutes to worst",
  first_min_change: "Change in first minute", net_R: "Net result (R)", capture_of_peak: "Share of peak kept",
  giveback_points: "Given back from peak (points)", costs_pct_of_gross: "Costs % of gross",
};

function val(v: any): React.ReactNode {
  if (v === null || v === undefined || v === "") return "—";
  if (Array.isArray(v)) return v.length ? v.join(", ") : "—";
  if (typeof v === "object") return Object.entries(v).map(([k, x]: any) => `${k}: ${typeof x === "object" && x ? Object.values(x).filter((y) => y !== null).join(" ") : fmt(x)}`).join(" · ") || "—";
  if (typeof v === "boolean") return v ? "yes" : "no";
  return fmt(v);
}

function Detail({ t, tags }: { t: any; tags: Record<string, { text: string; kind: string }> }) {
  return (
    <div className="stack">
      <p><b>{t.verdict}</b></p>
      <div className="row" style={{ gap: 6, flexWrap: "wrap" }}>
        {t.tags.map((k: string) => <Badge key={k} kind={tags[k]?.kind === "good" ? "ok" : "bad"} title={tags[k]?.text}>{k.replace(/_/g, " ")}</Badge>)}
      </div>
      <ul className="small">{t.tags.map((k: string) => <li key={k}><b>{k.replace(/_/g, " ").toLowerCase()}</b>: {tags[k]?.text}</li>)}</ul>
      <div className="grid three">
        {SECTIONS.map(([key, title]) => (
          <div key={key} className="card" style={{ padding: 8 }}>
            <h4 style={{ margin: "0 0 4px" }}>{title}</h4>
            <table className="dense"><tbody>
              {Object.entries(t[key] || {}).map(([k, v]) => <tr key={k}><td className="muted small">{LABEL[k] || k.replace(/_/g, " ")}</td><td className="small">{val(v)}</td></tr>)}
            </tbody></table>
          </div>
        ))}
      </div>
    </div>
  );
}

export function Review360({ src, onOpen }: { src: string; onOpen?: (id: string) => void }) {
  const [period, setPeriod] = useState("all");
  const [sel, setSel] = useState<string | null>(null);
  const { data, error } = usePoll<any>(`/api/jbook/review360?source=${src}&period=${period}`, 30000);
  if (error) return <Empty>Could not load the 360° review: {error}</Empty>;
  if (!data) return <Empty>Loading…</Empty>;
  const s = data.summary || {};
  const tags = data.tags || {};
  const trades = [...(data.trades || [])].reverse();
  const cur = trades.find((t: any) => t.id.trade_id === sel);
  const tagRows = Object.keys(tags).map((k) => ({ k, text: tags[k].text, kind: tags[k].kind, w: s.tags_in_wins?.[k] ?? 0, l: s.tags_in_losses?.[k] ?? 0 }))
    .filter((r) => r.w + r.l > 0).sort((a, b) => (b.l - b.w) - (a.l - a.w));
  return (
    <div className="stack">
      <Card title="360° trade review — why trades win or lose" right={
        <span className="row" style={{ gap: 6 }}>
          <select value={period} onChange={(e) => setPeriod(e.target.value)}>
            {["today", "week", "month", "30d", "all"].map((p) => <option key={p} value={p}>{p}</option>)}
          </select>
          <a className="btn" href={`/api/jbook/review360.csv?source=${src}&period=${period}`}>Download CSV</a>
          <Badge kind="info">RULE-BASED</Badge>
          {s.sample === "SMALL SAMPLE" && <Badge kind="warn" title="Fewer than 30 closed trades: treat every rate as a hint, not a finding">SMALL SAMPLE · {s.closed}</Badge>}
        </span>}>
        {!s.closed ? <Empty>No closed trade for this choice yet.</Empty> : (
          <div className="stack">
            <div className="grid three">
              <div><div className="muted small">Closed trades</div><b>{s.closed}</b> ({s.wins} won, {s.losses} lost)</div>
              <div><div className="muted small">Win rate</div><b>{fmt(100 * s.win_rate, 0)}%</b></div>
              <div><div className="muted small">Net P&amp;L (after costs)</div><b>{inr(s.net_total)}</b> <span className="muted small">costs {inr(s.costs_total)}</span></div>
              <div><div className="muted small">Average win / loss</div><b>{inr(s.avg_win)} / {inr(s.avg_loss)}</b> <span className="muted small">{fmt(s.avg_win_R)}R / {fmt(s.avg_loss_R)}R</span></div>
              <div><div className="muted small">Payoff (avg win ÷ avg loss)</div><b>{fmt(s.payoff_ratio)}</b></div>
              <div><div className="muted small">Win rate needed to break even</div><b>{s.breakeven_win_rate != null ? `${fmt(100 * s.breakeven_win_rate, 0)}%` : "—"}</b></div>
            </div>
            <p className="small muted">
              Read it this way: when the average win is much smaller than the average loss, even a win rate above 50% loses money.
              The win rate needed to break even is 1 ÷ (1 + payoff). Tags below are fixed rules on what each trade saved at entry and while open.
            </p>
          </div>)}
      </Card>
      {tagRows.length > 0 && (
        <Card title="Warning signs: how often each tag appeared in winners and losers">
          <Table dense cols={[
            { k: "k", label: "Tag", r: (r) => <Badge kind={r.kind === "good" ? "ok" : "bad"}>{r.k.replace(/_/g, " ")}</Badge> },
            { k: "l", label: "In losers", num: true }, { k: "w", label: "In winners", num: true },
            { k: "text", label: "Meaning" },
          ]} rows={tagRows} />
        </Card>)}
      <Card title="Every trade">
        <Table dense cols={[
          { k: "d", label: "Day / entry", r: (t) => `${t.id.day} ${t.timing.entry ?? ""}` },
          { k: "s", label: "Setup", r: (t) => `${t.id.underlying} ${t.id.strategy_id} ${t.id.direction === "BULLISH" ? "▲" : "▼"} ${t.id.entry_path ?? ""}` },
          { k: "rg", label: "Regime", r: (t) => `${t.regime.name ?? "—"} (${fmt(t.regime.confidence)})` },
          { k: "adx", label: "ADX / RVOL", r: (t) => `${fmt(t.market.adx, 0)} / ${fmt(t.market.rvol)}` },
          { k: "rp", label: "R % prem", num: true, r: (t) => fmt(t.plan.R_pct_of_premium, 1) },
          { k: "cr", label: "Costs % risk", num: true, r: (t) => fmt(t.plan.costs_pct_of_risk, 1) },
          { k: "mfe", label: "Best (R)", num: true, r: (t) => fmt(t.path.mfe_R) },
          { k: "nr", label: "Net (R)", num: true, r: (t) => fmt(t.outcome.net_R) },
          { k: "net", label: "Net ₹", num: true, r: (t) => <span className={t.outcome.net_pnl > 0 ? "pos" : t.outcome.net_pnl < 0 ? "neg" : ""}>{inr(t.outcome.net_pnl)}</span> },
          { k: "x", label: "Exit", r: (t) => String(t.outcome.exit_reason ?? "").replace("EXIT_", "") },
          { k: "tags", label: "Tags", r: (t) => `${t.tags.length}` },
          { k: "o", label: "", r: (t) => <span className="row" style={{ gap: 4 }}>
            <button className="link" onClick={() => setSel(sel === t.id.trade_id ? null : t.id.trade_id)}>{sel === t.id.trade_id ? "Hide 360°" : "360°"}</button>
            {onOpen && <button className="link" onClick={() => onOpen(t.id.trade_id)}>chart</button>}
          </span> },
        ]} rows={trades} />
      </Card>
      {cur && <Card title={`360° — ${cur.id.underlying} ${cur.id.strategy_id} ${cur.id.strategy_name ?? ""} · ${cur.id.day} ${cur.timing.entry ?? ""}`}><TradeChartsById key={cur.id.trade_id} id={cur.id.trade_id} /><Detail t={cur} tags={tags} /></Card>}
    </div>
  );
}
