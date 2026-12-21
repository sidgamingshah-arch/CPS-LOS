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
//
// The shell's own chunks (ENG-09): the third-party libraries the shell runs on (React, TanStack Query / Table, Radix
// Dialog) are split from the app's shell code into a few vendor chunks, so a release that changes only Helix code
// leaves them cached. They are static imports of the entry, so Vite writes a <link rel="modulepreload"> for each into
// index.html and the browser fetches them in parallel with the entry, never after it. Every dependency in
// package.json is a shell dependency today; a library only a page uses must NOT be added below (it would load with
// the shell) — leave it to the page's chunk.
const VENDOR_CHUNKS: [string, RegExp][] = [
  ["vendor-react", /[\\/]node_modules[\\/](react|react-dom|scheduler)[\\/]/],
  ["vendor-tanstack", /[\\/]node_modules[\\/]@tanstack[\\/]/],
  ["vendor-radix", /[\\/]node_modules[\\/](@radix-ui|react-remove-scroll|react-remove-scroll-bar|react-style-singleton|use-callback-ref|use-sidecar|aria-hidden|detect-node-es|get-nonce|tslib)[\\/]/],
];

export default defineConfig({
  plugins: [react()],
  build: {
    rollupOptions: {
      output: {
        manualChunks(id) {
          for (const [name, re] of VENDOR_CHUNKS) if (re.test(id)) return name;
          return undefined;
        },
      },
    },
  },
  server: {
    host: true,
    port: 5173,
  },
  preview: {
    host: true,
    port: 4173,
  },
});
