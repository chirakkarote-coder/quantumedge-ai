/* Semicircle gauge and scorecard pieces for the dashboard. Pure display: values come from the backend. */
import React from "react";
import { usePoll } from "./api";

export type Zone = { to: number; color: string };

/** Semicircle gauge from min to max with coloured zones, a needle and an optional target tick. */
export function Gauge({ label, value, min, max, zones, target, text, sub, title }: {
  label: string; value: number | null | undefined; min: number; max: number; zones: Zone[]; target?: number;
  text?: React.ReactNode; sub?: React.ReactNode; title?: string;
}) {
  const R = 60, cx = 80, cy = 72, w = 13;
  const ang = (v: number) => Math.PI * (1 - (Math.max(min, Math.min(max, v)) - min) / (max - min));
  const pt = (a: number, r = R) => [cx + r * Math.cos(a), cy - r * Math.sin(a)];
  const arc = (v0: number, v1: number) => {
    const [x0, y0] = pt(ang(v0)), [x1, y1] = pt(ang(v1));
    return `M${x0.toFixed(1)},${y0.toFixed(1)} A${R},${R} 0 0 1 ${x1.toFixed(1)},${y1.toFixed(1)}`;
  };
  let from = min;
  const segs = zones.map((z) => { const s = { d: arc(from, Math.min(z.to, max)), c: z.color }; from = z.to; return s; });
  const has = value != null && Number.isFinite(value);
  const na = !has;
  const [nx, ny] = has ? pt(ang(value!), R - 4) : [cx, cy];
  const [tx0, ty0] = target != null ? pt(ang(target), R - w / 2 - 3) : [0, 0];
  const [tx1, ty1] = target != null ? pt(ang(target), R + w / 2 + 3) : [0, 0];
  return (
    <div className={`gauge-card ${na ? "na" : ""}`} title={title}>
      <div className="gl">{label}</div>
      <svg viewBox="0 0 160 84" role="img" aria-label={`${label}: ${has ? value : "not available"}`}>
        {segs.map((s, i) => <path key={i} d={s.d} stroke={s.c} strokeWidth={w} fill="none" opacity={na ? 0.25 : 0.9} />)}
        {target != null && <line x1={tx0} y1={ty0} x2={tx1} y2={ty1} stroke="var(--ink)" strokeWidth={2.5} />}
        {has && <><line x1={cx} y1={cy} x2={nx} y2={ny} stroke="var(--ink)" strokeWidth={3} strokeLinecap="round" />
          <circle cx={cx} cy={cy} r={5} fill="var(--ink)" /></>}
        {!na && <text x={cx - R} y={cy + 11} fontSize="8" fill="var(--muted)" textAnchor="middle">{min}</text>}
        {!na && <text x={cx + R} y={cy + 11} fontSize="8" fill="var(--muted)" textAnchor="middle">{max}</text>}
      </svg>
      <div className="gv">{text ?? (has ? value : "N/A")}</div>
      {sub && <div className="gs">{sub}</div>}
    </div>
  );
}

export const RED = "var(--neg)", AMBER = "var(--warn)", GREEN = "var(--pos)", BLUE = "#2f6fd6", YELLOW = "#e2b93b", GREY = "var(--muted)";

/** Scorecard row for any tab: one gauge per KPI of that tab that has a bounded meter (0..1 from the backend).
 * The needle shows where the value sits in its own range; colour follows the KPI's status tone. Items without
 * a bounded scale (prices, labels) stay as tiles in the ribbon above. Display only. */
export function SectionGauges({ scope, focus, max = 6 }: { scope: string; focus: string; max?: number }) {
  const { data } = usePoll<any>(`/api/ribbon?scope=${encodeURIComponent(scope)}&underlying=${focus}`, 5000);
  const items = ((data?.items ?? []) as any[]).filter((k) => k.meter != null && Number.isFinite(k.meter)
    && k.status !== "UNAVAILABLE" && k.status !== "NOT COMPUTED").slice(0, max);
  if (!items.length) return null;
  const col = (t?: string) => t === "pos" ? GREEN : t === "neg" ? RED : t === "warn" ? AMBER : BLUE;
  return (
    <div className="card sgauges" role="group" aria-label="Scorecard">
      <div className="sg-h"><b>Scorecard</b><span className="small muted"> · where each reading sits in its range; colour = status</span></div>
      <div className="scorecard">{items.map((k) => (
        <Gauge key={k.key} label={k.label} value={k.meter} min={0} max={1}
          zones={[{ to: 1, color: col(k.tone) }]}
          text={<>{k.value}{k.unit ? <small> {k.unit}</small> : null}</>} sub={k.sub ?? undefined} title={k.hint} />))}</div>
    </div>
  );
}
