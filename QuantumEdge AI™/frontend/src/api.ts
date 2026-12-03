import { useEffect, useRef, useState } from "react";

export async function get<T = any>(path: string): Promise<T> {
  const r = await fetch(path);
  if (!r.ok) throw new Error(`${r.status} ${await r.text()}`);
  return r.json();
}

export async function post<T = any>(path: string, body: unknown): Promise<T> {
  const r = await fetch(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  if (!r.ok) throw new Error(`${r.status} ${await r.text()}`);
  return r.json();
}

/** Poll an endpoint; the spec's event-to-render target is 2 s (Section 13.1). */
export function usePoll<T = any>(path: string, ms = 2000): { data: T | null; error: string | null; reload: () => void } {
  const [data, setData] = useState<T | null>(null);
  const [n, setN] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const alive = useRef(true);
  useEffect(() => {
    alive.current = true;
    let t: number | undefined;
    const tick = async () => {
      try {
        const d = await get<T>(path);
        if (alive.current) { setData(d); setError(null); }
      } catch (e: any) {
        if (alive.current) setError(String(e.message || e));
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
