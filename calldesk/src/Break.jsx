// Break button (26 Nov 2026). Agents: "Break" in the header; while on break the list and the Call buttons are locked
// behind a break screen, and no 12-minute warning is raised (the open customer is closed when the break starts).
// Team leads: who is on break now, in the alert bar. Data: cd_break(p_action).
// 10 Dec 2026: the same components drive the Meeting button (cd_meeting) - same rules, own 60-minute allowance.
import React, { useCallback, useEffect, useState } from "react";
import { rpc } from "./supabase.js";

const t12 = (iso) => (iso ? new Date(iso + (iso.length === 19 ? "+05:30" : "")).toLocaleTimeString("en-IN", { hour: "numeric", minute: "2-digit" }) : "");
const mins = (iso) => (iso ? Math.max(0, Math.floor((Date.now() - new Date(iso + (iso.length === 19 ? "+05:30" : "")).getTime()) / 60000)) : 0);

const KIND = {
  break: { fn: "cd_break", icon: "☕", label: "Break", noun: "break", on: "You’re on a break", end: "End break and resume calls", bar: "On break" },
  meeting: { fn: "cd_meeting", icon: "👥", label: "Meeting", noun: "meeting", on: "You’re in a meeting", end: "End meeting and resume calls", bar: "In a meeting" },
};

export function useBreak(on, kind = "break") {
  const K = KIND[kind];
  const [b, setB] = useState(null);
  const [busy, setBusy] = useState(false);
  const load = useCallback(() => rpc(K.fn, { p_action: "status" }).then(setB).catch(() => setB({ on_break: false, error: true })), [K.fn]);
  useEffect(() => { if (on) load(); }, [on, load]);
  const act = useCallback(async (p_action) => {
    setBusy(true);
    try { setB(await rpc(K.fn, { p_action })); } catch (e) { alert(e.message); }
    setBusy(false);
  }, [K.fn]);
  return { b, busy, kind, start: () => act("start"), end: () => act("end"), reload: load };
}

// other = the other pause (a break while in a meeting, or the other way round): only one at a time
export function BreakButton({ brk, other }) {
  if (!brk.b || brk.b.error) return null;
  const K = KIND[brk.kind || "break"];
  const blocked = !!other?.b?.on_break;
  return (
    <button className={"brk-btn" + (brk.kind === "meeting" ? " mtg-btn" : "")} onClick={brk.start} disabled={brk.busy || brk.b.on_break || blocked}
      title={`Start a ${K.noun}: calls are paused until you end it`}>
      {K.icon} {K.label}{brk.b.today_minutes ? <span className="brk-today">{brk.b.today_minutes} min today</span> : null}
    </button>
  );
}

export function BreakScreen({ brk, name }) {
  const K = KIND[brk.kind || "break"];
  const [, tick] = useState(0);
  useEffect(() => { const t = setInterval(() => tick((x) => x + 1), 20000); return () => clearInterval(t); }, []);
  const m = mins(brk.b.since), total = (brk.b.today_minutes || 0);
  const over = total >= 60;
  return (
    <div className="brk-screen">
      <div className="brk-card">
        <div className="brk-cup">{K.icon}</div>
        <h2>{K.on}{name ? `, ${name.split(/[\s.]+/)[0]}` : ""}</h2>
        <p className="brk-since">Since {t12(brk.b.since)} · <b>{m} min</b></p>
        <p className={"brk-total" + (over ? " over" : "")}>{K.label} time today: <b>{total} min</b> of 60 min allowed</p>
        <p className="muted small">Calls are paused and no warnings are sent while you’re in a {K.noun}.</p>
        <button className="primary brk-end" onClick={brk.end} disabled={brk.busy}>{brk.busy ? "Ending…" : K.end}</button>
      </div>
    </div>
  );
}

// team leads: who is on break right now
export function BreakBar({ kind = "break" }) {
  const K = KIND[kind];
  const [d, setD] = useState(null);
  const load = useCallback(() => rpc(K.fn, { p_action: "list" }).then(setD).catch(() => {}), [K.fn]);
  useEffect(() => { load(); const t = setInterval(load, 60000); return () => clearInterval(t); }, [load]);
  if (!d?.now?.length) return null;
  return (
    <div className="alertbar brk-bar">
      {K.icon} <strong>{K.bar}:</strong> {d.now.map((x) => {
        const today = d.today?.[String(x.agent_id)]?.minutes || 0;
        return <span key={x.agent_id} className={"brk-chip" + (today >= 60 ? " over" : "")}>{x.agent} · {x.minutes} min (since {t12(x.since)}) · {today} min today</span>;
      })}
    </div>
  );
}
