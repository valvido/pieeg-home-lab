import { Activity, BedSingle, Watch } from "lucide-react";
import { KIND_IN_TEXT, kindOf, useHubStatus } from "../../lib/api";
import { LiveView } from "./LiveView";
import { RecordPage } from "./RecordPage";
import { ReportPage } from "./ReportPage";

/**
 * Heart · ECG, three ways to use it:
 *
 *   #/ecg                 Live: the stream, with heart rate and HRV of the last minute
 *   #/ecg/resting         Resting ECG: lie still for a few minutes, then a report
 *   #/ecg/holter          Holter: record for up to two days, then a report
 *   #/ecg/report/<id>     the report of one recording
 */
const TABS = [
  { id: "", label: "Live", icon: Activity },
  { id: "resting", label: "Resting ECG", icon: BedSingle },
  { id: "holter", label: "Holter", icon: Watch },
];

export function EcgPage({ path }: { path: string[] }) {
  const { status, refresh } = useHubStatus();
  const [section = "", id] = path;
  const recording = status?.recording ?? null;
  const current = section === "report" && id ? (kindOf(id) ?? "") : section;

  let body;
  if (section === "resting" || section === "holter") {
    body = <RecordPage key={section} kind={section} status={status} refreshStatus={refresh} />;
  } else if (section === "report" && id) {
    body = <ReportPage key={id} id={id} status={status} />;
  } else {
    body = <LiveView status={status} />;
  }

  return (
    <>
      <nav className="tabs" aria-label="ECG">
        {TABS.map((tab) => (
          <a
            key={tab.id}
            href={tab.id ? `#/ecg/${tab.id}` : "#/ecg"}
            className={current === tab.id ? "tab current" : "tab"}
            aria-current={current === tab.id ? "page" : undefined}
          >
            <tab.icon size={18} aria-hidden="true" /> {tab.label}
          </a>
        ))}
      </nav>
      {recording && kindOf(recording) && section !== kindOf(recording) && (
        <p className="banner">
          <span className="rec" aria-hidden="true" /> A {KIND_IN_TEXT[kindOf(recording)!]} recording is
          running. <a href={`#/ecg/${kindOf(recording)}`}>Open it</a>
        </p>
      )}
      {body}
      <p className="disclaimer muted">
        One ECG lead and a few simple rules: this lab describes a recording, it does not diagnose. A hospital ECG has 12
        leads and a doctor who reads it. If something worries you, or you feel unwell, see a doctor.
      </p>
    </>
  );
}
