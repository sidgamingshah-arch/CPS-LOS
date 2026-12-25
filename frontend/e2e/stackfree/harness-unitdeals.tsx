/**
 * The stack-free unit deal list harness (e2e/stackfree_unit_deals.mjs, U3 lane b). The real Deals screen, its
 * opt-in "My unit's deals" view (filter unit:mine), in
 * one mount whose actor is changed IN PLACE by `#as-second` — as the shell's actor selector does — so the screen's
 * read is re-run on the same component, not on a fresh page. Every gateway request is answered by the suite's
 * Playwright route.
 */
import React, { useState } from "react";
import ReactDOM from "react-dom/client";
import { QueryClientProvider } from "@tanstack/react-query";
import "../../src/styles.css";
import "../../src/studio.css";
import { AppContext, type AppCtx } from "../../src/app-context";
import { queryClient } from "../../src/query";
import Deals from "../../src/pages/Deals";
import { ConfirmHost } from "../../src/ui";

const params = new URLSearchParams(location.search);
const first = params.get("first") ?? "unit.first";
const second = params.get("second") ?? "rm.second";
const w = window as any;

function ctxFor(who: string): AppCtx {
  return {
    actor: who, roles: ["RM"], notify: () => {}, nav: () => {}, aiEnabled: {}, view: "harness", focusSeq: 0, filter: "unit:mine",
    setDeal: () => {}, setCounterparty: () => {}, setFilter: () => {}, consumeFocus: () => {}, refreshAi: async () => {},
    recentDeals: [], registerDealBar: () => () => {}, dealBarMounted: false,
  } as AppCtx;
}

function Root() {
  const [who, setWho] = useState(first);
  return (
    <AppContext.Provider value={ctxFor(who)}>
      <output id="who">{who}</output>
      <button id="as-second" onClick={() => setWho(second)}>as second</button>
      <Deals />
      <ConfirmHost />
    </AppContext.Provider>
  );
}

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <QueryClientProvider client={queryClient}><Root /></QueryClientProvider>
  </React.StrictMode>,
);
w.__ready = true;
