import { useEffect, useRef, useState } from "react";

/* A request the server never answers must not leave a panel on "Loading" for ever: identical requests share
   one fetch (below), so a single hung fetch used to block every later poll of that endpoint (7 Dec 2026).
   After 20 s the fetch is abandoned, the panel shows the error, and the next poll tries again. */
const TIMEOUT_MS = 20_000;
export async function get<T = any>(path: string): Promise<T> {
  const ac = new AbortController();
  const timer = window.setTimeout(() => ac.abort(), TIMEOUT_MS);
  try {
    const r = await fetch(path, { signal: ac.signal });
    if (!r.ok) throw new Error(`${r.status} ${await r.text()}`);
    return await r.json();
  } catch (e: any) {
    if (e?.name === "AbortError") throw new Error(`no answer from the app within ${TIMEOUT_MS / 1000} s (it may be busy); retrying`);
    throw e;
  } finally {
    window.clearTimeout(timer);
  }
}

export async function post<T = any>(path: string, body: unknown): Promise<T> {
  const r = await fetch(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  if (!r.ok) throw new Error(`${r.status} ${await r.text()}`);
  return r.json();
}

/* Many panels poll the same endpoint (in the NIFTY | BANK NIFTY layout, dozens at once). Browsers open only
   about 6 connections per server, so duplicate requests queued up and the charts waited behind them
   (5 Dec). Identical requests now share one fetch, and a fresh-enough answer is reused. */
const inflight = new Map<string, Promise<any>>();
const cache = new Map<string, { t: number; d: any }>();
export function getShared<T = any>(path: string, maxAgeMs: number): Promise<T> {
  const c = cache.get(path);
  if (c && Date.now() - c.t < maxAgeMs) return Promise.resolve(c.d);
  const f = inflight.get(path);
  if (f) return f;
  const p = get<T>(path).then((d) => { cache.set(path, { t: Date.now(), d }); return d; }).finally(() => inflight.delete(path));
  inflight.set(path, p);
  return p;
}
export const cached = <T = any>(path: string): T | null => (cache.get(path)?.d as T) ?? null;

/** Poll an endpoint; the spec's event-to-render target is 2 s (Section 13.1). */
export function usePoll<T = any>(path: string, ms = 2000): { data: T | null; error: string | null; reload: () => void } {
  const [data, setData] = useState<T | null>(() => cached<T>(path));
  const [n, setN] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const alive = useRef(true);
  const has = useRef(data !== null);
  has.current = data !== null;
  useEffect(() => {
    alive.current = true;
    let t: number | undefined;
    const tick = async () => {
      try {
        const d = document.hidden && has.current ? null : await getShared<T>(path, Math.min(ms * 0.8, 2500));
        if (d === null) { if (alive.current) t = window.setTimeout(tick, ms); return; }
        if (alive.current) { setData(d); setError(null); }
      } catch (e: any) {
        if (alive.current) setError(String(e.message || e));
        // After a failure try again within 10 s, not after the panel's normal interval (10 min for the calendar):
        // otherwise one timed-out request left the panel on "Loading" for that long (7 Dec 2026).
        if (alive.current) t = window.setTimeout(tick, Math.min(ms, 10_000));
        return;
      }
      if (alive.current) t = window.setTimeout(tick, ms);
    };
    tick();
    return () => { alive.current = false; if (t) clearTimeout(t); };
  }, [path, ms, n]);
  return { data, error, reload: () => setN((x) => x + 1) };
}

export const fmt = (v: any, d = 2) =>
  v === null || v === undefined || Number.isNaN(v) ? "—" : typeof v === "number" ? v.toLocaleString("en-IN", { maximumFractionDigits: d, minimumFractionDigits: 0 }) : String(v);

export const inr = (v: any) => (v === null || v === undefined ? "—" : `₹${fmt(v, 0)}`);

export const istTime = (ms?: number | null) =>
  ms ? new Date(ms).toLocaleTimeString("en-IN", { timeZone: "Asia/Kolkata", hour12: false }) : "—";
