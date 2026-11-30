import { lazy, type ComponentType } from "react";
import { BicepsFlexed, Brain, HeartPulse, type LucideIcon } from "lucide-react";
import { EcgPage } from "./ecg/EcgPage";
import { ChannelsPage } from "./ecg/ChannelsPage";
import { PlacementPage } from "./ecg/PlacementPage";
import { MonitorPage } from "./ecg/monitor/MonitorPage";
// The 3D tabs bring three.js along: it is only loaded when one of them is opened
const VectorPage = lazy(() => import("./ecg/heart/VectorPage").then((m) => ({ default: m.VectorPage })));
const HeartPage = lazy(() => import("./ecg/heart/HeartPage").then((m) => ({ default: m.HeartPage })));

export type Waveform = "ecg" | "eeg" | "emg";

/** A further page of a dashboard, at #/<project id>/<tab id>. */
export type Tab = {
  id: string;
  name: string;
  page: ComponentType;
};

/**
 * One dashboard on the start page. A project without `page` is shown as
 * "Coming soon". To add one: build its page in src/projects/<id>/ and set `page`.
 */
export type Project = {
  id: string;            // the address: #/<id>
  name: string;
  organ: string;
  description: string;
  icon: LucideIcon;
  waveform: Waveform;
  color: string;         // CSS variable from style.css
  page?: ComponentType;
  tabs?: Tab[];          // shown next to the dashboard itself ("Live") in the top bar
};

export const PROJECTS: Project[] = [
  {
    id: "ecg",
    name: "ECG",
    organ: "Heart",
    description: "The heartbeat live, filtered and raw.",
    icon: HeartPulse,
    waveform: "ecg",
    color: "--ecg",
    page: EcgPage,
    tabs: [
      { id: "placement", name: "Placement", page: PlacementPage },
      { id: "channels", name: "Channels", page: ChannelsPage },
      { id: "monitor", name: "Monitor", page: MonitorPage },
      { id: "vector", name: "Vector", page: VectorPage },
      { id: "heart", name: "Heart", page: HeartPage },
    ],
  },
  {
    id: "eeg",
    name: "EEG",
    organ: "Brain",
    description: "Brain rhythms such as alpha, and their spectrum.",
    icon: Brain,
    waveform: "eeg",
    color: "--eeg",
  },
  {
    id: "emg",
    name: "EMG",
    organ: "Muscle",
    description: "Muscle activity when you tense and move.",
    icon: BicepsFlexed,
    waveform: "emg",
    color: "--emg",
  },
];
