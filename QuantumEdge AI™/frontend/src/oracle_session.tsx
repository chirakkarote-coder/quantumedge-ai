/* ORACLE open-to-close view (5 Dec, round 3): the day's price from 09:15 to 15:30 with today's forecast
 * clouds per horizon. Each cloud starts where the forecast was made and widens to its horizon:
 * dark = P25–P75 (about half the time), light = P10–P90 (about 8 in 10). Display only. */
import React, { useState } from "react";
import { fmt, usePoll } from "./api";
import { Badge } from "./ui";

const H = [
  { k: "5", label: "5 m", c: "#38bdf8" }, { k: "15", label: "15 m", c: "#a78bfa" }, { k: "30", label: "30 m", c: "#f472b6" },
  { k: "60", label: "60 m", c: "#fbbf24" }, { k: "close", label: "to close", c: "#34d399" },
];
const istMin = (ms: number) => { const d = new Date(ms + 5.5 * 3600e3); return d.getUTCHours() * 60 + d.getUTCMinutes() + d.getUTCSeconds() / 60; };
const OPEN = 9 * 60 + 15, CLOSE = 15 * 60 + 30;

export function OracleSessionFan({ u }: { u: string }) {
  const [on, setOn] = useState<Record<string, boolean>>({ "5": false, "15": false, "30": true, "60": false, close: true });
  const [every, setEvery] = useState(30);
  const { data } = usePoll<any>(`/api/oracle_session/${u}?every_min=${every}`, 15000);
  const { data: cd } = usePoll<any>(`/api/candles/${u}?tf=1`, 15000);
  const bars: any[] = cd?.bars ?? [];
  const hz = data?.horizons ?? {};
  // "to close" clouds all end at 15:30, so earlier ones are thinned to one per hour to stay readable
  const pick = (k: string) => (hz[k] ?? []).filter((v: any) => k !== "close" || v.latest || istMin(v.issued_ms) % 60 < every);
  const shown = H.filter((h) => on[h.k] && pick(h.k).length);
  const W = 900, HT = 300, L = 56, R = 12, T = 10, B = 26;
  const ys: number[] = [];
  bars.forEach((b) => ys.push(b.high, b.low));
  shown.forEach((h) => pick(h.k).forEach((v: any) => ys.push(v.p10, v.p90)));
  if (!ys.length) return <p className="small muted">No bars or forecasts yet today. ORACLE starts after the first 5-minute bars.</p>;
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
  const anyCal = shown.some((h) => pick(h.k).some((v: any) => v.calibrated));
  return (
    <div className="osf">
      <div className="osf-ctl">
        {H.map((h) => <button key={h.k} className={`chip ${on[h.k] ? "on" : ""}`} style={{ borderColor: h.c, ...(on[h.k] ? { background: `color-mix(in srgb, ${h.c} 30%, transparent)` } : {}) }}
          onClick={() => setOn({ ...on, [h.k]: !on[h.k] })} disabled={!(hz[h.k] ?? []).length}>{h.label}</button>)}
        <span className="spacer" />
        <span className="small muted">one cloud every</span>
        <span className="seg sm">{[15, 30, 60].map((m) => <button key={m} className={every === m ? "on" : ""} onClick={() => setEvery(m)}>{m} m</button>)}</span>
        {anyCal ? <Badge kind="info">CALIBRATED TODAY where shown</Badge> : <Badge kind="warn">UNCALIBRATED</Badge>}
      </div>
      <svg viewBox={`0 0 ${W} ${HT}`} className="osf-svg" role="img" aria-label={`${u} price from open to close with ORACLE forecast clouds`}>
        {yt.map((v, i) => <g key={i}><line x1={L} x2={W - R} y1={y(v)} y2={y(v)} stroke="var(--line)" strokeWidth="0.6" /><text x={L - 6} y={y(v) + 3} fontSize="10" textAnchor="end" fill="var(--muted)">{fmt(v, 0)}</text></g>)}
        {ticks.map((m) => <g key={m}><line x1={x(m)} x2={x(m)} y1={T} y2={HT - B} stroke="var(--line)" strokeWidth="0.6" /><text x={x(m)} y={HT - 8} fontSize="10" textAnchor="middle" fill="var(--muted)">{`${Math.floor(m / 60)}:00`}</text></g>)}
        {shown.map((h) => pick(h.k).map((v: any, i: number) => (
          <g key={`${h.k}-${i}`} opacity={v.latest ? 1 : 0.75}>
            <path d={cone(v, "p90", "p10")} fill={h.c} fillOpacity={v.latest ? 0.16 : 0.05} stroke={h.c} strokeOpacity={v.latest ? 0.7 : 0.25} strokeDasharray="3 3" strokeWidth="0.8" />
            <path d={cone(v, "p75", "p25")} fill={h.c} fillOpacity={v.latest ? 0.28 : 0.09} stroke="none" />
            <line x1={x(istMin(v.issued_ms))} y1={y(v.spot)} x2={x(istMin(v.until_ms))} y2={y(v.p50)} stroke={h.c} strokeOpacity={v.latest ? 0.9 : 0.35} strokeWidth="1" />
          </g>)))}
        <path d={price} fill="none" stroke="var(--text, #e5e7eb)" strokeWidth="1.4" />
      </svg>
      <p className="small muted">White line: {u === "BANKNIFTY" ? "BANK NIFTY" : "NIFTY 50"} 1-minute closes. Each cloud starts at the price when that forecast was made and widens to its horizon (colour per timeframe); the brightest clouds are the latest forecasts, fainter ones were made earlier today so you can see whether price stayed inside. Dark part P25–P75, light part P10–P90. Calibrated quantiles are used where that horizon has 20 checked forecasts today, raw otherwise. Display only; strategies read the raw forecast.</p>
    </div>
  );
}
