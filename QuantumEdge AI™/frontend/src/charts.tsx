import React, { useEffect, useMemo, useRef, useState } from "react";
import { fmt, inr } from "./api";

/* Small dependency-free SVG charts (light and dark via CSS variables). */

export type Pt = { x: number; y: number | null | undefined };
export type Series = { name: string; color: string; points: Pt[]; dash?: boolean; width?: number; fillZero?: boolean; step?: boolean };
export type RefLine = { x?: number; y?: number; label: string; color?: string; dash?: boolean };

/** Width of the wrapper in CSS pixels, so chart text stays at its real size. */
function useWidth(): [React.RefObject<HTMLDivElement>, number] {
  const ref = useRef<HTMLDivElement>(null);
  const [w, setW] = useState(640);
  useEffect(() => {
    if (!ref.current) return;
    const ro = new ResizeObserver((e) => { const v = Math.round(e[0].contentRect.width); if (v > 0) setW(v); });
    ro.observe(ref.current);
    return () => ro.disconnect();
  }, []);
  return [ref, w];
}

function ticks(lo: number, hi: number, n = 5): number[] {
  if (!isFinite(lo) || !isFinite(hi)) return [];
  if (hi === lo) return [lo];
  const raw = (hi - lo) / n;
  const p = Math.pow(10, Math.floor(Math.log10(raw)));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * p).find((s) => s >= raw) ?? raw;
  const out = [];
  for (let v = Math.ceil(lo / step) * step; v <= hi + 1e-9; v += step) out.push(+v.toFixed(10));
  return out;
}

export function LineChart({ series, height = 220, xFmt = (v) => fmt(v, 0), yFmt = (v) => fmt(v, 0), refs = [], zero = false, yLabel, xLabel, aria }: {
  series: Series[]; height?: number; xFmt?: (v: number) => string; yFmt?: (v: number) => string; refs?: RefLine[]; zero?: boolean; yLabel?: string; xLabel?: string; aria?: string;
}) {
  const [hover, setHover] = useState<number | null>(null);
  const svg = useRef<SVGSVGElement>(null);
  const [box, W] = useWidth();
  const H = height, L = 58, R = 12, T = 12, B = 26;
  const all = series.flatMap((s) => s.points.filter((p) => p.y != null && isFinite(p.y as number)));
  const xs = useMemo(() => Array.from(new Set(series.flatMap((s) => s.points.map((p) => p.x)))).sort((a, b) => a - b), [series]);
  if (all.length < 2) return <div ref={box}><p className="empty">Not enough data to draw yet.</p></div>;
  let x0 = Math.min(...all.map((p) => p.x)), x1 = Math.max(...all.map((p) => p.x));
  let y0 = Math.min(...all.map((p) => p.y as number)), y1 = Math.max(...all.map((p) => p.y as number));
  refs.forEach((r) => { if (r.y != null) { y0 = Math.min(y0, r.y); y1 = Math.max(y1, r.y); } });
  if (zero) { y0 = Math.min(y0, 0); y1 = Math.max(y1, 0); }
  const pad = (y1 - y0) * 0.08 || Math.abs(y1) * 0.05 || 1; y0 -= pad; y1 += pad;
  if (x1 === x0) x1 = x0 + 1;
  const sx = (x: number) => L + ((x - x0) / (x1 - x0)) * (W - L - R);
  const sy = (y: number) => T + (1 - (y - y0) / (y1 - y0)) * (H - T - B);
  const path = (s: Series) => {
    let d = "", pen = false, prev: Pt | null = null;
    for (const p of s.points) {
      if (p.y == null || !isFinite(p.y)) { pen = false; continue; }
      if (s.step && pen && prev) d += `L${sx(p.x)},${sy(prev.y as number)}`;
      d += `${pen ? "L" : "M"}${sx(p.x)},${sy(p.y)}`; pen = true; prev = p;
    }
    return d;
  };
  const onMove = (e: React.MouseEvent) => {
    const r = svg.current?.getBoundingClientRect(); if (!r) return;
    const x = x0 + (((e.clientX - r.left) / r.width) * W - L) / (W - L - R) * (x1 - x0);
    let best = xs[0]; for (const v of xs) if (Math.abs(v - x) < Math.abs(best - x)) best = v;
    setHover(best);
  };
  const hv = hover == null ? [] : series.map((s) => ({ s, p: s.points.find((p) => p.x === hover) })).filter((v) => v.p && v.p.y != null);
  return (
    <div className="lc" ref={box}>
      <svg ref={svg} viewBox={`0 0 ${W} ${H}`} role="img" aria-label={aria ?? series.map((s) => s.name).join(", ")} onMouseMove={onMove} onMouseLeave={() => setHover(null)}>
        {ticks(y0, y1).map((v) => (
          <g key={`y${v}`}><line x1={L} x2={W - R} y1={sy(v)} y2={sy(v)} className="grid" /><text x={L - 6} y={sy(v) + 4} className="tk" textAnchor="end">{yFmt(v)}</text></g>
        ))}
        {ticks(x0, x1, Math.max(2, Math.floor(W / 110))).map((v) => <text key={`x${v}`} x={sx(v)} y={H - 8} className="tk" textAnchor="middle">{xFmt(v)}</text>)}
        {zero && y0 < 0 && y1 > 0 && <line x1={L} x2={W - R} y1={sy(0)} y2={sy(0)} className="zero" />}
        {series.filter((s) => s.fillZero).map((s) => {
          const pts = s.points.filter((p) => p.y != null);
          if (pts.length < 2) return null;
          const z = sy(Math.max(y0, Math.min(y1, 0)));
          const d = `M${sx(pts[0].x)},${z}` + pts.map((p) => `L${sx(p.x)},${sy(p.y as number)}`).join("") + `L${sx(pts[pts.length - 1].x)},${z}Z`;
          return (
            <g key={`f${s.name}`}>
              <clipPath id={`up-${s.name.replace(/\W/g, "")}`}><rect x={L} y={T} width={W} height={Math.max(0, z - T)} /></clipPath>
              <clipPath id={`dn-${s.name.replace(/\W/g, "")}`}><rect x={L} y={z} width={W} height={Math.max(0, H - B - z)} /></clipPath>
              <path d={d} className="fill-pos" clipPath={`url(#up-${s.name.replace(/\W/g, "")})`} />
              <path d={d} className="fill-neg" clipPath={`url(#dn-${s.name.replace(/\W/g, "")})`} />
            </g>
          );
        })}
        {refs.map((r, i) => r.x != null ? (
          <g key={`r${i}`}><line x1={sx(r.x)} x2={sx(r.x)} y1={T} y2={H - B} stroke={r.color ?? "var(--muted)"} strokeDasharray={r.dash === false ? undefined : "4 3"} /><text x={sx(r.x) + 3} y={T + 10 + (i % 3) * 11} className="rl" fill={r.color ?? "var(--muted)"}>{r.label}</text></g>
        ) : r.y != null ? (
          <g key={`r${i}`}><line x1={L} x2={W - R} y1={sy(r.y)} y2={sy(r.y)} stroke={r.color ?? "var(--muted)"} strokeDasharray={r.dash === false ? undefined : "4 3"} /><text x={W - R - 3} y={sy(r.y) - 3} className="rl" textAnchor="end" fill={r.color ?? "var(--muted)"}>{r.label}</text></g>
        ) : null)}
        {series.map((s) => <path key={s.name} d={path(s)} fill="none" stroke={s.color} strokeWidth={s.width ?? 2} strokeDasharray={s.dash ? "5 4" : undefined} strokeLinejoin="round" />)}
        {hover != null && <line x1={sx(hover)} x2={sx(hover)} y1={T} y2={H - B} className="cross" />}
        {hv.map(({ s, p }) => <circle key={s.name} cx={sx(p!.x)} cy={sy(p!.y as number)} r={3.5} fill={s.color} />)}
        {yLabel && <text x={4} y={T + 2} className="tk" dominantBaseline="hanging">{yLabel}</text>}
        {xLabel && <text x={W - R} y={H - 20} className="tk" textAnchor="end">{xLabel}</text>}
      </svg>
      <div className="lc-legend">
        {series.map((s) => <span key={s.name}><i style={{ background: s.color, opacity: s.dash ? 0.6 : 1 }} />{s.name}</span>)}
        {hover != null && <span className="lc-val">{xFmt(hover)}: {hv.map(({ s, p }) => `${s.name} ${yFmt(p!.y as number)}`).join(" · ")}</span>}
      </div>
    </div>
  );
}

/** Horizontal bars; diverging around zero when values have both signs. */
export function Bars({ items, valueFmt = (v) => fmt(v, 2), max, note }: { items: { label: string; value: number | null | undefined; hint?: string; color?: string }[]; valueFmt?: (v: number) => string; max?: number; note?: string }) {
  if (!items.length) return <p className="empty">No data yet.</p>;
  const m = max ?? Math.max(1e-9, ...items.map((i) => Math.abs(i.value ?? 0)));
  const div = items.some((i) => (i.value ?? 0) < 0);
  return (
    <div className="hbars">
      {items.map((it) => {
        const v = it.value ?? 0, w = Math.min(1, Math.abs(v) / m) * (div ? 50 : 100);
        const left = div ? (v < 0 ? 50 - w : 50) : 0;
        return (
          <div key={it.label} title={it.hint}>
            <span className="lbl">{it.label}</span>
            <span className={`track ${div ? "div" : ""}`}><i style={{ left: `${left}%`, width: `${w}%`, background: it.color ?? (v < 0 ? "var(--neg)" : div ? "var(--pos)" : "var(--accent)") }} /></span>
            <b className={div ? (v < 0 ? "neg" : v > 0 ? "pos" : "") : ""}>{it.value == null ? "—" : valueFmt(v)}</b>
          </div>
        );
      })}
      {note && <p className="small muted">{note}</p>}
    </div>
  );
}

/** Vertical bars (e.g. P&L per trade, OI by strike). */
export function Columns({ items, height = 180, valueFmt = (v) => fmt(v, 0), pair }: { items: { label: string; a: number; b?: number }[]; height?: number; valueFmt?: (v: number) => string; pair?: [string, string] }) {
  const [box, W] = useWidth();
  if (!items.length) return <div ref={box}><p className="empty">No data yet.</p></div>;
  const H = height, L = 50, B = 22, T = 8;
  const vals = items.flatMap((i) => [i.a, i.b ?? 0]);
  const hi = Math.max(0, ...vals), lo = Math.min(0, ...vals);
  const sy = (v: number) => T + (1 - (v - lo) / (hi - lo || 1)) * (H - T - B);
  const bw = Math.min(64, (W - L - 8) / items.length);
  const one = items[0].b === undefined;
  return (
    <div className="lc" ref={box}>
      <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label="bar chart">
        {ticks(lo, hi, 4).map((v) => <g key={v}><line x1={L} x2={W} y1={sy(v)} y2={sy(v)} className="grid" /><text x={L - 6} y={sy(v) + 4} className="tk" textAnchor="end">{valueFmt(v)}</text></g>)}
        <line x1={L} x2={W} y1={sy(0)} y2={sy(0)} className="zero" />
        {items.map((it, i) => {
          const x = L + i * bw;
          const bar = (v: number, off: number, w: number, cls: string) => <rect x={x + off} y={Math.min(sy(v), sy(0))} width={Math.max(1, w)} height={Math.abs(sy(v) - sy(0))} className={cls}><title>{`${it.label}: ${valueFmt(v)}`}</title></rect>;
          return (
            <g key={i}>
              {one ? bar(it.a, bw * 0.15, bw * 0.7, it.a < 0 ? "col-neg" : "col-pos") : <>{bar(it.a, bw * 0.1, bw * 0.4, "col-a")}{bar(it.b ?? 0, bw * 0.5, bw * 0.4, "col-b")}</>}
              {i % Math.max(1, Math.ceil(items.length / Math.max(2, Math.floor(W / 56)))) === 0 && <text x={x + bw / 2} y={H - 6} className="tk" textAnchor="middle">{it.label}</text>}
            </g>
          );
        })}
      </svg>
      {pair && <div className="lc-legend"><span><i className="col-a-sw" />{pair[0]}</span><span><i className="col-b-sw" />{pair[1]}</span></div>}
    </div>
  );
}

/** Option payoff: P&L at expiry and now (model), with spot, breakevens, target and stop. */
export function PayoffChart({ payoff, spotNow, height = 240 }: { payoff: any; spotNow?: number | null; height?: number }) {
  if (!payoff?.points?.length) return <p className="empty">No payoff yet: this candidate has no priced legs.</p>;
  const m = payoff.marks ?? {};
  const refs: RefLine[] = [
    { x: spotNow ?? payoff.spot, label: `spot ${fmt(spotNow ?? payoff.spot, 0)}`, color: "var(--ink)", dash: false },
    ...(payoff.breakevens ?? []).map((b: number) => ({ x: b, label: `BE ${fmt(b, 0)}`, color: "var(--warn)" })),
  ];
  if (m.target != null) refs.push({ x: m.target, label: "target", color: "var(--pos)" });
  if (m.stop != null) refs.push({ x: m.stop, label: "stop", color: "var(--neg)" });
  return (
    <>
      <LineChart height={height} zero xLabel="underlying at …" yFmt={(v) => inr(v)} refs={refs}
        series={[
          { name: "P&L at expiry", color: "var(--c1)", points: payoff.points.map((p: any) => ({ x: p.S, y: p.expiry })), fillZero: true },
          { name: "P&L now (model)", color: "var(--c4)", points: payoff.points.map((p: any) => ({ x: p.S, y: p.now })), dash: true },
        ]} />
      <div className="kpis small">
        <span>Qty <b>{payoff.qty}</b></span>
        <span>Net premium <b>{fmt(payoff.net_premium_per_unit)}</b>/unit</span>
        <span>Max loss <b className="neg">{payoff.max_loss != null ? inr(payoff.max_loss) : inr(payoff.max_loss_in_range) + " (in range)"}</b></span>
        <span>Max profit <b className="pos">{payoff.max_profit != null ? inr(payoff.max_profit) : "unlimited"}</b></span>
        <span>Breakeven <b>{(payoff.breakevens ?? []).map((b: number) => fmt(b, 0)).join(", ") || "—"}</b></span>
        <span>Costs <b>{inr(payoff.costs)}</b></span>
        <span>Time to expiry <b>{fmt(payoff.minutes_to_expiry / 60 / 24, 1)} d</b></span>
      </div>
      <p className="small muted">Entry priced ask in / bid out. Dashed curve: {payoff.now_curve_label}. Paper trading only.</p>
    </>
  );
}

export const timeFmt = (ms: number) => new Date(ms).toLocaleTimeString("en-IN", { timeZone: "Asia/Kolkata", hour: "2-digit", minute: "2-digit", hour12: false });

export const timeFmtS = (ms: number) => new Date(ms).toLocaleTimeString("en-IN", { timeZone: "Asia/Kolkata", hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false });
