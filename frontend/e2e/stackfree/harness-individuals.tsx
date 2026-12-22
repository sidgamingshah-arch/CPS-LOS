/**
 * The stack-free individuals harness (e2e/stackfree_individuals.mjs). `?s=<scenario>` picks what is mounted; every
 * gateway request the page makes is answered by the suite's Playwright route, so no service is needed. Scenarios:
 *
 *   dsr      the Data protection screen (its Data-subject requests tab registers a request)
 *   people   the People tab of one counterparty (`?cp=` its id), with its ID&V card
 *
 * `?actor=` / `?roles=` are the signed-in person.
 */
import React from "react";
import ReactDOM from "react-dom/client";
import { QueryClientProvider } from "@tanstack/react-query";
import "../../src/styles.css";
import "../../src/studio.css";
import { AppContext, type AppCtx } from "../../src/app-context";
import { queryClient } from "../../src/query";
import DataProtection from "../../src/pages/DataProtection";
import IndividualsPanel from "../../src/pages/IndividualsPanel";
import { ConfirmHost } from "../../src/ui";

const params = new URLSearchParams(location.search);
const scenario = params.get("s") ?? "dsr";
const w = window as any;

function ctxFor(actor: string, roles: string[]): AppCtx {
  return {
    actor, roles, notify: (t: string, kind?: unknown) => { (w.__toasts ??= []).push({ t, kind: kind ?? null }); }, nav: () => {},
    aiEnabled: {}, view: "harness", focusSeq: 0, setDeal: () => {}, setCounterparty: () => {}, setFilter: () => {},
    consumeFocus: () => {}, refreshAi: async () => {}, recentDeals: [], registerDealBar: () => () => {}, dealBarMounted: false,
  } as AppCtx;
}

function Root() {
  const body = scenario === "dsr" ? <DataProtection />
    : scenario === "people" ? <IndividualsPanel cpId={Number(params.get("cp") ?? "7")} />
      : <p>unknown scenario {scenario}</p>;
  return (
    <AppContext.Provider value={ctxFor(params.get("actor") ?? "a.user", (params.get("roles") ?? "").split(",").filter(Boolean))}>
      {body}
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
