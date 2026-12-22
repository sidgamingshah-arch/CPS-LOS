/**
 * The stack-free step-up / portal harness (e2e/stackfree_step_up.mjs). `?s=<scenario>` picks what is mounted; every
 * gateway request the page makes is answered by the suite's Playwright route, so no service is needed. Scenarios:
 *
 *   stepup   an act through useAction (an Unlock, as on User Access & Activity — with and without its confirm), and two
 *            calls at once, under the shell's StepUpHost; `?token=` / `?actor=` seed this tab's session (session.ts)
 *   portal   the external counterparty portal (`?token=` is the portal link's token) — the check question's states
 */
import React from "react";
import ReactDOM from "react-dom/client";
import { QueryClientProvider } from "@tanstack/react-query";
import "../../src/styles.css";
import "../../src/studio.css";
import { AppContext, type AppCtx } from "../../src/app-context";
import { queryClient } from "../../src/query";
import { accessSecurity, setAuthToken } from "../../src/api";
import { setSessionIdentity } from "../../src/session";
import { StepUpHost } from "../../src/StepUpDialog";
import Portal from "../../src/pages/Portal";
import { ConfirmHost, useAction } from "../../src/ui";

const params = new URLSearchParams(location.search);
const scenario = params.get("s") ?? "stepup";
const actor = params.get("actor") ?? "a.user";
const w = window as any;

function ctxFor(who: string, roles: string[]): AppCtx {
  return {
    actor: who, roles, notify: (t: string, kind?: unknown) => { (w.__toasts ??= []).push({ t, kind: kind ?? null }); }, nav: () => {},
    aiEnabled: {}, view: "harness", focusSeq: 0, setDeal: () => {}, setCounterparty: () => {}, setFilter: () => {},
    consumeFocus: () => {}, refreshAi: async () => {}, recentDeals: [], registerDealBar: () => () => {}, dealBarMounted: false,
  } as AppCtx;
}

/* ------------------------------------------------------------------ stepup: an act refused STEP_UP_REQUIRED */
function StepUpScenario() {
  const act = useAction();
  const unlock = () => act.run(() => accessSecurity.unlock("locked.user", "harness: the person confirmed by phone", actor), {
    success: "locked.user unlocked", onDone: (r) => { w.__unlocked = r; },
  });
  // As on User Access & Activity: the confirm asks for a reason first; the step-up comes after it, then the same body.
  const unlockConfirmed = () => act.run((i) => accessSecurity.unlock("locked.user", String(i?.reason ?? "").trim(), actor), {
    confirm: { title: "Unlock locked.user", confirmLabel: "Unlock",
      fields: [{ name: "reason", label: "Reason", kind: "textarea", required: true }] },
    success: "locked.user unlocked", onDone: (r) => { w.__unlocked = r; },
  });
  // Two refused calls at once share ONE dialog, and both are sent again once.
  const both = async () => {
    w.__both = null;
    const out = await Promise.allSettled([
      accessSecurity.unlock("locked.user", "harness: both", actor),
      accessSecurity.lockouts(actor),
    ]);
    w.__both = out.map((o) => (o.status === "fulfilled" ? "ok" : `refused: ${(o.reason as any)?.message ?? ""}`));
  };
  return (
    <div className="stack">
      <button type="button" id="unlock" onClick={() => { void unlock(); }}>Unlock</button>
      <button type="button" id="unlock-confirm" onClick={() => { void unlockConfirmed(); }}>Unlock with a reason</button>
      <button type="button" id="both" onClick={() => { void both(); }}>Both</button>
      <output id="refusal">{act.refusal ?? ""}</output>
      <output id="busy">{String(act.busy)}</output>
    </div>
  );
}

function Root() {
  const body = scenario === "stepup" ? <StepUpScenario />
    : scenario === "portal" ? <Portal external token={params.get("token") ?? ""} />
      : <p>unknown scenario {scenario}</p>;
  return (
    <AppContext.Provider value={ctxFor(scenario === "portal" ? "" : actor, scenario === "portal" ? [] : ["ACCESS_ADMIN"])}>
      {body}
      <ConfirmHost />
      {scenario === "stepup" && <StepUpHost />}
    </AppContext.Provider>
  );
}

if (scenario === "stepup" && params.get("token")) {
  setAuthToken(params.get("token"));
  setSessionIdentity(actor, ["ACCESS_ADMIN"]);
}
ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <QueryClientProvider client={queryClient}><Root /></QueryClientProvider>
  </React.StrictMode>,
);
w.__ready = true;
