/* Bull / bear heatmap: the last 5-minute bars of one index, each indicator shaded from strong bearish (red)
   through neutral to strong bullish (green); volume and volatility shaded from low to high (amber).
   Built only from the app's own candles, indicators and regime history. A picture of the numbers,
   not a signal (decision_use = false). */
import { useState } from "react";
import { fmt, usePoll } from "./api";
import { Card, Empty } from "./ui";

const NAME: Record<string, string> = { NIFTY: "NIFTY 50", BANKNIFTY: "BANK NIFTY" };
const clamp = (x: number, a = -1, b = 1) => Math.max(a, Math.min(b, x));
const th = Math.tanh;

type Row = { k: string; label: string; kind: "dir" | "mag"; hint: string; vals: (number | null)[]; raw: (string | null)[]; rel: (string | null)[]; why?: string };
const pc = (x: number, d = 2) => `${x >= 0 ? "+" : ""}${fmt(x, d)}%`;
/** Bars that start at or after 15:30 IST hold only the closing print (no range): leave them out. */
const afterClose = (ms: number) => { const m = Math.floor(((ms / 1000 + 19800) % 86400) / 60); return m >= 15 * 60 + 30; };

function median(xs: number[]) { const s = xs.filter((x) => Number.isFinite(x)).sort((a, b) => a - b); return s.length ? s[Math.floor(s.length / 2)] : null; }

export function cellStyle(v: number | null, kind: "dir" | "mag"): React.CSSProperties {
  if (v == null || !Number.isFinite(v)) return { background: "var(--bg)", color: "var(--muted)" };
  if (kind === "mag") return { background: `color-mix(in srgb, var(--warn) ${Math.round(clamp(v, 0, 1) * 85)}%, var(--panel))` };
  const p = Math.round(Math.abs(clamp(v)) * 88);
  return { background: `color-mix(in srgb, var(${v >= 0 ? "--pos" : "--neg"}) ${p}%, var(--panel))`, color: p > 55 ? "#fff" : undefined };
}

export const toneWord = (v: number | null) => v == null ? "no data" : v >= 0.6 ? "strong bullish" : v >= 0.2 ? "bullish" : v > -0.2 ? "neutral" : v > -0.6 ? "bearish" : "strong bearish";

function useRows(u: string, n: number) {
  const { data: cd } = usePoll<any>(`/api/candles/${u}?sec=300`, 10000);
  const { data: ind } = usePoll<any>(`/api/indicators/${u}?sec=300`, 10000);
  const { data: rg } = usePoll<any>("/api/regime", 10000);
  if (!cd || !ind) return { loading: true, rows: [] as Row[], times: [] as number[], last: null as any };
  const bars: any[] = (cd.bars ?? []).filter((b: any) => b.state !== "OPEN" && b.close != null && !afterClose(b.start_ms));
  const idx: Record<number, number> = {};
  (ind.t ?? []).forEach((t: number, i: number) => { idx[t] = i; });
  const use = bars.slice(-n);
  const hist: any[] = rg?.history?.[u] ?? [];
  const vols: number[] = (ind.volume ?? []).filter((v: any) => v != null);
  const vMed = median(vols);
  const atrs: number[] = (ind.atr ?? []).filter((v: any) => v != null);
  const aMed = median(atrs);
  const at = (k: string, b: any) => { const i = idx[b.start_ms]; return i == null ? null : (ind[k]?.[i] ?? null); };
  const mk = (k: string, label: string, kind: "dir" | "mag", hint: string, f: (b: any) => [number | null, string | null, string?]): Row => {
    const vr = use.map((b) => { try { return f(b); } catch { return [null, null] as [null, null]; } });
    return { k, label, kind, hint, vals: vr.map((x) => x[0]), raw: vr.map((x) => x[1]), rel: vr.map((x) => x[2] ?? x[1]) };
  };
  const rows: Row[] = [
    mk("move", "Bar move", "dir", "Close minus open of the 5-minute bar, in ATR", (b) => { const a = at("atr", b); return a ? [th((b.close - b.open) / a), `${fmt(b.close - b.open, 1)} pts`, `${pc((b.close - b.open) / b.open * 100)} · ${fmt((b.close - b.open) / a, 2)} ATR`] : [null, null]; }),
    mk("vwap", "Price vs VWAP", "dir", "Close minus VWAP, in ATR", (b) => { const a = at("atr", b), w = at("vwap", b); return a && w != null ? [th((b.close - w) / a / 1.5), `${fmt(b.close - w, 1)} pts`, `${pc((b.close - w) / w * 100)} · ${fmt((b.close - w) / a, 2)} ATR`] : [null, null]; }),
    mk("ema", "EMA 20 vs 50", "dir", "EMA 20 minus EMA 50, in ATR", (b) => { const a = at("atr", b), e1 = at("ema20", b), e2 = at("ema50", b); return a && e1 != null && e2 != null ? [th((e1 - e2) / a), `${fmt(e1 - e2, 1)} pts`, `${pc((e1 - e2) / e2 * 100, 3)} · ${fmt((e1 - e2) / a, 2)} ATR`] : [null, null]; }),
    mk("rsi", "RSI 14", "dir", "RSI above 50 is bullish, below is bearish (70 / 30 = strong)", (b) => { const r = at("rsi", b); return r != null ? [clamp((r - 50) / 20), fmt(r, 0)] : [null, null]; }),
    mk("macd", "MACD histogram", "dir", "MACD minus signal, relative to ATR", (b) => { const a = at("atr", b), h = at("macd_hist", b); return a && h != null ? [th(h / (0.25 * a)), `${fmt(h, 2)} pts`, `${pc(h / b.close * 100, 3)} · ${fmt(h / a, 2)} ATR`] : [null, null]; }),
    mk("dmi", "ADX / DI", "dir", "Direction of DI+ vs DI−, weighted by trend strength (ADX 25 = full)", (b) => { const p = at("di_plus", b), m = at("di_minus", b), x = at("adx", b); return p != null && m != null && x != null && p + m > 0 ? [((p - m) / (p + m)) * clamp(x / 25, 0, 1) * 1.6, `ADX ${fmt(x, 0)}`] : [null, null]; }),
    mk("st", "Supertrend", "dir", "Supertrend 10,3 side", (b) => { const s = at("supertrend", b); return s != null ? [s > 0 ? 0.7 : -0.7, s > 0 ? "UP" : "DOWN"] : [null, null]; }),
    mk("reg", "Regime score D", "dir", "The regime engine's composite score at the bar close (−100…+100)", (b) => {
      const end = b.end_ms ?? b.start_ms + 300_000; let d: any = null;
      for (const h of hist) { if (h.ts_ms <= end) d = h; else break; }
      return d && d.D != null ? [clamp(d.D / 60), fmt(d.D, 0)] : [null, null]; }),
    mk("vol", "Volume (relative)", "mag", "Futures volume of the bar vs the session's median bar", (b) => { const v = at("volume", b); return v != null && vMed ? [clamp(v / vMed / 2.5, 0, 1), `${fmt(v / vMed, 1)}×`] : [null, null]; }),
    mk("rng", "Volatility (range)", "mag", "High minus low of the bar, in ATR", (b) => { const a = at("atr", b); return a ? [clamp((b.high - b.low) / a / 2, 0, 1), `${fmt(b.high - b.low, 1)} pts`, `${fmt((b.high - b.low) / b.close * 100, 2)}% · ${fmt((b.high - b.low) / a, 1)} ATR`] : [null, null]; }),
    mk("atr", "Volatility (ATR level)", "mag", "ATR vs the session's median ATR", (b) => { const a = at("atr", b); return a && aMed ? [clamp(a / aMed / 2, 0, 1), `${fmt(a, 1)} pts`, `${fmt(a / b.close * 100, 3)}% of price · ${fmt(a / aMed, 2)}× median`] : [null, null]; }),
  ];
  const dir = rows.filter((r) => r.kind === "dir");
  const comp: Row = { k: "comp", label: "Composite", kind: "dir", hint: "Average of the directional rows above (each −1…+1)", raw: [], vals: [], rel: [] };
  use.forEach((_, i) => { const xs = dir.map((r) => r.vals[i]).filter((v): v is number => v != null); const m = xs.length ? xs.reduce((a, b) => a + b, 0) / xs.length : null; comp.vals.push(m); comp.raw.push(m == null ? null : fmt(m * 100, 0)); comp.rel.push(m == null ? null : `${fmt(m * 100, 0)} of ±100`); });
  const noVol = !(ind.volume ?? []).some((v: any) => v != null);
  for (const r of rows) if (noVol && (r.k === "vwap" || r.k === "vol")) r.why = "Needs futures volume; this session's data has index prices only (DhanHQ index candles carry no volume).";
  return { loading: false, rows: [comp, ...rows], times: use.map((b) => b.start_ms as number), source: ind.volume_source, last: use[use.length - 1] };
}

/** One plain sentence on what the heatmap says now. */
export function heatSummary(rows: Row[], name: string): { text: string; v: number | null } {
  const comp = rows.find((r) => r.k === "comp");
  const i = (comp?.vals.length ?? 0) - 1;
  const v = i >= 0 ? comp!.vals[i] : null;
  if (v == null) return { text: `${name}: not enough data for a reading yet.`, v };
  const dir = rows.filter((r) => r.kind === "dir" && r.k !== "comp");
  const bull = dir.filter((r) => (r.vals[i] ?? 0) >= 0.2).map((r) => r.label), bear = dir.filter((r) => (r.vals[i] ?? 0) <= -0.2).map((r) => r.label);
  const prev = i >= 3 ? comp!.vals[i - 3] : null;
  const drift = prev == null ? "" : v - prev > 0.15 ? " and strengthening over the last 15 minutes" : prev - v > 0.15 ? " and weakening over the last 15 minutes" : " and steady over the last 15 minutes";
  const vol = rows.find((r) => r.k === "atr")?.vals[i];
  const volW = vol == null ? "" : vol > 0.6 ? " Volatility is high against the session's median." : vol < 0.3 ? " Volatility is low against the session's median." : "";
  return { v, text: `${name} reads ${toneWord(v)} (${fmt(v * 100, 0)} of ±100)${drift}. ${bull.length} of ${dir.length} indicators lean bullish${bull.length ? ` (${bull.slice(0, 4).join(", ")})` : ""}, ${bear.length} lean bearish${bear.length ? ` (${bear.slice(0, 4).join(", ")})` : ""}.${volW}` };
}

const hhmm = (ms: number) => new Date(ms).toLocaleTimeString("en-IN", { timeZone: "Asia/Kolkata", hour: "2-digit", minute: "2-digit", hour12: false });

export function IndexHeatmap({ focus, n = 18, className = "c12" }: { focus: string; n?: number; className?: string }) {
  const { loading, rows, times, last } = useRows(focus, n);
  const sm = heatSummary(rows, NAME[focus] ?? focus);
  const li = times.length - 1;
  return (
    <Card title={`Bull / bear heatmap · ${NAME[focus] ?? focus} · 5-minute bars`} className={`${className} heat`}
      right={<span className="heat-legend" aria-hidden><i style={cellStyle(-0.9, "dir")}>Strong bear</i><i style={cellStyle(-0.4, "dir")}>Bear</i><i style={cellStyle(0, "dir")}>Neutral</i><i style={cellStyle(0.4, "dir")}>Bull</i><i style={cellStyle(0.9, "dir")}>Strong bull</i><i style={cellStyle(0.8, "mag")}>High vol</i></span>}>
      {loading ? <Empty>Loading…</Empty> : !times.length ? <Empty>No closed 5-minute bars for {NAME[focus] ?? focus} yet.</Empty> : (<>
        <p className="heat-sum" style={cellStyle(sm.v, "dir")}>{sm.text}</p>
        <p className="stamp">Last bar {hhmm(times[li])}–{hhmm((last?.end_ms ?? times[li] + 300_000))} IST · {new Date(times[li]).toLocaleDateString("en-IN", { timeZone: "Asia/Kolkata", day: "2-digit", month: "short", year: "numeric" })} · source: DhanHQ index candles and this app's indicators</p>
        <div className="table-wrap">
          <table className="heatgrid">
            <thead><tr><th />{times.map((t) => <th key={t}>{hhmm(t)}</th>)}<th className="now">Now</th></tr></thead>
            <tbody>{rows.map((r) => (
              <tr key={r.k} className={r.k === "comp" ? "comp" : r.kind === "mag" ? "mag" : ""}>
                <th title={r.hint}>{r.label}</th>
                {r.vals.map((v, i) => <td key={i} style={cellStyle(v, r.kind)} title={`${r.label} at ${hhmm(times[i])}: ${r.raw[i] ?? r.why ?? "no data"}${r.rel[i] && r.rel[i] !== r.raw[i] ? ` (${r.rel[i]})` : ""}${r.kind === "dir" ? ` · ${toneWord(v)}` : ""}`}>{r.k === "comp" ? (v == null ? "" : fmt(v * 100, 0)) : ""}</td>)}
                <td className="now" style={cellStyle(r.vals[li], r.kind)} title={r.why ?? r.hint}>{r.vals[li] == null ? (r.why ? "needs futures volume" : "—") : r.kind === "dir" ? toneWord(r.vals[li]) : (r.vals[li]! > 0.6 ? "high" : r.vals[li]! < 0.3 ? "low" : "normal")}</td>
              </tr>))}</tbody>
          </table>
        </div>
      </>)}
      <p className="small muted">Green = bullish, red = bearish, deeper = stronger; amber rows show volume and volatility from low to high. Hover a cell for its value in points and in relative terms (% of price, ATR). Composite is the average of the directional rows (−100…+100). A picture of the indicators, not a trade signal.</p>
    </Card>
  );
}

/** Side by side: the latest bar of both indices, one row per indicator, on a common relative scale. */
export function CrossHeatmap() {
  const a = useRows("NIFTY", 1), b = useRows("BANKNIFTY", 1);
  const [mode, setMode] = useState<"rel" | "pts">(() => { try { return (localStorage.getItem("qe.crossMode") as any) || "rel"; } catch { return "rel"; } });
  const pick = (m: "rel" | "pts") => { setMode(m); try { localStorage.setItem("qe.crossMode", m); } catch { /* */ } };
  const title = "NIFTY vs BANK NIFTY · latest 5-minute bar";
  if (a.loading || b.loading) return <Card title={title} className="c12"><Empty>Loading…</Empty></Card>;
  const cell = (r: Row | undefined) => {
    if (!r) return <td>—</td>;
    const v = r.vals[0] ?? null, txt = (mode === "rel" ? r.rel[0] : r.raw[0]);
    return <td style={cellStyle(v, r.kind)} title={r.why ?? `${r.raw[0] ?? ""} · ${r.rel[0] ?? ""}`}>{txt ?? (r.why ? "needs futures volume" : "—")}{r.kind === "dir" && v != null ? <small> · {toneWord(v)}</small> : null}</td>;
  };
  return (
    <Card title={title} className="c12 heat" right={<span className="seg" role="group" aria-label="Scale">
      <button className={mode === "rel" ? "on" : ""} onClick={() => pick("rel")} title="% of price and multiples of ATR: comparable between the two indices">Relative (%, ATR)</button>
      <button className={mode === "pts" ? "on" : ""} onClick={() => pick("pts")} title="Index points: BANK NIFTY is about 2.3 times NIFTY, so its point moves are larger">Points</button></span>}>
      <p className="small">Why the numbers differ: BANK NIFTY trades about 2.3 times higher than NIFTY 50 (for example 59,000 vs 26,000), so the same percentage move is about 2.3 times as many points. The colours are already on a common scale (each value divided by that index's own ATR), and <b>Relative</b> shows the values as % of price and in ATR so the two columns compare like for like.</p>
      <table className="heatgrid cross">
        <colgroup><col className="side" /><col className="mid" /><col className="side" /></colgroup>
        <thead><tr><th>NIFTY 50</th><th>Indicator</th><th>BANK NIFTY</th></tr></thead>
        <tbody>{a.rows.map((r, i) => (
          <tr key={r.k} className={r.k === "comp" ? "comp" : ""}>
            {cell(r)}<th title={r.hint}>{r.label}</th>{cell(b.rows[i])}
          </tr>))}</tbody>
      </table>
      <p className="small muted">Latest closed bar: NIFTY {a.times[0] ? hhmm(a.times[0]) : "—"} IST, BANK NIFTY {b.times[0] ? hhmm(b.times[0]) : "—"} IST · source: DhanHQ index candles and this app's indicators. Display only.</p>
    </Card>
  );
}
