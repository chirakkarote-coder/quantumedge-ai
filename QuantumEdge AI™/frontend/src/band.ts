/* Shaded band between two lines on a lightweight-charts series (Bollinger, ORACLE P10–P90, Ichimoku cloud).
 * lightweight-charts has no fill-between series, so this draws the polygon itself as a series primitive. */
import type { ISeriesApi, ISeriesPrimitive, IChartApi, SeriesAttachedParameter, Time, UTCTimestamp } from "lightweight-charts";

export type BandPt = { time: UTCTimestamp; lo: number; hi: number };

export class Band implements ISeriesPrimitive<Time> {
  private chart: IChartApi | null = null;
  private series: ISeriesApi<any> | null = null;
  private req: (() => void) | null = null;
  private pts: BandPt[] = [];
  private visible = true;
  /** color: fill; color2: fill where lo > hi (for an Ichimoku cloud, span A below span B). */
  constructor(private color: string, private color2?: string) {}

  setVisible(v: boolean) { this.visible = v; this.req?.(); }
  setData(pts: BandPt[]) { this.pts = pts.filter((p) => p.lo != null && p.hi != null && isFinite(p.lo) && isFinite(p.hi)); this.req?.(); }
  attached(p: SeriesAttachedParameter<Time>) { this.chart = p.chart as any; this.series = p.series; this.req = p.requestUpdate; }
  detached() { this.chart = null; this.series = null; this.req = null; }

  paneViews() {
    return [{
      zOrder: () => "bottom" as const,
      renderer: () => ({
        draw: (target: any) => {
          const c = this.chart, s = this.series;
          if (!c || !s || !this.visible || this.pts.length < 2) return;
          const ts = c.timeScale();
          const xy = this.pts.map((p) => ({ x: ts.timeToCoordinate(p.time), a: s.priceToCoordinate(p.hi), b: s.priceToCoordinate(p.lo), up: p.hi >= p.lo }))
            .filter((q) => q.x != null && q.a != null && q.b != null) as { x: number; a: number; b: number; up: boolean }[];
          if (xy.length < 2) return;
          target.useBitmapCoordinateSpace((scope: any) => {
            const ctx: CanvasRenderingContext2D = scope.context;
            const hr = scope.horizontalPixelRatio, vr = scope.verticalPixelRatio;
            // split into runs of the same sign so a two-colour cloud switches colour where the lines cross
            let i = 0;
            while (i < xy.length - 1) {
              let j = i;
              while (j < xy.length - 1 && xy[j + 1].up === xy[i].up) j++;
              const run = xy.slice(i, Math.min(j + 2, xy.length));
              ctx.beginPath();
              run.forEach((q, k) => (k ? ctx.lineTo(q.x * hr, q.a * vr) : ctx.moveTo(q.x * hr, q.a * vr)));
              [...run].reverse().forEach((q) => ctx.lineTo(q.x * hr, q.b * vr));
              ctx.closePath();
              ctx.fillStyle = xy[i].up || !this.color2 ? this.color : this.color2;
              ctx.fill();
              i = j + 1;
            }
          });
        },
      }),
    }];
  }
}

/** Pair two value arrays on the same times into band points (skips bars where either is missing). */
export function bandPts(times: UTCTimestamp[], hi: (number | null | undefined)[], lo: (number | null | undefined)[]): BandPt[] {
  const out: BandPt[] = [];
  times.forEach((t, i) => { const a = hi[i], b = lo[i]; if (a != null && b != null) out.push({ time: t, hi: a, lo: b }); });
  return out;
}

/** ORACLE quantiles to draw: the in-session calibrated band once a horizon has enough scored forecasts, else the raw one. */
export function fcQ(f: any): { p10: number; p25: number; p50: number; p75: number; p90: number; cal: boolean; k?: number; n?: number } {
  const c = f?.calibrated;
  if (c && c.status === "CALIBRATED_IN_SESSION" && c.p10 != null) return { p10: c.p10, p25: c.p25, p50: c.p50, p75: c.p75, p90: c.p90, cal: true, k: c.k, n: c.n };
  return { p10: f?.p10, p25: f?.p25, p50: f?.p50, p75: f?.p75, p90: f?.p90, cal: false, n: c?.n };
}
export const FC_CHART_MAX_MIN = 30;
