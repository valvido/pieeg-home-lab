import { useEffect, useRef, useState } from "react";

export type StreamState = "connecting" | "open" | "closed";

/**
 * Keeps a WebSocket to the hub open and hands every JSON message to onMessage.
 * Reconnects by itself, like the Python stream client does.
 *
 * Messages do not go through React state: at 25 messages per second the trace is
 * drawn directly from them. Only the connection state re-renders the page.
 */
export function useStream<T>(path: string, onMessage: (message: T) => void): StreamState {
  const [state, setState] = useState<StreamState>("connecting");
  const handler = useRef(onMessage);
  handler.current = onMessage;

  useEffect(() => {
    let socket: WebSocket | null = null;
    let retry: number | undefined;
    let stopped = false;

    const connect = () => {
      const scheme = location.protocol === "https:" ? "wss" : "ws";
      socket = new WebSocket(`${scheme}://${location.host}${path}`);
      socket.onopen = () => setState("open");
      socket.onmessage = (event) => {
        try {
          handler.current(JSON.parse(event.data) as T);
        } catch {
          // not JSON: ignore it
        }
      };
      socket.onclose = () => {
        if (stopped) return;
        setState("closed");
        retry = window.setTimeout(connect, 1000);
      };
    };
    connect();

    return () => {
      stopped = true;
      window.clearTimeout(retry);
      socket?.close();
    };
  }, [path]);

  return state;
}
