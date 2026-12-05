/* 01 Dashboard › Executive Overview, laid out after the Master UI Specification v2.0 mockup:
   chart as the visual anchor, AI signal, breadth gauge, sectors, compact chain, OI, Greeks, news,
   portfolio, risk, strategy candidates and watchlist. Values come from the existing APIs; where a
   source is missing the panel says so (no fabricated numbers). */
import { fmt, inr, istTime, usePoll } from "./api";
import { Columns } from "./charts";
import { Badge, Card, Codes, Empty, Table, reasonText } from "./ui";
import { KpiTile, Kpi } from "./ribbon";
import PriceChart from "./PriceChart";
import { Go } from "./pages";
import { IndexHeatmap, cellStyle } from "./heatmap";

const NAME: Record<string, string> = { NIFTY: "NIFTY 50", BANKNIFTY: "BANK NIFTY" };
const pctText = (v: any, d = 2) => (v == null ? "—" : `${v >= 0 ? "+" : ""}${fmt(v, d)}%`);

function NA({ children }: { children: React.ReactNode }) {
  return <div className="na-box"><Badge kind="muted">UNAVAILABLE</Badge> <span className="small muted">{children}</span></div>;
}

/** Time stamp and source for option data; "last available" when the session itself has no chain. */
export function ChainStamp({ ch }: { ch: any }) {
  if (!ch) return null;
  return ch.last_available
    ? <p className="stamp"><Badge kind="warn">LAST AVAILABLE</Badge> {ch.as_of} · {ch.source} · expiry {ch.expiry}</p>
    : <p className="stamp"><Badge kind={ch.provenance === "REAL" ? "ok" : "synthetic"}>{ch.provenance}</Badge> as of {istTime(ch.captured_ms)} IST · DhanHQ option chain · expiry {ch.expiry}</p>;
}
export function NoChain({ op }: { op: any }) {
  const st = op?.last_status;
  return <NA>No option chain in this session and none saved from earlier sessions{st?.fetching ? "; fetching the latest chain from DhanHQ now…" : st?.error ? `; DhanHQ fetch: ${st.error}` : "."}</NA>;
}

/* ---------- KPI panel: tiles from the backend KPI contract (same definitions as the ribbons) ---------- */
export function KpiPanel({ scope, focus, title, className, go, extra }: { scope: string; focus: string; title: string; className?: string; go?: Go; extra?: React.ReactNode }) {
  const { data, error } = usePoll<any>(`/api/ribbon?scope=${encodeURIComponent(scope)}&underlying=${focus}`, 4000);
  const items: Kpi[] = data?.items ?? [];
  const drill = (d: string) => { const [a, ...b] = d.split(":"); go?.(a, b.join(":")); };
  return (
    <Card title={title} className={`${className ?? "c12"} kpanel`}>
      {error ? <Empty>{error}</Empty> : !items.length ? <Empty>Loading…</Empty> :
        <div className="kpanel-grid">{items.map((k) => <KpiTile key={k.key} k={k} onDrill={drill} />)}{extra}</div>}
    </Card>
  );
}

/* ---------- AI Market Command Center: the first thing seen ---------- */
function CommandCenter({ focus, go }: { focus: string; go: Go }) {
  const { data: sg } = usePoll<any>("/api/strategy", 4000);
  const sel = (sg?.selections ?? []).find((s: any) => s.underlying === focus);
  const cands: any[] = sg?.candidates?.[focus] ?? [];
  const best = cands.find((c) => c.candidate_id === sel?.best) ?? [...cands].filter((c) => c.score != null).sort((a, b) => b.score - a.score)[0];
  const extra = <>
    <div className="kpi info-tile"><span className="kl">Suggested strategy</span><span className="kv"><b className="txt">{sel?.decision === "SELECTED" && best ? best.strategy_name : best ? `${best.strategy_name} (not selected)` : "None yet"}</b></span>
      <span className="ks">{sel?.decision === "SELECTED" ? "selected · paper only" : sel?.no_trade_reasons?.length ? reasonText(sel.no_trade_reasons[0]) : "waiting for the 5-minute decision"}</span></div>
    <div className="kpi na info-tile"><span className="kl">Probability of success</span><span className="kv"><b>N/A</b></span><span className="ks">NOT COMPUTED · no calibrated win-probability model yet</span></div>
  </>;
  return <KpiPanel scope="panel:command" focus={focus} title={`AI Market Command Center · ${NAME[focus] ?? focus}`} className="c12 command" go={go} extra={extra} />;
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
function ChainMini({ focus, go, ch, op }: { focus: string; go: Go; ch: any; op?: any }) {
  const rows = ch ? ch.rows.filter((x: any) => Math.abs(x.strike - ch.atm) <= 4 * (ch.strike_step ?? 50)) : [];
  const mx = Math.max(1, ...rows.flatMap((x: any) => [x.ce_oi ?? 0, x.pe_oi ?? 0]));
  const heat = (v: any, side: string) => ({ background: v ? `linear-gradient(to ${side === "ce" ? "left" : "right"}, var(--${side === "ce" ? "pos" : "neg"}-heat) ${v / mx * 100}%, transparent 0)` : undefined });
  return (
    <Card title={`Option chain · ${NAME[focus] ?? focus}`} className="c4" right={<>{ch && <Badge kind="muted">{ch.expiry}</Badge>} <button className="link" onClick={() => go("options", "Option Chain Pro")}>Full chain</button></>}>
      <ChainStamp ch={ch} />
      {!ch ? <NoChain op={op} /> : (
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

function OiCard({ focus, ch, op }: { focus: string; ch: any; op?: any }) {
  const rows = ch ? ch.rows.filter((x: any) => Math.abs(x.strike - ch.atm) <= 8 * (ch.strike_step ?? 50)) : [];
  return (
    <Card title="Call vs put open interest" className="c4">
      <ChainStamp ch={ch} />
      {!ch ? <NoChain op={op} /> : <>
        <Columns height={190} pair={["Call OI", "Put OI"]} valueFmt={(v) => fmt(v / 1e5, 1) + "L"}
          items={rows.map((x: any) => ({ label: String(x.strike), a: x.ce_oi ?? 0, b: x.pe_oi ?? 0 }))} />
        <p className="small muted">{NAME[focus] ?? focus} {ch.expiry}, ATM {ch.atm}. OI in lakh contracts.</p>
      </>}
    </Card>
  );
}

function GreeksCard({ ch, op }: { ch: any; op?: any }) {
  const a = ch ? ch.rows.find((x: any) => x.strike === ch.atm) ?? {} : {};
  return (
    <Card title="Greeks & IV (ATM)" className="c4">
      <ChainStamp ch={ch} />
      {!ch ? <NoChain op={op} /> : <div className="kv small">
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

function PortfolioCard({ go }: { go: Go }) {
  const { data: p } = usePoll<any>("/api/portfolio", 5000);
  return (
    <Card title="Portfolio snapshot · paper" right={<button className="link" onClick={() => go("risk", "Portfolio Dashboard")}>Detail</button>}>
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

/** Colour band of a 0–100 strategy score: green > 80, blue 70–80, yellow 50–70, red < 50. */
export const rankCls = (v: number | null | undefined) => v == null ? "" : v > 80 ? "rank-g" : v >= 70 ? "rank-b" : v >= 50 ? "rank-y" : "rank-r";

/** Why a candidate was not taken: its failed gates in plain words (codes stay visible for audit). */
export function whyNot(c: any): string[] {
  const codes = [...new Set<string>([...(c.reasons ?? []), ...Object.values(c.gates ?? {}).filter((g: any) => !g.pass && g.code).map((g: any) => g.code),
    ...Object.values(c.gates ?? {}).flatMap((g: any) => (!g.pass && Array.isArray(g.failed)) ? g.failed : [])])];
  return codes;
}

function Candidates({ go, focus }: { go: Go; focus: string }) {
  const { data: sg } = usePoll<any>("/api/strategy", 5000);
  const sel = (sg?.selections ?? []).find((s: any) => s.underlying === focus);
  const all = [...(sg?.candidates?.[focus] ?? [])].sort((a: any, b: any) => (b.score ?? -1) - (a.score ?? -1)).slice(0, 8);
  return (
    <Card title={`Strategy ranking · ${NAME[focus] ?? focus}`} className="c4" right={<button className="link" onClick={() => go("strategy", "Strategy Comparison")}>View all</button>}>
      {sel && <p className="stamp">Decision at {istTime(sel.ts_ms)} IST · {String(sel.decision).replace(/_/g, " ")}</p>}
      {!all.length ? <Empty>No candidates at the last decision{sel?.no_trade_reasons?.length ? `: ${sel.no_trade_reasons.map(reasonText).join("; ")}` : "."}</Empty> : (
        <ul className="cands">{all.map((c: any) => {
          const why = whyNot(c);
          return (
            <li key={c.candidate_id}>
              <span className={`dot ${c.direction > 0 ? "pos" : "neg"}`} />
              <span className="nm">{c.strategy_id} {c.strategy_name}</span>
              <b className={`rank ${rankCls(c.score)}`} title="Strategy score 0–100: green above 80, blue 70–80, yellow 50–70, red below 50">{c.score == null ? "—" : fmt(c.score, 0)}</b>
              <Badge kind={c.state === "SELECTED" ? "ok" : /REJECTED/.test(c.state) ? "bad" : "info"}>{c.state.replace(/_/g, " ")}</Badge>
              {(/REJECTED/.test(c.state) || (c.state !== "SELECTED" && why.length)) ? <span className="why" title={why.map((x) => `${reasonText(x)} (${x})`).join("\n")}>Why: {why.length ? why.slice(0, 3).map((x) => `${reasonText(x)} (${x})`).join("; ") + (why.length > 3 ? `; +${why.length - 3} more (hover)` : "") : c.state === "RISK_REJECTED" ? "Risk check refused the trade" : "No failed gate recorded"}</span> : null}
            </li>);
        })}</ul>
      )}
      <p className="small muted">Score 0–100 from the strategy engine (not a probability). Rejected candidates show the gate that stopped them.</p>
    </Card>
  );
}

/* ---------- AI news summary (keyword tone, not a model) ---------- */
function NewsSummary({ go }: { go: Go }) {
  const { data } = usePoll<any>("/api/context/news", 30000);
  const items: any[] = data?.items ?? [];
  const recent = items.slice(0, 40);
  const bull = recent.filter((h) => (h.tone_score ?? 0) > 0), bear = recent.filter((h) => (h.tone_score ?? 0) < 0);
  const net = recent.length ? (bull.length - bear.length) / recent.length : null;
  const word = net == null ? "no headlines" : net > 0.15 ? "leaning bullish" : net < -0.15 ? "leaning bearish" : "mixed / neutral";
  return (
    <Card title="News summary" className="c4" right={<button className="link" onClick={() => go("market", "News Intelligence")}>All news</button>}>
      {!recent.length ? <NA>No headlines fetched yet (RSS feeds, context only).</NA> : <>
        <p className="heat-sum" style={cellStyle(net == null ? null : Math.max(-1, Math.min(1, net * 2)), "dir")}>
          Headlines are {word}: {bull.length} with bullish words, {bear.length} bearish, {recent.length - bull.length - bear.length} neutral of the latest {recent.length}.</p>
        <p className="stamp">Latest {items[0]?.published_ms ? `${istTime(items[0].published_ms)} IST` : ""} · source: RSS feeds (links only)</p>
        <ul className="news">{[...bull.slice(0, 2), ...bear.slice(0, 2)].map((h: any, i: number) => (
          <li key={i}><span className="small muted">{h.published_ms ? istTime(h.published_ms).slice(0, 5) : ""}</span>
            <a href={h.link} target="_blank" rel="noreferrer">{h.title}</a>
            <Badge kind={(h.tone_score ?? 0) > 0 ? "ok" : "bad"}>{(h.tone ?? "").toLowerCase()}</Badge></li>))}</ul>
      </>}
      <p className="small muted">A keyword summary (fixed word list), not an AI model. Context only, never a decision input.</p>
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

function OptionRow({ focus, go }: { focus: string; go: Go }) {
  const { data: op } = usePoll<any>(`/api/options/${focus}`, 5000);
  const ch = op?.chains?.[0];
  return <div className="g12 dash v2">
    <KpiPanel scope="panel:options" focus={focus} title={`Options intelligence center · ${NAME[focus] ?? focus}`} go={go} />
    <ChainMini focus={focus} go={go} ch={ch} op={op} />
    <OiCard focus={focus} ch={ch} op={op} />
    <GreeksCard ch={ch} op={op} />
  </div>;
}

function ChartRow({ focus, go }: { focus: string; go: Go }) {
  const { data: rg } = usePoll<any>("/api/regime", 4000);
  return <div className="g12 dash v2">
    <Card title={`${NAME[focus] ?? focus} · price, indicators and ORACLE`} className="c6 anchor" right={<button className="link" onClick={() => go("charts", "Chart Workspace")}>Chart workspace</button>}>
      <PriceChart underlying={focus} forecasts={rg?.forecasts?.[focus]} />
    </Card>
    <SignalCard focus={focus} go={go} />
    <div className="c3 stack"><BreadthGauge go={go} /><Sectors go={go} /></div>
  </div>;
}

/** The Executive Overview as rows (V2 layers). In the NIFTY | BANK NIFTY layout each row is placed in the same grid
 *  row on both sides, so the two columns stay aligned block by block. */
export function execRows({ st, focus, go }: { st: any; focus: string; go: Go }): React.ReactNode[] {
  if (!st?.platform) return [<Empty key="w">Waiting for a session. Use “Session” in the header to replay a past day or go live.</Empty>];
  const g = (k: string, ...xs: React.ReactNode[]) => <div key={k} className="g12 dash v2">{xs}</div>;
  return [
    g("cmd", <CommandCenter key="c" focus={focus} go={go} />),                                   // executive layer
    <ChartRow key="chart" focus={focus} go={go} />,                                               // decision layer
    g("intel", <KpiPanel key="k" scope="panel:intel" focus={focus} title="Market intelligence" go={go} />),
    g("heat", <IndexHeatmap key="h" focus={focus} n={12} />),                                     // analytics layer
    <OptionRow key="opt" focus={focus} go={go} />,
    g("risk", <KpiPanel key="r" scope="panel:risk" focus={focus} title="Risk center (paper)" go={go} className="c12 riskc" />),
    g("exec", <Candidates key="c" go={go} focus={focus} />, <NewsSummary key="n" go={go} />,      // execution layer
      <div key="p" className="c4 stack"><PortfolioCard go={go} /><Watchlist /></div>),
  ];
}

export function ExecDashboard(c: { st: any; focus: string; go: Go }) {
  return <div className="stack">{execRows(c)}</div>;
}
