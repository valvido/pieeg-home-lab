import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// The dashboard talks to the hub (apps/hub) on port 8000. The dev server passes
// /stream, /status and /sessions on to it, so the page itself never names the hub's address.
const HUB = process.env.HUB_URL ?? "http://127.0.0.1:8000";   // HUB_URL=http://127.0.0.1:8010 npm run dev

export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: {
      "/stream": { target: HUB, ws: true },
      "/status": { target: HUB },
      "/sessions": { target: HUB },
    },
  },
});
