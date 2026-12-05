/* QEA-MSH-001 (5 Dec): market session, holiday calendar and institutional activity views.
 * Display only (decision_use false). The status comes from the backend engine (calendar first, then the
 * versioned schedule); an unverified schedule never shows a green OPEN (spec 6.3). Institutional data has no
 * approved source yet, so every value says UNAVAILABLE or RESTRICTED instead of a number or a zero. */
import React, { useEffect, useState } from "react";
import { post, usePoll } from "./api";
import { Badge, Card, Empty } from "./ui";

function useNow(ms = 1000) {
  const [t, setT] = useState(() => Date.now());
  useEffect(() => { const id = setInterval(() => setT(Date.now()), ms); return () => clearInterval(id); }, [ms]);
  return t;
}

const hms = (s: number | null | undefined) => {
  if (s == null || s < 0) return "—";
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), x = Math.floor(s % 60);
  return h >= 48 ? `${Math.floor(h / 24)}d ${h % 24}h` : `${String(h).padStart(2, "0")}:${String(m).padStart(2, "0")}:${String(x).padStart(2, "0")}`;
};
const istClock = (ms: number) => new Date(ms).toLocaleTimeString("en-GB", { timeZone: "Asia/Kolkata", hour12: false });

/** Badge colour per spec 6.3: green only for a verified OPEN; an unverified OPEN is amber. */
export const stateKind = (s: any) => {
  const d = s?.display ?? "UNKNOWN";
  if (d === "OPEN") return "ok";
  if (d.startsWith("OPEN")) return "warn";
  if (d === "PREOPEN" || d === "AUCTION" || d === "CLOSING") return "info";
  if (d === "UNKNOWN" || d === "SUSPENDED") return "warn";
  return "muted";
};
const short = (s: any) => (s?.display ?? "UNKNOWN").replace(" (schedule not verified)", "*");

/** Seconds left, counted down locally between polls. */
function useCountdown(secs: number | null | undefined, stamp: any) {
  const [base, setBase] = useState<{ at: number; s: number | null }>({ at: Date.now(), s: secs ?? null });
  useEffect(() => { setBase({ at: Date.now(), s: secs ?? null }); }, [secs, stamp]);
  const now = useNow(1000);
  return base.s == null ? null : Math.max(0, base.s - (now - base.at) / 1000);
}

/* ---------- permanent header indicator (6.1) ---------- */
export function MarketStatusRibbon({ onOpen }: { onOpen?: () => void }) {
  const { data } = usePoll<any>("/api/market/status/all", 15000);
  const now = useNow(1000);
  const segs: any[] = data?.segments ?? [];
  const eq = segs.find((s) => s.segment === "NSE_EQUITY_CASH");
  const fo = segs.find((s) => s.segment === "NSE_EQUITY_DERIVATIVES");
  const main = fo ?? eq;
  const toClose = useCountdown(main?.time_to_close_seconds, main?.current_time);
  const toOpen = useCountdown(main?.time_to_open_seconds, main?.current_time);
  if (!data) return null;
  const unverified = segs.some((s) => s.session_schedule_status !== "VERIFIED");
  const tip = segs.map((s) => `${s.segment_name}: ${s.status} · ${s.session_name} · schedule ${s.session_schedule_status} · calendar ${s.calendar_status}`).join("\n")
    + (unverified ? "\n* schedule not verified from an NSE circular yet (Market Status page has the verify button)" : "");
  return (
    <button className="msr" title={tip} onClick={onOpen} aria-label="NSE market status">
      <span className="msr-k">NSE EQ</span><Badge kind={stateKind(eq)}>{short(eq)}</Badge>
      <span className="msr-k">F&amp;O</span><Badge kind={stateKind(fo)}>{short(fo)}</Badge>
      <span className="msr-k">SESSION</span><b>{main?.status ?? "—"}</b>
      {toClose != null ? <><span className="msr-k">CLOSE IN</span><b className="mono">{hms(toClose)}</b></>
        : toOpen != null ? <><span className="msr-k">OPENS IN</span><b className="mono">{hms(toOpen)}</b></> : null}
      <span className="msr-k">IST</span><b className="mono">{istClock(now)}</b>
    </button>
  );
}

/* ---------- expanded Market Status panel (6.2) ---------- */
const Row = ({ k, v, cls }: { k: string; v: React.ReactNode; cls?: string }) => <div className="msp-row"><span>{k}</span><b className={cls}>{v ?? "—"}</b></div>;

export function MarketStatusPanel() {
  const [seg, setSeg] = useState("NSE_EQUITY_DERIVATIVES");
  const { data: s } = usePoll<any>(`/api/market/status?segment=${seg}`, 15000);
  const left = useCountdown(s?.time_to_close_seconds ?? s?.time_to_open_seconds, s?.current_time);
  const segs = [["NSE_EQUITY_DERIVATIVES", "Equity derivatives"], ["NSE_EQUITY_CASH", "Equity cash"], ["NSE_CURRENCY_DERIVATIVES", "Currency"], ["MCX_COMMODITY", "MCX"]];
  return (
    <Card title="NSE market status" right={s ? <Badge kind={stateKind(s)}>{s.display}</Badge> : null}>
      <div className="seg sm" style={{ marginBottom: 8 }}>{segs.map(([k, l]) => <button key={k} className={seg === k ? "on" : ""} onClick={() => setSeg(k)}>{l}</button>)}</div>
      {!s ? <Empty>Loading…</Empty> : <div className="msp">
        <div>
          <Row k="Exchange" v={s.exchange} />
          <Row k="Segment" v={s.segment_name} />
          <Row k="Status" v={s.status} />
          <Row k="Trading day" v={s.is_trading_day == null ? "UNKNOWN" : s.is_trading_day ? "YES" : "NO"} />
          <Row k="Session" v={s.session_name} />
          <Row k="Current time" v={s.current_time?.slice(11, 19) + " IST"} />
          <Row k="Opens at" v={s.open_time} />
          <Row k="Closes at" v={s.close_time ? `${s.close_time}${s.session_schedule_status !== "VERIFIED" ? " (not verified)" : ""}` : "UNKNOWN"} />
          <Row k={s.time_to_close_seconds != null ? "Time remaining" : "Opens in"} v={left == null ? "—" : hms(left)} />
          {s.next_session_open && <Row k="Next session" v={s.next_session_open.replace("T", " ")} />}
        </div>
        <div>
          <Row k="Next holiday" v={s.next_holiday?.name ?? "None loaded"} />
          <Row k="Holiday date" v={s.next_holiday?.date} />
          <Row k="Days remaining" v={s.next_holiday?.days_remaining} />
          <Row k="Calendar status" v={s.calendar_status} cls={s.calendar_status === "VERIFIED" ? "pos" : "warn"} />
          <Row k="Schedule status" v={s.session_schedule_status} cls={s.session_schedule_status === "VERIFIED" ? "pos" : "warn"} />
          <Row k="Schedule from" v={s.schedule_effective_from} />
          {s.expiring_index_close && <Row k="Expiring index close" v={s.expiring_index_close} />}
        </div>
      </div>}
      {s && <p className="small muted">Schedule source: {s.schedule_source ?? "none"}. Calendar first, then clock: a holiday at 10:00 reads HOLIDAY. Where only an unverified schedule decides the answer (for example 15:30 to 15:45 on F&amp;O from 7 Dec) the status is UNKNOWN. Display only; nothing here starts or stops trading.</p>}
    </Card>
  );
}

export function SessionSegments() {
  const { data } = usePoll<any>("/api/market/status/all", 15000);
  return (
    <Card title="All segments">
      {!data ? <Empty>Loading…</Empty> : <table className="tbl">
        <thead><tr><th>Segment</th><th>Status</th><th>Session</th><th>Hours</th><th>Schedule</th><th>Calendar</th></tr></thead>
        <tbody>{data.segments.map((s: any) => <tr key={s.segment}>
          <td>{s.segment_name}</td><td><Badge kind={stateKind(s)}>{s.display}</Badge></td><td>{s.session_name}</td>
          <td>{s.open_time ? `${s.open_time}–${s.close_time ?? "?"}` : "—"}</td>
          <td className={s.session_schedule_status === "VERIFIED" ? "pos" : "warn"}>{s.session_schedule_status}</td><td>{s.calendar_status}</td></tr>)}</tbody>
      </table>}
    </Card>
  );
}

/* ---------- schedule versions with the person's verification ---------- */
export function ScheduleVersions() {
  const { data, reload } = usePoll<any>("/api/market/schedule", 60000);
  const [form, setForm] = useState<any>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const save = async () => {
    try {
      await post("/api/market/verify", form);
      setMsg(`Recorded: ${form.segment} from ${form.effective_from} verified against ${form.circular}.`);
      setForm(null); reload();
    } catch (e: any) { setMsg(String(e.message || e)); }
  };
  const win = (v: any) => ["preopen_order_entry", "preopen_matching", "regular"].filter((k) => v[k]).map((k) => `${k.replace(/_/g, " ")} ${v[k][0]}–${v[k][1] ?? "?"}`).join(" · ");
  return (
    <Card title="Session schedules (versioned)" right={<span className="small muted">config/market_sessions.yaml</span>}>
      {!data ? <Empty>Loading…</Empty> : <table className="tbl">
        <thead><tr><th>Segment</th><th>From</th><th>Windows</th><th>Status</th><th>Source</th><th /></tr></thead>
        <tbody>{data.versions.map((v: any) => <tr key={v.segment + v.effective_from}>
          <td>{v.segment}</td><td>{v.effective_from}</td><td className="small" style={{ whiteSpace: "normal", maxWidth: 320 }}>{win(v)}{v.expiring_index_close ? ` · expiring index ${v.expiring_index_close}` : ""}</td>
          <td className={v.source_status === "VERIFIED" ? "pos" : "warn"}>{v.source_status}{v.circular ? ` · ${v.circular}` : ""}</td>
          <td className="small muted" style={{ whiteSpace: "normal", maxWidth: 300 }}>{v.source}</td>
          <td>{v.source_status !== "VERIFIED" && <button className="ghost sm" onClick={() => setForm({ segment: v.segment, effective_from: v.effective_from, circular: "", verified_by: "" })}>Mark verified</button>}</td>
        </tr>)}</tbody>
      </table>}
      {form && <div className="msp-form">
        <p className="small">Open the NSE circular in your browser and check the times above match it. Then enter its reference. This adds an audit record (who, when, which circular); the schedule file itself is not changed.</p>
        <input placeholder="Circular reference, e.g. NSE/FAOP/12345" value={form.circular} onChange={(e) => setForm({ ...form, circular: e.target.value })} />
        <input placeholder="Your name" value={form.verified_by} onChange={(e) => setForm({ ...form, verified_by: e.target.value })} />
        <button className="sm" disabled={!form.circular.trim()} onClick={save}>Record verification</button>
        <button className="ghost sm" onClick={() => setForm(null)}>Cancel</button>
      </div>}
      {msg && <p className="small">{msg}</p>}
    </Card>
  );
}

export function HolidayCalendar() {
  const { data } = usePoll<any>("/api/market/calendar", 300000);
  return (
    <Card title="NSE trading holidays" right={data ? <span className="small muted">calendar {data.calendar_version ?? "—"}</span> : null}>
      {!data ? <Empty>Loading…</Empty> : <>
        <table className="tbl"><thead><tr><th>Date</th><th>Holiday</th><th>Status</th><th>Source</th></tr></thead>
          <tbody>{data.trading_holidays.map((h: any) => <tr key={h.trading_date}><td>{h.trading_date}</td><td>{h.holiday_name}</td>
            <td className={h.record_status === "VERIFIED" ? "pos" : "warn"}>{h.record_status}</td><td className="small muted">{h.source}</td></tr>)}</tbody></table>
        <p className="small muted">
          {Object.entries(data.years ?? {}).map(([y, v]: any) => `${y}: ${v.record_status}`).join(" · ")}. Clearing holidays: {data.clearing_holidays?.status} ({data.clearing_holidays?.note}){" "}
          {(data.special_sessions ?? []).map((s: any) => `Special session ${s.date} ${s.session_name}: ${s.verification_status}, not active (${s.why})`).join(" ")} {data.rule}
        </p>
      </>}
    </Card>
  );
}

export function SessionEvents() {
  const { data } = usePoll<any>("/api/market/events?limit=30", 30000);
  const ev: any[] = [...(data?.events ?? [])].reverse();
  return (
    <Card title="Session events (audit)" right={<span className="small muted">authority: none</span>}>
      {!ev.length ? <Empty>No session events recorded yet. They are written once per day and segment when the app is running at pre-open, open and close.</Empty>
        : <table className="tbl"><thead><tr><th>When (IST)</th><th>Event</th><th>Segment</th><th>Schedule</th></tr></thead>
          <tbody>{ev.map((e) => <tr key={e.key}><td>{e.at.replace("T", " ").slice(0, 19)}</td><td>{e.event}</td><td>{e.segment}</td><td>{e.schedule_status}</td></tr>)}</tbody></table>}
    </Card>
  );
}

/* ---------- Smart Money / institutional activity (modules K and L) ---------- */
const NA = ({ st }: { st: string }) => <b className={st === "NOT IMPLEMENTED" ? "muted" : "warn"}>{st}</b>;

export function SmartMoneyPanel({ compact }: { compact?: boolean }) {
  const { data } = usePoll<any>("/api/institutional-activity/summary", 300000);
  const src = data?.sources ?? {};
  const bulk = src.BULK?.data_status ?? "UNAVAILABLE", block = src.BLOCK?.data_status ?? "UNAVAILABLE", large = src.LARGE?.data_status ?? "UNAVAILABLE";
  const agg = data?.aggregates;
  const v = (x: any, st: string) => (agg && x != null ? <b>{x}</b> : <NA st={st} />);
  const rows: [string, React.ReactNode][] = [
    ["Bulk deals today", v(agg && agg.bulk_buy_count + agg.bulk_sell_count, bulk)],
    ["Bulk buy transactions", v(agg?.bulk_buy_count, bulk)],
    ["Bulk sell transactions", v(agg?.bulk_sell_count, bulk)],
    ["Block deals today", v(agg && agg.block_buy_count + agg.block_sell_count, block)],
    ["Large deals", v(agg && agg.large_buy_count + agg.large_sell_count, large)],
    ["Reported buy value", v(agg && agg.bulk_buy_value + agg.block_buy_value, bulk)],
    ["Reported sell value", v(agg && agg.bulk_sell_value + agg.block_sell_value, bulk)],
    ["Largest reported buy", v(agg?.largest_buy?.symbol, bulk)],
    ["Largest reported sell", v(agg?.largest_sell?.symbol, bulk)],
    ["FII / DII cash", <NA st={data?.fii_dii?.data_status ?? "UNAVAILABLE"} />],
    ["Dark pool proxy", <NA st="NOT IMPLEMENTED" />],
  ];
  return (
    <Card title="Smart money · institutional activity monitor" right={<Badge kind={data?.data_status === "AVAILABLE" ? "ok" : "bad"}>{data?.data_status ?? "…"}</Badge>}>
      <div className="flow">{rows.map(([k, val]) => <div key={k} className="frow na"><span>{k}</span>{val}</div>)}</div>
      <div className="msp-meta small muted">
        <span>Publication time: UNAVAILABLE</span><span>Coverage: UNAVAILABLE</span>
        <span>Sources: {["BULK", "BLOCK", "LARGE"].map((c) => `${c.toLowerCase()} ${src[c]?.classification ?? "UNAVAILABLE"}`).join(", ")}</span>
      </div>
      {!compact && <p className="small muted">Bulk, block and large deals are published by NSE, but NSE's website terms bar automated collection and restrict use in virtual trading, and DhanHQ does not provide them. So they stay RESTRICTED until you have written permission or a licensed feed (Administration › Market Session lists every source and its status). FII/DII flows are never worked out from deals, and the dark pool proxy is removed because Indian bulk/block deals are not dark-pool trading.</p>}
    </Card>
  );
}

export function DealTables() {
  const cats = [["bulk-deals", "Bulk deals"], ["block-deals", "Block deals"], ["large-deals", "Large deals"]];
  return (
    <div className="grid three">{cats.map(([k, l]) => <DealTable key={k} path={k} label={l} />)}</div>
  );
}

function DealTable({ path, label }: { path: string; label: string }) {
  const { data } = usePoll<any>(`/api/institutional-activity/${path}`, 300000);
  return (
    <Card title={label} right={data ? <Badge kind={data.approved ? "ok" : "bad"}>{data.data_status}</Badge> : null}>
      {!data ? <Empty>Loading…</Empty> : data.approved && data.records.length
        ? <table className="tbl"><thead><tr><th>Date</th><th>Symbol</th><th>Side</th><th>Client</th><th>Qty</th><th>Value</th></tr></thead>
          <tbody>{data.records.map((r: any) => <tr key={r.key}><td>{r.trade_date}</td><td>{r.symbol}</td><td>{r.transaction_side}</td><td>{r.client_name ?? "UNKNOWN"}</td><td>{r.quantity}</td><td>{r.deal_value}</td></tr>)}</tbody></table>
        : <Empty>{data.message ?? "No records."} Source: {data.source_name ?? "none"} ({data.classification}).</Empty>}
    </Card>
  );
}

export function SourceRegister() {
  const { data } = usePoll<any>("/api/institutional-activity/summary", 300000);
  return (
    <Card title="Source access register (QEA-MSH-001 §18)" right={<span className="small muted">config/source_permissions.yaml</span>}>
      {!data ? <Empty>Loading…</Empty> : <table className="tbl"><thead><tr><th>Use</th><th>Source</th><th>Classification</th><th>Status</th></tr></thead>
        <tbody>{Object.entries(data.sources).map(([k, s]: any) => <tr key={k}><td>{k.toLowerCase()} deals</td><td>{s.source_name}</td><td>{s.classification}</td><td className={s.approved ? "pos" : "warn"}>{s.data_status}</td></tr>)}
          <tr><td>FII / DII</td><td>NSE FII/DII statistics</td><td>{data.fii_dii.classification}</td><td className="warn">{data.fii_dii.data_status}</td></tr></tbody></table>}
      <p className="small muted">Holidays and session times: MANUAL_REFERENCE (read from NSE circulars by a person). DhanHQ: OFFICIAL_API, used for prices and chains only. Automated NSE collection is not approved; a row only changes after you have checked the provider's terms.</p>
    </Card>
  );
}
