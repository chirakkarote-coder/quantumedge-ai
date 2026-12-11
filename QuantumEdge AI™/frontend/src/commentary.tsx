import React, { useEffect, useState } from "react";
import { glossText } from "./glossary";
import { istTime, usePoll } from "./api";
import { Badge, reasonText } from "./ui";

/** Which commentary topic each analysis page shows (page name → topic). Pages not listed show none. */
export const COMMENTARY_TOPIC: Record<string, string> = {
  "Executive Overview": "market", "Market Snapshot": "market", "Indian Markets": "market", "Chart Workspace": "market", "Smart Overlays": "market",
  "Regime Gauge": "regime", "Regime Engine": "regime", "AI Market Brain": "regime", "AI Assistant": "regime",
  "Forecast Center": "forecast", "ORACLE Validation (forecast vs actual)": "forecast", "Forecast Charts": "forecast", "Ensemble Models": "forecast",
  "Explainable AI": "evidence", "Signal Fusion": "evidence", "Indicator Scoring": "evidence", "AI Decision Trace": "evidence",
  "Indicator Explorer": "evidence", "Indicator Studio": "evidence",
  "Option Chain Pro": "options", "Index Options (monthly)": "options", "OI Analytics": "options", "Volume Analytics": "options",
  "Greeks Dashboard": "options", "PCR Analytics": "pcr", "Max Pain": "options", "IV Analytics": "options", "Liquidity Analytics": "options",
  "Best Opportunities": "strategy", "AI Strategy Selector": "strategy", "Strategy Evaluation": "strategy", "Strategy Comparison": "strategy",
  "Strategy Decision": "strategy", "Strategy Marketplace": "strategy",
  "Live Desk": "execution", "Orders & Fills": "execution", "Entry & Exit Decisions": "execution", "Reconciliation": "performance",
  "Execution Overview": "execution", "Order Management": "execution", "AI Entry": "execution", "AI Exit": "execution",
  "Open Positions": "execution", "Closed Positions": "execution", "Paper Execution History": "execution", "Trade Charts": "execution",
  "Portfolio Summary": "risk", "Risk Engine": "risk", "Position Sizing": "risk", "Risk Limits": "risk", "Supervisory Coordination": "risk",
  "Portfolio Dashboard": "performance", "Performance Analytics": "performance", "Execution Analytics": "performance",
  "Mistake Analytics": "performance", "Behaviour Analysis": "performance", "Trade Reconciliation": "performance", "Daily Activity": "performance",
  "Market Breadth": "breadth", "Stocks, ETFs & Commodities": "breadth",
  "Intermarket Intelligence": "intermarket", "Global Markets": "intermarket",
  "Self-Learning": "learning", "Champion/Challenger": "learning", "Learning Audit": "learning",
  "Scalping Engine": "", "Chart Pattern Analysis (rule-based)": "",   // these pages carry their own commentary card
  "News Intelligence": "context", "Economic Events": "context", "Economic Calendar": "context", "Event Impact Engine": "context",
  "Live Commentary (all)": "summary", "Replay Session": "summary", "Replay Trade Analysis": "strategy", "Trading Journal": "strategy", "Replay Session (any past day)": "summary",
};

/** Every other page shows the commentary of its section, so no tab is without one. */
export const SECTION_TOPIC: Record<string, string> = {
  dashboard: "market", market: "market", ai: "regime", options: "options", strategy: "strategy", trading: "execution",
  risk: "risk", signals: "evidence", charts: "market", events: "context", alerts: "system", learning: "learning",
  research: "learning", admin: "system", system: "system",
};
export const ALL_TOPICS = ["market", "regime", "evidence", "forecast", "scalping", "patterns", "options", "pcr", "strategy", "execution",
  "risk", "breadth", "intermarket", "context", "performance", "learning", "system"];

const TONE: Record<string, [string, string]> = { pos: ["ok", "▲"], neg: ["bad", "▼"], warn: ["warn", "!"], neutral: ["muted", "•"] };
const TITLE: Record<string, string> = {
  market: "Market", regime: "Regime", forecast: "Forecast", evidence: "Evidence", strategy: "Strategy", options: "Options",
  execution: "Paper trading", risk: "Risk", performance: "Performance", breadth: "Breadth", intermarket: "Intermarket", learning: "Learning",
  scalping: "Scalping", patterns: "Chart patterns", context: "News & events", system: "System & data", pcr: "PCR", summary: "Summary of all areas",
};

/** Which index the commentary cards show: the focus index, NIFTY, BANK NIFTY, or both side by side. */
type Which = "FOCUS" | "NIFTY" | "BANKNIFTY" | "BOTH";
let whichNow: Which = (() => { try { return (localStorage.getItem("qe.cmWhich") as Which) || "BOTH"; } catch { return "BOTH"; } })();
const whichSubs = new Set<(w: Which) => void>();
export function useWhich(): [Which, (w: Which) => void] {
  const [w, setW] = useState<Which>(whichNow);
  useEffect(() => { whichSubs.add(setW); return () => { whichSubs.delete(setW); }; }, []);
  return [w, (x: Which) => { whichNow = x; try { localStorage.setItem("qe.cmWhich", x); } catch { /* */ } whichSubs.forEach((f) => f(x)); }];
}
export function WhichPicker() {
  const [w, setW] = useWhich();
  return (
    <span className="seg" role="group" aria-label="Commentary index">
      {([["FOCUS", "Focus"], ["NIFTY", "NIFTY"], ["BANKNIFTY", "BANK NIFTY"], ["BOTH", "Both"]] as [Which, string][]).map(([k, l]) =>
        <button key={k} className={w === k ? "on" : ""} aria-pressed={w === k} onClick={() => setW(k)}>{l}</button>)}
    </span>
  );
}

function Lines({ topic, u, ms, label }: { topic: string; u: string; ms: number; label?: boolean }) {
  const { data, error } = usePoll<any>(`/api/commentary/${topic}?underlying=${u}`, ms);
  const live = data?.mode === "live";
  return (
    <div>
      {label && <h4 className="cm-u">{u === "BANKNIFTY" ? "BANK NIFTY" : u}</h4>}
      <p className="muted small" style={{ margin: "0 0 6px" }}>
        {data ? <>data as of {!live && data.mode === "replay" && data.as_of_ms ? `${new Date(data.as_of_ms).toLocaleDateString("en-IN", { timeZone: "Asia/Kolkata", day: "2-digit", month: "short", year: "numeric" })} ` : ""}{istTime(data.as_of_ms)} IST{error ? <span title={error}> · showing the last reading (the app was slow to answer; retrying)</span> : null}{live ? <> · <Badge kind="ok">LIVE</Badge></> : data.mode ? <> · <Badge kind="muted">{({ simulate: "SIMULATED", replay: "PAST DAY (DhanHQ)" } as any)[data.mode] ?? String(data.mode).toUpperCase()}</Badge></> : null}</> : error ? `unavailable: ${error}` : "loading…"}
      </p>
      {data && <ul className="cm-lines">{data.lines.map((l: any, i: number) => {
        const [kind, mark] = TONE[l.tone] ?? TONE.neutral;
        return (
          <li key={i} className={`cm-${l.tone ?? "neutral"}`}>
            <Badge kind={kind}>{mark} {l.label}</Badge>
            <span className="cm-text">{glossText(l.text)}{l.codes?.length ? <> {l.codes.map((c: string) => reasonText(c)).join("; ")}.</> : null}</span>
            {l.ts_ms ? <span className="muted small cm-ts" title="time of the data this line describes">{istTime(l.ts_ms)}</span> : null}
          </li>
        );
      })}</ul>}
    </div>
  );
}

/** Real-time commentary: what the numbers on this page mean right now, refreshed every 5 seconds. */
export function LiveCommentary({ topic, focus, ms = 5000, fixedOpen, single }: { topic: string; focus: string; ms?: number; fixedOpen?: boolean; single?: boolean }) {
  const [open0, setOpen] = useState(() => { try { return localStorage.getItem("qe.commentary") !== "0"; } catch { return true; } });
  const [w] = useWhich();
  const open = fixedOpen || open0;
  const toggle = () => { setOpen((o) => { try { localStorage.setItem("qe.commentary", o ? "0" : "1"); } catch { /* */ } return !o; }); };
  const us = single || w === "FOCUS" ? [focus] : w === "BOTH" ? ["NIFTY", "BANKNIFTY"] : [w];
  return (
    <section className="card commentary" aria-live="polite">
      <header>
        <h3>Live commentary · {TITLE[topic] ?? topic}{us.length === 1 ? ` · ${us[0] === "BANKNIFTY" ? "BANK NIFTY" : us[0]}` : ""}</h3>
        <span className="muted small">
          {!single && <WhichPicker />}
          {!fixedOpen && <>{" "}<button className="ghost sm" onClick={toggle} aria-expanded={open}>{open ? "Hide" : "Show"}</button></>}
        </span>
      </header>
      {open && <div className={`card-body ${us.length > 1 ? "cm-both" : ""}`}>
        {us.map((u) => <Lines key={`${topic}/${u}`} topic={topic} u={u} ms={ms} label={us.length > 1} />)}
      </div>}
      {open && <p className="muted small cm-note" style={{ padding: "0 12px 8px" }}>Interpretation of the current numbers, refreshed every few seconds. Not a signal or an instruction. Hover a code such as REG20 for its meaning.</p>}
    </section>
  );
}

/** The same tone-badged lines, for pages that build their own commentary (scalping, chart patterns). */
export function CommentaryLines({ lines, onPick }: { lines: any[]; onPick?: (l: any) => void }) {
  if (!lines?.length) return <p className="muted small">No commentary yet.</p>;
  return (
    <ul className="cm-lines">{lines.map((l: any, i: number) => {
      const [kind, mark] = TONE[l.tone] ?? TONE.neutral;
      return (
        <li key={i} className={`cm-${l.tone ?? "neutral"}`} onClick={onPick && l.sid ? () => onPick(l) : undefined} style={onPick && l.sid ? { cursor: "pointer" } : undefined}>
          <Badge kind={kind}>{mark} {l.label}</Badge>
          <span className="cm-text">{l.text}</span>
          {l.ts_ms ? <span className="muted small cm-ts">{istTime(l.ts_ms)}</span> : null}
        </li>
      );
    })}</ul>
  );
}

/** One page with every area's live commentary, under a live summary of them all. */
export function AllCommentary({ focus }: { focus: string }) {
  const [u, setU] = useState(focus);
  return (
    <div className="stack">
      <LiveCommentary topic="summary" focus={focus} ms={10000} fixedOpen />
      <div className="chart-bar"><span className="small">Areas below for</span>
        <span className="seg">{["NIFTY", "BANKNIFTY"].map((x) => <button key={x} className={u === x ? "on" : ""} onClick={() => setU(x)}>{x === "BANKNIFTY" ? "BANK NIFTY" : x}</button>)}</span>
        <span className="muted small">(the summary above follows the Focus / NIFTY / BANK NIFTY / Both switch)</span></div>
      <div className="grid two">
        {ALL_TOPICS.map((t) => <div key={`${t}/${u}`}><LiveCommentary topic={t} focus={u} ms={10000} fixedOpen single /></div>)}
      </div>
    </div>
  );
}
