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

export function MarketClocks({ compact }: { compact?: boolean }) {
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
  return (
    <Card title="Market clocks · west to east" right={<span className="small muted">local time</span>}>
      <div className={`clocks ${compact ? "compact" : ""}`}>
        {eastToWest(EXCHANGES).map((ex) => {
          const s = ex.code === "IST" ? nseState(exState(ex, now, nseHoliday)) : exState(ex, now, nseHoliday);
          const label = s.label;
          return (
            <div key={ex.code} className={`clock ${stKind(s.state)} ${ex.code === "IST" ? "home" : ""}`} title={`${ex.city} · ${ex.exch} · ${offText(utcOffsetMin(ex.tz, now))}. Regular hours ${ex.sess.map(([a, b]) => `${String(Math.floor(a / 60)).padStart(2, "0")}:${String(a % 60).padStart(2, "0")}–${String(Math.floor(b / 60)).padStart(2, "0")}:${String(b % 60).padStart(2, "0")}`).join(", ")} local.`}>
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

type Tile = { key: string; name: string; value?: number | null; chg?: number | null; unit?: string; spark?: number[]; src: string; note?: string; home?: boolean; tz?: string };

function StripTile({ t }: { t: Tile }) {
  const na = t.value == null;
  const tone = na ? "na" : (t.chg ?? 0) > 0.05 ? "up" : (t.chg ?? 0) < -0.05 ? "down" : "flat";
  return (
    <div className={`gtile ${tone} ${t.home ? "home" : ""}`} title={`${t.name} · ${t.src}${t.note ? "\n" + t.note : ""}`}>
      <span className="gt-name">{t.name}</span>
      {na ? <span className="gt-val muted">N/A</span> : <b className="gt-val">{fmt(t.value, Math.abs(t.value!) < 20 ? 3 : 2)}{t.unit ?? ""}</b>}
      {na ? <span className="gt-chg small muted">{t.note ?? "UNAVAILABLE"}</span>
        : <span className="gt-chg">{t.chg == null ? "—" : `${t.chg >= 0 ? "▲ +" : "▼ "}${fmt(t.chg, 2)}%`}</span>}
      {!na && t.spark && t.spark.length > 1 && <Spark pts={t.spark} w={70} h={16} />}
    </div>
  );
}

const ZONE: Record<string, string> = {
  "America/New_York": "New York", "Europe/London": "London", "Europe/Paris": "Paris", "Europe/Berlin": "Frankfurt",
  "Asia/Kolkata": "Mumbai", "Asia/Singapore": "Singapore", "Asia/Hong_Kong": "Hong Kong", "Asia/Shanghai": "Shanghai",
  "Asia/Seoul": "Seoul", "Asia/Tokyo": "Tokyo", "Australia/Sydney": "Sydney",
};
const EX_BY_TZ: Record<string, string> = { "America/New_York": "NY", "Europe/London": "LON", "Europe/Berlin": "FRA", "Europe/Paris": "PAR", "Asia/Kolkata": "IST",
  "Asia/Seoul": "SEL", "Asia/Shanghai": "SHA",
  "Asia/Singapore": "SGP", "Asia/Hong_Kong": "HKG", "Asia/Tokyo": "TYO", "Australia/Sydney": "SYD" };

/** Index tiles grouped by UTC offset, west to east, with the cities, local time and offset above each group.
 * Cities that share an offset now (Frankfurt/Paris, Hong Kong/Shanghai/Singapore, Tokyo/Seoul) share one header,
 * so the whole world fits on one row; each city's exchange state is listed in the header. */
function ZoneStrip({ tiles }: { tiles: Tile[] }) {
  const now = useNow(1000);
  const groups: { off: number; tzs: string[]; tiles: Tile[] }[] = [];
  tiles.forEach((t) => {
    const tz = t.tz ?? "UTC";
    const off = utcOffsetMin(tz, now);
    const g = groups[groups.length - 1];
    if (g && g.off === off) { g.tiles.push(t); if (!g.tzs.includes(tz)) g.tzs.push(tz); }
    else groups.push({ off, tzs: [tz], tiles: [t] });
  });
  return (
    <div className="gzones">{groups.map((g) => {
      const sts = g.tzs.map((tz) => { const ex = EXCHANGES.find((e) => e.code === EX_BY_TZ[tz]); return { tz, ex, st: ex ? exState(ex, now) : null }; });
      const kinds = sts.map((x) => (x.st ? stKind(x.st.state) : "")).filter(Boolean);
      const tint = kinds.includes("open") ? "open" : kinds.find((k) => k === "pre" || k === "lunch") ?? "";
      const states = [...new Set(sts.map((x) => x.st?.state).filter(Boolean))];
      const stText = states.length <= 1 ? (states[0] ?? "") : sts.filter((x) => x.st).map((x) => `${x.ex!.exch} ${x.st!.state}`).join(" · ");
      return (
        <div key={g.off} className={`gzone ${g.tzs.includes("Asia/Kolkata") ? "home" : ""}`} style={{ flexGrow: g.tiles.length }}>
          <div className={`gz-head ${tint}`} title={sts.map((x) => `${x.tz}${x.st ? ` · ${x.ex!.exch} ${x.st.state}, ${x.st.label}` : ""}`).join("\n")}>
            <b>{g.tzs.map((tz) => ZONE[tz] ?? tz).join(" · ")}</b><span className="mono">{partsIn(g.tzs[0], now).hhmm}</span>
            <span className="small">{offText(g.off)}</span>{stText && <span className="small gz-st">{stText}</span>}
          </div>
          <div className="gz-tiles">{g.tiles.map((t) => <StripTile key={t.key} t={t} />)}</div>
        </div>);
    })}</div>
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

export function GlobalStrip({ tabs = true }: { tabs?: boolean }) {
  const [tab, setTab] = useState<Tab>("Indices");
  const { data } = usePoll<any>("/api/context/markets", 15000);
  const { data: bd } = usePoll<any>("/api/board/markets", 30000);
  const india = useIndia();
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
    const glob = Object.keys(IDX_TZ).filter((s) => s !== "^NDX").map(y);
    const ordered = [...glob.map((t) => ({ ...t, off: utcOffsetMin(t.tz!) })), ...india.map((t) => ({ ...t, tz: "Asia/Kolkata", off: utcOffsetMin("Asia/Kolkata") }))]
      .sort((a, b) => a.off - b.off);
    tiles = ordered;
  } else if (tab === "Futures") tiles = ["ES=F", "NQ=F", "YM=F", "^VIX"].map(y);
  else if (tab === "Currencies") tiles = [dh(bd?.fx, "USDINR", "USDINR FUT"), y("INR=X"), y("DX-Y.NYB"), y("EURUSD=X"), y("JPY=X"), dh(bd?.fx, "EURINR", "EURINR FUT")];
  else if (tab === "Commodities") tiles = [dh(bd?.mcx, "GOLD", "MCX GOLD"), dh(bd?.mcx, "CRUDEOIL", "MCX CRUDE"), dh(bd?.mcx, "SILVER", "MCX SILVER"), y("GC=F"), y("BZ=F"), y("CL=F"), y("SI=F"), y("NG=F")];
  else if (tab === "Bonds") {
    const fy = (data?.yields ?? []).map((r: any): Tile => ({ key: r.series, name: r.label.replace("US ", "US ").replace(" Treasury yield", ""), value: r.value ?? null,
      chg: null, unit: "%", src: `FRED ${r.series} (daily)`, note: r.value == null ? (r.reason ?? "UNAVAILABLE") : `${r.date}, ${r.change_bp != null ? (r.change_bp >= 0 ? "+" : "") + r.change_bp + " bp" : ""}` }));
    tiles = [y("^TNX"), ...fy, { key: "inbond", name: "INDIA 10Y", value: null, src: "", note: "no permitted source (not a DhanHQ segment)" }];
  } else tiles = [y("BTC-USD")];
  return (
    <Card title="Global markets" right={<Badge kind="warn">CONTEXT ONLY</Badge>} className="gstrip-card">
      {tabs && <div className="seg sm gtabs" role="tablist">{TABS.map((t) => <button key={t} role="tab" aria-selected={tab === t} className={tab === t ? "on" : ""} onClick={() => setTab(t)}>{t}</button>)}</div>}
      {!data ? <Empty>Loading…</Empty> : tab === "Indices" ? <ZoneStrip tiles={tiles} /> : <div className="gstrip">{tiles.map((t) => <StripTile key={t.key} t={t} />)}</div>}
      <p className="small muted">{tab === "Indices" ? "Grouped by UTC offset, west on the left and east on the right (New York first, Sydney last; on a narrow screen the row wraps and continues on the next line). Above each group: the cities in that zone, the exchange state, the current UTC offset (daylight saving from your browser's time-zone database) and the local time now. India from DhanHQ. " : ""}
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
    <Card title="Economic event radar" right={<span className="small muted">official schedules</span>}>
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

/** Top of the Executive Overview: global markets, market clocks and the event radar side by side. */
export function GlobalTop() {
  return <div className="gtop"><GlobalStrip /><MarketClocks compact /><EventRadar limit={4} compact /></div>;
}
