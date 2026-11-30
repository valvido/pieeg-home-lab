import type { ComponentType } from "react";
import { BicepsFlexed, Brain, HeartPulse, type LucideIcon } from "lucide-react";
import { EcgPage } from "./ecg/EcgPage";

export type Waveform = "ecg" | "eeg" | "emg";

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
  page?: ComponentType<{ path: string[] }>;   // path: the rest of the address, #/ecg/holter → ["holter"]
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
