import React, { useEffect, useState } from "react";
import { GlossaryPage, Reg } from "./glossary";
import { fmt, inr, istTime, post, usePoll } from "./api";
import { Badge, Card, Codes, GapStatus, Unavailable } from "./ui";
import {
  AnalyticsWs, ExecutionWs, LearningWs, MarketWs, RegimeWs, RunPanel, SettingsView, PaperCapitalCard, StrategyWs, pickFeatured,
} from "./views";
import {
  AlertsView, ApiList, AuditPage, DailyActivity, Dashboard, DecisionTrace, DhanHQ, ExecutionAnalytics, ExecutionOverview, Go, IndianMarkets,
  IndicatorExplorer, IndicatorScoring, Intermarket, MarketBrain, MarketSnapshot, Marketplace, ModelsView, OptionsPage, PortfolioSummary,
  PositionSizing, ReleaseView, SafetyPanel, SecurityView, SentimentView, SystemHealth, TransitionMatrix, UNDERLYINGS,
} from "./pages";
import { IndicatorStudio } from "./studio";
import { ScalpingEngine } from "./scalping";
import { ChartPatterns } from "./patterns";
import { OracleValidation, OracleHorizons } from "./oracle_validation";
import { HeadsScoreboard } from "./oracle_session";
import { RegimeIntelligence } from "./regime_intel";
import { ExecDashboard, OptionScorecard, VerificationPanel, execRows } from "./dash";
import { CrossHeatmap, IndexHeatmap } from "./heatmap";
import { AiCommandCentre, ChainPro, BacktestWorkspace, DataQualityWorkspace, OptionsWorkspace, PaperTradingWorkspace } from "./workspaces";
import { GlobalRibbon, Ribbon, SimNotice } from "./ribbon";
import { SectionGauges } from "./gauge";
import { DealTables, HolidayCalendar, MarketStatusPanel, MarketStatusRibbon, ScheduleVersions, SessionEvents, SessionSegments, SmartMoneyPanel, SourceRegister } from "./session";
import { CorrelationPanel, EventRadar, GlobalFlow, GlobalStrip, GlobalTop, IndiaIndexRow, MarketHealth, SectorHeatmap } from "./world";
import { BreadthCard, MarketsBoard, OptionBoard } from "./board";
import { BacktestPage, EventRisk, LogsPage, MistakePage, RulesPage, SignalValidationPage, StrategyBuilder, TradeResearch } from "./research";
import { ChartList, GalleryCategory, ChartSpec, GallerySummary, INDICATORS, IndicatorCatalogue } from "./gallery";
import { DataFreshness, DataLibrary, LiveCard, LiveStrip } from "./datalib";
import { JournalHub, SavedTradeCharts } from "./jbook";
import { Decisions, LiveDesk, OrdersFills, Reconciliation } from "./trading";
import { ReplayBar, ReplayPage } from "./replay";
import { ReplayTradeAnalysis } from "./replay_analysis";
import { ChartWindowToggle } from "./charts";
import { AllCommentary, COMMENTARY_TOPIC, LiveCommentary, SECTION_TOPIC } from "./commentary";
import { AutomationMonitoring, AutomationWorkflows, CustomIndicatorBuilder, PortfolioOptimizer, ResearchGovernance, UserManagement } from "./admin";
import { ContextSources, EconomicCalendar, GiftNiftyUnavailable, GlobalMarkets, NewsPanel, UsYields } from "./context";

const VERSION = "0.2.0";
type Ctx = { st: any; focus: string; go: Go };
type Item = { name: string; view: (c: Ctx) => React.ReactNode; split?: boolean; rows?: (c: Ctx) => React.ReactNode[]; top?: () => React.ReactNode };
type Section = { id: string; n: string; icon: string; name: string; items: Item[] };

const NA = (title: string, needs: string, phase = "Phase 2", note?: string, status: GapStatus = "NOT BUILT") => () => (
  <div className="grid two"><Unavailable className="span2" title={title} needs={needs} phase={phase} note={note} status={status} /></div>
);
const stack = (...xs: React.ReactNode[]) => <div className="stack">{xs.map((x, i) => <React.Fragment key={i}>{x}</React.Fragment>)}</div>;

/** The 15 sections and their sub-items (QEA-UI-001 section 4). Each item renders an existing view or an UNAVAILABLE panel. */
const NAV: Section[] = [
  { id: "dashboard", n: "01", icon: "🏠", name: "Dashboard", items: [
    { name: "Executive Overview", view: (c) => <ExecDashboard {...c} />, rows: (c) => execRows(c), split: true, top: () => <GlobalTop /> },
    { name: "Replay Session", view: (c) => <ReplayPage go={c.go} />, split: false },
    { name: "Replay Trade Analysis", view: () => <div className="grid two"><ReplayTradeAnalysis /></div>, split: false },
    { name: "Bull / Bear Heatmap", view: (c) => <div className="g12"><IndexHeatmap focus={c.focus} /></div>, split: true },
    { name: "NIFTY vs BANK NIFTY heatmap", view: () => <div className="g12"><CrossHeatmap /></div>, split: false },
    { name: "Metric verification", view: () => <div className="g12"><VerificationPanel /></div>, split: false },
    { name: "Session Overview (classic)", view: (c) => <Dashboard {...c} /> },
    { name: "Live Commentary (all)", view: (c) => <AllCommentary focus={c.focus} /> },
    { name: "Glossary (codes explained)", view: () => <GlossaryPage /> },
    { name: "Market Snapshot", view: () => <MarketSnapshot /> },
    { name: "Regime Gauge", view: () => stack(<RegimeWs sub="Regime" />, <TransitionMatrix />) },
    { name: "AI Assistant", view: (c) => <div className="grid two"><div className="card"><CopilotBody {...c} /></div></div>, split: true },
    { name: "Best Opportunities", view: () => <StrategyWs sub="Decision" /> },
    { name: "Portfolio Summary", view: () => <PortfolioSummary /> },
    { name: "Daily Activity", view: (c) => <DailyActivity focus={c.focus} />, split: true },
  ] },
  { id: "market", n: "02", icon: "📊", name: "Market Intelligence", items: [
    { name: "Global Markets", view: () => stack(<GlobalFlow />, <GlobalStrip noIndices />, <EventRadar limit={8} />,
        <div className="grid two"><CorrelationPanel /><SmartMoneyPanel compact /></div>,
        <GlobalMarkets title="Global markets · detail" />, <div className="grid two"><UsYields /><GiftNiftyUnavailable /></div>) },
    { name: "Indian Markets", view: (c) => stack(<IndiaIndexRow />, <div className="grid two"><MarketHealth focus={c.focus} go={c.go} /><SectorHeatmap /></div>,
        <div className="grid two"><SmartMoneyPanel compact /><EventRadar limit={6} /></div>, <IndianMarkets focus={c.focus} />) },
    { name: "Market Session", view: () => stack(<div className="grid two"><MarketStatusPanel /><SessionSegments /></div>,
        <div className="grid two"><HolidayCalendar /><SessionEvents /></div>, <ScheduleVersions />) },
    { name: "Institutional Activity", view: () => stack(<div className="grid two"><SmartMoneyPanel /><SourceRegister /></div>, <DealTables />) },
    { name: "Stocks, ETFs & Commodities", view: () => <MarketsBoard /> },
    { name: "Market Breadth", view: () => <div className="grid two"><BreadthCard /></div> },
    { name: "Economic Calendar", view: () => <EconomicCalendar /> },
    { name: "News Intelligence", view: () => stack(<NewsPanel />, <div className="grid two"><Unavailable className="span2" status="NEEDS AI MODEL" title="Model-based sentiment scoring" needs="A validated NLP model. The tone colours above come from a fixed keyword list, not a model." phase="Phase 3" /></div>) },
    { name: "Sentiment Engine", view: () => <SentimentView /> },
    { name: "Intermarket Intelligence", view: () => <Intermarket /> },
  ] },
  { id: "ai", n: "03", icon: "🧠", name: "AI Analysis", items: [
    { name: "AI Command Centre", view: (c) => <AiCommandCentre focus={c.focus} go={c.go} /> },
    { name: "AI Market Brain", view: () => <MarketBrain /> },
    { name: "Regime Engine", view: () => stack(<RegimeWs sub="Regime" />, <RegimeWs sub="Regime history" />, <TransitionMatrix />) },
    { name: "Early Transition Intelligence (advisory)", view: () => <RegimeIntelligence /> },
    { name: "Forecast Center", view: () => <RegimeWs sub="ORACLE forecast" /> },
    { name: "ORACLE Validation (forecast vs actual)", view: (c) => <OracleValidation focus={c.focus} /> },
    { name: "Ensemble Models", view: () => <ModelsView ensemble /> },
    { name: "Explainable AI", view: () => <RegimeWs sub="Evidence & scores" /> },
    { name: "AI Decision Trace", view: () => <DecisionTrace /> },
  ] },
  { id: "options", n: "04", icon: "⚡", name: "Options Analytics", items: [
    { name: "Options Workspace", view: (c) => <OptionsWorkspace focus={c.focus} go={c.go} /> },
    { name: "Option Chain Pro", view: (c) => <ChainPro focus={c.focus} go={c.go} /> },
    { name: "Index Options (monthly)", view: () => <OptionBoard group="index" /> },
    { name: "Stock Options (monthly)", view: () => <OptionBoard group="stock" /> },
    ...["OI Analytics", "Volume Analytics", "Greeks Dashboard", "PCR Analytics", "Max Pain", "IV Analytics", "Liquidity Analytics"].map((s) => ({ name: s, view: (c: Ctx) => <OptionsPage key={s} sub={s} focus={c.focus} /> })),
  ] },
  { id: "strategy", n: "05", icon: "🎯", name: "Strategy Center", items: [
    { name: "Strategy Marketplace", view: () => <Marketplace /> },
    { name: "AI Strategy Selector", view: () => <StrategyWs sub="Decision" /> },
    { name: "Scalping Engine", view: (c) => <ScalpingEngine focus={c.focus} /> },
    { name: "Strategy Evaluation", view: () => <StrategyWs sub="Calculation" /> },
    { name: "Strategy Comparison", view: () => stack(<StrategyWs sub="Candidates" />, <StrategyWs sub="Contract selection" />) },
    { name: "Strategy Builder", view: (c) => <StrategyBuilder focus={c.focus} /> },
    { name: "Backtest Overview", view: (c) => <BacktestWorkspace go={c.go} /> },
    { name: "Backtesting", view: () => <BacktestPage /> },
    { name: "Strategy Research", view: () => <BacktestPage /> },
    { name: "Strategy Decision", view: () => <StrategyWs sub="Decision log" /> },
  ] },
  // 9 Dec 2026 (Manoj approved): 12 sub-tabs consolidated into five; DhanHQ lives in System › DhanHQ Administration.
  { id: "trading", n: "06", icon: "💹", name: "Trading", items: [
    { name: "Live Desk", view: (c) => <LiveDesk st={c.st} go={c.go} />, split: false },
    { name: "Orders & Fills", view: () => <OrdersFills />, split: false },
    { name: "Entry & Exit Decisions", view: () => <Decisions />, split: false },
    { name: "Trading Journal", view: () => <JournalHub />, split: false },
    { name: "Reconciliation", view: () => <Reconciliation />, split: false },
  ] },
  { id: "risk", n: "07", icon: "🛡", name: "Portfolio & Risk", items: [
    { name: "Paper Capital", top: () => <div className="grid two"><PaperCapitalCard /></div>, view: () => <></>, split: false },
    { name: "Portfolio Dashboard", view: () => stack(<PortfolioSummary />, <AnalyticsWs sub="P&L" />) },
    { name: "Risk Engine", view: (c) => <ExecutionWs sub="Decisions" dtype="RISK" st={c.st} /> },
    { name: "Position Sizing", view: (c) => <PositionSizing st={c.st} /> },
    { name: "Portfolio Optimizer", view: () => <PortfolioOptimizer /> },
    { name: "Risk Limits", top: () => <div className="grid two"><PaperCapitalCard /></div>, view: (c) => <ExecutionWs sub="Risk limits" st={c.st} /> },
    { name: "Supervisory Coordination", view: (c) => <ExecutionWs sub="Decisions" dtype="SUPERVISOR" st={c.st} /> },
    { name: "Safety Controls", view: (c) => <SafetyPanel st={c.st} /> },
  ] },
  { id: "signals", n: "08", icon: "📈", name: "Signals & Indicators", items: [
    { name: "Indicator Explorer", view: (c) => <IndicatorExplorer focus={c.focus} /> },
    { name: "Signal Fusion", view: () => <RegimeWs sub="Evidence & scores" /> },
    { name: "Indicator Scoring", view: () => <IndicatorScoring /> },
    { name: "Custom Indicator Builder", view: () => <CustomIndicatorBuilder /> },
    { name: "Signal Validation", view: () => <SignalValidationPage /> },
  ] },
  { id: "charts", n: "09", icon: "📉", name: "Advanced Charts", items: [
    { name: "Chart Gallery (by category)", view: (c) => <ChartGallery {...c} /> },
    { name: "Indicator Studio", view: (c) => <IndicatorStudio focus={c.focus} /> },
    { name: "Chart Workspace", view: () => <MarketWs sub="Price & indicators" /> },
    { name: "Smart Overlays", view: () => <MarketWs sub="Market structure" /> },
    { name: "Chart Pattern Analysis (rule-based)", view: (c) => <ChartPatterns focus={c.focus} /> },
    { name: "Forecast Charts", view: () => <RegimeWs sub="ORACLE forecast" /> },
    { name: "Trade Charts", view: (c) => <div className="stack"><SavedTradeCharts /><ExecutionWs sub="Positions" st={c.st} /></div> },
  ] },
  { id: "events", n: "10", icon: "📅", name: "Event Intelligence", items: [
    { name: "Corporate Events", view: NA("Corporate events", "A permitted corporate-actions source. NSE's website terms bar automated collection, so this needs NSE permission, a licensed vendor, or a file you download and import by hand.", "Phase 2", undefined, "NO PERMITTED SOURCE") },
    { name: "Economic Events", view: () => <EconomicCalendar upcomingOnly /> },
    { name: "Event Impact Engine", view: NA("Event impact engine", "Event history with measured index reactions.", "Phase 3", undefined, "NEEDS AI MODEL") },
    { name: "Event Risk Dashboard", view: () => <EventRisk /> },
  ] },
  { id: "alerts", n: "11", icon: "🔔", name: "Alerts & Automation", items: [
    { name: "Smart Alerts", view: () => <AlertsView /> },
    { name: "Rule Engine", view: () => <RulesPage /> },
    { name: "Automation Workflows", view: () => <AutomationWorkflows /> },
    { name: "Automation Monitoring", view: () => <AutomationMonitoring /> },
  ] },
  { id: "learning", n: "12", icon: "🤖", name: "AI Learning", items: [
    { name: "Trading Journal", view: () => <AuditPage /> },
    { name: "Performance Analytics", view: () => <AnalyticsWs sub="Attribution" /> },
    { name: "Mistake Analytics", view: () => <MistakePage /> },
    { name: "AI Trade Review", view: NA("AI trade review", "A review model trained on reconciled trades.", "Phase 3", undefined, "NEEDS AI MODEL") },
    { name: "Behaviour Analysis", view: () => <AnalyticsWs sub="NO TRADE analysis" /> },
    { name: "Recommendation Engine", view: NA("Recommendation engine", "Enough reconciled outcomes to propose parameter changes for human approval.", "Phase 3", undefined, "INSUFFICIENT HISTORY") },
    { name: "Self-Learning", view: () => <LearningWs sub="Learning" /> },
    { name: "Champion/Challenger", view: () => <ModelsView /> },
    { name: "Learning Audit", view: () => <LearningWs sub="Learning" /> },
  ] },
  { id: "research", n: "13", icon: "🔬", name: "Research Lab", items: [
    { name: "Quant Research", view: () => <SignalValidationPage /> },
    { name: "AI Research", view: () => <div className="grid">
      <Card title="ORACLE 1M–60M heads · live scorecard" className="span2"><HeadsScoreboard /></Card>
      <OracleHorizons u="NIFTY" /><OracleHorizons u="BANKNIFTY" /></div> },
    { name: "Strategy Research", view: () => <BacktestPage /> },
    { name: "Trade Research", view: () => <div className="grid two"><TradeResearch /></div> },
    { name: "Research Governance", view: () => <ResearchGovernance /> },
    { name: "Replay Session (any past day)", view: (c) => <ReplayPage go={c.go} />, split: false },
    { name: "Replay & Saved Data", view: () => <DataLibrary /> },
  ] },
  { id: "admin", n: "14", icon: "⚙", name: "Administration", items: [
    { name: "User Management", view: () => <UserManagement /> },
    { name: "Data Library", view: () => <DataLibrary /> },
    { name: "Broker Integration", view: (c) => <DhanHQ st={c.st} admin /> },
    { name: "DhanHQ Administration", view: (c) => stack(<LiveCard />, <DataFreshness />, <DhanHQ st={c.st} />) },
    { name: "Context Data Sources", view: () => <ContextSources /> },
    { name: "Market Session", view: () => stack(<ScheduleVersions />, <div className="grid two"><HolidayCalendar /><SourceRegister /></div>) },
    { name: "API Management", view: () => <ApiList /> },
    { name: "Paper Capital", top: () => <div className="grid two"><PaperCapitalCard /></div>, view: () => <></>, split: false },
    { name: "Application Configuration", top: () => <div className="grid two"><PaperCapitalCard /></div>, view: () => <SettingsView /> },
  ] },
  { id: "system", n: "15", icon: "🖥", name: "System Health & Governance", items: [
    { name: "Data Quality Workspace", view: (c) => <DataQualityWorkspace go={c.go} /> },
    { name: "Metric verification", view: () => <div className="g12"><VerificationPanel /></div>, split: false },
    { name: "Data Freshness", view: () => <DataFreshness /> },
    { name: "System Health", view: () => <SystemHealth /> },
    { name: "Data Governance", view: () => <MarketWs sub="Data quality" /> },
    { name: "Operational Logs", view: () => <LogsPage /> },
    { name: "Audit Trail", view: () => stack(<AuditPage />, <DecisionTrace />) },
    { name: "Security", view: () => <SecurityView /> },
    { name: "Release Management", view: () => <ReleaseView /> },
    { name: "Paper/Live Safety", view: (c) => <SafetyPanel st={c.st} /> },
  ] },
];

function safeGet(k: string) { try { return localStorage.getItem(k); } catch { return null; } }
function safeSet(k: string, v: string) { try { localStorage.setItem(k, v); } catch { /* ignore */ } }

export default function App() {
  const [sec, setSec] = useState(() => NAV.find((s) => s.id === safeGet("qe.sec3"))?.id ?? "dashboard");
  const [item, setItem] = useState(() => safeGet("qe.item3") ?? "Executive Overview");
  const [open, setOpen] = useState<string[]>(() => { try { const v = JSON.parse(safeGet("qe.open3") ?? "null"); return Array.isArray(v) ? v : ["dashboard"]; } catch { return ["dashboard"]; } });
  const [focus, setFocus] = useState(() => (UNDERLYINGS.includes(safeGet("qe.focus") ?? "") ? safeGet("qe.focus")! : "NIFTY"));
  const [copilot, setCopilot] = useState(() => safeGet("qe.copilot") !== "0" && window.innerWidth >= 1280);
  const [theme, setTheme] = useState(() => safeGet("qe.theme") ?? "dark");
  const [menu, setMenu] = useState(false);
  const [navHidden, setNavHidden] = useState(() => safeGet("qe.navhide") === "1");
  const [split, setSplit] = useState(() => safeGet("qe.split") !== "0");
  useEffect(() => safeSet("qe.navhide", navHidden ? "1" : "0"), [navHidden]);
  useEffect(() => safeSet("qe.split", split ? "1" : "0"), [split]);
  useEffect(() => { safeSet("qe.sec3", sec); safeSet("qe.item3", item); }, [sec, item]);
  useEffect(() => safeSet("qe.open3", JSON.stringify(open)), [open]);
  useEffect(() => safeSet("qe.focus", focus), [focus]);
  useEffect(() => safeSet("qe.copilot", copilot ? "1" : "0"), [copilot]);
  useEffect(() => { safeSet("qe.theme", theme); document.documentElement.dataset.theme = theme; }, [theme]);
  const { data: st } = usePoll<any>("/api/status", 1500);
  const go: Go = (s, i) => { setSec(s); setItem(i); setOpen((o) => (o.includes(s) ? o : [...o, s])); setMenu(false); };
  const drill = (d: string) => { const [s, ...rest] = d.split(":"); const i = rest.join(":"); if (NAV.some((x) => x.id === s && x.items.some((y) => y.name === i))) go(s, i); };
  const S = NAV.find((s) => s.id === sec)!;
  const I = S.items.find((i) => i.name === item) ?? S.items[0];
  return (
    <div className={`shell ${copilot ? "with-copilot" : ""} ${navHidden ? "nav-hidden" : ""}`}>
      <GlobalHeader st={st} focus={focus} setFocus={setFocus} go={go} copilot={copilot} setCopilot={setCopilot} theme={theme} setTheme={setTheme} onMenu={() => setMenu(!menu)} />
      <div className="safety" role="status">PAPER TRADING ONLY <span>|</span> LIVE EXECUTION LOCKED{st?.live_lock && st.live_lock !== "ENGAGED" && <b> · LOCK CHECK FAILED: PLATFORM HALTED</b>}</div>
      {st?.run?.mode === "simulate" && <SimNotice />}
      <GlobalRibbon focus={focus} setFocus={setFocus} onDrill={drill} />
      <LiveStrip />
      <ReplayBar go={go} />
      <div className="body">
        <nav className={`sidebar ${menu ? "open" : ""}`} aria-label="Sections">
          {NAV.map((s) => (
            <div key={s.id} className={`sec ${s.id === sec ? "cur" : ""}`}>
              <button className="sec-h" aria-expanded={open.includes(s.id)} onClick={() => setOpen((o) => (o.includes(s.id) ? o.filter((x) => x !== s.id) : [...o, s.id]))}>
                <span className="ic" aria-hidden>{s.icon}</span><span className="nm">{s.n} · {s.name}</span><span className="chev" aria-hidden>{open.includes(s.id) ? "▾" : "▸"}</span>
              </button>
              {open.includes(s.id) && <ul>{s.items.map((i) => (
                <li key={i.name}><button className={s.id === sec && i.name === I.name ? "on" : ""} aria-current={s.id === sec && i.name === I.name ? "page" : undefined} onClick={() => go(s.id, i.name)}>{i.name}</button></li>
              ))}</ul>}
            </div>
          ))}
        </nav>
        <main>
          <div className="crumb">
            <button className="ghost xs navtoggle" onClick={() => setNavHidden(!navHidden)} title={navHidden ? "Show the menu" : "Hide the menu"} aria-pressed={!navHidden}>{navHidden ? "☰ Menu" : "◂ Hide menu"}</button>
            <span className="muted">{S.n} · {S.name} ›</span> <h1>{I.name}</h1><span className="spacer" />
            <span className="seg" role="group" aria-label="Layout">
              <button className={split ? "on" : ""} onClick={() => setSplit(true)} title="NIFTY on the left, BANK NIFTY on the right">NIFTY | BANK NIFTY</button>
              {UNDERLYINGS.map((u) => <button key={u} className={!split && focus === u ? "on" : ""} onClick={() => { setFocus(u); setSplit(false); }}
                title={`${u === "BANKNIFTY" ? "BANK NIFTY" : "NIFTY 50"} only, full width`}>{u === "BANKNIFTY" ? "BANK NIFTY" : "NIFTY"} full screen</button>)}
            </span>
          </div>
          {(() => {
            const t = COMMENTARY_TOPIC[I.name] ?? SECTION_TOPIC[S.id];
            const perIndex = I.split ?? /\.focus\b/.test(I.view.toString());
            const top = I.top ? <div className="dash-wrap">{I.top()}</div> : null;
            if (!split) return <>
              {top}
              <Ribbon key={`t-${S.id}`} level={2} scope={`tab:${S.id}`} title={S.name} focus={focus} onDrill={drill} />
              <Ribbon key={`s-${I.name}`} level={3} scope={`sub:${I.name}`} title={I.name} focus={focus} onDrill={drill} />
              {S.id === "options" ? <OptionScorecard focus={focus} /> : S.id !== "dashboard" && <SectionGauges key={`g-${S.id}-${focus}`} scope={`tab:${S.id}`} focus={focus} />}
              {t ? <LiveCommentary key={`${t}/${focus}`} topic={t} focus={focus} /> : null}
              <div className="dash-wrap">{I.view({ st, focus, go })}</div>
            </>;
            return <>
              {top}
              {/* One grid for both panes: each block sits in the same row on both sides, so they stay top-aligned. */}
              <div className="split2">{UNDERLYINGS.map((u, ci) => {
                const cell = (row: number, el: React.ReactNode, cls = "") => <div key={row} className={`cell ${cls}`} style={{ gridColumn: ci + 1, gridRow: row }}>{el}</div>;
                return (
                  <section key={u} className={`pane ${u === "NIFTY" ? "left" : "right"}`} aria-label={u}>
                    {cell(1, <div className="pane-h"><b>{u === "BANKNIFTY" ? "BANK NIFTY" : "NIFTY 50"}</b><span className="grow" />
                      <button className="ghost xs" onClick={() => { setFocus(u); setSplit(false); }} title="Show only this index, full width">⤢ Full screen</button></div>)}
                    {cell(2, <Ribbon key={`t-${S.id}-${u}`} level={2} scope={`tab:${S.id}`} title={S.name} focus={u} onDrill={drill} />)}
                    {cell(3, <Ribbon key={`s-${I.name}-${u}`} level={3} scope={`sub:${I.name}`} title={I.name} focus={u} onDrill={drill} />)}
                    {t ? cell(4, <LiveCommentary key={`${t}/${u}`} topic={t} focus={u} single />) : null}
                    {S.id === "options" ? cell(5, <OptionScorecard focus={u} />) : S.id !== "dashboard" && cell(5, <SectionGauges key={`g-${S.id}-${u}`} scope={`tab:${S.id}`} focus={u} />)}
                    {perIndex && !I.rows && cell(6, <div className="dash-wrap">{I.view({ st, focus: u, go })}</div>)}
                    {perIndex && I.rows && I.rows({ st, focus: u, go }).map((el, ri) => cell(6 + ri, <div className="dash-wrap">{el}</div>))}
                  </section>);
              })}
              </div>
              {!perIndex && <div className="dash-wrap">{I.view({ st, focus, go })}</div>}
            </>;
          })()}
        </main>
        {copilot && <aside className="copilot" aria-label="QuantumEdge AI™">
          <div className="cp-h"><b>QuantumEdge AI™</b><span className="muted small"> · {focus}</span><span className="spacer" /><button className="ghost sm" onClick={() => setCopilot(false)} aria-label="Close QuantumEdge AI™">✕</button></div>
          <CopilotBody st={st} focus={focus} go={go} />
        </aside>}
      </div>
    </div>
  );
}

/* Data-rate counter: records reaching the engine per second, and when the last one arrived. */
function FeedCounter() {
  const { data: f, error } = usePoll<any>("/api/feed", 2000);
  if (error) return <Badge kind="bad" title={error}>Feed: app not answering</Badge>;
  if (!f || !f.state || f.state === "IDLE") return <Badge kind="muted" title="No session running">Feed —</Badge>;
  const age = f.last_data_age_s;
  const r = f.dhan_rest ?? {};
  const tip = [
    `Records into the engine: ${fmt(f.per_s_10s, 1)}/s (10 s), ${fmt(f.per_s_60s, 1)}/s (60 s), ${fmt(f.records, 0)} in all`,
    `By kind: ${Object.entries(f.by_kind ?? {}).map(([k, v]) => `${k} ${fmt(v, 0)}`).join(", ") || "none yet"}`,
    `Last data: ${f.last_data_ms ? istTime(f.last_data_ms) + " IST" : "none yet"}${age != null ? ` (${fmt(age, 0)} s ago)` : ""}`,
    f.recorder_kb_per_s != null ? `Recorder writing ${fmt(f.recorder_kb_per_s, 1)} KB/s` : "",
    `App DhanHQ REST calls: ${fmt(r.per_min, 0)}/min${r.errors_per_min ? `, ${r.errors_per_min} errors` : ""}${r.last_endpoint ? `, last ${r.last_endpoint} (${r.last_status})` : ""}`,
    f.catching_up ? `Catching up after a mid-session start: ${fmt(f.catchup_pct, 0)}% read, ${fmt((f.catchup_behind_s ?? 0) / 60, 0)} min behind. No trades until it is live.` : "",
  ].filter(Boolean).join("\n");
  if (f.catching_up)
    return <Badge kind="warn" title={tip}>Catching up {fmt(f.catchup_pct, 0)}% · {fmt((f.catchup_behind_s ?? 0) / 60, 0)} min behind</Badge>;
  const stale = f.mode === "live" && (age == null || age > 10);
  const bf = f.backfill ?? {};
  const noOpen = f.mode === "live" && !bf.from_ms;
  const rebuild = async () => {
    try { await post("/api/live/rebuild", {}); } catch (e: any) { alert(String(e.message || e)); }
  };
  return (
    <>
      <Badge kind={stale ? "warn" : "ok"} title={tip + (bf.dhan?.length ? "\nFrom 09:15: " + bf.dhan.join("; ") : "")}>
        Feed {fmt(f.per_s_10s, 0)}/s · last {f.last_data_ms ? istTime(f.last_data_ms) : "—"}{age != null && f.mode === "live" ? ` (${fmt(age, 0)} s)` : ""}
      </Badge>
      {noOpen && <button className="ghost sm" onClick={rebuild} title={"Today's data before the recording started is missing" + (bf.dhan?.length ? `: ${bf.dhan.join("; ")}` : "") + ". Rebuild fetches DhanHQ 1-minute candles from 09:15 and re-reads today's recordings (takes seconds; not while a paper position is open)."}>↻ Load from 09:15</button>}
    </>
  );
}

/* ---------------- global header (QEA-UI-001 6.2) ---------------- */
function GlobalHeader({ st, focus, setFocus, go, copilot, setCopilot, theme, setTheme, onMenu }: any) {
  const [open, setOpen] = useState(false);
  const { data: lg } = usePoll<any>("/api/learning", 8000);
  const { data: rg } = usePoll<any>("/api/regime", 6000);
  const run = st?.run ?? {};
  const health = st?.data_health ?? {};
  const allPass = UNDERLYINGS.every((u) => health[u]?.result === "PASS");
  const anyH = UNDERLYINGS.some((u) => health[u]);
  const nAlerts = (lg?.alerts ?? []).length;
  const nReg = Object.keys(rg?.regime ?? {}).length;
  return (
    <header className="top">
      <button className="ghost sm menu-btn" onClick={onMenu} aria-label="Menu">☰</button>
      <div className="brand">QuantumEdge AI™ <span className="ver">v{VERSION} · PAPER · LOCAL</span></div>
      <span className="spacer" />
      <div className="chips">
        <MarketStatusRibbon onOpen={() => go("market", "Market Session")} />
        <ChartWindowToggle />
        <Badge kind={run.mode === "live" ? liveBadge(run.state).kind : run.mode === "replay" ? "info" : run.mode === "simulate" ? "synthetic" : "muted"} title={run.label}>DhanHQ data: {run.mode === "live" ? liveBadge(run.state).text : run.mode === "replay" ? `${run.last_available ? "LAST MARKET DAY" : "REPLAY"}${run.replay_day ? ` ${new Date(`${run.replay_day}T12:00:00+05:30`).toLocaleDateString("en-IN", { timeZone: "Asia/Kolkata", day: "2-digit", month: "short" })}` : ""}` : run.mode === "simulate" ? "SIMULATED" : "NONE"}</Badge>
        <Badge kind={allPass ? "ok" : anyH ? "warn" : "muted"} title={UNDERLYINGS.map((u) => `${u} ${health[u]?.result ?? "—"}`).join(", ")}>Data {allPass ? "VALID" : anyH ? "DEGRADED" : "—"}</Badge>
        <FeedCounter />
        <Badge kind={nReg ? "ok" : "muted"} title="Regime classifier and ORACLE (uncalibrated)">AI {nReg ? "ACTIVE" : "WAITING"}</Badge>
        <Badge kind={st?.platform?.state === "NORMAL" ? "ok" : st?.platform?.state ? "bad" : "muted"}>Risk {st?.platform?.state ?? "—"}</Badge>
        <button className="ghost sm" onClick={() => go("alerts", "Smart Alerts")}>🔔 {nAlerts}</button>
        <span className="small muted">{st?.now_ms ? `${istTime(st.now_ms)} IST` : ""}</span>
        <button className="ghost sm" onClick={() => setOpen(!open)} title={run.label}>Session · {run.state ?? "…"}</button>
        <button className="ghost sm" onClick={() => setTheme(theme === "dark" ? "light" : "dark")} aria-label="Toggle theme">{theme === "dark" ? "☀" : "☾"}</button>
        <button className={copilot ? "sm" : "ghost sm"} onClick={() => setCopilot(!copilot)}>✦ QuantumEdge AI™</button>
      </div>
      {open && <RunPanel onClose={() => setOpen(false)} />}
    </header>
  );
}

/** The live badge says what is really happening: waiting before the recording exists is not "ended". */
function liveBadge(state?: string): { text: string; kind: "ok" | "warn" | "bad" | "muted" } {
  if (state === "RUNNING") return { text: "LIVE", kind: "ok" };
  if (state === "FAILED") return { text: "LIVE FAILED", kind: "bad" };
  if (state === "FINISHED" || state === "STOPPED") return { text: "LIVE ENDED", kind: "muted" };
  return { text: "WAITING FOR LIVE DATA", kind: "warn" };
}

/* ---------------- Chart gallery: every chart in the app, grouped by category ---------------- */
const ch = (name: string, kind: string, source: string): ChartSpec => ({ name, kind, source });
const DHAN = "DhanHQ", DER = "derived", PAPER = "paper ledger", ENG = "engine";
const CHART_CATEGORIES: GalleryCategory<Ctx>[] = [
  { group: "Market & price", cat: "Price & indicators", note: "5-minute candles with EMA 20/50, VWAP and Bollinger overlays and the ORACLE bands; volume, RSI, MACD and ADX panes; indicator evidence scores.", views: [
    { name: "Price chart with indicator panes (NIFTY and BANK NIFTY)", open: ["charts", "Chart Workspace"], render: () => <MarketWs sub="Price & indicators" />, charts: [
      ch("Candles with EMA 20/50, VWAP, Bollinger 20,2 and ORACLE P10/P50/P90", "Candlestick", DHAN), ch("Volume pane (futures)", "Histogram", DHAN),
      ch("RSI 14 pane", "Line", DER), ch("MACD 12/26/9 pane", "Line + histogram", DER), ch("ADX 14 with DI+/DI− pane", "Line", DER)] },
    { name: "Indicator scores", open: ["signals", "Indicator Scoring"], render: () => <IndicatorScoring />, charts: [ch("Indicator evidence scores (−10…+10)", "Bars", DER)] },
  ] },
  { group: "Market & price", cat: "Structure & levels", note: "Swings, support and resistance, opening range, VWAP and option walls against price.", views: [
    { name: "Structure and level ladder", open: ["charts", "Smart Overlays"], render: () => <MarketWs sub="Market structure" />, charts: [ch("Level ladder", "Ladder", DER)] },
  ] },
  { group: "Market & price", cat: "Intermarket", note: "NIFTY against BANK NIFTY, plus global context (display only).", views: [
    { name: "Intermarket", open: ["market", "Intermarket Intelligence"], render: () => <Intermarket />, charts: [ch("NIFTY vs BANK NIFTY, % from first bar", "Line", DHAN)] },
  ] },
  { group: "Options", cat: "Open interest & volume", note: "From the DhanHQ option chain.", views: [
    { name: "Open interest", open: ["options", "OI Analytics"], render: (c) => <OptionsPage sub="OI Analytics" focus={c.focus} />, charts: [ch("Open interest by strike (CE vs PE)", "Columns", DHAN)] },
    { name: "Volume", open: ["options", "Volume Analytics"], render: (c) => <OptionsPage sub="Volume Analytics" focus={c.focus} />, charts: [ch("Volume by strike (CE vs PE)", "Columns", DHAN), ch("Volume to OI ratio", "Line", DER)] },
  ] },
  { group: "Options", cat: "Greeks", note: "Black-76 Greeks per strike, with spot marked.", views: [
    { name: "Greeks by strike", open: ["options", "Greeks Dashboard"], render: (c) => <OptionsPage sub="Greeks Dashboard" focus={c.focus} />, charts: [
      ch("Delta by strike", "Line", DER), ch("Gamma by strike", "Line", DER), ch("Theta by strike", "Line", DER), ch("Vega by strike", "Line", DER)] },
  ] },
  { group: "Options", cat: "PCR & max pain", note: "Put–call ratios and the max pain curve.", views: [
    { name: "PCR", open: ["options", "PCR Analytics"], render: (c) => <OptionsPage sub="PCR Analytics" focus={c.focus} />, charts: [ch("PE ÷ CE open interest by strike", "Bars", DER)] },
    { name: "Max pain", open: ["options", "Max Pain"], render: (c) => <OptionsPage sub="Max Pain" focus={c.focus} />, charts: [ch("Max pain curve", "Line", DER)] },
  ] },
  { group: "Options", cat: "Volatility & liquidity", note: "Implied volatility across strikes, and the bid–ask spread the contract filter uses.", views: [
    { name: "IV smile", open: ["options", "IV Analytics"], render: (c) => <OptionsPage sub="IV Analytics" focus={c.focus} />, charts: [ch("IV smile (CE vs PE)", "Line", DER)] },
    { name: "Liquidity", open: ["options", "Liquidity Analytics"], render: (c) => <OptionsPage sub="Liquidity Analytics" focus={c.focus} />, charts: [ch("Bid–ask spread % by strike", "Line", DHAN)] },
  ] },
  { group: "AI & forecast", cat: "Regime", note: "Rule-based regime classifier (rule-1.0.0).", views: [
    { name: "Regime history", open: ["ai", "Regime Engine"], render: () => <RegimeWs sub="Regime history" />, charts: [ch("Regime score history", "Line", ENG)] },
    { name: "Evidence by family", open: ["ai", "Regime Engine"], render: () => <RegimeWs sub="Evidence & scores" />, charts: [ch("Family evidence (trend, momentum, participation, volatility, options)", "Bars", ENG)] },
    { name: "Transition matrix", open: ["ai", "Regime Engine"], render: () => <TransitionMatrix />, charts: [ch("Regime transition matrix", "Heat table", ENG)] },
    { name: "Early transition intelligence", open: ["ai", "Early Transition Intelligence (advisory)"], render: () => <RegimeIntelligence />, charts: [ch("Evidence by component (advisory)", "Bars", ENG)] },
  ] },
  { group: "AI & forecast", cat: "ORACLE forecast", note: "Random-walk baseline, UNCALIBRATED: never a gate input.", views: [
    { name: "ORACLE forecast bands", open: ["charts", "Forecast Charts"], render: () => <RegimeWs sub="ORACLE forecast" />, charts: [ch("ORACLE P10/P50/P90 fan by horizon", "Line", ENG)] },
  ] },
  { group: "Strategy & trading", cat: "Payoff & scoring", note: "Payoff at expiry and today for the selected candidate, its score terms and costs.", views: [
    { name: "Payoff and calculation", open: ["strategy", "Strategy Evaluation"], render: () => <StrategyWs sub="Calculation" />, charts: [
      ch("Payoff at expiry and today, with breakevens", "Line", DER), ch("Score terms", "Bars", ENG), ch("Cost breakdown", "Bars", DER)] },
  ] },
  { group: "Strategy & trading", cat: "Positions", note: "Paper positions only, valued at the executable bid.", views: [
    { name: "Positions and today's P&L", open: ["charts", "Trade Charts"], render: (c) => <ExecutionWs sub="Positions" st={c.st} />, charts: [
      ch("Today's P&L (realised + open)", "Line", PAPER), ch("Position value vs entry", "Line", PAPER), ch("Open P&L per position", "Area", PAPER), ch("Position payoff now", "Line", DER)] },
  ] },
  { group: "Strategy & trading", cat: "Trade charts", note: "Every saved paper trade, from its own 10-second prices.", views: [
    { name: "Ratchet, P&L and payoff per trade", open: ["charts", "Trade Charts"], render: () => <SavedTradeCharts />, charts: [
      ch("Ratchet entry and exit", "Line", PAPER), ch("P&L during the trade", "Area", PAPER), ch("Trade payoff", "Line", DER)] },
  ] },
  { group: "Performance", cat: "P&L", note: "Closed paper trades only.", views: [
    { name: "Equity curve and P&L per trade", open: ["learning", "Performance Analytics"], render: () => <AnalyticsWs sub="P&L" />, charts: [
      ch("Equity curve (cumulative net P&L)", "Line", PAPER), ch("Net P&L per trade", "Columns", PAPER)] },
  ] },
  { group: "Performance", cat: "Attribution & costs", note: "Where net P&L came from, and what costs took.", views: [
    { name: "P&L attribution", open: ["learning", "Performance Analytics"], render: () => <AnalyticsWs sub="Attribution" />, charts: [
      ch("Net P&L by strategy", "Bars", PAPER), ch("Net P&L by exit reason", "Bars", PAPER), ch("Net P&L by underlying", "Bars", PAPER), ch("Net P&L by engine", "Bars", PAPER)] },
    { name: "Gross to net costs", open: ["learning", "Performance Analytics"], render: () => <AnalyticsWs sub="Costs" />, charts: [
      ch("Gross → costs → net", "Bars", PAPER), ch("Costs by type", "Bars", PAPER)] },
  ] },
  { group: "Risk & operations", cat: "Risk", note: "Limits in use and how much of them today has consumed.", views: [
    { name: "Risk limits", open: ["risk", "Risk Limits"], render: (c) => <ExecutionWs sub="Risk limits" st={c.st} />, charts: [ch("Risk limit utilisation", "Bars", ENG)] },
    { name: "Portfolio risk", open: ["risk", "Portfolio Dashboard"], render: () => <PortfolioSummary />, charts: [ch("Daily loss utilisation", "Meter", ENG), ch("Premium-at-risk utilisation", "Meter", ENG)] },
  ] },
  { group: "Risk & operations", cat: "Decisions, alerts & data quality", note: "What the pipeline decided, what it raised, and the data checks behind it.", views: [
    { name: "Daily activity", open: ["dashboard", "Daily Activity"], render: () => <DailyActivity />, charts: [ch("Decision funnel", "Bars", ENG), ch("Authorisation decisions by type", "Bars", ENG)] },
    { name: "Alerts", open: ["alerts", "Smart Alerts"], render: () => <AlertsView />, charts: [ch("Alerts by severity", "Bars", ENG), ch("Alerts by code", "Bars", ENG)] },
    { name: "Data quality", open: ["system", "Data Governance"], render: () => <MarketWs sub="Data quality" />, charts: [ch("DQ check counters", "Bars", ENG)] },
  ] },
  { group: "Research studies", cat: "Indicator Studio", note: "Eight family charts with indicator pickers and seven dedicated studies. Research only.", views: [
    { name: "Indicator Studio", open: ["charts", "Indicator Studio"], render: (c) => <IndicatorStudio focus={c.focus} />, charts: [
      ch("Trend family (pick EMA, SMA, VWAP, ADX, Supertrend)", "Candlestick + lines", DER), ch("Momentum family (RSI, MACD, ROC)", "Line panes", DER),
      ch("Volatility family (Bollinger, ATR, bandwidth, choppiness, efficiency)", "Candlestick + lines", DER), ch("Participation family (volume, OBV, rel. volume, OI, basis)", "Line panes", DHAN),
      ch("Structure family (swings, zigzag, zones, opening range)", "Candlestick + levels", DER), ch("Options family (per-strike OI, volume, IV, Greeks, spread)", "Line", DHAN),
      ch("Forecast family (ORACLE P10/P50/P90)", "Candlestick + lines", ENG), ch("Context family (global instruments, % today)", "Line", "Yahoo, delayed"),
      ch("Bollinger Bands with bandwidth", "Candlestick + lines", DER), ch("Ichimoku cloud", "Candlestick + lines", DER), ch("MACD", "Line + histogram", DER),
      ch("Candlestick patterns", "Candlestick + markers", DER), ch("Fibonacci retracement and extension", "Candlestick + levels", DER),
      ch("Gann fan and Square of 9", "Candlestick + lines", DER), ch("Elliott wave candidate count", "Candlestick + lines", DER)] },
  ] },
  { group: "Global context", cat: "Global markets", note: "Display only: never used by the regime, strategy, risk or supervisor services.", views: [
    { name: "Global markets with intraday trend", open: ["market", "Global Markets"], render: () => <><GlobalMarkets /><UsYields /></>, charts: [ch("Intraday sparkline per instrument (23 instruments)", "Sparkline", "Yahoo, delayed")] },
  ] },
];

const SUMMARY = "Summary", INDS = "Indicators";
function ChartGallery(c: Ctx) {
  const [cat, setCat] = useState(() => safeGet("qe.chartcat2") ?? SUMMARY);
  useEffect(() => safeSet("qe.chartcat2", cat), [cat]);
  const cur = CHART_CATEGORIES.find((x) => x.cat === cat);
  const valid = (s: string, i: string) => NAV.some((n) => n.id === s && n.items.some((it) => it.name === i));
  const groups = [...new Set(CHART_CATEGORIES.map((x) => x.group))];
  const nCharts = CHART_CATEGORIES.reduce((a, x) => a + x.views.reduce((b, v) => b + v.charts.length, 0), 0);
  return (
    <div className="stack">
      <div className="card gallery-cats">
        <nav className="subtabs" aria-label="Overview">
          <button className={cat === SUMMARY ? "on" : ""} onClick={() => setCat(SUMMARY)}>Summary <span className="muted small">{nCharts} charts</span></button>
          <button className={cat === INDS ? "on" : ""} onClick={() => setCat(INDS)}>All indicators <span className="muted small">{INDICATORS.length}</span></button>
        </nav>
        {groups.map((g) => (
          <nav key={g} className="subtabs gallery-group" aria-label={g}>
            <span className="gallery-gname">{g}</span>
            {CHART_CATEGORIES.filter((x) => x.group === g).map((x) => <button key={x.cat} className={x.cat === cat ? "on" : ""} onClick={() => setCat(x.cat)}>{x.cat} <span className="muted small">{x.views.reduce((a, v) => a + v.charts.length, 0)}</span></button>)}
          </nav>
        ))}
        {cur && <p className="small muted">{cur.group} › {cur.cat}. {cur.note}</p>}
      </div>
      {cat === SUMMARY && <GallerySummary cats={CHART_CATEGORIES} onPick={setCat} />}
      {cat === INDS && <IndicatorCatalogue />}
      {cur?.views.map((v) => (
        <section key={v.name} className="gallery-item">
          <div className="gallery-h"><h3>{v.name}</h3>{valid(...v.open) && <button className="link" onClick={() => c.go(...v.open)}>Open in {v.open[1]}</button>}</div>
          <ChartList charts={v.charts} />
          {v.render(c)}
        </section>
      ))}
      {cat === SUMMARY && <p className="small muted">Not yet available: AI chart pattern recognition (no model), volume profile (no tick-level volume by price), and GIFT NIFTY (no permitted source).</p>}
    </div>
  );
}

/* ---------------- QuantumEdge AI™ panel (QEA-UI-001 section 8, formerly "AI Copilot") ---------------- */
function CopilotBody({ st, focus, go }: Ctx) {
  const { data: rg } = usePoll<any>("/api/regime", 4000);
  const { data: sg } = usePoll<any>("/api/strategy", 4000);
  const { data: ex } = usePoll<any>("/api/execution", 4000);
  const { data: an } = usePoll<any>("/api/analytics", 6000);
  const { data: pf } = usePoll<any>("/api/portfolio", 6000);
  const r = rg?.regime?.[focus];
  const fc = (rg?.forecasts?.[focus] ?? []).find((f: any) => f.horizon_min === 30);
  const cands: any[] = sg?.candidates?.[focus] ?? [];
  const best = pickFeatured(cands);
  const ranked = [...cands].filter((c) => c.score != null).sort((a, b) => b.score - a.score);
  const alt = ranked.find((c) => c.candidate_id !== best?.candidate_id);
  const sel = (sg?.selections ?? []).find((s: any) => s.underlying === focus);
  const corr = sel?.correlation_id;
  const decs = (ex?.decisions ?? []).filter((d: any) => d.correlation_id === corr);
  const of = (t: string, o?: string) => decs.find((d: any) => d.type === t && (!o || d.outcome === o));
  const sup = decs.filter((d: any) => d.type === "SUPERVISOR");
  const auth = sup.find((d: any) => d.outcome === "AUTHORISED_FOR_PAPER");
  const trade = (an?.trades ?? []).find((t: any) => t.correlation_id === corr);
  const e = best?.economics ?? {};
  const h = st?.data_health?.[focus];
  type Step = { n: string; s: "done" | "blocked" | "pending" | "na"; d: React.ReactNode };
  const steps: Step[] = [
    { n: "Analytical recommendation", s: !r ? "pending" : r.status === "CLASSIFIED" && (r.confidence ?? 0) >= 0.65 ? "done" : "blocked", d: r ? `${r.regime_ref} confidence ${fmt(r.confidence, 2)} (gate 0.65)` : "waiting for the first 5-minute bar" },
    { n: "Strategy selection", s: !sel ? "pending" : sel.decision === "SELECTED" ? "done" : "blocked", d: sel ? (sel.decision === "SELECTED" ? `${sel.best?.strategy_id ?? best?.strategy_id ?? ""} selected` : <>{sel.decision.replace(/_/g, " ")} <Codes codes={sel.no_trade_reasons?.slice(0, 3)} /></>) : "—" },
    { n: "Entry readiness", ...gate(of("ENTRY"), sel?.decision === "SELECTED" && !sup.some((d: any) => d.outcome !== "AUTHORISED_FOR_PAPER")) },
    { n: "Risk approval", ...gate(of("RISK"), !!of("ENTRY", "ENTRY_VALID")) },
    { n: "Supervisor permission", ...gate(auth ?? sup.find((d: any) => d.outcome !== "AUTHORISED_FOR_PAPER"), !!of("RISK")) },
    { n: "Paper execution", s: trade ? "done" : auth ? "pending" : "na", d: trade ? `paper trade ${trade.status}` : auth ? "order working" : "not reached" },
  ];
  return (
    <div className="cp">
      <section>
        <h4>Market context</h4>
        {!r ? <p className="muted small">No regime yet.</p> : <div className="kv small">
          <div><span>Regime</span><b><Reg r={r} /></b></div>
          <div><span>Directional bias</span><b>{dirOf(r)}</b></div>
          <div><span>Confidence</span><b>{fmt(r.confidence, 2)}</b> <Badge kind={r.confidence_band === "HIGH" ? "ok" : r.confidence_band === "MODERATE" ? "info" : "warn"}>{r.confidence_band}</Badge></div>
          <div><span>ORACLE 30 m</span><b>{fc ? `${fmt(fc.p10, 0)} · ${fmt(fc.p50, 0)} · ${fmt(fc.p90, 0)}` : "—"}</b></div>
        </div>}
        {r?.explanation?.[0] && <p className="small">{r.explanation[0]}</p>}
      </section>
      <section>
        <h4>Suggested strategy <Badge kind="muted">ANALYTICAL</Badge></h4>
        {!best ? <p className="muted small">No candidate reached contract selection.</p> : <div className="kv small">
          <div><span>Recommended</span><b>{best.strategy_id} {best.strategy_name}</b> <Badge kind={best.state === "SELECTED" ? "ok" : best.state === "REJECTED" ? "bad" : "info"}>{best.state}</Badge></div>
          <div><span>Alternative</span><b>{alt ? `${alt.strategy_id} ${alt.strategy_name} (${fmt(alt.score, 1)})` : "—"}</b></div>
          <div><span>Suitability · score</span><b>{fmt(best.sub_scores?.regime_suitability, 2)} · {fmt(best.score, 1)}/100</b></div>
          <div><span>Ranking</span><b>{ranked.slice(0, 3).map((c) => c.strategy_id).join(" › ") || "—"}</b></div>
          {best.reasons?.length > 0 && <div><span>Gates failed</span><Codes codes={best.reasons} /></div>}
        </div>}
      </section>
      {best && <section>
        <h4>Trade proposal <Badge kind="warn">NOT AUTHORISED</Badge></h4>
        <div className="kv small">
          <div><span>Contract</span><b>{(best.legs ?? []).map((l: any) => `${l.side} ${l.strike} ${l.kind}`).join(" / ")}</b></div>
          <div><span>Indicative entry</span><b>{fmt(e.entry_ref)}</b> <span className="muted">× {e.qty} qty</span></div>
          <div><span>Initial stop · target</span><b>{fmt(e.initial_stop_premium)} · {fmt(e.target_premium)}</b></div>
          <div><span>Exit plan</span><b>Ratchet R0–R7, invalidation {fmt(e.invalidation_level, 0)}</b></div>
          <div><span>Expected reward · risk</span><b><span className="pos">{inr(e.expected_net_reward)}</span> · <span className="neg">{inr(e.expected_net_loss)}</span></b></div>
          <div><span>Net R:R</span><b>{fmt(e.net_rr, 2)}</b></div>
        </div>
      </section>}
      <section>
        <h4>Risk</h4>
        <div className="kv small">
          <div><span>Capital requirement</span><b>{best ? inr((e.entry_ref ?? 0) * (e.qty ?? 0)) : "—"}</b></div>
          <div><span>Risk status</span><b>{st?.platform?.state ?? "—"}</b></div>
          <div><span>Open exposure</span><b>{inr(pf?.open_exposure)}</b></div>
          <div><span>Supervisor</span><b>{auth ? "AUTHORISED FOR PAPER" : sup.length ? sup[sup.length - 1].outcome : "no request"}</b></div>
          <div><span>Data quality</span><b>{h?.result ?? "—"}</b></div>
        </div>
      </section>
      <section>
        <h4>Permission ladder</h4>
        <ol className="ladder6">{steps.map((s, i) => (
          <li key={s.n} className={s.s}><span className="dot" aria-hidden>{s.s === "done" ? "✓" : s.s === "blocked" ? "✕" : s.s === "pending" ? "…" : "○"}</span>
            <div><b>{i + 1}. {s.n}</b> <span className="st">{s.s === "done" ? "PASSED" : s.s === "blocked" ? "STOPPED" : s.s === "pending" ? "PENDING" : "NOT REACHED"}</span><div className="small muted">{s.d}</div></div></li>
        ))}</ol>
        <p className="small muted">A recommendation is not an authorised trade. Only step 5 authorises a paper order, and live execution stays locked.</p>
      </section>
      <section className="cp-actions">
        <button className="ghost sm" onClick={() => go("ai", "AI Market Brain")}>Analyse further</button>
        <button className="ghost sm" onClick={() => go("strategy", "Strategy Comparison")}>Compare strategies</button>
        <button className="ghost sm" onClick={() => go("charts", "Chart Workspace")}>View charts</button>
        <button className="ghost sm" onClick={() => go("options", "Option Chain Pro")}>View option chain</button>
        <button className="ghost sm" onClick={() => go("risk", "Risk Limits")}>View risk</button>
        <button className="ghost sm" onClick={() => go("strategy", "Strategy Evaluation")}>View trade proposal</button>
        <button className="ghost sm" disabled title="Proposals are created by the three engines every 5 minutes. Manual proposals come in a later phase.">Create paper trade proposal</button>
      </section>
    </div>
  );
}

function gate(d: any, reached: boolean): { s: "done" | "blocked" | "pending" | "na"; d: React.ReactNode } {
  if (d) return { s: ["ENTRY_VALID", "APPROVED", "REDUCED", "AUTHORISED_FOR_PAPER"].includes(d.outcome) ? "done" : "blocked", d: <>{d.outcome} {d.reason_codes?.length ? <Codes codes={d.reason_codes.slice(0, 3)} /> : null}</> };
  return reached ? { s: "pending", d: "waiting" } : { s: "na", d: "not reached" };
}
const dirOf = (r: any) => (r?.dimensions?.direction ?? "—").replace(/_/g, " ");
