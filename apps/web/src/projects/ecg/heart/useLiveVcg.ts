import { useEffect, useRef, useState, type RefObject } from "react";
import { useStream, type StreamState } from "../../../lib/useStream";
import { LiveVcg, type ChannelsMessage } from "./vcg";

/** GET /status of the hub, the fields the 3D pages show. */
export type HubStatus = {
  pieeg: string;
  connected: boolean;
  last_error: string | null;
  error: string | null;
  server?: { simulated?: boolean; mock?: boolean } | null;
  ecg: { notch: number | null };
};

/**
 * The vector of the 8 channels, live from /stream/channels. The LiveVcg is changed in place
 * (25 messages a second); the page reads vcg.current on every animation frame (it is
 * replaced when the mains frequency changes). version re-renders
 * the page when a new average beat is ready, about once a beat.
 */
export function useLiveVcg(): { vcg: RefObject<LiveVcg>; stream: StreamState; status: HubStatus | null; version: number } {
  const [status, setStatus] = useState<HubStatus | null>(null);
  const [version, setVersion] = useState(0);
  const mains = status?.ecg.notch ?? 50;
  const vcg = useRef<LiveVcg>(null as unknown as LiveVcg);
  if (!vcg.current) vcg.current = new LiveVcg(mains);

  // A different mains frequency in configs/ecg.yaml: start again with that notch
  const usedMains = useRef(mains);
  if (usedMains.current !== mains) {
    usedMains.current = mains;
    vcg.current = new LiveVcg(mains);
  }

  const stream = useStream<ChannelsMessage>("/stream/channels", (m) => {
    const live = vcg.current;
    const before = live.version;
    live.feed(m);
    if (live.version !== before) setVersion(live.version);
  });

  useEffect(() => {
    let stopped = false;
    const poll = async () => {
      try {
        const response = await fetch("/status");
        const body = response.ok ? ((await response.json()) as HubStatus) : null;
        if (!stopped) setStatus(body);
      } catch {
        if (!stopped) setStatus(null);
      }
    };
    poll();
    const timer = window.setInterval(poll, 2000);
    return () => {
      stopped = true;
      window.clearInterval(timer);
    };
  }, []);

  return { vcg, stream, status, version };
}
