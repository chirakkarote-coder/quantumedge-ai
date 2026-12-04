/* A candle chart with overlay lines, horizontal levels, sloped segments and markers (used by
   Chart Patterns and the Scalping Engine). Times are exchange ms; the axis shows IST. */
import { useEffect, useRef } from "react";
import { CandlestickSeries, ColorType, createChart, createSeriesMarkers, IChartApi, IPriceLine, ISeriesApi, LineSeries, LineStyle, UTCTimestamp } from "lightweight-charts";

const T = (ms: number) => (ms / 1000 + 19800) as UTCTimestamp;

export type Bar = { t: number; o: number; h: number; l: number; c: number };
export type Overlay = { label: string; color: string; values: (number | null)[]; dashed?: boolean; width?: number };
export type Level = { price: number; label: string; color: string; dashed?: boolean };
export type Segment = { label: string; color: string; pts: [number, number][]; dashed?: boolean };
export type Marker = { t: number; above: boolean; color: string; text: string; shape?: "arrowUp" | "arrowDown" | "circle" | "square" };

export function LevelChart({ bars, overlays = [], levels = [], segments = [], markers = [], height = 360, aria }: {
  bars: Bar[]; overlays?: Overlay[]; levels?: Level[]; segments?: Segment[]; markers?: Marker[]; height?: number; aria: string;
}) {
  const el = useRef<HTMLDivElement>(null);
  const chart = useRef<IChartApi | null>(null);
  const candles = useRef<ISeriesApi<"Candlestick"> | null>(null);
  const extra = useRef<ISeriesApi<any>[]>([]);
  const plines = useRef<IPriceLine[]>([]);
  const mk = useRef<any>(null);
  const fitted = useRef(0);

  useEffect(() => {
    if (!el.current) return;
    const css = getComputedStyle(document.documentElement);
    const c = createChart(el.current, {
      autoSize: true,
      layout: { background: { type: ColorType.Solid, color: "transparent" }, textColor: css.getPropertyValue("--muted").trim() || "#999" },
      grid: { vertLines: { color: "rgba(128,128,128,0.12)" }, horzLines: { color: "rgba(128,128,128,0.12)" } },
      timeScale: { timeVisible: true, secondsVisible: false }, rightPriceScale: { borderVisible: false },
    });
    candles.current = c.addSeries(CandlestickSeries, { upColor: "#2e9e6a", downColor: "#d4553f", borderVisible: false, wickUpColor: "#2e9e6a", wickDownColor: "#d4553f" });
    mk.current = createSeriesMarkers(candles.current, []);
    chart.current = c;
    return () => { c.remove(); chart.current = null; candles.current = null; extra.current = []; plines.current = []; };
  }, []);

  useEffect(() => {
    const c = chart.current, cs = candles.current;
    if (!c || !cs) return;
    cs.setData(bars.map((b) => ({ time: T(b.t), open: b.o, high: b.h, low: b.l, close: b.c })));
    extra.current.forEach((s) => c.removeSeries(s));
    extra.current = [];
    const add = (color: string, dashed?: boolean, width = 1) =>
      c.addSeries(LineSeries, { color, lineWidth: width as any, lineStyle: dashed ? LineStyle.Dashed : LineStyle.Solid, lastValueVisible: false, priceLineVisible: false, crosshairMarkerVisible: false });
    for (const o of overlays) {
      const s = add(o.color, o.dashed, o.width ?? 1);
      s.setData(bars.map((b, i) => (o.values[i] == null ? { time: T(b.t) } : { time: T(b.t), value: o.values[i] as number })));
      extra.current.push(s);
    }
    for (const g of segments) {
      const pts = [...g.pts].sort((a, b) => a[0] - b[0]).filter((p, i, a) => i === 0 || p[0] !== a[i - 1][0]);
      if (pts.length < 2) continue;
      const s = add(g.color, g.dashed, 2);
      s.setData(pts.map(([t, v]) => ({ time: T(t), value: v })));
      extra.current.push(s);
    }
    plines.current.forEach((p) => cs.removePriceLine(p));
    plines.current = levels.filter((l) => l.price != null && isFinite(l.price)).map((l) =>
      cs.createPriceLine({ price: l.price, color: l.color, lineWidth: 1, lineStyle: l.dashed ? LineStyle.Dashed : LineStyle.Solid, axisLabelVisible: true, title: l.label }));
    mk.current?.setMarkers([...markers].sort((a, b) => a.t - b.t).map((m) => ({
      time: T(m.t), position: m.above ? "aboveBar" : "belowBar", color: m.color, shape: m.shape ?? (m.above ? "arrowDown" : "arrowUp"), text: m.text,
    })));
    if (bars.length && (fitted.current === 0 || Math.abs(bars.length - fitted.current) > 30)) {
      c.timeScale().fitContent();
      fitted.current = bars.length;
    }
  }, [bars, overlays, levels, segments, markers]);

  return <div ref={el} style={{ height }} className="chart" aria-label={aria} />;
}

export const COL = { pos: "#2e9e6a", neg: "#d4553f", vwap: "#c2417a", sd1: "rgba(194,65,122,0.45)", sd2: "rgba(194,65,122,0.3)",
  ema9: "#d49a2a", ema20: "#3aa0b8", or: "#7d6be0", prof: "#3c5bd6", lvn: "rgba(128,128,128,0.7)", prev: "#b07d2a", entry: "#3c5bd6", neutral: "#888" };
