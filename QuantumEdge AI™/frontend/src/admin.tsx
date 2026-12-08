/* Portfolio optimizer, custom indicator builder, automation workflows and monitoring,
 * research governance and local user management. Paper and display only. */
import React, { useState } from "react";
import { fmt, inr, post, usePoll } from "./api";
import { LineChart, timeFmt, timeFmtS } from "./charts";
import { Badge, Card, Empty, Tile } from "./ui";
import { SortTable } from "./board";

const errText = (e: any) => String(e?.message || e).replace(/^\d+ /, "").replace(/^\{"detail":"(.*)"\}$/, "$1");
const when = (ms?: number | null) => (ms ? `${new Date(ms).toLocaleDateString("en-IN", { timeZone: "Asia/Kolkata", day: "2-digit", month: "short" })} ${timeFmtS(ms)}` : "—");

/* ---------- Portfolio optimizer ---------- */
type Cand = { name: string; underlying: string; direction: string; premium: string; stop: string; lot_size: string };
const blank = (u = "NIFTY", lot = "75"): Cand => ({ name: `${u} position`, underlying: u, direction: "LONG", premium: "", stop: "", lot_size: lot });

export function PortfolioOptimizer() {
  const { data: lim } = usePoll<any>("/api/portfolio/limits", 60000);
  const [rows, setRows] = useState<Cand[]>([blank("NIFTY", "75"), blank("BANKNIFTY", "35")]);
  const [capital, setCapital] = useState("");
  const [res, setRes] = useState<any>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const set = (i: number, k: keyof Cand, v: string) => setRows(rows.map((r, j) => (j === i ? { ...r, [k]: v } : r)));
  const run = async () => {
    try {
      setMsg(null);
      setRes(await post("/api/portfolio/optimize", { candidates: rows, capital: capital ? Number(capital) : null }));
    } catch (e) { setMsg(errText(e)); }
  };
  const L = res?.limits ?? lim?.limits;
  return (
    <div className="stack">
      <Card title="Risk budget allocator" right={<Badge kind="info" title="Allocates the configured risk budget; it does not predict returns">PAPER · DISPLAY ONLY</Badge>}>
        <p className="small">List the positions you are considering, most important first. The allocator gives each the most lots the paper risk limits allow, in that order.</p>
        <div className="table-wrap"><table className="dense"><thead><tr><th>Name</th><th>Index</th><th>Direction</th><th>Premium / unit</th><th>Stop distance / unit</th><th>Lot size</th><th /></tr></thead><tbody>
          {rows.map((r, i) => (
            <tr key={i}>
              <td><input value={r.name} onChange={(e) => set(i, "name", e.target.value)} /></td>
              <td><input value={r.underlying} onChange={(e) => set(i, "underlying", e.target.value.toUpperCase())} style={{ width: 110 }} /></td>
              <td><select value={r.direction} onChange={(e) => set(i, "direction", e.target.value)}><option>LONG</option><option>SHORT</option></select></td>
              <td><input value={r.premium} onChange={(e) => set(i, "premium", e.target.value)} style={{ width: 80 }} /></td>
              <td><input value={r.stop} onChange={(e) => set(i, "stop", e.target.value)} style={{ width: 80 }} /></td>
              <td><input value={r.lot_size} onChange={(e) => set(i, "lot_size", e.target.value)} style={{ width: 60 }} /></td>
              <td><button className="link" onClick={() => setRows(rows.filter((_, j) => j !== i))}>Remove</button></td>
            </tr>))}
        </tbody></table></div>
        <div className="picker">
          {rows.length < 10 && <button className="chip" onClick={() => setRows([...rows, blank()])}>Add position</button>}
          <label>Capital (blank = config {L ? inr(L.capital) : "—"}) <input value={capital} onChange={(e) => setCapital(e.target.value)} style={{ width: 120 }} /></label>
          <button className="chip" onClick={run}>Allocate</button>
        </div>
        {msg && <p className="neg small">{msg}</p>}
      </Card>
      {L && <Card title="Limits used">
        <div className="tiles four">
          <Tile label="Max loss per trade" value={inr(L.max_loss_per_trade)} />
          <Tile label="Premium at risk (all positions)" value={inr(L.premium_at_risk)} />
          <Tile label="Daily loss limit" value={inr(L.daily_loss_limit)} />
          <Tile label="Positions" value={`${L.max_concurrent_positions} at once`} sub={`${L.max_positions_per_underlying} per index · same-direction ×${L.correlation_factor}`} />
        </div>
      </Card>}
      {res && <Card title="Allocation">
        <SortTable rows={res.rows} cols={[
          { k: "name", label: "Position" }, { k: "underlying", label: "Index" }, { k: "direction", label: "Dir" },
          { k: "lots", label: "Lots", num: true }, { k: "quantity", label: "Qty", num: true },
          { k: "premium", label: "Premium", num: true, r: (r) => inr(r.premium) },
          { k: "max_loss", label: "Max loss", num: true, r: (r) => inr(r.max_loss) },
          { k: "binding", label: "Limit that decided it", r: (r) => r.reason ?? r.binding },
        ]} />
        <p className="small">Total premium {inr(res.totals.premium)} ({fmt(res.totals.premium_used_pct, 1)}% of the premium budget) · total max loss {inr(res.totals.max_loss)} {res.totals.within_daily_loss_limit ? <Badge kind="ok">WITHIN DAILY LIMIT</Badge> : <Badge kind="warn">ABOVE DAILY LIMIT</Badge>}</p>
        <p className="small muted">{res.method}</p>
      </Card>}
    </div>
  );
}

/* ---------- Custom indicator builder ---------- */
const COLORS = ["#7aa2f7", "#e0af68", "#9ece6a", "#f7768e", "#bb9af7", "#7dcfff"];

export function CustomIndicatorBuilder() {
  const [u, setU] = useState("NIFTY");
  const [tf, setTf] = useState(5);
  const { data, reload } = usePoll<any>(`/api/custom_indicators?underlying=${u}&tf=${tf}`, 15000);
  const [draft, setDraft] = useState({ name: "", formula: "(close - sma(close, 20)) / std(close, 20)", pane: "separate" });
  const [preview, setPreview] = useState<any>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const items: any[] = data?.indicators ?? [];
  const strip = (x: any) => ({ id: x.id, name: x.name, formula: x.formula, pane: x.pane });
  const save = async (list: any[]) => { try { await post("/api/custom_indicators", { indicators: list }); setMsg(null); reload(); } catch (e) { setMsg(errText(e)); } };
  const tryIt = async () => { try { setMsg(null); setPreview(await post("/api/custom_indicators/preview", { formula: draft.formula, underlying: u, tf })); } catch (e) { setPreview(null); setMsg(errText(e)); } };
  const chart = (src: any, it: any, i: number) => {
    const pts = (src?.t ?? []).map((t: number, k: number) => ({ x: t, y: it.values?.[k] }));
    const series = [{ name: it.name, color: COLORS[i % COLORS.length], points: pts }];
    if (it.pane === "price") series.unshift({ name: `${u} close`, color: "#888", points: (src?.t ?? []).map((t: number, k: number) => ({ x: t, y: src.close[k] })) });
    const last = [...(it.values ?? [])].reverse().find((v: any) => v != null);
    return (
      <Card key={it.id ?? i} title={<>{it.name} <code className="small">{it.formula}</code></>} right={<span className="small">Last <b>{fmt(last, 2)}</b></span>}>
        {it.error ? <p className="neg small">{it.error}</p> : !pts.length ? <Empty>No closed {tf}-minute candles yet in this session.</Empty> :
          <LineChart series={series} height={180} xFmt={timeFmt} yFmt={(v) => fmt(v, 2)} aria={it.name} />}
        {it.id !== "preview" && <p className="small"><button className="link" onClick={() => save(items.filter((x) => x.id !== it.id).map(strip))}>Delete</button></p>}
      </Card>
    );
  };
  return (
    <div className="stack">
      <Card title="Formula" right={<Badge kind="info" title="Never feeds scoring, regime, strategy or orders">RESEARCH ONLY</Badge>}>
        <div className="picker">
          <label>Index <select value={u} onChange={(e) => setU(e.target.value)}><option>NIFTY</option><option>BANKNIFTY</option></select></label>
          <label>Candles <select value={tf} onChange={(e) => setTf(Number(e.target.value))}>{[1, 5, 15].map((x) => <option key={x} value={x}>{x} min</option>)}</select></label>
        </div>
        <div className="picker">
          <label>Name <input value={draft.name} onChange={(e) => setDraft({ ...draft, name: e.target.value })} placeholder="e.g. Z-score 20" /></label>
          <label style={{ flex: 1 }}>Formula <input className="mono" style={{ width: "100%" }} value={draft.formula} onChange={(e) => setDraft({ ...draft, formula: e.target.value })} /></label>
          <label>Draw <select value={draft.pane} onChange={(e) => setDraft({ ...draft, pane: e.target.value })}><option value="separate">On its own</option><option value="price">With the price</option></select></label>
          <button className="chip" onClick={tryIt}>Try it</button>
          <button className="chip" onClick={() => save([...items.map(strip), draft]).then(() => setPreview(null))}>Save</button>
        </div>
        {msg && <p className="neg small">{msg}</p>}
        <p className="small muted">Series: {(data?.series ?? []).join(", ")} (index candles carry no volume). Operators: + − × ÷ and brackets. Functions: {Object.entries(data?.functions ?? {}).map(([k, v]: any) => <span key={k}><code>{k}</code> {String(v).replace(/ \w+\(.*\)$/, "")}; </span>)}</p>
      </Card>
      {preview && chart(preview, preview.indicators[0], 0)}
      {!items.length ? <Card title="Saved indicators"><Empty>No saved custom indicators.</Empty></Card> : items.map((it, i) => chart(data, it, i + 1))}
      <p className="small muted">{data?.note} Saved in data/user_indicators.json (at most {data?.max}).</p>
    </div>
  );
}

/* ---------- Automation workflows and monitoring ---------- */
export function AutomationWorkflows() {
  const { data, reload } = usePoll<any>("/api/automation", 10000);
  const [d, setD] = useState({ name: "", type: "rule", rule_id: "", at: "09:20", action: "NOTIFY" });
  const [msg, setMsg] = useState<string | null>(null);
  const wfs: any[] = data?.workflows ?? [];
  const rules: any[] = data?.rules ?? [];
  const ruleName = (id: string) => rules.find((r) => r.id === id)?.name ?? `missing rule ${id}`;
  const save = async (list: any[]) => { try { await post("/api/automation", { workflows: list }); setMsg(null); reload(); } catch (e) { setMsg(errText(e)); } };
  const add = () => save([...wfs, { name: d.name, action: d.action, enabled: false,
    trigger: d.type === "rule" ? { type: "rule", rule_id: d.rule_id || rules[0]?.id } : { type: "time", at: d.at } }]).then(() => setD({ ...d, name: "" }));
  return (
    <div className="stack">
      <Card title="Workflows" right={<Badge kind="info" title="No workflow action can place, change or cancel an order">PAPER ONLY · NO ORDER ACTIONS</Badge>}>
        <div className="picker">
          <label>Name <input value={d.name} onChange={(e) => setD({ ...d, name: e.target.value })} placeholder="e.g. Tell me when PCR flips" /></label>
          <label>When <select value={d.type} onChange={(e) => setD({ ...d, type: e.target.value })}><option value="rule">An alert rule triggers</option><option value="time">A time of day (IST, Mon–Fri)</option></select></label>
          {d.type === "rule" ? <label>Rule <select value={d.rule_id || rules[0]?.id || ""} onChange={(e) => setD({ ...d, rule_id: e.target.value })}>{rules.map((r) => <option key={r.id} value={r.id}>{r.name}</option>)}</select></label>
            : <label>At <input value={d.at} onChange={(e) => setD({ ...d, at: e.target.value })} style={{ width: 70 }} /></label>}
          <label>Do <select value={d.action} onChange={(e) => setD({ ...d, action: e.target.value })}>{Object.entries(data?.actions ?? {}).map(([k, v]: any) => <option key={k} value={k}>{v}</option>)}</select></label>
          <button className="chip" onClick={add} disabled={d.type === "rule" && !rules.length}>Add workflow</button>
        </div>
        {d.type === "rule" && !rules.length && <p className="small muted">Make an alert rule in Rule Engine first.</p>}
        {msg && <p className="neg small">{msg}</p>}
        {!wfs.length ? <Empty>No workflows yet. New workflows start turned off.</Empty> : <SortTable rows={wfs} cols={[
          { k: "name", label: "Workflow" },
          { k: "trigger", label: "When", r: (r) => (r.trigger.type === "rule" ? `Rule "${ruleName(r.trigger.rule_id)}" triggers` : `${r.trigger.at} IST, Mon–Fri`) },
          { k: "action", label: "Do", r: (r) => data.actions[r.action] },
          { k: "enabled", label: "State", r: (r) => <Badge kind={r.enabled ? "ok" : "muted"}>{r.enabled ? "ON" : "OFF"}</Badge> },
          { k: "x", label: "", r: (r) => <><button className="link" onClick={() => save(wfs.map((x) => (x.id === r.id ? { ...x, enabled: !x.enabled } : x)))}>{r.enabled ? "Turn off" : "Turn on"}</button> · <button className="link" onClick={() => save(wfs.filter((x) => x.id !== r.id))}>Delete</button></> },
        ]} />}
        <p className="small muted">A rule workflow fires when its rule changes into TRIGGERED (not when the app starts with it already triggered). A time workflow fires once a day within 10 minutes after its time. Saved in data/user_workflows.json.</p>
      </Card>
    </div>
  );
}

export function AutomationMonitoring() {
  const { data } = usePoll<any>("/api/automation", 5000);
  const m = data?.monitor;
  return (
    <div className="stack">
      <Card title="Automation checker" right={<Badge kind="info">PAPER ONLY</Badge>}>
        <div className="tiles four">
          <Tile label="Checker" value={m ? (m.running ? "RUNNING" : "STOPPED") : "—"} cls={m?.running ? "pos" : "neg"} sub={m ? `every ${m.interval_s} s` : ""} />
          <Tile label="Last check" value={m?.last_check ? timeFmtS(m.last_check) : "—"} />
          <Tile label="Workflows on" value={`${(data?.workflows ?? []).filter((w: any) => w.enabled).length} of ${(data?.workflows ?? []).length}`} />
          <Tile label="Runs this app session" value={m?.runs?.length ?? 0} />
        </div>
        {m?.last_error && <p className="neg small">Last check failed: {m.last_error}</p>}
      </Card>
      <Card title="Run history">
        {!m?.runs?.length ? <Empty>No workflow has run since the app started.</Empty> : <SortTable rows={m.runs} cols={[
          { k: "ts", label: "Time", r: (r) => timeFmtS(r.ts) }, { k: "workflow", label: "Workflow" }, { k: "trigger", label: "Because" },
          { k: "action", label: "Action" }, { k: "ok", label: "", r: (r) => <Badge kind={r.ok ? "ok" : "bad"}>{r.ok ? "OK" : "FAILED"}</Badge> },
          { k: "result", label: "Result" },
        ]} />}
        <p className="small muted">The history is kept in memory for this app session; each run is also written to the app log (Operational Logs).</p>
      </Card>
    </div>
  );
}

/* ---------- Research governance ---------- */
export function ResearchGovernance() {
  const { data, reload } = usePoll<any>("/api/governance", 10000);
  const [notes, setNotes] = useState<Record<string, string>>({});
  const [msg, setMsg] = useState<string | null>(null);
  const act = async (job_id: string, status: string) => {
    try { await post("/api/governance/review", { job_id, status, note: notes[job_id] ?? "" }); setMsg(null); reload(); } catch (e) { setMsg(errText(e)); }
  };
  const facts = (r: any) => <span className="small">{(r.runs ?? []).join("; ")} · signals {r.signals_n} ({r.hit_rate == null ? "—" : `${fmt(r.hit_rate * 100, 1)}%`}) · trades {r.closed_trades ?? 0}{r.synthetic_runs ? <> · <Badge kind="warn">SYNTHETIC</Badge></> : null}</span>;
  const kind = (s: string) => (s === "ACCEPTED AS EVIDENCE" ? "ok" : s === "REJECTED" ? "bad" : s === "REVIEWED" ? "info" : "warn");
  return (
    <div className="stack">
      <Card title="Governance rules" right={<Badge kind="info">RECORD ONLY</Badge>}>
        <ul className="small">{(data?.rules ?? []).map((r: string) => <li key={r}>{r}</li>)}</ul>
      </Card>
      <Card title="Waiting for review">
        {msg && <p className="neg small">{msg}</p>}
        {!data?.pending?.length ? <Empty>No finished backtest is waiting. Run one in Backtesting.</Empty> :
          data.pending.map((r: any) => (
            <div key={r.job} className="review-row">
              <p><b>Backtest {r.job}</b> {facts(r)}</p>
              <div className="picker">
                <label style={{ flex: 1 }}>Note <input style={{ width: "100%" }} value={notes[r.job] ?? ""} onChange={(e) => setNotes({ ...notes, [r.job]: e.target.value })} /></label>
                {["REVIEWED", ...(!r.synthetic_runs && r.sample === "OK" ? ["ACCEPTED AS EVIDENCE"] : []), "REJECTED"].map((s) => <button key={s} className="chip" onClick={() => act(r.job, s)}>{s.charAt(0) + s.slice(1).toLowerCase()}</button>)}
              </div>
            </div>))}
      </Card>
      <Card title="Review register">
        {!data?.reviews?.length ? <Empty>No reviews recorded.</Empty> : <SortTable rows={data.reviews} cols={[
          { k: "ts", label: "When", r: (r) => when(r.ts) }, { k: "job", label: "Backtest" },
          { k: "status", label: "Decision", r: (r) => <Badge kind={kind(r.status)}>{r.status}</Badge> },
          { k: "facts", label: "Evidence", r: facts }, { k: "note", label: "Note" }, { k: "reviewer", label: "By" },
        ]} />}
        <p className="small muted">Saved in data/research_reviews.json with the facts of each run. Finished backtests are kept in data/research/backtests (the newest 20).</p>
      </Card>
      <AuditCard rows={data?.audit} />
    </div>
  );
}

function AuditCard({ rows }: { rows?: any[] }) {
  return (
    <Card title="Settings change audit">
      {!rows?.length ? <Empty>No settings have been changed through the app yet.</Empty> : <SortTable rows={rows} cols={[
        { k: "ts", label: "When", r: (r) => when(r.ts) }, { k: "who", label: "By" }, { k: "what", label: "Change" }, { k: "detail", label: "Detail" },
      ]} />}
      <p className="small muted">Saved in data/audit.jsonl: alert rules, stock option list, custom indicators, workflows, reviews and profile changes.</p>
    </Card>
  );
}

/* ---------- Local user management ---------- */
export function UserManagement() {
  const { data, reload } = usePoll<any>("/api/user", 30000);
  const [name, setName] = useState("");
  const [msg, setMsg] = useState<string | null>(null);
  const save = async () => { try { await post("/api/user", { name }); setMsg(null); setName(""); reload(); } catch (e) { setMsg(errText(e)); } };
  return (
    <div className="stack">
      <Card title="Local user" right={<Badge kind="info">{data?.mode ?? "SINGLE LOCAL USER"}</Badge>}>
        <div className="tiles four">
          <Tile label="Name" value={data?.profile?.name ?? "—"} />
          <Tile label="Role" value={data?.profile?.role ?? "—"} sub="Full access to paper features" />
          <Tile label="Live orders" value="LOCKED" cls="neg" sub="For every user" />
        </div>
        <div className="picker">
          <label>Change name <input value={name} onChange={(e) => setName(e.target.value)} placeholder="Shown in the audit log" /></label>
          <button className="chip" onClick={save} disabled={!name.trim()}>Save</button>
        </div>
        {msg && <p className="neg small">{msg}</p>}
        <ul className="small">{(data?.access ?? []).map((a: string) => <li key={a}>{a}</li>)}</ul>
        <p className="small muted">More users with their own logins and roles would need a sign-in system and a decision on who may change what; that is not part of this single-PC app.</p>
      </Card>
      <AuditCard rows={data?.audit} />
    </div>
  );
}
