import React, { useState } from "react";
import { istTime, usePoll } from "./api";
import { Badge, reasonText } from "./ui";

/** Which commentary topic each analysis page shows (page name → topic). Pages not listed show none. */
export const COMMENTARY_TOPIC: Record<string, string> = {
  "Executive Overview": "market", "Market Snapshot": "market", "Indian Markets": "market", "Chart Workspace": "market", "Smart Overlays": "market",
  "Regime Gauge": "regime", "Regime Engine": "regime", "AI Market Brain": "regime", "AI Assistant": "regime",
  "Forecast Center": "forecast", "Forecast Charts": "forecast", "Ensemble Models": "forecast",
  "Explainable AI": "evidence", "Signal Fusion": "evidence", "Indicator Scoring": "evidence", "AI Decision Trace": "evidence",
  "Indicator Explorer": "evidence", "Indicator Studio": "evidence",
  "Option Chain Pro": "options", "Index Options (monthly)": "options", "OI Analytics": "options", "Volume Analytics": "options",
  "Greeks Dashboard": "options", "PCR Analytics": "options", "Max Pain": "options", "IV Analytics": "options", "Liquidity Analytics": "options",
  "Best Opportunities": "strategy", "AI Strategy Selector": "strategy", "Strategy Evaluation": "strategy", "Strategy Comparison": "strategy",
  "Strategy Decision": "strategy", "Strategy Marketplace": "strategy",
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
  "Live Commentary (all)": "summary",
};

/** Every other page shows the commentary of its section, so no tab is without one. */
export const SECTION_TOPIC: Record<string, string> = {
  dashboard: "market", market: "market", ai: "regime", options: "options", strategy: "strategy", trading: "execution",
  risk: "risk", signals: "evidence", charts: "market", events: "context", alerts: "system", learning: "learning",
  research: "learning", admin: "system", system: "system",
};
export const ALL_TOPICS = ["market", "regime", "evidence", "forecast", "scalping", "patterns", "options", "strategy", "execution",
  "risk", "breadth", "intermarket", "context", "performance", "learning", "system"];

const TONE: Record<string, [string, string]> = { pos: ["ok", "▲"], neg: ["bad", "▼"], warn: ["warn", "!"], neutral: ["muted", "•"] };
const TITLE: Record<string, string> = {
  market: "Market", regime: "Regime", forecast: "Forecast", evidence: "Evidence", strategy: "Strategy", options: "Options",
  execution: "Paper trading", risk: "Risk", performance: "Performance", breadth: "Breadth", intermarket: "Intermarket", learning: "Learning",
  scalping: "Scalping", patterns: "Chart patterns", context: "News & events", system: "System & data", summary: "Summary of all areas",
};

/** Real-time commentary: what the numbers on this page mean right now, refreshed every 5 seconds. */
export function LiveCommentary({ topic, focus, ms = 5000, fixedOpen }: { topic: string; focus: string; ms?: number; fixedOpen?: boolean }) {
  const { data, error } = usePoll<any>(`/api/commentary/${topic}?underlying=${focus}`, ms);
  const [open0, setOpen] = useState(() => { try { return localStorage.getItem("qe.commentary") !== "0"; } catch { return true; } });
  const open = fixedOpen || open0;
  const toggle = () => { setOpen((o) => { try { localStorage.setItem("qe.commentary", o ? "0" : "1"); } catch { /* */ } return !o; }); };
  const live = data?.mode === "live";
  return (
    <section className="card commentary" aria-live="polite">
      <header>
        <h3>Live commentary · {TITLE[topic] ?? topic} · {focus}</h3>
        <span className="muted small">
          {data ? <>data as of {istTime(data.as_of_ms)} IST{live ? <> · <Badge kind="ok">LIVE</Badge></> : data.mode ? <> · <Badge kind="muted">{({ simulate: "SIMULATED", replay: "REPLAY" } as any)[data.mode] ?? String(data.mode).toUpperCase()}</Badge></> : null}</> : error ? "unavailable" : "loading…"}
          {!fixedOpen && <>{" "}<button className="ghost sm" onClick={toggle} aria-expanded={open}>{open ? "Hide" : "Show"}</button></>}
        </span>
      </header>
      {open && <div className="card-body">
        {error && !data && <p className="muted small">Commentary is unavailable: {error}</p>}
        {data && <ul className="cm-lines">{data.lines.map((l: any, i: number) => {
          const [kind, mark] = TONE[l.tone] ?? TONE.neutral;
          return (
            <li key={i}>
              <Badge kind={kind}>{mark} {l.label}</Badge>
              <span className="cm-text">{l.text}{l.codes?.length ? <> {l.codes.map((c: string) => reasonText(c)).join("; ")}.</> : null}</span>
              {l.ts_ms ? <span className="muted small cm-ts" title="time of the data this line describes">{istTime(l.ts_ms)}</span> : null}
            </li>
          );
        })}</ul>}
        {data && <p className="muted small cm-note">{data.note}</p>}
      </div>}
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
        <li key={i} onClick={onPick && l.sid ? () => onPick(l) : undefined} style={onPick && l.sid ? { cursor: "pointer" } : undefined}>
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
  return (
    <div className="grid two">
      {ALL_TOPICS.map((t) => <div key={`${t}/${focus}`}><LiveCommentary topic={t} focus={focus} ms={10000} fixedOpen /></div>)}
    </div>
  );
}
