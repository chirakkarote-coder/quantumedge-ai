/* Indicator Studio (Advanced Charts): eight family panels with indicator pickers, and
 * dedicated panels for Bollinger, Ichimoku, MACD, candlestick patterns, Gann, Elliott wave
 * and Fibonacci. Display and research only: nothing here feeds a decision. */
import { useEffect, useMemo, useRef, useState } from "react";
import {
  CandlestickSeries, ColorType, createChart, createSeriesMarkers, HistogramSeries, LineSeries, LineStyle, SeriesMarker, Time, UTCTimestamp,
} from "lightweight-charts";
import { fmt, istTime, usePoll } from "./api";
import { Badge, Card, Empty, Table } from "./ui";
import { LineChart, barLength, dayPad, useChartWindow } from "./charts";
import { Band, BandPt } from "./band";

const IST_OFFSET_S = 19800;
const T = (ms: number) => (ms / 1000 + IST_OFFSET_S) as UTCTimestamp;
const PAL = ["#d49a2a", "#3aa0b8", "#c2417a", "#7d6be0", "#2e9e6a", "#d4553f", "#3c5bd6", "#8a8f2a", "#b86b3a", "#5aa6e0"];

type Line = { key: string; label: string; color: string; values: (number | null)[]; time?: number[]; dashed?: boolean; hist?: boolean; width?: number };
type Pane = { label: string; lines: Line[]; refs?: { price: number; title: string }[] };
type Extra = { label: string; color: string; points: { t: number; price: number }[]; dashed?: boolean };
type Mark = { t: number; above: boolean; color: string; text: string; shape?: "arrowUp" | "arrowDown" | "circle" };
type PLine = { price: number; title: string; color: string; dashed?: boolean };
/** Shaded area between two lines: hi/lo values on `time` (default the bar times); color2 where lo > hi. */
type BandSpec = { hi: (number | null)[] | { t: number; price: number }[]; lo: (number | null)[] | { t: number; price: number }[]; time?: number[]; color: string; color2?: string };

/** One lightweight-charts canvas: candles, overlays, extra lines, markers, price lines and lower panes. */
export function StudyChart({ d, overlays = [], panes = [], extras = [], marks = [], plines = [], bands = [], height = 300 }: {
  d: any; overlays?: Line[]; panes?: Pane[]; extras?: Extra[]; marks?: Mark[]; plines?: PLine[]; bands?: BandSpec[]; height?: number;
}) {
  const el = useRef<HTMLDivElement>(null);
  const cw = useChartWindow();
  const sig = JSON.stringify([cw, d?.t?.length, d?.close?.[d.close.length - 1], overlays.map((o) => o.key), panes.map((p) => p.lines.map((l) => l.key)), extras.length, marks.length, plines.length, bands.length]);
  useEffect(() => {
    if (!el.current || !d?.t?.length) return;
    const css = getComputedStyle(document.documentElement);
    const c = createChart(el.current, {
      autoSize: true,
      layout: { background: { type: ColorType.Solid, color: "transparent" }, textColor: css.getPropertyValue("--muted").trim() || "#999", panes: { separatorColor: "rgba(128,128,128,0.25)" } },
      grid: { vertLines: { color: "rgba(128,128,128,0.12)" }, horzLines: { color: "rgba(128,128,128,0.12)" } },
      timeScale: { timeVisible: true, secondsVisible: false }, rightPriceScale: { borderVisible: false },
    });
    const opts = (l: Line | Extra) => ({ color: l.color, lineWidth: ("width" in l && l.width) || 2, lineStyle: l.dashed ? LineStyle.Dashed : LineStyle.Solid, lastValueVisible: false, priceLineVisible: false, crosshairMarkerVisible: false, title: l.label } as any);
    const ser = (l: Line) => (l.time ?? d.t).map((t: number, i: number) => (l.values[i] == null ? { time: T(t) } : { time: T(t), value: l.values[i] }));
    const candles = c.addSeries(CandlestickSeries, { upColor: "#2e9e6a", downColor: "#d4553f", borderVisible: false, wickUpColor: "#2e9e6a", wickDownColor: "#d4553f" });
    const pad = dayPad(d.t, barLength(d.t), cw);
    candles.setData([...d.t.map((t: number, i: number) => ({ time: T(t), open: d.open[i], high: d.high[i], low: d.low[i], close: d.close[i] })),
      ...pad.map((t) => ({ time: T(t) }))].sort((a: any, b: any) => a.time - b.time));
    bands.forEach((b) => {
      const band = new Band(b.color, b.color2);
      candles.attachPrimitive(band);
      let pts: BandPt[];
      if (b.hi.length && typeof b.hi[0] === "object" && b.hi[0] !== null) {
        const lo = new Map((b.lo as { t: number; price: number }[]).map((p) => [p.t, p.price]));
        pts = (b.hi as { t: number; price: number }[]).filter((p) => lo.has(p.t)).map((p) => ({ time: T(p.t), hi: p.price, lo: lo.get(p.t)! }));
      } else {
        const tt = b.time ?? d.t;
        pts = tt.map((t: number, i: number) => ({ time: T(t), hi: (b.hi as any)[i], lo: (b.lo as any)[i] })).filter((p: any) => p.hi != null && p.lo != null);
      }
      band.setData(pts.sort((a, b2) => (a.time as number) - (b2.time as number)).filter((p, i, a) => i === 0 || p.time !== a[i - 1].time));
    });
    overlays.forEach((l) => c.addSeries(LineSeries, opts(l)).setData(ser(l)));
    extras.forEach((x) => {
      const pts = [...x.points].sort((a, b) => a.t - b.t).filter((p, i, a) => i === 0 || p.t !== a[i - 1].t);
      if (pts.length) c.addSeries(LineSeries, opts(x)).setData(pts.map((p) => ({ time: T(p.t), value: p.price })));
    });
    plines.forEach((p) => candles.createPriceLine({ price: p.price, color: p.color, lineWidth: 1, lineStyle: p.dashed ? LineStyle.Dashed : LineStyle.Solid, axisLabelVisible: true, title: p.title }));
    if (marks.length) {
      const m: SeriesMarker<Time>[] = [...marks].sort((a, b) => a.t - b.t).map((k) => ({ time: T(k.t), position: k.above ? "aboveBar" : "belowBar", color: k.color, shape: k.shape ?? (k.above ? "arrowDown" : "arrowUp"), text: k.text }));
      createSeriesMarkers(candles, m);
    }
    panes.forEach((p, pi) => {
      p.lines.forEach((l, li) => {
        if (l.hist) {
          c.addSeries(HistogramSeries, { lastValueVisible: false, priceLineVisible: false, title: l.label }, pi + 1)
            .setData(d.t.map((t: number, i: number) => (l.values[i] == null ? { time: T(t) } : { time: T(t), value: l.values[i] as number, color: (l.values[i] as number) >= 0 ? "rgba(46,158,106,0.6)" : "rgba(212,85,63,0.6)" })));
        } else {
          const s = c.addSeries(LineSeries, opts(l), pi + 1);
          s.setData(ser(l));
          if (li === 0) (p.refs ?? []).forEach((r) => s.createPriceLine({ price: r.price, color: "rgba(128,128,128,0.6)", lineWidth: 1, lineStyle: LineStyle.Dashed, axisLabelVisible: false, title: r.title }));
        }
      });
    });
    const ps = c.panes();
    ps[0]?.setHeight(height);
    for (let i = 1; i < ps.length; i++) ps[i].setHeight(110);
    c.timeScale().fitContent();
    return () => c.remove();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [sig]);
  return <div className="chart" ref={el} style={{ height: height + panes.length * 112 + 30 }} aria-label="study chart" />;
}

/* ---------- Indicator catalogue for the family pickers ---------- */
type Pick = { key: string; label: string; src?: string; pane?: string; hist?: boolean; refs?: { price: number; title: string }[]; dashed?: boolean; special?: string };
const FAMILIES: { fam: string; note: string; picks: Pick[]; def: string[] }[] = [
  { fam: "Trend", note: "Overlays on price; ADX and Supertrend in panes.", def: ["ema20", "ema50", "vwap"], picks: [
    { key: "ema20", label: "EMA 20", src: "ema20" }, { key: "ema50", label: "EMA 50", src: "ema50" }, { key: "sma20", label: "SMA 20", src: "sma20", dashed: true },
    { key: "vwap", label: "VWAP", src: "vwap", dashed: true },
    { key: "adx", label: "ADX 14", src: "adx", pane: "ADX", refs: [{ price: 25, title: "25" }] }, { key: "dip", label: "DI+", src: "di_plus", pane: "ADX" }, { key: "dim", label: "DI−", src: "di_minus", pane: "ADX" },
    { key: "st", label: "Supertrend 10,3 (direction)", src: "supertrend_dir", pane: "Supertrend" },
  ] },
  { fam: "Momentum", note: "Oscillators in their own panes.", def: ["rsi", "macd", "macds"], picks: [
    { key: "rsi", label: "RSI 14", src: "rsi", pane: "RSI", refs: [{ price: 70, title: "70" }, { price: 30, title: "30" }] },
    { key: "macd", label: "MACD 12/26", src: "macd", pane: "MACD" }, { key: "macds", label: "MACD signal 9", src: "macd_signal", pane: "MACD" },
    { key: "macdh", label: "MACD histogram", src: "macd_hist", pane: "MACD", hist: true }, { key: "roc", label: "ROC 10", src: "roc", pane: "ROC", refs: [{ price: 0, title: "0" }] },
  ] },
  { fam: "Volatility", note: "Bands on price; volatility measures in panes.", def: ["bbu", "bbl", "atr"], picks: [
    { key: "bbu", label: "Bollinger upper", src: "bb_up", dashed: true }, { key: "bbm", label: "Bollinger middle", src: "bb_mid" }, { key: "bbl", label: "Bollinger lower", src: "bb_lo", dashed: true },
    { key: "atr", label: "ATR 14", src: "atr", pane: "ATR" }, { key: "atrp", label: "ATR % of price", src: "atr_pct", pane: "ATR %" },
    { key: "bw", label: "Bollinger bandwidth", src: "bandwidth", pane: "Bandwidth" }, { key: "chop", label: "Choppiness 14", src: "chop", pane: "Choppiness", refs: [{ price: 61.8, title: "61.8" }, { price: 38.2, title: "38.2" }] },
    { key: "er", label: "Efficiency ratio 10", src: "er", pane: "Efficiency" },
  ] },
  { fam: "Participation", note: "From the near-month futures (index volume is not published).", def: ["vol", "obv"], picks: [
    { key: "vol", label: "Volume (futures)", src: "volume", pane: "Volume", hist: true }, { key: "obv", label: "OBV", src: "obv", pane: "OBV" },
    { key: "rvol", label: "Relative volume", src: "rvol", pane: "Rel. volume", refs: [{ price: 1, title: "1" }] }, { key: "oi", label: "Futures OI", src: "fut_oi", pane: "Futures OI" },
    { key: "basis", label: "Futures basis", src: "basis", pane: "Basis" },
  ] },
  { fam: "Structure", note: "Swings, zigzag, support and resistance, opening range.", def: ["zz", "zones", "or"], picks: [
    { key: "swings", label: "Swing highs and lows", special: "swings" }, { key: "zz", label: "Zigzag", special: "zigzag" },
    { key: "zones", label: "Support and resistance zones", special: "zones" }, { key: "or", label: "Opening range", special: "or" },
  ] },
  { fam: "Options", note: "Per strike, from the latest option chain (nearest expiry).", def: ["ce_oi", "pe_oi"], picks: [
    { key: "ce_oi", label: "CE OI" }, { key: "pe_oi", label: "PE OI" }, { key: "ce_volume", label: "CE volume" }, { key: "pe_volume", label: "PE volume" },
    { key: "ce_iv", label: "CE IV" }, { key: "pe_iv", label: "PE IV" }, { key: "ce_delta", label: "CE delta" }, { key: "pe_delta", label: "PE delta" },
    { key: "ce_gamma", label: "CE gamma" }, { key: "pe_gamma", label: "PE gamma" }, { key: "ce_theta", label: "CE theta" }, { key: "pe_theta", label: "PE theta" },
    { key: "ce_vega", label: "CE vega" }, { key: "pe_vega", label: "PE vega" }, { key: "ce_spread_pct", label: "CE spread %" }, { key: "pe_spread_pct", label: "PE spread %" },
  ] },
  { fam: "Forecast", note: "ORACLE random-walk baseline, UNCALIBRATED. Never a gate input.", def: ["p10", "p50", "p90"], picks: [
    { key: "p10", label: "ORACLE P10" }, { key: "p50", label: "ORACLE P50" }, { key: "p90", label: "ORACLE P90" },
  ] },
  { fam: "Context", note: "Display only. Lines are % change through today from the provider's intraday closes.", def: ["^GSPC", "INR=X", "CL=F"], picks: [] },
];

function Picker({ picks, sel, setSel }: { picks: { key: string; label: string }[]; sel: string[]; setSel: (x: string[]) => void }) {
  return (
    <div className="picker" role="group" aria-label="Indicators">
      {picks.map((p) => {
        const on = sel.includes(p.key);
        return <button key={p.key} className={on ? "on" : ""} aria-pressed={on} onClick={() => setSel(on ? sel.filter((k) => k !== p.key) : [...sel, p.key])}>{on ? "✓ " : ""}{p.label}</button>;
      })}
      <button className="link" onClick={() => setSel([])}>Clear</button>
    </div>
  );
}

const usePick = (id: string, def: string[]) => {
  const [sel, setSel] = useState<string[]>(() => { try { const v = localStorage.getItem(`qe.studio.${id}`); return v ? JSON.parse(v) : def; } catch { return def; } });
  useEffect(() => { try { localStorage.setItem(`qe.studio.${id}`, JSON.stringify(sel)); } catch { /* ignore */ } }, [id, sel]);
  return [sel, setSel] as const;
};

function FamilyPanel({ f, d, u }: { f: typeof FAMILIES[number]; d: any; u: string }) {
  const [sel, setSel] = usePick(f.fam, f.def);
  if (f.fam === "Options") return <OptionsFamily f={f} u={u} sel={sel} setSel={setSel} />;
  if (f.fam === "Context") return <ContextFamily f={f} sel={sel} setSel={setSel} />;
  if (f.fam === "Forecast") return <ForecastFamily f={f} d={d} u={u} sel={sel} setSel={setSel} />;
  const chosen = f.picks.filter((p) => sel.includes(p.key));
  const line = (p: Pick, i: number): Line => ({ key: p.key, label: p.label, color: PAL[i % PAL.length], values: d.series?.[p.src!] ?? [], dashed: p.dashed, hist: p.hist });
  const overlays = chosen.filter((p) => p.src && !p.pane).map(line);
  const paneNames = [...new Set(chosen.filter((p) => p.pane).map((p) => p.pane!))];
  const panes: Pane[] = paneNames.map((n) => { const ps = chosen.filter((p) => p.pane === n); return { label: n, lines: ps.map((p) => line(p, f.picks.indexOf(p))), refs: ps.find((p) => p.refs)?.refs }; });
  const st = d.structure ?? {};
  const marks: Mark[] = sel.includes("swings") ? (st.swings ?? []).map((s: any) => ({ t: d.t[s.i], above: s.kind === "H", color: s.kind === "H" ? "#d4553f" : "#2e9e6a", text: s.kind === "H" ? "SH" : "SL", shape: "circle" as const })) : [];
  const extras: Extra[] = sel.includes("zigzag") && st.swings?.length > 1 ? [{ label: "zigzag", color: "#7d6be0", points: st.swings.map((s: any) => ({ t: d.t[s.i], price: s.price })) }] : [];
  const plines: PLine[] = [
    ...(sel.includes("zones") ? (st.zones ?? []).map((z: any) => ({ price: z.price, title: `zone ×${z.touches}`, color: "rgba(60,91,214,0.7)", dashed: true })) : []),
    ...(sel.includes("or") && st.orh ? [{ price: st.orh, title: "OR high", color: "#d49a2a" }, { price: st.orl, title: "OR low", color: "#d49a2a" }] : []),
  ];
  return (
    <Card title={`${f.fam} · ${f.picks.length} indicators`} className="span2">
      <Picker picks={f.picks} sel={sel} setSel={setSel} />
      <StudyChart d={d} overlays={overlays} panes={panes} marks={marks} extras={extras} plines={plines} height={260}
        bands={sel.includes("bbu") && sel.includes("bbl") ? [{ hi: d.series?.bb_up ?? [], lo: d.series?.bb_lo ?? [], color: "rgba(128,128,128,0.12)" }] : []} />
      <Commentary lines={d.commentary?.[f.fam]} asOf={lastT(d)} />
      <p className="small muted">{f.note} {f.fam === "Structure" && st.sequence ? `Swing sequence ${st.sequence.replace("_", ", ")}; trend ${st.trend}.` : ""}</p>
    </Card>
  );
}

function optionLines(ch: any): string[] {
  const rows: any[] = ch.rows ?? [];
  if (!rows.length) return [];
  const sum = (k: string) => rows.reduce((a, r) => a + (r[k] ?? 0), 0);
  const ce = sum("ce_oi"), pe = sum("pe_oi");
  const top = (k: string) => rows.reduce((b, r) => ((r[k] ?? -1) > (b?.[k] ?? -1) ? r : b), null as any);
  const tc = top("ce_oi"), tp = top("pe_oi");
  const out = [];
  if (ce > 0) out.push(`Put/call OI ratio across the shown strikes is ${fmt(pe / ce, 2)}: ${pe / ce > 1.2 ? "more puts than calls are open" : pe / ce < 0.8 ? "more calls than puts are open" : "calls and puts are roughly balanced"}.`);
  if (tc) out.push(`Most call OI at ${fmt(tc.strike, 0)} (often read as resistance); most put OI at ${fmt(tp?.strike, 0)} (often read as support).`);
  const atm = rows.reduce((b, r) => (Math.abs(r.strike - ch.spot) < Math.abs(b.strike - ch.spot) ? r : b), rows[0]);
  if (atm?.ce_iv != null && atm?.pe_iv != null) out.push(`At the ${fmt(atm.strike, 0)} strike nearest spot, call IV ${fmt(atm.ce_iv, 1)}% and put IV ${fmt(atm.pe_iv, 1)}%${atm.pe_iv > atm.ce_iv ? ": puts are priced richer" : atm.ce_iv > atm.pe_iv ? ": calls are priced richer" : ""}.`);
  return out;
}

function forecastLines(fc: any[]): string[] {
  const h30 = fc.find((x) => x.horizon_min === 30) ?? fc[fc.length - 1];
  const span = h30.p90 - h30.p10;
  return [`For ${h30.horizon_min} minutes ahead the baseline centre is ${fmt(h30.p50, 1)} (${h30.p50 - h30.spot >= 0 ? "+" : ""}${fmt(h30.p50 - h30.spot, 1)} pts), with a P10–P90 range of ${fmt(h30.p10, 0)}–${fmt(h30.p90, 0)} (${fmt(span, 0)} pts wide).`,
    "This is a random-walk baseline scaled by recent volatility. It is UNCALIBRATED and says how far price might travel, not which way."];
}

function OptionsFamily({ f, u, sel, setSel }: any) {
  const { data } = usePoll<any>(`/api/options/${u}`, 6000);
  const ch = data?.chains?.[0];
  const rows: any[] = ch?.rows ?? [];
  const chosen = f.picks.filter((p: Pick) => sel.includes(p.key));
  const scaleGroups = [...new Set(chosen.map((p: Pick) => p.key.slice(3)))] as string[];
  return (
    <Card title={`Options · ${f.picks.length} indicators`} className="span2" right={ch && <span className="small">expiry {ch.expiry} · spot {fmt(ch.spot, 0)}</span>}>
      <Picker picks={f.picks} sel={sel} setSel={setSel} />
      {!ch ? <Empty>No option chain yet.</Empty> : !chosen.length ? <Empty>Pick one or more indicators.</Empty> :
        scaleGroups.map((g) => (
          <div key={g}>
            <h4>{g.replace("_", " ").toUpperCase()} by strike</h4>
            <LineChart height={180} refs={ch.spot ? [{ x: ch.spot, label: "spot", color: "var(--ink)", dash: false }] : []}
              yFmt={(v) => fmt(v, Math.abs(v) < 1 ? 4 : 1)}
              series={chosen.filter((p: Pick) => p.key.slice(3) === g).map((p: Pick, i: number) => ({ name: p.label, color: p.key.startsWith("ce") ? "var(--c2)" : "var(--c5)", points: rows.map((r) => ({ x: r.strike, y: r[p.key] })) }))} />
          </div>
        ))}
      {ch && <Commentary lines={optionLines(ch)} asOf={ch.captured_ms} />}
      <p className="small muted">{f.note} Each measure gets its own chart because their scales differ.</p>
    </Card>
  );
}

function ForecastFamily({ f, d, u, sel, setSel }: any) {
  const { data: rg } = usePoll<any>("/api/regime", 8000);
  const fc = (rg?.forecasts?.[u] ?? []).filter((x: any) => x.horizon !== "close").sort((a: any, b: any) => a.horizon_min - b.horizon_min);
  const extras: Extra[] = !fc.length ? [] : f.picks.filter((p: Pick) => sel.includes(p.key)).map((p: Pick, i: number) => ({
    label: p.label, color: p.key === "p50" ? "#7d6be0" : "rgba(125,107,224,0.6)", dashed: p.key !== "p50",
    points: [{ t: fc[0].vintage_ms, price: fc[0].spot }, ...fc.map((x: any) => ({ t: x.valid_until_ms, price: x[p.key] }))],
  }));
  return (
    <Card title={`Forecast · ${f.picks.length} indicators`} className="span2" right={<Badge kind="warn">UNCALIBRATED</Badge>}>
      <Picker picks={f.picks} sel={sel} setSel={setSel} />
      {!fc.length ? <Empty>No ORACLE forecast yet.</Empty> : <StudyChart d={d} extras={extras} height={260}
        bands={[{ hi: [{ t: fc[0].vintage_ms, price: fc[0].spot }, ...fc.map((x: any) => ({ t: x.valid_until_ms, price: x.p90 }))],
                  lo: [{ t: fc[0].vintage_ms, price: fc[0].spot }, ...fc.map((x: any) => ({ t: x.valid_until_ms, price: x.p10 }))], color: "rgba(125,107,224,0.16)" }]} />}
      {fc.length > 0 && <Commentary lines={forecastLines(fc)} asOf={fc[0].vintage_ms} />}
      <p className="small muted">{f.note} Horizons from 1 minute to 60 minutes.</p>
    </Card>
  );
}

function ContextFamily({ f, sel, setSel }: any) {
  const { data } = usePoll<any>("/api/context/markets", 30000);
  const picks = (data?.markets ?? []).map((m: any) => ({ key: m.symbol, label: m.label }));
  const chosen = (data?.markets ?? []).filter((m: any) => sel.includes(m.symbol) && m.spark?.length > 1);
  return (
    <Card title={`Context · ${picks.length || "—"} instruments`} className="span2" right={<Badge kind="warn">CONTEXT ONLY · DELAYED</Badge>}>
      {picks.length ? <Picker picks={picks} sel={sel} setSel={setSel} /> : <Empty>Context feeds not loaded.</Empty>}
      {chosen.length ? <LineChart height={220} zero xFmt={(v) => `${v}`} yFmt={(v) => fmt(v, 2) + "%"}
        series={chosen.map((m: any, i: number) => ({ name: m.label, color: PAL[i % PAL.length], points: m.spark.map((v: number, j: number) => ({ x: j, y: (v / m.spark[0] - 1) * 100 })) }))} />
        : picks.length ? <Empty>Pick one or more instruments with data.</Empty> : null}
      {chosen.length > 0 && <Commentary lines={chosen.map((m: any) => `${m.label}: ${m.change_pct == null ? "no change figure" : `${m.change_pct >= 0 ? "up" : "down"} ${fmt(Math.abs(m.change_pct), 2)}% against its previous close`}${m.spark?.length > 1 ? `, ${m.spark[m.spark.length - 1] >= m.spark[0] ? "higher" : "lower"} than its first point today` : ""}.`)} />}
      <p className="small muted">{f.note} The x-axis counts the provider's 5-minute points; markets in other time zones are not aligned to IST.</p>
    </Card>
  );
}

/* ---------- Running commentary (interpretation, not a signal) ---------- */
export function Commentary({ lines, asOf }: { lines?: string[]; asOf?: number }) {
  if (!lines?.length) return null;
  return (
    <div className="commentary" aria-live="polite">
      <h4>What this chart says now{asOf ? ` · ${istTime(asOf)} IST` : ""} <Badge kind="info">INTERPRETATION · NOT A SIGNAL</Badge></h4>
      <ul>{lines.map((l, i) => <li key={i}>{l}</li>)}</ul>
    </div>
  );
}
const lastT = (d: any) => d?.t?.[d.t.length - 1];

/* ---------- Dedicated panels ---------- */
const lastOf = (xs?: (number | null)[]) => { if (!xs) return null; for (let i = xs.length - 1; i >= 0; i--) if (xs[i] != null) return xs[i]; return null; };
const warm = (xs: (number | null)[] | undefined, need: string) => (!xs || xs.every((v) => v == null) ? <p className="small warnline">Warming up: needs {need}. Switch to 1-minute bars for more history.</p> : null);
const Research = ({ subjective }: { subjective?: boolean }) => <span className="chips">{subjective && <Badge kind="warn">SUBJECTIVE</Badge>}<Badge kind="info">RESEARCH ONLY</Badge></span>;

function BollingerPanel({ d }: { d: any }) {
  const s = d.series; const c = lastOf(d.close), up = lastOf(s.bb_up), lo = lastOf(s.bb_lo);
  const pb = c != null && up != null && lo != null && up !== lo ? (c - lo) / (up - lo) : null;
  return (
    <Card title="Bollinger Bands (20, 2)" right={<Research />}>
      {warm(s.bb_up, "20 bars")}
      <StudyChart d={d} height={240} overlays={[
        { key: "u", label: "upper", color: "#3aa0b8", values: s.bb_up, dashed: true }, { key: "m", label: "middle (SMA 20)", color: "#d49a2a", values: s.bb_mid },
        { key: "l", label: "lower", color: "#3aa0b8", values: s.bb_lo, dashed: true }]}
        bands={[{ hi: s.bb_up ?? [], lo: s.bb_lo ?? [], color: "rgba(58,160,184,0.12)" }]}
        panes={[{ label: "Bandwidth", lines: [{ key: "bw", label: "bandwidth %", color: "#7d6be0", values: s.bandwidth }] }]} />
      <p className="small">%B <b>{fmt(pb, 2)}</b> (0 = lower band, 1 = upper band) · bandwidth <b>{fmt(lastOf(s.bandwidth), 2)}</b></p>
      <Commentary lines={d.commentary?.bollinger} asOf={lastT(d)} />
    </Card>
  );
}

function IchimokuPanel({ d }: { d: any }) {
  const k = d.ichimoku ?? {};
  const n = d.t.length; const c = lastOf(d.close);
  const a = k.span_a?.[n - 1], b = k.span_b?.[n - 1];
  const pos = c == null || a == null || b == null ? "cloud not formed at the current bar yet (needs 52 bars)" : c > Math.max(a, b) ? "price above the cloud" : c < Math.min(a, b) ? "price below the cloud" : "price inside the cloud";
  return (
    <Card title="Ichimoku Kinko Hyo (9, 26, 52)" right={<Research />}>
      {warm(k.span_b, "52 bars for span B (4 h 20 m of 5-minute bars)")}
      <StudyChart d={d} height={260} overlays={[
        { key: "tk", label: "Tenkan 9", color: "#d4553f", values: k.tenkan ?? [], width: 1 }, { key: "kj", label: "Kijun 26", color: "#3c5bd6", values: k.kijun ?? [], width: 1 },
        { key: "sa", label: "Span A", color: "rgba(46,158,106,0.9)", values: k.span_a ?? [], time: d.t_ext, dashed: true },
        { key: "sb", label: "Span B", color: "rgba(212,85,63,0.9)", values: k.span_b ?? [], time: d.t_ext, dashed: true },
        { key: "ck", label: "Chikou", color: "#8a8f2a", values: k.chikou ?? [], width: 1 }]}
        bands={[{ hi: k.span_a ?? [], lo: k.span_b ?? [], time: d.t_ext, color: "rgba(46,158,106,0.16)", color2: "rgba(212,85,63,0.16)" }]} />
      <p className="small">Now: <b>{pos}</b>. Tenkan {fmt(lastOf(k.tenkan), 1)} · Kijun {fmt(lastOf(k.kijun), 1)}. Spans are drawn 26 bars ahead, as in the standard method.</p>
      <Commentary lines={d.commentary?.ichimoku} asOf={lastT(d)} />
    </Card>
  );
}

function MacdPanel({ d }: { d: any }) {
  const s = d.series; const m = lastOf(s.macd), g = lastOf(s.macd_signal);
  return (
    <Card title="MACD (12, 26, 9)" right={<Research />}>
      {warm(s.macd_signal, "35 bars")}
      <StudyChart d={d} height={180} panes={[{ label: "MACD", refs: [{ price: 0, title: "0" }], lines: [
        { key: "m", label: "MACD", color: "#3c5bd6", values: s.macd }, { key: "s", label: "signal", color: "#d49a2a", values: s.macd_signal },
        { key: "h", label: "histogram", color: "#999", values: s.macd_hist, hist: true }] }]} />
      <p className="small">MACD <b>{fmt(m, 2)}</b> · signal <b>{fmt(g, 2)}</b> · {m != null && g != null ? (m >= g ? "MACD above signal" : "MACD below signal") : "—"}</p>
      <Commentary lines={d.commentary?.macd} asOf={lastT(d)} />
    </Card>
  );
}

function PatternsPanel({ d }: { d: any }) {
  const ps: any[] = d.patterns ?? [];
  const col = (b: string) => (b === "bullish" ? "#2e9e6a" : b === "bearish" ? "#d4553f" : "#999");
  return (
    <Card title={`Candlestick patterns · ${ps.length} today`} right={<Research />}>
      <StudyChart d={d} height={240} marks={ps.map((p) => ({ t: d.t[p.i], above: p.bias !== "bullish", color: col(p.bias), text: p.name, shape: p.bias === "neutral" ? "circle" : undefined }))} />
      <Table dense cols={[
        { k: "t", label: "Time", r: (p) => istTime(d.t[p.i]) }, { k: "name", label: "Pattern" },
        { k: "bias", label: "Textbook bias", r: (p) => <Badge kind={p.bias === "bullish" ? "ok" : p.bias === "bearish" ? "bad" : "muted"}>{p.bias}</Badge> }, { k: "desc", label: "Shape rule" },
      ]} rows={[...ps].reverse().slice(0, 12)} />
      <p className="small muted">Shape rules only: Doji, hammer, hanging man, shooting star, inverted hammer, marubozu, engulfing, harami, morning and evening star, three soldiers and crows. Their hit rate on this market has not been measured.</p>
      <Commentary lines={d.commentary?.patterns} asOf={lastT(d)} />
    </Card>
  );
}

function GannPanel({ d }: { d: any }) {
  const g = d.gann;
  if (!g) return <Card title="Gann fan and Square of 9" right={<Research subjective />}><Empty>Needs at least one confirmed swing.</Empty></Card>;
  const extras: Extra[] = g.fan.map((f: any, i: number) => ({ label: f.label, color: f.label === "1x1" ? "#d49a2a" : `rgba(125,107,224,${0.35 + 0.05 * i})`, dashed: f.label !== "1x1",
    points: f.points.map((p: any) => ({ t: d.t[p.i], price: p.price })) }));
  return (
    <Card title="Gann fan and Square of 9" right={<Research subjective />}>
      <StudyChart d={d} height={260} extras={extras} plines={g.square_of_9.map((q: any) => ({ price: q.price, title: `Sq9 ${q.deg > 0 ? "+" : ""}${q.deg}°`, color: "rgba(138,143,42,0.7)", dashed: true }))} />
      <p className="small">Pivot: swing {g.pivot.kind === "L" ? "low" : "high"} {fmt(g.pivot.price, 1)} at {istTime(d.t[g.pivot.i])}. Scale: 1x1 = {fmt(g.scale_per_bar, 2)} points per bar.</p>
      <p className="small muted">Method: {g.method}</p>
      <Commentary lines={d.commentary?.gann} asOf={lastT(d)} />
    </Card>
  );
}

function ElliottPanel({ d }: { d: any }) {
  const e = d.elliott ?? {};
  const w: any[] = e.waves ?? [];
  const ok = e.status?.startsWith("CANDIDATE");
  return (
    <Card title="Elliott wave (candidate count)" right={<span className="chips"><Badge kind={ok ? "warn" : "muted"}>{e.status ?? "—"}</Badge><Research subjective /></span>}>
      <StudyChart d={d} height={240} extras={w.length ? [{ label: e.pattern ?? "count", color: "#7d6be0", points: w.map((x) => ({ t: d.t[x.i], price: x.price })) }] : []}
        marks={w.map((x) => ({ t: d.t[x.i], above: x.kind === "H", color: "#7d6be0", text: x.label, shape: "circle" as const }))} />
      {e.rules?.length ? <Table dense cols={[{ k: "rule", label: "Rule checked" }, { k: "pass", label: "Result", r: (r) => <Badge kind={r.pass ? "ok" : "bad"}>{r.pass ? "PASS" : "FAIL"}</Badge> }]} rows={e.rules} /> : null}
      <p className="small muted">{e.pattern ? `Pattern: ${e.pattern}. ` : ""}Method: {e.method} A candidate count is not a forecast and is not confirmed.</p>
      <Commentary lines={d.commentary?.elliott} asOf={lastT(d)} />
    </Card>
  );
}

function FibonacciPanel({ d }: { d: any }) {
  const f = d.fibonacci;
  if (!f) return <Card title="Fibonacci retracement and extension" right={<Research />}><Empty>Needs two confirmed swings.</Empty></Card>;
  return (
    <Card title="Fibonacci retracement and extension" right={<Research />}>
      <StudyChart d={d} height={260} extras={[{ label: "leg", color: "#7d6be0", points: [{ t: d.t[f.from.i], price: f.from.price }, { t: d.t[f.to.i], price: f.to.price }] }]}
        plines={f.levels.map((x: any) => ({ price: x.price, title: `${x.kind === "extension" ? "ext " : ""}${(x.ratio * 100).toFixed(1)}%`, color: x.kind === "extension" ? "rgba(194,65,122,0.7)" : x.ratio === 0.618 || x.ratio === 0.5 ? "#d49a2a" : "rgba(60,91,214,0.6)", dashed: x.kind === "extension" }))} />
      <p className="small">Leg {f.direction}: {fmt(f.from.price, 1)} ({istTime(d.t[f.from.i])}) → {fmt(f.to.price, 1)} ({istTime(d.t[f.to.i])}).</p>
      <p className="small muted">{f.method}</p>
      <Commentary lines={d.commentary?.fibonacci} asOf={lastT(d)} />
    </Card>
  );
}

/* ---------- The tab ---------- */
export function IndicatorStudio({ focus }: { focus: string }) {
  const [u, setU] = useState(focus);
  const [tf, setTf] = useState(5);
  useEffect(() => setU(focus), [focus]);
  const { data: d, error } = usePoll<any>(`/api/studies/${u}?tf=${tf}`, 10000);
  const ok = !!d?.t?.length;
  const famCount = useMemo(() => FAMILIES.length, []);
  return (
    <div className="stack">
      <div className="card studio-bar">
        <nav className="subtabs inline" aria-label="Index">
          {["NIFTY", "BANKNIFTY"].map((x) => <button key={x} className={x === u ? "on" : ""} onClick={() => setU(x)}>{x}</button>)}
          <span className="muted small"> · bars</span>
          {[1, 5, 15].map((x) => <button key={x} className={x === tf ? "on" : ""} onClick={() => setTf(x)}>{x} min</button>)}
        </nav>
        <p className="small muted">{famCount} indicator families with pickers, then 7 dedicated studies. <Badge kind="info">RESEARCH ONLY</Badge> Nothing on this tab feeds the regime, strategy, risk or supervisor services. {ok && `${d.t.length} closed bars, last ${istTime(d.t[d.t.length - 1])}.`}</p>
      </div>
      {!ok ? <Empty>{error ?? "No closed bars yet. Start a session from Session…"}</Empty> : <>
        <h3 className="studio-h">Indicator families</h3>
        <div className="stack">{FAMILIES.map((f) => <FamilyPanel key={f.fam} f={f} d={d} u={u} />)}</div>
        <h3 className="studio-h">Dedicated studies</h3>
        <div className="stack">
          <BollingerPanel d={d} /><IchimokuPanel d={d} /><MacdPanel d={d} /><PatternsPanel d={d} />
          <FibonacciPanel d={d} /><GannPanel d={d} /><ElliottPanel d={d} />
        </div>
      </>}
    </div>
  );
}
