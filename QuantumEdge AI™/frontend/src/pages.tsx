import { useEffect, useState } from "react";
import { Reg } from "./glossary";
import { fmt, get, inr, istTime, post, usePoll } from "./api";
import { Badge, Card, Codes, DataState, Empty, Meter, Prov, Table, Tile, Unavailable, reasonText } from "./ui";
import { fcQ } from "./band";
import PriceChart from "./PriceChart";
import { Bars, Columns, LineChart, timeFmt } from "./charts";
import { AuditView, Legs, PnlChart, RealtimeCheck, pickFeatured } from "./views";
import { DhanLastPrices, GlobalMarkets, OtherIndices, Spark, UsYields } from "./context";
import { BreadthCard } from "./board";
import { IvHistoryPanel, OiChangePanel, PcrHistoryPanel, PcrLivePanel, UnusualVolumePanel } from "./options_history";

export const UNDERLYINGS = ["NIFTY", "BANKNIFTY"];
export type Go = (section: string, item: string) => void;

const dirOf = (r: any) => (r?.dimensions?.direction ?? "").replace(/_/g, " ");
const bandKind = (b?: string) => (b === "HIGH" ? "ok" : b === "MODERATE" ? "info" : "warn");
const decisionKind = (o: string) => (["ENTRY_VALID", "APPROVED", "REDUCED", "AUTHORISED_FOR_PAPER", "SELECTED"].includes(o) ? "ok" : "bad");
const f30 = (fc: any[]) => (fc ?? []).find((f) => f.horizon_min === 30) ?? (fc ?? []).filter((f) => f.horizon !== "close").slice(-1)[0];

/* ================= 01 DASHBOARD ================= */
export function Dashboard({ st, focus, go }: { st: any; focus: string; go: Go }) {
  const { data: rg } = usePoll<any>("/api/regime", 4000);
  const { data: sg } = usePoll<any>("/api/strategy", 4000);
  const { data: ex } = usePoll<any>("/api/execution", 3000);
  const { data: mk } = usePoll<any>("/api/market", 4000);
  const { data: op } = usePoll<any>(`/api/options/${focus}`, 5000);
  const { data: lg } = usePoll<any>("/api/learning", 6000);
  if (!st?.platform) return <Empty>Waiting for a session. Use “Session…” in the header to start a simulated day or a recorded replay.</Empty>;
  const r = rg?.regime?.[focus];
  const fc = f30(rg?.forecasts?.[focus]);
  const cands = sg?.candidates?.[focus] ?? [];
  const best = pickFeatured(cands);
  const net = ex?.pnl_series?.length ? ex.pnl_series[ex.pnl_series.length - 1].total : st.daily_pnl;
  const lim = st.risk_limits ?? {};
  const used = lim.daily ? Math.max(0, -(st.daily_pnl ?? 0)) / lim.daily : null;
  const sel = (sg?.selections ?? []).find((s: any) => s.underlying === focus);
  const ch = op?.chains?.[0];
  const allC = UNDERLYINGS.flatMap((u) => (sg?.candidates?.[u] ?? []).map((c: any) => ({ ...c, u })));
  const open = (ex?.positions ?? []).filter((p: any) => p.status !== "CLOSED");
  return (
    <div className="g12">
      <div className="c12 kpis6">
        <Tile label={`Regime · ${focus}`} value={r ? <Reg r={r} /> : "—"} sub={r ? `${dirOf(r)} · ${r.status}` : "no evaluation yet"} cls="regime" />
        <Tile label="Regime confidence" value={fmt(r?.confidence, 2)} sub={r ? <><Badge kind={bandKind(r.confidence_band)}>{r.confidence_band}</Badge> gate 0.65</> : "—"}><Meter value={r?.confidence} /></Tile>
        <Tile label="ORACLE outlook (30 m P50)" value={fc ? `${fc.p50 - fc.spot >= 0 ? "+" : ""}${fmt(fc.p50 - fc.spot, 1)} pts` : "—"} sub={fc ? (() => { const q = fcQ(fc); return <>likely {fmt(q.p25, 0)}–{fmt(q.p75, 0)} · wide {fmt(q.p10, 0)}–{fmt(q.p90, 0)} {q.cal ? <Badge kind="info">CALIBRATED TODAY</Badge> : <Badge kind="warn">UNCALIBRATED</Badge>}</>; })() : "—"} />
        <Tile label="Best strategy" value={best ? `${best.strategy_id} ${best.strategy_name}` : "None eligible"} sub={best ? <><Badge kind={best.state === "SELECTED" ? "ok" : "info"}>{best.state}</Badge> score {fmt(best.score, 1)}</> : sel?.decision?.replace(/_/g, " ")} />
        <Tile label="Daily net P&L (realised + open)" value={inr(net)} cls={(net ?? 0) < 0 ? "neg" : "pos"} sub={`realised ${inr(st.daily_pnl)}`} />
        <Tile label="Risk status" value={st.platform.state} cls={st.platform.state === "NORMAL" ? "pos" : "neg"} sub={`daily loss limit used ${used == null ? "—" : fmt(used * 100, 0) + "%"}`}><Meter value={used} kind={used != null && used > 0.7 ? "bad" : undefined} /></Tile>
      </div>

      <Card title={`${focus} · price chart with indicators and ORACLE`} className="c8" right={<button className="link" onClick={() => go("charts", "Chart Workspace")}>Open chart workspace</button>}>
        <PriceChart underlying={focus} forecasts={rg?.forecasts?.[focus]} />
      </Card>
      <div className="c4 stack">
        <MarketBrainCard u={focus} r={r} fc={fc} sel={sel} f={mk?.features?.[focus]} />
        <ExecutiveSummary st={st} r={r} fc={fc} best={best} sel={sel} alerts={lg?.alerts ?? []} />
      </div>

      <BreadthCard className="c3" compact />
      <Card title={`Greeks overview · ${focus} ATM`} className="c3" right={ch && <span className="muted small">{ch.expiry}</span>}>
        {!ch ? <Empty>No option chain yet.</Empty> : (() => {
          const a = ch.rows.find((x: any) => x.strike === ch.atm) ?? {};
          return <Table dense cols={[{ k: "g", label: "Greek" }, { k: "ce", label: `${ch.atm} CE`, num: true }, { k: "pe", label: `${ch.atm} PE`, num: true }]} rows={[
            { g: "Delta", ce: fmt(a.ce_delta, 3), pe: fmt(a.pe_delta, 3) }, { g: "Gamma", ce: fmt(a.ce_gamma, 5), pe: fmt(a.pe_gamma, 5) },
            { g: "Theta /day", ce: fmt(a.ce_theta, 2), pe: fmt(a.pe_theta, 2) }, { g: "Vega /1%", ce: fmt(a.ce_vega, 2), pe: fmt(a.pe_vega, 2) },
            { g: "IV %", ce: fmt(a.ce_iv, 2), pe: fmt(a.pe_iv, 2) }]} />;
        })()}
        {open.length > 0 && <p className="small muted">{open.length} open paper position(s): see Trading for leg Greeks.</p>}
      </Card>
      <Card title={`Option chain snapshot · ${focus}`} className="c3" right={<button className="link" onClick={() => go("options", "Option Chain Pro")}>Full chain</button>}>
        {!ch ? <Empty>No option chain yet.</Empty> : <>
          <Table dense cols={[
            { k: "ce_ltp", label: "CE", num: true, r: (x) => fmt(x.ce_ltp, 1) },
            { k: "strike", label: "Strike", r: (x) => <b className={x.strike === ch.atm ? "regime" : ""}>{x.strike}</b> },
            { k: "pe_ltp", label: "PE", num: true, r: (x) => fmt(x.pe_ltp, 1) },
          ]} rows={ch.rows.filter((x: any) => Math.abs(x.strike - ch.atm) <= 3 * ch.strike_step)} />
          <p className="small">PCR (OI) <b>{fmt(ch.pcr_oi, 2)}</b> · max pain <b>{fmt(ch.max_pain, 0)}</b> · ATM IV <b>{fmt(ch.atm_iv, 1)}%</b></p>
        </>}
      </Card>
      <Card title="Opportunity scanner" className="c3" right={<button className="link" onClick={() => go("strategy", "Strategy Comparison")}>All</button>}>
        <Table dense cols={[
          { k: "s", label: "Candidate", r: (c) => `${c.u === "BANKNIFTY" ? "BNF" : "NF"} ${c.strategy_id}` },
          { k: "state", label: "State", r: (c) => <Badge kind={c.state === "SELECTED" ? "ok" : c.state === "REJECTED" ? "bad" : "info"}>{c.state}</Badge> },
          { k: "score", label: "Score", num: true, r: (c) => fmt(c.score, 1) },
        ]} rows={[...allC].sort((a, b) => (b.score ?? -1) - (a.score ?? -1)).slice(0, 6)} />
      </Card>

      <Card title="Watchlist" className="c3">
        <Table dense cols={[
          { k: "i", label: "Instrument", r: (q) => q.instrument_id.startsWith("NSE_FUT_") ? q.instrument_id.replace("NSE_FUT_", "").replace(/_.*/, "") + " FUT" : q.instrument_id.replace("NSE_IDX_", "") },
          { k: "ltp", label: "LTP", num: true, r: (q) => fmt(q.ltp, 1) }, { k: "s", label: "State", r: (q) => <DataState ageMs={q.age_ms} prov={q.provenance} /> },
        ]} rows={mk?.quotes ?? []} />
      </Card>
      <Card title="Paper orders" className="c3" right={<button className="link" onClick={() => go("trading", "Orders & Fills")}>All</button>}>
        <Table dense cols={[{ k: "created", label: "Time", r: (o) => o.created.slice(11, 19) }, { k: "purpose", label: "Purpose" }, { k: "status", label: "Status", r: (o) => <Badge kind={o.status === "FILLED" ? "ok" : "warn"}>{o.status}</Badge> }]} rows={(ex?.orders ?? []).slice(0, 5)} />
      </Card>
      <Card title="Open positions" className="c3" right={<button className="link" onClick={() => go("trading", "Live Desk")}>Detail</button>}>
        {open.length === 0 ? <Empty>No open paper positions.</Empty> : <Table dense cols={[
          { k: "u", label: "Position", r: (p) => `${p.underlying} ${p.strategy_id}` }, { k: "ratchet", label: "Ratchet" },
          { k: "v", label: "Now", num: true, r: (p) => fmt(p.last_value) }, { k: "stop", label: "Stop", num: true, r: (p) => fmt(p.stop) },
        ]} rows={open} />}
      </Card>
      <Card title="Alerts" className="c3" right={<button className="link" onClick={() => go("alerts", "Smart Alerts")}>All</button>}>
        <Table dense cols={[{ k: "t", label: "Time", r: (a) => istTime(a.ts_ms) }, { k: "severity", label: "Sev." }, { k: "code", label: "Code", r: (a) => <code>{a.code}</code> }]} rows={(lg?.alerts ?? []).slice(0, 6)} />
      </Card>
    </div>
  );
}

export function MarketBrainCard({ u, r, fc, sel, f }: { u: string; r: any; fc: any; sel: any; f: any }) {
  if (!r) return <Card title={`AI Market Brain · ${u}`}><Empty>No regime yet: the first evaluation runs on the first closed 5-minute bar.</Empty></Card>;
  const bias = dirOf(r);
  return (
    <Card title={`AI Market Brain · ${u}`} right={<Badge kind={r.status === "CLASSIFIED" ? "ok" : "warn"}>{r.status}</Badge>}>
      <p className="conclusion">
        <b>{bias || "No"} bias</b> in <b><Reg r={r} plain /></b> with confidence <b>{fmt(r.confidence, 2)}</b> ({r.confidence_band}).{" "}
        {sel ? (sel.decision === "SELECTED" ? <>Strategy selected.</> : <>Decision: <b>{sel.decision.replace(/_/g, " ")}</b>.</>) : null}
      </p>
      {sel?.decision === "NO_TRADE" && <div className="small">Why not: <Codes codes={sel.no_trade_reasons} /></div>}
      <div className="kv small">
        <div><span>Composite D (−100…+100)</span><b className={r.composite_D > 0 ? "pos" : r.composite_D < 0 ? "neg" : ""}>{fmt(r.composite_D, 1)}</b></div>
        <div><span>Trend · momentum</span><b>{(r.dimensions?.trend_strength ?? "—").replace(/_/g, " ")} · {r.dimensions?.momentum ?? "—"}</b></div>
        <div><span>Volatility · participation</span><b>{(r.dimensions?.volatility ?? "—").replace(/_/g, " ")} · {r.dimensions?.participation ?? "—"}</b></div>
        <div><span>ORACLE 30 m (P25–P75 · P50)</span><b>{fc ? (() => { const q = fcQ(fc); return `${fmt(q.p25, 0)}–${fmt(q.p75, 0)} · ${fmt(q.p50, 0)}${q.cal ? " (calibrated)" : ""}`; })() : "—"}</b></div>
        <div><span>Invalidation</span><b>{fmt(r.invalidation?.level, 1)}</b></div>
        <div><span>Evidence coverage</span><b>{f ? `${fmt(f.coverage * 100, 0)}%` : "—"}</b></div>
      </div>
      <p className="small"><b>Supporting:</b> <Codes raw codes={r.supporting} /></p>
      <p className="small"><b>Conflicting:</b> <Codes raw codes={r.conflicting} /></p>
    </Card>
  );
}

function ExecutiveSummary({ st, r, fc, best, sel, alerts }: any) {
  const perm = st.live_lock === "ENGAGED" ? (st.platform.state === "NORMAL" ? "Paper entries allowed; live execution locked" : `Paper entries restricted (${st.platform.state}); live execution locked`) : "BLOCKED: live lock check failed";
  return (
    <Card title="Executive summary">
      <div className="kv small">
        <div><span>Market regime</span><b>{r ? `${r.regime_name} (${dirOf(r)})` : "—"}</b></div>
        <div><span>Forecast</span><b>{fc ? `${fc.p50 >= fc.spot ? "Up" : "Down"} ${fmt(Math.abs(fc.p50 - fc.spot), 1)} pts in 30 m (uncalibrated)` : "—"}</b></div>
        <div><span>Strategy outlook</span><b>{best ? `${best.strategy_id} ${best.state}` : sel ? sel.decision.replace(/_/g, " ") : "—"}</b></div>
        <div><span>Risk status</span><b>{st.platform.state}{st.risk?.halted_reason ? ` · ${st.risk.halted_reason}` : ""}</b></div>
        <div><span>Trading permission</span><b>{perm}</b></div>
        <div><span>Important alerts</span><b>{alerts.filter((a: any) => a.severity === "P1").length} P1 · {alerts.length} total</b></div>
      </div>
    </Card>
  );
}

export function MarketSnapshot() {
  const { data: mk } = usePoll<any>("/api/market", 3000);
  const { data: rg } = usePoll<any>("/api/regime", 5000);
  return (
    <div className="grid two">
      {UNDERLYINGS.map((u) => {
        const c = mk?.features?.[u]?.ctx ?? {};
        const q = (mk?.quotes ?? []).find((x: any) => x.instrument_id === `NSE_IDX_${u}`);
        const r = rg?.regime?.[u];
        return (
          <Card key={u} title={u} right={<DataState ageMs={q?.age_ms} prov={q?.provenance} />}>
            <div className="tiles">
              <Tile label="Spot" value={fmt(q?.ltp ?? c.close, 1)} />
              <Tile label="Futures · basis" value={fmt(c.fut_close, 1)} sub={`basis ${fmt(c.basis, 1)}`} />
              <Tile label="VWAP" value={fmt(c.vwap, 1)} sub={c.close && c.vwap ? `${c.close >= c.vwap ? "above" : "below"} by ${fmt(Math.abs(c.close - c.vwap), 1)}` : undefined} />
              <Tile label="Opening range (low)" value={fmt(c.orl, 0)} sub={`high ${fmt(c.orh, 0)}`} />
              <Tile label="ATM IV · PCR" value={`${fmt(c.atm_iv, 1)}%`} sub={`PCR (OI) ${c.pcr == null ? "—" : Number(c.pcr).toFixed(2)}`} />
              <Tile label="Regime" value={r ? r.regime_ref : "—"} sub={r?.regime_name} cls="regime" />
            </div>
          </Card>
        );
      })}
      <DhanLastPrices />
      <div className="span2"><OtherIndices compact /></div>
      <div className="span2"><GlobalMarkets groups={["US futures", "Currencies", "Commodities"]} title="Global context" /></div>
    </div>
  );
}

export function TransitionMatrix() {
  const { data } = usePoll<any>("/api/regime", 6000);
  return (
    <div className="grid two">
      {UNDERLYINGS.map((u) => {
        const m = data?.transition_matrix?.[u];
        const labels: string[] = m?.labels ?? [];
        const max = Math.max(1, ...labels.flatMap((a) => labels.map((b) => m.counts?.[a]?.[b] ?? 0)));
        return (
          <Card key={u} title={`${u} · regime transition matrix`} right={<span className="muted small">{m?.evaluations ?? 0} evaluations</span>}>
            {!labels.length ? <Empty>No regime history yet.</Empty> : (
              <div className="table-wrap"><table className="dense matrix">
                <thead><tr><th>From \ to</th>{labels.map((l) => <th key={l} className="num">{l}</th>)}</tr></thead>
                <tbody>{labels.map((a) => <tr key={a}><th>{a}</th>{labels.map((b) => { const v = m.counts?.[a]?.[b] ?? 0; return <td key={b} className="num" style={{ background: v ? `color-mix(in srgb, var(--ai) ${Math.round((v / max) * 60)}%, transparent)` : undefined }}>{v || ""}</td>; })}</tr>)}</tbody>
              </table></div>
            )}
            {m?.commentary && <div className="commentary" aria-live="polite">
              <h4>What it says now <Badge kind="info">INTERPRETATION · NOT A SIGNAL</Badge>{!m.commentary.judged && <> <Badge kind="warn">TOO FEW TRANSITIONS</Badge></>}</h4>
              <ul>{m.commentary.lines.map((l: string, i: number) => <li key={i}>{l}</li>)}</ul>
            </div>}
            <p className="small muted">Counts of consecutive 5-minute evaluations. The diagonal is a regime that persisted. Regime probability distribution: UNAVAILABLE (the rule classifier gives evidence scores, not probabilities).</p>
          </Card>
        );
      })}
    </div>
  );
}

export function PortfolioSummary() {
  const { data: p } = usePoll<any>("/api/portfolio", 3000);
  if (!p) return <Empty>Loading…</Empty>;
  return (
    <div className="grid two">
      <Card title="Portfolio summary (paper)" className="span2">
        <div className="tiles four">
          <Tile label="Paper capital" value={inr(p.capital)} />
          <Tile label="Cash available" value={inr(p.cash_available)} />
          <Tile label="Capital reserved (open premium)" value={inr(p.capital_reserved)} />
          <Tile label="Open exposure (at bid)" value={inr(p.open_exposure)} />
          <Tile label="Realised today" value={inr(p.realised_today)} cls={p.realised_today < 0 ? "neg" : "pos"} />
          <Tile label="Unrealised" value={inr(p.unrealised)} />
          <Tile label="Daily loss utilisation" value={p.daily_loss_used == null ? "—" : `${fmt(p.daily_loss_used * 100, 1)}%`}><Meter value={p.daily_loss_used} /></Tile>
          <Tile label="Premium-at-risk utilisation" value={p.premium_at_risk_used == null ? "—" : `${fmt(p.premium_at_risk_used * 100, 1)}%`}><Meter value={p.premium_at_risk_used} /></Tile>
        </div>
        <p className="small muted">Margin estimate: not applicable. {p.margin_note}</p>
      </Card>
    </div>
  );
}

export function DailyActivity({ focus }: { focus?: string }) {
  const { data: a } = usePoll<any>(`/api/activity${focus ? `?underlying=${focus}` : ""}`, 4000);
  if (!a) return <Empty>Loading…</Empty>;
  const nm = focus ? (focus === "BANKNIFTY" ? "BANK NIFTY" : "NIFTY 50") : "both indices";
  const items = [["Signals generated (5-minute evaluations)", a.signals_generated], ["Strategies evaluated", a.strategies_evaluated], ["Opportunities selected", a.opportunities_selected],
    ["Trades entered", a.trades_entered], ["Trades exited", a.trades_exited], ["Trades rejected (supervisor, entry or risk)", a.trades_rejected], ["NO TRADE decisions", a.no_trade_decisions]] as [string, number][];
  const reasons = Object.entries(a.no_trade_reasons ?? {}) as [string, number][];
  return (
    <div className="grid two">
      <Card title={`Daily activity · ${nm}`} className="span2">
        <div className="tiles seven">{items.map(([l, v]) => <Tile key={l} label={l} value={fmt(v, 0)} />)}</div>
      </Card>
      <Card title="Decision funnel"><Bars valueFmt={(v) => fmt(v, 0)} items={items.map(([label, value]) => ({ label, value }))} /></Card>
      <Card title="Authorisation decisions by type"><Bars valueFmt={(v) => fmt(v, 0)} items={Object.entries(a.by_type).map(([label, value]) => ({ label, value: value as number }))} /></Card>
      <Card title="Why NO TRADE (most frequent reasons)" className="span2">
        {!reasons.length ? <Empty>No NO TRADE decisions yet.</Empty> : <Bars valueFmt={(v) => fmt(v, 0)} items={reasons.map(([c, v]) => ({ label: `${reasonText(c)} (${c})`, value: v }))} />}
      </Card>
    </div>
  );
}

/* ================= 02 MARKET INTELLIGENCE ================= */
export function IndianMarkets({ focus }: { focus: string }) {
  const { data: mk } = usePoll<any>("/api/market", 3000);
  const { data: rg } = usePoll<any>("/api/regime", 5000);
  return (
    <div className="grid two">
      <Card title="NIFTY and BANK NIFTY" className="span2">
        <Table cols={[
          { k: "u", label: "Index" },
          { k: "spot", label: "Spot", num: true, r: (x) => fmt(x.q?.ltp ?? x.c.close, 1) }, { k: "fut", label: "Futures", num: true, r: (x) => fmt(x.fq?.ltp ?? x.c.fut_close, 1) },
          { k: "basis", label: "Basis", num: true, r: (x) => fmt(x.c.basis, 1) }, { k: "vwap", label: "VWAP", num: true, r: (x) => fmt(x.c.vwap, 1) },
          { k: "atr", label: "ATR 14", num: true, r: (x) => fmt(x.c.atr, 1) }, { k: "rvol", label: "Rel. volume", num: true, r: (x) => fmt(x.c.rvol, 2) },
          { k: "bu", label: "Futures OI build-up", r: (x) => x.c.buildup?.replace(/_/g, " ") ?? "—" },
          { k: "reg", label: "Regime", r: (x) => x.r?.regime_ref != null ? <Reg r={x.r} /> : <span className="muted small">{x.r ? "warming up (needs more 5-minute bars)" : "—"}</span> },
          { k: "src", label: "Source", r: (x) => <Prov p={x.p} /> },
        ]} rows={UNDERLYINGS.map((u) => ({ u, c: mk?.features?.[u]?.ctx ?? {}, r: rg?.regime?.[u], p: mk?.features?.[u]?.provenance,
               q: (mk?.quotes ?? []).find((q: any) => q.instrument_id === `NSE_IDX_${u}`),
               fq: (mk?.quotes ?? []).find((q: any) => q.instrument_id?.startsWith(`NSE_FUT_${u}_`)) }))} />
      </Card>
      <Card title={`${focus} · price chart`} className="span2"><PriceChart underlying={focus} forecasts={rg?.forecasts?.[focus]} /></Card>
      <DhanLastPrices />
      <div className="span2"><OtherIndices /></div>
    </div>
  );
}

export function SentimentView() {
  const opts = UNDERLYINGS.map((u) => usePoll<any>(`/api/options/${u}`, 5000).data);
  return (
    <div className="grid two">
      {UNDERLYINGS.map((u, i) => {
        const ch = opts[i]?.chains?.[0];
        return (
          <Card key={u} title={`${u} · options-derived sentiment`} right={<Badge kind="info">DERIVED</Badge>}>
            {!ch ? <Empty>No option chain yet.</Empty> : <div className="tiles">
              <Tile label="PCR (open interest)" value={fmt(ch.pcr_oi, 2)} />
              <Tile label="PCR (volume)" value={fmt(ch.pcr_volume, 2)} />
              <Tile label="Max pain vs spot" value={fmt(ch.max_pain, 0)} sub={ch.spot ? `${fmt(ch.max_pain - ch.spot, 0)} pts from spot` : undefined} />
              <Tile label="Put–call skew (2 strikes OTM)" value={ch.skew_2step == null ? "—" : `${fmt(ch.skew_2step, 2)} vol pts`} />
              <Tile label="ATM IV" value={`${fmt(ch.atm_iv, 1)}%`} />
              <Tile label="Straddle-implied move" value={`± ${fmt(ch.expected_move_straddle, 0)}`} sub="0.85 × ATM straddle" />
            </div>}
            <p className="small muted">Readings, not signals: a high PCR means more put than call open interest. The regime engine scores these in the options family.</p>
          </Card>
        );
      })}
      <Unavailable className="span2" status="NEEDS AI MODEL" title="News, social and institutional-flow sentiment" needs="A validated NLP sentiment model, social data, and FII/DII flow data. Headline links are in Market Intelligence › News Intelligence, unscored." phase="Phase 3" />
    </div>
  );
}

export function Intermarket() {
  const { data } = usePoll<any>("/api/intermarket", 6000);
  return (
    <div className="grid two">
      <Card title="NIFTY vs BANK NIFTY" className="span2" right={data?.correlation != null && <span className="small">correlation of 5-minute returns <b>{fmt(data.correlation, 2)}</b> · BANK NIFTY relative strength <b>{fmt(data.relative_strength, 2)}%</b></span>}>
        {!data?.rel?.length ? <Empty>Needs at least three closed 5-minute bars.</Empty> :
          <LineChart height={240} xFmt={timeFmt} zero yFmt={(v) => fmt(v, 2) + "%"} series={[
            { name: "NIFTY % from first bar", color: "var(--c1)", points: data.rel.map((x: any) => ({ x: x.t, y: x.NIFTY })) },
            { name: "BANK NIFTY % from first bar", color: "var(--c5)", points: data.rel.map((x: any) => ({ x: x.t, y: x.BANKNIFTY })) },
          ]} />}
      </Card>
      <div className="span2"><GlobalMarkets groups={["US futures", "Currencies", "Commodities"]} title="Global intermarket (context only)" /></div>
      <div className="span2"><UsYields /></div>
    </div>
  );
}

/* ================= 03 AI ANALYSIS ================= */
export function MarketBrain() {
  const { data: rg } = usePoll<any>("/api/regime", 4000);
  const { data: sg } = usePoll<any>("/api/strategy", 4000);
  const { data: mk } = usePoll<any>("/api/market", 5000);
  return (
    <div className="grid two">
      {UNDERLYINGS.map((u) => {
        const r = rg?.regime?.[u];
        return (
          <div key={u} className="stack">
            <MarketBrainCard u={u} r={r} fc={f30(rg?.forecasts?.[u])} sel={(sg?.selections ?? []).find((s: any) => s.underlying === u)} f={mk?.features?.[u]} />
            {r && <Card title="Reasoning"><ul className="explain">{(r.explanation ?? []).map((x: string, i: number) => <li key={i}>{x}</li>)}</ul></Card>}
          </div>
        );
      })}
    </div>
  );
}

export function ModelsView({ ensemble }: { ensemble?: boolean }) {
  const { data } = usePoll<any>("/api/learning", 8000);
  return (
    <div className="grid two">
      {ensemble && <Unavailable className="span2" status="NEEDS AI MODEL" title="Ensemble AI models" needs="Trained models (gradient boosting, LSTM/transformer, regime HMM) with a calibration dataset of recorded sessions." phase="Phase 3, after 12 months of recorded validation data" />}
      <Card title="Model registry" className="span2">
        <Table dense cols={[{ k: "model", label: "Model" }, { k: "version", label: "Version", r: (m) => m.version ?? <Badge kind="bad">NOT BUILT</Badge> }, { k: "stage", label: "Stage", r: (m) => <Badge kind={m.stage === "NOT_BUILT" ? "bad" : "info"}>{m.stage}</Badge> }]} rows={data?.models ?? []} />
        <p className="small muted">Champion = the model in use on paper. A challenger is promoted only through the human-approved promotion pipeline (AI Learning).</p>
      </Card>
    </div>
  );
}

export function DecisionTrace() {
  const { data: sg } = usePoll<any>("/api/strategy", 4000);
  const { data: ex } = usePoll<any>("/api/execution", 4000);
  const { data: an } = usePoll<any>("/api/analytics", 6000);
  const step = (corr: string, type: string) => (ex?.decisions ?? []).filter((d: any) => d.correlation_id === corr && d.type === type)[0];
  const cell = (d: any) => d ? <Badge kind={decisionKind(d.outcome)}>{d.outcome}</Badge> : <span className="muted">—</span>;
  const rows = (sg?.selections ?? []).map((s: any) => {
    const sup = (ex?.decisions ?? []).filter((d: any) => d.correlation_id === s.correlation_id && d.type === "SUPERVISOR");
    return { ...s, coord: sup[sup.length - 1], auth: sup.find((d: any) => d.outcome === "AUTHORISED_FOR_PAPER"), entry: step(s.correlation_id, "ENTRY"), risk: step(s.correlation_id, "RISK"),
      trade: (an?.trades ?? []).find((t: any) => t.correlation_id === s.correlation_id) };
  });
  return (
    <div className="grid two">
      <Card title="AI decision trace (latest 40 evaluations)" className="span2">
        <Table dense cols={[
          { k: "t", label: "Time", r: (s) => istTime(s.ts_ms) }, { k: "underlying", label: "Index" },
          { k: "reg", label: "1 · Regime", r: (s) => `REG${String(s.regime_code ?? 0).padStart(2, "0")} ${s.regime_name ?? ""}` },
          { k: "sel", label: "2 · Strategy selection", r: (s) => <><Badge kind={s.decision === "SELECTED" ? "ok" : "muted"}>{s.decision}</Badge> {s.decision !== "SELECTED" && <Codes codes={s.no_trade_reasons?.slice(0, 2)} />}</> },
          { k: "coord", label: "Supervisor check", r: (s) => cell(s.coord && s.coord.outcome !== "AUTHORISED_FOR_PAPER" ? s.coord : null) },
          { k: "entry", label: "3 · Entry", r: (s) => cell(s.entry) }, { k: "risk", label: "4 · Risk", r: (s) => cell(s.risk) },
          { k: "auth", label: "5 · Supervisor permission", r: (s) => cell(s.auth) },
          { k: "trade", label: "6 · Paper execution", r: (s) => s.trade ? <Badge kind="info">{s.trade.status}</Badge> : <span className="muted">—</span> },
        ]} rows={rows} />
        <p className="small muted">Each row is one 5-minute evaluation, linked by its correlation ID. A step shows “—” when an earlier step stopped the chain.</p>
      </Card>
    </div>
  );
}

/* ================= 04 OPTIONS ANALYTICS ================= */
export function OptionsPage({ sub, focus }: { sub: string; focus: string }) {
  const [u, setU] = useState(focus);
  const [ei, setEi] = useState(0);
  const { data, error } = usePoll<any>(`/api/options/${u}`, 4000);
  const ch = data?.chains?.[Math.min(ei, (data?.chains?.length ?? 1) - 1)];
  const picker = (
    <div className="row picker">
      {UNDERLYINGS.map((x) => <button key={x} className={u === x ? "" : "ghost"} onClick={() => { setU(x); setEi(0); }}>{x}</button>)}
      {(data?.chains ?? []).length > 1 && <select value={ei} onChange={(e) => setEi(Number(e.target.value))} aria-label="Expiry">{data.chains.map((c: any, i: number) => <option key={c.expiry} value={i}>{c.expiry}</option>)}</select>}
      {ch && <><span className="muted small">expiry {ch.expiry} · spot {fmt(ch.spot, 1)} · ATM {ch.atm}</span> {ch.last_available
        ? <span className="stamp"><Badge kind="warn">LAST AVAILABLE</Badge> {ch.as_of} · {ch.source}</span> : <DataState ageMs={ch.age_ms} prov={ch.provenance} />}</>}
    </div>
  );
  if (!ch) return <>{picker}<Empty>{error ?? `No option chain in this session and none saved earlier${data?.last_status?.error ? ` (DhanHQ: ${data.last_status.error})` : data?.last_status?.fetching ? "; fetching from DhanHQ now" : ""}.`}</Empty></>;
  const R = ch.rows as any[];
  const k = (x: any) => x.strike;
  const spotRef = ch.spot ? [{ x: ch.spot, label: "spot", color: "var(--ink)", dash: false }] : [];
  const pair = (a: string, b: string, name: [string, string], yf = (v: number) => fmt(v, 2)) => (
    <LineChart height={200} yFmt={yf} refs={spotRef} series={[
      { name: name[0], color: "var(--c2)", points: R.map((x) => ({ x: k(x), y: x[a] })) },
      { name: name[1], color: "var(--c5)", points: R.map((x) => ({ x: k(x), y: x[b] })) },
    ]} />
  );
  const missing = (f: string) => !ch.fields_available?.[f];
  return (
    <div className="stack">
      {picker}
      <div className="grid two">
        {sub === "OI Analytics" && <>
          <Card title="Open interest by strike" className="span2" right={<span className="small">PCR (OI) <b>{fmt(ch.pcr_oi, 2)}</b></span>}>
            <Columns pair={["CE OI", "PE OI"]} valueFmt={(v) => fmt(v / 1000, 0) + "k"} items={R.map((x) => ({ label: String(x.strike), a: x.ce_oi ?? 0, b: x.pe_oi ?? 0 }))} />
          </Card>
          <Card title="OI levels">
            <div className="kv small">
              <div><span>Total CE OI</span><b>{fmt(ch.totals.oi_ce, 0)}</b></div>
              <div><span>Total PE OI</span><b>{fmt(ch.totals.oi_pe, 0)}</b></div>
              <div><span>Highest CE OI (call wall)</span><b className="neg">{fmt([...R].sort((a, b) => (b.ce_oi ?? 0) - (a.ce_oi ?? 0))[0]?.strike, 0)}</b></div>
              <div><span>Highest PE OI (put wall)</span><b className="pos">{fmt([...R].sort((a, b) => (b.pe_oi ?? 0) - (a.pe_oi ?? 0))[0]?.strike, 0)}</b></div>
            </div>
          </Card>
          <OiChangePanel u={u} expiry={ch.expiry} />
        </>}
        {sub === "Volume Analytics" && <>
          {missing("volume") ? <Unavailable className="span2" title="Option volume" needs="Volume per strike in the option chain feed." phase="Phase 2" /> : <>
            <Card title="Volume by strike" className="span2" right={<span className="small">PCR (volume) <b>{fmt(ch.pcr_volume, 2)}</b></span>}>
              <Columns pair={["CE volume", "PE volume"]} valueFmt={(v) => fmt(v / 1000, 0) + "k"} items={R.map((x) => ({ label: String(x.strike), a: x.ce_volume ?? 0, b: x.pe_volume ?? 0 }))} />
            </Card>
            <Card title="Volume to OI ratio">{pair("ce_volume", "pe_volume", ["CE volume", "PE volume"], (v) => fmt(v / 1000, 0) + "k")}
              <p className="small muted">Totals: CE {fmt(ch.totals.volume_ce, 0)} · PE {fmt(ch.totals.volume_pe, 0)}.</p></Card>
            <UnusualVolumePanel u={u} expiry={ch.expiry} />
          </>}
        </>}
        {sub === "Greeks Dashboard" && <>
          <Card title="Delta by strike">{pair("ce_delta", "pe_delta", ["CE Δ", "PE Δ"])}</Card>
          <Card title="Gamma by strike">{pair("ce_gamma", "pe_gamma", ["CE Γ", "PE Γ"], (v) => fmt(v, 5))}</Card>
          <Card title="Theta by strike (per day)">{pair("ce_theta", "pe_theta", ["CE θ", "PE θ"])}</Card>
          <Card title="Vega by strike (per 1 vol point)">{pair("ce_vega", "pe_vega", ["CE vega", "PE vega"])}</Card>
          <p className="small muted span2">Greeks are Black-76 on the futures with the chain IV ({missing("delta") ? "not supplied by the feed" : "as supplied or derived"}).</p>
        </>}
        {sub === "PCR Analytics" && <>
          <PcrLivePanel u={u} expiry={ch.expiry} />
          <Card title="Put–call ratios by expiry" className="span2">
            <Table dense cols={[{ k: "expiry", label: "Expiry" }, { k: "pcr_oi", label: "PCR (OI)", num: true, r: (c) => fmt(c.pcr_oi, 3) }, { k: "pcr_volume", label: "PCR (volume)", num: true, r: (c) => fmt(c.pcr_volume, 3) },
              { k: "oi", label: "CE / PE OI", num: true, r: (c) => `${fmt(c.totals.oi_ce, 0)} / ${fmt(c.totals.oi_pe, 0)}` }]} rows={data.chains} />
          </Card>
          <Card title="PE ÷ CE open interest by strike" className="span2">
            <Bars valueFmt={(v) => fmt(v, 2)} items={R.map((x) => ({ label: String(x.strike), value: x.ce_oi ? (x.pe_oi ?? 0) / x.ce_oi : null }))} />
          </Card>
          <PcrHistoryPanel u={u} expiry={ch.expiry} />
        </>}
        {sub === "Max Pain" && <>
          <Card title="Max pain curve" className="span2" right={<span className="small">max pain <b>{fmt(ch.max_pain, 0)}</b> · spot {fmt(ch.spot, 0)}</span>}>
            <LineChart height={240} yFmt={(v) => fmt(v / 1e6, 1) + "M"} refs={[...spotRef, { x: ch.max_pain, label: "max pain", color: "var(--warn)" }]}
              series={[{ name: "Total intrinsic value paid to holders (OI-weighted)", color: "var(--c4)", points: ch.pain_curve.map((p: any) => ({ x: p.strike, y: p.value })) }]} />
            <p className="small muted">Max pain = the expiry settlement that minimises the total value paid to option holders, weighted by open interest. It is a reading of positioning, not a forecast.</p>
          </Card>
        </>}
        {sub === "IV Analytics" && <>
          <Card title="IV smile" className="span2">{pair("ce_iv", "pe_iv", ["CE IV", "PE IV"], (v) => fmt(v, 1) + "%")}</Card>
          <Card title="Volatility readings">
            <div className="kv small">
              <div><span>ATM IV</span><b>{fmt(ch.atm_iv, 2)}%</b></div>
              <div><span>Skew: PE IV − CE IV, 2 strikes OTM</span><b>{fmt(ch.skew_2step, 2)} vol pts</b></div>
              <div><span>ATM straddle</span><b>{fmt(ch.atm_straddle, 1)}</b></div>
              <div><span>Straddle-implied move (0.85 × straddle)</span><b>± {fmt(ch.expected_move_straddle, 0)} pts</b></div>
            </div>
          </Card>
          <IvHistoryPanel u={u} expiry={ch.expiry} />
        </>}
        {sub === "Liquidity Analytics" && <>
          <Card title="Bid–ask spread % by strike" className="span2" right={<span className="small">median {fmt(ch.median_spread_pct, 2)}% · contract filter ≤ 1.0%</span>}>
            {pair("ce_spread_pct", "pe_spread_pct", ["CE spread %", "PE spread %"])}
          </Card>
          <Card title="Depth at best price" className="span2">
            <Table dense cols={[
              { k: "ce_bid_qty", label: "CE bid qty", num: true, r: (x) => fmt(x.ce_bid_qty, 0) }, { k: "ce_ask_qty", label: "CE ask qty", num: true, r: (x) => fmt(x.ce_ask_qty, 0) },
              { k: "ce_spread_pct", label: "CE spread %", num: true, r: (x) => fmt(x.ce_spread_pct, 2) },
              { k: "strike", label: "Strike", r: (x) => <b className={x.strike === ch.atm ? "regime" : ""}>{x.strike}</b> },
              { k: "pe_spread_pct", label: "PE spread %", num: true, r: (x) => fmt(x.pe_spread_pct, 2) },
              { k: "pe_bid_qty", label: "PE bid qty", num: true, r: (x) => fmt(x.pe_bid_qty, 0) }, { k: "pe_ask_qty", label: "PE ask qty", num: true, r: (x) => fmt(x.pe_ask_qty, 0) },
            ]} rows={R} />
          </Card>
        </>}
      </div>
    </div>
  );
}

/* ================= 05 STRATEGY ================= */
export function Marketplace() {
  const { data } = usePoll<any>("/api/catalogue", 60000);
  if (!data) return <Empty>Loading…</Empty>;
  return (
    <div className="grid two">
      <Card title="Strategy catalogue (S00–S15)" className="span2">
        <Table dense cols={[
          { k: "strategy_id", label: "ID" }, { k: "name", label: "Strategy" }, { k: "structure", label: "Structure" }, { k: "direction", label: "Direction" },
          { k: "status", label: "Status", r: (s) => <Badge kind={s.status === "ENABLED" ? "ok" : s.status === "CONFIRMATION" ? "info" : s.status === "ALWAYS" ? "muted" : "warn"}>{s.status}</Badge> },
          { k: "hold_min", label: "Hold (min)", num: true }, { k: "eligible_regimes", label: "Eligible regimes", r: (s) => <span className="wrapcell">{s.eligible_regimes.join(", ")}</span> },
        ]} rows={data.strategies} />
        <p className="small muted">{data.note}</p>
      </Card>
      <Card title="Prohibited structures" className="span2"><Codes raw codes={data.prohibited} /> <span className="small muted">Undefined-risk structures are never traded, even on paper.</span></Card>
    </div>
  );
}

/* ================= 06 TRADING ================= */
export function ExecutionOverview({ st }: { st: any }) {
  const { data: ex } = usePoll<any>("/api/execution", 3000);
  const { data: ea } = usePoll<any>("/api/execution_analytics", 5000);
  const open = (ex?.positions ?? []).filter((p: any) => p.status !== "CLOSED").length;
  const last = ex?.pnl_series?.[ex.pnl_series.length - 1];
  return (
    <div className="grid two">
      <Card title="Execution overview (paper)" className="span2" right={<Badge kind="ok">LIVE EXECUTION LOCKED</Badge>}>
        <div className="tiles six">
          <Tile label="Open positions" value={`${open} / ${st?.max_positions ?? "—"}`} />
          <Tile label="Paper orders" value={fmt(ea?.orders, 0)} sub={`${fmt(ea?.filled_orders, 0)} filled`} />
          <Tile label="Fill rate" value={ea?.fill_rate == null ? "—" : `${fmt(ea.fill_rate * 100, 0)}%`} />
          <Tile label="Avg slippage vs mid" value={ea?.avg_slippage_pts == null ? "—" : `${fmt(ea.avg_slippage_pts, 2)} pts`} />
          <Tile label="Realised today" value={inr(last?.realised ?? st?.daily_pnl)} />
          <Tile label="Open P&L" value={inr(last?.unrealised)} />
        </div>
      </Card>
      <RealtimeCheck rt={ex?.realtime} />
      <Card title="Today's P&L (marked every 10 s)" className="span2"><PnlChart series={ex?.pnl_series ?? []} /></Card>
    </div>
  );
}

export function ExecutionAnalytics() {
  const { data: ea } = usePoll<any>("/api/execution_analytics", 4000);
  if (!ea) return <Empty>Loading…</Empty>;
  return (
    <div className="grid two">
      <Card title="Execution quality" className="span2">
        <div className="tiles six">
          <Tile label="Orders" value={fmt(ea.orders, 0)} /><Tile label="Fill rate" value={ea.fill_rate == null ? "—" : `${fmt(ea.fill_rate * 100, 0)}%`} />
          <Tile label="Avg time to first fill" value={ea.avg_latency_ms == null ? "—" : `${fmt(ea.avg_latency_ms / 1000, 1)} s`} />
          <Tile label="Avg slippage vs mid" value={ea.avg_slippage_pts == null ? "—" : `${fmt(ea.avg_slippage_pts, 2)} pts`} />
          <Tile label="Total slippage cost" value={inr(ea.total_slippage_inr)} />
          <Tile label="Fill model" value={ea.fill_model_version} />
        </div>
        <p className="small muted">{ea.note} Paper fills take the executable side of the book (ask to buy, bid to sell), so slippage is half the spread plus any fast-market penalty.</p>
      </Card>
      <Card title="Slippage by fill" className="span2">
        <Table dense cols={[
          { k: "t", label: "Time", r: (f) => istTime(f.t) }, { k: "purpose", label: "Purpose" }, { k: "side", label: "Side" }, { k: "qty", label: "Qty", num: true },
          { k: "price", label: "Fill", num: true, r: (f) => fmt(f.price) }, { k: "mid", label: "Mid", num: true, r: (f) => fmt(f.mid) },
          { k: "slippage_pts", label: "Slippage (pts)", num: true, r: (f) => fmt(f.slippage_pts, 2) }, { k: "slippage_inr", label: "Slippage (₹)", num: true, r: (f) => inr(f.slippage_inr) },
          { k: "fast_market", label: "Fast market", r: (f) => (f.fast_market ? <Badge kind="warn">yes</Badge> : "no") },
        ]} rows={ea.fills} />
      </Card>
    </div>
  );
}

export function DhanHQ({ st, admin }: { st: any; admin?: boolean }) {
  const { data } = usePoll<any>("/api/sessions", 15000);
  const run = st?.run ?? {};
  return (
    <div className="grid two">
      <Card title="DhanHQ connectivity">
        <div className="kv small">
          <div><span>Market data</span><b>{run.mode === "live" ? "LIVE: following the DhanHQ recorder" : run.mode === "replay" ? "Recorded DhanHQ session (replay)" : run.mode === "simulate" ? "Simulated day (SYNTHETIC)" : "No session"}</b></div>
          <div><span>Session</span><b>{run.label ?? "—"} · {run.state}</b></div>
          <div><span>Order endpoint</span><b className="neg">LOCKED: this app has no broker order route</b></div>
          <div><span>Data access</span><b>DhanHQ market feed, 20-level depth and option chain via the recorder (run.bat option 2 or 3)</b></div>
          <div><span>Credentials</span><b>DHAN_CLIENT_ID and DHAN_ACCESS_TOKEN in the local .env (set them below); the token is never sent back to the browser, logged or committed</b></div>
          <div><span>Live lock</span><b className={st?.live_lock === "ENGAGED" ? "pos" : "neg"}>{st?.live_lock ?? "—"}</b></div>
        </div>
      </Card>
      <DhanCredentials />
      <Unavailable status="DISABLED (PAPER MODE)" title="Account information (funds, margin, holdings)" needs="DhanHQ account API access, which is deliberately not used while the platform is paper only." phase="the live phase, after approval" />
      <Card title={`Recorded sessions in ${data?.data_dir ?? "data folder"}`} className="span2">
        {!data?.sessions?.length ? <Empty>No recorded sessions yet. Start run.bat option 2 (LIVE) during market hours; the session appears here, can be followed live from “Session…”, and can be replayed later.</Empty> :
          <Table dense cols={[{ k: "name", label: "Session" }, { k: "trading_date", label: "Date" }, { k: "simulated", label: "Type", r: (s) => s.recording ? <Badge kind="ok">RECORDING NOW</Badge> : s.simulated ? <Badge kind="synthetic">SIMULATED</Badge> : <Badge kind="info">RECORDED</Badge> }]} rows={data.sessions} />}
      </Card>
      {admin && <Unavailable className="span2" status="DISABLED (PAPER MODE)" title="Other brokers" needs="Broker adapters (Zerodha, Upstox, ICICI and others). Only DhanHQ market data is supported." phase="a later phase" />}
    </div>
  );
}

/* ================= 07 PORTFOLIO & RISK ================= */
export function PositionSizing({ st }: { st: any }) {
  const { data: sg } = usePoll<any>("/api/strategy", 5000);
  const lim = st?.risk_limits ?? {};
  const rows = UNDERLYINGS.flatMap((u) => (sg?.candidates?.[u] ?? []).filter((c: any) => c.economics?.qty).map((c: any) => ({ ...c, u })));
  return (
    <div className="grid two">
      <Card title="Sizing rules" className="span2">
        <div className="tiles four">
          <Tile label="Max loss per trade (R)" value={inr(lim.R_trade)} /><Tile label="Daily loss limit" value={inr(lim.daily)} />
          <Tile label="Weekly loss limit" value={inr(lim.weekly)} /><Tile label="Premium-at-risk cap" value={inr(lim.premium_at_risk)} />
        </div>
        <p className="small muted">Lots = the largest whole number whose expected net loss stays within R and the premium cap. The risk engine can REDUCE lots but never increase them.</p>
      </Card>
      <Card title="Sizing of current candidates (per evaluated lot basis)" className="span2">
        <Table dense cols={[
          { k: "u", label: "Index" }, { k: "s", label: "Strategy", r: (c) => `${c.strategy_id} ${c.strategy_name}` },
          { k: "lots", label: "Lots", num: true, r: (c) => c.economics.sizing_basis_lots ?? 1 }, { k: "qty", label: "Qty", num: true, r: (c) => c.economics.qty },
          { k: "entry", label: "Entry", num: true, r: (c) => fmt(c.economics.entry_ref) }, { k: "cap", label: "Premium needed", num: true, r: (c) => inr((c.economics.entry_ref ?? 0) * c.economics.qty) },
          { k: "loss", label: "Expected net loss", num: true, r: (c) => inr(c.economics.expected_net_loss) },
          { k: "r", label: "Loss ÷ R", num: true, r: (c) => lim.R_trade ? `${fmt((c.economics.expected_net_loss ?? 0) / lim.R_trade * 100, 0)}%` : "—" },
        ]} rows={rows} />
      </Card>
    </div>
  );
}

export function SafetyPanel({ st }: { st: any }) {
  const { data: sys } = usePoll<any>("/api/system", 5000);
  const ok = st?.live_lock === "ENGAGED";
  return (
    <div className="grid two">
      <Card title="Paper / live safety" className="span2" right={<Badge kind={ok ? "ok" : "bad"}>{ok ? "LOCKED (SAFE)" : "CHECK FAILED"}</Badge>}>
        <Table cols={[{ k: "c", label: "Control" }, { k: "s", label: "State", r: (r) => <Badge kind={r.ok ? "ok" : "bad"}>{r.s}</Badge> }, { k: "d", label: "How it is enforced" }]} rows={[
          { c: "Paper mode verification", s: st?.operating_mode ?? "PAPER", ok: (st?.operating_mode ?? "PAPER") === "PAPER", d: "Operating mode is fixed to PAPER in config and checked at start-up." },
          { c: "Live execution lock", s: st?.live_lock ?? "—", ok, d: "Re-verified every minute; a failure halts the platform." },
          { c: "Broker order endpoint lock", s: "NO ROUTE", ok: true, d: "The API has no endpoint that can place, modify or route a broker order." },
          { c: "Execution permission audit", s: `${sys?.engine_status ? Object.keys(sys.engine_status).length : 3} engines`, ok: true, d: "Every paper order needs a supervisor AUTHORISED_FOR_PAPER record (see AI Decision Trace)." },
          { c: "Safety regression tests", s: "IN TEST SUITE", ok: true, d: "The live-lock tests (backend/tests/test_live_lock.py) run with run.bat option 4." },
          { c: "Platform state", s: st?.platform?.state ?? "—", ok: st?.platform?.state === "NORMAL", d: (st?.platform?.reasons ?? []).join(", ") || "No halts." },
        ]} />
      </Card>
    </div>
  );
}

/* ================= 08 SIGNALS ================= */
const IND_GROUPS: [string, [string, string, number][]][] = [
  ["Trend", [["ema20", "EMA 20", 1], ["ema50", "EMA 50", 1], ["adx", "ADX 14", 1], ["di_plus", "DI+", 1], ["di_minus", "DI−", 1], ["supertrend", "Supertrend 10,3", 0]]],
  ["Momentum", [["rsi", "RSI 14", 1], ["macd", "MACD 12/26", 2], ["macd_signal", "MACD signal 9", 2], ["macd_hist", "MACD histogram", 2]]],
  ["Volatility", [["atr", "ATR 14", 1], ["bb_up", "Bollinger upper", 1], ["bb_mid", "Bollinger mid", 1], ["bb_lo", "Bollinger lower", 1]]],
  ["Volume", [["vwap", "VWAP (futures volume)", 1], ["volume", "Futures volume (bar)", 0]]],
];
export function IndicatorExplorer({ focus }: { focus: string }) {
  const [tf, setTf] = useState(1);
  const { data: ind } = usePoll<any>(`/api/indicators/${focus}?tf=${tf}`, 5000);
  const { data: mk } = usePoll<any>("/api/market", 5000);
  const c = mk?.features?.[focus]?.ctx ?? {};
  const n = (ind?.t?.length ?? 0) - 1;
  const v = (k: string) => { for (let i = n; i >= 0; i--) { const x = ind?.[k]?.[i]; if (x != null) return x; } return null; };
  const at = (k: string) => { for (let i = n; i >= 0; i--) if (ind?.[k]?.[i] != null) return ind.t[i]; return null; };
  const hist = (k: string) => ((ind?.[k] ?? []) as (number | null)[]).slice(-60).filter((x) => x != null) as number[];
  const bars = n + 1;
  return (
    <div className="grid two">
      <Card title={`Indicators · ${focus}`} className="span2" right={<span className="subtabs inline">{[1, 5, 15].map((m) => <button key={m} className={tf === m ? "on" : ""} onClick={() => setTf(m)}>{m} min</button>)}</span>}>
        <p className="small muted">{bars > 0 ? `${bars} closed ${tf}-minute bars, last ${istTime(ind?.t?.[n])} IST. Values are from the last closed bar; the line shows the last 60 bars.` : `No closed ${tf}-minute bars yet.`} An indicator shows "warming up" until it has enough bars (EMA 50 needs 50, MACD 35, ADX 28).</p>
      </Card>
      {IND_GROUPS.map(([g, items]) => (
        <Card key={g} title={`${g} · ${focus}`}>
          <Table dense cols={[{ k: "n", label: "Indicator" }, { k: "v", label: `Latest (${tf} m)`, num: true }, { k: "s", label: "Last 60 bars", r: (x) => x.s }, { k: "t", label: "At", r: (x) => x.t }]}
            rows={items.map(([k, name, d]) => {
              const x = v(k);
              return {
                n: name,
                v: x == null ? <span className="muted small">warming up</span> : k === "supertrend" ? (x > 0 ? "UP" : "DOWN") : fmt(x, d),
                s: <Spark pts={hist(k)} w={110} h={22} />,
                t: <span className="small muted">{at(k) ? istTime(at(k)) : ""}</span>,
              };
            })} />
        </Card>
      ))}
      <Card title={`Market structure and options · ${focus}`}>
        <Table dense cols={[{ k: "n", label: "Indicator" }, { k: "v", label: "Latest", num: true }]} rows={[
          { n: "Choppiness 14", v: fmt(c.chop, 1) }, { n: "Efficiency ratio 10", v: fmt(c.er, 2) }, { n: "Opening range high / low", v: `${fmt(c.orh, 0)} / ${fmt(c.orl, 0)}` },
          { n: "Relative volume", v: fmt(c.rvol, 2) }, { n: "Bandwidth percentile", v: fmt(c.bandwidth_pct, 1) }, { n: "ATR % percentile", v: fmt(c.atr_pct_percentile, 0) },
          { n: "Futures OI build-up", v: c.buildup?.replace(/_/g, " ") ?? "—" }, { n: "PCR", v: fmt(c.pcr, 2) }, { n: "Max pain", v: fmt(c.max_pain, 0) },
          { n: "ATM IV", v: fmt(c.atm_iv, 2) }, { n: "ATM straddle", v: fmt(c.straddle, 1) }, { n: "Liquidity state", v: c.liquidity_state ?? "—" },
        ]} />
      </Card>
    </div>
  );
}

export function IndicatorScoring() {
  const { data: mk } = usePoll<any>("/api/market", 5000);
  return (
    <div className="grid two">
      {UNDERLYINGS.map((u) => {
        const f = mk?.features?.[u];
        return (
          <Card key={u} title={`${u} · indicator scores (evidence −10…+10)`} right={f && <span className="small">D = <b>{fmt(f.D, 1)}</b></span>}>
            {!f ? <Empty>No features yet.</Empty> : <Bars max={10} valueFmt={(v) => fmt(v, 2)}
              items={Object.values(f.values ?? {}).filter((x: any) => x.evidence != null).sort((a: any, b: any) => a.family.localeCompare(b.family)).map((x: any) => ({ label: `${x.family} · ${x.name}`, value: x.evidence, hint: `value ${fmt(x.value, 3)} · ${x.provenance}` }))} />}
          </Card>
        );
      })}
    </div>
  );
}

/* ================= 11 ALERTS ================= */
export function AlertsView() {
  const { data } = usePoll<any>("/api/learning", 4000);
  const al = data?.alerts ?? [];
  const by = (k: string) => Object.entries(al.reduce((m: any, a: any) => { m[a[k]] = (m[a[k]] ?? 0) + 1; return m; }, {})).map(([label, value]) => ({ label, value: value as number }));
  return (
    <div className="grid two">
      <Card title="Alerts by severity"><Bars valueFmt={(v) => fmt(v, 0)} items={by("severity")} /></Card>
      <Card title="Alerts by code"><Bars valueFmt={(v) => fmt(v, 0)} items={by("code")} /></Card>
      <Card title="Alert log (latest 50)" className="span2">
        <Table dense cols={[{ k: "t", label: "Time", r: (a) => istTime(a.ts_ms) }, { k: "severity", label: "Severity", r: (a) => <Badge kind={a.severity === "P1" ? "bad" : "warn"}>{a.severity}</Badge> }, { k: "code", label: "Code", r: (a) => <code>{a.code}</code> }, { k: "d", label: "Detail", r: (a) => a.message ? <span className="small">{a.message}</span> : <code className="wrap">{JSON.stringify(a.detail ?? Object.fromEntries(Object.entries(a).filter(([k]) => !["severity", "code", "ts_ms"].includes(k)))).slice(0, 160)}</code> }]} rows={al} />
        <p className="small muted">Alerts are raised in the app only. Email, SMS and push delivery are UNAVAILABLE in Phase 1.</p>
      </Card>
    </div>
  );
}

/* ================= 14 / 15 ADMIN AND GOVERNANCE ================= */
export function ApiList() {
  const { data } = usePoll<any>("/api/routes", 60000);
  return (
    <div className="grid two">
      <Card title="API endpoints (local, read-only except session start/stop)" className="span2">
        <Table dense cols={[{ k: "methods", label: "Method", r: (r) => r.methods.join(", ") }, { k: "path", label: "Path", r: (r) => <code>{r.path}</code> }, { k: "summary", label: "Purpose" }]} rows={data?.routes ?? []} />
        <p className="small muted">The API listens on this computer only. There is no endpoint that places, modifies or routes a broker order.</p>
      </Card>
    </div>
  );
}

export function SystemHealth() {
  const { data } = usePoll<any>("/api/system", 3000);
  const kind = (s: string) => (s === "OK" ? "ok" : s === "NOT USED" ? "muted" : s === "UNAVAILABLE" || s === "BLOCKED" || s === "HALTED" ? "bad" : "warn");
  return (
    <div className="grid two">
      <Card title="Component health" className="span2">
        <Table cols={[{ k: "component", label: "Component" }, { k: "state", label: "State", r: (c) => <Badge kind={kind(c.state)}>{c.state}</Badge> }, { k: "detail", label: "Detail" }]} rows={data?.components ?? []} />
        <p className="small muted">NOT USED is normal here, not a fault. The app saves what it keeps (paper trades with orders and fills, decisions, journal, recorded market data as CSV, settings) as files in the QuantumEdge-data folder, so it needs no database server. PostgreSQL (DATABASE_URL) and Redis (REDIS_URL) are optional extras for a multi-machine set-up; without PostgreSQL the raw tick-by-tick event stream is simply not archived after the app closes.</p>
      </Card>
    </div>
  );
}

export function SecurityView() {
  return (
    <div className="grid two">
      <Card title="Security posture (static facts)" className="span2" right={<Badge kind="muted">STATIC</Badge>}>
        <Table cols={[{ k: "a", label: "Area" }, { k: "s", label: "Current control" }]} rows={[
          { a: "Access control", s: "Single local user. The API binds to this computer (127.0.0.1); no remote access." },
          { a: "Secrets management", s: "DhanHQ credentials live only in the local .env file (set from DhanHQ Administration). The token is never returned to the browser, logged or committed (.env is git-ignored); the credential endpoints accept only same-PC requests." },
          { a: "Session security", s: "No login in Phase 1 because there is no remote access. User accounts are UNAVAILABLE until a multi-user phase." },
          { a: "API security", s: "Read-only endpoints plus session start/stop. No order route exists." },
          { a: "Data protection", s: "Recorded sessions stay in the local data folder." },
          { a: "Audit integrity", s: "Every decision is journaled; the decision fingerprint proves a replay gives identical decisions." },
        ]} />
      </Card>
    </div>
  );
}

export function ReleaseView() {
  const { data: r } = usePoll<any>("/api/release", 60000);
  if (!r) return <Empty>Loading…</Empty>;
  return (
    <div className="grid two">
      <Card title="Release identity" className="span2">
        <div className="kv small">
          <div><span>Application version</span><b>{r.application_version}</b></div>
          <div><span>Repository commit</span><b><code>{r.commit ? r.commit.slice(0, 12) : "UNAVAILABLE"}</code></b> {r.branch && <span className="muted">{r.branch}</span>}</div>
          <div><span>Build identity</span><b>{r.built ?? "—"}</b> · frontend {r.frontend_built ? "built" : <span className="neg">not built</span>}</div>
          <div><span>Configuration version</span><b>{r.config_version}</b> <code>{String(r.config_hash).slice(0, 18)}</code></div>
          <div><span>Release approval</span><b>{r.release_approval}</b></div>
          <div><span>Deployment</span><b>{r.deployment}</b></div>
          <div><span>Rollback</span><b>Keep the previous zip; extract it over this folder to roll back.</b></div>
        </div>
      </Card>
    </div>
  );
}

export { Legs };

export function AuditPage() {
  const { data } = usePoll<any>("/api/learning", 6000);
  return <AuditView data={data} />;
}

/** Administration > DhanHQ: set the market-data credentials. Saved only to the local .env;
 *  the token is never shown again or returned by the API. */
export function DhanCredentials() {
  const [st, setSt] = useState<any>(null);
  const [cid, setCid] = useState("");
  const [tok, setTok] = useState("");
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<{ kind: string; text: string } | null>(null);
  const [test, setTest] = useState<any>(null);
  const load = () => get("/api/dhan/credentials").then(setSt).catch((e) => setMsg({ kind: "bad", text: String(e.message || e) }));
  useEffect(() => { load(); }, []);
  const err = (e: any) => { const t = String(e.message || e); const m = t.match(/"detail":"([^"]+)"/); return m ? m[1] : t; };
  const save = async (clear = false) => {
    setBusy(true); setMsg(null); setTest(null);
    try {
      const body = clear ? { client_id: "", access_token: "" } : { client_id: cid.trim() || null, access_token: tok.trim() || null };
      const r = await post("/api/dhan/credentials", body);
      setSt(r); setTok(""); setCid("");
      setMsg({ kind: "ok", text: clear ? "Credentials removed from .env." : "Saved to the local .env. If the recorder is already running, restart it to use the new token." });
    } catch (e) { setMsg({ kind: "bad", text: err(e) }); } finally { setBusy(false); }
  };
  const runTest = async () => {
    setBusy(true); setTest(null);
    try { setTest(await post("/api/dhan/test", {})); } catch (e) { setTest({ ok: false, result: "ERROR", message: err(e) }); } finally { setBusy(false); }
  };
  const ex = st?.token_expiry;
  return (
    <Card title="DhanHQ credentials (market data only)" right={<Badge kind="warn">LIVE EXECUTION LOCKED</Badge>}>
      <div className="kv small">
        <div><span>Client ID</span><b>{st ? (st.client_id_set ? st.client_id_masked : "not set") : "…"}</b></div>
        <div><span>Access token</span><b>{st ? (st.token_set ? `saved (${st.token_masked})` : "not set") : "…"}</b></div>
        <div><span>Token expiry</span><b className={ex?.expired ? "neg" : ex && ex.minutes_left < 120 ? "warn" : ""}>{!ex ? "—" : ex.expired ? "EXPIRED: generate a new token on web.dhan.co" : `${new Date(ex.expires_at).toLocaleString("en-IN", { timeZone: "Asia/Kolkata" })} IST (${fmt(ex.minutes_left / 60, 1)} h left)`}</b></div>
        {st?.token_matches_client_id === false && <div><span>Check</span><b className="neg">The token belongs to a different client ID</b></div>}
        <div><span>Stored in</span><b>{st?.env_file ?? "—"} (git-ignored, stays on this PC)</b></div>
      </div>
      <form className="cred-form" onSubmit={(e) => { e.preventDefault(); save(); }} autoComplete="off">
        <label>Client ID<input inputMode="numeric" value={cid} onChange={(e) => setCid(e.target.value)} placeholder={st?.client_id_set ? "leave blank to keep" : "e.g. 1100012345"} /></label>
        <label>Access token<input type="password" value={tok} onChange={(e) => setTok(e.target.value)} placeholder={st?.token_set ? "leave blank to keep" : "paste the token from web.dhan.co"} spellCheck={false} /></label>
        <div className="row">
          <button type="submit" disabled={busy || (!tok.trim() && !cid.trim())}>Save to .env</button>
          <button type="button" className="ghost" disabled={busy || !st?.token_set} onClick={runTest}>Test connection</button>
          <button type="button" className="ghost" disabled={busy || (!st?.token_set && !st?.client_id_set)} onClick={() => save(true)}>Remove</button>
        </div>
      </form>
      {msg && <p className={`small ${msg.kind === "ok" ? "pos" : "neg"}`}>{msg.text}</p>}
      {test && <div className="kv small">
        <div><span>Test result</span><b className={test.ok ? "pos" : "neg"}>{test.result}</b></div>
        <div><span>Detail</span><b>{test.message}{test.error_code ? ` (${test.error_code})` : ""}</b></div>
        {test.nifty_ltp != null && <div><span>NIFTY 50 LTP</span><b>{fmt(test.nifty_ltp, 2)} · {test.round_trip_ms} ms</b></div>}
      </div>}
      <p className="small muted">The test makes one market-data request (NIFTY 50 last price). It never calls account, funds, order or position endpoints. A successful test proves the credentials work, not that the live feed is validated.</p>
    </Card>
  );
}
