/* Summary ribbons (Master UI Specification v2.0, sections 2, 3.2, 15).
   Level 1 global ribbon (pinned), Level 2 tab ribbon, Level 3 subtab ribbon. The KPI values, units,
   provenance and definitions all come from /api/ribbon; this file only renders them. */
import React, { useState } from "react";
import { istTime, post, usePoll } from "./api";

export type Kpi = {
  key: string; label: string; value: string | null; unit?: string; status: string; tone?: string; sub?: string | null;
  ts_ms?: number | null; spark?: number[] | null; hint?: string; meter?: number | null; stale?: boolean; drill?: string | null;
};

const NA = new Set(["UNAVAILABLE", "NOT COMPUTED"]);
const SHOW_STATUS = new Set(["ESTIMATED", "PROXY", "STATIC", "SYNTHETIC", "UNAVAILABLE", "NOT COMPUTED", "LAST AVAILABLE"]);

function safeGet(k: string) { try { return localStorage.getItem(k); } catch { return null; } }
function safeSet(k: string, v: string) { try { localStorage.setItem(k, v); } catch { /* private mode */ } }

export function Spark({ pts, tone, w = 120, h = 22 }: { pts: number[]; tone?: string; w?: number; h?: number }) {
  if (!pts || pts.length < 2) return null;
  const lo = Math.min(...pts), hi = Math.max(...pts), span = hi - lo || 1;
  const xy = pts.map((v, i) => [(i / (pts.length - 1)) * w, h - 2 - ((v - lo) / span) * (h - 4)]);
  const d = xy.map(([x, y], i) => `${i ? "L" : "M"}${x.toFixed(1)},${y.toFixed(1)}`).join("");
  const col = tone === "neg" ? "var(--neg)" : tone === "pos" ? "var(--pos)" : "var(--c1)";
  const id = `sg${Math.round(pts[0] * 1000) % 100000}${pts.length}`;
  return (
    <svg className="spark" width="100%" height={h} viewBox={`0 0 ${w} ${h}`} preserveAspectRatio="none" aria-hidden>
      <defs><linearGradient id={id} x1="0" x2="0" y1="0" y2="1"><stop offset="0" stopColor={col} stopOpacity=".35" /><stop offset="1" stopColor={col} stopOpacity="0" /></linearGradient></defs>
      <path d={`${d}L${w},${h}L0,${h}Z`} fill={`url(#${id})`} />
      <path d={d} fill="none" stroke={col} strokeWidth="1.6" />
    </svg>
  );
}

/** Whole-tile heatmap colour: green bullish / healthy, red bearish / at risk, amber caution; deeper = stronger. */
export function tileHeat(k: Kpi): React.CSSProperties | undefined {
  if (k.status === "UNAVAILABLE" || k.status === "NOT COMPUTED") return undefined;
  const t = k.tone;
  if (t !== "pos" && t !== "neg" && t !== "warn") return undefined;
  let s = 0.55;
  if (k.meter != null && Number.isFinite(k.meter)) {
    const m = Math.max(0, Math.min(1, k.meter));
    s = k.key === "regime_score" || k.key === "sentiment" ? Math.abs(m * 2 - 1) : t === "pos" && /risk_util|margin|exposure/.test(k.key) ? 1 - m : m;
    s = 0.3 + 0.7 * s;
  }
  const pct = Math.round(18 + s * 52);
  const v = t === "pos" ? "--pos" : t === "neg" ? "--neg" : "--warn";
  return { background: `color-mix(in srgb, var(${v}) ${pct}%, var(--panel))`, borderColor: `color-mix(in srgb, var(${v}) ${pct + 15}%, var(--line))`,
    ...(pct > 45 ? { ["--tile-ink" as any]: "#fff" } : {}) };
}

export function KpiTile({ k, onDrill, compact, active, onClick }: { k: Kpi; onDrill?: (d: string) => void; compact?: boolean; active?: boolean; onClick?: () => void }) {
  const na = k.status === "UNAVAILABLE" || k.status === "NOT COMPUTED";
  const tip = [k.label + (na ? "" : `: ${k.value ?? ""}${k.unit ? " " + k.unit : ""}${k.sub ? " (" + k.sub + ")" : ""}`), k.hint, k.ts_ms ? `as of ${istTime(k.ts_ms)} IST` : "", `Source: ${k.status}`, k.stale ? "STALE: older than 15 s" : "",
    k.drill ? "Click for details" : ""].filter(Boolean).join("\n");
  const click = onClick ?? (k.drill && onDrill ? () => onDrill(k.drill!) : undefined);
  return (
    <button type="button" className={`kpi ${k.tone ?? ""} ${na ? "na" : ""} ${k.stale ? "stale" : ""} ${compact ? "compact" : ""} ${active ? "on" : ""} ${tileHeat(k) ? "heated" : ""}`}
      title={tip} onClick={click} disabled={!click} style={tileHeat(k)}>
      <span className="kl">{k.label}{k.stale && <i className="st" aria-label="stale">●</i>}</span>
      <span className="kv">
        <b className={`${na ? "" : k.tone ?? ""} ${!na && (k.value ?? "").length > 11 && !/^[-+₹\d]/.test(k.value ?? "") ? "txt" : ""}`}>{na ? "N/A" : k.value}</b>{k.unit && !na ? <small> {k.unit}</small> : null}
        {compact && k.key.startsWith("px:") && k.sub && k.status !== "LAST AVAILABLE" ? <small className={k.tone ?? ""}>{k.sub.replace(/^[-+\d,.]+ \(/, "(")}</small> : null}
        {compact && k.status === "LAST AVAILABLE" ? <em className="prov LASTAVAILABLE" title={k.sub ?? "Last available real value"}>LAST</em> : null}
        {compact && k.status === "SYNTHETIC" ? <em className="prov SYNTHETIC" title="Simulated data">S</em> : null}
      </span>
      {k.spark && k.spark.length > 1 && !compact ? <Spark pts={k.spark} tone={k.tone} /> : null}
      {k.meter != null && !na ? <span className="km"><i style={{ width: `${Math.max(0, Math.min(1, k.meter)) * 100}%` }} className={k.tone ?? ""} /></span> : null}
      <span className="ks">{na ? k.status : k.sub ?? ""}{SHOW_STATUS.has(k.status) && !na ? <em className={`prov ${k.status.replace(" ", "")}`}>{k.status}</em> : null}</span>
    </button>
  );
}

/** Level 2 / Level 3 ribbon at the top of the workspace. */
export function Ribbon({ scope, title, focus, onDrill, level }: { scope: string; title: string; focus: string; onDrill?: (d: string) => void; level: 2 | 3 }) {
  const key = `qe.rb.${level}`;
  const [open, setOpen] = useState(() => safeGet(key) !== "0");
  const { data, error } = usePoll<any>(`/api/ribbon?scope=${encodeURIComponent(scope)}&underlying=${focus}`, level === 2 ? 4000 : 5000);
  const items: Kpi[] = data?.items ?? [];
  if (!items.length && !error) return null;
  return (
    <section className={`ribbon lvl${level} ${open ? "" : "closed"}`} aria-label={title}>
      <header>
        <span className="rt">{level === 2 ? "Tab" : "Subtab"}</span><b title={`${title} · ${focus}`}>{title}</b>
        <button className="ghost xs" onClick={() => { setOpen(!open); safeSet(key, open ? "0" : "1"); }} aria-expanded={open}
          title={open ? "Hide this summary" : "Show this summary"}>{open ? "Hide" : "Show"}</button>
      </header>
      {/* A slow answer keeps the last tiles on screen with a small note (11 Dec 2026: one 20 s timeout blanked the summary). */}
      {open && (error && !items.length ? <p className="small neg">Summary unavailable: {error}</p> :
        <>
          <div className="kpis row">{items.map((k) => <KpiTile key={k.key} k={k} onDrill={onDrill} compact />)}</div>
          {error && <p className="small muted" title={error}>Showing the last values; the app was slow to answer and the next refresh is on its way.</p>}
        </>)}
    </section>
  );
}

/** Folds the tiles with no source into one "Not available" tile, so the real values stay together. */
function withNaTile(items: Kpi[], key: string, compact: boolean, render: (k: Kpi) => React.ReactNode) {
  const na = items.filter((k) => NA.has(k.status));
  const out = items.filter((k) => !NA.has(k.status)).map(render);
  if (na.length) {
    const k: Kpi = { key, label: "Not available", value: String(na.length), status: "DERIVED", tone: "",
      sub: na.map((x) => x.label).join(" · "), hint: na.map((x) => `${x.label}: ${x.hint}`).join("\n") };
    out.push(<KpiTile key={key} k={k} compact={compact} />);
  }
  return out;
}

const IDX_NAME: Record<string, string> = { NIFTY: "NIFTY 50", BANKNIFTY: "BANK NIFTY" };

/** Level 1 global intelligence ribbon: pinned under the header on every page.
 *  10 Dec 2026 (Manoj): NIFTY | BANK NIFTY with the per-index KPIs, plus the shared ones (India VIX first, then
 *  paper P&L, capital, news, breadth, data, system).
 *  11 Dec 2026 (Manoj: "make this panel smaller"): three views, remembered per browser:
 *   - dense (default): one thin row per index, columns aligned so NIFTY and BANK NIFTY read straight down, then
 *     one shared row. About a third of the old height; every value and heatmap colour is kept.
 *   - mini: a single line with the two index prices, regimes, India VIX and paper P&L.
 *   - full: the larger tiles with trend lines and meters. */
type GMode = "dense" | "mini" | "full";
const GMODE_NEXT: Record<GMode, GMode> = { dense: "mini", mini: "full", full: "dense" };
const GMODE_TIP: Record<GMode, string> = {
  dense: "Shrink to one line (prices, regime, VIX, P&L)", mini: "Show larger tiles with trends", full: "Back to the thin rows" };
const MINI_SHARED = new Set(["vix", "paper_pnl"]);

function readMode(): GMode {
  const v = safeGet("qe.rb.1m");
  if (v === "dense" || v === "mini" || v === "full") return v;
  return safeGet("qe.rb.1b") === "e" ? "full" : "dense";
}

export function GlobalRibbon({ focus, setFocus, onDrill }: { focus: string; setFocus: (u: string) => void; onDrill?: (d: string) => void }) {
  const [mode, setModeState] = useState<GMode>(readMode);
  const setMode = (m: GMode) => { setModeState(m); safeSet("qe.rb.1m", m); };
  const compact = mode !== "full";
  const { data, error } = usePoll<any>("/api/ribbon_split", 3000);
  const indices: string[] = data?.indices ?? ["NIFTY", "BANKNIFTY"];
  const shared: Kpi[] = data?.shared ?? [];
  const pxFocus = (k: Kpi) => { const m = k.key.match(/^px:(NIFTY|BANKNIFTY)$/); return m ? m[1] : null; };
  const tile = (k: Kpi, key?: string) => {
    const u = pxFocus(k);
    return <KpiTile key={key ?? k.key} k={k} compact={compact} onDrill={onDrill}
      active={!!u && u === focus} onClick={u ? () => setFocus(u) : undefined} />;
  };
  const toggle = <button className="ghost xs gtoggle" onClick={() => setMode(GMODE_NEXT[mode])} title={GMODE_TIP[mode]}
    aria-label={GMODE_TIP[mode]}>{mode === "dense" ? "▴" : "▾"}</button>;

  if (mode === "mini") {
    const items: Kpi[] = [];
    for (const u of indices) for (const k of data?.per?.[u] ?? []) {
      if (NA.has(k.status)) continue;
      if (k.key.startsWith("px:")) items.push(k);
      else if (k.key === "regime") items.push({ ...k, label: `${IDX_NAME[u] ?? u} regime` });
    }
    for (const k of shared) if (MINI_SHARED.has(k.key) && !NA.has(k.status)) items.push(k);
    return (
      <div className="gribbon gmini compact" role="region" aria-label="Global intelligence summary">
        {error && !items.length ? <span className="small neg">Global summary unavailable: {error}</span> :
          <div className="kpis">{items.map((k) => tile(k, `${k.key}-${k.label}`))}</div>}
        {toggle}
      </div>
    );
  }

  if (mode === "dense") {
    const rows = indices.map((u) => ({ u, tiles: withNaTile(data?.per?.[u] ?? [], `na-${u}`, true, (k) => tile(k)) }));
    const cols = Math.max(1, ...rows.map((r) => r.tiles.length));
    const sharedTiles = withNaTile(shared, "na-shared", true, (k) => tile(k));
    return (
      <div className="gribbon gdense compact" role="region" aria-label="Global intelligence summary">
        {error && <span className="small neg gerr" title={error}>Global summary unavailable: {error}</span>}
        {rows.map(({ u, tiles }, i) => (
          <div key={u} className={`grow ${i === 0 ? "left" : "right"} ${u === focus ? "on" : ""}`} aria-label={IDX_NAME[u] ?? u}>
            <button type="button" className="gch" onClick={() => setFocus(u)} title={`Make ${IDX_NAME[u] ?? u} the focus index`}>{IDX_NAME[u] ?? u}</button>
            <div className="kpis" style={{ ["--gcols" as any]: cols, ["--gcols1" as any]: Math.max(1, cols - 1) }}>{tiles}</div>
          </div>
        ))}
        <div className="grow shared" aria-label="Shared, both indices">
          <span className="gch" title="Shared by both indices">Shared</span>
          <div className="kpis" style={{ ["--gcols" as any]: Math.max(1, sharedTiles.length) }}>{sharedTiles}</div>
        </div>
        {toggle}
      </div>
    );
  }

  return (
    <div className="gribbon gsplit-wrap" role="region" aria-label="Global intelligence summary">
      {error && <span className="small neg">Global summary unavailable: {error}</span>}
      <div className="gsplit">
        {indices.map((u, i) => (
          <section key={u} className={`gcol ${i === 0 ? "left" : "right"} ${u === focus ? "on" : ""}`} aria-label={IDX_NAME[u] ?? u}>
            <button type="button" className="gch" onClick={() => setFocus(u)} title={`Make ${IDX_NAME[u] ?? u} the focus index`}>{IDX_NAME[u] ?? u}</button>
            <div className="kpis">{withNaTile(data?.per?.[u] ?? [], `na-${u}`, false, (k) => tile(k))}</div>
          </section>
        ))}
      </div>
      <section className="gshared" aria-label="Shared">
        <span className="gch">Shared · both indices</span>
        <div className="kpis">{withNaTile(shared, "na-shared", false, (k) => tile(k))}</div>
      </section>
      {toggle}
    </div>
  );
}

/** Shown while the app is on a simulated day: says why, and fetches the DhanHQ history on request. */
export function SimNotice() {
  const { data: h, reload } = usePoll<any>("/api/datalib/history_auto", 5000);
  const { data: c } = usePoll<any>("/api/dhan/credentials", 15000);
  const [busy, setBusy] = useState(false);
  const has = !!(c?.token_set && c?.client_id_set);
  const expired = !!c?.token_expiry?.expired;
  const files = (h?.files ?? []).filter((f: any) => f.rows > 0);
  const why = !c ? "Checking the DhanHQ settings…"
    : !has ? "No DhanHQ client ID or token yet. Save them in Administration › DhanHQ Administration; the app then fetches the last market days by itself."
    : expired ? "The saved DhanHQ access token has expired (they last 24 hours). Generate a new one on web.dhan.co and save it in Administration › DhanHQ Administration."
    : c.token_matches_client_id === false ? "The saved token belongs to a different DhanHQ client ID. Check both in Administration › DhanHQ Administration."
    : h?.running ? "Fetching the DhanHQ 1-minute history now. The app switches to the last market day as soon as it arrives."
    : h?.last_result && h.last_result !== "ok" ? `DhanHQ history: ${h.last_result}`
    : files.length ? "DhanHQ history is on disk; switching to the last market day…"
    : "Token found. DhanHQ history has not been fetched yet.";
  return (
    <div className="simnote" role="status">
      <b>Showing a SIMULATED day.</b> <span>{why}</span>
      {has && !expired && !h?.running && <button className="xs" disabled={busy} onClick={async () => { setBusy(true); try { await post("/api/datalib/history_auto/run", {}); } finally { setBusy(false); reload(); } }}>Fetch DhanHQ history now</button>}
    </div>
  );
}
