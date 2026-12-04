/* Scalping Engine (Manoj's top-10 scalping specification): identification only, never orders. */
import { useEffect, useMemo, useRef, useState } from "react";
import { fmt, istTime, usePoll } from "./api";
import { CommentaryLines } from "./commentary";
import { COL, Level, LevelChart, Marker, Overlay } from "./levelchart";
import { Badge, Card, Empty, Table } from "./ui";

/** Which overlays each setup relies on (the chart shows those, plus the setup's entry, stop and targets). */
const USES: Record<string, string[]> = {
  SC01: ["vwap", "prev15"], SC02: ["vwap", "lvn", "hvn"], SC03: ["vwap", "sd1", "ema"], SC04: ["vwap", "or"],
  SC05: ["profile", "vwap"], SC06: ["vwap", "sd1", "sd2"], SC07: [], SC08: ["vwap", "ema", "sd1"],
  SC09: ["vwap", "prev15"], SC10: ["vwap", "prev15", "ema"],
};
const EV_KIND: Record<string, string> = { TRIGGERED: "ok", INVALIDATED: "bad", DEVELOPING: "warn" };

function SetupChart({ v, sid }: { v: any; sid: string }) {
  const S = v.series ?? {};
  const L = v.levels ?? {};
  const s = (v.setups ?? []).find((x: any) => x.sid === sid);
  const uses = USES[sid] ?? ["vwap"];
  const bars = useMemo(() => (S.t ?? []).map((t: number, i: number) => ({ t, o: S.o[i], h: S.h[i], l: S.l[i], c: S.c[i] })), [v]);
  const overlays: Overlay[] = useMemo(() => {
    const o: Overlay[] = [];
    const band = (k: number) => (S.vwap ?? []).map((x: number | null, i: number) => (x == null || S.vwap_sd?.[i] == null ? null : x + k * S.vwap_sd[i]));
    if (uses.includes("vwap")) o.push({ label: "VWAP", color: COL.vwap, values: S.vwap ?? [], width: 2 });
    if (uses.includes("sd1")) o.push({ label: "+1 SD", color: COL.sd1, values: band(1), dashed: true }, { label: "−1 SD", color: COL.sd1, values: band(-1), dashed: true });
    if (uses.includes("sd2")) o.push({ label: "+2 SD", color: COL.sd2, values: band(2), dashed: true }, { label: "−2 SD", color: COL.sd2, values: band(-2), dashed: true });
    if (uses.includes("ema")) o.push({ label: "EMA 9", color: COL.ema9, values: S.ema9 ?? [] }, { label: "EMA 20", color: COL.ema20, values: S.ema20 ?? [] });
    return o;
  }, [v, sid]);
  const levels: Level[] = useMemo(() => {
    const lv: Level[] = [];
    const or = L.or15 ?? L.or5;
    if (uses.includes("or") && or) lv.push({ price: or.high, label: `OR${L.or15 ? 15 : 5} high`, color: COL.or }, { price: or.low, label: `OR${L.or15 ? 15 : 5} low`, color: COL.or });
    if (uses.includes("prev15") && L.prev15) lv.push({ price: L.prev15.high, label: "prev 15m H", color: COL.prev, dashed: true }, { price: L.prev15.low, label: "prev 15m L", color: COL.prev, dashed: true });
    if (uses.includes("profile") && L.profile) lv.push({ price: L.profile.poc, label: "POC", color: COL.prof }, { price: L.profile.vah, label: "VAH", color: COL.prof, dashed: true }, { price: L.profile.val, label: "VAL", color: COL.prof, dashed: true });
    if (uses.includes("lvn") && L.profile) (L.profile.lvn ?? []).slice(-3).forEach((x: number) => lv.push({ price: x, label: "LVN", color: COL.lvn, dashed: true }));
    if (uses.includes("hvn") && L.profile) (L.profile.hvn ?? []).slice(-3).forEach((x: number) => lv.push({ price: x, label: "HVN", color: COL.prof, dashed: true }));
    if (s?.entry) lv.push({ price: s.entry, label: "entry", color: COL.entry });
    if (s?.stop) lv.push({ price: s.stop, label: "stop", color: COL.neg });
    (s?.targets ?? []).forEach((x: number, i: number) => lv.push({ price: x, label: `T${i + 1}`, color: COL.pos, dashed: true }));
    return lv;
  }, [v, sid]);
  const markers: Marker[] = useMemo(() => (v.events ?? []).filter((e: any) => e.sid === sid && (e.kind === "TRIGGERED" || e.kind === "INVALIDATED"))
    .map((e: any) => e.kind === "TRIGGERED"
      ? { t: e.t - 60000, above: e.direction < 0, color: e.direction > 0 ? COL.pos : COL.neg, text: `${sid} ${e.direction > 0 ? "long" : "short"}` }
      : { t: e.t - 60000, above: true, color: COL.neutral, text: "✗ invalid", shape: "square" as const }), [v, sid]);
  if (sid === "SC07") return <Empty>SC07 needs trade-side (aggressor) data for cumulative delta. The DhanHQ feed has none, so there is nothing honest to chart.</Empty>;
  return (
    <>
      <LevelChart bars={bars} overlays={overlays} levels={levels} markers={markers} height={380} aria={`${v.underlying} 1-minute chart for ${sid}`} />
      <p className="small muted">1-minute index bars. Shows what {sid} uses: {uses.map((u) => ({ vwap: "VWAP (futures volume)", sd1: "±1 SD", sd2: "±2 SD", ema: "EMA 9/20", or: "opening range", prev15: "previous 15-min high/low", profile: "POC/VAH/VAL (approx.)", lvn: "LVNs (approx.)", hvn: "HVNs (approx.)" } as any)[u]).join(", ")}{s?.entry ? ", and this setup's entry, stop and targets" : ""}. Arrows mark triggers; squares mark invalidations.</p>
    </>
  );
}

/** Browser notification + sound for new triggers and invalidations (only after the person turns it on). */
function useAlertSound(events: any[], on: boolean) {
  const seen = useRef<Set<string>>(new Set());
  const first = useRef(true);
  useEffect(() => {
    const fresh = (events ?? []).filter((e) => (e.kind === "TRIGGERED" || e.kind === "INVALIDATED") && !e.catch_up && !seen.current.has(`${e.t}${e.sid}${e.kind}`));
    fresh.forEach((e) => seen.current.add(`${e.t}${e.sid}${e.kind}`));
    if (first.current) { first.current = false; return; }
    if (!on || !fresh.length) return;
    try {
      const ctx = new AudioContext(); const o = ctx.createOscillator(); const g = ctx.createGain();
      o.frequency.value = fresh[0].kind === "TRIGGERED" ? 880 : 440; g.gain.value = 0.08; o.connect(g); g.connect(ctx.destination); o.start(); o.stop(ctx.currentTime + 0.25);
    } catch { /* no audio */ }
    try { if ("Notification" in window && Notification.permission === "granted") fresh.forEach((e) => new Notification(`QuantumEdge · ${e.kind} ${e.sid}`, { body: e.message })); } catch { /* */ }
  }, [events, on]);
}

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
  const [pick, setPick] = useState<string | null>(null);
  const [sound, setSound] = useState(() => { try { return localStorage.getItem("qe.scalpAlerts") === "1"; } catch { return false; } });
  useAlertSound(v?.events ?? [], sound);
  const toggleSound = () => {
    const nv = !sound; setSound(nv);
    try { localStorage.setItem("qe.scalpAlerts", nv ? "1" : "0"); } catch { /* */ }
    try { if (nv && "Notification" in window && Notification.permission === "default") Notification.requestPermission(); } catch { /* */ }
  };
  if (!v) return <Card title="Scalping engine"><Empty>Loading…</Empty></Card>;
  if (v.status !== "OK") return <Card title={`Scalping engine · ${focus}`}><Empty>{v.note ?? v.detail ?? "Waiting for 1-minute bars."}</Empty></Card>;
  const L = v.levels ?? {};
  const prim = (v.setups ?? []).find((s: any) => s.sid === v.primary);
  const jump = (sid?: string) => { if (!sid) return; setPick(sid); document.getElementById(`sc-${sid}`)?.scrollIntoView({ behavior: "smooth", block: "start" }); };
  const evs = (v.events ?? []).filter((e: any) => e.kind !== "DEVELOPING" || !e.catch_up);
  return (
    <div className="grid two">
      <Card title={`All ten engines · summary · ${focus}`} className="span2" right={<span className="muted small">bar to {istTime(v.as_of_ms)} IST · <Badge kind="warn">UNVALIDATED</Badge></span>}>
        <CommentaryLines lines={v.summary ?? []} onPick={(l) => jump(l.sid)} />
        <h4 className="cm-u" style={{ marginTop: 10 }}>Market read for scalping</h4>
        <CommentaryLines lines={v.commentary ?? []} onPick={(l) => jump(l.sid)} />
        <p className="small muted">Consolidated reading of every engine on the last closed 1-minute bar, refreshed every 4 seconds. Click a setup line to jump to its chart. Not a signal or an instruction.</p>
      </Card>
      <Card title="Scalping alerts" className="span2" right={<button className={sound ? "sm" : "ghost sm"} onClick={toggleSound} aria-pressed={sound}>{sound ? "🔔 Sound and pop-up on" : "🔕 Sound and pop-up off"}</button>}>
        {!evs.length ? <Empty>No trigger, invalidation or developing setup yet today.</Empty> :
          <Table dense cols={[
            { k: "t", label: "Time", r: (e) => istTime(e.t) },
            { k: "kind", label: "Alert", r: (e) => <Badge kind={EV_KIND[e.kind] ?? "muted"}>{e.kind}</Badge> },
            { k: "sid", label: "Setup", r: (e) => <button className="link" onClick={() => jump(e.sid)}>{e.sid}</button> },
            { k: "message", label: "What happened", r: (e) => <span className="small">{e.message}{e.catch_up ? <span className="muted"> (rebuilt from the morning, no alert raised)</span> : null}</span> },
          ]} rows={evs.slice(0, 12)} />}
        <p className="small muted">Triggers and invalidations on live bars are also raised in Smart Alerts (codes SCALP_TRIGGERED, SCALP_INVALIDATED). An invalidation means a bar crossed the stop level of a trigger from the last 30 minutes. Sound and pop-ups work while this page is open.</p>
      </Card>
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
          { k: "sid", label: "ID", r: (s) => <button className="link" onClick={() => jump(s.sid)} title="Go to this setup's chart">{s.sid}</button> }, { k: "name", label: "Strategy" }, { k: "priority", label: "Priority" },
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
      {(v.setups ?? []).map((x: any) => (
        <section key={x.sid} id={`sc-${x.sid}`} className={`card span2 ${pick === x.sid ? "sc-picked" : ""}`}>
          <header><h3>{x.sid} · {x.name} <span className="muted small">{x.category} · priority {x.priority}</span></h3>
            <span><Badge kind={STATE_KIND[x.state] ?? "muted"}>{x.state}</Badge>{x.direction ? <> {dir(x.direction)}</> : null}{" "}
              {x.state !== "UNAVAILABLE" && <><ScoreBar v={x.strategy_score} /> <Badge kind={PERM_KIND[x.permission] ?? "muted"}>{x.permission}</Badge></>}</span></header>
          <div className="card-body sc-setup">
            <div>{v.series ? <SetupChart v={v} sid={x.sid} /> : <Empty>Waiting for 1-minute bars.</Empty>}</div>
            <div><h4 className="cm-u">Live commentary · {x.sid}</h4><CommentaryLines lines={v.setup_commentary?.[x.sid] ?? []} /></div>
          </div>
        </section>
      ))}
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
      <Card title="Paper trades from setups" className="span2" right={<Badge kind={v.paper?.enabled ? "warn" : "muted"}>{v.paper?.enabled ? "ON · UNVALIDATED" : "OFF"}</Badge>}>
        <p className="small">A new trigger rated ELIGIBLE FOR VALIDATION places a <b>paper</b> trade: one long ATM {focus === "BANKNIFTY" ? "BANK NIFTY" : "NIFTY"} option (CE if bullish, PE if bearish), sized and checked by the normal risk limits and contract filters. It exits at the setup's stop on the index, the option target, after 15 minutes, or at square-off. These trades are UNVALIDATED until the setups pass walk-forward testing. Live trading stays locked.</p>
        {!(v.paper?.attempts ?? []).length ? <Empty>No trigger has been considered for a paper trade yet today.</Empty> :
          <Table dense cols={[
            { k: "ts_ms", label: "Time", r: (r) => istTime(r.ts_ms) }, { k: "sid", label: "ID" },
            { k: "d", label: "Dir", r: (r) => dir(r.direction) }, { k: "option", label: "Option", r: (r) => r.option ?? "—" },
            { k: "net_rr", label: "Net R:R", num: true, r: (r) => fmt(r.net_rr, 2) },
            { k: "outcome", label: "Outcome", r: (r) => <Badge kind={r.outcome === "ORDERED" ? "ok" : "muted"}>{r.outcome === "ORDERED" ? "PAPER ORDER" : "NOT ENTERED"}</Badge> },
            { k: "reasons", label: "Why not", r: (r) => (r.reasons ?? []).join(", ") || "—" },
          ]} rows={v.paper.attempts} />}
        {(v.paper?.trades ?? []).length > 0 && <Table dense cols={[
          { k: "trade_id", label: "Trade" }, { k: "strategy_id", label: "ID" }, { k: "status", label: "Status" },
          { k: "entry_value", label: "Entry", num: true, r: (r) => fmt(r.entry_value, 2) },
          { k: "exit_reason", label: "Exit", r: (r) => r.exit_reason ?? "—" },
          { k: "net_pnl", label: "Net P&L (₹)", num: true, r: (r) => r.net_pnl == null ? "—" : <span className={r.net_pnl >= 0 ? "pos" : "neg"}>{fmt(r.net_pnl, 0)}</span> },
        ]} rows={v.paper.trades} />}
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
