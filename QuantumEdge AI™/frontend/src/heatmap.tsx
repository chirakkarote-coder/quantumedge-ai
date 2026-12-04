/* Bull / bear heatmap: the last 5-minute bars of one index, each indicator shaded from strong bearish (red)
   through neutral to strong bullish (green); volume and volatility shaded from low to high (amber).
   Built only from the app's own candles, indicators and regime history. A picture of the numbers,
   not a signal (decision_use = false). */
import { fmt, usePoll } from "./api";
import { Card, Empty } from "./ui";

const NAME: Record<string, string> = { NIFTY: "NIFTY 50", BANKNIFTY: "BANK NIFTY" };
const clamp = (x: number, a = -1, b = 1) => Math.max(a, Math.min(b, x));
const th = Math.tanh;

type Row = { k: string; label: string; kind: "dir" | "mag"; hint: string; vals: (number | null)[]; raw: (string | null)[] };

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
  if (!cd || !ind) return { loading: true, rows: [] as Row[], times: [] as number[] };
  const bars: any[] = (cd.bars ?? []).filter((b: any) => b.state !== "OPEN" && b.close != null);
  const idx: Record<number, number> = {};
  (ind.t ?? []).forEach((t: number, i: number) => { idx[t] = i; });
  const use = bars.slice(-n);
  const hist: any[] = rg?.history?.[u] ?? [];
  const vols: number[] = (ind.volume ?? []).filter((v: any) => v != null);
  const vMed = median(vols);
  const atrs: number[] = (ind.atr ?? []).filter((v: any) => v != null);
  const aMed = median(atrs);
  const at = (k: string, b: any) => { const i = idx[b.start_ms]; return i == null ? null : (ind[k]?.[i] ?? null); };
  const mk = (k: string, label: string, kind: "dir" | "mag", hint: string, f: (b: any) => [number | null, string | null]): Row => {
    const vr = use.map((b) => { try { return f(b); } catch { return [null, null] as [null, null]; } });
    return { k, label, kind, hint, vals: vr.map((x) => x[0]), raw: vr.map((x) => x[1]) };
  };
  const rows: Row[] = [
    mk("move", "Bar move", "dir", "Close minus open of the 5-minute bar, in ATR", (b) => { const a = at("atr", b); return a ? [th((b.close - b.open) / a), `${fmt(b.close - b.open, 1)} pts`] : [null, null]; }),
    mk("vwap", "Price vs VWAP", "dir", "Close minus VWAP, in ATR", (b) => { const a = at("atr", b), w = at("vwap", b); return a && w != null ? [th((b.close - w) / a / 1.5), `${fmt(b.close - w, 1)} pts`] : [null, null]; }),
    mk("ema", "EMA 20 vs 50", "dir", "EMA 20 minus EMA 50, in ATR", (b) => { const a = at("atr", b), e1 = at("ema20", b), e2 = at("ema50", b); return a && e1 != null && e2 != null ? [th((e1 - e2) / a), `${fmt(e1 - e2, 1)}`] : [null, null]; }),
    mk("rsi", "RSI 14", "dir", "RSI above 50 is bullish, below is bearish (70 / 30 = strong)", (b) => { const r = at("rsi", b); return r != null ? [clamp((r - 50) / 20), fmt(r, 0)] : [null, null]; }),
    mk("macd", "MACD histogram", "dir", "MACD minus signal, relative to ATR", (b) => { const a = at("atr", b), h = at("macd_hist", b); return a && h != null ? [th(h / (0.25 * a)), fmt(h, 2)] : [null, null]; }),
    mk("dmi", "ADX / DI", "dir", "Direction of DI+ vs DI−, weighted by trend strength (ADX 25 = full)", (b) => { const p = at("di_plus", b), m = at("di_minus", b), x = at("adx", b); return p != null && m != null && x != null && p + m > 0 ? [((p - m) / (p + m)) * clamp(x / 25, 0, 1) * 1.6, `ADX ${fmt(x, 0)}`] : [null, null]; }),
    mk("st", "Supertrend", "dir", "Supertrend 10,3 side", (b) => { const s = at("supertrend", b); return s != null ? [s > 0 ? 0.7 : -0.7, s > 0 ? "UP" : "DOWN"] : [null, null]; }),
    mk("reg", "Regime score D", "dir", "The regime engine's composite score at the bar close (−100…+100)", (b) => {
      const end = b.end_ms ?? b.start_ms + 300_000; let d: any = null;
      for (const h of hist) { if (h.ts_ms <= end) d = h; else break; }
      return d && d.D != null ? [clamp(d.D / 60), fmt(d.D, 0)] : [null, null]; }),
    mk("vol", "Volume (relative)", "mag", "Futures volume of the bar vs the session's median bar", (b) => { const v = at("volume", b); return v != null && vMed ? [clamp(v / vMed / 2.5, 0, 1), `${fmt(v / vMed, 1)}×`] : [null, null]; }),
    mk("rng", "Volatility (range)", "mag", "High minus low of the bar, in ATR", (b) => { const a = at("atr", b); return a ? [clamp((b.high - b.low) / a / 2, 0, 1), `${fmt((b.high - b.low) / a, 1)} ATR`] : [null, null]; }),
    mk("atr", "Volatility (ATR level)", "mag", "ATR vs the session's median ATR", (b) => { const a = at("atr", b); return a && aMed ? [clamp(a / aMed / 2, 0, 1), `${fmt(a / aMed, 2)}×`] : [null, null]; }),
  ];
  const dir = rows.filter((r) => r.kind === "dir");
  const comp: Row = { k: "comp", label: "Composite", kind: "dir", hint: "Average of the directional rows above (each −1…+1)", raw: [], vals: [] };
  use.forEach((_, i) => { const xs = dir.map((r) => r.vals[i]).filter((v): v is number => v != null); const m = xs.length ? xs.reduce((a, b) => a + b, 0) / xs.length : null; comp.vals.push(m); comp.raw.push(m == null ? null : fmt(m * 100, 0)); });
  return { loading: false, rows: [comp, ...rows], times: use.map((b) => b.start_ms as number), source: ind.volume_source };
}

const hhmm = (ms: number) => new Date(ms).toLocaleTimeString("en-IN", { timeZone: "Asia/Kolkata", hour: "2-digit", minute: "2-digit", hour12: false });

export function IndexHeatmap({ focus, n = 18, className = "c12" }: { focus: string; n?: number; className?: string }) {
  const { loading, rows, times } = useRows(focus, n);
  return (
    <Card title={`Bull / bear heatmap · ${NAME[focus] ?? focus} · 5-minute bars`} className={`${className} heat`}
      right={<span className="heat-legend" aria-hidden><i style={cellStyle(-0.9, "dir")}>Strong bear</i><i style={cellStyle(-0.4, "dir")}>Bear</i><i style={cellStyle(0, "dir")}>Neutral</i><i style={cellStyle(0.4, "dir")}>Bull</i><i style={cellStyle(0.9, "dir")}>Strong bull</i><i style={cellStyle(0.8, "mag")}>High vol</i></span>}>
      {loading ? <Empty>Loading…</Empty> : !times.length ? <Empty>No closed 5-minute bars for {NAME[focus] ?? focus} yet.</Empty> : (
        <div className="table-wrap">
          <table className="heatgrid">
            <thead><tr><th />{times.map((t) => <th key={t}>{hhmm(t)}</th>)}</tr></thead>
            <tbody>{rows.map((r) => (
              <tr key={r.k} className={r.k === "comp" ? "comp" : r.kind === "mag" ? "mag" : ""}>
                <th title={r.hint}>{r.label}</th>
                {r.vals.map((v, i) => <td key={i} style={cellStyle(v, r.kind)} title={`${r.label} at ${hhmm(times[i])}: ${r.raw[i] ?? "no data"}${r.kind === "dir" ? ` (${toneWord(v)})` : ""}`}>{r.k === "comp" ? (v == null ? "" : fmt(v * 100, 0)) : ""}</td>)}
              </tr>))}</tbody>
          </table>
        </div>
      )}
      <p className="small muted">Green = bullish, red = bearish, deeper = stronger; amber rows show volume and volatility from low to high. Hover a cell for its value. Composite is the average of the directional rows (−100…+100). A picture of the indicators, not a trade signal.</p>
    </Card>
  );
}

/** Side by side: the latest bar of both indices, one row per indicator. */
export function CrossHeatmap() {
  const a = useRows("NIFTY", 1), b = useRows("BANKNIFTY", 1);
  if (a.loading || b.loading) return <Card title="NIFTY vs BANK NIFTY · latest 5-minute bar" className="c12"><Empty>Loading…</Empty></Card>;
  return (
    <Card title="NIFTY vs BANK NIFTY · latest 5-minute bar" className="c12 heat">
      <table className="heatgrid cross">
        <thead><tr><th>NIFTY 50</th><th>Indicator</th><th>BANK NIFTY</th></tr></thead>
        <tbody>{a.rows.map((r, i) => {
          const r2 = b.rows[i];
          return (
            <tr key={r.k} className={r.k === "comp" ? "comp" : ""}>
              <td style={cellStyle(r.vals[0] ?? null, r.kind)}>{r.raw[0] ?? "—"}{r.kind === "dir" && r.vals[0] != null ? <small> · {toneWord(r.vals[0])}</small> : null}</td>
              <th title={r.hint}>{r.label}</th>
              <td style={cellStyle(r2?.vals[0] ?? null, r.kind)}>{r2?.raw[0] ?? "—"}{r.kind === "dir" && r2?.vals[0] != null ? <small> · {toneWord(r2.vals[0])}</small> : null}</td>
            </tr>);
        })}</tbody>
      </table>
    </Card>
  );
}
