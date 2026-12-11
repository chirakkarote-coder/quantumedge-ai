/* ORACLE validation: frozen Market-Open ORACLE, rolling 1M/5M/15M forecasts against actuals (display only). */
import { useEffect, useState } from "react";
import { fmt, get, istTime, post, usePoll } from "./api";
import { LineChart } from "./charts";
import { Badge, Card, Empty, Table } from "./ui";

const DIR: Record<string, string> = { UP: "ok", DOWN: "bad", SIDEWAYS: "muted", BULLISH: "ok", BEARISH: "bad", NEUTRAL: "muted" };
const ST: Record<string, string> = { VALIDATED: "ok", PENDING: "info", ACTUAL_UNAVAILABLE: "warn", SESSION_ENDED: "muted", FROZEN: "info", UNAVAILABLE: "warn" };
const pct = (v: any, d = 0) => (v == null ? "—" : `${fmt(v * 100, d)}%`);
const P = ({ p }: { p: any }) => p ? <span className="small">↑{pct(p.UP)} · ↔{pct(p.SIDEWAYS)} · ↓{pct(p.DOWN)}</span> : <>—</>;

function MetricsTable({ rows }: { rows: { name: string; m: any }[] }) {
  return <Table dense cols={[
    { k: "name", label: "Forecast" },
    { k: "n", label: "Made / checked / pending", num: true, r: (r) => `${r.m.count ?? 0} / ${r.m.validated ?? 0} / ${r.m.pending ?? 0}` },
    { k: "acc", label: "Direction right", num: true, r: (r) => r.m.validated ? <>{pct(r.m.directional_accuracy)} <span className="muted small">vs {pct(r.m.baseline_accuracy)} base</span></> : "—" },
    { k: "mae", label: "MAE / RMSE (pts)", num: true, r: (r) => r.m.validated ? `${fmt(r.m.mae, 1)} / ${fmt(r.m.rmse, 1)}` : "—" },
    { k: "nmae", label: "MAE vs no-change", num: true, r: (r) => r.m.normalised_mae == null ? "—" : fmt(r.m.normalised_mae, 2) },
    { k: "brier", label: "Brier / log loss", num: true, r: (r) => r.m.validated ? `${fmt(r.m.brier, 3)} / ${fmt(r.m.log_loss, 3)}` : "—" },
    { k: "ce", label: "Calibration error", num: true, r: (r) => r.m.validated ? fmt(r.m.calibration_error, 3) : "—" },
    { k: "rc", label: "Range caught", num: true, r: (r) => pct(r.m.range_coverage) },
    { k: "conf", label: "Avg confidence", num: true, r: (r) => r.m.validated ? fmt(r.m.avg_confidence, 0) : "—" },
  ]} rows={rows} />;
}

export function OracleValidation({ focus }: { focus: string }) {
  const [u, setU] = useState(focus === "BANKNIFTY" ? "BANKNIFTY" : "NIFTY");
  const [eng, setEng] = useState("5M");
  const [openH, setOpenH] = useState("5");
  const { data: v } = usePoll<any>(`/api/oracle_validation/${u}?limit=120`, 5000);
  const picker = (
    <div className="seg" role="group" aria-label="Index">{["NIFTY", "BANKNIFTY"].map((x) => <button key={x} className={x === u ? "on" : ""} aria-pressed={x === u} onClick={() => setU(x)}>{x}</button>)}</div>
  );
  const tag = <span><Badge kind="info">EMPIRICAL BASELINE (not AI)</Badge> <Badge kind="warn">UNVALIDATED</Badge></span>;
  if (!v) return <Card title="ORACLE validation" right={tag}><Empty>Loading…</Empty></Card>;
  const o = v.open;
  const E = v.engines ?? {};
  const openRows = v.open_paths?.[openH] ?? [];
  const engRows = E[eng]?.history ?? [];
  const surv = v.survival ?? [];
  const scen = o?.scenarios ?? [];
  const now = surv.length ? surv[surv.length - 1].probs : null;

  return (
    <div className="grid two">
      <Card title={`ORACLE validation · ${u}`} className="span2" right={<span>{picker} {tag}</span>}>
        <p className="small">Model <b>{v.model_version}</b> built from {v.model}. Every forecast is stored before its outcome is known; the actual is attached only after the target minute closes. Missing actuals stay missing. {v.catching_up && <Badge kind="warn">replaying the morning</Badge>}</p>
        {!v.model_ok && <p className="small"><Badge kind="warn">UNAVAILABLE</Badge> Not enough 1-minute history yet. The rolling history file in Data Library fills it (30 days by default).</p>}
        {(v.errors ?? []).length > 0 && <p className="small neg">Errors: {v.errors.join("; ")}</p>}
      </Card>

      <Card title="Market-Open ORACLE (frozen at 09:15)" className="span2"
        right={o ? <span><Badge kind={ST[o.status] ?? "muted"}>{o.status}</Badge> {o.origin === "REBUILT" ? <Badge kind="warn">REBUILT AFTER LATE START</Badge> : o.origin === "LIVE" ? <Badge kind="ok">ISSUED LIVE</Badge> : null}</span> : null}>
        {!o ? <Empty>Waiting for the first index price at or after 09:15.</Empty> : o.status !== "FROZEN" ? <Empty>{o.reason}</Empty> : <>
          <div className="kv">
            <div><span>Opening price</span><b>{fmt(o.opening_price, 2)}</b> <span className="muted small">gap {fmt(o.gap_pct, 2)}% ({o.gap_bucket ?? "—"}, {o.bucket_days} similar days)</span></div>
            <div><span>Direction for the day</span><b><Badge kind={DIR[o.direction]}>{o.direction}</Badge></b> <P p={{ UP: o.p_up, SIDEWAYS: o.p_sideways, DOWN: o.p_down }} /></div>
            <div><span>Expected close · high · low</span><b>{fmt(o.expected_close, 1)} · {fmt(o.expected_high, 1)} · {fmt(o.expected_low, 1)}</b></div>
            <div><span>Next 1 · 5 · 15 min</span><b>{fmt(o.oracle_1m_open, 1)} · {fmt(o.oracle_5m_open, 1)} · {fmt(o.oracle_15m_open, 1)}</b></div>
            <div><span>Confidence (not a probability)</span><b>{o.confidence}</b> <span className="muted small">regime at open {o.regime ? `REG${String(o.regime).padStart(2, "0")}` : "not yet classified"}</span></div>
          </div>
          <h4>Most probable paths (scenarios)</h4>
          <Table dense cols={[
            { k: "scenario", label: "Scenario", r: (s) => <b>{s.scenario}</b> },
            { k: "probability", label: "At 09:15 (frozen)", num: true, r: (s) => pct(s.probability) },
            { k: "now", label: "Now, given the path so far", num: true, r: (s) => now ? pct(now[s.scenario]) : "—" },
            { k: "t", label: "Expected close", num: true, r: (s) => fmt(s.expected_target_close, 1) },
            { k: "r", label: "Expected range", num: true, r: (s) => `${fmt(s.expected_range[0], 0)}–${fmt(s.expected_range[1], 0)}` },
            { k: "trigger", label: "Confirms if", r: (s) => <span className="small">{s.trigger}</span> },
            { k: "inv", label: "Invalid if", r: (s) => <span className="small">{s.invalidation}</span> },
            { k: "n", label: "History days like it", num: true, r: (s) => s.history_days },
          ]} rows={scen} />
          <p className="small muted">Scenario probabilities at 09:15 never change. "Now" is a separate conditional estimate from the latest 15-minute observation ({surv.length ? `last at ${istTime(surv[surv.length - 1].ms)}, KL from the opening view ${fmt(surv[surv.length - 1].kl_from_open, 2)}` : "none yet"}).</p>
          <div className="chart-bar">
            <div className="seg" role="group" aria-label="Opening path">{["1", "5", "15"].map((h) => <button key={h} className={h === openH ? "on" : ""} aria-pressed={h === openH} onClick={() => setOpenH(h)}>{h}m path</button>)}</div>
          </div>
          <LineChart height={240} xFmt={(x) => istTime(x)} yFmt={(y) => fmt(y, 0)} aria={`${u} opening forecast path against the actual index`}
            series={[
              { name: "Actual", color: "var(--c1)", points: (v.actual_path ?? []).map((p: any) => ({ x: p.t, y: p.c })) },
              { name: `Opening ${openH}m path`, color: "var(--c4)", dash: true, points: openRows.map((r: any) => ({ x: r.target_ms, y: r.predicted_price })) },
              { name: "P90", color: "var(--c4)", width: 0.5, bandTo: "P10", points: openRows.map((r: any) => ({ x: r.target_ms, y: r.predicted_high })) },
              { name: "P10", color: "var(--c4)", width: 0.5, points: openRows.map((r: any) => ({ x: r.target_ms, y: r.predicted_low })) },
            ]} />
        </>}
      </Card>

      <Card title="Rolling ORACLE engines" className="span2">
        <div className="grid four">
          {["1M", "3M", "5M", "15M"].map((e) => {
            const L = E[e]?.latest;
            const m = E[e]?.metrics ?? {};
            return <div key={e} className={`card-sub ${e === eng ? "sc-picked" : ""}`} onClick={() => setEng(e)} style={{ cursor: "pointer" }}>
              <h4>ORACLE-{e} <span className="muted small">{E[e]?.status}</span></h4>
              {!L ? <Empty>No forecast yet.</Empty> : <div className="kv small">
                <div><span>Made · target</span><b>{istTime(L.created_ms)} → {istTime(L.target_ms)}</b> {L.origin === "REBUILT" && <Badge kind="warn">REBUILT</Badge>}</div>
                <div><span>Predicted</span><b>{fmt(L.predicted_price, 1)}</b> <Badge kind={DIR[L.predicted_direction]}>{L.predicted_direction}</Badge></div>
                <div><span>Probabilities</span><b><P p={L.p} /></b></div>
                <div><span>Range · confidence</span><b>{fmt(L.predicted_low, 0)}–{fmt(L.predicted_high, 0)} · {L.confidence}</b></div>
                <div><span>Status</span><b><Badge kind={ST[L.status] ?? "muted"}>{L.status}</Badge></b></div>
                <div><span>Today so far</span><b>{m.validated ? `${pct(m.directional_accuracy)} right (base ${pct(m.baseline_accuracy)}), MAE ${fmt(m.mae, 1)}` : "nothing checked yet"}</b></div>
              </div>}
            </div>;
          })}
        </div>
      </Card>

      <Card title="Multi-horizon summary (each horizon scored on its own)" className="span2">
        <MetricsTable rows={[
          ...["1M", "3M", "5M", "15M"].map((e) => ({ name: `Rolling ${e}`, m: E[e]?.metrics ?? {} })),
          ...["1", "5", "15"].filter((h) => v.opening_metrics?.[h]).map((h) => ({ name: `Opening ${h}m path`, m: v.opening_metrics[h] })),
        ]} />
        <p className="small muted">"Base" = always predicting the direction that was most common in the history. A model only adds something when it beats the base and has a lower Brier score. One day is not evidence: grades stay INSUFFICIENT EVIDENCE until many sessions are scored.</p>
      </Card>

      <Card title={`Pending forecasts · ${(v.pending ?? []).length}`}>
        {!(v.pending ?? []).length ? <Empty>None waiting.</Empty> :
          <Table dense cols={[
            { k: "engine", label: "Horizon" }, { k: "c", label: "Made", r: (r) => istTime(r.created_ms) },
            { k: "t", label: "Target", r: (r) => istTime(r.target_ms) },
            { k: "p", label: "Predicted", num: true, r: (r) => fmt(r.predicted_price, 1) },
            { k: "d", label: "Direction", r: (r) => <Badge kind={DIR[r.predicted_direction]}>{r.predicted_direction}</Badge> },
          ]} rows={v.pending} />}
      </Card>

      <Card title="Forecast decay of the opening view">
        {!(v.decay?.windows ?? []).length ? <Empty>{v.decay?.note}</Empty> : <>
          <Table dense cols={[
            { k: "window", label: "Window" }, { k: "n", label: "Targets", num: true },
            { k: "a", label: "Direction right", num: true, r: (r) => <>{pct(r.accuracy)} <span className="muted small">base {pct(r.baseline)}</span></> },
            { k: "mae", label: "MAE (pts)", num: true, r: (r) => fmt(r.mae, 1) },
          ]} rows={v.decay.windows} />
          <p className="small">Half-life: {v.decay.half_life ? <b>{istTime(v.decay.half_life.reached_ms)} ({v.decay.half_life.minutes} min after the open)</b> : <span className="muted">{v.decay.note}</span>}</p>
        </>}
      </Card>

      <Card title={`ORACLE-${eng} forecast vs actual`} className="span2"
        right={<div className="seg" role="group" aria-label="Engine">{["1M", "3M", "5M", "15M"].map((e) => <button key={e} className={e === eng ? "on" : ""} aria-pressed={e === eng} onClick={() => setEng(e)}>{e}</button>)}</div>}>
        <LineChart height={220} xFmt={(x) => istTime(x)} yFmt={(y) => fmt(y, 0)} aria={`${u} ORACLE-${eng} predicted against actual`}
          series={[
            { name: "Actual", color: "var(--c1)", points: (v.actual_path ?? []).map((p: any) => ({ x: p.t, y: p.c })) },
            { name: `Predicted ${eng}`, color: "var(--c3)", dash: true, points: [...engRows].reverse().map((r: any) => ({ x: r.target_ms, y: r.predicted_price })) },
          ]} />
        <div className="scroll-y" style={{ maxHeight: 360 }}>
          <Table dense cols={[
            { k: "c", label: "Made", r: (r) => <>{istTime(r.created_ms)}{r.origin === "REBUILT" && <span className="muted small"> R</span>}</> },
            { k: "t", label: "Target", r: (r) => istTime(r.target_ms) },
            { k: "p", label: "Predicted", num: true, r: (r) => fmt(r.predicted_price, 1) },
            { k: "a", label: "Actual", num: true, r: (r) => r.actual == null ? "—" : fmt(r.actual, 1) },
            { k: "e", label: "Error", num: true, r: (r) => r.error == null ? "—" : <span className={Math.abs(r.error) < 1e-9 ? "" : r.error > 0 ? "pos" : "neg"}>{fmt(r.error, 1)}</span> },
            { k: "d", label: "Predicted / actual", r: (r) => <><Badge kind={DIR[r.predicted_direction]}>{r.predicted_direction}</Badge> {r.actual_direction ? <Badge kind={DIR[r.actual_direction]}>{r.actual_direction}</Badge> : null}</> },
            { k: "pp", label: "Probabilities", r: (r) => <P p={r.p} /> },
            { k: "rg", label: "Regime", r: (r) => r.regime ? `REG${String(r.regime).padStart(2, "0")}` : "—" },
            { k: "s", label: "Status", r: (r) => <Badge kind={ST[r.status] ?? "muted"}>{r.status}</Badge> },
          ]} rows={engRows} />
        </div>
        <p className="small muted">R = rebuilt while the app replayed the morning (made from data available at that minute, not issued live).</p>
      </Card>

      <Card title="Forecast drift: opening view vs rolling 15M" className="span2">
        {!(v.drift ?? []).length ? <Empty>No 15-minute forecast to compare yet.</Empty> :
          <Table dense cols={[
            { k: "t", label: "Target", r: (r) => istTime(r.target_ms) },
            { k: "o", label: "Opening said", r: (r) => <Badge kind={DIR[r.opening]}>{r.opening}</Badge> },
            { k: "c", label: "Now says", r: (r) => <Badge kind={DIR[r.current]}>{r.current}</Badge> },
            { k: "score", label: "Drift 0–100", num: true },
            { k: "class", label: "Reading" },
            { k: "g", label: "Price gap (pts)", num: true, r: (r) => fmt(r.price_gap, 1) },
          ]} rows={[...v.drift].reverse()} />}
        <p className="small muted">Drift = 100 × (half the change in direction probabilities + half the price gap measured against the opening range, capped). A direction change alone is not called a regime change.</p>
      </Card>

      {v.scorecard && <Card title="End-of-day ORACLE scorecard" className="span2" right={<Badge kind="warn">{v.scorecard.grade}</Badge>}>
        <p className="small">{v.scorecard.grade_note}</p>
        <ul className="small">{(v.scorecard.limitations ?? []).map((l: string, i: number) => <li key={i}>{l}</li>)}</ul>
        <p className="small">15M direction changes {v.scorecard.direction_changes_15m} · regime changes {v.scorecard.regime_changes} · average drift {fmt(v.scorecard.drift?.avg, 0)}</p>
      </Card>}

      {v.errors && <Card title="Why forecasts missed today (error intelligence)" className="span2">
        <Table dense cols={[
          { k: "e", label: "Engine" }, { k: "validated", label: "Checked", num: true },
          { k: "v", label: "Root cause", r: (x: any) => Object.entries(x.verdicts ?? {}).map(([k, n]: any) => `${k} ${n}`).join(" · ") || "—" },
          { k: "c", label: "Error classes", r: (x: any) => Object.entries(x.classes ?? {}).filter(([, n]: any) => n).map(([k, n]: any) => `${k} ${n}`).join(" · ") || "—" },
        ]} rows={["1M", "3M", "5M", "15M"].map((e) => ({ e, ...(v.errors[e] ?? {}) }))} />
        <p className="small muted">Rule-based, per spec 22.4–22.5: a miss with a reasonable probability on the actual outcome is "unlikely outcome", not a bad indicator. Not computed yet: {Object.keys(v.errors["1M"]?.not_computed ?? {}).join(", ")}.</p>
      </Card>}

      <OracleWalkForward u={u} />
      <OracleHorizons u={u} />
      <OracleRegistry />
    </div>
  );
}

/* Walk-forward over the index 1-minute history (ORACLE-TECH-001 v2.0 Part XII). Research only. */
const GRADE: Record<string, string> = { "INSUFFICIENT EVIDENCE": "warn", "NO DEMONSTRATED SKILL": "bad", "EVIDENCE OF SKILL (paper research)": "ok" };
function wfComment(r: any): string {
  if (!r) return "";
  const o = r.overall_test ?? {};
  const parts = ["1M", "5M", "15M"].map((e) => {
    const m = o[e];
    if (!m?.validated) return `${e}: no validated forecasts`;
    const vsBase = m.log_loss != null && m.log_loss_climatology != null ? (m.log_loss < m.log_loss_climatology ? "beats" : "does not beat") : "cannot be compared with";
    return `${e} ${vsBase} the base-rate baseline (log loss ${fmt(m.log_loss, 3)} vs ${fmt(m.log_loss_climatology, 3)}), direction right ${pct(m.directional_accuracy)} vs ${pct(m.baseline_accuracy)} for always-the-commonest`;
  });
  return `Out of sample over ${r.folds?.length ?? 0} test window(s), ${r.first_day} to ${r.last_day}: ${parts.join("; ")}. ${r.grade_reason}`;
}

const MODEL_ROWS = ["CLIM", "EMP", "VOL", "TREND", "ENSEMBLE", "ENSEMBLE_CAL", "META"];
function modelsComment(m: any): string {
  const out: string[] = [];
  for (const h of ["1M", "5M", "15M"]) {
    const rows = m.by_horizon?.[h] ?? {};
    const best = MODEL_ROWS.filter((k) => rows[k]?.n).sort((a, b) => rows[a].log_loss - rows[b].log_loss)[0];
    const beat = MODEL_ROWS.filter((k) => rows[k]?.beats_baseline);
    if (best) out.push(`${h}: lowest log loss ${best}${beat.length ? `; beats the base rate: ${beat.join(", ")}` : "; nothing beats the base rate with confidence"}`);
  }
  return out.join(". ") + ".";
}

export function OracleWalkForward({ u }: { u: string }) {
  const { data: list } = usePoll<any>("/api/oracle_research/walk_forward", 4000);
  const [sel, setSel] = useState<string | null>(null);
  const [res, setRes] = useState<any>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const runs = (list?.runs ?? []).filter((r: any) => !r.underlying || r.underlying === u || r.id.endsWith(u));
  const pick = sel ?? runs.find((r: any) => r.state === "FINISHED")?.id ?? null;
  const running = runs.find((r: any) => r.state === "RUNNING");
  useEffect(() => { if (pick) get(`/api/oracle_research/walk_forward/${pick}`).then(setRes).catch(() => setRes(null)); else setRes(null); }, [pick]);
  const start = async () => { try { await post("/api/oracle_research/walk_forward", { underlying: u }); setMsg(null); } catch (e: any) { setMsg(String(e.message || e)); } };
  const r = res;
  return (
    <Card title={`Walk-forward test · ${u} (out of sample)`} className="span2" right={r ? <Badge kind={GRADE[r.grade] ?? "warn"}>{r.grade}</Badge> : <Badge kind="info">RESEARCH ONLY</Badge>}>
      <p className="small">Replays every history day minute by minute with only the data available at that minute. Each fold picks the training-window length on validation days, then scores it once on later, untouched test days. A leakage guard stops the run if any forecast sees the future. It runs in a separate process, so the app stays responsive.</p>
      <div className="picker">
        <button className="chip" disabled={!!running} onClick={start}>{running ? `Running… ${running.progress?.done ?? 0}/${running.progress?.total ?? "?"}` : "Run walk-forward"}</button>
        {runs.filter((x: any) => x.state !== "RUNNING").slice(0, 6).map((x: any) => <button key={x.id} className={x.id === pick ? "on" : ""} onClick={() => setSel(x.id)}>{x.id.slice(0, 13).replace("_", " ")} · {x.state === "FINISHED" ? `${x.days} days, ${x.folds} windows` : x.state}</button>)}
      </div>
      {msg && <p className="small neg">{msg}</p>}
      {!r ? <Empty>No finished run yet.</Empty> : <>
        <p className="small">{wfComment(r)}</p>
        <Table dense cols={[
          { k: "e", label: "Horizon" }, { k: "validated", label: "Checked", num: true },
          { k: "acc", label: "Direction right vs base", num: true, r: (x) => `${pct(x.directional_accuracy)} vs ${pct(x.baseline_accuracy)}` },
          { k: "ll", label: "Log loss: model / base rate / uniform", num: true, r: (x) => `${fmt(x.log_loss, 3)} / ${fmt(x.log_loss_climatology, 3)} / ${fmt(x.log_loss_uniform, 3)}` },
          { k: "ci", label: "Model − uniform, 95% CI", num: true, r: (x) => x.log_loss_vs_uniform_ci95 ? `${fmt(x.log_loss_vs_uniform_ci95[0], 3)} to ${fmt(x.log_loss_vs_uniform_ci95[1], 3)}` : "—" },
          { k: "ce", label: "Calibration error", num: true, r: (x) => fmt(x.calibration_error, 3) },
          { k: "nmae", label: "MAE vs no-change", num: true, r: (x) => fmt(x.normalised_mae, 2) },
          { k: "cov", label: "Range coverage", num: true, r: (x) => pct(x.range_coverage) },
        ]} rows={["1M", "5M", "15M"].map((e) => ({ e, ...(r.overall_test?.[e] ?? {}) }))} />
        {r.market_open && <p className="small">Market-Open ORACLE (day direction at 09:15): right on {pct(r.market_open.directional_accuracy)} of {r.market_open.validated} test days; log loss {fmt(r.market_open.log_loss, 3)} vs {fmt(r.market_open.log_loss_uniform, 3)} uniform.</p>}
        <Table dense cols={[
          { k: "fold", label: "Window", num: true }, { k: "v", label: "Validation days", r: (x) => `${x.validation[0]} – ${x.validation[1]}` },
          { k: "t", label: "Test days", r: (x) => `${x.test[0]} – ${x.test[1]}` }, { k: "chosen_train_days", label: "Training days chosen", num: true },
          { k: "a", label: "5M right vs base", num: true, r: (x) => `${pct(x.test_metrics?.["5M"]?.directional_accuracy)} vs ${pct(x.test_metrics?.["5M"]?.baseline_accuracy)}` },
          { k: "l", label: "5M log loss", num: true, r: (x) => fmt(x.test_metrics?.["5M"]?.log_loss, 3) },
        ]} rows={r.folds ?? []} />
        {r.models && <>
          <h4>Independent models, ensemble and Meta-ORACLE (test days) <Badge kind={GRADE[r.models.grade] ?? (r.models.grade?.startsWith("CHALLENGER") ? "ok" : "warn")}>{r.models.grade}</Badge></h4>
          <p className="small">{modelsComment(r.models)}</p>
          <Table dense cols={[
            { k: "name", label: "Model" },
            ...["1M", "5M", "15M"].map((h) => ({ k: h, label: `${h} log loss (vs base-rate CI)`, num: true, r: (x: any) => {
              const m = r.models.by_horizon?.[h]?.[x.name];
              if (!m?.n) return "—";
              return <>{fmt(m.log_loss, 4)}{m.ll_minus_clim_ci95 ? <span className={`small ${m.beats_baseline ? "pos" : "muted"}`}> ({fmt(m.ll_minus_clim_ci95[0], 4)} to {fmt(m.ll_minus_clim_ci95[1], 4)})</span> : null}</>;
            } })),
            { k: "acc", label: "5M accuracy", num: true, r: (x: any) => pct(r.models.by_horizon?.["5M"]?.[x.name]?.accuracy) },
            { k: "ce", label: "5M calibration error", num: true, r: (x: any) => fmt(r.models.by_horizon?.["5M"]?.[x.name]?.calibration_error, 3) },
          ]} rows={MODEL_ROWS.map((name) => ({ name }))} />
          <p className="small muted">CLIM = base rate (the baseline). EMP = live emp-cond buckets. VOL = realised-volatility oracle. TREND = distance from the open in volatility units × time of day. ENSEMBLE = pool weighted on validation days; _CAL adds a fitted temperature; META switches weights by volatility state. A model beats the baseline only when its whole 95% interval is below zero.</p>
        </>}
        {r.errors && <>
          <h4>Why forecasts missed (test days)</h4>
          <Table dense cols={[
            { k: "e", label: "Horizon" },
            { k: "v", label: "Root cause (most common first)", r: (x: any) => Object.entries(x.verdicts ?? {}).slice(0, 4).map(([k, n]: any) => `${k} ${pct(n / Math.max(x.validated, 1))}`).join(" · ") },
            { k: "c", label: "Error classes", r: (x: any) => Object.entries(x.classes ?? {}).filter(([, n]: any) => n).map(([k, n]: any) => `${k} ${pct(n / Math.max(x.validated, 1))}`).join(" · ") },
          ]} rows={["1M", "5M", "15M"].map((e) => ({ e, ...(r.errors[e] ?? {}) }))} />
        </>}
        <p className="small muted">Run {r.manifest?.replay_id} · data checksum {String(r.manifest?.dataset?.checksum_sha256 ?? "").slice(0, 12)} · output checksum {String(r.manifest?.output_checksum_sha256 ?? "").slice(0, 12)} · model {r.manifest?.model_version}. {(r.manifest?.limitations ?? []).join(" ")}</p>
      </>}
    </Card>
  );
}

/* Champion / challenger register and promotion gate (spec Parts XX, XXVI). Nothing is promoted automatically. */
export function OracleRegistry() {
  const { data: g } = usePoll<any>("/api/oracle_research/registry", 15000);
  const [msg, setMsg] = useState<string | null>(null);
  if (!g) return null;
  const rows = [...(g.challengers ?? [])].reverse().slice(0, 30);
  const ask = async (c: any) => { try { await post("/api/oracle_research/registry/request", { run_id: c.run_id, model: c.model }); setMsg(`Requested review of ${c.model}.`); } catch (e: any) { setMsg(String(e.message || e)); } };
  return (
    <Card title="ORACLE models: champion and challengers" className="span2" right={<Badge kind="info">NO AUTOMATIC PROMOTION</Badge>}>
      <p className="small">Champion: <b>{g.champion?.model}</b> ({g.champion?.status}). Challengers come from walk-forward runs; a fresh run starts by itself after Friday's close. Gate: {g.gate?.needs}. Passing the gate only lets you request a review; approval leads to paper forward validation, never a direct switch.</p>
      {msg && <p className="small">{msg}</p>}
      {!rows.length ? <Empty>No challengers yet: run a walk-forward.</Empty> :
        <Table dense cols={[
          { k: "model", label: "Challenger" }, { k: "underlying", label: "Index" }, { k: "run_id", label: "Run" },
          { k: "test_windows", label: "Test windows", num: true },
          { k: "ev", label: "Beats base rate", r: (c: any) => Object.entries(c.evidence ?? {}).filter(([, v]: any) => v.beats_baseline).map(([h]) => h).join(", ") || "none" },
          { k: "gate", label: "Gate", r: (c: any) => <Badge kind={c.gate === "PASSED" ? "ok" : "warn"}>{c.gate}</Badge> },
          { k: "a", label: "", r: (c: any) => c.gate === "PASSED" ? <button className="link" onClick={() => ask(c)}>Request review</button> : null },
        ]} rows={rows} />}
      {(g.requests ?? []).length > 0 && <p className="small">Requests: {g.requests.map((r: any) => `${r.model} (${r.underlying}) ${r.status}`).join(" · ")}</p>}
    </Card>
  );
}

/* ---------- multi-horizon heads (1M-60M architecture, 5 Dec): one scorecard per horizon ---------- */
const HZ_MODELS = ["CLIM", "LOGIT", "LGBM", "XGB"];
export function OracleHorizons({ u }: { u: string }) {
  const { data } = usePoll<any>("/api/oracle_research/horizons", 5000);
  const [msg, setMsg] = useState<string | null>(null);
  const [hs, setHs] = useState<number[]>([5, 15]);
  const runs: any[] = (data?.runs ?? []).filter((r: any) => r.id.endsWith("_" + u));
  const running = runs.find((r) => r.state === "RUNNING");
  const done = runs.find((r) => r.state === "FINISHED");
  const res = done?.result;
  const start = async () => { try { await post("/api/oracle_research/horizons", { underlying: u, horizons: hs }); setMsg(null); } catch (e: any) { setMsg(String(e.message || e)); } };
  const all = [1, 3, 5, 10, 15, 30, 60];
  return (
    <Card title={`Multi-horizon heads 1M–60M · ${u}`} className="span2" right={<Badge kind="info">RESEARCH ONLY</Badge>}>
      <div className="osf-ctl">
        {all.map((h) => <button key={h} className={`chip ${hs.includes(h) ? "on" : ""}`} onClick={() => setHs(hs.includes(h) ? hs.filter((x) => x !== h) : [...hs, h].sort((a, b) => a - b))}>{h}M</button>)}
        <span className="spacer" />
        <button className="sm" disabled={!!running || !hs.length} onClick={start}>{running ? `Running… ${running.progress?.note ?? ""}` : "Run walk-forward"}</button>
      </div>
      {msg && <p className="small bad">{msg}</p>}
      {!res ? <Empty>No finished run for {u} yet. It uses the 1-minute index history in Data Library; build order is {(data?.build_order ?? []).join(", ")}.</Empty> : res.status === "FAILED" ? <Empty>Run failed: {res.error}</Empty> : <>
        <p className="small muted">{res.days} days ({res.first_day} to {res.last_day}) · {res.folds} test windows of {res.config.test_days} days · train {res.config.train_days} days · embargo {res.config.embargo} · {res.config.holdout_days} final days held out untouched · {res.seconds}s</p>
        <div style={{ overflowX: "auto" }}><table className="tbl">
          <thead><tr><th>Head</th><th>Model</th><th>Forecasts</th><th>Accuracy</th><th>Balanced</th><th>Direction (UP vs DOWN)</th><th>Log loss</th><th>Brier</th><th>Calib. error</th><th>MAE pts</th><th>Beats base rate?</th><th>Research range</th><th>Grade</th></tr></thead>
          <tbody>{Object.entries(res.by_horizon).map(([h, v]: any) => HZ_MODELS.map((m, i) => {
            const s = v[m];
            if (!s) return m === "LGBM" || m === "XGB" ? <tr key={h + m}><td>{i ? "" : h}</td><td>{m}</td><td colSpan={11} className="small muted">{v.model_status?.[m] ?? "not run"}</td></tr> : null;
            return <tr key={h + m}><td>{i ? "" : h}</td><td>{m}</td><td>{s.n}</td><td>{pct(s.accuracy, 1)}</td><td>{pct(s.balanced_accuracy, 1)}</td><td>{pct(s.directional_accuracy, 1)}</td>
              <td>{fmt(s.log_loss, 4)}</td><td>{fmt(s.brier, 4)}</td><td>{fmt(s.calibration_error, 3)}</td><td>{fmt(s.mae_pts, 1)}</td>
              <td>{m === "CLIM" ? "benchmark" : s.beats_baseline ? <Badge kind="ok">YES</Badge> : <Badge kind="muted">NO</Badge>}</td>
              <td className="small">{i ? "" : `${v.research_range_pct.low}–${v.research_range_pct.stretch}%`}</td><td className="small">{i ? "" : v.grade}</td></tr>;
          }))}</tbody>
        </table></div>
        <p className="small muted">Classes UP / RANGE / DOWN use a volatility-adjusted threshold (k × trailing volatility, k fitted so about 40% of training moves are RANGE). Accuracy counts all three classes; "Direction" scores UP vs DOWN on moves that were not RANGE. CLIM is the base rate every model must beat; "Beats base rate" needs the 95% interval of the daily log-loss difference below zero. Research ranges are the architecture's aspirations, not targets. Inputs: index 1-minute bars only (no option flow, breadth or depth yet). LightGBM: {data?.lightgbm}. Display only; nothing here feeds strategies.</p>
      </>}
    </Card>
  );
}
