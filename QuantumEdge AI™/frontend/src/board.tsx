/* Market board (display only): NIFTY 50 stocks and breadth, ETFs, MCX futures, and the
 * monthly index and stock options at ATM +/- 5. All from the DhanHQ Data API market feed
 * through the recorder. None of it is in the decision pipeline's universe. */
import React, { useEffect, useMemo, useState } from "react";
import { fmt, get, istTime, post, usePoll } from "./api";
import { Badge, Card, Empty, Tile, Unavailable } from "./ui";

type Col = { k: string; label: string; num?: boolean; r?: (row: any) => React.ReactNode; sort?: (row: any) => any };

const signed = (v?: number | null, d = 2, unit = "") =>
  v == null ? "—" : <span className={v > 0 ? "pos" : v < 0 ? "neg" : ""}>{v > 0 ? "+" : ""}{fmt(v, d)}{unit}</span>;

/** A table whose column headers sort it (click again to reverse). Indian number format. */
export function SortTable({ cols, rows, initial, rowClass, caption }: { cols: Col[]; rows: any[]; initial?: string; rowClass?: (r: any) => string; caption?: string }) {
  const [sort, setSort] = useState<{ k: string; dir: 1 | -1 } | null>(initial ? { k: initial, dir: 1 } : null);
  const sorted = useMemo(() => {
    if (!sort) return rows;
    const col = cols.find((c) => c.k === sort.k);
    const val = (r: any) => (col?.sort ? col.sort(r) : r[sort.k]);
    return [...rows].sort((a, b) => {
      const x = val(a), y = val(b);
      if (x == null && y == null) return 0;
      if (x == null) return 1;            // blanks last, whichever way
      if (y == null) return -1;
      return (typeof x === "number" && typeof y === "number" ? x - y : String(x).localeCompare(String(y), "en-IN", { numeric: true })) * sort.dir;
    });
  }, [rows, sort, cols]);
  if (!rows?.length) return <Empty>No rows yet.</Empty>;
  return (
    <div className="table-wrap">
      <table className="dense sortable">
        {caption && <caption className="small muted">{caption}</caption>}
        <thead><tr>{cols.map((c) => {
          const on = sort?.k === c.k;
          return (
            <th key={c.k} className={c.num ? "num" : ""} aria-sort={on ? (sort!.dir === 1 ? "ascending" : "descending") : "none"}>
              <button className="th-sort" onClick={() => setSort(on ? { k: c.k, dir: sort!.dir === 1 ? -1 : 1 } : { k: c.k, dir: c.num ? -1 : 1 })}>
                {c.label}<span aria-hidden="true">{on ? (sort!.dir === 1 ? " ▲" : " ▼") : ""}</span>
              </button>
            </th>
          );
        })}</tr></thead>
        <tbody>
          {sorted.map((row, i) => (
            <tr key={row.name ?? row.symbol ?? i} className={rowClass?.(row)}>{cols.map((c) => <td key={c.k} className={c.num ? "num" : ""}>{c.r ? c.r(row) : row[c.k] ?? "—"}</td>)}</tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

const DisplayOnly = () => <Badge kind="info" title="Not used by the regime, strategy, risk or supervisor services">DhanHQ · DISPLAY ONLY</Badge>;

/** Shown when the tables come from a DhanHQ quote snapshot rather than the live feed. */
function RestNote({ rest }: { rest?: any }) {
  if (!rest || (rest.status !== "OK" && rest.status !== "SAVED")) return null;
  if (rest.status === "SAVED") return <p className="small"><Badge kind="muted">SAVED SNAPSHOT</Badge> {rest.message}</p>;
  return <p className="small"><Badge kind={rest.market_open ? "warn" : "muted"}>{rest.market_open ? "REST SNAPSHOT" : "LAST CLOSE"}</Badge> {rest.message} Fetched {istTime(rest.fetched_ms)} IST. Saved to data/csv/quotes.</p>;
}

function NotAvailable({ note }: { note?: string }) {
  return <p className="small muted"><Badge kind="bad">UNAVAILABLE</Badge> {note}</p>;
}

/* ---------- Monthly options, ATM +/- 5, calls and puts ---------- */
const OPTION_COLS: Col[] = [
  { k: "name", label: "Name", sort: (r) => `${r.underlying} ${r.kind} ${String(r.strike).padStart(8, "0")}`, r: (r) => <>{r.name}{r.atm && <> <Badge kind="ok">ATM</Badge></>}</> },
  { k: "spot", label: "Spot Price", num: true, r: (r) => fmt(r.spot, 2) },
  { k: "ltp", label: "LTP", num: true, r: (r) => fmt(r.ltp, 2) },
  { k: "change", label: "Change", num: true, r: (r) => signed(r.change) },
  { k: "change_pct", label: "Change %", num: true, r: (r) => signed(r.change_pct, 2, "%") },
  { k: "oi", label: "Open Interest", num: true, r: (r) => fmt(r.oi, 0) },
  { k: "oi_change", label: "OI Change", num: true, r: (r) => signed(r.oi_change, 0) },
  { k: "oi_change_pct", label: "OI Change %", num: true, r: (r) => signed(r.oi_change_pct, 2, "%") },
  { k: "volume", label: "Volume", num: true, r: (r) => fmt(r.volume, 0) },
];

const monthOf = (exp?: string) => (exp ? new Date(exp + "T00:00:00+05:30").toLocaleDateString("en-IN", { day: "2-digit", month: "short", year: "numeric", timeZone: "Asia/Kolkata" }) : "—");

export function OptionBoard({ group }: { group: "index" | "stock" }) {
  const { data } = usePoll<any>(`/api/board/options/${group}`, 3000);
  const [und, setUnd] = useState("ALL");
  const [kind, setKind] = useState<"ALL" | "CE" | "PE">("ALL");
  const blocks: any[] = data?.blocks ?? [];
  const rows = blocks.filter((b) => und === "ALL" || b.underlying === und).flatMap((b) => b.rows)
    .filter((r: any) => kind === "ALL" || r.kind === kind);
  const title = group === "index" ? "Index options · monthly expiry · ATM ± 5" : "Stock options · monthly expiry · ATM ± 5";
  return (
    <div className="stack">
      <Card title={title} className="span2" right={<DisplayOnly />}>
        {!data ? <Empty>Loading…</Empty> : <>
          {!data.available && <NotAvailable note={data.note} />}
          <RestNote rest={data.rest} />
          {blocks.length > 0 && <div className="board-blocks">
            {blocks.map((b) => (
              <span key={b.underlying} className="board-chip">
                <b>{b.underlying}</b> {b.spot != null ? fmt(b.spot, 2) : "—"}
                <span className="small muted"> · exp {monthOf(b.expiry)}{b.atm != null ? ` · ATM ${fmt(b.atm, 2)} · step ${fmt(b.step, 2)}` : ""}</span>
                {b.status !== "OK" && <> <Badge kind="warn">{b.status}</Badge></>}
              </span>
            ))}
          </div>}
          <div className="picker" role="group" aria-label="Filter">
            <label>Underlying <select value={und} onChange={(e) => setUnd(e.target.value)}>
              <option value="ALL">All</option>
              {blocks.map((b) => <option key={b.underlying} value={b.underlying}>{b.underlying}</option>)}
            </select></label>
            {(["ALL", "CE", "PE"] as const).map((k) => (
              <button key={k} className={`chip ${kind === k ? "on" : ""}`} aria-pressed={kind === k} onClick={() => setKind(k)}>{k === "ALL" ? "Calls and puts" : k === "CE" ? "Calls" : "Puts"}</button>
            ))}
          </div>
          <SortTable cols={OPTION_COLS} rows={rows} rowClass={(r) => (r.atm ? "atm-row" : "")} />
          <p className="small muted">
            Change and OI change are against the previous session's close and open interest, sent by DhanHQ when the contract is subscribed.
            ATM is recalculated from the latest spot on every refresh; the recorder subscribes ± 7 strikes so a move keeps the ± 5 table full.
            {group === "index" ? " NIFTY, BANK NIFTY, FINNIFTY and MIDCAP NIFTY are NSE options; SENSEX is BSE." : " Stock options use the cash-market price as spot."}
            {" "}Last refresh {istTime(Date.now())} IST.
          </p>
        </>}
      </Card>
      {group === "stock" && <OptionStockEditor />}
    </div>
  );
}

/** Edit which stocks get option tables. Saved to data/option_stocks.json; the recorder reads it every minute. */
export function OptionStockEditor() {
  const [cfg, setCfg] = useState<{ stocks: string[]; max: number; defaults: string[] } | null>(null);
  const [draft, setDraft] = useState("");
  const [msg, setMsg] = useState<string | null>(null);
  useEffect(() => { get("/api/board/option_stocks").then(setCfg).catch((e) => setMsg(String(e.message || e))); }, []);
  const save = async (stocks: string[]) => {
    try {
      setCfg(await post("/api/board/option_stocks", { stocks }));
      setMsg("Saved. A running recorder picks up the change within a minute.");
    } catch (e: any) {
      const t = String(e.message || e);
      setMsg(t.includes("detail") ? JSON.parse(t.slice(t.indexOf("{"))).detail : t);
    }
  };
  if (!cfg) return <Card title="Stocks with option tables" className="span2"><Empty>{msg ?? "Loading…"}</Empty></Card>;
  const add = () => {
    const extra = draft.split(/[\s,]+/).map((s) => s.trim().toUpperCase()).filter(Boolean);
    if (extra.length) save([...cfg.stocks, ...extra.filter((s) => !cfg.stocks.includes(s))]);
    setDraft("");
  };
  return (
    <Card title="Stocks with option tables" className="span2" right={<span className="small muted">{cfg.stocks.length} of {cfg.max}</span>}>
      <div className="board-blocks">
        {cfg.stocks.map((s) => (
          <span key={s} className="board-chip">{s} <button className="link" aria-label={`Remove ${s}`} onClick={() => save(cfg.stocks.filter((x) => x !== s))}>✕</button></span>
        ))}
        {!cfg.stocks.length && <span className="small muted">No stocks selected.</span>}
      </div>
      <div className="picker">
        <label>Add NSE symbols <input value={draft} placeholder="e.g. TATAPOWER, DLF" onChange={(e) => setDraft(e.target.value)} onKeyDown={(e) => e.key === "Enter" && add()} /></label>
        <button className="chip" onClick={add}>Add</button>
        <button className="link" onClick={() => save(cfg.defaults)}>Reset to the default 10</button>
      </div>
      {msg && <p className="small">{msg}</p>}
      <p className="small muted">
        Limit: {cfg.max} stocks. DhanHQ allows 5,000 instruments on one market-feed connection; each stock uses about 31 (its share price plus calls and puts at ATM ± 7),
        so {cfg.max} stocks is about 1,550, leaving room for NIFTY, BANK NIFTY, the index options and the other segments. All F&amp;O stocks (about 200) would need over 6,000, so they are not subscribed at once.
        A symbol that has no options in the day's instrument master is listed in the recorder's events and gets no table.
      </p>
    </Card>
  );
}

/* ---------- Breadth, stocks, ETFs, MCX ---------- */
export function BreadthCard({ className = "span2", compact }: { className?: string; compact?: boolean }) {
  const { data } = usePoll<any>("/api/board/markets", 5000);
  const b = data?.breadth;
  return (
    <Card title="Market breadth · NIFTY 50" className={className} right={<DisplayOnly />}>
      {!data ? <Empty>Loading…</Empty> : !b?.priced ? <NotAvailable note={data.note ?? "No NIFTY 50 prices with a previous close yet."} /> : <>
        <div className={compact ? "tiles" : "tiles four"}>
          <Tile label="Advances" value={b.advances} cls="pos" />
          <Tile label="Declines" value={b.declines} cls="neg" />
          {!compact && <Tile label="Unchanged" value={b.unchanged} />}
          <Tile label="A/D ratio" value={b.ad_ratio == null ? "—" : fmt(b.ad_ratio, 2)} sub={`${fmt(b.pct_advancing, 1)}% advancing`} />
        </div>
        <p className="small muted">{b.priced} of {b.members} stocks priced, against the previous close{data.rest?.status === "OK" ? ` (${data.rest.market_open ? "REST snapshot" : "last close"}, DhanHQ quote API)` : ""}. 52-week highs/lows: <Badge kind="warn">{b.high_low_52w.status}</Badge>{!compact && ` ${b.high_low_52w.note}`}</p>
      </>}
    </Card>
  );
}

const QUOTE_COLS = (oi: boolean): Col[] => [
  { k: "symbol", label: "Name", r: (r) => <>{r.symbol}{r.expiry && <span className="small muted"> {monthOf(r.expiry)}</span>}</> },
  { k: "ltp", label: "LTP", num: true, r: (r) => fmt(r.ltp, 2) },
  { k: "change", label: "Change", num: true, r: (r) => signed(r.change) },
  { k: "change_pct", label: "Change %", num: true, r: (r) => signed(r.change_pct, 2, "%") },
  { k: "open", label: "Open", num: true, r: (r) => fmt(r.open, 2) },
  { k: "high", label: "High", num: true, r: (r) => fmt(r.high, 2) },
  { k: "low", label: "Low", num: true, r: (r) => fmt(r.low, 2) },
  { k: "prev_close", label: "Prev close", num: true, r: (r) => fmt(r.prev_close, 2) },
  { k: "volume", label: "Volume", num: true, r: (r) => fmt(r.volume, 0) },
  ...(oi ? [{ k: "oi", label: "Open Interest", num: true, r: (r: any) => fmt(r.oi, 0) }] : []),
];

export function MarketsBoard() {
  const { data } = usePoll<any>("/api/board/markets", 5000);
  const missing = Object.entries(data?.missing ?? {}).filter(([, v]) => (v as string[]).length);
  return (
    <div className="stack">
      <BreadthCard />
      <RestNote rest={data?.rest} />
      <Card title="NIFTY 50 stocks" className="span2" right={<DisplayOnly />}>
        {!data ? <Empty>Loading…</Empty> : !data.available ? <NotAvailable note={data.note} /> : <SortTable cols={QUOTE_COLS(false)} rows={data.stocks} />}
      </Card>
      <div className="grid two">
        <Card title="ETFs (NSE)" right={<DisplayOnly />}>
          {!data ? <Empty>Loading…</Empty> : !data.available ? <NotAvailable note={data.note} /> : <SortTable cols={QUOTE_COLS(false).filter((c) => !["open", "high", "low"].includes(c.k))} rows={data.etfs} />}
        </Card>
        <Card title="MCX commodity futures · nearest contract" right={<DisplayOnly />}>
          {!data ? <Empty>Loading…</Empty> : !data.available ? <NotAvailable note={data.note} /> : <SortTable cols={QUOTE_COLS(true).filter((c) => !["open", "high", "low"].includes(c.k))} rows={data.mcx} />}
        </Card>
      </div>
      <div className="grid two">
        <Unavailable status="NO PERMITTED SOURCE" title="Bonds" needs={data?.bonds?.note ?? "A permitted bond price source."} phase="a later phase" />
        <Card title="Coverage and limits">
          {!data ? <Empty>Loading…</Empty> : <>
            <p className="small">Segments come from the DhanHQ Data API market feed you already pay for, looked up by name in the day's instrument master. Nothing is scraped from web.dhan.co.</p>
            {data.limits?.subscribed_by_segments != null && <p className="small">Subscribed by these panels: <b>{fmt(data.limits.subscribed_by_segments, 0)}</b> instruments (DhanHQ allows {fmt(data.limits.per_connection, 0)} per connection, {data.limits.per_message} per subscribe message).</p>}
            {missing.length ? missing.map(([k, v]) => <p key={k} className="small"><Badge kind="warn">NOT IN MASTER</Badge> {k}: {(v as string[]).join(", ")}</p>)
              : data.available && <p className="small muted">Every listed symbol was found in today's master.</p>}
            <p className="small muted">The NIFTY 50 list is as of the September 2025 rebalance; confirm it against niftyindices.com after each rebalance.</p>
          </>}
        </Card>
      </div>
    </div>
  );
}
