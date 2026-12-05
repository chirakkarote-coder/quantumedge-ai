/* Context data panels (display only). Sources approved on 4 Dec 2026:
 * DhanHQ (other Indian indices), Yahoo Finance (global context), FRED (US yields),
 * RSS headlines, and the official economic calendar. None of these feed a decision. */
import React, { useState } from "react";
import { fmt, istTime, post, usePoll } from "./api";
import { Badge, Card, Empty, Table, Unavailable } from "./ui";

const ageText = (ms?: number | null) => {
  if (ms == null) return "—";
  const s = Math.max(0, Math.round(ms / 1000));
  if (s < 90) return `${s} s`;
  if (s < 5400) return `${Math.round(s / 60)} min`;
  if (s < 172800) return `${Math.round(s / 3600)} h`;
  return `${Math.round(s / 86400)} d`;
};
const istDateTime = (ms?: number | null) =>
  ms == null ? "—" : new Date(ms).toLocaleString("en-IN", { timeZone: "Asia/Kolkata", day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit", hour12: false });
const chg = (v?: number | null, unit = "%") => (v == null ? "—" : <span className={v >= 0 ? "pos" : "neg"}>{v >= 0 ? "+" : ""}{fmt(v, 2)}{unit}</span>);

function Fresh({ s }: { s?: string }) {
  const k = s === "FRESH" ? "ok" : s === "STALE" ? "warn" : "bad";
  return <Badge kind={k}>{s ?? "UNAVAILABLE"}</Badge>;
}

export function ContextOnlyNote({ text }: { text?: string }) {
  return <p className="small muted ctx-note"><Badge kind="warn">CONTEXT ONLY</Badge> {text ?? "Shown for information. Never used by the regime, strategy, risk or supervisor services."}</p>;
}

/* ---------- Other Indian indices (DhanHQ, real-time, display only) ---------- */
/** DhanHQ REST quote snapshot (cached a minute on the server); used when the live feed has no value. */
export function useDhanQuotes() {
  return usePoll<any>("/api/dhan/quotes", 60000).data;
}
const restBadge = (q: any) => q?.status === "SAVED"
  ? <Badge kind="muted" title={q?.message}>SAVED {q.saved_ms ? new Date(q.saved_ms).toLocaleString("en-IN", { timeZone: "Asia/Kolkata", day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit", hour12: false }) : ""}</Badge>
  : <Badge kind={q?.market_open ? "warn" : "muted"} title={q?.message}>{q?.market_open ? "REST SNAPSHOT" : "LAST CLOSE"}</Badge>;

export function DhanLastPrices() {
  const q = useDhanQuotes();
  const rows = [["NIFTY", "NIFTY 50"], ["BANKNIFTY", "NIFTY Bank"]].map(([k, label]) => ({ k, label, ...(q?.rows?.[k] ?? {}) }));
  return (
    <Card title="NIFTY and BANK NIFTY · DhanHQ quote" className="span2" right={q?.status === "OK" || q?.status === "SAVED" ? restBadge(q) : <Badge kind="bad">{q?.status ?? "LOADING"}</Badge>}>
      {!q ? <Empty>Loading…</Empty> : q.status !== "OK" && q.status !== "SAVED" ? <p className="small">{q.message}</p> : <>
        <Table dense cols={[
          { k: "label", label: "Index" }, { k: "last", label: "Last", num: true, r: (r) => fmt(r.last, 2) },
          { k: "chg", label: "Change", num: true, r: (r) => chg(r.change_pct) },
          { k: "open", label: "Open", num: true, r: (r) => fmt(r.open, 2) }, { k: "high", label: "High", num: true, r: (r) => fmt(r.high, 2) },
          { k: "low", label: "Low", num: true, r: (r) => fmt(r.low, 2) },
        ]} rows={rows} />
        <p className="small muted">{q.message} Fetched {istDateTime(q.fetched_ms)} IST. {q.change_note} Display only.</p>
      </>}
    </Card>
  );
}

export function OtherIndices({ compact }: { compact?: boolean }) {
  const { data } = usePoll<any>("/api/indices", 3000);
  const q = useDhanQuotes();
  const rows = (data?.rows ?? []).filter((r: any) => !compact || r.group === "Index").map((r: any) => {
    const x = q?.rows?.[r.name];
    return r.status !== "OK" && x?.last != null ? { ...r, status: "REST", ltp: x.last, change_pct: x.change_pct } : r;
  });
  const any = rows.some((r: any) => r.status === "OK" || r.status === "REST");
  return (
    <Card title="Other Indian indices and sectors" className="span2" right={<Badge kind="info">DhanHQ · display only</Badge>}>
      {!data ? <Empty>Loading…</Empty> : <>
        <Table dense cols={[
          { k: "label", label: "Index" },
          { k: "ltp", label: "Last", num: true, r: (r) => r.status === "OK" || r.status === "REST" ? fmt(r.ltp, 2) : <Badge kind="bad">UNAVAILABLE</Badge> },
          { k: "chg", label: "Change", num: true, r: (r) => r.status === "OK" || r.status === "REST" ? chg(r.change_pct) : "—" },
          { k: "age", label: "Age", num: true, r: (r) => r.status === "OK" ? ageText(r.age_ms) : r.status === "REST" ? ageText(Date.now() - (q.saved_ms ?? q.fetched_ms)) : "—" },
          { k: "src", label: "Source / reason", r: (r) => r.status === "OK" ? <Badge kind={r.provenance === "REAL" ? "ok" : "synthetic"}>{r.provenance}</Badge> : r.status === "REST" ? restBadge(q) : <span className="small muted">{q?.status && q.status !== "OK" ? q.message : r.reason}</span> },
        ]} rows={rows} />
        {!any && <p className="small muted">None of these are in the current session. They arrive in real time when the recorder runs (<b>run.bat</b> option 2) (it now subscribes them through your DhanHQ Data API plan) and the app follows it in LIVE mode. Simulated days contain NIFTY and BANK NIFTY only.</p>}
        <p className="small muted">{data.note} When the live feed has no value, the last price comes from the DhanHQ quote API (LAST CLOSE outside market hours; change then against DhanHQ's reported close).</p>
      </>}
    </Card>
  );
}

/* ---------- Global markets (Yahoo) and US yields (FRED) ---------- */
const GROUPS = ["US indices", "European indices", "Asian indices", "US futures", "Currencies", "Commodities"];

/** Intraday trend from the provider's 5-minute closes; drawn only when there are real points. */
export function Spark({ pts, w = 90, h = 22 }: { pts?: number[]; w?: number; h?: number }) {
  if (!pts || pts.length < 2) return <span className="small muted">—</span>;
  const lo = Math.min(...pts), hi = Math.max(...pts), r = hi - lo || 1;
  const d = pts.map((v, i) => `${(i / (pts.length - 1)) * w},${h - 2 - ((v - lo) / r) * (h - 4)}`).join(" ");
  const up = pts[pts.length - 1] >= pts[0];
  return <svg className="spark" width={w} height={h} viewBox={`0 0 ${w} ${h}`} role="img" aria-label={`intraday ${up ? "up" : "down"}`}><polyline points={d} fill="none" stroke={up ? "var(--pos, #2e9e6a)" : "var(--neg, #d4553f)"} strokeWidth="1.5" /></svg>;
}

export function GlobalMarkets({ groups = GROUPS, title = "Global markets" }: { groups?: string[]; title?: string }) {
  const { data } = usePoll<any>("/api/context/markets", 15000);
  const rows = (data?.markets ?? []).filter((r: any) => groups.includes(r.group));
  return (
    <Card title={title} className="span2" right={<Badge kind="warn">Yahoo Finance · DELAYED / CONTEXT</Badge>}>
      {!data ? <Empty>Loading…</Empty> : <>
        {groups.map((g) => {
          const gr = rows.filter((r: any) => r.group === g);
          if (!gr.length) return null;
          return (
            <div key={g} className="ctx-group">
              <h4>{g}</h4>
              <Table dense cols={[
                { k: "label", label: "Instrument" },
                { k: "value", label: "Last", num: true, r: (r) => r.value == null ? <Badge kind="bad">UNAVAILABLE</Badge> : `${fmt(r.value, r.value < 20 ? 4 : 2)}${r.currency ? " " + r.currency : ""}` },
                { k: "chg", label: "vs prev close", num: true, r: (r) => chg(r.change_pct) },
                { k: "spark", label: "Today", r: (r) => <Spark pts={r.spark} /> },
                { k: "t", label: "Price time (IST)", r: (r) => r.source_ms ? istDateTime(r.source_ms) : <span className="small muted">{r.reason}</span> },
                { k: "rcv", label: "Received (IST)", r: (r) => r.received_ms ? istDateTime(r.received_ms) : "—" },
                { k: "delay", label: "Delay (measured)", r: (r) => r.measured_delay_ms == null ? <span className="small muted">{r.stated_delay}</span> : <span title={r.stated_delay}>{ageText(r.measured_delay_ms)}</span> },
                { k: "f", label: "Status", r: (r) => <Fresh s={r.freshness_status} /> },
              ]} rows={gr} />
            </div>
          );
        })}
        <ContextOnlyNote />
        <p className="small muted">{data.licence?.yahoo}</p>
      </>}
    </Card>
  );
}

export function UsYields() {
  const { data } = usePoll<any>("/api/context/markets", 30000);
  const rows = data?.yields ?? [];
  return (
    <Card title="US Treasury yields" right={<Badge kind="info">FRED · OFFICIAL · DAILY</Badge>}>
      {!data ? <Empty>Loading…</Empty> : <>
        <Table dense cols={[
          { k: "label", label: "Series" },
          { k: "v", label: "Yield", num: true, r: (r) => r.value == null ? <Badge kind="bad">UNAVAILABLE</Badge> : `${fmt(r.value, 2)}%` },
          { k: "c", label: "Change", num: true, r: (r) => r.change_bp == null ? "—" : chg(r.change_bp, " bp") },
          { k: "d", label: "As of", r: (r) => r.date ?? <span className="small muted">{r.reason}</span> },
        ]} rows={rows} />
        <ContextOnlyNote />
        <p className="small muted">{data.licence?.fred}</p>
      </>}
    </Card>
  );
}

export function GiftNiftyUnavailable() {
  return <Unavailable status="NO PERMITTED SOURCE" title="GIFT NIFTY" needs="A permitted machine-readable feed from NSE IX or an authorised vendor. No free licensed source was found; websites that display it are not a licensed source." phase="when a licensed feed is chosen" />;
}

/* ---------- News headlines (RSS): India and Global side by side, tone heatmap ---------- */
const TONES = ["STRONG BULLISH", "BULLISH", "NEUTRAL", "BEARISH", "STRONG BEARISH"];
const TONE_CLS: Record<string, string> = { "STRONG BULLISH": "t-sbull", BULLISH: "t-bull", NEUTRAL: "t-neu", BEARISH: "t-bear", "STRONG BEARISH": "t-sbear" };
export const ToneBadge = ({ t }: { t?: string }) => t ? <span className={`tone ${TONE_CLS[t] ?? ""}`}>{t.toLowerCase()}</span> : null;

function ToneHeat({ items }: { items: any[] }) {
  const n = items.length || 1;
  const counts = TONES.map((t) => items.filter((h) => h.tone === t).length);
  const net = items.reduce((a, h) => a + (h.tone_score ?? 0), 0);
  return (
    <div>
      <div className="toneheat" role="img" aria-label={TONES.map((t, i) => `${t} ${counts[i]}`).join(", ")}>
        {TONES.map((t, i) => counts[i] > 0 && <span key={t} className={TONE_CLS[t]} style={{ flex: counts[i] / n }} title={`${t}: ${counts[i]}`}>{counts[i]}</span>)}
      </div>
      <p className="small muted">{TONES.map((t, i) => `${t.toLowerCase()} ${counts[i]}`).join(" · ")} · net word score {net > 0 ? "+" : ""}{net}</p>
    </div>
  );
}

function NewsColumn({ region, limit }: { region: string; limit: number }) {
  const { data } = usePoll<any>(`/api/context/news?region=${region}&limit=${limit}`, 60000);
  const items = data?.items ?? [];
  return (
    <Card title={region === "India" ? "🇮🇳 India news" : "🌐 Global news"} right={<span className="small muted">{items.length} headlines</span>}>
      {!data ? <Empty>Loading…</Empty> : !items.length ? <Empty>No headlines yet. Feeds are fetched every 5 minutes; check Administration › Context Data Sources if this stays empty.</Empty> : <>
        <ToneHeat items={items} />
        <ul className="news">
          {items.map((h: any, i: number) => (
            <li key={i} className={`tone-row ${TONE_CLS[h.tone] ?? ""}`} title={h.tone_words?.length ? `Words: ${h.tone_words.join(", ")}` : "No direction words"}>
              <ToneBadge t={h.tone} /> <a href={h.link} target="_blank" rel="noopener noreferrer">{h.title}</a>
              <span className="small muted"> · {h.publisher} · {h.published_ms ? `${istDateTime(h.published_ms)} IST` : "time not given"}</span>
            </li>
          ))}
        </ul></>}
    </Card>
  );
}

export function NewsPanel({ limit = 40 }: { limit?: number }) {
  const { data } = usePoll<any>("/api/context/news?limit=1", 60000);
  const down = (data?.feeds ?? []).filter((f: any) => f.ok === false);
  return (
    <div className="grid two">
      <NewsColumn region="India" limit={limit} />
      <NewsColumn region="Global" limit={limit} />
      <p className="small muted span2">{down.length > 0 && <>Feeds not answering: {down.map((f: any) => `${f.label} (${f.detail})`).join("; ")}. </>}{data?.licence} {data?.rule} Colours run from strong bullish (green) to strong bearish (red); hover a headline to see the words that set its tone.</p>
    </div>
  );
}

/* ---------- Official economic calendar ---------- */
const FLAG: Record<string, string> = { IN: "🇮🇳 India", US: "🇺🇸 US", EA: "🇪🇺 Euro area" };

export function EconomicCalendar({ upcomingOnly }: { upcomingOnly?: boolean }) {
  const { data } = usePoll<any>("/api/context/calendar", 600000);
  const [country, setCountry] = useState("All");
  const rows = (data?.events ?? []).filter((e: any) => (country === "All" || e.country === country) && (!upcomingOnly || e.status !== "PAST"));
  return (
    <Card title="Economic calendar (official sources)" className="span2" right={<Badge kind="info">OFFICIAL SCHEDULES</Badge>}>
      <nav className="subtabs inline" aria-label="Countries">
        {["All", "IN", "US", "EA"].map((c) => <button key={c} className={c === country ? "on" : ""} onClick={() => setCountry(c)}>{c === "All" ? "All" : FLAG[c]}</button>)}
      </nav>
      {!data ? <Empty>Loading…</Empty> : data.error ? <Unavailable title="Economic calendar" needs={`The calendar file could not be read (${data.error}).`} phase="now" /> :
        <Table dense cols={[
          { k: "date", label: "Date", r: (e) => <>{e.end !== e.date ? `${e.date} → ${e.end.slice(5)}` : e.date}{e.time && <div className="small muted">{e.time} US time</div>}</> },
          { k: "country", label: "Country", r: (e) => FLAG[e.country] ?? e.country },
          { k: "event", label: "Event" },
          { k: "status", label: "When", r: (e) => e.status === "TODAY" ? <Badge kind="warn">TODAY</Badge> : e.status === "PAST" ? <Badge kind="muted">PAST</Badge> : `in ${e.days_away} d` },
          { k: "cons", label: "Expected", r: () => <span className="small muted" title="CONSENSUS UNAVAILABLE: no free permitted source">N/A</span> },
          { k: "rem", label: "Remarks (latest after the date)", r: (e) => e.status === "UPCOMING" ? <span className="small muted">—</span>
            : !e.remarks ? <span className="small muted">—</span>
            : e.remarks.ok === false ? <span className="small muted">Headlines unavailable ({e.remarks.detail})</span>
            : !e.remarks.items.length ? <span className="small muted">{e.remarks.detail ?? "No headlines about it yet."}</span>
            : <ul className="remarks">{e.remarks.items.map((h: any, i: number) => <li key={i}><ToneBadge t={h.tone} /> <a href={h.link} target="_blank" rel="noopener noreferrer">{h.title}</a> <span className="small muted">{h.publisher} · {h.published_ms ? istDateTime(h.published_ms) : ""}</span></li>)}</ul> },
          { k: "src", label: "Source", r: (e) => <a href={e.source_url} target="_blank" rel="noopener noreferrer" title={e.source_note ?? ""}>{e.source}{e.source_type === "SECONDARY" ? " (secondary)" : ""}</a> },
        ]} rows={rows} />}
      <p className="small muted">Dates are copied from each official page and were last checked on the date shown in the file. Sources say dates can change. Expected (consensus) values are not available from a free permitted source, so none are shown. {data?.rule}</p>
    </Card>
  );
}

/* ---------- Administration: context data sources ---------- */
export function ContextSources() {
  const { data } = usePoll<any>("/api/context/sources", 10000);
  const [key, setKey] = useState("");
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const err = (e: any) => { const t = String(e.message || e); const m = t.match(/"detail":"([^"]+)"/); return m ? m[1] : t; };
  const saveKey = async (clear = false) => {
    setBusy(true); setMsg(null);
    try { await post("/api/context/fred_key", { api_key: clear ? "" : key.trim() }); setKey(""); setMsg({ ok: true, text: clear ? "FRED key removed." : "FRED key saved to the local .env. Yields will load within a minute." }); }
    catch (e) { setMsg({ ok: false, text: err(e) }); } finally { setBusy(false); }
  };
  return (
    <div className="grid two">
      <Card title="Context data sources (display only)" className="span2" right={<button className="ghost sm" onClick={() => post("/api/context/refresh", {})}>Fetch all now</button>}>
        {!data ? <Empty>Loading…</Empty> : !data.sources.length ? <Empty>{data.running ? "First fetch in progress…" : "Context feeds are switched off (QE_CONTEXT_FEEDS=0 in .env)."}</Empty> :
          <Table dense cols={[
            { k: "source", label: "Source" }, { k: "label", label: "Item" },
            { k: "ok", label: "Status", r: (s) => s.ok ? <Badge kind="ok">OK</Badge> : <Badge kind="bad">FAILING</Badge> },
            { k: "last", label: "Last success", r: (s) => s.last_ok_ms ? `${istTime(s.last_ok_ms)} IST` : "never" },
            { k: "detail", label: "Detail", r: (s) => <span className="small">{s.detail || "—"}</span> },
          ]} rows={data.sources} />}
        <p className="small muted">Yahoo is polled every minute, RSS every 5 minutes and FRED every 6 hours, from this PC only. A failing source shows UNAVAILABLE in its panel; it never shows an old value as current.</p>
      </Card>
      <Card title="FRED API key (free)" right={<Badge kind={data?.fred_key_set ? "ok" : "muted"}>{data?.fred_key_set ? "SET" : "NOT SET"}</Badge>}>
        <p className="small">US Treasury yields come from FRED and need a free key from <a href="https://fredaccount.stlouisfed.org/apikeys" target="_blank" rel="noopener noreferrer">fredaccount.stlouisfed.org</a>. It is saved only in the local <code>.env</code> and never shown again.</p>
        <form className="cred-form" onSubmit={(e) => { e.preventDefault(); saveKey(); }} autoComplete="off">
          <label>FRED API key<input type="password" value={key} onChange={(e) => setKey(e.target.value)} placeholder="32 letters and digits" spellCheck={false} /></label>
          <div className="row">
            <button type="submit" disabled={busy || !key.trim()}>Save to .env</button>
            <button type="button" className="ghost" disabled={busy || !data?.fred_key_set} onClick={() => saveKey(true)}>Remove</button>
          </div>
        </form>
        {msg && <p className={`small ${msg.ok ? "pos" : "neg"}`}>{msg.text}</p>}
      </Card>
      <Card title="Usage rules">
        <ul className="small">
          <li><b>Yahoo Finance:</b> personal use on this PC only; not for trading; must not be redistributed. Unofficial endpoint, can stop without notice.</li>
          <li><b>FRED:</b> official; attribution shown with the data.</li>
          <li><b>RSS:</b> headline and link only; articles belong to their publishers.</li>
          <li><b>Calendar:</b> official schedules, copied by hand with a checked date.</li>
          <li>None of these sources is used by the regime, strategy, risk or supervisor services.</li>
        </ul>
      </Card>
    </div>
  );
}

/* ---------- Header ticker values (compact) ---------- */
export function useTickerExtras(): Record<string, { v: number | null; chg?: number | null; title: string }> {
  const { data: ix } = usePoll<any>("/api/indices", 5000);
  const { data: cx } = usePoll<any>("/api/context/markets", 30000);
  const out: Record<string, { v: number | null; chg?: number | null; title: string }> = {};
  for (const [k, name] of [["FINNIFTY", "FINNIFTY"], ["MIDCPNIFTY", "MIDCPNIFTY"], ["SENSEX", "SENSEX"], ["INDIA VIX", "INDIAVIX"]]) {
    const r = (ix?.rows ?? []).find((x: any) => x.name === name);
    out[k] = r?.status === "OK" ? { v: r.ltp, chg: r.change_pct, title: `DhanHQ ${r.provenance}, ${ageText(r.age_ms)} old` } : { v: null, title: r?.reason ?? "UNAVAILABLE" };
  }
  const es = (cx?.markets ?? []).find((x: any) => x.symbol === "ES=F");
  out["S&P FUT"] = es?.value != null ? { v: es.value, chg: es.change_pct, title: "Yahoo Finance, CME 10 min delay, context only" } : { v: null, title: es?.reason ?? "UNAVAILABLE" };
  return out;
}
export const fmtTick = (v: number) => fmt(v, v < 100 ? 2 : 1);
export type { React };
