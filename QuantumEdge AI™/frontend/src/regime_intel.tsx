/* Regime Detection & Early Transition Intelligence (Regime spec v1.0): advisory panel, never gates a trade. */
import { fmt, istTime, usePoll } from "./api";
import { Bars } from "./charts";
import { Badge, Card, Empty, Table } from "./ui";

const STAGE: Record<string, string> = {
  "POTENTIAL TRANSITION": "warn", "TRANSITION DEVELOPING": "warn", "REGIME TRANSITION CONFIRMED": "ok",
  "FAILED TRANSITION": "muted", "TRANSITION INVALIDATED": "bad", NONE: "muted",
};
const STATE: Record<string, string> = { BULL: "ok", BEAR: "bad", RANGE: "muted" };
const COMP_LABEL: Record<string, string> = {
  depth: "Depth imbalance", delta: "Order-flow delta", spread: "Spread", vwap: "VWAP displacement",
  pcr_velocity: "PCR velocity", oi_velocity: "Futures OI velocity", oi_acceleration: "Futures OI acceleration",
  volume: "Volume ratio", premium_flow: "ATM premium flow", volatility: "Volatility (IV change)",
  futures_structure: "Futures basis change", breadth: "Market breadth", sector_breadth: "Sector breadth",
};
const sc = (v: any) => (v == null ? "—" : `${v > 0 ? "+" : ""}${fmt(v, 0)}`);
const cls = (v: any) => (v == null ? "muted" : v > 0 ? "pos" : v < 0 ? "neg" : "");

export function RegimeIntelligence() {
  const { data, error } = usePoll<any>("/api/regime_intelligence", 5000);
  if (!data) return <Empty>{error ?? "Loading…"}</Empty>;
  return (
    <div className="grid two">
      <Card title="Early transition intelligence" className="span2" right={<Badge kind="warn">ADVISORY · NOT VALIDATED</Badge>}>
        <p className="small">A second, evidence-layer view of the market regime (Regime spec v1.0). It does <b>not</b> decide trades: the existing regime engine keeps every gate until this one is validated out of sample. Scores run from −100 to +100 and are not probabilities. Inputs DhanHQ cannot supply are shown as unavailable and their weight is shared among the rest.</p>
        <p className="small muted">Unavailable or context only: {Object.entries(data.unavailable ?? {}).map(([k, v]: any) => `${COMP_LABEL[k] ?? k.replace(/_/g, " ")} (${String(v).split(":")[0].toLowerCase()})`).join(" · ")}</p>
      </Card>
      {["NIFTY", "BANKNIFTY"].map((u) => {
        const r = data.underlyings?.[u];
        if (!r) return <Card key={u} title={u}><Empty>Waiting for the first decision bar of the session.</Empty></Card>;
        const ok = r.data_quality === "SUFFICIENT";
        return (
          <Card key={u} title={<>{u} · {ok ? r.primary_regime : "Not confirmed"}</>}
            right={<><Badge kind={STATE[r.confirmed_regime] ?? "muted"}>{r.confirmed_regime}</Badge> <Badge kind={STAGE[r.transition_stage] ?? "muted"}>{r.transition_stage === "NONE" ? "NO TRANSITION" : r.transition_stage}</Badge></>}>
            <p>{r.commentary}</p>
            <div className="kv">
              <div><span>Final score</span><b className={cls(r.final_regime_score)}>{sc(r.final_regime_score)}</b> <span className="muted small">enter ±60, exit ±40</span></div>
              <div><span>Micro · Trading · Macro</span><b><span className={cls(r.micro_score)}>{sc(r.micro_score)}</span> · <span className={cls(r.trading_score)}>{sc(r.trading_score)}</span> · <span className={cls(r.macro_score)}>{sc(r.macro_score)}</span></b> <span className="muted small">weights 40/40/20</span></div>
              <div><span>Transition score</span><b className={cls(r.transition_score)}>{sc(r.transition_score)}</b> <span className="muted small">beyond ±40 = possible, ±70 = strong</span></div>
              <div><span>Candidate</span><b>{r.candidate_regime ? `${r.candidate_regime} (${r.candidate_bars} bars)` : "none"}</b> <span className="muted small">ATR ratio {fmt(r.atr_ratio, 2)} → {r.persistence_required} bars to confirm</span></div>
              <div><span>Evidence coverage · strength</span><b>{fmt(r.evidence_coverage * 100, 0)}% · {fmt(r.confidence, 2)}</b> <span className="muted small">{r.confidence_note}</span></div>
              <div><span>Existing engine</span><b>{r.existing_regime_code ? `REG${String(r.existing_regime_code).padStart(2, "0")}` : "—"}</b> {r.agrees_with_existing == null ? null : <Badge kind={r.agrees_with_existing ? "ok" : "warn"}>{r.agrees_with_existing ? "AGREES" : "DIFFERS"}</Badge>} <span className="muted small">maps to {(r.maps_to_existing ?? []).join("/") || "—"}</span></div>
            </div>
            {r.secondary_regime_tags?.length > 0 && <p>{r.secondary_regime_tags.map((t: string) => <Badge key={t} kind="info">{t}</Badge>)}</p>}
            <h4>Evidence by component (−100…+100)</h4>
            <Bars max={100} valueFmt={(v) => fmt(v, 0)} items={Object.entries(r.components ?? {}).filter(([k]) => !(k in (data.unavailable ?? {})))
              .map(([k, v]: any) => { const cs = r.component_status?.[k]; return { label: cs && cs !== "OK" ? `${COMP_LABEL[k] ?? k} · ${cs.replace(/^(NO INPUT|WARMING UP): /, (m: string) => m.startsWith("NO") ? "no input: " : "warming up: ")}` : (COMP_LABEL[k] ?? k), value: v, hint: r.provenance?.[k] ?? "" }; })} />
            {r.warm_start && <p className="small muted">Warm start: past readings loaded from the saved real session {r.warm_start.from_session ?? ""}, so scoring did not wait 20 readings per input.</p>}
            {r.transition && <p className="small"><b>Open transition:</b> towards {r.transition.dir > 0 ? "bullish" : "bearish"}, first warning {istTime(r.transition.first_warning_ms)}{r.transition.developing_ms ? `, developing ${istTime(r.transition.developing_ms)}` : ""}. Supporting: {(r.transition.supporting ?? []).join(", ").replace(/_/g, " ") || "—"}. Conflicting: {(r.transition.conflicting ?? []).join(", ").replace(/_/g, " ") || "none"}.</p>}
            {(r.events ?? []).length > 0 && <>
              <h4>Transition history</h4>
              <Table dense cols={[
                { k: "w", label: "First warning", r: (e: any) => (e.first_warning_ms ? istTime(e.first_warning_ms) : "—") },
                { k: "d", label: "Direction", r: (e: any) => (e.dir > 0 ? "Bullish" : e.dir < 0 ? "Bearish" : "To range") },
                { k: "s", label: "Outcome", r: (e: any) => <Badge kind={STAGE[e.status] ?? "muted"}>{e.status}</Badge> },
                { k: "c", label: "Ended", r: (e: any) => istTime(e.confirmed_ms ?? e.ended_ms) },
              ]} rows={[...r.events].reverse()} />
            </>}
          </Card>
        );
      })}
    </div>
  );
}
