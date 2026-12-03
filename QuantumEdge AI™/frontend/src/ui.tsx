import React from "react";

export function Badge({ kind, children, title }: { kind?: string; children: React.ReactNode; title?: string }) {
  return <span className={`badge ${kind ?? ""}`} title={title}>{children}</span>;
}

const PROV: Record<string, string> = {
  REAL: "ok", DERIVED: "info", PROXY: "warn", ESTIMATED: "warn", SYNTHETIC: "synthetic", STATIC: "muted", UNAVAILABLE: "bad",
};
export function Prov({ p, stale }: { p?: string; stale?: boolean }) {
  if (!p) return null;
  return <Badge kind={stale ? "muted" : PROV[p] ?? "muted"} title={stale ? "STALE" : p}>{stale ? `${p} · STALE` : p}</Badge>;
}

export function Card({ title, right, children, className }: { title: React.ReactNode; right?: React.ReactNode; children: React.ReactNode; className?: string }) {
  return (
    <section className={`card ${className ?? ""}`}>
      <header><h3>{title}</h3>{right}</header>
      <div className="card-body">{children}</div>
    </section>
  );
}

export function Empty({ children }: { children: React.ReactNode }) {
  return <p className="empty">{children}</p>;
}

export function Table({ cols, rows, dense }: { cols: { k: string; label: string; r?: (row: any) => React.ReactNode; num?: boolean }[]; rows: any[]; dense?: boolean }) {
  if (!rows?.length) return <Empty>No rows yet.</Empty>;
  return (
    <div className="table-wrap">
      <table className={dense ? "dense" : ""}>
        <thead><tr>{cols.map((c) => <th key={c.k} className={c.num ? "num" : ""}>{c.label}</th>)}</tr></thead>
        <tbody>
          {rows.map((row, i) => (
            <tr key={i}>{cols.map((c) => <td key={c.k} className={c.num ? "num" : ""}>{c.r ? c.r(row) : row[c.k] ?? "—"}</td>)}</tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function Meter({ value, max = 1, kind }: { value: number | null | undefined; max?: number; kind?: string }) {
  const v = value == null ? 0 : Math.max(0, Math.min(1, value / max));
  return <span className="meter"><span className={`fill ${kind ?? ""}`} style={{ width: `${v * 100}%` }} /></span>;
}

export function Codes({ codes }: { codes?: string[] }) {
  if (!codes?.length) return <span className="muted">—</span>;
  return <span className="codes">{codes.map((c) => <code key={c}>{c}</code>)}</span>;
}

/** Standard panel for a section whose data source or model does not exist yet. Never shows numbers. */
/** Status register categories (adopted 4 Dec 2026): why a panel has no data. */
export type GapStatus = "UNAVAILABLE" | "NO PERMITTED SOURCE" | "COLLECTOR NOT BUILT" | "INSUFFICIENT HISTORY" | "NEEDS AI MODEL" | "DISABLED (PAPER MODE)" | "NOT BUILT";
const GAP_KIND: Record<GapStatus, string> = {
  "UNAVAILABLE": "bad", "NO PERMITTED SOURCE": "bad", "COLLECTOR NOT BUILT": "warn", "INSUFFICIENT HISTORY": "warn",
  "NEEDS AI MODEL": "muted", "DISABLED (PAPER MODE)": "info", "NOT BUILT": "muted",
};
export function Unavailable({ title, needs, phase = "a later phase", note, className, status = "UNAVAILABLE" }: { title: string; needs: string; phase?: string; note?: string; className?: string; status?: GapStatus }) {
  return (
    <section className={`card unavail ${className ?? ""}`}>
      <header><h3>{title}</h3><Badge kind={GAP_KIND[status] as any} title="Status register category">{status}</Badge></header>
      <div className="card-body">
        <p><b>Needs:</b> {needs}</p>
        <p className="small muted">Planned for {phase}. This panel never shows placeholder or zero values.{note ? ` ${note}` : ""}</p>
      </div>
    </section>
  );
}

/** UI data state (QEA-UI-001): LIVE, DELAYED, STALE, SYNTHETIC, UNAVAILABLE. Colour is never the only signal. */
export function dataState(ageMs?: number | null, prov?: string): { label: string; kind: string } {
  if (ageMs == null) return { label: "UNAVAILABLE", kind: "bad" };
  if (prov === "SYNTHETIC") return { label: ageMs > 20000 ? "SYNTHETIC · STALE" : "SYNTHETIC", kind: "synthetic" };
  if (ageMs <= 5000) return { label: "LIVE", kind: "ok" };
  if (ageMs <= 20000) return { label: "DELAYED", kind: "warn" };
  return { label: "STALE", kind: "muted" };
}
export function DataState({ ageMs, prov }: { ageMs?: number | null; prov?: string }) {
  const s = dataState(ageMs, prov);
  return <Badge kind={s.kind} title={ageMs == null ? "no data" : `age ${Math.round(ageMs / 1000)} s`}>{s.label}</Badge>;
}

export function Tile({ label, value, sub, cls, children }: { label: string; value: React.ReactNode; sub?: React.ReactNode; cls?: string; children?: React.ReactNode }) {
  return <div className="tile"><span>{label}</span><b className={cls}>{value}</b>{sub != null && <small>{sub}</small>}{children}</div>;
}
