/* Plain meaning of every code the app shows: hover tooltips everywhere, and the Glossary page. */
import React, { useEffect, useState } from "react";
import { get, usePoll } from "./api";
import { Badge, Card, REASONS, Table } from "./ui";

let G: any = null;
const subs = new Set<() => void>();
get("/api/glossary").then((g) => { G = g; subs.forEach((f) => f()); }).catch(() => { /* backend not up yet */ });
function useG() {
  const [, setN] = useState(0);
  useEffect(() => { const f = () => setN((n) => n + 1); subs.add(f); return () => { subs.delete(f); }; }, []);
  return G;
}

export function codeMeaning(code: string): string | undefined {
  const m = /^REG(\d{2})$/.exec(code);
  if (m && G) { const r = G.regimes.find((x: any) => x.code === Number(m[1])); return r ? `${r.ref} ${r.name}: ${r.meaning} Rule: ${r.rule}` : undefined; }
  if (/^S\d{2}$/.test(code) && G) { const s = G.strategies.find((x: any) => x.sid === code); return s ? `${s.sid} ${s.name} (${s.structure}); allowed in ${s.regimes.join(", ")}` : undefined; }
  if (/^SC\d{2}$/.test(code) && G) { const s = G.scalping.find((x: any) => x.sid === code); return s ? `${s.sid} ${s.name} · ${s.category}` : undefined; }
  return REASONS[code];
}

/** Wrap codes (REG20, S01, SC03, STR_CHOPPY_NO_TRADE) found in text with a hover meaning. */
export function glossText(text: string): React.ReactNode {
  if (!text) return text;
  const parts = text.split(/\b(REG\d{2}|SC\d{2}|S\d{2}|[A-Z]{2,5}_[A-Z0-9_]{2,})\b/);
  if (parts.length === 1) return text;
  return parts.map((p, i) => { const m = i % 2 ? codeMeaning(p) : undefined; return m ? <abbr key={i} className="gl" title={m}>{p}</abbr> : p; });
}

/** "REG20 Choppy / Whipsaw" with its meaning on hover and in a short line when asked. */
export function Reg({ r, plain }: { r: any; plain?: boolean }) {
  const g = useG();
  if (!r?.regime_ref) return <>—</>;
  const x = g?.regimes?.find((y: any) => y.ref === r.regime_ref);
  return (
    <>
      <abbr className="gl regime" title={x ? `${x.meaning} Rule: ${x.rule}` : undefined}>{r.regime_ref} {r.regime_name}</abbr>
      {plain && x && <span className="muted small"> · {x.meaning}</span>}
    </>
  );
}

export function GlossaryPage() {
  const { data: g } = usePoll<any>("/api/glossary", 600000);
  const { data: rg } = usePoll<any>("/api/regime", 10000);
  const [q, setQ] = useState("");
  const f = (s: string) => !q || s.toLowerCase().includes(q.toLowerCase());
  const now = new Set(Object.values(rg?.regime ?? {}).map((r: any) => r?.regime_ref).filter(Boolean));
  if (!g) return <Card title="Glossary"><p className="muted">Loading…</p></Card>;
  return (
    <div className="stack">
      <div className="picker"><label>Search <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="e.g. REG20, choppy, ECO_RR, SC06" /></label></div>
      <Card title="Market regimes (REG01–REG20)">
        <Table dense cols={[
          { k: "ref", label: "Code", r: (r) => <b>{r.ref}{now.has(r.ref) ? <> <Badge kind="info">NOW</Badge></> : null}</b> },
          { k: "name", label: "Name" },
          { k: "direction", label: "Lean", r: (r) => <Badge kind={r.direction === "BULLISH" ? "ok" : r.direction === "BEARISH" ? "bad" : "muted"}>{r.direction}</Badge> },
          { k: "meaning", label: "What it means" },
          { k: "rule", label: "How the app decides", r: (r) => <span className="small">{r.rule}</span> },
          { k: "check_order", label: "Check order", num: true },
          { k: "paper_strategies", label: "Paper strategies allowed", r: (r) => <span className="small">{r.paper_strategies.join(", ") || "none (no new trades)"}</span> },
        ]} rows={g.regimes.filter((r: any) => f(`${r.ref} ${r.name} ${r.meaning} ${r.rule}`))} />
        <p className="small muted">{g.note} "NOW" marks the regime NIFTY or BANK NIFTY is in at the moment. Regimes are re-evaluated on every closed 5-minute bar, and a change needs 2 bars in a row (hysteresis) so the label does not flicker.</p>
      </Card>
      <Card title="Reason codes (why something was blocked)">
        <Table dense cols={[{ k: "c", label: "Code", r: (r) => <code>{r.c}</code> }, { k: "t", label: "Meaning" }]}
          rows={Object.entries(REASONS).map(([c, t]) => ({ c, t })).filter((r) => f(`${r.c} ${r.t}`))} />
      </Card>
      <Card title="Paper strategies (S00–S15)">
        <Table dense cols={[{ k: "sid", label: "Code" }, { k: "name", label: "Strategy" }, { k: "structure", label: "Structure" },
          { k: "status", label: "Status" }, { k: "regimes", label: "Allowed regimes", r: (s) => s.regimes.length === 20 ? "all" : s.regimes.join(", ") },
          { k: "underlyings", label: "Index", r: (s) => s.underlyings.join(", ") }]}
          rows={g.strategies.filter((s: any) => f(`${s.sid} ${s.name} ${s.structure}`))} />
      </Card>
      <Card title="Scalping setups (SC01–SC10)">
        <Table dense cols={[{ k: "sid", label: "Code" }, { k: "name", label: "Setup" }, { k: "category", label: "Type" }, { k: "priority", label: "Priority" },
          { k: "uses", label: "Evidence it uses", r: (s) => s.uses.join(", ") }]} rows={g.scalping.filter((s: any) => f(`${s.sid} ${s.name} ${s.category}`))} />
      </Card>
      <Card title="Other terms">
        <Table dense cols={[{ k: "term", label: "Term" }, { k: "meaning", label: "Meaning" }]} rows={g.terms.filter((t: any) => f(`${t.term} ${t.meaning}`))} />
      </Card>
    </div>
  );
}
