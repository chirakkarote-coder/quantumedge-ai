import React from "react";

export function Badge({ kind, children, title }: { kind?: string; children: React.ReactNode; title?: string }) {
  return <span className={`badge ${kind ?? ""}`} title={title}>{children}</span>;
}

const PROV: Record<string, string> = {
  REAL: "ok", DERIVED: "info", PROXY: "warn", ESTIMATED: "warn", SYNTHETIC: "synthetic", STATIC: "muted", UNAVAILABLE: "bad",
};
export function Prov({ p, stale }: { p?: string; stale?: boolean }) {
  if (!p) return null;
  return <Badge kind={stale ? "muted" : PROV[p] ?? "muted"} title={stale ? "STALE" : p}>{stale ? `${p} · STALE` : p}</Badge>;
}

/** Every card can pop out to a full-page view (⤢) and back (Esc or ✕). */
export function Card({ title, right, children, className, noPop }: { title: React.ReactNode; right?: React.ReactNode; children: React.ReactNode; className?: string; noPop?: boolean }) {
  const [full, setFull] = React.useState(false);
  React.useEffect(() => {
    if (!full) return;
    const k = (e: KeyboardEvent) => { if (e.key === "Escape") setFull(false); };
    window.addEventListener("keydown", k);
    document.body.classList.add("has-popout");
    return () => { window.removeEventListener("keydown", k); document.body.classList.remove("has-popout"); };
  }, [full]);
  return (
    <>
      {full && <div className="popout-bg" onClick={() => setFull(false)} />}
      <section className={`card ${className ?? ""} ${full ? "popped" : ""}`}>
        <header><h3>{title}</h3>{right}{!noPop && <button className="ghost xs popbtn" onClick={() => setFull(!full)} title={full ? "Back to the page (Esc)" : "Pop out to full page"} aria-label={full ? "Close full page" : "Pop out to full page"}>{full ? "✕" : "⤢"}</button>}</header>
        <div className="card-body">{children}</div>
      </section>
    </>
  );
}

export function Empty({ children }: { children: React.ReactNode }) {
  return <p className="empty">{children}</p>;
}

export function Table({ cols, rows, dense }: { cols: { k: string; label: string; r?: (row: any) => React.ReactNode; num?: boolean }[]; rows: any[]; dense?: boolean }) {
  if (!rows?.length) return <Empty>No rows yet.</Empty>;
  return (
    <div className="table-wrap">
      <table className={dense ? "dense" : ""}>
        <thead><tr>{cols.map((c) => <th key={c.k} className={c.num ? "num" : ""}>{c.label}</th>)}</tr></thead>
        <tbody>
          {rows.map((row, i) => (
            <tr key={i}>{cols.map((c) => <td key={c.k} className={c.num ? "num" : ""}>{c.r ? c.r(row) : row[c.k] ?? "—"}</td>)}</tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function Meter({ value, max = 1, kind }: { value: number | null | undefined; max?: number; kind?: string }) {
  const v = value == null ? 0 : Math.max(0, Math.min(1, value / max));
  return <span className="meter"><span className={`fill ${kind ?? ""}`} style={{ width: `${v * 100}%` }} /></span>;
}

/** Plain-language meaning of the platform's reason codes (the code stays visible for audit). */
export const REASONS: Record<string, string> = {
  REG_CONFIDENCE: "Regime confidence is below the 0.65 gate",
  FC_INVALID: "The forecast is not valid",
  STR_REGIME_INELIGIBLE: "This strategy is not allowed in the current regime",
  STR_CHOPPY_NO_TRADE: "Market is choppy (REG20): no new trades",
  STR_NO_CANDIDATE: "No strategy qualified",
  STR_NO_PULLBACK: "Waiting for a pullback before entry",
  STR_NULL_SUBSCORE: "A score input is missing",
  STR_SCORE_BELOW_THRESHOLD: "Strategy score is below the threshold",
  OPP_EXHAUSTED: "The move looks used up: little room left to the target",
  OPP_MOVE_TRAVELLED: "Price has already travelled most of the expected move",
  ENT_SESSION_WINDOW: "Outside the entry window (09:20 to 15:00 IST)",
  ENT_SESSION: "Outside the trading session",
  ENT_ANTI_CHASE: "Price ran away from the signal: not chasing it",
  ENT_DAILY_LIMIT: "Daily entry limit reached",
  ENT_ECONOMICS: "Trade economics fail (reward, risk or costs)",
  ENT_EVENT_BLACKOUT: "Inside a scheduled-event blackout",
  ENT_EXPIRY_DAY_CUTOFF: "Past the expiry-day entry cut-off",
  ENT_REGIME_CHANGED: "Regime changed since the signal",
  ENT_REGIME_CONFIDENCE: "Regime confidence dropped since the signal",
  ENT_SIGNAL_STALE: "The signal is too old",
  ENT_SPREAD: "Bid-ask spread is too wide to enter",
  ENT_UNDERLYING_MOVED: "The index moved too far since the signal",
  ECO_RR: "Reward-to-risk is too low",
  ECO_COST_SHARE: "Costs would take more than 25% of the expected reward",
  STR_PREMIUM_ABOVE_CAP: "One lot costs more than the 2% premium-at-risk cap (a spread fits it)",
  ECO_HOLD_TOO_SHORT: "Expected holding time is too short to cover costs",
  CON_ACTIVITY: "The option is not trading actively enough",
  CON_DELTA: "No strike with a suitable delta",
  CON_DEPTH: "Not enough order-book depth",
  CON_EXPIRY_DAY_OTM: "Out-of-the-money option on expiry day",
  CON_NO_EXPIRY: "No usable expiry loaded",
  CON_NO_QUOTE: "No quote for the option",
  CON_NO_UNDERLYING: "No index price or ATR yet",
  CON_PROVENANCE: "Option data is not from an allowed source",
  CON_SHORT_LEG_UNAVAILABLE: "The spread's second leg is not available",
  CON_SPREAD: "Option bid-ask spread is too wide",
  RSK_PRECHECK: "Risk pre-check failed",
  RSK_COOLDOWN: "In a cooldown after a loss",
  RSK_CORRELATION: "Too correlated with an open position",
  RSK_DAILY_LIMIT: "Daily loss limit reached",
  RSK_WEEKLY_LIMIT: "Weekly loss limit reached",
  RSK_MAX_POSITIONS: "Maximum open positions reached",
  RSK_PREMIUM_AT_RISK: "Premium at risk would exceed the limit",
  RSK_UNDERLYING_POSITION: "Already holding a position on this index",
  RSK_ZERO_LOTS: "Position size works out to zero lots",
  RSK_CONFIDENCE_MULTIPLIER_ZERO: "Confidence too low to size a position",
  SUP_CONFLICT_COOLDOWN: "Supervisor cooldown after conflicting signals",
  SUP_DIRECTIONAL_CONFLICT: "NIFTY and BANK NIFTY point opposite ways",
  SUP_DUPLICATE: "Duplicate of an existing proposal",
  SUP_DUPLICATE_RECENT: "Same trade was proposed recently",
  SUP_ENGINE_STATUS: "An engine is not healthy",
  SUP_ENTRY_HALTED: "New entries are halted",
  SUP_LIVE_LOCK_FAILED: "Live-lock check failed: everything stops",
  SUP_NO_PYRAMIDING: "No adding to an open position",
  DQ_STALE: "Data is stale", DQ_NO_DATA: "No data", DQ_NO_CHAIN: "No option chain", DQ_CHAIN_STALE: "Option chain is stale",
  DATA_INSUFFICIENT: "Not enough data yet", IND_WARMING_UP: "Indicators are still warming up",
  EXIT_TARGET: "Target reached", EXIT_HARD_STOP: "Hard stop hit", EXIT_RATCHET_STOP: "Trailing (ratchet) stop hit",
  EXIT_REGIME_FLIP: "Regime flipped against the trade", EXIT_THESIS_INVALIDATION: "Trade idea invalidated",
  EXIT_TIME_MAX_HOLD: "Maximum holding time reached", EXIT_TIME_SQUARE_OFF: "Time-based square-off",
  EXIT_SESSION_END: "Session end", EXIT_EMERGENCY: "Emergency exit", EXIT_OUTAGE_SQUARE_OFF: "Square-off after a data outage",
  WAIT_FOR_CONFIRMATION: "Waiting for confirmation", WAIT_FOR_PULLBACK: "Waiting for a pullback",
};
export const reasonText = (c: string) => REASONS[c] ?? (c.startsWith("DQ_") ? `Data quality: ${c.slice(3).toLowerCase().replace(/_/g, " ")}` : c.replace(/_/g, " ").toLowerCase());

export function Codes({ codes, raw }: { codes?: string[]; raw?: boolean }) {
  if (!codes?.length) return <span className="muted">—</span>;
  if (raw) return <span className="codes">{codes.map((c) => <code key={c} title={reasonText(c)}>{c}</code>)}</span>;
  return <ul className="reasons">{codes.map((c) => <li key={c}>{reasonText(c)} <code className="small" title="reason code">{c}</code></li>)}</ul>;
}

/** Standard panel for a section whose data source or model does not exist yet. Never shows numbers. */
/** Status register categories (adopted 4 Dec 2026): why a panel has no data. */
export type GapStatus = "UNAVAILABLE" | "NO PERMITTED SOURCE" | "COLLECTOR NOT BUILT" | "INSUFFICIENT HISTORY" | "NEEDS AI MODEL" | "DISABLED (PAPER MODE)" | "NOT BUILT";
const GAP_KIND: Record<GapStatus, string> = {
  "UNAVAILABLE": "bad", "NO PERMITTED SOURCE": "bad", "COLLECTOR NOT BUILT": "warn", "INSUFFICIENT HISTORY": "warn",
  "NEEDS AI MODEL": "muted", "DISABLED (PAPER MODE)": "info", "NOT BUILT": "muted",
};
export function Unavailable({ title, needs, phase = "a later phase", note, className, status = "UNAVAILABLE" }: { title: string; needs: string; phase?: string; note?: string; className?: string; status?: GapStatus }) {
  return (
    <section className={`card unavail ${className ?? ""}`}>
      <header><h3>{title}</h3><Badge kind={GAP_KIND[status] as any} title="Status register category">{status}</Badge></header>
      <div className="card-body">
        <p><b>Needs:</b> {needs}</p>
        <p className="small muted">Planned for {phase}. This panel never shows placeholder or zero values.{note ? ` ${note}` : ""}</p>
      </div>
    </section>
  );
}

/** UI data state (QEA-UI-001): LIVE, DELAYED, STALE, SYNTHETIC, UNAVAILABLE. Colour is never the only signal. */
export function dataState(ageMs?: number | null, prov?: string): { label: string; kind: string } {
  if (ageMs == null) return { label: "UNAVAILABLE", kind: "bad" };
  if (prov === "SYNTHETIC") return { label: ageMs > 20000 ? "SYNTHETIC · STALE" : "SYNTHETIC", kind: "synthetic" };
  if (ageMs <= 5000) return { label: "LIVE", kind: "ok" };
  if (ageMs <= 20000) return { label: "DELAYED", kind: "warn" };
  return { label: "STALE", kind: "muted" };
}
export function DataState({ ageMs, prov }: { ageMs?: number | null; prov?: string }) {
  const s = dataState(ageMs, prov);
  return <Badge kind={s.kind} title={ageMs == null ? "no data" : `age ${Math.round(ageMs / 1000)} s`}>{s.label}</Badge>;
}

export function Tile({ label, value, sub, cls, children }: { label: string; value: React.ReactNode; sub?: React.ReactNode; cls?: string; children?: React.ReactNode }) {
  return <div className="tile"><span>{label}</span><b className={cls}>{value}</b>{sub != null && <small>{sub}</small>}{children}</div>;
}
