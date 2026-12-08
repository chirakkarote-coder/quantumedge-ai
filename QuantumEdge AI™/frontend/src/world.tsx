/* Round 3 (5 Dec): global and Indian market context in the v3 layout.
 * Display only. Sources: Yahoo Finance and FRED (approved 4 Dec), DhanHQ (Indian indices, sectors,
 * MCX and currency futures), the official event calendar. Anything without a source keeps its slot
 * and says UNAVAILABLE with the reason. Global markets are always ordered east to west by the
 * exchange's current UTC offset, so the order follows the trading day around the world. */
import React, { useEffect, useState } from "react";
import { fmt, usePoll } from "./api";
import { Badge, Card, Empty } from "./ui";
import { KpiGrid } from "./dash";
import { Spark } from "./context";

/* ---------- time zones without a tz database: the browser's Intl does it ---------- */
const partsIn = (tz: string, d = new Date()) => {
  const p = new Intl.DateTimeFormat("en-GB", { timeZone: tz, hour12: false, weekday: "short", year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", second: "2-digit" })
    .formatToParts(d).reduce((a: any, x) => { a[x.type] = x.value; return a; }, {});
  const h = Number(p.hour) % 24;
  return { wd: ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"].indexOf(p.weekday), h, m: Number(p.minute), s: Number(p.second),
           hhmm: `${String(h).padStart(2, "0")}:${p.minute}` };
};
/** Current UTC offset of a zone in minutes (east positive). */
export const utcOffsetMin = (tz: string, d = new Date()) => {
  const p = partsIn(tz, d);
  const local = Date.UTC(d.getUTCFullYear(), d.getUTCMonth(), d.getUTCDate(), p.h, p.m);
  const utc = Date.UTC(d.getUTCFullYear(), d.getUTCMonth(), d.getUTCDate(), d.getUTCHours(), d.getUTCMinutes());
  let diff = Math.round((local - utc) / 60000);
  if (diff > 14 * 60) diff -= 1440;
  if (diff < -12 * 60) diff += 1440;
  return diff;
};
const offText = (min: number) => `UTC${min >= 0 ? "+" : "−"}${Math.floor(Math.abs(min) / 60)}${Math.abs(min) % 60 ? ":" + String(Math.abs(min) % 60).padStart(2, "0") : ""}`;

/* ---------- exchanges: regular hours in local time (holidays: NSE only) ---------- */
type Sess = [number, number];  // minutes from local midnight
const hm = (s: string) => { const [h, m] = s.split(":").map(Number); return h * 60 + m; };
type Ex = { code: string; city: string; exch: string; tz: string; pre?: Sess; sess: Sess[]; post?: Sess; note?: string; days?: number[] };
export const EXCHANGES: Ex[] = [
  { code: "SYD", city: "Sydney", exch: "ASX", tz: "Australia/Sydney", pre: [hm("07:00"), hm("10:00")], sess: [[hm("10:00"), hm("16:00")]] },
  { code: "TYO", city: "Tokyo", exch: "TSE", tz: "Asia/Tokyo", sess: [[hm("09:00"), hm("11:30")], [hm("12:30"), hm("15:30")]] },
  { code: "SEL", city: "Seoul", exch: "KRX", tz: "Asia/Seoul", pre: [hm("08:30"), hm("09:00")], sess: [[hm("09:00"), hm("15:30")]] },
  { code: "SHA", city: "Shanghai", exch: "SSE", tz: "Asia/Shanghai", pre: [hm("09:15"), hm("09:30")], sess: [[hm("09:30"), hm("11:30")], [hm("13:00"), hm("15:00")]] },
  { code: "HKG", city: "Hong Kong", exch: "HKEX", tz: "Asia/Hong_Kong", pre: [hm("09:00"), hm("09:30")], sess: [[hm("09:30"), hm("12:00")], [hm("13:00"), hm("16:00")]] },
  { code: "SGP", city: "Singapore", exch: "SGX", tz: "Asia/Singapore", pre: [hm("08:30"), hm("09:00")], sess: [[hm("09:00"), hm("12:00")], [hm("13:00"), hm("17:00")]] },
  { code: "GIFT", city: "GIFT City", exch: "NSE IX (GIFT Nifty)", tz: "Asia/Kolkata", sess: [[hm("06:30"), hm("15:40")], [hm("16:35"), hm("02:45")]], note: "Second session runs past midnight" },
  { code: "IST", city: "Mumbai", exch: "NSE", tz: "Asia/Kolkata", pre: [hm("09:00"), hm("09:15")], sess: [[hm("09:15"), hm("15:30")]] },
  { code: "FRA", city: "Frankfurt", exch: "Xetra", tz: "Europe/Berlin", sess: [[hm("09:00"), hm("17:30")]] },
  { code: "PAR", city: "Paris", exch: "Euronext Paris", tz: "Europe/Paris", pre: [hm("07:15"), hm("09:00")], sess: [[hm("09:00"), hm("17:30")]] },
  { code: "LON", city: "London", exch: "LSE", tz: "Europe/London", pre: [hm("07:50"), hm("08:00")], sess: [[hm("08:00"), hm("16:30")]] },
  { code: "CHI", city: "Chicago", exch: "CME equity futures", tz: "America/Chicago", sess: [[hm("17:00"), hm("16:00")]], days: [6, 0, 1, 2, 3], note: "Sunday to Friday, daily break 16:00–17:00 CT" },
  { code: "NY", city: "New York", exch: "NYSE", tz: "America/New_York", pre: [hm("04:00"), hm("09:30")], sess: [[hm("09:30"), hm("16:00")]], post: [hm("16:00"), hm("20:00")] },
];
/* Manoj (5 Dec, round 4): west on the left, east on the right (Americas, Europe, India, then East Asia and Sydney). */
const westToEast = <T extends { tz: string }>(xs: T[]) => [...xs].sort((a, b) => utcOffsetMin(a.tz) - utcOffsetMin(b.tz));
const eastToWest = westToEast;   // kept name for older callers; order is now west -> east

const dur = (min: number) => min < 60 ? `${min}m` : min < 1440 ? `${Math.floor(min / 60)}h ${String(min % 60).padStart(2, "0")}m` : `${Math.floor(min / 1440)}d ${Math.floor((min % 1440) / 60)}h`;

/** State now and minutes to the next change, from regular hours (weekends closed). Sessions whose end is
 * before their start run past midnight; `days` lists the weekdays (Mon=0) a session starts on. */
export function exState(ex: Ex, d = new Date(), nseClosedToday?: boolean) {
  const p = partsIn(ex.tz, d);
  const now = p.h * 60 + p.m;
  const startDays = ex.days ?? [0, 1, 2, 3, 4];
  const closedToday = ex.code === "IST" && nseClosedToday;
  const today = startDays.includes(p.wd) && !closedToday;
  const yday = startDays.includes((p.wd + 6) % 7);
  for (let i = 0; i < ex.sess.length; i++) {
    const [a, b] = ex.sess[i];
    if (b > a) {
      if (today && now >= a && now < b) return { state: "OPEN", label: `closes in ${dur(b - now)}`, local: p.hhmm };
    } else {
      if (today && now >= a) return { state: "OPEN", label: `closes in ${dur(1440 - now + b)}`, local: p.hhmm };
      if (yday && now < b && !(ex.code === "GIFT" && p.wd === 0)) return { state: "OPEN", label: `closes in ${dur(b - now)}`, local: p.hhmm };
    }
  }
  if (today) {
    for (let i = 0; i + 1 < ex.sess.length; i++) {
      const b = ex.sess[i][1], n = ex.sess[i + 1][0];
      if (now >= b && now < n) return { state: "LUNCH", label: `reopens in ${dur(n - now)}`, local: p.hhmm };
    }
    if (ex.pre && now >= ex.pre[0] && now < ex.pre[1]) return { state: "PRE-OPEN", label: `opens in ${dur(ex.pre[1] - now)}`, local: p.hhmm };
    if (ex.post && now >= ex.post[0] && now < ex.post[1]) return { state: "AFTER HOURS", label: `ends in ${dur(ex.post[1] - now)}`, local: p.hhmm };
    if (now < ex.sess[0][0]) return { state: "CLOSED", label: `opens in ${dur(ex.sess[0][0] - now)}`, local: p.hhmm };
    const later = ex.sess.find(([a]) => a > now);
    if (later) return { state: "CLOSED", label: `opens in ${dur(later[0] - now)}`, local: p.hhmm };
  }
  let days = 1, wd = p.wd;
  for (; days < 8; days++) { wd = (wd + 1) % 7; if (startDays.includes(wd)) break; }
  return { state: "CLOSED", label: `opens in ${dur(days * 1440 - now + ex.sess[0][0])}`, local: p.hhmm };
}

function useNow(ms = 1000) {
  const [t, setT] = useState(() => new Date());
  useEffect(() => { const id = setInterval(() => setT(new Date()), ms); return () => clearInterval(id); }, [ms]);
  return t;
}

const stKind = (s: string) => s === "OPEN" ? "open" : s === "PRE-OPEN" || s === "AFTER HOURS" || s === "OPEN*" || s === "UNKNOWN" ? "pre" : s === "LUNCH" ? "lunch" : "closed";

/** Clock state of each exchange now; NSE (IST) from the app's session engine. Ticks every second. */
function useExStates() {
  const now = useNow(1000);
  const { data: ms } = usePoll<any>("/api/market_status", 30000);
  const { data: nse } = usePoll<any>("/api/market/status?segment=NSE_EQUITY_CASH", 15000);
  const nseHoliday = ms && ms.state === "CLOSED" && /holiday/i.test(ms.reason ?? "");
  const nseState = (s: any) => {
    if (!nse) return s;
    const st = nse.display === "OPEN" ? "OPEN" : nse.display.startsWith("OPEN") ? "OPEN*" : nse.display === "PREOPEN" || nse.display === "AUCTION" ? "PRE-OPEN" : nse.display;
    const secs = nse.time_to_close_seconds ?? nse.time_to_open_seconds;
    return { ...s, state: st, label: secs != null ? `${nse.time_to_close_seconds != null ? "closes" : "opens"} in ${dur(Math.round(secs / 60))}` : nse.session_name };
  };
  const of = (ex: Ex) => ex.code === "IST" ? nseState(exState(ex, now, nseHoliday)) : exState(ex, now, nseHoliday);
  return { now, of };
}

const hoursText = (ex: Ex, now: Date) => `${ex.city} · ${ex.exch} · ${offText(utcOffsetMin(ex.tz, now))}. Regular hours ${ex.sess.map(([a, b]) => `${String(Math.floor(a / 60)).padStart(2, "0")}:${String(a % 60).padStart(2, "0")}–${String(Math.floor(b / 60)).padStart(2, "0")}:${String(b % 60).padStart(2, "0")}`).join(", ")} local.`;

export function MarketClocks({ compact }: { compact?: boolean }) {
  const { now, of } = useExStates();
  return (
    <Card title="Market clocks">
      <div className={`clocks ${compact ? "compact" : ""}`}>
        {eastToWest(EXCHANGES).map((ex) => {
          const s = of(ex);
          const label = s.label;
          return (
            <div key={ex.code} className={`clock ${stKind(s.state)} ${ex.code === "IST" ? "home" : ""}`} title={hoursText(ex, now)}>
              <span className="ck-code">{ex.code}</span>
              <b className="ck-time">{s.local}</b>
              <span className="ck-state">{s.state}</span>
              {!compact && <span className="ck-next">{label}</span>}
            </div>
          );
        })}
      </div>
      {!compact && <p className="small muted">Local times and daylight saving come from the time-zone database in your browser, never a fixed offset. NSE (IST) comes from the app's session engine: holiday calendar first, then the schedule; OPEN* means the schedule is not yet verified from an NSE circular. Other exchanges show regular hours only (schedule PENDING VERIFICATION) and their holidays are not loaded, so a clock can read OPEN on a foreign holiday. GIFT Nifty's second session and CME's near 23-hour session run past midnight. NY shows pre-market 04:00–09:30 and after hours 16:00–20:00 ET.</p>}
      {compact && <p className="small muted">Regular hours; NSE holidays checked, other exchanges' holidays not. Hover a clock for its hours.</p>}
    </Card>
  );
}

/* ---------- global strip: tabs by asset class, indices east to west ---------- */
const IDX_TZ: Record<string, string> = {
  "^AXJO": "Australia/Sydney", "^N225": "Asia/Tokyo", "^KS11": "Asia/Seoul", "^HSI": "Asia/Hong_Kong", "000001.SS": "Asia/Shanghai",
  "^STI": "Asia/Singapore", "^GDAXI": "Europe/Berlin", "^FCHI": "Europe/Paris", "^FTSE": "Europe/London",
  "^DJI": "America/New_York", "^GSPC": "America/New_York", "^IXIC": "America/New_York", "^NDX": "America/New_York",
};
const SHORT: Record<string, string> = {
  "^AXJO": "ASX 200", "^N225": "NIKKEI", "^KS11": "KOSPI", "^HSI": "HANG SENG", "000001.SS": "SHANGHAI", "^STI": "STI",
  "^GDAXI": "DAX", "^FCHI": "CAC 40", "^FTSE": "FTSE 100", "^DJI": "DOW", "^GSPC": "S&P 500", "^IXIC": "NASDAQ", "^NDX": "NASDAQ 100",
  "ES=F": "S&P FUT", "NQ=F": "NQ FUT", "YM=F": "DOW FUT", "INR=X": "USD/INR", "EURUSD=X": "EUR/USD", "JPY=X": "USD/JPY",
  "DX-Y.NYB": "DXY", "GC=F": "GOLD", "SI=F": "SILVER", "CL=F": "WTI", "BZ=F": "BRENT", "NG=F": "NAT GAS", "^TNX": "US 10Y",
  "BTC-USD": "BITCOIN", "^VIX": "VIX",
};
const TABS = ["Indices", "Futures", "Currencies", "Commodities", "Bonds", "Crypto"] as const;
type Tab = typeof TABS[number];

type Tile = { key: string; name: string; value?: number | null; chg?: number | null; unit?: string; spark?: number[]; src: string; note?: string; home?: boolean; tz?: string;
              clock?: { code: string; time: string; state: string; title: string } };

function StripTile({ t }: { t: Tile }) {
  const na = t.value == null;
  const tone = na ? "na" : (t.chg ?? 0) > 0.05 ? "up" : (t.chg ?? 0) < -0.05 ? "down" : "flat";
  return (
    <div className={`gtile ${tone} ${t.home ? "home" : ""} ${t.clock ? "withclock" : ""}`} title={`${t.name} · ${t.src}${t.note ? "\n" + t.note : ""}${t.clock ? "\n" + t.clock.title : ""}`}>
      {t.clock && <span className="gt-clock"><b>{t.clock.code}</b> <b className="gt-time">{t.clock.time}</b><span className={`gt-st ${stKind(t.clock.state)}`}>{t.clock.state}</span></span>}
      <span className="gt-name">{t.name}</span>
      {na ? <span className="gt-val muted">N/A</span> : <b className="gt-val">{fmt(t.value, Math.abs(t.value!) < 20 ? 3 : 2)}{t.unit ?? ""}</b>}
      {na ? <span className="gt-chg small muted">{t.note ?? "UNAVAILABLE"}</span>
        : <span className="gt-chg">{t.chg == null ? "—" : `${t.chg >= 0 ? "▲ +" : "▼ "}${fmt(t.chg, 2)}%`}</span>}
      {!na && t.spark && t.spark.length > 1 && <Spark pts={t.spark} w={70} h={16} />}
    </div>
  );
}

function useIndia(): Tile[] {
  const { data: q } = usePoll<any>("/api/dhan/quotes", 60000);
  const { data: ix } = usePoll<any>("/api/indices", 5000);
  const { data: mk } = usePoll<any>("/api/market", 5000);
  const live = (name: string) => (ix?.rows ?? []).find((r: any) => r.name === name && r.status === "OK");
  const spot = (u: string) => (mk?.quotes ?? []).find((x: any) => x.instrument_id === `NSE_IDX_${u}`);
  const one = (key: string, name: string): Tile => {
    const r = q?.rows?.[key];
    const l = live(key);
    const s = spot(key);
    const sim = mk?.features?.[key]?.provenance === "SYNTHETIC";
    if (r?.last != null) return { key, name, value: r.last, chg: r.change_pct, src: `DhanHQ quote (${q.status === "SAVED" ? "saved" : q.market_open ? "REST snapshot" : "last close"})`, home: true };
    if (l) return { key, name, value: l.ltp, chg: l.change_pct, src: "DhanHQ live feed", home: true };
    if (s && !sim) return { key, name, value: s.ltp, chg: null, src: "DhanHQ live feed (this session)", home: true };
    return { key, name, value: null, src: "DhanHQ", note: q?.status === "NOT CONFIGURED" ? "no DhanHQ token" : sim ? "simulated session" : "not fetched", home: true };
  };
  return [one("NIFTY", "NIFTY 50"), one("BANKNIFTY", "BANK NIFTY"), one("SENSEX", "SENSEX"), one("INDIAVIX", "INDIA VIX")];
}

export function GlobalStrip({ tabs = true, noIndices = false }: { tabs?: boolean; noIndices?: boolean }) {
  const [tab, setTab] = useState<Tab>(noIndices ? "Futures" : "Indices");
  const shownTabs = noIndices ? TABS.filter((t) => t !== "Indices") : TABS;
  const { data } = usePoll<any>("/api/context/markets", 15000);
  const { data: bd } = usePoll<any>("/api/board/markets", 30000);
  const india = useIndia();
  const ex = useExStates();
  const rows: any[] = data?.markets ?? [];
  const y = (sym: string): Tile => {
    const r = rows.find((x) => x.symbol === sym);
    return { key: sym, name: SHORT[sym] ?? r?.label ?? sym, value: r?.value ?? null, chg: r?.change_pct ?? null, spark: r?.spark,
             src: `Yahoo Finance · ${r?.stated_delay ?? "delay not stated"}`, note: r?.value == null ? (r?.reason ?? "not fetched yet") : undefined,
             unit: sym === "^TNX" ? "%" : "", tz: IDX_TZ[sym] };
  };
  const dh = (list: any[] | undefined, sym: string, name: string): Tile => {
    const r = (list ?? []).find((x) => x.symbol === sym);
    return { key: "dh:" + sym, name, value: r?.ltp ?? null, chg: r?.change_pct ?? null, src: `DhanHQ ${r?.contract ?? sym} (nearest future)`,
             note: r?.ltp == null ? (bd?.available === false ? "DhanHQ segments not in this session" : "not in this session") : undefined, home: true };
  };
  let tiles: Tile[] = [];
  if (tab === "Indices") {
    // Manoj (7 Dec): each tile is one market, east to west: exchange code and local time on top, the index below.
    const byCode: Record<string, Tile[]> = {
      SYD: [y("^AXJO")], TYO: [y("^N225")], SEL: [y("^KS11")], SHA: [y("000001.SS")], HKG: [y("^HSI")], SGP: [y("^STI")],
      GIFT: [{ key: "gift", name: "GIFT NIFTY", value: null, src: "", note: "no permitted source" }],
      IST: india, FRA: [y("^GDAXI")], PAR: [y("^FCHI")], LON: [y("^FTSE")],
      NY: [y("^DJI"), y("^GSPC"), y("^IXIC")], CHI: [{ ...y("ES=F"), name: "S&P 500 FUT" }],
    };
    tiles = [...EXCHANGES].sort((a, b) => utcOffsetMin(b.tz, ex.now) - utcOffsetMin(a.tz, ex.now)).flatMap((e) => {
      const st = ex.of(e);
      return (byCode[e.code] ?? []).map((t) => ({ ...t, clock: { code: e.code, time: st.local, state: st.state, title: `${hoursText(e, ex.now)} ${st.label ?? ""}` } }));
    });
  } else if (tab === "Futures") tiles = ["ES=F", "NQ=F", "YM=F", "^VIX"].map(y);
  else if (tab === "Currencies") tiles = [dh(bd?.fx, "USDINR", "USDINR FUT"), y("INR=X"), y("DX-Y.NYB"), y("EURUSD=X"), y("JPY=X"), dh(bd?.fx, "EURINR", "EURINR FUT")];
  else if (tab === "Commodities") tiles = [dh(bd?.mcx, "GOLD", "MCX GOLD"), dh(bd?.mcx, "CRUDEOIL", "MCX CRUDE"), dh(bd?.mcx, "SILVER", "MCX SILVER"), y("GC=F"), y("BZ=F"), y("CL=F"), y("SI=F"), y("NG=F")];
  else if (tab === "Bonds") {
    const fy = (data?.yields ?? []).map((r: any): Tile => ({ key: r.series, name: r.label.replace("US ", "US ").replace(" Treasury yield", ""), value: r.value ?? null,
      chg: null, unit: "%", src: `FRED ${r.series} (daily)`, note: r.value == null ? (r.reason ?? "UNAVAILABLE") : `${r.date}, ${r.change_bp != null ? (r.change_bp >= 0 ? "+" : "") + r.change_bp + " bp" : ""}` }));
    tiles = [y("^TNX"), ...fy, { key: "inbond", name: "INDIA 10Y", value: null, src: "", note: "no permitted source (not a DhanHQ segment)" }];
  } else tiles = [y("BTC-USD")];
  return (
    <Card title={noIndices ? "Global futures, currencies, commodities, bonds and crypto" : "Global markets"} right={<Badge kind="warn">CONTEXT ONLY</Badge>} className="gstrip-card">
      {tabs && <div className="seg sm gtabs" role="tablist">{shownTabs.map((t) => <button key={t} role="tab" aria-selected={tab === t} className={tab === t ? "on" : ""} onClick={() => setTab(t)}>{t}</button>)}</div>}
      {!data ? <Empty>Loading…</Empty> : <div className="gstrip">{tiles.map((t) => <StripTile key={t.key} t={t} />)}</div>}
      <p className="small muted">{tab === "Indices" ? "Markets run east to west: each tile shows the exchange, its local time and state, then the index. India from DhanHQ; NSE state from the app's session engine, other exchanges regular hours only (their holidays are not loaded). " : ""}
        Change is against the previous close. Yahoo Finance is delayed and for personal information only; DhanHQ futures are the nearest contract. Never used by the regime, strategy or risk engines.</p>
    </Card>
  );
}

/* ---------- event radar ---------- */
const flag: Record<string, string> = { IN: "IN", US: "US", EA: "EU", GB: "UK", JP: "JP", CN: "CN" };
export function EventRadar({ limit = 6, compact }: { limit?: number; compact?: boolean }) {
  const now = useNow(30000);
  const { data } = usePoll<any>("/api/context/radar", 60000);
  const items: any[] = (data?.items ?? []).filter((e: any) => (e.at_ms ?? 0) + 86400000 > now.getTime()).slice(0, limit);
  return (
    <Card title="Economic event radar">
      {!data ? <Empty>Loading…</Empty> : !items.length ? <Empty>No scheduled events in the next 30 days in the calendar file.</Empty> :
        <div className="radar">{items.map((e, i) => {
          const left = Math.round(((e.at_ms ?? 0) - now.getTime()) / 60000);
          const soon = left > 0 && left < 24 * 60;
          return (
            <div key={i} className={`rd ${e.kind} ${left <= 0 ? "live" : soon ? "soon" : ""}`} title={`${e.title}\n${e.date}${e.end && e.end !== e.date ? " to " + e.end : ""} · ${e.time_note}\nSource: ${e.source ?? "—"}`}>
              <span className="rd-c">{flag[e.country] ?? e.country} · {e.category}</span>
              <span className="rd-t">{e.title}</span>
              <b className="rd-n">{left <= 0 ? (e.status === "TODAY" ? "TODAY" : "started") : dur(left)}</b>
              <span className="rd-d small muted">{new Date(e.date + "T00:00:00").toLocaleDateString("en-IN", { day: "2-digit", month: "short" })}{/\(.*IST\)/.test(e.time_note ?? "") ? " · " + (e.time_note.split("(")[1] ?? "").replace(")", "") : " · time not published"}</span>
            </div>);
        })}</div>}
      <p className="small muted">{compact ? "Official schedules and the option expiry in use. Hover an event for its source." : `${data?.rule ?? ""} Expected (consensus) values: no free permitted source.`}</p>
    </Card>
  );
}

/* ---------- cross-asset correlation ---------- */
const BK: Record<string, string> = { "Strong positive": "sp", Positive: "p", Neutral: "n", Negative: "ng", "Strong negative": "sn", "NOT COMPUTED": "na" };
export function CorrelationPanel() {
  const { data } = usePoll<any>("/api/context/correlation", 300000);
  const rows: any[] = data?.rows ?? [];
  return (
    <Card title={`Global correlations · ${data?.base ?? "NIFTY 50"} vs`} right={<Badge kind="info">DERIVED · {data?.days ?? 60} days</Badge>}>
      {!data ? <Empty>Loading…</Empty> : data.error ? <Empty>{data.error}</Empty> : !rows.length ? <Empty>Daily closes not fetched yet (Yahoo, every 6 hours).</Empty> :
        <div className="corr">{rows.map((r) => {
          const lead = /^(ES=F|DX-Y|\^TNX|\^VIX|BZ=F|GC=F|BTC)/.test(r.symbol);
          const v = r.status !== "DERIVED" ? null : (lead ? r.lead : r.same_day);
          const x = v?.r;
          return (
            <div key={r.symbol} className={`crow ${BK[v?.bucket ?? "NOT COMPUTED"]}`} title={r.status !== "DERIVED" ? r.reason : `Same day r = ${r.same_day.r ?? "—"} (${r.same_day.pairs} days) · previous-day lead r = ${r.lead.r ?? "—"} (${r.lead.pairs} days), ${r.lead.from} to ${r.lead.to}`}>
              <span className="c-l">{r.label}{lead ? <small className="muted"> (prev. day)</small> : null}</span>
              <span className="c-bar"><i style={{ left: x == null ? "50%" : x >= 0 ? "50%" : `${50 + x * 50}%`, width: x == null ? 0 : `${Math.abs(x) * 50}%` }} /></span>
              <b className="c-v">{x == null ? "—" : (x >= 0 ? "+" : "") + x.toFixed(2)}</b>
              <span className="c-b small">{v?.bucket ?? r.status}</span>
            </div>);
        })}</div>}
      <p className="small muted">{data?.method} {data?.buckets}.</p>
    </Card>
  );
}

/* ---------- institutional flow: slots kept, no permitted source yet ---------- */
const FLOWS = ["FII cash", "DII cash", "FII index futures", "FII stock futures", "FII index options", "FII stock options", "Bulk / block deals", "Dark pool proxy"];
export function FlowPanel() {
  return (
    <Card title="Institutional flow (today)" right={<Badge kind="bad">UNAVAILABLE</Badge>}>
      <div className="flow">{FLOWS.map((f) => (
        <div key={f} className="frow na"><span>{f}</span><b>{f === "Dark pool proxy" ? "NOT IMPLEMENTED" : "UNAVAILABLE"}</b><span className="small muted">{f === "Dark pool proxy" ? "removed (QEA-MSH-001 14.2): bulk/block deals are not dark-pool trading" : f.startsWith("Bulk") ? "RESTRICTED source (NSE terms)" : "no permitted source"}</span></div>))}</div>
      <p className="small muted">FII/DII and participant-wise derivatives data are published by NSE after the close, but NSE's website terms bar automated collection, and DhanHQ does not provide them. They stay UNAVAILABLE until an approved source exists (for example a daily file you download from NSE and import, or a licensed feed). No numbers are shown in their place.</p>
    </Card>
  );
}

/* ---------- market health: six categorical tiles from the KPI contract ---------- */
export function MarketHealth({ focus, go }: { focus: string; go?: any }) {
  return (
    <Card title={`Market health · ${focus === "BANKNIFTY" ? "BANK NIFTY" : "NIFTY 50"}`} className="kpanel">
      <KpiGrid scope="panel:health" focus={focus} go={go} />
      <p className="small muted">Trend, structure (regime), breadth, news tone, volatility and liquidity, each from the app's own engines or sources. Labels, not 0–100 scores: no calibrated health score exists.</p>
    </Card>
  );
}

/* ---------- sector heatmap (DhanHQ sector indices) ---------- */
export function SectorHeatmap() {
  const { data: ix } = usePoll<any>("/api/indices", 5000);
  const { data: q } = usePoll<any>("/api/dhan/quotes", 60000);
  const rows = (ix?.rows ?? []).filter((r: any) => r.group === "Sector").map((r: any) => {
    const x = q?.rows?.[r.name];
    if (r.status === "OK" && r.change_pct != null) return { ...r, chg: r.change_pct, src: "live feed, change since session start" };
    if (x?.change_pct != null) return { ...r, chg: x.change_pct, src: `DhanHQ quote, change vs previous close${q.status === "SAVED" ? " (saved)" : ""}` };
    return { ...r, chg: null, src: r.reason };
  });
  const any = rows.some((r: any) => r.chg != null);
  const heat = (c: number | null) => {
    if (c == null) return {};
    const a = Math.min(1, Math.abs(c) / 2);
    return { background: `color-mix(in srgb, ${c >= 0 ? "#22a06b" : "#d4553f"} ${Math.round(18 + a * 62)}%, var(--panel))` };
  };
  return (
    <Card title="Sector heatmap · NSE sector indices" right={<Badge kind="info">DhanHQ</Badge>}>
      {!ix ? <Empty>Loading…</Empty> : <div className="sheat">{rows.map((r: any) => (
        <div key={r.name} className={`sh ${r.chg == null ? "na" : ""}`} style={heat(r.chg)} title={`${r.label}: ${r.src ?? ""}`}>
          <span>{r.label.replace(/^NIFTY /i, "")}</span><b>{r.chg == null ? "N/A" : `${r.chg >= 0 ? "+" : ""}${fmt(r.chg, 2)}%`}</b>
        </div>))}</div>}
      {!any && <p className="small muted">No sector prices in this session. They come from the DhanHQ live feed (run.bat option 2) or the DhanHQ quote API once the token is saved.</p>}
    </Card>
  );
}

/* ---------- Indian index row ---------- */
export function IndiaIndexRow() {
  const india = useIndia();
  const { data: ix } = usePoll<any>("/api/indices", 5000);
  const { data: q } = usePoll<any>("/api/dhan/quotes", 60000);
  const extra = ["FINNIFTY", "MIDCPNIFTY"].map((k): Tile => {
    const r = (ix?.rows ?? []).find((x: any) => x.name === k);
    const x = q?.rows?.[k];
    if (r?.status === "OK") return { key: k, name: r.label, value: r.ltp, chg: r.change_pct, src: "DhanHQ live feed", home: true };
    if (x?.last != null) return { key: k, name: k, value: x.last, chg: x.change_pct, src: "DhanHQ quote", home: true };
    return { key: k, name: k, value: null, src: "DhanHQ", note: r?.reason ?? "not fetched", home: true };
  });
  const all = [india[0], india[1], ...extra, india[2], india[3]];
  return <Card title="Indian indices" right={<Badge kind="info">DhanHQ</Badge>}><div className="gstrip">{all.map((t) => <StripTile key={t.key} t={t} />)}</div></Card>;
}

/* ---------- Global market timezone dashboard (Manoj, 7 Dec) ----------
 * One panel, WEST to EAST: Americas | Europe | India (centre) | Asia | Oceania. Each column is one exchange:
 * city, local time and state on top, its indices below. Layer 3 is a regional influence score.
 * Display only: never used by the regime, strategy or risk engines. */
type FlowRow = Tile & { inScore: boolean };
type Region = { name: string; sub: string; codes: string[]; home?: boolean };
const REGIONS: Region[] = [
  { name: "Americas", sub: "past influence", codes: ["NY"] },
  { name: "Europe", sub: "past influence", codes: ["LON", "FRA", "PAR"] },
  { name: "India", sub: "current focus", codes: ["GIFT", "IST"], home: true },
  { name: "Asia", sub: "next influence", codes: ["SHA", "HKG", "SGP", "TYO", "SEL"] },
  { name: "Oceania", sub: "next influence", codes: ["SYD"] },
];
/** Influence score: average % change of the region's equity indices x 50, capped at +/-100. */
export const SCORE_K = 50;
export const influence = (pcts: number[]) => pcts.length ? Math.max(-100, Math.min(100, Math.round(pcts.reduce((a, b) => a + b, 0) / pcts.length * SCORE_K))) : null;
export const tone5 = (score: number | null) => score == null ? "na" : score >= 50 ? "s-bull" : score >= 15 ? "bull" : score > -15 ? "neutral" : score > -50 ? "bear" : "s-bear";
const TONE_TEXT: Record<string, string> = { "s-bull": "Strong bull", bull: "Bull", neutral: "Neutral", bear: "Bear", "s-bear": "Strong bear", na: "No data" };

export function GlobalFlow() {
  const ex = useExStates();
  const { data } = usePoll<any>("/api/context/markets", 15000);
  const { data: bd } = usePoll<any>("/api/board/markets", 30000);
  const { data: ix } = usePoll<any>("/api/indices", 5000);
  const { data: q } = usePoll<any>("/api/dhan/quotes", 60000);
  const india = useIndia();
  const rows: any[] = data?.markets ?? [];
  const y = (sym: string, name: string, inScore = true): FlowRow => {
    const r = rows.find((x) => x.symbol === sym);
    return { key: sym, name, value: r?.value ?? null, chg: r?.change_pct ?? null, unit: sym === "^TNX" ? "%" : "", spark: r?.spark, inScore,
             src: `Yahoo Finance · ${r?.stated_delay ?? "delay not stated"}`, note: r?.value == null ? (r?.reason ?? (data ? "not in this feed yet" : "loading")) : undefined };
  };
  const na = (key: string, name: string, note: string): FlowRow => ({ key, name, value: null, src: "", note, inScore: false });
  const dhIdx = (k: string, label: string): FlowRow => {
    const r = (ix?.rows ?? []).find((x: any) => x.name === k);
    const x = q?.rows?.[k];
    if (r?.status === "OK") return { key: k, name: label, value: r.ltp, chg: r.change_pct, src: "DhanHQ live feed", home: true, inScore: true };
    if (x?.last != null) return { key: k, name: label, value: x.last, chg: x.change_pct, src: "DhanHQ quote", home: true, inScore: true };
    return { key: k, name: label, value: null, src: "DhanHQ", note: r?.reason ?? "not fetched", home: true, inScore: false };
  };
  const fx = (bd?.fx ?? []).find((x: any) => x.symbol === "USDINR");
  const [nifty, bank, sensex, ivix] = india;
  const byCode: Record<string, FlowRow[]> = {
    NY: [y("^GSPC", "S&P 500"), y("^IXIC", "NASDAQ"), y("^DJI", "DOW"), y("^RUT", "RUSSELL 2000"), y("^VIX", "VIX", false), y("^TNX", "US 10Y", false)],
    LON: [y("^FTSE", "FTSE 100")],
    FRA: [y("^GDAXI", "DAX"), y("^STOXX50E", "EURO STOXX 50")],
    PAR: [y("^FCHI", "CAC 40")],
    GIFT: [na("gift", "GIFT NIFTY", "no permitted source (NSE IX is not a DhanHQ segment)")],
    IST: [{ ...nifty, inScore: nifty.value != null }, { ...bank, inScore: bank.value != null }, dhIdx("FINNIFTY", "FIN NIFTY"), dhIdx("MIDCPNIFTY", "MIDCAP NIFTY"),
          { ...sensex, inScore: sensex.value != null }, { ...ivix, inScore: false },
          fx?.ltp != null ? { key: "usdinr", name: "USDINR FUT", value: fx.ltp, chg: fx.change_pct ?? null, src: `DhanHQ ${fx.contract ?? "USDINR"} (nearest future)`, home: true, inScore: false }
                          : na("usdinr", "USDINR FUT", bd?.available === false ? "DhanHQ currency segment not in this session" : "not in this session"),
          na("in10y", "INDIA 10Y", "no permitted source (not a DhanHQ segment)")],
    SHA: [y("000001.SS", "SHANGHAI")], HKG: [y("^HSI", "HANG SENG")], SGP: [y("^STI", "STI")],
    TYO: [y("^N225", "NIKKEI 225")], SEL: [y("^KS11", "KOSPI")], SYD: [y("^AXJO", "ASX 200")],
  };
  const exBy = Object.fromEntries(EXCHANGES.map((e) => [e.code, e]));
  const regionScore = (codes: string[]) => {
    const p = codes.flatMap((c) => byCode[c] ?? []).filter((r) => r.inScore && r.chg != null).map((r) => r.chg as number);
    return { score: influence(p), n: p.length };
  };
  const scores = [
    { name: "US", ...regionScore(["NY"]) },
    { name: "Europe", ...regionScore(["LON", "FRA", "PAR"]) },
    { name: "India", ...regionScore(["IST"]) },
    { name: "Asia", ...regionScore(["SHA", "HKG", "SGP", "TYO", "SEL", "SYD"]) },
  ];
  const have = scores.filter((s) => s.score != null).map((s) => s.score as number);
  const net = have.length ? Math.round(have.reduce((a, b) => a + b, 0) / have.length) : null;
  const rowTone = (r: FlowRow) => r.value == null ? "na" : !r.inScore || r.chg == null ? "neutral" : tone5(influence([r.chg]));
  return (
    <Card title="Global market timezone dashboard" right={<Badge kind="warn">CONTEXT ONLY</Badge>} className="gflow-card">
      <div className="gf-dir small muted"><span>◀ WEST · past influence</span><b>GLOBAL MARKET FLOW</b><span>future influence · EAST ▶</span></div>
      <div className="gf-ribbon">
        {REGIONS.map((rg) => (
          <section key={rg.name} className={`gf-region ${rg.home ? "home" : ""}`} style={{ flexGrow: rg.codes.length + (rg.home ? 0.3 : 0) + (rg.codes.length === 1 ? 0.15 : 0) }}>
            <header><b>{rg.name}</b><span className="muted">{rg.sub}</span></header>
            <div className="gf-cols">
              {rg.codes.map((c) => {
                const e = exBy[c];
                const st = ex.of(e);
                return (
                  <div key={c} className={`gf-col ${stKind(st.state)} ${c === "IST" ? "ist" : ""}`} title={`${hoursText(e, ex.now)} ${st.label ?? ""}`}>
                    <div className="gf-head">
                      <span className="gf-city">{e.city.toUpperCase()}</span>
                      <span className="gf-time"><b>{st.local}</b> <span className={`gt-st ${stKind(st.state)}`}>{st.state}</span></span>
                      <span className="gf-next small muted">{st.label}</span>
                    </div>
                    {(byCode[c] ?? []).map((r) => (
                      <div key={r.key} className={`gf-row t-${rowTone(r)}`} title={`${r.name} · ${r.src}${r.note ? "\n" + r.note : ""}${r.inScore ? "" : "\nNot in the influence score"}`}>
                        <span className="gf-name">{r.name}</span>
                        {r.value == null ? <span className="gf-val muted small">N/A</span>
                          : <span className="gf-val">{fmt(r.value, Math.abs(r.value) < 20 ? 3 : 2)}{r.unit ?? ""}</span>}
                        <span className="gf-chg">{r.value == null ? <span className="muted">{r.note ?? "UNAVAILABLE"}</span> : r.chg == null ? "—" : `${r.chg >= 0 ? "▲ +" : "▼ "}${fmt(r.chg, 2)}%`}</span>
                      </div>
                    ))}
                  </div>
                );
              })}
            </div>
          </section>
        ))}
      </div>
      <div className="gf-scores">
        <span className="gf-st-title small"><b>Influence score</b><br /><span className="muted">UNCALIBRATED</span></span>
        {[...scores, { name: "Global net", score: net, n: have.length }].map((s) => (
          <div key={s.name} className={`gf-score t-${tone5(s.score)} ${s.name === "Global net" ? "net" : ""}`}
               title={s.name === "Global net" ? "Average of the regional scores that have data" : `${s.n} equity indices with a change today`}>
            <span className="small">{s.name}</span>
            <b>{s.score == null ? "—" : `${s.score > 0 ? "+" : ""}${s.score}`}</b>
            <span className="small">{TONE_TEXT[tone5(s.score)]}</span>
          </div>
        ))}
      </div>
      <p className="small muted">Score = average % change of the region's equity indices × {SCORE_K}, capped at ±100 (Asia includes Sydney; VIX, yields, USDINR and GIFT NIFTY are not scored). Colours: ≥ +50 strong bull, ≥ +15 bull, between neutral, ≤ −15 bear, ≤ −50 strong bear. UNCALIBRATED and CONTEXT ONLY: never used by the regime, strategy or risk engines. India from DhanHQ; others Yahoo Finance (delayed, personal information only). Local times from your browser's time-zone database; NSE state from the app's session engine, other exchanges regular hours only (their holidays are not loaded).</p>
    </Card>
  );
}

/** Top of the Executive Overview: the global market timezone dashboard and the event radar below. */
export function GlobalTop() {
  return <div className="gtop"><GlobalFlow /><EventRadar limit={6} compact /></div>;
}
