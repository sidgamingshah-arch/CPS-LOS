/**
 * The stack-free dashboard designer harness (e2e/dashboard_designer_ui.mjs): the Dashboard Designer screen, every
 * gateway request answered by the suite's Playwright route. `?actor=` / `?roles=` are the signed-in person.
 */
import React from "react";
import ReactDOM from "react-dom/client";
import { QueryClientProvider } from "@tanstack/react-query";
import "../../src/styles.css";
import "../../src/studio.css";
import { AppContext, type AppCtx } from "../../src/app-context";
import { queryClient } from "../../src/query";
import DashboardDesigner from "../../src/pages/DashboardDesigner";
import { ConfirmHost } from "../../src/ui";

const params = new URLSearchParams(location.search);
const w = window as any;

function ctxFor(actor: string, roles: string[]): AppCtx {
  return {
    actor, roles, notify: (t: string, kind?: unknown) => { (w.__toasts ??= []).push({ t, kind: kind ?? null }); }, nav: () => {},
    aiEnabled: {}, view: "dashboarddesigner", focusSeq: 0, setDeal: () => {}, setCounterparty: () => {}, setFilter: () => {},
    consumeFocus: () => {}, refreshAi: async () => {}, recentDeals: [], registerDealBar: () => () => {}, dealBarMounted: false,
  } as AppCtx;
}

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <QueryClientProvider client={queryClient}>
      <AppContext.Provider value={ctxFor(params.get("actor") ?? "a.user", (params.get("roles") ?? "").split(",").filter(Boolean))}>
        <DashboardDesigner />
        <ConfirmHost />
      </AppContext.Provider>
    </QueryClientProvider>
  </React.StrictMode>,
);
w.__ready = true;
