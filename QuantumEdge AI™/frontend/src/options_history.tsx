/* Options panels built on this run's option-chain history (display only):
 * OI change and build-up by strike, unusual volume, PCR through the day, ATM IV and term structure. */
import React, { useState } from "react";
import { fmt, istTime, usePoll } from "./api";
import { LineChart, timeFmt } from "./charts";
import { Badge, Card, Empty, Unavailable } from "./ui";
import { SortTable } from "./board";

const useHist = (u: string, expiry?: string) => usePoll<any>(`/api/options_history/${u}${expiry ? `?expiry=${expiry}` : ""}`, 6000).data;
const signed = (v?: number | null, d = 0, unit = "") => (v == null ? "—" : <span className={v > 0 ? "pos" : v < 0 ? "neg" : ""}>{v > 0 ? "+" : ""}{fmt(v, d)}{unit}</span>);
const BU: Record<string, string> = { "LONG BUILD-UP": "ok", "SHORT COVERING": "ok", "SHORT BUILD-UP": "bad", "LONG UNWINDING": "bad" };
const bu = (v?: string | null) => (v ? <Badge kind={BU[v] ?? "muted"}>{v}</Badge> : "—");
const Since = ({ h }: { h: any }) => <span className="small muted">since {timeFmt(h.from_ms)} · {h.samples} snapshots</span>;

function Pending({ title, h, className }: { title: string; h: any; className?: string }) {
  return <Card title={title} className={className}><Empty>{h ? h.note : "Loading…"}</Empty></Card>;
}

export function OiChangePanel({ u, expiry }: { u: string; expiry?: string }) {
  const h = useHist(u, expiry);
  if (!h?.available) return <Pending title="OI change and build-up by strike" h={h} className="span2" />;
  return (
    <Card title="OI change and build-up by strike" className="span2" right={<Since h={h} />}>
      <SortTable rows={h.oi_change.map((r: any) => ({ ...r, name: String(r.strike) }))} rowClass={(r) => (r.atm ? "atm-row" : "")} cols={[
        { k: "strike", label: "Strike", num: true, r: (r) => <>{fmt(r.strike, 0)}{r.atm && <> <Badge kind="ok">ATM</Badge></>}</> },
        { k: "ce_oi", label: "CE OI", num: true, r: (r) => fmt(r.ce_oi, 0) },
        { k: "ce_oi_chg", label: "CE OI chg", num: true, r: (r) => signed(r.ce_oi_chg) },
        { k: "ce_oi_chg_pct", label: "CE OI chg %", num: true, r: (r) => signed(r.ce_oi_chg_pct, 2, "%") },
        { k: "ce_buildup", label: "CE reading", r: (r) => bu(r.ce_buildup) },
        { k: "pe_oi", label: "PE OI", num: true, r: (r) => fmt(r.pe_oi, 0) },
        { k: "pe_oi_chg", label: "PE OI chg", num: true, r: (r) => signed(r.pe_oi_chg) },
        { k: "pe_oi_chg_pct", label: "PE OI chg %", num: true, r: (r) => signed(r.pe_oi_chg_pct, 2, "%") },
        { k: "pe_buildup", label: "PE reading", r: (r) => bu(r.pe_buildup) },
      ]} />
      <p className="small muted">{h.baseline_note} Reading: price up with OI up = long build-up; price down with OI up = short build-up; price up with OI down = short covering; price down with OI down = long unwinding (textbook labels, not signals). For change against the previous day, see Index Options (monthly).</p>
    </Card>
  );
}

export function UnusualVolumePanel({ u, expiry }: { u: string; expiry?: string }) {
  const h = useHist(u, expiry);
  if (!h?.available) return <Pending title="Unusual volume detection" h={h} />;
  const uv = h.unusual_volume;
  return (
    <Card title="Unusual volume detection" right={<Since h={h} />}>
      {uv.status !== "OK" ? <p className="small"><Badge kind="warn">{uv.status}</Badge> {uv.note}</p> :
        !uv.flags.length ? <Empty>No strike is trading unusually in the latest minute.</Empty> :
          <SortTable rows={uv.flags.map((f: any) => ({ ...f, name: `${f.strike}${f.kind}` }))} initial="multiple" cols={[
            { k: "strike", label: "Strike", num: true, r: (r) => fmt(r.strike, 0) }, { k: "kind", label: "Side" },
            { k: "interval_volume", label: "Last minute", num: true, r: (r) => fmt(r.interval_volume, 0) },
            { k: "median_interval", label: "Median minute", num: true, r: (r) => fmt(r.median_interval, 0) },
            { k: "multiple", label: "Multiple", num: true, r: (r) => `${fmt(r.multiple, 1)}×` },
          ]} />}
      {uv.rule && <p className="small muted">{uv.rule}</p>}
    </Card>
  );
}

const PCR_IV: [number, string][] = [[0, "Every snapshot"], [15, "15 s"], [30, "30 s"], [60, "1 min"], [180, "3 min"], [300, "5 min"], [900, "15 min"]];

/** PCR at every option-chain snapshot (as often as DhanHQ allows), shown at the interval picked. */
export function PcrLivePanel({ u, expiry }: { u: string; expiry?: string }) {
  const [iv, setIv] = useState(0);
  const [ex, setEx] = useState<string | undefined>(expiry);
  const q = `/api/pcr/${u}?interval_s=${iv}${ex ?? expiry ? `&expiry=${ex ?? expiry}` : ""}`;
  const { data: p } = usePoll<any>(q, 3000);
  if (!p?.available) return <Pending title="PCR (live, every snapshot)" h={p} className="span2" />;
  const last = p.last ?? {};
  return (
    <Card title={`PCR (live) · ${u} ${p.expiry}`} className="span2" right={<span className="small">
      PCR (OI) <b>{fmt(last.pcr_oi, 3)}</b> · PCR (vol) <b>{fmt(last.pcr_vol, 3)}</b> at {istTime(last.t)} IST</span>}>
      <div className="subtabs inline">
        {PCR_IV.map(([s, l]) => <button key={s} className={iv === s ? "on" : ""} onClick={() => setIv(s)}>{l}</button>)}
        {p.expiries.length > 1 && <span className="small muted"> · expiry </span>}
        {p.expiries.length > 1 && p.expiries.map((e: string) => <button key={e} className={p.expiry === e ? "on" : ""} onClick={() => setEx(e)}>{e}</button>)}
      </div>
      <LineChart height={220} xFmt={timeFmt} yFmt={(v) => fmt(v, 2)} refs={[{ y: 1, label: "1.0", color: "var(--muted)" } as any]} series={[
        { name: "PCR (OI)", color: "var(--c2)", points: p.points.filter((x: any) => x.pcr_oi != null).map((x: any) => ({ x: x.t, y: x.pcr_oi })) },
        { name: "PCR (volume)", color: "var(--c5)", points: p.points.filter((x: any) => x.pcr_vol != null).map((x: any) => ({ x: x.t, y: x.pcr_vol })) },
      ]} />
      <p className="small muted">{p.snapshots} snapshots, one about every {fmt(p.median_gap_s, 0)} s for this expiry (DhanHQ allows one option-chain call every 3 s, shared across expiries). Before the app caught up with the morning, one snapshot a minute is kept. {p.note}</p>
    </Card>
  );
}

export function PcrHistoryPanel({ u, expiry }: { u: string; expiry?: string }) {
  const h = useHist(u, expiry);
  if (!h?.available) return <Pending title="PCR history and trend" h={h} className="span2" />;
  const p = h.pcr;
  return (
    <Card title="PCR history and trend" className="span2" right={<span className="small">30-min trend {p.trend_30m ? <Badge kind="info">{p.trend_30m}</Badge> : "—"}</span>}>
      <LineChart height={200} xFmt={timeFmt} yFmt={(v) => fmt(v, 2)} refs={[{ y: 1, label: "1.0", color: "var(--muted)" } as any]} series={[
        { name: "PCR (OI)", color: "var(--c2)", points: p.points.filter((x: any) => x.pcr_oi != null).map((x: any) => ({ x: x.t, y: x.pcr_oi })) },
        { name: "PCR (volume)", color: "var(--c5)", points: p.points.filter((x: any) => x.pcr_vol != null).map((x: any) => ({ x: x.t, y: x.pcr_vol })) },
      ]} />
      <p className="small">PCR (OI) {fmt(p.first, 2)} at {timeFmt(h.from_ms)} → {fmt(p.last, 2)} now{p.slope_per_hour != null ? ` (${p.slope_per_hour >= 0 ? "+" : ""}${fmt(p.slope_per_hour, 2)} per hour over the last 30 minutes)` : ""}. Above 1 means more puts than calls are open.</p>
    </Card>
  );
}

export function IvHistoryPanel({ u, expiry }: { u: string; expiry?: string }) {
  const h = useHist(u, expiry);
  if (!h?.available) return <Pending title="IV through the day and term structure" h={h} />;
  const iv = h.iv;
  return (
    <>
      <Card title="ATM IV through the day and term structure" right={<Since h={h} />}>
        <LineChart height={180} xFmt={timeFmt} yFmt={(v) => fmt(v, 1) + "%"} series={[
          { name: "ATM IV", color: "var(--ai, var(--c2))", points: iv.points.filter((x: any) => x.atm_iv != null).map((x: any) => ({ x: x.t, y: x.atm_iv })) }]} />
        <p className="small">Now {fmt(iv.current, 2)}% · today's percentile {iv.session_percentile == null ? "— (needs 10 snapshots)" : `${fmt(iv.session_percentile, 0)}`} · today's rank {iv.session_rank == null ? "—" : fmt(iv.session_rank, 0)}</p>
        <p className="small">Term structure (ATM IV by expiry): {iv.term_structure.map((t: any) => `${t.expiry} ${t.atm_iv == null ? "—" : fmt(t.atm_iv, 2) + "%"}`).join(" · ")}</p>
      </Card>
      <Unavailable status="INSUFFICIENT HISTORY" title="IV rank and percentile over a year" needs={iv.rank_252d.note} phase="once 252 days are stored" />
    </>
  );
}
