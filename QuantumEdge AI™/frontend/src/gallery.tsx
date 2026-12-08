/* Chart and indicator catalogue for Advanced Charts › Chart Gallery.
 * The catalogue is a static inventory of what the app draws and computes. It changes
 * nothing in the pipeline; counts are derived from these lists, not typed by hand. */
import React from "react";
import { Badge, Card, Table } from "./ui";

export type ChartSpec = { name: string; kind: string; source: string };
export type GalleryView<C> = { name: string; open: [string, string]; render: (c: C) => React.ReactNode; charts: ChartSpec[] };
export type GalleryCategory<C> = { group: string; cat: string; note: string; views: GalleryView<C>[] };

export type Indicator = { family: string; name: string; params: string; shown: string; use: "EVIDENCE" | "REGIME" | "GATE" | "DISPLAY" | "FORECAST" | "RESEARCH"; status: "IMPLEMENTED" | "UNAVAILABLE" | "UNCALIBRATED" | "CONTEXT ONLY" | "RESEARCH ONLY" };

/* Every indicator or derived measure the backend computes (qe/p04_features, p05_regime,
 * p06_oracle, p07_strategy) or the app shows from a context source. */
export const INDICATORS: Indicator[] = [
  // Trend
  { family: "Trend", name: "SMA 20", params: "close", shown: "Indicator Studio, Bollinger middle", use: "DISPLAY", status: "IMPLEMENTED" },
  { family: "Trend", name: "EMA 20 / EMA 50", params: "close, 5-minute", shown: "Price chart overlay", use: "EVIDENCE", status: "IMPLEMENTED" },
  { family: "Trend", name: "EMA alignment and EMA cross", params: "EMA 20 vs 50, price vs EMA", shown: "Indicator Explorer", use: "EVIDENCE", status: "IMPLEMENTED" },
  { family: "Trend", name: "VWAP (futures, mapped to index by basis)", params: "session", shown: "Price chart overlay, header ticker", use: "EVIDENCE", status: "IMPLEMENTED" },
  { family: "Trend", name: "VWAP position and VWAP crosses", params: "session", shown: "Indicator Explorer, Regime", use: "EVIDENCE", status: "IMPLEMENTED" },
  { family: "Trend", name: "Supertrend", params: "10, 3", shown: "Price chart note", use: "EVIDENCE", status: "IMPLEMENTED" },
  { family: "Trend", name: "ADX with DI+ / DI−", params: "14, Wilder", shown: "Price chart pane", use: "EVIDENCE", status: "IMPLEMENTED" },
  { family: "Trend", name: "ADX slope", params: "14", shown: "Regime calculation", use: "REGIME", status: "IMPLEMENTED" },
  // Momentum
  { family: "Momentum", name: "RSI", params: "14, Wilder", shown: "Price chart pane (70/30 lines)", use: "EVIDENCE", status: "IMPLEMENTED" },
  { family: "Momentum", name: "MACD, signal and histogram", params: "12 / 26 / 9", shown: "Price chart pane", use: "EVIDENCE", status: "IMPLEMENTED" },
  { family: "Momentum", name: "Rate of change (ROC)", params: "10", shown: "Indicator Explorer", use: "EVIDENCE", status: "IMPLEMENTED" },
  // Volatility
  { family: "Volatility", name: "ATR and ATR % percentile", params: "14, Wilder", shown: "Price chart note, Indicator Explorer", use: "EVIDENCE", status: "IMPLEMENTED" },
  { family: "Volatility", name: "Bollinger bands and bandwidth", params: "20, 2", shown: "Price chart overlay", use: "EVIDENCE", status: "IMPLEMENTED" },
  { family: "Volatility", name: "Bandwidth percentile and slope", params: "20, 2", shown: "Regime calculation", use: "REGIME", status: "IMPLEMENTED" },
  { family: "Volatility", name: "Choppiness index", params: "14", shown: "Regime calculation", use: "REGIME", status: "IMPLEMENTED" },
  { family: "Volatility", name: "Efficiency ratio", params: "10", shown: "Regime calculation", use: "REGIME", status: "IMPLEMENTED" },
  // Participation
  { family: "Participation", name: "Volume (futures)", params: "5-minute", shown: "Price chart pane", use: "DISPLAY", status: "IMPLEMENTED" },
  { family: "Participation", name: "OBV slope", params: "futures volume", shown: "Indicator Explorer", use: "EVIDENCE", status: "IMPLEMENTED" },
  { family: "Participation", name: "Relative volume", params: "vs session average", shown: "Indian Markets, Indicator Explorer", use: "EVIDENCE", status: "IMPLEMENTED" },
  { family: "Participation", name: "Futures OI build-up", params: "price × OI change", shown: "Indian Markets, Indicator Explorer", use: "EVIDENCE", status: "IMPLEMENTED" },
  { family: "Participation", name: "Futures basis", params: "futures − spot", shown: "Market Snapshot, Indian Markets", use: "DISPLAY", status: "IMPLEMENTED" },
  // Structure
  { family: "Structure", name: "Opening range high / low", params: "first three 5-minute bars", shown: "Market Snapshot, level ladder", use: "GATE", status: "IMPLEMENTED" },
  { family: "Structure", name: "Fractal swings", params: "2 left / 2 right, 0.5 ATR", shown: "Smart Overlays", use: "REGIME", status: "IMPLEMENTED" },
  { family: "Structure", name: "Support and resistance zones", params: "clustered swings, VWAP, OR", shown: "Level ladder", use: "GATE", status: "IMPLEMENTED" },
  { family: "Structure", name: "Trend sequence, break of structure, consolidation", params: "from swings", shown: "Smart Overlays", use: "REGIME", status: "IMPLEMENTED" },
  // Options
  { family: "Options", name: "PCR (open interest)", params: "chain", shown: "PCR Analytics, Indicator Explorer", use: "EVIDENCE", status: "IMPLEMENTED" },
  { family: "Options", name: "PCR (volume)", params: "chain", shown: "PCR Analytics", use: "DISPLAY", status: "IMPLEMENTED" },
  { family: "Options", name: "ATM IV and IV change", params: "Black-76", shown: "IV Analytics, Indicator Explorer", use: "EVIDENCE", status: "IMPLEMENTED" },
  { family: "Options", name: "Implied volatility per strike", params: "Black-76 solver", shown: "IV smile", use: "DISPLAY", status: "IMPLEMENTED" },
  { family: "Options", name: "Greeks: delta, gamma, theta, vega", params: "Black-76", shown: "Greeks Dashboard, contract selection", use: "GATE", status: "IMPLEMENTED" },
  { family: "Options", name: "Max pain", params: "chain", shown: "Max Pain, level ladder", use: "DISPLAY", status: "IMPLEMENTED" },
  { family: "Options", name: "Put–call skew (2 strikes OTM)", params: "chain", shown: "Sentiment Engine, IV Analytics", use: "DISPLAY", status: "IMPLEMENTED" },
  { family: "Options", name: "Straddle-implied move", params: "0.85 × ATM straddle", shown: "Sentiment Engine", use: "DISPLAY", status: "IMPLEMENTED" },
  { family: "Options", name: "Bid–ask spread % and depth at best", params: "per strike", shown: "Liquidity Analytics", use: "GATE", status: "IMPLEMENTED" },
  // Forecast
  { family: "Forecast", name: "ORACLE P10 / P50 / P90", params: "random-walk baseline, 1 to 60 min and close", shown: "Price chart, Forecast Charts", use: "FORECAST", status: "UNCALIBRATED" },
  // Research studies (Indicator Studio; never a decision input)
  { family: "Research studies", name: "Ichimoku: Tenkan, Kijun, Span A, Span B, Chikou", params: "9, 26, 52; spans 26 ahead", shown: "Indicator Studio", use: "RESEARCH", status: "RESEARCH ONLY" },
  { family: "Research studies", name: "Candlestick patterns (14 shape rules)", params: "prior trend = 5-close slope", shown: "Indicator Studio", use: "RESEARCH", status: "RESEARCH ONLY" },
  { family: "Research studies", name: "Fibonacci retracement and extension", params: "last swing leg; 23.6–78.6%, 127.2–200%", shown: "Indicator Studio", use: "RESEARCH", status: "RESEARCH ONLY" },
  { family: "Research studies", name: "Gann fan", params: "last swing pivot; 1x1 = median true range per bar", shown: "Indicator Studio", use: "RESEARCH", status: "RESEARCH ONLY" },
  { family: "Research studies", name: "Gann Square of 9", params: "45° steps around last close", shown: "Indicator Studio", use: "RESEARCH", status: "RESEARCH ONLY" },
  { family: "Research studies", name: "Elliott wave candidate count", params: "zigzag of swings; 3 impulse rules", shown: "Indicator Studio", use: "RESEARCH", status: "RESEARCH ONLY" },
  { family: "Research studies", name: "Zigzag", params: "alternating fractal swings", shown: "Indicator Studio", use: "RESEARCH", status: "RESEARCH ONLY" },
  // Context (never a decision input)
  { family: "Context", name: "Other Indian indices (VIX, FINNIFTY, MIDCPNIFTY, SENSEX, sectors)", params: "DhanHQ", shown: "Indian Markets, header ticker", use: "DISPLAY", status: "CONTEXT ONLY" },
  { family: "Context", name: "Global indices, FX, commodities", params: "Yahoo, delayed", shown: "Global Markets, Intermarket", use: "DISPLAY", status: "CONTEXT ONLY" },
  { family: "Context", name: "US 2-, 10- and 30-year yields", params: "FRED, daily", shown: "Global Markets, Intermarket", use: "DISPLAY", status: "CONTEXT ONLY" },
  { family: "Context", name: "GIFT NIFTY gap", params: "—", shown: "evidence family 'global'", use: "EVIDENCE", status: "UNAVAILABLE" },
  { family: "Context", name: "FII / DII flows and participant OI", params: "—", shown: "evidence family 'institutional'", use: "EVIDENCE", status: "UNAVAILABLE" },
];

const USE_TEXT: Record<Indicator["use"], string> = {
  EVIDENCE: "Scored evidence for the regime", REGIME: "Regime rules", GATE: "Strategy or contract gates",
  DISPLAY: "Display only", FORECAST: "Forecast (not a gate input)", RESEARCH: "Research study (subjective where marked)",
};
const statusKind = (s: Indicator["status"]) => (s === "IMPLEMENTED" ? "ok" : s === "UNAVAILABLE" ? "bad" : s === "UNCALIBRATED" || s === "RESEARCH ONLY" ? "warn" : "info");

const countBy = <T,>(xs: T[], k: (x: T) => string) => {
  const m = new Map<string, number>();
  xs.forEach((x) => m.set(k(x), (m.get(k(x)) ?? 0) + 1));
  return [...m.entries()];
};

export function GallerySummary<C>({ cats, onPick }: { cats: GalleryCategory<C>[]; onPick: (cat: string) => void }) {
  const charts = cats.flatMap((c) => c.views.flatMap((v) => v.charts.map((ch) => ({ ...ch, group: c.group, cat: c.cat }))));
  const kinds = countBy(charts, (c) => c.kind).sort((a, b) => b[1] - a[1]);
  const groups = [...new Set(cats.map((c) => c.group))];
  const fams = countBy(INDICATORS, (i) => i.family);
  return (
    <div className="grid two">
      <Card title="What the app draws and computes" className="span2">
        <div className="tiles">
          <div><span>Charts</span><b>{charts.length}</b><span>in {cats.length} categories, {groups.length} groups</span></div>
          <div><span>Indicators and measures</span><b>{INDICATORS.length}</b><span>in {fams.length} families</span></div>
          <div><span>Implemented</span><b>{INDICATORS.filter((i) => i.status === "IMPLEMENTED").length}</b><span>{INDICATORS.filter((i) => i.status === "RESEARCH ONLY").length} research only, {INDICATORS.filter((i) => i.status === "UNAVAILABLE").length} unavailable, {INDICATORS.filter((i) => i.status === "CONTEXT ONLY").length} context only, {INDICATORS.filter((i) => i.status === "UNCALIBRATED").length} uncalibrated</span></div>
        </div>
      </Card>
      <Card title="Charts by group and category">
        <Table dense cols={[
          { k: "group", label: "Group" },
          { k: "cat", label: "Category", r: (r) => <button className="link" onClick={() => onPick(r.cat)}>{r.cat}</button> },
          { k: "n", label: "Charts", num: true },
        ]} rows={cats.map((c) => ({ group: c.group, cat: c.cat, n: c.views.reduce((a, v) => a + v.charts.length, 0) }))} />
      </Card>
      <div className="stack">
        <Card title="Indicators by family">
          <Table dense cols={[{ k: "f", label: "Family" }, { k: "n", label: "Indicators", num: true }]} rows={fams.map(([f, n]) => ({ f, n }))} />
        </Card>
        <Card title="Charts by type">
          <Table dense cols={[{ k: "k", label: "Chart type" }, { k: "n", label: "Count", num: true }]} rows={kinds.map(([k, n]) => ({ k, n }))} />
        </Card>
      </div>
      <p className="small muted span2">Counts come from the catalogue in the code, so they match what the gallery shows. A chart that appears in two places (for example Today's P&L) is counted once.</p>
    </div>
  );
}

export function ChartList({ charts }: { charts: ChartSpec[] }) {
  return <p className="small muted">Charts here: {charts.map((c, i) => <span key={i}>{i ? " · " : ""}<b>{c.name}</b> ({c.kind.toLowerCase()}, {c.source})</span>)}</p>;
}

export function IndicatorCatalogue() {
  const fams = [...new Set(INDICATORS.map((i) => i.family))];
  return (
    <div className="stack">
      {fams.map((f) => {
        const rows = INDICATORS.filter((i) => i.family === f);
        return (
          <Card key={f} title={`${f} · ${rows.length}`} right={f === "Context" ? <Badge kind="warn">NEVER A DECISION INPUT</Badge> : undefined}>
            <Table dense cols={[
              { k: "name", label: "Indicator" },
              { k: "params", label: "Parameters" },
              { k: "use", label: "Used for", r: (r) => USE_TEXT[r.use as Indicator["use"]] },
              { k: "shown", label: "Where you see it" },
              { k: "status", label: "Status", r: (r) => <Badge kind={statusKind(r.status)}>{r.status}</Badge> },
            ]} rows={rows} />
          </Card>
        );
      })}
    </div>
  );
}
