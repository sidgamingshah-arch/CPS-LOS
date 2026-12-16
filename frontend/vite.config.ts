import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// The frontend talks to the API gateway. Override with VITE_GATEWAY_URL at build time.
//
// Chunks (docs/WORKBENCH-IA-PLAN.md wave W0): App.tsx loads every routed page with React.lazy, so each page is its
// own chunk and Rollup puts the modules two pages share in shared chunks of their own. There is deliberately no
// manualChunks grouping by workbench: pages import one another across workbenches (Risk Lab, Rule Packs and the
// Deal Workspace all embed the Calibration Impact Preview), so a per-workbench chunk would make opening one page
// download a whole other workbench. The entry chunk is the shell only (App, ui, api, the case navigator, My
// Workspace, Login).
export default defineConfig({
  plugins: [react()],
  server: {
    host: true,
    port: 5173,
  },
  preview: {
    host: true,
    port: 4173,
  },
});
