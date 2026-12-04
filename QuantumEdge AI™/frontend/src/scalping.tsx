/* Scalping Engine (Manoj's top-10 scalping specification): identification only, never orders. */
import { fmt, istTime, usePoll } from "./api";
import { Badge, Card, Empty, Table } from "./ui";

const PERM_KIND: Record<string, string> = {
  "ELIGIBLE FOR VALIDATION": "ok", OBSERVE: "warn", REJECTED: "bad", "NO TRADE": "muted", UNAVAILABLE: "muted",
};
const STATE_KIND: Record<string, string> = { TRIGGERED: "ok", DEVELOPING: "warn", "NOT PRESENT": "muted", UNAVAILABLE: "muted" };
const dir = (d: number | string) => (d === 1 || d === "BULLISH" ? <span className="pos">▲ bullish</span> : d === -1 || d === "BEARISH" ? <span className="neg">▼ bearish</span> : <span className="muted">neutral</span>);

function ScoreBar({ v }: { v?: number | null }) {
  if (v == null) return <span className="muted">—</span>;
  const c = v >= 75 ? "var(--ok)" : v >= 60 ? "var(--warn)" : "var(--bad)";
  return (
    <span style={{ display: "inline-flex", alignItems: "center", gap: 6 }}>
      <span style={{ width: 70, height: 6, background: "var(--line, #334)", borderRadius: 3, overflow: "hidden" }}>
        <span style={{ display: "block", width: `${Math.min(100, v)}%`, height: "100%", background: c }} />
      </span>
      <b>{fmt(v, 0)}</b>
    </span>
  );
}

export function ScalpingEngine({ focus }: { focus: string }) {
  const { data: v } = usePoll<any>(`/api/scalping/${focus}`, 4000);
  if (!v) return <Card title="Scalping engine"><Empty>Loading…</Empty></Card>;
  if (v.status !== "OK") return <Card title={`Scalping engine · ${focus}`}><Empty>{v.note ?? v.detail ?? "Waiting for 1-minute bars."}</Empty></Card>;
  const L = v.levels ?? {};
  const prim = (v.setups ?? []).find((s: any) => s.sid === v.primary);
  return (
    <div className="grid two">
      <Card title={`Current read · ${focus}`} className="span2" right={<span><Badge kind={PERM_KIND[v.permission] ?? "muted"}>{v.permission}</Badge> <Badge kind="warn">UNVALIDATED</Badge></span>}>
        <Table dense cols={[{ k: "k", label: "" }, { k: "v", label: "" }]} rows={[
          { k: "Market regime", v: <>{v.market_regime?.engine ?? "—"} · structure {v.market_regime?.structure} · volatility {v.market_regime?.volatility ?? "—"}</> },
          { k: "Session", v: v.session },
          { k: "Primary / secondary / alternative", v: `${prim ? `${prim.sid} ${prim.name}` : "none"} / ${v.secondary ?? "—"} / ${v.alternative ?? "—"}` },
          { k: "Direction", v: dir(v.direction) },
          { k: "Evidence", v: (v.evidence ?? []).join("; ") || "—" },
          { k: "Contradicting evidence", v: (v.contradicting ?? []).join("; ") || "—" },
          { k: "Entry trigger", v: v.entry_trigger ?? "—" },
          { k: "Invalidation", v: v.invalidation ?? "—" },
          { k: "Stop / targets (index points)", v: v.stop ? `${fmt(v.stop, 1)} / ${(v.targets ?? []).map((t: number) => fmt(t, 1)).join(", ")}` : "—" },
          { k: "Risk/reward", v: v.risk_reward != null ? `${fmt(v.risk_reward, 2)} (first target, before costs)` : "—" },
          { k: "Expected path (30 min)", v: v.expected_path ? `P10 ${fmt(v.expected_path.p10, 0)} · P50 ${fmt(v.expected_path.p50, 0)} · P90 ${fmt(v.expected_path.p90, 0)} — ${v.expected_path.status}` : "—" },
          { k: "Options structure", v: v.options_structure ?? "—" },
          { k: "Score", v: <><ScoreBar v={v.strategy_score} /> strategy · universal {fmt(v.score, 0)} · {v.classification ?? "—"}</> },
          { k: "Confidence", v: v.confidence },
          { k: "Data", v: `${v.bars} bars to ${istTime(v.as_of_ms)} IST · volume/OI ${v.data_quality?.volume_oi} · profile ${v.data_quality?.profile} · delta ${v.data_quality?.delta}` },
        ]} />
      </Card>
      <Card title="Ten setups now" className="span2">
        <Table dense cols={[
          { k: "sid", label: "ID" }, { k: "name", label: "Strategy" }, { k: "priority", label: "Priority" },
          { k: "state", label: "State", r: (s) => <Badge kind={STATE_KIND[s.state] ?? "muted"}>{s.state}</Badge> },
          { k: "direction", label: "Direction", r: (s) => s.direction ? dir(s.direction) : "—" },
          { k: "strategy_score", label: "Strategy score", r: (s) => s.state === "UNAVAILABLE" ? "—" : <ScoreBar v={s.strategy_score} /> },
          { k: "cov", label: "Coverage", num: true, r: (s) => `${s.strategy_coverage ?? 0}%` },
          { k: "rr", label: "R:R", num: true, r: (s) => fmt(s.rr, 2) },
          { k: "permission", label: "Permission", r: (s) => <span title={(s.permission_notes ?? []).join("; ")}><Badge kind={PERM_KIND[s.permission] ?? "muted"}>{s.permission}</Badge></span> },
          { k: "why", label: "Evidence / note", r: (s) => <span className="small">{s.note ?? [...(s.evidence ?? []), ...(s.contra ?? []).map((c: string) => `✗ ${c}`)].join("; ")}</span> },
        ]} rows={v.setups ?? []} />
        <p className="small muted">Strategy score uses only the components each strategy relies on, so a VWAP pullback is not marked down for having no liquidity sweep. Missing data is left out and the score is rescaled; coverage shows how much of the weight had data. Below 70% coverage a setup can be "Developing" at most. ELIGIBLE needs a trigger, a strategy score of 75 or more, R:R of at least 1.5 and a research session window (09:20–11:00, 11:15–13:15, 13:45–15:00).</p>
      </Card>
      <Card title="Score components (universal 100-point model)">
        <Table dense cols={[{ k: "n", label: "Component" }, { k: "w", label: "Weight", num: true }, { k: "v", label: "Primary setup", num: true }]}
          rows={Object.entries(v.weights ?? {}).map(([k, w]) => ({ n: v.component_names?.[k] ?? k, w, v: prim ? (prim.component_values?.[k] == null ? <span className="muted small">unavailable</span> : fmt(prim.component_values[k], 2)) : "—" }))} />
      </Card>
      <Card title="Levels (1-minute)">
        <Table dense cols={[{ k: "k", label: "" }, { k: "v", label: "", num: true }]} rows={[
          { k: "VWAP ± 2 SD", v: L.vwap ? `${fmt(L.vwap, 1)} ± ${fmt(2 * (L.vwap_sd ?? 0), 1)}` : "—" },
          { k: "EMA 9 / 20", v: `${fmt(L.ema9, 1)} / ${fmt(L.ema20, 1)}` },
          { k: "ATR 14 / 20 / 50", v: `${fmt(L.atr14, 1)} / ${fmt(L.atr20, 1)} / ${fmt(L.atr50, 1)}` },
          { k: "RVOL (20-bar)", v: fmt(L.rvol, 2) },
          { k: "Opening range 5 / 15 min", v: `${L.or5 ? `${fmt(L.or5.low, 0)}–${fmt(L.or5.high, 0)}` : "—"} / ${L.or15 ? `${fmt(L.or15.low, 0)}–${fmt(L.or15.high, 0)}` : "—"}` },
          { k: "Previous 15-min high / low", v: L.prev15 ? `${fmt(L.prev15.high, 1)} / ${fmt(L.prev15.low, 1)}` : "—" },
          { k: "POC / VAH / VAL (approx.)", v: L.profile ? `${fmt(L.profile.poc, 0)} / ${fmt(L.profile.vah, 0)} / ${fmt(L.profile.val, 0)}` : "—" },
          { k: "HVN / LVN (approx.)", v: L.profile ? `${(L.profile.hvn ?? []).slice(-4).map((x: number) => fmt(x, 0)).join(", ") || "—"} / ${(L.profile.lvn ?? []).slice(-4).map((x: number) => fmt(x, 0)).join(", ") || "—"}` : "—" },
          { k: "Futures OI change (15 bars)", v: L.oi_chg_15_pct != null ? `${fmt(L.oi_chg_15_pct, 2)}%` : "—" },
        ]} />
      </Card>
      <Card title="Shadow outcomes (no orders placed)" className="span2">
        {!(v.shadow?.by_strategy ?? []).length ? <Empty>No eligible setup has finished yet.</Empty> :
          <Table dense cols={[
            { k: "sid", label: "ID" }, { k: "name", label: "Strategy" }, { k: "n", label: "Setups", num: true },
            { k: "win_rate", label: "Win rate", num: true, r: (r) => `${fmt(r.win_rate, 0)}%` },
            { k: "expectancy_r", label: "Expectancy (R)", num: true, r: (r) => <span className={r.expectancy_r >= 0 ? "pos" : "neg"}>{fmt(r.expectancy_r, 2)}</span> },
            { k: "profit_factor", label: "Profit factor", num: true, r: (r) => fmt(r.profit_factor, 2) },
            { k: "avg_mae_r", label: "Avg MAE (R)", num: true }, { k: "avg_mfe_r", label: "Avg MFE (R)", num: true },
          ]} rows={v.shadow.by_strategy} />}
        {(v.shadow?.closed ?? []).length > 0 && <Table dense cols={[
          { k: "t0", label: "Signal", r: (r) => istTime(r.t0) }, { k: "sid", label: "ID" }, { k: "d", label: "Dir", r: (r) => dir(r.direction) },
          { k: "entry", label: "Entry", num: true, r: (r) => fmt(r.entry, 1) }, { k: "stop", label: "Stop", num: true, r: (r) => fmt(r.stop, 1) },
          { k: "target", label: "2R target", num: true, r: (r) => fmt(r.target, 1) }, { k: "exit", label: "Exit" },
          { k: "result_r", label: "Result (R)", num: true, r: (r) => <span className={r.result_r >= 0 ? "pos" : "neg"}>{fmt(r.result_r, 2)}</span> },
          { k: "mae_r", label: "MAE", num: true }, { k: "mfe_r", label: "MFE", num: true },
        ]} rows={v.shadow.closed.slice(0, 20)} />}
        <p className="small muted">{v.shadow?.note}</p>
      </Card>
      <Card title="Triggered setups today" className="span2">
        {!(v.log ?? []).length ? <Empty>No setup has triggered yet today.</Empty> :
          <Table dense cols={[
            { k: "t", label: "Time", r: (r) => istTime(r.t + 60000) }, { k: "sid", label: "ID" }, { k: "name", label: "Strategy" },
            { k: "d", label: "Dir", r: (r) => dir(r.direction) }, { k: "strategy_score", label: "Score", num: true, r: (r) => fmt(r.strategy_score, 0) },
            { k: "permission", label: "Permission", r: (r) => <Badge kind={PERM_KIND[r.permission] ?? "muted"}>{r.permission}</Badge> },
            { k: "entry", label: "Entry / stop", r: (r) => `${fmt(r.entry, 1)} / ${fmt(r.stop, 1)}` },
            { k: "c", label: "", r: (r) => r.catch_up ? <span className="small muted">rebuilt (catch-up)</span> : "" },
          ]} rows={v.log.slice(0, 60)} />}
        <p className="small muted">{v.rules}</p>
      </Card>
    </div>
  );
}
