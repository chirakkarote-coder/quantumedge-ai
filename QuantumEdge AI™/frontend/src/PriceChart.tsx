import { useEffect, useRef } from "react";
import { CandlestickSeries, ColorType, createChart, IChartApi, ISeriesApi, LineSeries, UTCTimestamp } from "lightweight-charts";
import { get } from "./api";

const IST_OFFSET_S = 19800; // render exchange time (IST) on the axis

/** Chart 1 (price action) with the ORACLE P10/P50/P90 for the nearest horizons drawn as forecast lines. */
export default function PriceChart({ underlying, forecasts }: { underlying: string; forecasts?: any[] }) {
  const el = useRef<HTMLDivElement>(null);
  const chart = useRef<IChartApi | null>(null);
  const candles = useRef<ISeriesApi<"Candlestick"> | null>(null);
  const fc = useRef<ISeriesApi<"Line">[]>([]);

  useEffect(() => {
    if (!el.current) return;
    const css = getComputedStyle(document.documentElement);
    const c = createChart(el.current, {
      autoSize: true,
      layout: { background: { type: ColorType.Solid, color: "transparent" }, textColor: css.getPropertyValue("--muted").trim() || "#999" },
      grid: { vertLines: { color: "rgba(128,128,128,0.12)" }, horzLines: { color: "rgba(128,128,128,0.12)" } },
      timeScale: { timeVisible: true, secondsVisible: false },
      rightPriceScale: { borderVisible: false },
    });
    candles.current = c.addSeries(CandlestickSeries, { upColor: "#2e9e6a", downColor: "#d4553f", borderVisible: false, wickUpColor: "#2e9e6a", wickDownColor: "#d4553f" });
    fc.current = ["P90", "P50", "P10"].map((t, i) =>
      c.addSeries(LineSeries, { color: i === 1 ? "#7d6be0" : "rgba(125,107,224,0.55)", lineWidth: 2, lineStyle: i === 1 ? 0 : 2, title: `${t} forecast`, lastValueVisible: false, priceLineVisible: false }));
    chart.current = c;
    return () => c.remove();
  }, []);

  useEffect(() => {
    let stop = false;
    const tick = async () => {
      try {
        const d = await get(`/api/candles/${underlying}?tf=5`);
        if (stop || !candles.current) return;
        candles.current.setData(d.bars.map((b: any) => ({
          time: (b.start_ms / 1000 + IST_OFFSET_S) as UTCTimestamp, open: b.open, high: b.high, low: b.low, close: b.close,
        })));
      } catch { /* not running yet */ }
      if (!stop) setTimeout(tick, 3000);
    };
    tick();
    return () => { stop = true; };
  }, [underlying]);

  useEffect(() => {
    if (!forecasts?.length || !fc.current.length) return;
    const pts = forecasts.filter((f) => f.horizon !== "close").sort((a, b) => a.horizon_min - b.horizon_min);
    const t0 = pts[0].vintage_ms / 1000 + IST_OFFSET_S;
    const keys = ["p90", "p50", "p10"];
    keys.forEach((k, i) => {
      fc.current[i].setData([
        { time: t0 as UTCTimestamp, value: pts[0].spot },
        ...pts.map((p) => ({ time: (p.valid_until_ms / 1000 + IST_OFFSET_S) as UTCTimestamp, value: p[k] })),
      ]);
    });
  }, [forecasts]);

  return <div className="chart" ref={el} aria-label={`${underlying} 5-minute candles with ORACLE forecast`} />;
}
