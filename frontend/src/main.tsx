import React from "react";
import ReactDOM from "react-dom/client";
import { QueryClientProvider } from "@tanstack/react-query";
import App from "./App";
import { queryClient } from "./query";
import { migrateLegacyStorage } from "./session";
import "./styles.css";
import "./studio.css";
import { bootBranding } from "./branding";

// Theme N: the locally kept branding before the first paint (nothing is written when there is none).
bootBranding();

// SEC-05: an old build's localStorage token is deleted at boot, on every route (the portal included), never used.
migrateLegacyStorage();

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    {/* The ONE query client (ENG-06): useAsync and the shared, keyed reads all live on it. */}
    <QueryClientProvider client={queryClient}>
      <App />
    </QueryClientProvider>
  </React.StrictMode>
);

// Register the PWA service worker in PRODUCTION BUILDS ONLY. In `vite` dev,
// (import.meta as any).env.PROD is false, so the SW is never installed and the
// dev server / HMR websocket / module graph are never intercepted. Best-effort:
// the PWA layer is progressive, so any registration failure is swallowed.
if ((import.meta as any).env?.PROD && "serviceWorker" in navigator) {
  window.addEventListener("load", () => {
    // ui-contract: allow optional-read — registering the progressive PWA layer is not a read; a failure changes nothing
    navigator.serviceWorker.register("/sw.js").catch(() => { /* PWA is optional — ignore */ });
  });
}
