/* 01 Dashboard › Executive Overview, laid out after the Master UI Specification v2.0 mockup:
   chart as the visual anchor, AI signal, breadth gauge, sectors, compact chain, OI, Greeks, news,
   portfolio, risk, strategy candidates and watchlist. Values come from the existing APIs; where a
   source is missing the panel says so (no fabricated numbers). */
import { fmt, inr, istTime, usePoll } from "./api";
import { Columns } from "./charts";
import { Badge, Card, Codes, Empty, Table } from "./ui";
import PriceChart from "./PriceChart";
import { Go } from "./pages";
import { IndexHeatmap } from "./heatmap";

const NAME: Record<string, string> = { NIFTY: "NIFTY 50", BANKNIFTY: "BANK NIFTY" };
const pctText = (v: any, d = 2) => (v == null ? "—" : `${v >= 0 ? "+" : ""}${fmt(v, d)}%`);

function NA({ children }: { children: React.ReactNode }) {
  return <div className="na-box"><Badge kind="muted">UNAVAILABLE</Badge> <span className="small muted">{children}</span></div>;
}

/* ---------- AI trade signal (from the last strategy decision; paper only) ---------- */
function SignalCard({ focus, go }: { focus: string; go: Go }) {
  const { data: sg } = usePoll<any>("/api/strategy", 4000);
  const { data: rg } = usePoll<any>("/api/regime", 4000);
  const r = rg?.regime?.[focus];
  const sel = (sg?.selections ?? []).find((s: any) => s.underlying === focus);
  const cands: any[] = sg?.candidates?.[focus] ?? [];
  const best = cands.find((c) => c.candidate_id === sel?.best) ?? cands.filter((c) => c.state === "SELECTED")[0];
  const decision = sel?.decision ?? "WAITING";
  const kind = decision === "SELECTED" ? "ok" : decision.startsWith("WAIT") ? "warn" : "muted";
  const conf = r?.confidence;
  const eco = best?.economics ?? {};
  const leg = best?.legs?.[0];
  const head = decision === "SELECTED" && best ? `${best.direction > 0 ? "Bullish" : "Bearish"} · ${best.strategy_name}` : decision === "WAITING" ? "No decision yet" : decision.replace(/_/g, " ");
  return (
    <Card title="AI trade signal" className="c3 sig" right={<Badge kind={kind}>{decision.replace(/_/g, " ")}</Badge>}>
      <div className={`sig-head ${decision === "SELECTED" ? (best?.direction > 0 ? "pos" : "neg") : ""}`}>
        <span className="sig-ic" aria-hidden>{decision === "SELECTED" ? (best?.direction > 0 ? "▲" : "▼") : "■"}</span>
        <div><b>{head}</b><div className="small muted">{NAME[focus] ?? focus} · paper only · {sel ? `at ${istTime(sel.ts_ms)} IST` : "first 5-minute bar pending"}</div></div>
      </div>
      <div className="sig-conf">
        <span>Regime confidence</span><b>{conf == null ? "—" : fmt(conf * 100, 0)}</b>
        <div className="km"><i className={conf >= 0.65 ? "pos" : conf >= 0.4 ? "warn" : "neg"} style={{ width: `${(conf ?? 0) * 100}%` }} /></div>
        <span className="small muted">a score, not a probability · gate 0.65</span>
      </div>
      {decision === "SELECTED" && best ? (
        <div className="kv small">
          <div><span>Contract</span><b>{leg ? `${leg.strike} ${leg.kind} ${leg.expiry}` : "—"}</b></div>
          <div><span>Entry (ask)</span><b>{fmt(eco.entry_ref, 2)}</b></div>
          <div><span>Target premium</span><b className="pos">{fmt(eco.target_premium, 2)}</b></div>
          <div><span>Stop premium</span><b className="neg">{fmt(eco.initial_stop_premium, 2)}</b></div>
          <div><span>Net reward : risk</span><b>{eco.net_rr == null ? "—" : `1 : ${fmt(eco.net_rr, 2)}`}</b></div>
          <div><span>Probability of success</span><b className="muted">Not calibrated</b></div>
        </div>
      ) : (
        <div className="small">
          {sel?.no_trade_reasons?.length ? <><b>Why no trade:</b> <Codes codes={sel.no_trade_reasons} /></> : <span className="muted">NO TRADE is a valid decision; the engine waits for its gates.</span>}
        </div>
      )}
      <div className="row"><button className="sm" onClick={() => go("strategy", "AI Strategy Selector")}>View strategy</button>
        <button className="ghost sm" onClick={() => go("ai", "Explainable AI")}>Evidence</button></div>
    </Card>
  );
}

/* ---------- breadth gauge (NIFTY 50 constituents) ---------- */
function BreadthGauge({ go }: { go: Go }) {
  const { data } = usePoll<any>("/api/board/markets", 6000);
  const b = data?.breadth;
  const ok = b?.priced > 0;
  const adv = b?.advances ?? 0, dec = b?.declines ?? 0, un = b?.unchanged ?? 0, n = Math.max(adv + dec + un, 1);
  const R = 62, cx = 80, cy = 74;
  const arc = (a0: number, a1: number) => {
    const p = (a: number) => [cx - R * Math.cos(Math.PI * a), cy - R * Math.sin(Math.PI * a)];
    const [x0, y0] = p(a0), [x1, y1] = p(a1);
    return `M${x0.toFixed(1)},${y0.toFixed(1)} A${R},${R} 0 ${a1 - a0 > 0.5 ? 1 : 0} 1 ${x1.toFixed(1)},${y1.toFixed(1)}`;
  };
  const fa = adv / n, fu = un / n;
  return (
    <Card title="Market breadth" right={<button className="link" onClick={() => go("market", "Market Breadth")}>Detail</button>}>
      {!data ? <Empty>Loading…</Empty> : !ok ? <NA>{data.note ?? "Needs NIFTY 50 stock prices (DhanHQ token)."}</NA> : (
        <div className="gauge-row">
          <svg viewBox="0 0 160 84" className="gauge" role="img" aria-label={`${adv} advances, ${dec} declines`}>
            <path d={arc(0, 1)} className="g-bg" />
            {fa > 0 && <path d={arc(0, fa)} className="g-pos" />}
            {fu > 0 && <path d={arc(fa, fa + fu)} className="g-mid" />}
            {dec > 0 && <path d={arc(fa + fu, 1)} className="g-neg" />}
            <text x={cx} y={cy - 12} textAnchor="middle" className="g-val">{adv}</text>
            <text x={cx} y={cy + 4} textAnchor="middle" className="g-lab">advancing of {n}</text>
          </svg>
          <ul className="legend">
            <li><i className="pos" />Advances <b>{adv}</b> <span className="muted">({fmt(adv / n * 100, 0)}%)</span></li>
            <li><i className="neg" />Declines <b>{dec}</b> <span className="muted">({fmt(dec / n * 100, 0)}%)</span></li>
            <li><i className="mid" />Unchanged <b>{un}</b></li>
            <li className="small muted">A/D {b.ad_ratio == null ? "—" : fmt(b.ad_ratio, 2)}</li>
          </ul>
        </div>
      )}
    </Card>
  );
}

/* ---------- sector performance (DhanHQ sector indices) ---------- */
function Sectors({ go }: { go: Go }) {
  const { data } = usePoll<any>("/api/indices", 8000);
  const rows = (data?.rows ?? []).filter((r: any) => r.group === "Sector" && r.change_pct != null).sort((a: any, b: any) => b.change_pct - a.change_pct);
  const m = Math.max(0.25, ...rows.map((r: any) => Math.abs(r.change_pct)));
  return (
    <Card title="Sector performance" right={<button className="link" onClick={() => go("market", "Indian Markets")}>All</button>}>
      {!rows.length ? <NA>Sector indices are not in this session's DhanHQ feed (live sessions subscribe to them).</NA> : (
        <div className="sectors">{rows.map((r: any) => (
          <div key={r.name} title={`${r.label}: ${pctText(r.change_pct)} from this session's first tick`}>
            <span>{r.label.replace(/^NIFTY /, "")}</span>
            <div className="sb"><i className={r.change_pct >= 0 ? "pos" : "neg"} style={{ width: `${Math.abs(r.change_pct) / m * 50}%`, [r.change_pct >= 0 ? "left" : "right"]: "50%" } as any} /></div>
            <b className={r.change_pct >= 0 ? "pos" : "neg"}>{pctText(r.change_pct)}</b>
          </div>))}</div>
      )}
    </Card>
  );
}

/* ---------- compact option chain with OI heat ---------- */
function ChainMini({ focus, go, ch }: { focus: string; go: Go; ch: any }) {
  const rows = ch ? ch.rows.filter((x: any) => Math.abs(x.strike - ch.atm) <= 4 * (ch.strike_step ?? 50)) : [];
  const mx = Math.max(1, ...rows.flatMap((x: any) => [x.ce_oi ?? 0, x.pe_oi ?? 0]));
  const heat = (v: any, side: string) => ({ background: v ? `linear-gradient(to ${side === "ce" ? "left" : "right"}, var(--${side === "ce" ? "pos" : "neg"}-heat) ${v / mx * 100}%, transparent 0)` : undefined });
  return (
    <Card title={`Option chain · ${NAME[focus] ?? focus}`} className="c4" right={<>{ch && <Badge kind="muted">{ch.expiry}</Badge>} <button className="link" onClick={() => go("options", "Option Chain Pro")}>Full chain</button></>}>
      {!ch ? <NA>No option chain in this session.</NA> : (
        <table className="chainmini">
          <thead><tr><th>Call OI</th><th>Call LTP</th><th>Strike</th><th>Put LTP</th><th>Put OI</th></tr></thead>
          <tbody>{rows.map((x: any) => (
            <tr key={x.strike} className={x.strike === ch.atm ? "atm" : ""}>
              <td style={heat(x.ce_oi, "ce")}>{fmt(x.ce_oi, 0)}</td><td>{fmt(x.ce_ltp, 2)}</td>
              <td className="k">{fmt(x.strike, 0)}</td>
              <td>{fmt(x.pe_ltp, 2)}</td><td style={heat(x.pe_oi, "pe")}>{fmt(x.pe_oi, 0)}</td>
            </tr>))}</tbody>
        </table>
      )}
      {ch && <p className="small muted">PCR {fmt(ch.pcr_oi, 2)} · max pain {fmt(ch.max_pain, 0)} · {ch.provenance}</p>}
    </Card>
  );
}

function OiCard({ focus, ch }: { focus: string; ch: any }) {
  const rows = ch ? ch.rows.filter((x: any) => Math.abs(x.strike - ch.atm) <= 8 * (ch.strike_step ?? 50)) : [];
  return (
    <Card title="Call vs put open interest" className="c4">
      {!ch ? <NA>No option chain in this session.</NA> : <>
        <Columns height={190} pair={["Call OI", "Put OI"]} valueFmt={(v) => fmt(v / 1e5, 1) + "L"}
          items={rows.map((x: any) => ({ label: String(x.strike), a: x.ce_oi ?? 0, b: x.pe_oi ?? 0 }))} />
        <p className="small muted">{NAME[focus] ?? focus} {ch.expiry}, ATM {ch.atm}. OI in lakh contracts.</p>
      </>}
    </Card>
  );
}

function GreeksCard({ ch }: { ch: any }) {
  const a = ch ? ch.rows.find((x: any) => x.strike === ch.atm) ?? {} : {};
  return (
    <Card title="Greeks & IV (ATM)" className="c4">
      {!ch ? <NA>No option chain.</NA> : <div className="kv small">
        <div><span>Delta CE / PE</span><b>{fmt(a.ce_delta, 2)} / {fmt(a.pe_delta, 2)}</b></div>
        <div><span>Gamma</span><b>{fmt(a.ce_gamma, 4)}</b></div>
        <div><span>Theta CE / PE</span><b>{fmt(a.ce_theta, 1)} / {fmt(a.pe_theta, 1)}</b></div>
        <div><span>Vega</span><b>{fmt(a.ce_vega, 1)}</b></div>
        <div><span>ATM IV</span><b>{fmt(ch.atm_iv, 1)}%</b></div>
        <div><span>IV skew (2 strikes)</span><b>{fmt(ch.skew_2step, 2)}</b></div>
        <div><span>ATM straddle</span><b>{fmt(ch.atm_straddle, 1)}</b></div>
        <div><span>Expected move</span><b>±{fmt(ch.expected_move_straddle, 0)}</b></div>
        <div><span>IV rank</span><b className="muted">Not computed</b></div>
      </div>}
    </Card>
  );
}

function NewsCard({ go }: { go: Go }) {
  const { data } = usePoll<any>("/api/context/news", 30000);
  const items = (data?.items ?? []).slice(0, 7);
  const tk = (t: string) => (/bull/i.test(t) ? "ok" : /bear/i.test(t) ? "bad" : "muted");
  return (
    <Card title="News & sentiment" className="c3" right={<button className="link" onClick={() => go("market", "News Intelligence")}>All</button>}>
      {!items.length ? <NA>No headlines fetched yet (RSS feeds, context only).</NA> : (
        <ul className="news">{items.map((h: any, i: number) => (
          <li key={i}><span className="small muted">{h.published_ms ? istTime(h.published_ms).slice(0, 5) : ""}</span>
            <a href={h.link} target="_blank" rel="noreferrer">{h.title}</a>
            <Badge kind={tk(h.tone ?? "")}>{(h.tone ?? "").replace(/_/g, " ").toLowerCase() || "neutral"}</Badge></li>))}</ul>
      )}
      <p className="small muted">Tone is a fixed keyword list, not a model. Context only.</p>
    </Card>
  );
}

function PortfolioCard({ go }: { go: Go }) {
  const { data: p } = usePoll<any>("/api/portfolio", 5000);
  return (
    <Card title="Portfolio snapshot · paper" className="c3" right={<button className="link" onClick={() => go("risk", "Portfolio Dashboard")}>Detail</button>}>
      {!p ? <Empty>Loading…</Empty> : <>
        <div className="tiles">
          <div><span>Paper capital</span><b>{inr(p.capital)}</b></div>
          <div><span>Today realised</span><b className={(p.realised_today ?? 0) >= 0 ? "pos" : "neg"}>{inr(p.realised_today)}</b></div>
          <div><span>Open (unrealised)</span><b className={(p.unrealised ?? 0) >= 0 ? "pos" : "neg"}>{p.unrealised == null ? "—" : inr(p.unrealised)}</b></div>
        </div>
        <div className="kv small">
          <div><span>Cash available</span><b>{inr(p.cash_available)}</b></div>
          <div><span>Open exposure</span><b>{inr(p.open_exposure)}</b></div>
          <div><span>Margin</span><b className="muted">{p.margin_note ? "n/a (long premium only)" : "—"}</b></div>
        </div>
      </>}
    </Card>
  );
}

function RiskCard({ go }: { go: Go }) {
  const { data: p } = usePoll<any>("/api/portfolio", 5000);
  const bar = (v: any) => <div className="km"><i className={v > 0.8 ? "neg" : v > 0.5 ? "warn" : "pos"} style={{ width: `${Math.min(1, v ?? 0) * 100}%` }} /></div>;
  return (
    <Card title="Risk metrics" className="c3" right={<button className="link" onClick={() => go("risk", "Risk Limits")}>Limits</button>}>
      {!p ? <Empty>Loading…</Empty> : <div className="kv small">
        <div><span>Daily loss limit used</span><b>{p.daily_loss_used == null ? "—" : `${fmt(p.daily_loss_used * 100, 0)}%`}</b></div>{bar(p.daily_loss_used)}
        <div><span>Premium-at-risk cap used</span><b>{p.premium_at_risk_used == null ? "—" : `${fmt(p.premium_at_risk_used * 100, 0)}%`}</b></div>{bar(p.premium_at_risk_used)}
        <div><span>Open risk</span><b>{inr(p.open_risk)}</b></div>
        <div><span>Daily / per-trade limit</span><b>{inr(p.limits?.daily)} / {inr(p.limits?.R_trade)}</b></div>
        <div><span>VaR / CVaR</span><b className="muted">Not computed</b></div>
      </div>}
    </Card>
  );
}

function Candidates({ go }: { go: Go }) {
  const { data: sg } = usePoll<any>("/api/strategy", 5000);
  const all = ["NIFTY", "BANKNIFTY"].flatMap((u) => (sg?.candidates?.[u] ?? []).map((c: any) => ({ ...c, u })))
    .sort((a: any, b: any) => (b.score ?? -1) - (a.score ?? -1)).slice(0, 6);
  return (
    <Card title="AI strategy candidates" className="c3" right={<button className="link" onClick={() => go("strategy", "Strategy Comparison")}>View all</button>}>
      {!all.length ? <Empty>No candidates at the last decision.</Empty> : (
        <ul className="cands">{all.map((c: any) => (
          <li key={c.candidate_id}>
            <span className={`dot ${c.direction > 0 ? "pos" : "neg"}`} />
            <span className="nm">{c.strategy_id} {c.strategy_name} <span className="muted small">({c.u === "BANKNIFTY" ? "BANK NIFTY" : "NIFTY"})</span></span>
            <b>{c.score == null ? "—" : fmt(c.score, 0)}</b>
            <Badge kind={c.state === "SELECTED" ? "ok" : c.state === "REJECTED" ? "bad" : "info"}>{c.state.replace(/_/g, " ")}</Badge>
          </li>))}</ul>
      )}
      <p className="small muted">Score 0–100 from the strategy engine; rejected candidates list their failed gates in Strategy Center.</p>
    </Card>
  );
}

function Watchlist() {
  const { data: mk } = usePoll<any>("/api/market", 4000);
  const { data: ix } = usePoll<any>("/api/indices", 8000);
  const rows = [
    ...(mk?.quotes ?? []).map((q: any) => ({ s: q.instrument_id.startsWith("NSE_FUT_") ? q.instrument_id.replace("NSE_FUT_", "").replace(/_.*/, "") + " FUT" : (NAME[q.instrument_id.replace("NSE_IDX_", "")] ?? q.instrument_id.replace("NSE_IDX_", "")), ltp: q.ltp, chg: null })),
    ...(ix?.rows ?? []).filter((r: any) => r.status === "OK" && r.group === "Index").map((r: any) => ({ s: r.label, ltp: r.ltp, chg: r.change_pct })),
  ];
  return (
    <Card title="Watchlist">
      {!rows.length ? <Empty>No quotes yet.</Empty> : <Table dense cols={[
        { k: "s", label: "Symbol" }, { k: "ltp", label: "LTP", num: true, r: (r) => fmt(r.ltp, 1) },
        { k: "chg", label: "Chg", num: true, r: (r) => r.chg == null ? "" : <span className={r.chg >= 0 ? "pos" : "neg"}>{pctText(r.chg)}</span> },
      ]} rows={rows} />}
    </Card>
  );
}

export function ExecDashboard({ st, focus, go }: { st: any; focus: string; go: Go }) {
  const { data: rg } = usePoll<any>("/api/regime", 4000);
  const { data: op } = usePoll<any>(`/api/options/${focus}`, 5000);
  if (!st?.platform) return <Empty>Waiting for a session. Use “Session” in the header to replay a past day or go live.</Empty>;
  const ch = op?.chains?.[0];
  return (
    <div className="g12 dash">
      <Card title={`${NAME[focus] ?? focus} · price, indicators and ORACLE`} className="c6 anchor" right={<button className="link" onClick={() => go("charts", "Chart Workspace")}>Chart workspace</button>}>
        <PriceChart underlying={focus} forecasts={rg?.forecasts?.[focus]} />
      </Card>
      <SignalCard focus={focus} go={go} />
      <div className="c3 stack"><BreadthGauge go={go} /><Sectors go={go} /><Watchlist /></div>

      <IndexHeatmap focus={focus} n={12} />
      <ChainMini focus={focus} go={go} ch={ch} />
      <OiCard focus={focus} ch={ch} />
      <GreeksCard ch={ch} />

      <NewsCard go={go} />
      <PortfolioCard go={go} />
      <RiskCard go={go} />
      <Candidates go={go} />
    </div>
  );
}
