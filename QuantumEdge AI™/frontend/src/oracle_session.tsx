/* ORACLE open-to-close view (5 Dec, round 4): the day's price from 09:15 to 15:30 with one forecast cloud per
 * interval WINDOW for each timeframe, back to back and aligned to 09:15. 15M: 09:15–09:30, 09:30–09:45, ...;
 * 1M: a cloud every minute. Each cloud covers only its own window, so it can be compared with the actual price
 * there. Forecasts come from the ORACLE 1M–60M heads (trained on history days before today).
 * Dark = P25–P75, light = P10–P90. Display only. */
import React, { useState } from "react";
import { fmt, usePoll } from "./api";
import { Badge } from "./ui";

const H = [
  { k: "1M", label: "1 m", c: "#22d3ee" }, { k: "3M", label: "3 m", c: "#38bdf8" }, { k: "5M", label: "5 m", c: "#818cf8" },
  { k: "10M", label: "10 m", c: "#a78bfa" }, { k: "15M", label: "15 m", c: "#f472b6" }, { k: "30M", label: "30 m", c: "#fbbf24" },
  { k: "60M", label: "60 m", c: "#34d399" },
];
const istMin = (ms: number) => { const d = new Date(ms + 5.5 * 3600e3); return d.getUTCHours() * 60 + d.getUTCMinutes() + d.getUTCSeconds() / 60; };
const OPEN = 9 * 60 + 15, CLOSE = 15 * 60 + 30;
const pct = (a: number, b: number) => (b ? `${Math.round((100 * a) / b)}%` : "—");

export function OracleSessionFan({ u }: { u: string }) {
  const [on, setOn] = useState<Record<string, boolean>>({ "15M": true });
  const { data } = usePoll<any>(`/api/oracle_windows/${u}`, 15000);
  const { data: cd } = usePoll<any>(`/api/candles/${u}?tf=1`, 15000);
  const bars: any[] = cd?.bars ?? [];
  const hz = data?.horizons ?? {};
  const fc = (k: string) => (hz[k]?.forecasts ?? []).filter((f: any) => f.state === "ISSUED");
  const shown = H.filter((h) => on[h.k] && fc(h.k).length);
  const W = 900, HT = 300, L = 56, R = 12, T = 10, B = 26;
  const ys: number[] = [];
  bars.forEach((b) => ys.push(b.high, b.low));
  shown.forEach((h) => fc(h.k).forEach((v: any) => ys.push(v.p10, v.p90)));
  const status = data?.status ?? "…";
  if (!ys.length) return <p className="small muted">No bars or forecasts yet today. ORACLE heads: {status}{data?.note ? ` (${data.note})` : ""}.</p>;
  const lo = Math.min(...ys), hi = Math.max(...ys), pad = (hi - lo) * 0.04 || 1;
  const x = (m: number) => L + ((Math.max(OPEN, Math.min(CLOSE, m)) - OPEN) / (CLOSE - OPEN)) * (W - L - R);
  const y = (v: number) => T + (1 - (v - lo + pad) / (hi - lo + 2 * pad)) * (HT - T - B);
  const cone = (v: any, a: string, b: string) => {
    const x0 = x(istMin(v.issued_ms)), x1 = x(istMin(v.until_ms));
    return `M${x0},${y(v.spot)} L${x1},${y(v[a])} L${x1},${y(v[b])} Z`;
  };
  const price = bars.map((b, i) => `${i ? "L" : "M"}${x(istMin(b.end_ms))},${y(b.close)}`).join(" ");
  const ticks = [];
  for (let m = 10 * 60; m <= 15 * 60; m += 60) ticks.push(m);
  const yt = [0, 0.25, 0.5, 0.75, 1].map((f) => lo - pad + f * (hi - lo + 2 * pad));
  const many = (k: string) => k === "1M" || k === "3M";
  return (
    <div className="osf">
      <div className="osf-ctl">
        {H.map((h) => <button key={h.k} className={`chip ${on[h.k] ? "on" : ""}`} style={{ borderColor: h.c, ...(on[h.k] ? { background: `color-mix(in srgb, ${h.c} 30%, transparent)` } : {}) }}
          onClick={() => setOn({ ...on, [h.k]: !on[h.k] })} disabled={!fc(h.k).length}>{h.label}</button>)}
        <span className="spacer" />
        <Badge kind={status === "READY" ? "info" : "warn"}>{status === "READY" ? "ORACLE HEADS · NOT VALIDATED" : `ORACLE HEADS ${status}`}</Badge>
      </div>
      <svg viewBox={`0 0 ${W} ${HT}`} className="osf-svg" role="img" aria-label={`${u} price from open to close with one ORACLE forecast cloud per interval window`}>
        {yt.map((v, i) => <g key={i}><line x1={L} x2={W - R} y1={y(v)} y2={y(v)} stroke="var(--line)" strokeWidth="0.6" /><text x={L - 6} y={y(v) + 3} fontSize="10" textAnchor="end" fill="var(--muted)">{fmt(v, 0)}</text></g>)}
        {ticks.map((m) => <g key={m}><line x1={x(m)} x2={x(m)} y1={T} y2={HT - B} stroke="var(--line)" strokeWidth="0.6" /><text x={x(m)} y={HT - 8} fontSize="10" textAnchor="middle" fill="var(--muted)">{`${Math.floor(m / 60)}:00`}</text></g>)}
        {shown.map((h) => fc(h.k).map((v: any, i: number) => (
          <g key={`${h.k}-${i}`}>
            <path d={cone(v, "p90", "p10")} fill={h.c} fillOpacity={0.13} stroke={many(h.k) ? "none" : h.c} strokeOpacity={0.45} strokeDasharray="3 3" strokeWidth="0.7" />
            <path d={cone(v, "p75", "p25")} fill={h.c} fillOpacity={0.24} stroke="none" />
            {!many(h.k) && <line x1={x(istMin(v.issued_ms))} y1={y(v.spot)} x2={x(istMin(v.until_ms))} y2={y(v.p50)} stroke={h.c} strokeOpacity={0.9} strokeWidth="1" />}
            {!many(h.k) && <line x1={x(istMin(v.until_ms))} x2={x(istMin(v.until_ms))} y1={y(v.p90)} y2={y(v.p10)} stroke={h.c} strokeOpacity={0.35} strokeWidth="0.6" />}
            {v.outcome === "CHECKED" && !many(h.k) && <circle cx={x(istMin(v.until_ms))} cy={y(v.actual_close)} r={2.6} fill={v.inside_band ? "#22a06b" : "#d4553f"}>
              <title>{`${h.k} ${new Date(v.issued_ms).toLocaleTimeString("en-GB", { timeZone: "Asia/Kolkata", hour: "2-digit", minute: "2-digit" })}: lean ${v.lean}, actual ${v.actual_class}; close ${fmt(v.actual_close, 1)} ${v.inside_band ? "inside" : "outside"} P10–P90`}</title></circle>}
          </g>)))}
        <path d={price} fill="none" stroke="var(--text, #e5e7eb)" strokeWidth="1.4" />
      </svg>
      <div className="osf-stats small">
        {shown.map((h) => { const s = hz[h.k]; return <span key={h.k} style={{ color: h.c }}>{h.k} ({s.model}): {s.checked} windows checked · direction class right {pct(s.hits, s.checked)} · close inside P10–P90 {pct(s.inside_band, s.checked)}</span>; })}
      </div>
      <p className="small muted">White line: {u === "BANKNIFTY" ? "BANK NIFTY" : "NIFTY 50"} 1-minute closes. Each cloud covers exactly one window of its timeframe, starting at the price when it was made (for 15 m: 09:15–09:30, then 09:30–09:45 and so on); the dot at its end is the actual close, green inside P10–P90, red outside. Dark part P25–P75, light part P10–P90; the line inside is the median path. Forecasts come from the ORACLE 1M–60M heads ({data?.note ?? "not trained yet"}), index prices only, grade INSUFFICIENT EVIDENCE until the walk-forward gate is passed. Display only; strategies do not read it.</p>
    </div>
  );
}
