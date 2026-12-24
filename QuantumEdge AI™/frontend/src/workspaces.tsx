/* Tab workspaces (Master UI Specification v2.0, sections 7, 8, 10, 12 and 14).
   Each workspace follows the spec's wireframe and reads the existing APIs. Nothing here creates numbers:
   where the spec asks for an input the platform does not have, the panel says UNAVAILABLE or NOT COMPUTED. */
import { useMemo } from "react";
import { fmt, inr, istTime, usePoll } from "./api";
import { Bars, Columns, LineChart, timeFmt } from "./charts";
import { Badge, Card, Codes, Empty, Table } from "./ui";
import { Go } from "./pages";
import { ChainStamp, NoChain } from "./dash";
import { MarketWs } from "./views";

const NAME: Record<string, string> = { NIFTY: "NIFTY 50", BANKNIFTY: "BANK NIFTY" };
const nm = (u: string) => NAME[u] ?? u;
const sgn = (v: any, d = 1) => (v == null ? "—" : `${v > 0 ? "+" : ""}${fmt(v, d)}`);
const legName = (iid: string) => (iid ?? "").replace(/^NSE_OPT_\w+?_\d{4}-\d{2}-\d{2}_/, "").replace("_", " ");
const BU: Record<string, string> = { "LONG BUILD-UP": "Long ↑", "SHORT BUILD-UP": "Short ↑", "SHORT COVERING": "Short cover", "LONG UNWINDING": "Long unwind" };
const bu = (x: any) => (x ? BU[x] ?? String(x).toLowerCase() : "");
const tone = (v: any) => (v == null || v === 0 ? "" : v > 0 ? "pos" : "neg");

function NA({ children, status = "UNAVAILABLE" }: { children: React.ReactNode; status?: string }) {
  return <div className="na-box"><Badge kind="muted">{status}</Badge> <span className="small muted">{children}</span></div>;
}

/* =====================================================================================
   07 Options Intelligence: chain grid, OI wall, gamma concentration, liquidity, PCR history,
   IV skew, premium flow, strike distribution.
   ===================================================================================== */
/** Option Chain Pro: this session's chains; when there are none, the last available chain (stamped). */
export function ChainPro({ focus, go }: { focus: string; go: Go }) {
  const { data: mk } = usePoll<any>("/api/market", 4000);
  if (mk?.chains?.length) return <MarketWs sub="Option chain" />;
  return <OptionsWorkspace focus={focus} go={go} />;
}

export function OptionsWorkspace({ focus, go }: { focus: string; go: Go }) {
  const { data: op } = usePoll<any>(`/api/options/${focus}`, 5000);
  const { data: oh } = usePoll<any>(`/api/options_history/${focus}`, 15000);
  const { data: pc } = usePoll<any>(`/api/pcr/${focus}`, 15000);
  const ch = op?.chains?.[0];
  if (!op) return <Empty>Loading…</Empty>;
  if (!ch) return <div className="grid two"><NoChain op={op} /></div>;
  const step = ch.strike_step ?? 50;
  const near = ch.rows.filter((x: any) => Math.abs(x.strike - ch.atm) <= 10 * step);
  const dOi: Record<number, any> = Object.fromEntries((oh?.oi_change ?? []).map((r: any) => [r.strike, r]));
  const mx = Math.max(1, ...near.flatMap((x: any) => [x.ce_oi ?? 0, x.pe_oi ?? 0]));
  const heat = (v: any, side: "ce" | "pe") => ({ background: v ? `linear-gradient(to ${side === "ce" ? "left" : "right"}, var(--${side === "ce" ? "pos" : "neg"}-heat) ${v / mx * 100}%, transparent 0)` : undefined });
  const lot = focus === "BANKNIFTY" ? 35 : 75;

  const wallsCE = [...ch.rows].filter((x: any) => x.ce_oi).sort((a: any, b: any) => b.ce_oi - a.ce_oi).slice(0, 3);
  const wallsPE = [...ch.rows].filter((x: any) => x.pe_oi).sort((a: any, b: any) => b.pe_oi - a.pe_oi).slice(0, 3);
  const gam = near.map((x: any) => ({
    label: String(x.strike),
    a: x.ce_gamma != null && x.ce_oi != null ? x.ce_gamma * x.ce_oi * lot / 1e3 : 0,
    b: x.pe_gamma != null && x.pe_oi != null ? x.pe_gamma * x.pe_oi * lot / 1e3 : 0,
  }));
  const hasGamma = ch.fields_available?.gamma;
  const near6 = near.filter((x: any) => Math.abs(x.strike - ch.atm) <= 6 * step);
  const liq = near6.map((x: any) => ({ label: String(x.strike), value: Math.max(x.ce_spread_pct ?? 0, x.pe_spread_pct ?? 0) || null,
    hint: `CE ${fmt(x.ce_spread_pct, 2)}% · PE ${fmt(x.pe_spread_pct, 2)}%` }));
  const totOi = ch.rows.reduce((s: number, x: any) => s + (x.ce_oi ?? 0) + (x.pe_oi ?? 0), 0) || 1;

  return (
    <div className="g12 ws">
      <div className="c12"><ChainStamp ch={ch} /></div>
      <Card title={`Option chain · ${nm(focus)} · ${ch.expiry}`} className="c12"
        right={<span className="row"><Badge kind="muted">{ch.provenance}</Badge><span className="small muted">spot {fmt(ch.spot, 2)} · ATM {fmt(ch.atm, 0)}</span>
          <button className="link" onClick={() => go("options", "Option Chain Pro")}>Classic chain</button></span>}>
        <div className="table-wrap">
          <table className="chaingrid">
            <thead>
              <tr><th colSpan={7} className="ce">CALLS</th><th /><th colSpan={7} className="pe">PUTS</th></tr>
              <tr><th>OI</th><th>ΔOI</th><th>Build-up</th><th>IV</th><th>Δ</th><th>Bid / Ask</th><th>LTP</th>
                <th className="k">Strike</th>
                <th>LTP</th><th>Bid / Ask</th><th>Δ</th><th>IV</th><th>Build-up</th><th>ΔOI</th><th>OI</th></tr>
            </thead>
            <tbody>{near.map((x: any) => {
              const d = dOi[x.strike] ?? {};
              const itmC = x.strike < ch.spot, itmP = x.strike > ch.spot;
              return (
                <tr key={x.strike} className={x.strike === ch.atm ? "atm" : ""}>
                  <td style={heat(x.ce_oi, "ce")}>{fmt(x.ce_oi, 0)}</td>
                  <td className={tone(d.ce_oi_chg)}>{d.ce_oi_chg == null ? "—" : sgn(d.ce_oi_chg, 0)}</td>
                  <td className="small muted" title={d.ce_buildup ?? ""}>{bu(d.ce_buildup)}</td>
                  <td>{fmt(x.ce_iv, 1)}</td><td>{fmt(x.ce_delta, 2)}</td>
                  <td className="small">{fmt(x.ce_bid, 1)} / {fmt(x.ce_ask, 1)}</td>
                  <td className={itmC ? "itm" : ""}><b>{fmt(x.ce_ltp, 2)}</b></td>
                  <td className="k">{fmt(x.strike, 0)}</td>
                  <td className={itmP ? "itm" : ""}><b>{fmt(x.pe_ltp, 2)}</b></td>
                  <td className="small">{fmt(x.pe_bid, 1)} / {fmt(x.pe_ask, 1)}</td>
                  <td>{fmt(x.pe_delta, 2)}</td><td>{fmt(x.pe_iv, 1)}</td>
                  <td className="small muted" title={d.pe_buildup ?? ""}>{bu(d.pe_buildup)}</td>
                  <td className={tone(d.pe_oi_chg)}>{d.pe_oi_chg == null ? "—" : sgn(d.pe_oi_chg, 0)}</td>
                  <td style={heat(x.pe_oi, "pe")}>{fmt(x.pe_oi, 0)}</td>
                </tr>);
            })}</tbody>
          </table>
        </div>
        <p className="small muted">ΔOI and build-up are since this session's first chain snapshot ({oh?.baseline_note ? "see note" : "no snapshot yet"}); OI change against the previous day needs the previous day's closing OI, which is not stored. Shaded cells show OI relative to the largest strike in view.</p>
      </Card>

      <Card title="OI walls" className="c4">
        <div className="walls">
          <div><h4 className="pos">Call OI (resistance reference)</h4>
            {wallsCE.map((x: any) => <div key={x.strike}><b>{fmt(x.strike, 0)}</b><span>{fmt(x.ce_oi / 1e5, 2)}L</span><span className="muted small">{sgn((x.strike - ch.spot), 0)} pts</span></div>)}</div>
          <div><h4 className="neg">Put OI (support reference)</h4>
            {wallsPE.map((x: any) => <div key={x.strike}><b>{fmt(x.strike, 0)}</b><span>{fmt(x.pe_oi / 1e5, 2)}L</span><span className="muted small">{sgn((x.strike - ch.spot), 0)} pts</span></div>)}</div>
        </div>
        <p className="small muted">Largest open interest by strike. A reference level, not a guaranteed barrier. Max pain {fmt(ch.max_pain, 0)} is an analytical reference, not an expiry target.</p>
      </Card>

      <Card title="Gamma concentration (γ × OI)" className="c4">
        {!hasGamma ? <NA>The chain has no gamma for this session.</NA> : <>
          <Columns height={170} pair={["Call γ×OI", "Put γ×OI"]} valueFmt={(v) => fmt(v, 1)} items={gam} />
          <p className="small muted">Per-strike γ × OI × lot ({lot}), in thousands. Unsigned: this is <b>not</b> dealer GEX, which needs an assumption about who is short. GEX / DEX: NOT COMPUTED.</p>
        </>}
      </Card>

      <Card title="Liquidity and spread" className="c4">
        {!ch.fields_available?.bid_qty && !liq.some((l: any) => l.value) ? <NA>No bid/ask in this chain.</NA> : <>
          <Bars items={liq} valueFmt={(v) => `${fmt(v, 2)}%`} />
          <p className="small muted">Wider of the CE and PE bid/ask spread at each strike. Median {fmt(ch.median_spread_pct, 2)}%. The engine's contract filter rejects wide spreads.</p>
        </>}
      </Card>

      <Card title="PCR history" className="c3">
        {!pc?.available || !(pc.points ?? []).length ? <NA>No PCR history in this session.</NA> : <>
          <LineChart height={170} xFmt={timeFmt} yFmt={(v) => fmt(v, 2)}
            series={[{ name: "PCR (OI)", color: "var(--c1)", points: pc.points.map((p: any) => ({ x: p.t, y: p.pcr_oi })) },
              { name: "PCR (volume)", color: "var(--c3)", dash: true, points: pc.points.map((p: any) => ({ x: p.t, y: p.pcr_vol })) }]} />
          <p className="small muted">PCR is not bullish or bearish by itself. 30-minute trend {oh?.pcr?.trend_30m ?? "—"}.</p>
        </>}
      </Card>

      <Card title="IV skew by strike" className="c3">
        <LineChart height={170} fullDay={false} xFmt={(v) => fmt(v, 0)} yFmt={(v) => fmt(v, 1)} refs={[{ x: ch.atm, label: "ATM" }]}
          series={[{ name: "Call IV", color: "var(--pos)", points: near.map((x: any) => ({ x: x.strike, y: x.ce_iv })) },
            { name: "Put IV", color: "var(--neg)", points: near.map((x: any) => ({ x: x.strike, y: x.pe_iv })) }]} />
        <p className="small muted">ATM IV {fmt(ch.atm_iv, 1)}% · 2-strike skew {fmt(ch.skew_2step, 2)} · session IV percentile {fmt(oh?.iv?.session_percentile, 0)}. IV rank over a year: {oh?.iv?.rank_252d?.status ?? "NOT COMPUTED"}.</p>
      </Card>

      <Card title="Premium flow (since first snapshot)" className="c3">
        {!(oh?.oi_change ?? []).length ? <NA>Needs at least two chain snapshots in this session.</NA> :
          <Table dense cols={[
            { k: "strike", label: "Strike", r: (r) => <b>{fmt(r.strike, 0)}</b> },
            { k: "c", label: "CE Δ prem", num: true, r: (r) => <span className={tone(r.ce_ltp_chg)}>{sgn(r.ce_ltp_chg, 1)}</span> },
            { k: "cb", label: "CE", r: (r) => <span className="small muted">{bu(r.ce_buildup)}</span> },
            { k: "p", label: "PE Δ prem", num: true, r: (r) => <span className={tone(r.pe_ltp_chg)}>{sgn(r.pe_ltp_chg, 1)}</span> },
            { k: "pb", label: "PE", r: (r) => <span className="small muted">{bu(r.pe_buildup)}</span> },
          ]} rows={(oh.oi_change as any[]).filter((r) => Math.abs(r.strike - ch.atm) <= 3 * step)} />}
        <p className="small muted">Build-up labels combine price and OI change (e.g. long build-up = both up). An inference, not identified positions.</p>
      </Card>

      <Card title="Strike distribution of OI" className="c3">
        <Bars items={near6.map((x: any) => ({ label: String(x.strike), value: ((x.ce_oi ?? 0) + (x.pe_oi ?? 0)) / totOi * 100, hint: `CE ${fmt(x.ce_oi, 0)} · PE ${fmt(x.pe_oi, 0)}` }))}
          valueFmt={(v) => `${fmt(v, 1)}%`} />
        <p className="small muted">Share of the expiry's total OI at each strike in view. Expected move ±{fmt(ch.expected_move_straddle, 0)} (from the ATM straddle {fmt(ch.atm_straddle, 1)}) is a statistical estimate, not a range guarantee.</p>
      </Card>
    </div>
  );
}

/* =====================================================================================
   08 AI Centre: command centre with the six engines, forecast paths and NO TRADE.
   ===================================================================================== */
function Score({ label, v, max = 100 }: { label: string; v: any; max?: number }) {
  const w = v == null ? 0 : Math.min(1, Math.abs(v) / max) * 50;
  return (
    <div className="score">
      <span>{label}</span>
      <div className="sb"><i className={v >= 0 ? "pos" : "neg"} style={{ width: `${w}%`, [v >= 0 ? "left" : "right"]: "50%" } as any} /></div>
      <b className={tone(v)}>{v == null ? "N/A" : sgn(v, 1)}</b>
    </div>
  );
}

export function AiCommandCentre({ focus, go }: { focus: string; go: Go }) {
  const { data: rg } = usePoll<any>("/api/regime", 4000);
  const { data: ri } = usePoll<any>("/api/regime_intelligence", 5000);
  const { data: pt } = usePoll<any>(`/api/patterns/${focus}`, 15000);
  const { data: sg } = usePoll<any>("/api/strategy", 5000);
  const { data: stt } = usePoll<any>("/api/status", 4000);
  const { data: op } = usePoll<any>(`/api/options/${focus}`, 8000);
  const r = rg?.regime?.[focus];
  const it = ri?.underlyings?.[focus];
  const fcs: any[] = (rg?.forecasts?.[focus] ?? []).slice().sort((a: any, b: any) => (a.horizon_min ?? 1e9) - (b.horizon_min ?? 1e9));
  const sel = (sg?.selections ?? []).find((s: any) => s.underlying === focus);
  const cands: any[] = (sg?.candidates?.[focus] ?? []).slice().sort((a: any, b: any) => (b.score ?? -1) - (a.score ?? -1));
  const ch = op?.chains?.[0];
  const risk = stt?.risk;
  const plat = stt?.platform;
  if (!rg) return <Empty>Loading…</Empty>;
  return (
    <div className="g12 ws">
      <Card title={`AI command centre · ${nm(focus)}`} className="c12"
        right={<Badge kind="muted">confidence ≠ probability ≠ direction</Badge>}>
        {!r ? <NA>No regime classification yet (first 5-minute bar pending).</NA> : (
          <div className="cmd">
            <div><span>Regime</span><b>{r.regime_name}</b><small>REG{String(r.regime_code ?? 0).padStart(2, "0")} · {r.status?.replace(/_/g, " ").toLowerCase()}</small></div>
            <div><span>Composite score D</span><b className={tone(r.composite_D)}>{sgn(r.composite_D, 1)}</b><small>−100…+100, a score</small></div>
            <div><span>Confidence</span><b>{r.confidence == null ? "—" : Number(r.confidence).toFixed(2)}</b><small>{r.confidence_band} · gate 0.65</small></div>
            <div><span>Coverage · agreement</span><b>{fmt((r.coverage ?? 0) * 100, 0)}% · {fmt((r.agreement ?? 0) * 100, 0)}%</b><small>inputs present · engines agreeing</small></div>
            <div><span>Maturity</span><b>{r.maturity ?? "—"}</b><small>remaining {fmt(r.remaining_opportunity?.points, 1)} pts of ±{fmt(r.remaining_opportunity?.expected_range, 1)}</small></div>
            <div><span>Invalidation</span><b>{fmt(r.invalidation?.level, 2)}</b><small>{r.invalidation?.rule ?? ""}</small></div>
          </div>)}
        {r && <div className="evid">
          <div><h4 className="pos">Supporting evidence</h4>{(r.supporting ?? []).length ? <ul>{r.supporting.map((s: string) => <li key={s}>{s}</li>)}</ul> : <p className="small muted">None listed.</p>}</div>
          <div><h4 className="neg">Conflicting evidence</h4>{(r.conflicting ?? []).length ? <ul>{r.conflicting.map((s: string) => <li key={s}>{s}</li>)}</ul> : <p className="small muted">None listed.</p>}</div>
          <div><h4>Model and freshness</h4><p className="small">Classifier {r.classifier_version ?? "—"} · as of {istTime(r.as_of_ms)} IST · permitted action: <b>paper only</b>, through the strategy and risk gates.</p></div>
        </div>}
      </Card>

      <Card title="Regime engine (advisory scores)" className="c4" right={<button className="link" onClick={() => go("ai", "Early Transition Intelligence (advisory)")}>Detail</button>}>
        {!it ? <NA>Regime intelligence is warming up.</NA> : <>
          <Score label="Micro" v={it.micro_score} /><Score label="Trading" v={it.trading_score} /><Score label="Macro" v={it.macro_score} />
          <Score label="Final" v={it.final_regime_score} />
          <p className="small muted">{it.status}. Unavailable inputs (delta, breadth, institutional flow) are left out and the weights renormalised, not set to zero.</p>
        </>}
      </Card>

      <Card title="ORACLE forecasts" className="c4" right={<button className="link" onClick={() => go("ai", "ORACLE Validation (forecast vs actual)")}>Validation</button>}>
        {!fcs.length ? <NA>No forecasts yet.</NA> : (
          <Table dense cols={[
            { k: "h", label: "Horizon", r: (f) => f.horizon === "close" ? "to close" : `${fmt(f.horizon_min, 0)} min` },
            { k: "p50", label: "P50", num: true, r: (f) => <span className={tone((f.calibrated?.p50 ?? f.p50) - f.spot)}>{fmt(f.calibrated?.p50 ?? f.p50, 1)}</span> },
            { k: "band", label: "P10 – P90", num: true, r: (f) => `${fmt(f.calibrated?.p10 ?? f.p10, 0)} – ${fmt(f.calibrated?.p90 ?? f.p90, 0)}` },
            { k: "s", label: "Status", r: (f) => <Badge kind={f.calibrated?.status?.startsWith("CALIBRATED") ? "ok" : "muted"}>{f.calibrated?.status?.startsWith("CALIBRATED") ? "calibrated" : "raw"}</Badge> },
          ]} rows={fcs} />)}
        {fcs[0] && <p className="small muted">Model {fcs[0].model_version}. A distribution, not a direction call; the scenario classifier is not built.</p>}
      </Card>

      <Card title="Pattern engine (rule-based)" className="c4" right={<button className="link" onClick={() => go("charts", "Chart Pattern Analysis (rule-based)")}>Detail</button>}>
        {!pt ? <Empty>Loading…</Empty> : <>
          <div className="kv small">
            <div><span>Chart patterns</span><b>{(pt.patterns ?? []).length ? pt.patterns.map((p: any) => p.name ?? p.kind).join(", ") : "None detected"}</b></div>
            <div><span>Latest candle pattern</span><b className={pt.latest_candle?.bias === "BULLISH" ? "pos" : pt.latest_candle?.bias === "BEARISH" ? "neg" : ""}>{pt.latest_candle ? `${pt.latest_candle.pattern} at ${istTime(pt.latest_candle.t).slice(0, 5)}` : "—"}</b></div>
            <div><span>Nearest levels</span><b>{(pt.levels ?? []).slice(0, 3).map((l: any) => `${fmt(l.price, 0)} ${l.kind === "RESISTANCE" ? "R" : "S"}`).join(" · ") || "—"}</b></div>
          </div>
          <p className="small muted">{pt.method} · {pt.validation}. Historical follow-through in this session: {(pt.candle_follow ?? []).slice(0, 2).map((c: any) => `${c.pattern} ${c.followed}/${c.n}`).join(", ") || "—"}.</p>
        </>}
      </Card>

      <Card title="Volatility engine" className="c4">
        {!ch ? <NA>No option chain.</NA> : <div className="kv small">
          <div><span>ATM IV</span><b>{fmt(ch.atm_iv, 1)}%</b></div>
          <div><span>Expected move (straddle)</span><b>±{fmt(ch.expected_move_straddle, 0)} pts</b></div>
          <div><span>Regime expected range</span><b>{r?.expected_range == null ? "—" : `±${fmt(r.expected_range, 1)} pts`}</b></div>
          <div><span>Volatility score (advisory)</span><b className={tone(it?.volatility_score)}>{sgn(it?.volatility_score, 1)}</b></div>
          <div><span>IV rank (1 year)</span><b className="muted">Not computed</b></div>
        </div>}
      </Card>

      <Card title="Strategy engine" className="c4" right={<button className="link" onClick={() => go("strategy", "AI Strategy Selector")}>Detail</button>}>
        {!sel ? <NA>No strategy decision yet.</NA> : <>
          <p><Badge kind={sel.decision === "SELECTED" ? "ok" : "warn"}>{sel.decision.replace(/_/g, " ")}</Badge> <span className="small muted">at {istTime(sel.ts_ms)} IST · {sel.n_passing}/{sel.n_candidates} passed</span></p>
          {cands.length ? <ul className="cands">{cands.slice(0, 4).map((c) => (
            <li key={c.candidate_id}><span className={`dot ${c.direction > 0 ? "pos" : "neg"}`} /><span className="nm">{c.strategy_id} {c.strategy_name}</span><b>{fmt(c.score, 0)}</b>
              <Badge kind={c.state === "SELECTED" ? "ok" : c.state === "REJECTED" ? "bad" : "info"}>{c.state.replace(/_/g, " ").toLowerCase()}</Badge></li>))}</ul> : null}
        </>}
      </Card>

      <Card title="Risk engine" className="c4" right={<button className="link" onClick={() => go("risk", "Risk Limits")}>Limits</button>}>
        {!risk ? <Empty>Loading…</Empty> : <div className="kv small">
          <div><span>Platform state</span><b className={plat?.state === "NORMAL" ? "pos" : "neg"}>{plat?.state ?? "—"}</b></div>
          <div><span>Realised today</span><b className={tone(risk.realised_today)}>{inr(risk.realised_today)}</b></div>
          <div><span>Open positions · open risk</span><b>{risk.open_positions} · {inr(risk.open_risk)}</b></div>
          <div><span>Consecutive losses</span><b>{risk.consecutive_losses}</b></div>
          <div><span>Halt</span><b>{risk.halted_reason ?? "none"}</b></div>
          <div><span>Live execution</span><b className="neg">LOCKED</b></div>
        </div>}
      </Card>

      <Card title="Trade ranking" className="c6">
        {!cands.length ? <Empty>No candidates at the last decision.</Empty> :
          <Table dense cols={[
            { k: "strategy_id", label: "Strategy", r: (c) => `${c.strategy_id} ${c.strategy_name}` },
            { k: "score", label: "Score", num: true, r: (c) => fmt(c.score, 1) },
            { k: "rr", label: "Net R:R", num: true, r: (c) => c.economics?.net_rr == null ? "—" : fmt(c.economics.net_rr, 2) },
            { k: "state", label: "State", r: (c) => c.state.replace(/_/g, " ").toLowerCase() },
          ]} rows={cands} />}
      </Card>

      <Card title="NO TRADE intelligence" className="c6" right={<button className="link" onClick={() => go("learning", "Behaviour Analysis")}>History</button>}>
        {!sel ? <Empty>No decision yet.</Empty> : sel.decision === "SELECTED" ? <p className="small">The last decision selected a trade.</p> : <>
          <p className="small">Why the engine is not trading {nm(focus)} right now:</p>
          <Codes codes={[...(sel.no_trade_reasons ?? []), ...(cands.flatMap((c) => Object.values(c.gates ?? {}).filter((g: any) => g && g.pass === false && g.code).map((g: any) => g.code)))].filter((v, i, a) => a.indexOf(v) === i).slice(0, 8)} />
          <p className="small muted">NO TRADE is a valid decision. Probability of success is not calibrated, so it is not shown.</p>
        </>}
      </Card>
    </div>
  );
}

/* =====================================================================================
   10 Trading (paper only): proposal pad, active paper positions, execution analytics.
   ===================================================================================== */
export function PaperTradingWorkspace({ focus, go }: { focus: string; go: Go }) {
  const { data: ex } = usePoll<any>("/api/execution", 4000);
  const { data: ea } = usePoll<any>("/api/execution_analytics", 8000);
  const { data: sg } = usePoll<any>("/api/strategy", 5000);
  const sel = (sg?.selections ?? []).find((s: any) => s.underlying === focus);
  const cands: any[] = sg?.candidates?.[focus] ?? [];
  const best = cands.find((c) => c.candidate_id === sel?.best) ?? cands.slice().sort((a, b) => (b.score ?? -1) - (a.score ?? -1))[0];
  const open = (ex?.positions ?? []).filter((p: any) => p.status === "OPEN");
  const closed = (ex?.positions ?? []).filter((p: any) => p.status === "CLOSED");
  return (
    <div className="g12 ws">
      <Card title="Paper order pad (engine proposal)" className="c4" right={<Badge kind="paper">PAPER ONLY</Badge>}>
        {!best ? <NA>No candidate for {nm(focus)} at the last decision.</NA> : <div className="kv small">
          <div><span>Instrument</span><b>{(best.legs ?? []).map((l: any) => `${l.side} ${fmt(l.strike, 0)} ${l.kind}`).join(" / ")}</b></div>
          <div><span>Strategy</span><b>{best.strategy_id} {best.strategy_name}</b></div>
          <div><span>Quantity</span><b>{fmt(best.economics?.qty, 0)}</b></div>
          <div><span>Entry reference</span><b>{fmt(best.economics?.entry_ref, 2)}</b></div>
          <div><span>Entry condition</span><b>{best.design?.confirmation?.trigger ?? best.design?.trigger ?? "5-minute bar close"}</b></div>
          <div><span>Stop / target premium</span><b>{fmt(best.economics?.initial_stop_premium ?? best.design?.initial_stop_premium, 2)} / {fmt(best.economics?.target_premium ?? best.design?.target_premium, 2)}</b></div>
          <div><span>Risk check</span><b className={best.gates?.RISK_FIT?.pass ? "pos" : "neg"}>{best.gates?.RISK_FIT ? (best.gates.RISK_FIT.pass ? "within limits" : best.gates.RISK_FIT.code) : "—"}</b></div>
          <div><span>State</span><b>{best.state.replace(/_/g, " ").toLowerCase()}</b></div>
        </div>}
        <p className="small muted">This pad shows what the engine would do. There is no manual order entry and no connection to live order routing; a paper order needs the supervisor's AUTHORISED_FOR_PAPER record.</p>
      </Card>

      <Card title="Active paper positions" className="c8" right={<button className="link" onClick={() => go("trading", "Live Desk")}>Detail</button>}>
        {!ex ? <Empty>Loading…</Empty> : !open.length && !closed.length ? <p className="small muted">No paper positions this session.</p> : <>
          {!open.length && <p className="small muted">No open paper positions. The {closed.length} closed today are listed below.</p>}
          <Table dense cols={[
            { k: "u", label: "Underlying", r: (p) => nm(p.underlying) },
            { k: "s", label: "Strategy", r: (p) => `${p.strategy_id} · ${p.engine_id}` },
            { k: "l", label: "Legs", r: (p) => (p.legs ?? []).map((l: any) => `${l.side ?? ""} ${legName(l.instrument_id)} × ${l.qty ?? ""}`).join(" / ") },
            { k: "e", label: "Entry", num: true, r: (p) => fmt(p.entry_value, 2) },
            { k: "v", label: "Now (bid)", num: true, r: (p) => fmt(p.last_value, 2) },
            { k: "u2", label: "Unrealised", num: true, r: (p) => { const q = (p.legs?.[0]?.qty ?? p.legs?.[0]?.quantity ?? null); const d = p.last_value != null ? p.last_value - p.entry_value : null; return <span className={tone(d)}>{d == null ? "—" : q ? inr(d * q) : `${sgn(d, 2)} pts`}</span>; } },
            { k: "st", label: "Stop / target", num: true, r: (p) => `${fmt(p.stop, 2)} / ${fmt(p.target, 2)}` },
            { k: "r", label: "Ratchet", r: (p) => (p.ratchet ?? "").replace(/_/g, " ").toLowerCase() },
            { k: "o", label: "Opened", r: (p) => istTime(p.opened_ms).slice(0, 5) },
            ...(open.length ? [] : [{ k: "x", label: "Exit", r: (p: any) => <span className="small">{(p.exit_reason ?? "").replace(/^EXIT_/, "").replace(/_/g, " ").toLowerCase()}</span> }]),
          ]} rows={open.length ? open : closed} /></>}
        <p className="small muted">Values are executable bids (what a paper exit would get), not mids. Position Greeks: see the leg detail in Open Positions.</p>
      </Card>

      <Card title="Execution analytics" className="c12" right={<button className="link" onClick={() => go("trading", "Orders & Fills")}>Detail</button>}>
        {!ea ? <Empty>Loading…</Empty> : <>
          <div className="tiles six">
            <div><span>Orders</span><b>{ea.orders ?? 0}</b></div>
            <div><span>Filled</span><b>{ea.filled_orders ?? 0}</b></div>
            <div><span>Fill rate</span><b>{ea.fill_rate == null ? "—" : `${fmt(ea.fill_rate * 100, 0)}%`}</b></div>
            <div><span>Avg slippage</span><b>{ea.avg_slippage_pts == null ? "—" : `${fmt(ea.avg_slippage_pts, 2)} pts`}</b></div>
            <div><span>Total slippage</span><b>{inr(ea.total_slippage_inr)}</b></div>
            <div><span>Avg quote-to-fill latency</span><b>{ea.avg_latency_ms == null ? "—" : `${fmt(ea.avg_latency_ms / 1000, 1)} s`}</b></div>
          </div>
          {(ea.fills ?? []).length ? <Table dense cols={[
            { k: "t", label: "Time", r: (f) => istTime(f.t) },
            { k: "purpose", label: "Purpose" }, { k: "side", label: "Side" }, { k: "qty", label: "Qty", num: true },
            { k: "mid", label: "Quote mid", num: true, r: (f) => fmt(f.mid, 2) },
            { k: "price", label: "Paper fill", num: true, r: (f) => fmt(f.price, 2) },
            { k: "sl", label: "Slippage", num: true, r: (f) => <span className={f.slippage_pts > 0 ? "neg" : ""}>{fmt(f.slippage_pts, 2)} pts · {inr(f.slippage_inr)}</span> },
            { k: "fm", label: "Fast market", r: (f) => f.fast_market ? "yes" : "" },
          ]} rows={(ea.fills as any[]).slice(0, 12)} /> : <p className="small muted">No paper fills yet.</p>}
          <p className="small muted">{ea.note} Fill model {ea.fill_model_version}.</p>
        </>}
      </Card>
    </div>
  );
}

/* =====================================================================================
   12 Backtesting: last finished job: equity curve, trade analysis, walk-forward, Monte Carlo,
   regime performance, costs.
   ===================================================================================== */
function rng(seed: number) { let s = seed >>> 0; return () => ((s = (s * 1664525 + 1013904223) >>> 0) / 2 ** 32); }

function monteCarlo(pnl: number[], runs = 1000) {
  if (pnl.length < 2) return null;
  const r = rng(42), dds: number[] = [], ends: number[] = [];
  for (let k = 0; k < runs; k++) {
    let eq = 0, pk = 0, dd = 0;
    for (let i = 0; i < pnl.length; i++) { eq += pnl[Math.floor(r() * pnl.length)]; pk = Math.max(pk, eq); dd = Math.min(dd, eq - pk); }
    dds.push(dd); ends.push(eq);
  }
  dds.sort((a, b) => a - b); ends.sort((a, b) => a - b);
  const q = (xs: number[], p: number) => xs[Math.min(xs.length - 1, Math.floor(p * xs.length))];
  return { dd5: q(dds, 0.05), dd50: q(dds, 0.5), end5: q(ends, 0.05), end50: q(ends, 0.5), end95: q(ends, 0.95), pLoss: ends.filter((e) => e < 0).length / runs };
}

export function BacktestWorkspace({ go }: { go: Go }) {
  const { data: list } = usePoll<any>("/api/backtest", 6000);
  const last = (list?.jobs ?? []).find((j: any) => j.state === "FINISHED");
  const { data: job } = usePoll<any>(last ? `/api/backtest/${last.id}?full=true` : "/api/backtest", last ? 30000 : 60000);
  const { data: wf } = usePoll<any>("/api/oracle_research/walk_forward", 30000);
  const full = last && job?.id === last.id ? job : null;
  const trades = useMemo(() => (full?.runs ?? []).flatMap((r: any) => (r.trades ?? []).map((t: any) => ({ ...t, run: r.label })))
    .filter((t: any) => t.status === "CLOSED" && t.net_pnl != null).sort((a: any, b: any) => (a.closed_ms ?? 0) - (b.closed_ms ?? 0)), [full]);
  const a = full?.summary?.analytics;
  const pf = a?.portfolio;
  const mc = useMemo(() => monteCarlo(trades.map((t: any) => t.net_pnl)), [trades]);
  const wfr = (wf?.runs ?? []).find((r: any) => r.state === "FINISHED");
  if (!list) return <Empty>Loading…</Empty>;
  if (!last) return (
    <div className="grid two"><Card title="Backtest overview" className="span2">
      <NA>No finished backtest yet. Run one in Strategy Center › Backtesting on recorded sessions, DhanHQ history days, or simulated days.</NA>
      <div className="row" style={{ marginTop: 10 }}><button className="sm" onClick={() => go("strategy", "Backtesting")}>Open Backtesting</button></div>
    </Card></div>);
  let eq = 0;
  const curve = [{ x: 0, y: 0 }, ...trades.map((t: any, i: number) => ({ x: i + 1, y: (eq += t.net_pnl) }))];
  const costs = trades.reduce((s: number, t: any) => s + (t.costs?.total ?? 0), 0);
  const gross = trades.reduce((s: number, t: any) => s + (t.gross_pnl ?? 0), 0);
  const regs = Object.entries(a?.strategy_regime_matrix ?? {}).map(([k, v]: any) => ({ k, ...v })).sort((x: any, y: any) => y.n - x.n);
  const synth = (full?.summary?.synthetic_runs ?? 0) > 0;
  return (
    <div className="g12 ws">
      <Card title={`Equity curve · backtest ${last.id}`} className="c12"
        right={<span className="row">{synth && <Badge kind="synthetic">SYNTHETIC days included</Badge>}<Badge kind={pf?.sample === "OK" ? "ok" : "warn"}>{pf?.sample === "OK" ? "sample OK" : "insufficient sample"}</Badge>
          <button className="link" onClick={() => go("strategy", "Backtesting")}>All backtests</button></span>}>
        {!trades.length ? <NA>This backtest closed no trades.</NA> :
          <LineChart height={240} fullDay={false} xFmt={(v) => `#${fmt(v, 0)}`} yFmt={(v) => inr(v)} zero
            series={[{ name: "Cumulative net P&L", color: "var(--c1)", points: curve, fillZero: true }]} />}
        <p className="small muted">{full?.note} {(full?.runs ?? []).length} day(s): {(full?.runs ?? []).map((r: any) => r.label).join(" · ")}. Forecast accuracy is reported separately (ORACLE validation), not mixed with trading profit.</p>
      </Card>

      <Card title="Trade analysis" className="c4">
        {!pf ? <Empty>No summary.</Empty> : <div className="kv small">
          <div><span>Closed trades</span><b>{pf.closed_trades}</b></div>
          <div><span>Win rate</span><b>{pf.win_rate == null ? "—" : `${fmt(pf.win_rate * 100, 0)}%`}</b></div>
          <div><span>Avg winner / loser</span><b>{inr(pf.avg_winner)} / {inr(pf.avg_loser)}</b></div>
          <div><span>Profit factor</span><b>{fmt(pf.profit_factor, 2)}</b></div>
          <div><span>Expectancy (95% CI)</span><b className={tone(pf.expectancy)}>{inr(pf.expectancy)}{pf.expectancy_ci95 ? ` (${inr(pf.expectancy_ci95[0])} to ${inr(pf.expectancy_ci95[1])})` : ""}</b></div>
          <div><span>Max drawdown</span><b className="neg">{inr(pf.max_drawdown)}</b></div>
          <div><span>Sharpe / Sortino / CAGR</span><b className="muted">Not computed</b></div>
        </div>}
      </Card>

      <Card title="Walk-forward (ORACLE)" className="c4" right={<button className="link" onClick={() => go("ai", "ORACLE Validation (forecast vs actual)")}>Detail</button>}>
        {!wfr ? <NA>No walk-forward run yet. It needs DhanHQ history days.</NA> : <div className="kv small">
          <div><span>Run</span><b>{wfr.id}</b></div>
          <div><span>Underlying</span><b>{nm(wfr.underlying)}</b></div>
          <div><span>Days · folds</span><b>{wfr.days} · {wfr.folds}</b></div>
          <div><span>Window</span><b>{wfr.first_day} → {wfr.last_day}</b></div>
          <div><span>Grade</span><b className={/PASS|GOOD/.test(wfr.grade ?? "") ? "pos" : "warn"}>{wfr.grade}</b></div>
        </div>}
        <p className="small muted">Chronological folds; each fold is tested only on days after its training window.</p>
      </Card>

      <Card title="Monte Carlo (trade resampling)" className="c4">
        {!mc ? <NA status="NOT COMPUTED">Needs at least 2 closed trades.</NA> : <div className="kv small">
          <div><span>Median end P&L</span><b className={tone(mc.end50)}>{inr(mc.end50)}</b></div>
          <div><span>5th – 95th percentile</span><b>{inr(mc.end5)} to {inr(mc.end95)}</b></div>
          <div><span>Median max drawdown</span><b className="neg">{inr(mc.dd50)}</b></div>
          <div><span>5% worst drawdown</span><b className="neg">{inr(mc.dd5)}</b></div>
          <div><span>Share of runs ending in loss</span><b>{fmt(mc.pLoss * 100, 0)}%</b></div>
        </div>}
        <p className="small muted">1,000 resamples (with replacement, fixed seed) of these {trades.length} trades. Under 30 trades the spread is not meaningful.</p>
      </Card>

      <Card title="Regime performance" className="c4">
        {!regs.length ? <Empty>No trades by regime.</Empty> : <Table dense cols={[
          { k: "k", label: "Strategy | regime", r: (r) => r.k.replace("|", " · ") },
          { k: "n", label: "Trades", num: true },
          { k: "e", label: "Expectancy", num: true, r: (r) => <span className={tone(r.expectancy)}>{inr(r.expectancy)}</span> },
        ]} rows={regs.slice(0, 10)} />}
        {regs.length > 0 && <p className="small muted">Cells under 30 trades are an insufficient sample. Sharpe, Sortino and CAGR need a daily return series over many days.</p>}
      </Card>

      <Card title="Cost analysis" className="c4">
        {!trades.length ? <Empty>No closed trades.</Empty> : <>
          <div className="kv small">
            <div><span>Gross P&L</span><b className={tone(gross)}>{inr(gross)}</b></div>
            <div><span>Costs (brokerage, STT, fees, GST)</span><b className="neg">{inr(-costs)}</b></div>
            <div><span>Net P&L</span><b className={tone(gross - costs)}>{inr(gross - costs)}</b></div>
            <div><span>Costs as share of gross</span><b>{gross > 0 ? `${fmt(costs / gross * 100, 0)}%` : "—"}</b></div>
          </div>
          <p className="small muted">Cost table {trades[0]?.costs?.version ?? "—"}. Spreads are inside the fill prices, not in this line.</p>
        </>}
      </Card>

      <Card title="Replay" className="c4">
        <p className="small">Any recorded day, or a day rebuilt from DhanHQ history, can be replayed bar by bar with the same engines.</p>
        <div className="row"><button className="sm" onClick={() => go("research", "Replay & Saved Data")}>Saved days</button>
          <button className="ghost sm" onClick={() => go("research", "Trade Research")}>Trade research</button></div>
        <p className="small muted">Use “Session” in the header to start a replay of a particular day.</p>
      </Card>
    </div>
  );
}

/* =====================================================================================
   14 Data Quality: every source with timestamps, freshness, coverage, provenance and validation.
   ===================================================================================== */
export function DataQualityWorkspace({ go }: { go: Go }) {
  const { data: feed } = usePoll<any>("/api/feed", 3000);
  const { data: st } = usePoll<any>("/api/status", 4000);
  const { data: ix } = usePoll<any>("/api/indices", 8000);
  const { data: cs } = usePoll<any>("/api/context/sources", 30000);
  const { data: sys } = usePoll<any>("/api/system", 8000);
  const { data: mk } = usePoll<any>("/api/market", 4000);
  const dh = st?.data_health ?? {};
  const now = st?.now_ms ?? 0;
  const rows: any[] = [];
  for (const q of mk?.quotes ?? []) {
    const u = q.instrument_id.replace(/^NSE_(IDX|FUT)_/, "").replace(/_.*/, "");
    const h = dh[u];
    rows.push({ src: `DhanHQ feed · ${q.instrument_id.replace(/^NSE_/, "").replace(/_/g, " ")}`, src_ms: q.trade_ms ?? null,
      rcv_ms: q.age_ms != null && now ? now - Math.max(0, q.age_ms) : null, age: q.age_ms != null ? Math.max(0, q.age_ms) / 1000 : null,
      prov: q.provenance, valid: q.quality === "VALID" ? (h?.result ?? "PASS") : q.quality ?? "—", conf: null });
  }
  for (const r of ix?.rows ?? []) {
    rows.push({ src: `DhanHQ index · ${r.label}`, src_ms: null, rcv_ms: r.receive_ms ?? null, age: r.receive_ms && now ? (now - r.receive_ms) / 1000 : null,
      prov: r.status === "OK" ? (r.provenance ?? "REAL") : "UNAVAILABLE", valid: r.status === "OK" ? "PASS" : r.reason ?? r.status, conf: null });
  }
  for (const s of cs?.sources ?? []) {
    rows.push({ src: `Context · ${s.label ?? s.id}`, src_ms: s.as_of_ms ?? null, rcv_ms: s.fetched_ms ?? null, age: s.fetched_ms ? (Date.now() - s.fetched_ms) / 1000 : null,
      prov: s.provenance ?? (s.ok ? "REAL" : "UNAVAILABLE"), valid: s.ok === false ? (s.error ?? "FAILED") : s.ok ? "OK" : "—", conf: null });
  }
  const fresh = rows.filter((r) => r.age != null && r.age <= 15).length;
  const unavailable = rows.filter((r) => r.prov === "UNAVAILABLE").length;
  const counters = dh.counters ?? {};
  const tot = Object.values(counters).reduce((s: number, v: any) => s + (v as number), 0) as number;
  return (
    <div className="g12 ws">
      <Card title="Source overview" className="c12" right={<span className="small muted">{rows.length} sources · {fresh} fresh (≤15 s) · {unavailable} unavailable</span>}>
        {rows.length > 0 && <div className="dq-heat" role="list" aria-label="Source status heatmap">{rows.map((r, i) => {
          const tone = r.prov === "UNAVAILABLE" ? "na" : String(r.valid).match(/^(PASS|OK)$/) ? (r.age != null && r.age <= 15 ? "up" : "flat") : "down";
          return <div key={i} role="listitem" className={`gtile ${tone}`} title={`${r.src}\n${r.prov} · ${r.valid}${r.age != null ? ` · ${fmt(r.age, 1)} s old` : ""}`}>
            <span className="gt-name">{r.src.replace(/^(DhanHQ (feed|index)|Context) · /, "")}</span>
            <span className="gt-chg small">{r.prov === "UNAVAILABLE" ? "UNAVAILABLE" : r.age != null ? `${fmt(r.age, 0)} s` : String(r.valid)}</span></div>;
        })}</div>}
        {!rows.length ? <Empty>No sources in this session yet.</Empty> : <Table dense cols={[
          { k: "src", label: "Source" },
          { k: "s", label: "Source time", r: (r) => r.src_ms ? istTime(r.src_ms) : "—" },
          { k: "r", label: "Received", r: (r) => r.rcv_ms ? istTime(r.rcv_ms) : "—" },
          { k: "age", label: "Freshness", num: true, r: (r) => r.age == null ? "—" : <span className={feed?.mode === "live" && r.age > 15 ? "neg" : ""}>{fmt(r.age, 1)} s</span> },
          { k: "prov", label: "Provenance", r: (r) => <Badge kind={r.prov === "REAL" ? "ok" : r.prov === "SYNTHETIC" ? "synthetic" : r.prov === "UNAVAILABLE" ? "muted" : "info"}>{r.prov ?? "—"}</Badge> },
          { k: "valid", label: "Validation", r: (r) => <span className={r.valid === "PASS" || r.valid === "OK" ? "pos" : r.valid === "—" ? "muted" : "warn"}>{String(r.valid).replace(/_/g, " ").toLowerCase()}</span> },
        ]} rows={rows} />}
        <p className="small muted">Freshness is measured on the session clock (replays use the replayed time). In replay a quote can look old because the replay has moved on, not because the feed is late.</p>
      </Card>

      <Card title="Market data validation" className="c4" right={<button className="link" onClick={() => go("system", "Data Governance")}>Detail</button>}>
        <div className="kv small">
          {["NIFTY", "BANKNIFTY"].map((u) => <div key={u}><span>{nm(u)}</span><b className={dh[u]?.result === "PASS" ? "pos" : "warn"}>{dh[u]?.result ?? "—"}{dh[u]?.reasons?.length ? ` · ${dh[u].reasons.join(", ")}` : ""}</b></div>)}
          <div><span>Observations valid</span><b>{tot ? `${fmt((counters.VALID ?? 0) / tot * 100, 1)}%` : "—"}</b></div>
          <div><span>Degraded / rejected</span><b>{fmt(counters.DEGRADED ?? 0, 0)} / {fmt(counters.REJECTED ?? counters.INVALID ?? 0, 0)}</b></div>
          <div><span>Rule version</span><b>{dh.rule_version ?? "—"}</b></div>
        </div>
      </Card>

      <Card title="Latency and feed" className="c4">
        {!feed ? <Empty>Loading…</Empty> : <div className="kv small">
          <div><span>Mode · state</span><b>{feed.mode} · {feed.state}</b></div>
          <div><span>Records (obs / chain)</span><b>{fmt(feed.by_kind?.obs, 0)} / {fmt(feed.by_kind?.chain, 0)}</b></div>
          <div><span>Rate (10 s / 60 s)</span><b>{fmt(feed.per_s_10s, 0)} / {fmt(feed.per_s_60s, 0)} per s</b></div>
          <div><span>Exchange-to-receive lag (median)</span><b>{dh.clock?.median_lag_ms == null ? "—" : `${fmt(dh.clock.median_lag_ms, 0)} ms`}</b></div>
          <div><span>Last data</span><b>{feed.last_data_ms ? istTime(feed.last_data_ms) : "—"}</b></div>
          <div><span>DhanHQ REST (per min · errors)</span><b>{feed.dhan_rest?.per_min ?? 0} · {feed.dhan_rest?.errors_per_min ?? 0}</b></div>
        </div>}
      </Card>

      <Card title="API and component health" className="c4" right={<button className="link" onClick={() => go("system", "System Health")}>Detail</button>}>
        {!sys ? <Empty>Loading…</Empty> : <ul className="comps">{(sys.components ?? []).map((c: any) => (
          <li key={c.component} title={c.state}><span className={`dot ${c.state === "OK" ? "pos" : c.state === "WARN" || c.state === "DEGRADED" || c.state === "NOT USED" ? "" : "neg"}`} /><b>{c.component}</b><span className="small muted">{c.detail}</span></li>))}</ul>}
      </Card>
    </div>
  );
}
