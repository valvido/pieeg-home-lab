import { useEffect, useRef, useState, useSyncExternalStore, type FormEvent } from "react";
import { AlertTriangle, HeartPulse, Info, X } from "lucide-react";
import type { PacemakerProfile, Pacing } from "../monitor/types";

/**
 * The pacemaker profile on every ECG tab: the Pacemaker button in the header, the one-time
 * question when the ECG looks paced, the form, and the notes (the profile disagrees with
 * the ECG, lead off detection switched on). Data: GET/PUT/DELETE /pacemaker and GET /status
 * of the hub (apps/hub/src/hub/main.py); the interpretation lives in packages/ecg/src/ecg/pacing.py.
 */

type LeadOff = { known: boolean; on: boolean | null; warning: string | null };
type State = { profile: PacemakerProfile | null; pacing: Pacing | null; leadOff: LeadOff | null; reachable: boolean };

const ASKED_KEY = "pacemaker-asked-later";   // "Ask later": not again in this browser session
// The page is served by the hub or Vite, not next to the docs: link to them on GitHub
const SAFETY_DOC = "https://github.com/valvido/pieeg-home-lab/blob/main/docs/safety.md#pacemakers-and-icds";

// ---- one store for every component on the page, polled while anything listens ----

let state: State = { profile: null, pacing: null, leadOff: null, reachable: false };
const listeners = new Set<() => void>();
let timer: number | null = null;

function set(next: Partial<State>) {
  state = { ...state, ...next };
  listeners.forEach((l) => l());
}

export async function refreshPacemaker() {
  try {
    const [p, s] = await Promise.all([fetch("/pacemaker"), fetch("/status")]);
    const body = p.ok ? await p.json() : null;
    const status = s.ok ? await s.json() : null;
    set({ profile: body?.profile ?? null, pacing: body?.pacing ?? null, leadOff: status?.lead_off ?? null,
      reachable: p.ok });
  } catch {
    set({ reachable: false });
  }
}

function subscribe(listener: () => void) {
  listeners.add(listener);
  if (timer === null) {
    refreshPacemaker();
    timer = window.setInterval(refreshPacemaker, 4000);
  }
  return () => {
    listeners.delete(listener);
    if (!listeners.size && timer !== null) {
      window.clearInterval(timer);
      timer = null;
    }
  };
}

/** The profile, the pacing context and the lead off state, kept fresh. */
export function usePacemaker(): State {
  return useSyncExternalStore(subscribe, () => state);
}

async function save(profile: PacemakerProfile | null): Promise<string | null> {
  const response = profile
    ? await fetch("/pacemaker", { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(profile) })
    : await fetch("/pacemaker", { method: "DELETE" });
  if (!response.ok) {
    const body = await response.json().catch(() => null);
    return body?.detail ?? `The hub answered ${response.status}.`;
  }
  await refreshPacemaker();
  return null;
}

// ---- open the form from anywhere ----

const openers = new Set<() => void>();
export function openPacemakerForm() {
  openers.forEach((o) => o());
}

/** The button in the ECG header. */
export function PacemakerButton() {
  const { profile, reachable } = usePacemaker();
  if (!reachable) return null;
  const on = profile?.has_pacemaker;
  return (
    <button type="button" className={on ? "pacemaker-button on" : "pacemaker-button"} onClick={openPacemakerForm}
      title={on ? "Your pacemaker details: every number on these pages is read with them" : "Enter pacemaker details"}>
      <HeartPulse size={15} aria-hidden="true" /> Pacemaker{on ? `${profile.lower_rate ? ` · ${profile.lower_rate.toFixed(0)}/min` : ""}` : ""}
    </button>
  );
}

/** The notes under the header, the one-time question and the form. On every ECG tab. */
export function PacemakerNotices() {
  const { profile, pacing, leadOff, reachable } = usePacemaker();
  const [formOpen, setFormOpen] = useState(false);
  const [askedLater, setAskedLater] = useState(() => sessionStorage.getItem(ASKED_KEY) === "1");

  useEffect(() => {
    const open = () => setFormOpen(true);
    openers.add(open);
    return () => { openers.delete(open); };
  }, []);

  if (!reachable) return null;
  const ask = !!pacing?.ask && !profile && !askedLater && !formOpen;
  const later = () => {
    sessionStorage.setItem(ASKED_KEY, "1");
    setAskedLater(true);
  };

  return (
    <>
      {leadOff?.warning && (
        <p className="hint danger" role="alert">
          <AlertTriangle size={16} aria-hidden="true" /> {leadOff.warning}
        </p>
      )}
      {profile?.has_pacemaker && leadOff && !leadOff.known && (
        <p className="hint subtle">
          <Info size={14} aria-hidden="true" /> The PiEEG Server did not report its lead off registers, so the hub can't
          confirm lead off detection is off. This kit's server leaves it off; see <a href={SAFETY_DOC} target="_blank" rel="noreferrer">Pacemakers and ICDs</a>.
        </p>
      )}
      {pacing?.notes.map((n) => (
        <p key={n} className="hint subtle">
          <Info size={14} aria-hidden="true" /> {n}{" "}
          <button type="button" className="link" onClick={() => setFormOpen(true)}>Pacemaker details</button>
        </p>
      ))}
      {ask && <AskDialog pacing={pacing!} onDetails={() => setFormOpen(true)} onLater={later} />}
      {formOpen && <ProfileForm profile={profile} pacing={pacing} onClose={() => setFormOpen(false)} />}
    </>
  );
}

function AskDialog({ pacing, onDetails, onLater }: { pacing: Pacing; onDetails: () => void; onLater: () => void }) {
  const [error, setError] = useState<string | null>(null);
  return (
    <div className="modal-backdrop">
      <div className="modal" role="dialog" aria-modal="true" aria-labelledby="pm-ask-title">
        <h2 id="pm-ask-title"><HeartPulse size={18} aria-hidden="true" /> Your ECG looks like a pacemaker sets the rhythm.</h2>
        <p>Do you have one? A few details make every number on these pages read correctly.</p>
        {pacing.detected?.evidence?.length ? (
          <ul className="muted small">{pacing.detected.evidence.map((e) => <li key={e}>{e}</li>)}</ul>
        ) : null}
        <p className="small">
          With a pacemaker or an ICD, read <a href={SAFETY_DOC} target="_blank" rel="noreferrer">Pacemakers and ICDs</a> once: four things must never happen
          while the stickers are on.
        </p>
        {error && <p className="hint">{error}</p>}
        <div className="modal-buttons">
          <button type="button" className="primary" onClick={onDetails}>Add details</button>
          <button type="button" onClick={async () => setError(await save({ has_pacemaker: false }))}>No pacemaker</button>
          <button type="button" onClick={onLater}>Ask later</button>
        </div>
      </div>
    </div>
  );
}

const SITE_TO_POSITION: Record<string, PacemakerProfile["lead_position"]> = { lbb: "septum", his: "septum", septum: "septum", rv: "rv-tip" };

function ProfileForm({ profile, pacing, onClose }: { profile: PacemakerProfile | null; pacing: Pacing | null; onClose: () => void }) {
  const det = pacing?.detected;
  const fromEcg = new Set<string>();
  const start: PacemakerProfile = profile ? { ...profile } : { has_pacemaker: true };
  if (!profile) {   // detected values, marked "from your ECG"
    if (det?.lower_rate) { start.lower_rate = Math.round(det.lower_rate); fromEcg.add("lower_rate"); }
    if (det?.site && SITE_TO_POSITION[det.site]) { start.lead_position = SITE_TO_POSITION[det.site]; fromEcg.add("lead_position"); }
    if (det?.rate_response != null) { start.rate_response = det.rate_response; fromEcg.add("rate_response"); }
    if (det?.av_delay_ms && pacing?.kind === "tracking") { start.av_delay_ms = Math.round(det.av_delay_ms); fromEcg.add("av_delay_ms"); }
    if (pacing?.kind === "tracking") { start.chambers = "two"; fromEcg.add("chambers"); }
    if (pacing?.kind === "af") { start.reason = "af"; fromEcg.add("reason"); }
  }
  const [p, setP] = useState<PacemakerProfile>(start);
  const [error, setError] = useState<string | null>(null);
  const first = useRef<HTMLSelectElement>(null);
  useEffect(() => { first.current?.focus(); }, []);

  const upd = (patch: Partial<PacemakerProfile>) => setP((x) => ({ ...x, ...patch }));
  const num = (v: string) => (v === "" ? null : Number(v));
  const yesNo = (v: string) => (v === "" ? null : v === "yes");
  const tag = (k: string) => (fromEcg.has(k) ? <span className="from-ecg">from your ECG</span> : null);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    const err = await save(p);
    if (err) setError(err); else onClose();
  };

  return (
    <div className="modal-backdrop" onKeyDown={(e) => e.key === "Escape" && onClose()}>
      <form className="modal pacemaker-form" role="dialog" aria-modal="true" aria-labelledby="pm-form-title" onSubmit={submit}>
        <div className="modal-head">
          <h2 id="pm-form-title">Pacemaker details</h2>
          <button type="button" className="icon" onClick={onClose} aria-label="Close"><X size={18} /></button>
        </div>
        <p className="muted small">
          Every field is optional. The device card or the last device clinic letter has them. What you enter wins over what the
          ECG suggests.
        </p>
        <label className="row">
          <span>Do you have a pacemaker or ICD?</span>
          <select ref={first} value={p.has_pacemaker ? "yes" : "no"} onChange={(e) => upd({ has_pacemaker: e.target.value === "yes" })}>
            <option value="yes">Yes</option>
            <option value="no">No</option>
          </select>
        </label>
        {p.has_pacemaker && (
          <div className="form-grid">
            <label>Chambers {tag("chambers")}
              <select value={p.chambers ?? ""} onChange={(e) => upd({ chambers: (e.target.value || null) as PacemakerProfile["chambers"] })}>
                <option value="">Don't know</option>
                <option value="one">One lead</option>
                <option value="two">Two leads</option>
                <option value="leadless">Leadless</option>
                <option value="three">Three leads (CRT)</option>
              </select>
            </label>
            <label>Lead position {tag("lead_position")}
              <select value={p.lead_position ?? ""} onChange={(e) => upd({ lead_position: (e.target.value || null) as PacemakerProfile["lead_position"] })}>
                <option value="">Don't know</option>
                <option value="septum">Septum (His or left bundle)</option>
                <option value="rv-tip">Tip of the right ventricle</option>
              </select>
            </label>
            <label>Lower rate, /min {tag("lower_rate")}
              <input type="number" min={30} max={120} step={1} value={p.lower_rate ?? ""} onChange={(e) => upd({ lower_rate: num(e.target.value) })} />
            </label>
            <label>Upper rate, /min
              <input type="number" min={60} max={200} step={1} value={p.upper_rate ?? ""} onChange={(e) => upd({ upper_rate: num(e.target.value) })} />
            </label>
            <label>Rate response {tag("rate_response")}
              <select value={p.rate_response == null ? "" : p.rate_response ? "yes" : "no"} onChange={(e) => upd({ rate_response: yesNo(e.target.value) })}>
                <option value="">Don't know</option>
                <option value="yes">On</option>
                <option value="no">Off</option>
              </select>
            </label>
            <label>Mode, if known
              <select value={p.mode ?? ""} onChange={(e) => upd({ mode: (e.target.value || null) as PacemakerProfile["mode"] })}>
                <option value="">Don't know</option>
                {["VVI", "VVIR", "VDD", "DDD", "DDDR", "AAI", "AAIR"].map((m) => <option key={m} value={m}>{m}</option>)}
              </select>
            </label>
            <label>AV delay, ms {tag("av_delay_ms")}
              <input type="number" min={30} max={400} step={5} value={p.av_delay_ms ?? ""} onChange={(e) => upd({ av_delay_ms: num(e.target.value) })} />
            </label>
            <label>Reason {tag("reason")}
              <select value={p.reason ?? ""} onChange={(e) => upd({ reason: (e.target.value || null) as PacemakerProfile["reason"] })}>
                <option value="">Don't know</option>
                <option value="av-block">Complete AV block</option>
                <option value="sinus-node">Slow sinus node</option>
                <option value="af">Atrial fibrillation</option>
                <option value="other">Other</option>
              </select>
            </label>
            <label>ICD (it can shock)
              <select value={p.icd == null ? "" : p.icd ? "yes" : "no"} onChange={(e) => upd({ icd: yesNo(e.target.value) })}>
                <option value="">Don't know</option>
                <option value="yes">Yes</option>
                <option value="no">No</option>
              </select>
            </label>
            <label className="wide">Model
              <input type="text" maxLength={80} value={p.model ?? ""} onChange={(e) => upd({ model: e.target.value || null })} />
            </label>
          </div>
        )}
        <p className="small">
          Read <a href={SAFETY_DOC} target="_blank" rel="noreferrer">Pacemakers and ICDs</a>: no mains power while the stickers are on, lead off detection
          off, no magnets near the device, the Pi not on the chest.
        </p>
        {error && <p className="hint">{error}</p>}
        <div className="modal-buttons">
          <button type="submit" className="primary">Save</button>
          {profile && (
            <button type="button" onClick={async () => { const err = await save(null); if (err) setError(err); else onClose(); }}>
              Delete
            </button>
          )}
          <button type="button" onClick={onClose}>Cancel</button>
        </div>
      </form>
    </div>
  );
}

