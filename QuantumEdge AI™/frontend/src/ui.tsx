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
