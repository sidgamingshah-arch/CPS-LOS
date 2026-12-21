import React from "react";
import ReactDOM from "react-dom/client";
import App from "./App";
import "./styles.css";
import "./studio.css";
import { bootBranding } from "./branding";

// Theme N: the locally kept branding before the first paint (nothing is written when there is none).
bootBranding();

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <App />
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
