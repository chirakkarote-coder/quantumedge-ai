/* Chart pattern analysis: fixed geometric rules on closed index bars (not an AI model). */
import { useMemo, useState } from "react";
import { fmt, istTime, usePoll } from "./api";
import { CommentaryLines } from "./commentary";
import { COL, Level, LevelChart, Marker, Segment } from "./levelchart";
import { Badge, Card, Empty, Table } from "./ui";

const BIAS: Record<string, string> = { BULLISH: "ok", BEARISH: "bad", NEUTRAL: "muted" };
const STATUS: Record<string, string> = { CONFIRMED: "ok", "BROKE UP": "ok", "BROKE DOWN": "bad", FORMING: "warn", FAILED: "muted" };
const ABBR: Record<string, string> = {
  "Bullish engulfing": "BE", "Bearish engulfing": "BE", "Morning star": "MS", "Evening star": "ES", Doji: "D",
  Hammer: "H", "Hanging man": "HM", "Shooting star": "SS", "Inverted hammer": "IH",
};
const segColor = (bias: string) => (bias === "BULLISH" ? COL.pos : bias === "BEARISH" ? COL.neg : COL.or);

export function ChartPatterns({ focus }: { focus: string }) {
  const [tf, setTf] = useState(1);
  const [markAll, setMarkAll] = useState(false);
  const [biasF, setBiasF] = useState("ALL");
  const { data: v } = usePoll<any>(`/api/patterns/${focus}?tf=${tf}`, 5000);
  const bars = v?.bars_ohlc ?? [];
  const levels: Level[] = useMemo(() => (v?.levels ?? []).map((l: any) => ({
    price: l.price, label: `${l.kind === "SUPPORT" ? "S" : "R"} ×${l.touches}`, color: l.kind === "SUPPORT" ? COL.pos : COL.neg, dashed: true,
  })), [v]);
  const segments: Segment[] = useMemo(() => (v?.patterns ?? []).flatMap((p: any) => (p.lines ?? []).map((ln: any) => ({
    label: `${p.pattern} ${ln.label}`, color: segColor(p.bias), pts: ln.pts, dashed: ln.label === "neckline",
  }))), [v]);
  const latest = v?.latest_candle;
  const markers: Marker[] = useMemo(() => (markAll ? (v?.candles ?? []) : latest ? [latest] : []).map((c: any) => ({
    t: c.t, above: c.bias !== "BULLISH", color: c.bias === "BULLISH" ? COL.pos : c.bias === "BEARISH" ? COL.neg : COL.neutral,
    text: c === latest ? `${c.pattern} (latest)` : ABBR[c.pattern] ?? c.pattern, shape: c.bias === "NEUTRAL" ? "circle" : undefined,
  })), [v, markAll, latest]);
  const allRows = useMemo(() => [...(v?.candles ?? [])].reverse().filter((c: any) => biasF === "ALL" || c.bias === biasF), [v, biasF]);

  const tag = <span><Badge kind="info">RULE-BASED (not AI)</Badge> <Badge kind="warn">UNVALIDATED</Badge></span>;
  const picker = (
    <div className="chart-bar">
      <div className="seg" role="group" aria-label="Timeframe">
        {[1, 5, 15].map((x) => <button key={x} className={x === tf ? "on" : ""} aria-pressed={x === tf} onClick={() => setTf(x)}>{x}m</button>)}
      </div>
      <label className="small"><input type="checkbox" checked={markAll} onChange={(e) => setMarkAll(e.target.checked)} /> mark every candlestick pattern (default: latest only)</label>
      {v?.status === "OK" && <span className="muted small">{v.bars} bars to {istTime(v.as_of_ms)} IST · ATR 14 {fmt(v.atr14, 1)} · pivots ±{v.pivot_k} bars</span>}
    </div>
  );
  if (!v) return <Card title="Chart pattern analysis" right={tag}><Empty>Loading…</Empty></Card>;
  return (
    <div className="grid two">
      <Card title={`Chart patterns · ${focus} · ${tf}-minute`} className="span2" right={tag}>
        {picker}
        {v.status !== "OK" ? <Empty>{v.note}</Empty> :
          <LevelChart bars={bars} levels={levels} segments={segments} markers={markers} height={420}
            aria={`${focus} ${tf}-minute candles with detected patterns, support and resistance`} />}
        {v.status === "OK" && <p className="small"><b>Latest candlestick pattern:</b> {latest ? <><Badge kind={BIAS[latest.bias]}>{latest.pattern}</Badge> at {istTime(latest.t)} IST, close {fmt(latest.price, 1)} after a {String(latest.trend_before).toLowerCase()} drift{latest.follow_5_atr != null ? <>; next 5 bars moved <span className={latest.follow_5_atr >= 0 ? "pos" : "neg"}>{fmt(latest.follow_5_atr, 2)} ATR</span></> : " (next 5 bars pending)"}.</> : "none since market open."}</p>}
        <p className="small muted">Green/red dashed lines: support/resistance (×touches). Sloped lines: detected pattern boundaries. Markers: BE engulfing, MS/ES morning/evening star, H hammer, HM hanging man, SS shooting star, IH inverted hammer, D doji.</p>
      </Card>
      <Card title="What the chart shows now" className="span2">
        <CommentaryLines lines={v.commentary ?? []} />
        <p className="small muted">Interpretation of fixed rules on closed bars, refreshed every 5 seconds. Not a signal or an instruction, and not used by any strategy.</p>
      </Card>
      <Card title="Chart patterns" className="span2">
        {!(v.patterns ?? []).length ? <Empty>No pattern meets the rules on the recent bars.</Empty> :
          <Table dense cols={[
            { k: "pattern", label: "Pattern" },
            { k: "bias", label: "Bias", r: (p) => <Badge kind={BIAS[p.bias]}>{p.bias}</Badge> },
            { k: "status", label: "Status", r: (p) => <Badge kind={STATUS[p.status] ?? "muted"}>{p.status}</Badge> },
            { k: "from", label: "From", r: (p) => istTime(p.start_ms) },
            { k: "lv", label: "Key levels", r: (p) => Object.entries(p.key_levels ?? {}).map(([k, x]) => `${k.replace(/_/g, " ")} ${fmt(x, 1)}`).join(" · ") },
            { k: "detail", label: "Rule evidence", r: (p) => <span className="small">{p.detail}</span> },
          ]} rows={v.patterns} />}
      </Card>
      <Card title="Support and resistance" className="span2">
        {!(v.levels ?? []).length ? <Empty>No level has two or more pivot touches yet.</Empty> :
          <Table dense cols={[
            { k: "kind", label: "Type", r: (l) => <Badge kind={l.kind === "SUPPORT" ? "ok" : "bad"}>{l.kind}</Badge> },
            { k: "price", label: "Level", num: true, r: (l) => fmt(l.price, 1) },
            { k: "touches", label: "Touches", num: true },
            { k: "d", label: "Distance (ATR)", num: true, r: (l) => `${fmt(l.distance, 1)} (${fmt(l.distance_atr, 1)})` },
            { k: "last", label: "Last touch", r: (l) => istTime(l.last_ms) },
          ]} rows={v.levels} />}
      </Card>
      <Card title={`Candlestick patterns since market open · ${allRows.length}${biasF === "ALL" ? "" : " " + biasF.toLowerCase()}`} className="span2"
        right={<div className="seg" role="group" aria-label="Bias filter">{["ALL", "BULLISH", "BEARISH", "NEUTRAL"].map((b) => <button key={b} className={b === biasF ? "on" : ""} aria-pressed={b === biasF} onClick={() => setBiasF(b)}>{b.toLowerCase()}</button>)}</div>}>
        {!allRows.length ? <Empty>None since market open{v.session_start_ms ? ` (${istTime(v.session_start_ms)} IST)` : ""}.</Empty> :
          <div className="scroll-y" style={{ maxHeight: 420 }}>
          <Table dense cols={[
            { k: "t", label: "Time (IST)", r: (c) => <>{istTime(c.t)}{c === latest && <> <Badge kind="info">LATEST</Badge></>}</> },
            { k: "pattern", label: "Pattern" },
            { k: "bias", label: "Bias", r: (c) => <Badge kind={BIAS[c.bias]}>{c.bias}</Badge> },
            { k: "trend_before", label: "Before" },
            { k: "price", label: "Close", num: true, r: (c) => fmt(c.price, 1) },
            { k: "hl", label: "High / low", num: true, r: (c) => `${fmt(c.high, 1)} / ${fmt(c.low, 1)}` },
            { k: "f", label: "Next 5 bars (ATR)", num: true, r: (c) => c.follow_5_atr == null ? <span className="muted small">pending</span> : <span className={c.follow_5_atr >= 0 ? "pos" : "neg"}>{fmt(c.follow_5_atr, 2)}</span> },
            { k: "w", label: "Went its way?", r: (c) => c.follow_5_atr == null || c.bias === "NEUTRAL" ? <span className="muted small">—</span> : (c.follow_5_atr * (c.bias === "BULLISH" ? 1 : -1) > 0 ? <span className="pos">yes</span> : <span className="neg">no</span>) },
          ]} rows={allRows} />
          </div>}
        <p className="small muted">Every candlestick pattern on closed {tf}-minute bars since {v.session_start_ms ? istTime(v.session_start_ms) : "09:15"} IST, newest first, refreshed every 5 seconds. Each one is judged with the ATR as it stood at that bar.</p>
      </Card>
      <Card title="Today's follow-through (descriptive)" className="span2">
        {!(v.candle_follow ?? []).length ? <Empty>No directional candlestick pattern has 5 bars after it yet.</Empty> :
          <Table dense cols={[
            { k: "pattern", label: "Pattern" }, { k: "n", label: "Seen", num: true },
            { k: "followed", label: "Moved its way after 5 bars", num: true, r: (r) => `${r.followed} of ${r.n}` },
            { k: "avg_move_atr", label: "Avg move its way (ATR)", num: true, r: (r) => <span className={r.avg_move_atr >= 0 ? "pos" : "neg"}>{fmt(r.avg_move_atr, 2)}</span> },
          ]} rows={v.candle_follow} />}
        <p className="small muted">This counts what happened after each pattern today only. It is a small sample and not a measured edge; a pattern is not validated until it is tested over many recorded sessions.</p>
      </Card>
    </div>
  );
}
