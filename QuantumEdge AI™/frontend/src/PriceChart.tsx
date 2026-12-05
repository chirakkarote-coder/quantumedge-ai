import { useEffect, useRef, useState } from "react";
import { CandlestickSeries, ColorType, createChart, HistogramSeries, IChartApi, ISeriesApi, LineSeries, LineStyle, UTCTimestamp } from "lightweight-charts";
import { fmt, get, istTime } from "./api";
import { barLength, dayPad, useChartWindow } from "./charts";
import { Band, bandPts, fcQ, FC_CHART_MAX_MIN } from "./band";

/** Chart intervals in seconds. 1, 5 and 15 minutes come from the main candle book; the others are
 * built from the recorded index prints (DhanHQ sends several prints a second while the market is open). */
export const INTERVALS: [number, string][] = [[5, "5s"], [15, "15s"], [30, "30s"], [60, "1m"], [180, "3m"], [300, "5m"], [900, "15m"]];
const ivLong = (s: number) => (s < 60 ? `${s}-second` : `${s / 60}-minute`);
function loadIv(): number {
  try { const v = Number(localStorage.getItem("qe.chartInterval")); return INTERVALS.some((x) => x[0] === v) ? v : 60; } catch { return 60; }
}

export function IntervalPicker({ value, onChange }: { value: number; onChange: (s: number) => void }) {
  return (
    <div className="seg" role="group" aria-label="Chart interval">
      {INTERVALS.map(([s, l]) => <button key={s} className={s === value ? "on" : ""} aria-pressed={s === value} onClick={() => onChange(s)}
        title={s < 60 ? "Built from the recorded index prints" : s === 180 ? "Built from the recorded index prints" : "From the main candle book"}>{l}</button>)}
    </div>
  );
}

/** Indicators the person can switch on or off (one, several or all); kept per browser. */
export const IND_OPTS: [string, string][] = [["ema20", "EMA 20"], ["ema50", "EMA 50"], ["vwap", "VWAP"], ["bb", "Bollinger 20,2"],
  ["oracle", "ORACLE band"], ["vol", "Volume"], ["rsi", "RSI 14"], ["macd", "MACD"], ["adx", "ADX / DI"]];
const IND_ALL = IND_OPTS.map((x) => x[0]);
function loadInd(): string[] {
  try { const v = JSON.parse(localStorage.getItem("qe.chartInd") ?? "null"); return Array.isArray(v) ? v.filter((x) => IND_ALL.includes(x)) : IND_ALL; } catch { return IND_ALL; }
}

export function IndicatorPicker({ value, onChange }: { value: string[]; onChange: (v: string[]) => void }) {
  const [open, setOpen] = useState(false);
  const flip = (k: string) => onChange(value.includes(k) ? value.filter((x) => x !== k) : [...value, k]);
  return (
    <div className="indpick">
      <button className="ghost xs" aria-expanded={open} onClick={() => setOpen(!open)}>Indicators ({value.length}/{IND_ALL.length}) ▾</button>
      {open && <div className="indpick-menu" role="group" aria-label="Indicators shown">
        <div className="row"><button className="ghost xs" onClick={() => onChange(IND_ALL)}>All</button><button className="ghost xs" onClick={() => onChange([])}>Price only</button></div>
        {IND_OPTS.map(([k, l]) => <label key={k}><input type="checkbox" checked={value.includes(k)} onChange={() => flip(k)} /> {l}</label>)}
      </div>}
    </div>
  );
}

const IST_OFFSET_S = 19800; // render exchange time (IST) on the axis
const T = (ms: number) => (ms / 1000 + IST_OFFSET_S) as UTCTimestamp;

const C = {
  ema20: "#d49a2a", ema50: "#3aa0b8", vwap: "#c2417a", bb: "rgba(128,128,128,0.55)",
  rsi: "#7d6be0", macd: "#3c5bd6", sig: "#d49a2a", adx: "#7d6be0", dip: "#2e9e6a", dim: "#d4553f",
};

/**
 * Chart 1 (price action) with overlays (EMA 20/50, VWAP, Bollinger 20,2), the
 * ORACLE P10/P50/P90 forecast lines, and indicator panes: volume (futures),
 * RSI 14, MACD 12/26/9 and ADX 14 with DI+/DI-.
 */
export default function PriceChart({ underlying, forecasts }: { underlying: string; forecasts?: any[] }) {
  const el = useRef<HTMLDivElement>(null);
  const chart = useRef<IChartApi | null>(null);
  const S = useRef<Record<string, ISeriesApi<any>>>({});
  const fc = useRef<ISeriesApi<"Line">[]>([]);
  const bands = useRef<{ bb?: Band; fc?: Band; fc50?: Band }>({});
  const [fcCal, setFcCal] = useState<boolean | null>(null);
  const [last, setLast] = useState<any>(null);
  const [iv, setIvState] = useState<number>(loadIv);
  const [ind, setIndState] = useState<string[]>(loadInd);
  const setInd = (v: string[]) => { setIndState(v); try { localStorage.setItem("qe.chartInd", JSON.stringify(v)); } catch { /* */ } };
  const [info, setInfo] = useState<{ n: number; asOf?: number; first?: number; lastT?: number }>({ n: 0 });
  const setIv = (s: number) => { setIvState(s); try { localStorage.setItem("qe.chartInterval", String(s)); } catch { /* */ } };
  const cw = useChartWindow();
  const cwRef = useRef(cw);
  const fitKey = useRef("");
  cwRef.current = cw;

  useEffect(() => {
    if (!el.current) return;
    const css = getComputedStyle(document.documentElement);
    const c = createChart(el.current, {
      autoSize: true,
      layout: { background: { type: ColorType.Solid, color: "transparent" }, textColor: css.getPropertyValue("--muted").trim() || "#999", panes: { separatorColor: "rgba(128,128,128,0.25)" } },
      grid: { vertLines: { color: "rgba(128,128,128,0.12)" }, horzLines: { color: "rgba(128,128,128,0.12)" } },
      timeScale: { timeVisible: true, secondsVisible: false, minBarSpacing: 0.05 },
      rightPriceScale: { borderVisible: false },
    });
    const line = (color: string, pane = 0, extra: any = {}) =>
      c.addSeries(LineSeries, { color, lineWidth: 1, lastValueVisible: false, priceLineVisible: false, crosshairMarkerVisible: false, ...extra }, pane);
    S.current.candles = c.addSeries(CandlestickSeries, { upColor: "#2e9e6a", downColor: "#d4553f", borderVisible: false, wickUpColor: "#2e9e6a", wickDownColor: "#d4553f" });
    bands.current.bb = new Band("rgba(128,128,128,0.10)");
    bands.current.fc = new Band("rgba(125,107,224,0.10)");
    bands.current.fc50 = new Band("rgba(125,107,224,0.24)");
    S.current.candles.attachPrimitive(bands.current.bb);
    S.current.candles.attachPrimitive(bands.current.fc);
    S.current.candles.attachPrimitive(bands.current.fc50);
    S.current.bbu = line(C.bb, 0, { lineStyle: LineStyle.Dotted });
    S.current.bbl = line(C.bb, 0, { lineStyle: LineStyle.Dotted });
    S.current.ema20 = line(C.ema20, 0, { lineWidth: 2 });
    S.current.ema50 = line(C.ema50, 0, { lineWidth: 2 });
    S.current.vwap = line(C.vwap, 0, { lineWidth: 2, lineStyle: LineStyle.Dashed });
    fc.current = ["P90", "P50", "P10"].map((t, i) =>
      c.addSeries(LineSeries, { color: i === 1 ? "#7d6be0" : "rgba(125,107,224,0.55)", lineWidth: 2, lineStyle: i === 1 ? 0 : 2, title: `${t}`, lastValueVisible: false, priceLineVisible: false }));
    S.current.vol = c.addSeries(HistogramSeries, { color: "rgba(60,91,214,0.5)", priceFormat: { type: "volume" }, lastValueVisible: false, priceLineVisible: false }, 1);
    S.current.rsi = line(C.rsi, 2, { lineWidth: 2 });
    S.current.rsi.createPriceLine({ price: 70, color: "rgba(212,85,63,0.6)", lineStyle: LineStyle.Dashed, lineWidth: 1, axisLabelVisible: false, title: "70" });
    S.current.rsi.createPriceLine({ price: 30, color: "rgba(46,158,106,0.6)", lineStyle: LineStyle.Dashed, lineWidth: 1, axisLabelVisible: false, title: "30" });
    S.current.mh = c.addSeries(HistogramSeries, { lastValueVisible: false, priceLineVisible: false }, 3);
    S.current.macd = line(C.macd, 3, { lineWidth: 2 });
    S.current.sig = line(C.sig, 3);
    S.current.adx = line(C.adx, 4, { lineWidth: 2 });
    S.current.dip = line(C.dip, 4);
    S.current.dim = line(C.dim, 4);
    S.current.adx.createPriceLine({ price: 25, color: "rgba(128,128,128,0.6)", lineStyle: LineStyle.Dashed, lineWidth: 1, axisLabelVisible: false, title: "25" });
    const panes = c.panes();
    [300, 70, 80, 80, 80].forEach((h, i) => panes[i]?.setHeight(h));
    chart.current = c;
    return () => c.remove();
  }, []);

  useEffect(() => {
    let stop = false;
    fitKey.current = "";
    chart.current?.applyOptions({ timeScale: { secondsVisible: iv < 60 } });
    const tick = async () => {
      try {
        // Candles first, so the price shows at once; indicators follow when they arrive.
        const pInd = get(`/api/indicators/${underlying}?sec=${iv}`);
        pInd.catch(() => null);
        const d = await get(`/api/candles/${underlying}?sec=${iv}`);
        if (stop || !S.current.candles) return;
        const bt = d.bars.map((b: any) => b.start_ms);
        const pad = dayPad(bt, iv * 1000 || barLength(bt), cwRef.current);
        S.current.candles.setData([...d.bars.map((b: any) => ({ time: T(b.start_ms), open: b.open, high: b.high, low: b.low, close: b.close })),
          ...pad.map((t) => ({ time: T(t) }))].sort((a: any, b: any) => a.time - b.time));
        const key = `${iv}|${cwRef.current}|${bt.length ? Math.floor((bt[0] + 19800_000) / 864e5) : ""}`;
        if (bt.length && fitKey.current !== key) { chart.current?.timeScale().fitContent(); fitKey.current = key; }
        setInfo({ n: bt.length, asOf: d.as_of_ms, first: bt[0], lastT: d.bars.length ? d.bars[d.bars.length - 1].end_ms : undefined });
        const ind = await pInd;
        if (stop || !S.current.candles) return;
        const ser = (k: string) => (ind.t ?? []).map((t: number, i: number) => ind[k]?.[i] == null ? { time: T(t) } : { time: T(t), value: ind[k][i] });
        S.current.ema20.setData(ser("ema20")); S.current.ema50.setData(ser("ema50")); S.current.vwap.setData(ser("vwap"));
        S.current.bbu.setData(ser("bb_up")); S.current.bbl.setData(ser("bb_lo"));
        bands.current.bb?.setData(bandPts((ind.t ?? []).map(T), ind.bb_up ?? [], ind.bb_lo ?? []));
        S.current.rsi.setData(ser("rsi")); S.current.macd.setData(ser("macd")); S.current.sig.setData(ser("macd_signal"));
        S.current.adx.setData(ser("adx")); S.current.dip.setData(ser("di_plus")); S.current.dim.setData(ser("di_minus"));
        S.current.vol.setData((ind.t ?? []).map((t: number, i: number) => ({ time: T(t), value: ind.volume?.[i] ?? 0 })));
        S.current.mh.setData((ind.t ?? []).map((t: number, i: number) => ind.macd_hist?.[i] == null ? { time: T(t) } : { time: T(t), value: ind.macd_hist[i], color: ind.macd_hist[i] >= 0 ? "rgba(46,158,106,0.6)" : "rgba(212,85,63,0.6)" }));
        const n = (ind.t ?? []).length - 1;
        setLast(n >= 0 ? { ema20: ind.ema20[n], ema50: ind.ema50[n], vwap: ind.vwap[n], rsi: ind.rsi[n], macd: ind.macd[n], sig: ind.macd_signal[n], adx: ind.adx[n], dip: ind.di_plus[n], dim: ind.di_minus[n], atr: ind.atr[n], st: ind.supertrend[n], vs: ind.volume_source } : null);
      } catch { /* not running yet */ }
      if (!stop) setTimeout(tick, iv < 60 ? 2000 : 3000);
    };
    tick();
    return () => { stop = true; };
  }, [underlying, iv]);

  useEffect(() => {
    const on = (k: string) => ind.includes(k);
    const vis = (keys: string[], v: boolean) => keys.forEach((k) => S.current[k]?.applyOptions({ visible: v }));
    vis(["ema20"], on("ema20")); vis(["ema50"], on("ema50")); vis(["vwap"], on("vwap")); vis(["bbu", "bbl"], on("bb"));
    vis(["vol"], on("vol")); vis(["rsi"], on("rsi")); vis(["mh", "macd", "sig"], on("macd")); vis(["adx", "dip", "dim"], on("adx"));
    fc.current.forEach((x) => x.applyOptions({ visible: on("oracle") }));
    bands.current.bb?.setVisible(on("bb")); bands.current.fc?.setVisible(on("oracle")); bands.current.fc50?.setVisible(on("oracle"));
    const panes = chart.current?.panes() ?? [];
    (["vol", "rsi", "macd", "adx"] as const).forEach((k, i) => panes[i + 1]?.setHeight(on(k) ? (k === "vol" ? 70 : 80) : 1));
  }, [ind]);

  useEffect(() => {
    if (!forecasts?.length || !fc.current.length) return;
    const raw = forecasts.filter((f) => f.horizon !== "close" && f.horizon_min <= FC_CHART_MAX_MIN).sort((a, b) => a.horizon_min - b.horizon_min);
    if (!raw.length) return;
    const pts = raw.map((f) => ({ f, q: fcQ(f) }));
    setFcCal(pts.every((p) => p.q.cal));
    const t0 = T(raw[0].vintage_ms), s0 = raw[0].spot;
    (["p90", "p50", "p10"] as const).forEach((k, i) => {
      fc.current[i].setData([{ time: t0, value: s0 }, ...pts.map((p) => ({ time: T(p.f.valid_until_ms), value: p.q[k] }))]);
    });
    bands.current.fc?.setData([{ time: t0, hi: s0, lo: s0 }, ...pts.map((p) => ({ time: T(p.f.valid_until_ms), hi: p.q.p90, lo: p.q.p10 }))]);
    bands.current.fc50?.setData([{ time: t0, hi: s0, lo: s0 }, ...pts.map((p) => ({ time: T(p.f.valid_until_ms), hi: p.q.p75, lo: p.q.p25 }))]);
  }, [forecasts]);

  const sw = (c: string, dash = false) => <i className="sw" style={{ background: c, opacity: dash ? 0.7 : 1 }} />;
  return (
    <>
      <div className="chart-bar">
        <IntervalPicker value={iv} onChange={setIv} />
        <IndicatorPicker value={ind} onChange={setInd} />
        <span className="muted small">{info.n ? <>{info.n} bars · {istTime(info.first)} to {istTime(info.lastT)} IST · data as of {istTime(info.asOf)} IST</> : "no bars yet"}</span>
      </div>
      <div className="legend wrap">
        <span>{sw("#2e9e6a")}candles</span><span>{sw(C.ema20)}EMA 20 {fmt(last?.ema20, 1)}</span><span>{sw(C.ema50)}EMA 50 {fmt(last?.ema50, 1)}</span>
        <span>{sw(C.vwap)}VWAP {fmt(last?.vwap, 1)}</span><span>{sw(C.bb, true)}Bollinger 20,2</span><span>{sw("#7d6be0")}ORACLE next {FC_CHART_MAX_MIN} min: dark P25–P75 (half the time), light P10–P90 ({fcCal ? "calibrated today" : "uncalibrated"})</span>
      </div>
      <div className="chart tall" ref={el} aria-label={`${underlying} ${ivLong(iv)} candles, indicators and ORACLE forecast`} />
      <div className="small muted panes-note">
        <span>Panes below price: volume ({last?.vs ?? "futures"}) · RSI 14 <b>{fmt(last?.rsi, 1)}</b> · MACD 12/26/9 <b>{fmt(last?.macd, 2)}</b> / signal {fmt(last?.sig, 2)} · ADX 14 <b>{fmt(last?.adx, 1)}</b> (DI+ {fmt(last?.dip, 1)}, DI− {fmt(last?.dim, 1)}) · ATR 14 <b>{fmt(last?.atr, 1)}</b> · Supertrend 10,3 <b>{last?.st == null ? "—" : last.st > 0 ? "UP" : "DOWN"}</b></span>
      </div>
    </>
  );
}
