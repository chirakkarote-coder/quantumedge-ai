/* Data Library: market status, every saved DhanHQ data set as CSV, fetching history from
 * DhanHQ, and replaying any recorded day. Display and research only. */
import React, { useState } from "react";
import { fmt, post, usePoll } from "./api";
import { LineChart, timeFmt } from "./charts";
import { Badge, Card, Empty, Table, Tile } from "./ui";
import { SortTable } from "./board";

const errText = (e: any) => String(e?.message || e).replace(/^\d+ /, "").replace(/^\{"detail":"(.*)"\}$/, "$1");
const IST_OPTS: Intl.DateTimeFormatOptions = { timeZone: "Asia/Kolkata" };
const dayName = (d: string) => new Date(`${d}T12:00:00+05:30`).toLocaleDateString("en-IN", { ...IST_OPTS, weekday: "short", day: "2-digit", month: "short", year: "numeric" });
const at = (iso?: string) => (iso ? new Date(iso).toLocaleString("en-IN", { ...IST_OPTS, weekday: "short", day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit", hour12: false }) : "—");
const size = (b: number) => (b > 1e6 ? `${fmt(b / 1e6, 1)} MB` : `${fmt(b / 1e3, 0)} KB`);
const dl = (path: string) => `/api/datalib/file?path=${encodeURIComponent(path)}`;
const todayIst = () => new Date().toLocaleDateString("en-CA", IST_OPTS);
const daysAgo = (n: number) => new Date(Date.now() - n * 864e5).toLocaleDateString("en-CA", IST_OPTS);

/* ---------- top panel ---------- */
export function MarketStatusBadge() {
  const { data: m } = usePoll<any>("/api/market_status", 30000);
  if (!m) return null;
  const kind = m.state === "OPEN" ? "ok" : m.state === "PRE-OPEN" ? "warn" : "muted";
  const tail = m.state === "OPEN" ? "till 15:30" : m.next_open ? `opens ${at(m.next_open)}` : "";
  return <Badge kind={kind} title={`${m.reason}. NSE session ${m.session}.${m.note ? " " + m.note : ""}`}>Market {m.state} · {tail}</Badge>;
}

export function MarketStatusCard() {
  const { data: m } = usePoll<any>("/api/market_status", 30000);
  return (
    <Card title="NSE market status">
      {!m ? <Empty>Loading…</Empty> : <div className="tiles four">
        <Tile label="Now" value={m.state} cls={m.state === "OPEN" ? "pos" : m.state === "PRE-OPEN" ? "" : "neg"} sub={m.reason} />
        <Tile label={m.state === "OPEN" ? "Closes" : "Next open"} value={m.state === "OPEN" ? "15:30 IST" : at(m.next_open)} />
        <Tile label="Session" value={m.session} sub="Pre-open 09:00 to 09:15" />
        <Tile label="Holiday list" value={m.calendar_known ? "Loaded" : "Not loaded"} sub={m.note ?? "From NSE's circular (config/nse_holidays.yaml)"} />
      </div>}
    </Card>
  );
}

/* ---------- recorded days: replay and CSV ---------- */
function RecordedDays({ data, reload }: { data: any; reload: () => void }) {
  const [open, setOpen] = useState<string | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const replay = async (session: string, speed: number) => {
    try { await post("/api/run", { mode: "replay", session, speed }); setMsg(`Replay of ${session} started${speed ? ` at ${speed}×` : ", running to the end"}. Every screen now shows that day.`); } catch (e) { setMsg(errText(e)); }
  };
  const exp = async (session?: string) => { try { await post("/api/datalib/export", { session: session ?? null }); setMsg("CSV export started; this list updates when it is done."); setTimeout(reload, 3000); } catch (e) { setMsg(errText(e)); } };
  const rows = data?.sessions ?? [];
  return (
    <Card title="Recorded days" right={<button className="chip" onClick={() => exp()} disabled={!!data?.exporter?.busy}>{data?.exporter?.busy ? `Exporting ${data.exporter.busy}…` : "Export all new days to CSV"}</button>}>
      {msg && <p className="small">{msg}</p>}
      {!rows.length ? <Empty>No recorded days in {data?.data_dir}. Record one with run.bat option 2 (LIVE) during market hours.</Empty> :
        <div className="table-wrap"><table className="dense"><thead><tr><th>Day</th><th>Session</th><th>Data</th><th>CSV copy</th><th>Replay</th><th /></tr></thead><tbody>
          {rows.map((s: any) => (
            <React.Fragment key={s.name}>
              <tr>
                <td>{dayName(s.trading_date)}</td>
                <td className="mono small">{s.name}</td>
                <td>{s.recording ? <Badge kind="ok">RECORDING</Badge> : s.simulated ? <Badge kind="synthetic">SIMULATED</Badge> : s.source === "DHANHQ_HISTORY" ? <Badge kind="warn" title="DhanHQ 1-minute candles with modelled bid/ask">HISTORY</Badge> : s.source === "DHANHQ_HISTORY_INDEX" ? <Badge kind="warn" title="DhanHQ 1-minute index candles only">INDEX HISTORY</Badge> : s.source === "DHANHQ_HISTORY_DAY" ? <Badge kind="warn" title="Both indices merged from DhanHQ history days (modelled bid/ask)">HISTORY DAY</Badge> : <Badge kind="info">DhanHQ</Badge>}</td>
                <td>{s.recording ? <span className="small muted">After the day closes</span> : s.csv ? <><Badge kind={s.csv.current ? "ok" : "warn"}>{s.csv.current ? "SAVED" : "OUT OF DATE"}</Badge> <span className="small muted">{Object.keys(s.csv.files).length} files</span></> : <Badge kind="muted">NOT YET</Badge>}</td>
                <td>{s.replayable && !s.recording ? <><button className="link" onClick={() => replay(s.name, 0)}>To the end</button> · <button className="link" onClick={() => replay(s.name, 60)}>60×</button> · <button className="link" onClick={() => replay(s.name, 1)}>Real time</button></> : "—"}</td>
                <td>{!s.recording && <button className="link" onClick={() => exp(s.name)}>{s.csv ? "Export again" : "Export CSV"}</button>}{s.csv && <> · <button className="link" onClick={() => setOpen(open === s.name ? null : s.name)}>{open === s.name ? "Hide files" : "Files"}</button></>}</td>
              </tr>
              {open === s.name && s.csv && <tr><td colSpan={6}>
                <ul className="small filelist">{Object.entries(s.csv.files).map(([f, n]: any) => <li key={f}><a href={dl(`sessions/${s.csv.folder.split("/").pop()}/${f}`)} download>{f}</a> <span className="muted">({fmt(n, 0)} rows)</span></li>)}
                  <li><a href={dl(`sessions/${s.csv.folder.split("/").pop()}/README.txt`)} download>README.txt</a></li></ul>
                <p className="small muted">Folder: {data.csv_dir}/{s.csv.folder} · exported {at(s.csv.exported)}</p>
              </td></tr>}
            </React.Fragment>))}
        </tbody></table></div>}
      <p className="small muted">Replaying a day sends its recorded DhanHQ data through the whole paper pipeline, so every tab shows that day. Each closed day is also copied to CSV automatically (checked every {Math.round((data?.exporter?.interval_s ?? 300) / 60)} minutes): ticks, 1-minute OHLC, option chain snapshots, depth and the market boards, in {data?.csv_dir}/sessions. Simulated days are marked SIMULATED in every file name.{data?.exporter?.last?.error ? ` Last export error: ${data.exporter.last.error}` : ""}</p>
    </Card>
  );
}

/* ---------- file lists with preview ---------- */
function FileList({ title, files, note, previewCol = "close" }: { title: string; files?: any[]; note: string; previewCol?: string }) {
  const [pv, setPv] = useState<any>(null);
  const show = async (path: string) => {
    try { const r = await fetch(`/api/datalib/preview?path=${encodeURIComponent(path)}&column=${previewCol}`); setPv(await r.json()); } catch { setPv(null); }
  };
  return (
    <Card title={title}>
      {!files?.length ? <Empty>No files yet.</Empty> : <SortTable rows={files} cols={[
        { k: "name", label: "File", r: (f) => <a href={dl(f.path)} download className="mono small">{f.name}</a> },
        { k: "bytes", label: "Size", num: true, r: (f) => size(f.bytes) },
        { k: "modified_ms", label: "Saved", r: (f) => at(new Date(f.modified_ms).toISOString()) },
        { k: "x", label: "", r: (f) => <button className="link" onClick={() => show(f.path)}>Preview</button> },
      ]} />}
      {pv && <div>
        <p className="small"><b>{pv.path}</b> · {fmt(pv.rows, 0)} rows</p>
        {pv.series?.length ? <LineChart series={[{ name: previewCol, color: "#7aa2f7", points: pv.series }]} height={180} xFmt={(v) => `${new Date(v).toLocaleDateString("en-IN", { ...IST_OPTS, day: "2-digit", month: "short" })} ${timeFmt(v)}`} yFmt={(v) => fmt(v, 2)} aria={pv.path} /> : null}
        <div className="table-wrap"><table className="dense"><thead><tr>{pv.header.map((h: string) => <th key={h}>{h}</th>)}</tr></thead>
          <tbody>{pv.head.slice(0, 8).map((r: string[], i: number) => <tr key={i}>{r.map((c, j) => <td key={j} className="small">{c}</td>)}</tr>)}</tbody></table></div>
      </div>}
      <p className="small muted">{note}</p>
    </Card>
  );
}

/* ---------- fetch from DhanHQ ---------- */
/** Type a number of days (10, 30, 100…) instead of picking dates. */
/** 7 Dec 2026: fetch history by period: one day, the week (Mon–Fri) or month that contains a date, or a year. */
function periodRange(kind: string, d: string, endYesterday?: boolean): [string, string] {
  const iso = (x: Date) => x.toISOString().slice(0, 10);
  const t = new Date(`${d}T12:00:00Z`);
  let a = t, b = t;
  if (kind === "week") { const wd = (t.getUTCDay() + 6) % 7; a = new Date(t.getTime() - wd * 864e5); b = new Date(a.getTime() + 4 * 864e5); }
  else if (kind === "month") { a = new Date(Date.UTC(t.getUTCFullYear(), t.getUTCMonth(), 1, 12)); b = new Date(Date.UTC(t.getUTCFullYear(), t.getUTCMonth() + 1, 0, 12)); }
  else if (kind === "year") { a = new Date(Date.UTC(t.getUTCFullYear(), 0, 1, 12)); b = new Date(Date.UTC(t.getUTCFullYear(), 11, 31, 12)); }
  const cap = endYesterday ? daysAgo(1) : todayIst();
  const to = iso(b) > cap ? cap : iso(b);
  return [iso(a) > to ? to : iso(a), to];
}

function PeriodPick({ onSet, endYesterday }: { onSet: (from: string, to: string) => void; endYesterday?: boolean }) {
  const [kind, setKind] = useState("day");
  const [d, setD] = useState(daysAgo(1));
  const apply = (k = kind, x = d) => { const [a, b] = periodRange(k, x, endYesterday); onSet(a, b); };
  return (
    <label title="Pick a period: the day itself, its week (Monday to Friday), its calendar month or year. Dates after yesterday are cut off; weekends and holidays have no data and are skipped.">
      By <select value={kind} onChange={(e) => { setKind(e.target.value); apply(e.target.value); }}>
        <option value="day">day</option><option value="week">week</option><option value="month">month</option><option value="year">year</option>
      </select> of <input type="date" value={d} max={endYesterday ? daysAgo(1) : todayIst()} onChange={(e) => { setD(e.target.value); if (e.target.value) apply(kind, e.target.value); }} />
      <button className="chip" onClick={() => apply()}>Set dates</button>
    </label>
  );
}

function LastDays({ onSet, endYesterday }: { onSet: (from: string, to: string) => void; endYesterday?: boolean }) {
  const [n, setN] = useState("30");
  const apply = () => { const k = Math.max(1, Math.min(1830, Number(n) || 0)); onSet(daysAgo(k), endYesterday ? daysAgo(1) : todayIst()); };
  return (
    <label title="Calendar days back from today (weekends and holidays have no data)">Last <input type="number" min={1} max={1830} value={n} onChange={(e) => setN(e.target.value)} onKeyDown={(e) => e.key === "Enter" && apply()} style={{ width: 70 }} /> days <button className="chip" onClick={apply}>Set dates</button>
      {" "}{[10, 30, 100, 365].map((k) => <button key={k} className="chip" onClick={() => { setN(String(k)); onSet(daysAgo(k), endYesterday ? daysAgo(1) : todayIst()); }}>{k}</button>)}
    </label>
  );
}
function FetchCandles({ data, reload }: { data: any; reload: () => void }) {
  const [q, setQ] = useState("");
  const [found, setFound] = useState<any[]>([]);
  const [items, setItems] = useState<any[]>([]);
  const [iv, setIv] = useState("1");
  const [from, setFrom] = useState(daysAgo(30));
  const [to, setTo] = useState(todayIst());
  const [oi, setOi] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);
  const search = async () => { try { const r = await fetch(`/api/datalib/search?q=${encodeURIComponent(q)}`).then((x) => x.json()); setFound(r.results ?? []); setMsg(r.note ?? null); } catch (e) { setMsg(errText(e)); } };
  const add = (it: any) => setItems((xs) => (xs.some((x) => x.security_id === it.security_id && x.segment === it.segment) ? xs : [...xs, it]));
  const go = async () => { try { await post("/api/datalib/fetch_candles", { items, interval: iv, from_date: from, to_date: to, oi }); setMsg("Fetching; progress is under Fetch jobs."); reload(); } catch (e) { setMsg(errText(e)); } };
  return (
    <Card title="Fetch candles from DhanHQ" right={<Badge kind="info">DhanHQ DATA API</Badge>}>
      <div className="picker">{Object.entries(data?.indices ?? {}).map(([n, sid]: any) => <button key={n} className="chip" onClick={() => add({ name: n, segment: "IDX_I", instrument: "INDEX", security_id: String(sid) })}>+ {n}</button>)}</div>
      <div className="picker">
        <label>Find a stock, future or commodity <input value={q} onChange={(e) => setQ(e.target.value)} onKeyDown={(e) => e.key === "Enter" && search()} placeholder="e.g. RELIANCE, NIFTY, CRUDEOIL" /></label>
        <button className="chip" onClick={search}>Search</button>
      </div>
      {found.length > 0 && <ul className="small filelist">{found.map((f) => <li key={`${f.segment}${f.security_id}`}><button className="link" onClick={() => add(f)}>+ {f.name}</button> <span className="muted">{f.instrument} · {f.segment} · {f.security_id}{f.expiry ? ` · expires ${f.expiry}` : ""}</span></li>)}</ul>}
      <p className="small">Selected: {!items.length ? <span className="muted">none</span> : items.map((it) => <span key={it.security_id + it.segment} className="board-chip">{it.name} <button className="link" onClick={() => setItems(items.filter((x) => x !== it))} aria-label={`Remove ${it.name}`}>✕</button></span>)}</p>
      <div className="picker">
        <label>Candle <select value={iv} onChange={(e) => setIv(e.target.value)}>{(data?.intervals ?? ["1"]).map((x: string) => <option key={x} value={x}>{x === "D" ? "Daily" : `${x} min`}</option>)}</select></label>
        <PeriodPick onSet={(a, b) => { setFrom(a); setTo(b); }} /><LastDays onSet={(a, b) => { setFrom(a); setTo(b); }} />
        <label>From <input type="date" value={from} onChange={(e) => setFrom(e.target.value)} /></label>
        <label>To <input type="date" value={to} onChange={(e) => setTo(e.target.value)} /></label>
        <label><input type="checkbox" checked={oi} onChange={(e) => setOi(e.target.checked)} /> Open interest (futures)</label>
        <button className="chip" onClick={go} disabled={!items.length}>Fetch and save</button>
      </div>
      {msg && <p className="small">{msg}</p>}
      <p className="small muted">For 1-minute index history for internal analysis: press + NIFTY and + BANKNIFTY, Candle 1 min, type the number of days, Fetch and save. 1 minute is DhanHQ's finest interval. Index and stock minute candles go back about 5 years; long ranges are split into 90-day requests automatically (100 days = 2 requests per instrument). Futures minute data exists only for contracts still listed; DhanHQ has no intraday history for expired futures. Files are saved as NAME_SEGMENT_INTERVAL_FROM_to_TO.csv in data/csv/history. Needs the DhanHQ token in .env and the Data API plan.</p>
    </Card>
  );
}

function FetchOptions({ data, reload }: { data: any; reload: () => void }) {
  const names = Object.keys(data?.indices ?? { NIFTY: "13" });
  const [u, setU] = useState("NIFTY");
  const [flag, setFlag] = useState("MONTH");
  const [code, setCode] = useState(1);
  const [n, setN] = useState(2);
  const [sides, setSides] = useState(["CALL", "PUT"]);
  const [iv, setIv] = useState("1");
  const [from, setFrom] = useState(daysAgo(30));
  const [to, setTo] = useState(daysAgo(1));
  const [msg, setMsg] = useState<string | null>(null);
  const toggle = (s: string) => setSides(sides.includes(s) ? sides.filter((x) => x !== s) : [...sides, s]);
  const go = async () => {
    try {
      await post("/api/datalib/fetch_options", { underlying: u, security_id: String(data.indices[u]), instrument: "OPTIDX", expiry_flag: flag, expiry_code: code, strikes: n, sides, interval: iv, from_date: from, to_date: to });
      setMsg("Fetching; progress is under Fetch jobs."); reload();
    } catch (e) { setMsg(errText(e)); }
  };
  return (
    <Card title="Fetch past option prices from DhanHQ" right={<Badge kind="info">DhanHQ DATA API</Badge>}>
      <div className="picker">
        <label>Index <select value={u} onChange={(e) => setU(e.target.value)}>{names.map((x) => <option key={x}>{x}</option>)}</select></label>
        <label>Expiry <select value={flag} onChange={(e) => setFlag(e.target.value)}><option value="MONTH">Monthly</option><option value="WEEK">Weekly</option></select></label>
        <label>Which <select value={code} onChange={(e) => setCode(Number(e.target.value))}><option value={1}>Near</option><option value={2}>Next</option><option value={3}>Far</option></select></label>
        <label>Strikes around ATM <select value={n} onChange={(e) => setN(Number(e.target.value))}>{[0, 1, 2, 3, 5, 10].map((x) => <option key={x} value={x}>±{x}</option>)}</select></label>
        <label><input type="checkbox" checked={sides.includes("CALL")} onChange={() => toggle("CALL")} /> Calls</label>
        <label><input type="checkbox" checked={sides.includes("PUT")} onChange={() => toggle("PUT")} /> Puts</label>
      </div>
      <div className="picker">
        <label>Candle <select value={iv} onChange={(e) => setIv(e.target.value)}>{["1", "5", "15", "25", "60"].map((x) => <option key={x} value={x}>{x} min</option>)}</select></label>
        <label>From <input type="date" value={from} onChange={(e) => setFrom(e.target.value)} /></label>
        <label>To <input type="date" value={to} onChange={(e) => setTo(e.target.value)} /></label>
        <button className="chip" onClick={go} disabled={!sides.length || !data?.indices?.[u]}>Fetch and save</button>
      </div>
      {msg && <p className="small">{msg}</p>}
      <p className="small muted">DhanHQ's expired-options data: minute prices, OI and IV by strike relative to the day's ATM (ATM, ATM+1, …), up to 5 years back. One request per day, strike and side, so ±2 strikes of calls and puts for 20 days is 200 requests (under a minute). Saved in data/csv/options_history.</p>
    </Card>
  );
}

/** Build replayable, backtestable days from DhanHQ history (1-minute candles and expired options). */
function HistoryDays({ reload }: { reload: () => void }) {
  const { data, reload: again } = usePoll<any>("/api/datalib/history_days", 4000);
  const [us, setUs] = useState(["NIFTY", "BANKNIFTY"]);
  const [from, setFrom] = useState(daysAgo(30));
  const [to, setTo] = useState(daysAgo(1));
  const [msg, setMsg] = useState<string | null>(null);
  const toggle = (u: string) => setUs(us.includes(u) ? us.filter((x) => x !== u) : [...us, u]);
  const go = async () => {
    try { await post("/api/datalib/history_days", { underlyings: us, from_date: from, to_date: to }); setMsg("Building; each finished day appears in Recorded days, ready to replay or backtest. Days already built are skipped."); again(); setTimeout(reload, 5000); }
    catch (e) { setMsg(errText(e)); }
  };
  const jobs = data?.jobs ?? [];
  return (
    <Card title="Backtest days from DhanHQ history" right={<Badge kind="warn">MODELLED BID/ASK</Badge>}>
      <div className="picker">
        <label><input type="checkbox" checked={us.includes("NIFTY")} onChange={() => toggle("NIFTY")} /> NIFTY (weekly expiry)</label>
        <label><input type="checkbox" checked={us.includes("BANKNIFTY")} onChange={() => toggle("BANKNIFTY")} /> BANK NIFTY (monthly expiry)</label>
        <PeriodPick endYesterday onSet={(a, b) => { setFrom(a); setTo(b); }} /><LastDays endYesterday onSet={(a, b) => { setFrom(a); setTo(b); }} />
        <label>From <input type="date" value={from} onChange={(e) => setFrom(e.target.value)} /></label>
        <label>To <input type="date" value={to} onChange={(e) => setTo(e.target.value)} /></label>
        <button className="chip" onClick={go} disabled={!us.length}>Build days</button>
      </div>
      {msg && <p className="small">{msg}</p>}
      {jobs.length > 0 && <Table dense cols={[
        { k: "s", label: "Started", r: (j) => at(new Date(j.started * 1000).toISOString()) }, { k: "spec", label: "Days", r: (j) => `${j.spec.underlyings.join(", ")} · ${j.spec.from} to ${j.spec.to}` },
        { k: "st", label: "State", r: (j) => <Badge kind={j.state === "FINISHED" ? "ok" : j.state === "RUNNING" ? "info" : "warn"}>{j.state}</Badge> },
        { k: "p", label: "Progress", r: (j) => <>{j.done} / {j.total}{j.skipped_existing ? <span className="muted small"> ({j.skipped_existing} already built)</span> : null}{j.state === "RUNNING" && j.eta_min ? <span className="muted small"> · about {Math.max(1, Math.round(j.eta_min * (1 - j.done / Math.max(1, j.total))))} min left</span> : null}</> }, { k: "d", label: "Days built", r: (j) => j.sessions.join(", ") || "—" },
        { k: "e", label: "Notes", r: (j) => <span className="small">{[j.error, ...(j.errors ?? []).slice(-3)].filter(Boolean).join(" · ") || "—"}</span> },
      ]} rows={jobs} />}
      <p className="small muted">For each past trading day this fetches the index's 1-minute candles, the expired option prices ATM−10 to ATM+10 (calls and puts, near expiry) and, while the contract is still listed, the near-month futures, then writes a day in the recorder's format. About 45 DhanHQ requests per day and index, at under 5 a second: 30 trading days of both indices take about 25 minutes, 100 days about 1.5 hours. Up to 250 trading days per job; days already built are skipped, so a stopped or failed job can simply be started again. DhanHQ keeps about 5 years of this data (100,000 requests a day allowed). Futures are only available for contracts still listed, so older days have no futures volume/OI. The bid/ask is modelled around each 1-minute close (0.3% near ATM, up to 1% far out), so these days test the rules on real prices but are not as precise as a recorded day. They are labelled HISTORY everywhere.</p>
    </Card>
  );
}

function Jobs({ jobs, reload }: { jobs?: any[]; reload: () => void }) {
  if (!jobs?.length) return null;
  return (
    <Card title="Fetch jobs">
      <SortTable rows={jobs} cols={[
        { k: "kind", label: "What", r: (j) => (j.kind === "CANDLES" ? `Candles · ${j.spec.items.map((i: any) => i.name).join(", ")} · ${j.spec.interval === "D" ? "daily" : j.spec.interval + " min"}` : `Options · ${j.spec.underlying} ${j.spec.expiry_flag.toLowerCase()} · ${j.spec.refs.length} strikes`) },
        { k: "range", label: "Dates", r: (j) => `${j.spec.from} to ${j.spec.to}` },
        { k: "state", label: "State", r: (j) => <Badge kind={j.state === "FINISHED" ? "ok" : j.state === "FAILED" ? "bad" : j.state === "RUNNING" ? "info" : "muted"}>{j.state}</Badge> },
        { k: "done", label: "Requests", num: true, r: (j) => `${j.done} / ${j.total}` },
        { k: "rows", label: "Rows saved", num: true, r: (j) => fmt(j.rows, 0) },
        { k: "x", label: "", r: (j) => (j.state === "RUNNING" ? <button className="link" onClick={() => post(`/api/datalib/jobs/${j.id}/stop`, {}).then(reload)}>Stop</button> : null) },
      ]} />
      {jobs.filter((j) => j.error || j.errors?.length).slice(0, 3).map((j) => <p key={j.id} className="small neg">{j.error ?? ""} {j.errors?.slice(-3).join(" · ")}</p>)}
    </Card>
  );
}

/** Rolling store: the last N days of DhanHQ 1-minute history, topped up on app start and after each close. */
function RollingHistory() {
  const { data: h, reload } = usePoll<any>("/api/datalib/history_auto", 10000);
  const [days, setDays] = useState<string>("");
  const [msg, setMsg] = useState<string | null>(null);
  const save = async (b: any) => { try { await post("/api/datalib/history_auto", b); setMsg(null); reload(); } catch (e) { setMsg(errText(e)); } };
  const now = async () => { try { await post("/api/datalib/history_auto/run", {}); setMsg("Updating now; only missing days are fetched."); setTimeout(reload, 3000); } catch (e) { setMsg(errText(e)); } };
  if (!h) return null;
  return (
    <Card title="Rolling 1-minute history (kept up to date)" right={<Badge kind={h.enabled ? "ok" : "muted"}>{h.enabled ? "AUTO-UPDATE ON" : "OFF"}</Badge>}>
      <div className="picker">
        <label><input type="checkbox" checked={!!h.enabled} onChange={(e) => save({ enabled: e.target.checked })} /> Keep updated</label>
        <label>Window <input type="number" min={1} max={1825} value={days || h.days} onChange={(e) => setDays(e.target.value)} style={{ width: 70 }} /> days</label>
        <button className="chip" onClick={() => save({ days: Number(days || h.days) })}>Save</button>
        {[30, 100, 365].map((k) => <button key={k} className="chip" onClick={() => { setDays(String(k)); save({ days: k }); }}>{k}</button>)}
        <label><input type="checkbox" checked={!!h.backtest_days} onChange={(e) => save({ backtest_days: e.target.checked })} /> Also build backtest days (with options)</label>
        <button className="chip" onClick={now} disabled={h.running}>{h.running ? "Updating…" : "Update now"}</button>
      </div>
      {msg && <p className="small">{msg}</p>}
      <Table dense cols={[
        { k: "underlying", label: "Index" }, { k: "rows", label: "1-minute rows", num: true, r: (f) => fmt(f.rows, 0) },
        { k: "first", label: "From" }, { k: "last", label: "To" },
        { k: "path", label: "File", r: (f) => f.path ? <a href={dl(f.path)}>{f.path.split("/").pop()}</a> : <span className="muted small">not fetched yet</span> },
      ]} rows={h.files ?? []} />
      <p className="small">Last update: {h.last_run ? at(h.last_run) : "not yet"}{h.last_result ? ` · ${h.last_result}` : ""}{(h.notes ?? []).length ? <> · {h.notes.join(" · ")}</> : null}</p>
      <p className="small muted">{h.rule} Default window is one month (30 days); raise it to 100 or 365 for longer studies (DhanHQ keeps about 5 years). Files are in data/csv/history/rolling; backtest days appear in Recorded days, labelled HISTORY.</p>
    </Card>
  );
}

export function DataLibrary() {
  const { data, reload } = usePoll<any>("/api/datalib", 5000);
  return (
    <div className="stack">
      <MarketStatusCard />
      <LiveCard />
      <RollingHistory />
      <RecordedDays data={data} reload={reload} />
      <FetchCandles data={data} reload={reload} />
      <FetchOptions data={data} reload={reload} />
      <HistoryDays reload={reload} />
      <Jobs jobs={data?.jobs} reload={reload} />
      <FileList title="Fetched candles (data/csv/history)" files={data?.history} note="One file per instrument and fetch. Columns: time_ist, epoch_s, open, high, low, close, volume, oi." />
      <FileList title="Fetched option prices (data/csv/options_history)" files={data?.options_history} note="Columns: time_ist, epoch_s, strike_ref (ATM, ATM+1…), type, strike, spot, open, high, low, close, volume, oi, iv." />
      <FileList title="Saved quote snapshots (data/csv/quotes)" files={data?.quotes} previewCol="ltp" note="Every DhanHQ quote snapshot the app fetched, one file per day. When DhanHQ can't be reached, the app shows the newest snapshot saved here, marked SAVED." />
      <p className="small muted">Fetched candles and option prices are CSV files for charts and research. To replay or backtest past days, use "Backtest days from DhanHQ history" above: it turns DhanHQ's history into full days the decision pipeline can run.</p>
    </div>
  );
}

/* ---------- live data status: shown under the safety bar whenever the app is not on live data in market hours ---------- */
export function LiveStrip() {
  const { data: s, reload } = usePoll<any>("/api/live_status", 10000);
  const [msg, setMsg] = useState<string | null>(null);
  const open = ["OPEN", "PRE-OPEN"].includes(s?.market?.state);
  if (!s || s.state === "LIVE" || s.state === "MARKET CLOSED" || (s.state === "DISABLED" && !open)) return null;
  const act = async (path: string) => { try { await post(path, {}); setMsg(null); reload(); } catch (e) { setMsg(errText(e)); } };
  const kind = ["STARTING", "WAITING"].includes(s.state) ? "info" : s.state === "FAILED" && open ? "bad" : "warn";
  return (
    <div className={`livestrip ${kind}`} role={kind === "bad" ? "alert" : "status"}>
      <b>Live DhanHQ data: {s.state}</b>{kind === "bad" && <b> · NO LIVE DATA, SO NO PAPER TRADES TODAY until this is fixed</b>} · {s.reason}
      {s.install_notes?.length > 0 && <span className="small"> · New build: {s.install_notes.join("; ")}</span>}
      {s.state === "RECORDING" && <button className="chip" onClick={() => act("/api/live/follow")}>Follow live</button>}
      {(s.state === "FAILED" || s.state === "ERROR" || (s.state === "WAITING" && !s.recorder_running)) && s.token && <button className="chip" onClick={() => act("/api/live/recorder/start")}>Start recorder</button>}
      {msg && <span className="neg"> {msg}</span>}
    </div>
  );
}

export function LiveCard() {
  const { data: s, reload } = usePoll<any>("/api/live_status", 10000);
  const [msg, setMsg] = useState<string | null>(null);
  const act = async (path: string) => { try { await post(path, {}); setMsg(null); reload(); } catch (e) { setMsg(errText(e)); } };
  return (
    <Card title="Live DhanHQ data" right={s ? <Badge kind={s.state === "LIVE" ? "ok" : ["STARTING", "WAITING"].includes(s.state) ? "info" : s.state === "MARKET CLOSED" ? "muted" : s.state === "FAILED" ? "bad" : "warn"}>{s.state}</Badge> : null}>
      {!s ? <Empty>Loading…</Empty> : <>
        <p className="small">{s.reason}</p>
        <div className="tiles four">
          <Tile label="Token in .env" value={s.token ? "YES" : "NO"} cls={s.token ? "pos" : "neg"} />
          <Tile label="Recorder" value={s.recorder_running ? "RUNNING" : "NOT RUNNING"} sub={s.recorder_started_by_app ? "Started by the app" : ""} />
          <Tile label="Screens" value={s.run?.mode === "live" ? "LIVE" : (s.run?.mode ?? "—").toUpperCase()} sub={s.run?.state} />
          <Tile label="Start attempts today" value={s.attempts_today} sub="At most 3 by itself" />
        </div>
        <div className="picker">
          {s.token && !s.recorder_running && <button className="chip" onClick={() => act("/api/live/recorder/start")}>Start recorder now</button>}
          {s.recorder_running && <button className="chip" onClick={() => act("/api/live/recorder/stop")}>Stop recorder (saves the day)</button>}
          {s.state === "RECORDING" && <button className="chip" onClick={() => act("/api/live/follow")}>Follow live</button>}
        </div>
        {msg && <p className="neg small">{msg}</p>}
        {s.last_error && <p className="neg small">{s.last_error}</p>}
        {s.log_tail?.length > 0 && <details><summary className="small">Recorder log ({s.log})</summary><pre className="logbox small mono">{s.log_tail.join("\n")}</pre></details>}
        <p className="small muted">From 09:00 IST on trading days, if .env has a DhanHQ token, the app starts the DhanHQ recorder (market data only, never orders) and switches the screens to LIVE. The recorder stops by itself at 15:35 and keeps recording if the app window is closed. Set QE_AUTO_LIVE=0 in .env to turn this off.</p>
      </>}
    </Card>
  );
}

/** 7 Dec 2026: how current every source behind the screens is (OK / STALE / OLD DAY / NO DATA). */
export function DataFreshness() {
  const { data: f } = usePoll<any>("/api/freshness", 5000);
  if (!f) return <Card title="Data freshness"><Empty>Loading…</Empty></Card>;
  const kind = (s: string) => s === "OK" ? "ok" : s === "CATCHING UP" || s === "LAST AVAILABLE" ? "info" : s === "OFF" ? "muted" : "warn";
  const ago = (s: number | null) => s == null ? "—" : s < 90 ? `${Math.round(s)} s ago` : s < 5400 ? `${Math.round(s / 60)} min ago` : s < 172800 ? `${Math.round(s / 3600)} h ago` : `${Math.round(s / 86400)} d ago`;
  return (
    <Card title="Data freshness" right={<Badge kind={kind(f.overall)}>{f.overall}</Badge>}>
      <p className="small">Screens now: <b>{f.screens}</b>{f.session_open ? " · market open" : " · market closed"}</p>
      <Table dense cols={[
        { k: "s", label: "Source", r: (r: any) => <b>{r.source}</b> },
        { k: "f", label: "Feeds", r: (r: any) => <span className="small">{r.feeds}</span> },
        { k: "l", label: "Last update (IST)", r: (r: any) => r.last_ist ? String(r.last_ist).replace("T", " ").slice(0, 19) : "—" },
        { k: "a", label: "Age", r: (r: any) => ago(r.age_s) },
        { k: "st", label: "Status", r: (r: any) => <Badge kind={kind(r.status)}>{r.status}</Badge> },
        { k: "n", label: "Note", r: (r: any) => <span className="small muted">{r.note || ""}</span> },
      ]} rows={f.rows} />
      <p className="small muted">{f.rule}</p>
    </Card>
  );
}
