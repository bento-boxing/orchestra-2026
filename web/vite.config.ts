import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig({
  plugins: [react()],
  // public/live/events.jsonl is rewritten by a running jury (scripts/live_jury.sh); don't reload on it.
  server: { port: 5173, watch: { ignored: ["**/public/live/**"] } },
});
