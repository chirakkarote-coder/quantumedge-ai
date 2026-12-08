import { useEffect, useState } from "react";
import { post, usePoll } from "./api";
import { Badge, Card, Empty, Table } from "./ui";
import type { Go } from "./pages";
import { ReplayTradeAnalysis } from "./replay_analysis";

/* Replay session: any past market day, bar by bar, through every dashboard, ORACLE, the strategy engine
   and paper trading. Days come from DhanHQ recordings (RECORDED) or DhanHQ history (HISTORICAL-RECONSTRUCTED). */

const SPEEDS = [1, 5, 10, 30, 60, 120, 300, 600, 0];
const speedTxt = (s: number) => (s === 0 ? "Max" : `${s}×`);
const errText = (e: any) => String(e?.message || e).replace(/^\d+ /, "").replace(/^\{"detail":"(.*)"\}$/, "$1");
const dayTxt = (d: string, opts: Intl.DateTimeFormatOptions = { weekday: "short", day: "2-digit", month: "short", year: "numeric" }) =>
  new Date(`${d}T12:00:00+05:30`).toLocaleDateString("en-IN", { timeZone: "Asia/Kolkata", ...opts });
const hm = (ms?: number | null) => (ms ? new Date(ms).toLocaleTimeString("en-IN", { timeZone: "Asia/Kolkata", hour12: false, hour: "2-digit", minute: "2-digit" }) : "—");

export function FidelityBadge({ f, title }: { f?: string; title?: string }) {
  if (!f) return null;
  return <Badge kind={f === "RECORDED" ? "ok" : "warn"} title={title ?? (f === "RECORDED"
    ? "Replayed from a DhanHQ recording: real ticks, option chain, bid/ask, depth, OI and Greeks."
    : "Rebuilt from DhanHQ 1-minute history: prices are real exchange prints, bid/ask is MODELLED and Greeks are MODELLED from IV.")}>{f}</Badge>;
}

const STATUS: Record<string, { label: string; cls: string; tip: string }> = {
  RECORDED: { label: "Recorded", cls: "rp-rec", tip: "DhanHQ recording: full fidelity" },
  OPTIONS: { label: "History + options", cls: "rp-opt", tip: "DhanHQ history on disk: index, options (modelled bid/ask), futures where listed" },
  INDEX: { label: "Index only", cls: "rp-idx", tip: "Only index 1-minute history on disk; options can be fetched when you open it" },
  FETCHABLE: { label: "Fetchable", cls: "rp-fetch", tip: "Not on disk: DhanHQ history can be fetched (about 20 s per index)" },
  TOO_OLD: { label: "Too old", cls: "rp-off", tip: "Older than DhanHQ's 5 years of minute data" },
  HOLIDAY: { label: "Holiday", cls: "rp-hol", tip: "NSE trading holiday" },
  WEEKEND: { label: "Weekend", cls: "rp-off", tip: "Weekend" },
  TODAY: { label: "Today", cls: "rp-off", tip: "Today: follow it LIVE instead" },
  FUTURE: { label: "Future", cls: "rp-off", tip: "Not traded yet" },
};
const PICKABLE = new Set(["RECORDED", "OPTIONS", "INDEX", "FETCHABLE"]);

/** Play / pause / step / speed / jump buttons for the open replay. */
export function ReplayControls({ s, reload, compact }: { s: any; reload: () => void; compact?: boolean }) {
  const [msg, setMsg] = useState<string | null>(null);
  const [to, setTo] = useState("12:00");
  const act = async (body: any) => {
    try { await post("/api/replay/control", body); setMsg(null); } catch (e) { setMsg(errText(e)); }
    reload();
  };
  const done = ["FINISHED", "STOPPED", "FAILED"].includes(s.state);
  const playing = !s.paused && !done;
  return (
    <span className={`rp-ctl ${compact ? "compact" : ""}`}>
      <button className="ghost sm" onClick={() => act({ action: "restart" })} title="Back to 09:15 (paused)">⏮</button>
      {playing
        ? <button className="sm" onClick={() => act({ action: "pause" })} title="Pause">⏸ Pause</button>
        : <button className="sm" onClick={() => act({ action: "play" })} disabled={done} title={done ? "The day has finished: restart or jump" : "Play"}>▶ Play</button>}
      <button className="ghost sm" onClick={() => act({ action: "step", minutes: 1 })} title="Play one 1-minute bar, then pause">+1 min</button>
      <button className="ghost sm" onClick={() => act({ action: "step", minutes: 5 })} title="Play five 1-minute bars, then pause">+5</button>
      {!compact && <button className="ghost sm" onClick={() => act({ action: "step", minutes: 15 })} title="Play fifteen minutes, then pause">+15</button>}
      <select aria-label="Speed" value={s.speed ?? 60} onChange={(e) => act({ action: "speed", speed: Number(e.target.value) })} title="Replay speed (× real time)">
        {SPEEDS.map((x) => <option key={x} value={x}>{speedTxt(x)}</option>)}
      </select>
      <input aria-label="Jump to time" type="time" min="09:15" max="15:30" step={60} value={to} onChange={(e) => setTo(e.target.value)} />
      <button className="ghost sm" onClick={() => act({ action: "seek", time: to })} title="Jump to this time. Going back re-opens the day and plays it up to that time.">Jump</button>
      {msg && <span className="neg small"> {msg}</span>}
    </span>
  );
}

function Progress({ s, onSeek }: { s: any; onSeek?: (hhmm: string) => void }) {
  const pct = Math.round((s.progress ?? 0) * 1000) / 10;
  const click = (e: React.MouseEvent<HTMLDivElement>) => {
    if (!onSeek) return;
    const r = e.currentTarget.getBoundingClientRect();
    const mins = Math.round(((e.clientX - r.left) / r.width) * 375);
    const t = 9 * 60 + 15 + Math.max(0, Math.min(375, mins));
    onSeek(`${String(Math.floor(t / 60)).padStart(2, "0")}:${String(t % 60).padStart(2, "0")}`);
  };
  return (
    <div className="rp-prog" onClick={click} title={onSeek ? "Click to jump to that time" : undefined} role="progressbar" aria-valuenow={pct} aria-valuemin={0} aria-valuemax={100}>
      <div className="fill" style={{ width: `${pct}%` }} />
      {["10:00", "11:00", "12:00", "13:00", "14:00", "15:00"].map((t) => {
        const [h, m] = t.split(":").map(Number);
        return <span key={t} className="tick" style={{ left: `${((h * 60 + m - 555) / 375) * 100}%` }}>{t}</span>;
      })}
    </div>
  );
}

/** Thin strip under the header on every page while a past day is open. */
export function ReplayBar({ go }: { go?: Go }) {
  const { data: s, reload } = usePoll<any>("/api/replay/state", 1000);
  if (!s) return null;
  const p = s.pending;
  if (p && ["FETCHING", "BUILDING"].includes(p.state))
    return <div className="livestrip info rp-bar" role="status"><b>Replay:</b> preparing {dayTxt(p.day)} from DhanHQ history · {p.state === "FETCHING" ? `${p.done ?? 0} of ${p.total ?? "?"} index-days fetched` : "building the day"}…</div>;
  if (!s.active) return null;
  return (
    <div className="livestrip rp-bar" role="status">
      {s.auto
        ? <b title="Every figure, chart, signal and paper trade on screen is from this day. At the market open the app follows today's live DhanHQ data and starts the day fresh.">📅 Last market day {dayTxt(s.day, { weekday: "short", day: "2-digit", month: "short", year: "numeric" })} · shown until today's live data starts</b>
        : <b>⏯ Replay {dayTxt(s.day, { weekday: "short", day: "2-digit", month: "short", year: "numeric" })}</b>}
      <FidelityBadge f={s.fidelity} />
      <span className="mono">{hm(s.clock_ms)} IST</span>
      <span className="rp-mini"><span style={{ width: `${(s.progress ?? 0) * 100}%` }} /></span>
      <span className="small muted">{s.state === "FINISHED" ? "finished" : s.paused ? "paused" : s.seeking ? "jumping…" : `playing ${speedTxt(s.speed ?? 0)}`}</span>
      <ReplayControls s={s} reload={reload} compact />
      {go && <button className="link small" onClick={() => go("dashboard", "Replay Session")}>Replay page ›</button>}
      {go && <button className="link small" onClick={() => go("dashboard", "Replay Trade Analysis")}>Trade analysis ›</button>}
    </div>
  );
}

function Calendar({ month, setMonth, pick, picked }: { month: string; setMonth: (m: string) => void; pick: (d: any) => void; picked?: string }) {
  const { data: cal, error } = usePoll<any>(`/api/replay/calendar?month=${month}`, 30000);
  const shift = (k: number) => {
    const [y, m] = month.split("-").map(Number);
    const d = new Date(Date.UTC(y, m - 1 + k, 1));
    setMonth(`${d.getUTCFullYear()}-${String(d.getUTCMonth() + 1).padStart(2, "0")}`);
  };
  if (!cal) return <Empty>{error ?? "Loading the calendar…"}</Empty>;
  const first = new Date(`${cal.days[0].day}T12:00:00+05:30`).getDay();      // 0 Sunday
  const lead = (first + 6) % 7;                                                  // Monday first
  return (
    <div>
      <div className="row rp-month">
        <button className="ghost sm" onClick={() => shift(-12)} title="A year back">«</button>
        <button className="ghost sm" onClick={() => shift(-1)}>‹</button>
        <b>{new Date(`${cal.month}-15T12:00:00+05:30`).toLocaleDateString("en-IN", { month: "long", year: "numeric" })}</b>
        <button className="ghost sm" onClick={() => shift(1)}>›</button>
        <button className="ghost sm" onClick={() => shift(12)} title="A year on">»</button>
        <input type="month" aria-label="Month" value={cal.month} onChange={(e) => e.target.value && setMonth(e.target.value)} />
      </div>
      {!cal.holiday_list_known && <p className="small warn">No NSE holiday list for this year is loaded, so only weekends are greyed out. A day that turns out to be a holiday returns no data.</p>}
      <div className="rp-cal">
        {["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"].map((d) => <div key={d} className="rp-dow">{d}</div>)}
        {Array.from({ length: lead }).map((_, i) => <div key={`x${i}`} />)}
        {cal.days.map((d: any) => {
          const st = STATUS[d.status] ?? STATUS.FUTURE;
          const ok = PICKABLE.has(d.status);
          return (
            <button key={d.day} className={`rp-day ${st.cls} ${picked === d.day ? "sel" : ""}`} disabled={!ok} onClick={() => pick(d)}
              title={`${dayTxt(d.day)}: ${d.holiday ? d.holiday : st.tip}${d.muhurat ? ` · ${d.muhurat}` : ""}`}>
              <b>{Number(d.day.slice(8))}</b><span>{d.holiday ? "Holiday" : st.label}</span>
            </button>
          );
        })}
      </div>
      <div className="rp-legend small">
        {["RECORDED", "OPTIONS", "INDEX", "FETCHABLE", "HOLIDAY", "TOO_OLD"].map((k) => <span key={k}><i className={STATUS[k].cls} />{STATUS[k].label} {cal.counts?.[k] ? `(${cal.counts[k]})` : ""}</span>)}
      </div>
      <p className="small muted">DhanHQ keeps 5 years of minute data: the earliest fetchable day is {dayTxt(cal.earliest)}.</p>
    </div>
  );
}

function OpenDay({ d, src, onOpened }: { d: any; src: any; onOpened: () => void }) {
  const [speed, setSpeed] = useState(60);
  const [startAt, setStartAt] = useState("09:15");
  const [paused, setPaused] = useState(true);
  const [fetchOpts, setFetch] = useState(true);
  const [us, setUs] = useState<string[]>(["NIFTY", "BANKNIFTY"]);
  const [msg, setMsg] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => setMsg(null), [d.day]);
  const need = d.status !== "RECORDED" ? us.filter((u) => !(d.options ?? []).includes(u)) : [];
  const willFetch = fetchOpts && need.length > 0;
  const reqs = need.length * (src?.requests_per_day_per_index ?? 44);
  const open = async () => {
    setBusy(true);
    try {
      const r = await post("/api/replay/start", { day: d.day, speed, paused, fetch: fetchOpts, underlyings: us, start_at: startAt === "09:15" ? null : startAt });
      setMsg(r.started ? `Opened ${dayTxt(d.day)}. ${paused ? "Press ▶ Play or step a bar." : "Playing."}` : `Fetching ${dayTxt(d.day)} from DhanHQ (${r.pending?.total} index-days)…`);
      onOpened();
    } catch (e) { setMsg(errText(e)); }
    setBusy(false);
  };
  return (
    <div className="stack">
      <div className="row"><b>{dayTxt(d.day, { weekday: "long", day: "numeric", month: "long", year: "numeric" })}</b>
        <FidelityBadge f={d.fidelity} /><Badge kind="muted">{STATUS[d.status]?.label}</Badge></div>
      <div className="tiles four">
        <div><span>Index 1-min history</span><b>{["NIFTY", "BANKNIFTY"].map((u) => `${u === "NIFTY" ? "N" : "BN"} ${(d.options ?? []).includes(u) ? "✓" : d.index_bars?.[u] ? d.index_bars[u] : d.status === "RECORDED" ? "rec" : "—"}`).join(" · ")}</b></div>
        <div><span>Options</span><b>{d.status === "RECORDED" ? "Recorded chain" : (d.options ?? []).length ? d.options.join(", ") : willFetch ? "Will fetch" : "None"}</b></div>
        <div><span>Bid / ask</span><b className={d.status === "RECORDED" ? "pos" : "warn"}>{d.status === "RECORDED" ? "REAL" : "MODELLED"}</b></div>
        <div><span>Greeks</span><b className={d.status === "RECORDED" ? "pos" : "warn"}>{d.status === "RECORDED" ? "DhanHQ" : "MODELLED"}</b></div>
      </div>
      <div className="picker">
        <label>Start at <input type="time" min="09:15" max="15:29" step={60} value={startAt} onChange={(e) => setStartAt(e.target.value || "09:15")} /></label>
        <label>Speed <select value={speed} onChange={(e) => setSpeed(Number(e.target.value))}>{SPEEDS.map((x) => <option key={x} value={x}>{speedTxt(x)}</option>)}</select></label>
        <label><input type="checkbox" checked={paused} onChange={(e) => setPaused(e.target.checked)} /> Open paused</label>
        {d.status !== "RECORDED" && <label><input type="checkbox" checked={fetchOpts} onChange={(e) => setFetch(e.target.checked)} /> Fetch DhanHQ options if missing</label>}
        {d.status !== "RECORDED" && ["NIFTY", "BANKNIFTY"].map((u) => <label key={u}><input type="checkbox" checked={us.includes(u)}
          onChange={(e) => setUs(e.target.checked ? [...us, u] : us.filter((x) => x !== u))} /> {u === "BANKNIFTY" ? "BANK NIFTY" : "NIFTY"}</label>)}
      </div>
      {willFetch && <p className="small">{src?.token ? <>Opening fetches {need.join(" and ")} from DhanHQ first: about {reqs} requests, roughly {Math.ceil(reqs * 0.45 / 60)} min. It is saved (and copied to CSV), so the next open is instant.</>
        : <span className="neg">No DhanHQ token in .env, so options can't be fetched. {d.status === "INDEX" ? "The day opens with index prices only." : "Add the token in Administration › DhanHQ."}</span>}</p>}
      {d.status === "INDEX" && !willFetch && <p className="small warn">Index prices only: option panels show unavailable and no paper trade can be placed.</p>}
      <div className="row"><button onClick={open} disabled={busy || !us.length}>{willFetch ? "Fetch and open replay" : "Open replay"}</button>{msg && <span className="small">{msg}</span>}</div>
    </div>
  );
}

export function ReplayPage({ go }: { go: Go }) {
  const { data: s, reload } = usePoll<any>("/api/replay/state", 1000);
  const { data: src } = usePoll<any>("/api/replay/sources", 60000);
  const [month, setMonth] = useState(() => new Date().toISOString().slice(0, 7));
  const [picked, setPicked] = useState<any>(null);
  const p = s?.pending;
  const seek = async (t: string) => { try { await post("/api/replay/control", { action: "seek", time: t }); } catch { /* shown by controls */ } reload(); };
  return (
    <div className="grid two">
      <Card title="Replay session" className="span2" right={s?.active ? <FidelityBadge f={s.fidelity} /> : null}>
        {p && ["FETCHING", "BUILDING"].includes(p.state) ? (
          <div className="stack">
            <p><b>Preparing {dayTxt(p.day)}</b> from DhanHQ history ({(p.underlyings ?? []).join(", ")}): {p.state === "FETCHING" ? `${p.done ?? 0} of ${p.total} index-days fetched` : "building the day"}. It opens by itself when ready.</p>
            <div className="rp-prog"><div className="fill" style={{ width: `${p.total ? ((p.done ?? 0) / p.total) * 100 : 5}%` }} /></div>
            <div className="row"><button className="ghost sm" onClick={async () => { await post("/api/replay/cancel", {}); reload(); }}>Cancel</button></div>
          </div>
        ) : !s?.active ? (
          <Empty>No past day is open{s?.mode === "live" ? " (the screens are following LIVE data)" : ""}. Pick a day in the calendar below.</Empty>
        ) : (
          <div className="stack">
            <div className="row rp-head">
              <b className="rp-day-t">{dayTxt(s.day, { weekday: "long", day: "numeric", month: "long", year: "numeric" })}</b>
              <span className="rp-clock mono">{hm(s.clock_ms)}<small> IST</small></span>
              <Badge kind={s.state === "FINISHED" ? "muted" : s.paused ? "warn" : "ok"}>{s.state === "FINISHED" ? "FINISHED" : s.paused ? "PAUSED" : s.seeking ? "JUMPING" : `PLAYING ${speedTxt(s.speed ?? 0)}`}</Badge>
            </div>
            <Progress s={s} onSeek={seek} />
            <ReplayControls s={s} reload={reload} />
            <div className="tiles six">
              <div className={s.fidelity === "RECORDED" ? "heat-pos" : "heat-warn"}><span>Fidelity</span><b>{s.fidelity}</b></div>
              <div><span>Source</span><b>{s.day_source === "RECORDED" ? "DhanHQ recording" : s.day_source === "OPTION_HISTORY" ? "DhanHQ history + options" : "DhanHQ index history"}</b></div>
              <div><span>Bid / ask</span><b className={s.bid_ask?.startsWith("REAL") ? "pos" : "warn"}>{s.bid_ask}</b></div>
              <div><span>Greeks</span><b className={s.greeks === "DhanHQ" ? "pos" : "warn"}>{s.greeks?.startsWith("MODELLED") ? "MODELLED" : s.greeks}</b></div>
              <div><span>Options</span><b>{s.day_source === "INDEX_HISTORY" ? "None" : s.content ? Object.entries(s.content).map(([u, v]) => `${u}: ${v === "OPTION_HISTORY" ? "yes" : "no"}`).join(" · ") : "Recorded"}</b></div>
              <div><span>Session data</span><b className="small mono">{s.session ?? "—"}</b></div>
            </div>
            {s.note && <p className="small warn">{s.note}</p>}
            {(s.notes ?? []).length > 0 && <details><summary className="small">What is real and what is modelled on this day</summary><ul className="small">{s.notes.map((n: string, i: number) => <li key={i}>{n}</li>)}</ul></details>}
            <div className="picker">
              <span className="small muted">Watch it play in:</span>
              {([["dashboard", "Executive Overview"], ["dashboard", "Bull / Bear Heatmap"], ["ai", "Forecast Center"], ["ai", "ORACLE Validation (forecast vs actual)"],
                ["strategy", "AI Strategy Selector"], ["options", "Option Chain Pro"], ["trading", "Paper Trading Workspace"], ["charts", "Chart Workspace"]] as [string, string][]).map(([sec, it]) =>
                <button key={it} className="ghost sm" onClick={() => go(sec, it)}>{it}</button>)}
            </div>
            <p className="small muted">The controls stay on the strip under the header on every page. Paper trades placed during a replay are research, not live evidence: on HISTORICAL-RECONSTRUCTED days fills use modelled bid/ask.</p>
          </div>
        )}
      </Card>
      {s?.active && <ReplayTradeAnalysis />}
      <Card title="Pick a day">
        <Calendar month={month} setMonth={setMonth} pick={setPicked} picked={picked?.day} />
      </Card>
      <Card title={picked ? "Open this day" : "Open a day"}>
        {picked ? <OpenDay d={picked} src={src} onOpened={reload} /> : <Empty>Click a coloured day in the calendar.</Empty>}
      </Card>
      <Card title="What each data source gives a replay" className="span2">
        {!src ? <Empty>Loading…</Empty> : <>
          <Table dense cols={[
            { k: "source", label: "Source" },
            { k: "fidelity", label: "Badge", r: (r: any) => <FidelityBadge f={r.fidelity} /> },
            { k: "how_far_back", label: "How far back" },
            { k: "has", label: "Gives" },
            { k: "missing", label: "Missing or modelled" },
          ]} rows={src.sources} />
          <p className="small muted">Each history day costs about {src.requests_per_day_per_index} DhanHQ requests per index (Data API: 5 a second, 100,000 a day). DhanHQ token: {src.token ? "present" : <span className="neg">missing (Administration › DhanHQ)</span>}. Fetched days are saved under data/sessions and copied to CSV under data/csv/sessions.</p>
        </>}
      </Card>
      <Card title="Recent days" className="span2"><RecentDays pick={(d) => { setMonth(d.day.slice(0, 7)); setPicked(d); }} /></Card>
    </div>
  );
}

function RecentDays({ pick }: { pick: (d: any) => void }) {
  const { data } = usePoll<any>("/api/replay_days", 30000);
  const days = (data?.days ?? []).slice(0, 12);
  if (!days.length) return <Empty>No past day on disk yet. Pick any day in the calendar to fetch it.</Empty>;
  return (
    <div className="tiles six">
      {days.map((d: any) => (
        <button key={d.day} className={`rp-tile ${d.source === "RECORDED" ? "rp-rec" : d.source === "OPTION_HISTORY" ? "rp-opt" : "rp-idx"}`}
          onClick={() => pick({ day: d.day, status: d.source === "RECORDED" ? "RECORDED" : d.options?.length ? "OPTIONS" : "INDEX", options: d.options,
            index_bars: d.index_bars, fidelity: d.source === "RECORDED" ? "RECORDED" : "HISTORICAL-RECONSTRUCTED" })}>
          <span>{dayTxt(d.day)}</span>
          <b>{d.source === "RECORDED" ? "Recorded" : d.options?.length ? `Options: ${d.options.join(", ")}` : "Index only"}</b>
        </button>
      ))}
    </div>
  );
}

