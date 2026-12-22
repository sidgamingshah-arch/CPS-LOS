/**
 * The stack-free harness (e2e/stackfree_*.mjs). `?s=<scenario>` picks what is mounted; every gateway request the
 * page makes is answered by the suite's Playwright route, so no service is needed. Scenarios:
 *
 *   query     useAsync's contract on the one QueryClient (deps, reload, error keeps data, errorStatus)
 *   shared    the keyed shared reads: two forms read one FIELD_POLICY, two lists one PII policy; the PII policy
 *             follows the identity (actor B never reads actor A's cached answer)
 *   refused   a 401 on a normal call: SESSION_REFUSED_EVENT, no reload, the token forgotten; a sign-in again
 *             refetches every query
 *   dialogs   Modal / QuickCreate / the busy confirm (F3: Radix Dialog under the primitives)
 *   table     DataTable on TanStack Table (F3): sort / filter / paging, term() headers, PII masking, CSV, GateButton
 */
import React, { useState } from "react";
import ReactDOM from "react-dom/client";
import { QueryClientProvider } from "@tanstack/react-query";
import "../../src/styles.css";
import "../../src/studio.css";
import { AppContext, type AppCtx } from "../../src/app-context";
import { queryClient, refetchAfterSignIn, SESSION_REFUSED_EVENT } from "../../src/query";
import { masters, setAuthToken } from "../../src/api";
import { useFieldPolicy } from "../../src/field-policy";
import { usePiiPolicy } from "../../src/pii";
import { ConfirmHost, useAsync } from "../../src/ui";
import { DialogScenario, TableScenario } from "./harness-ui";

const GW = "http://localhost:8080";
const params = new URLSearchParams(location.search);
const scenario = params.get("s") ?? "query";
const w = window as any;
w.__marker = `loaded-${Math.random()}`;   // a reload replaces it: the suites read it to prove "no reload"

function ctxFor(actor: string, roles: string[]): AppCtx {
  return {
    actor, roles, notify: (t: string) => { (w.__toasts ??= []).push(t); }, nav: () => {}, aiEnabled: {}, view: "harness",
    focusSeq: 0, setDeal: () => {}, setCounterparty: () => {}, setFilter: () => {}, consumeFocus: () => {},
    refreshAi: async () => {}, recentDeals: [], registerDealBar: () => () => {}, dealBarMounted: false,
  } as AppCtx;
}

/* ------------------------------------------------------------------ query: useAsync's contract */
async function readEcho(dep: string): Promise<any> {
  const res = await fetch(`${GW}/t/echo?d=${encodeURIComponent(dep)}`);
  const text = await res.text();
  if (!res.ok) { const e: any = new Error(`echo failed: ${text}`); e.status = res.status; throw e; }
  return text ? JSON.parse(text) : undefined;
}
function QueryScenario() {
  const [dep, setDep] = useState("a");
  const [other, setOther] = useState(0);
  const q = useAsync(() => readEcho(dep), [dep]);
  const u = useAsync(async () => undefined as undefined, []);
  w.__q = { data: q.data, error: q.error, errorStatus: q.errorStatus ?? null, loading: q.loading, undefinedData: u.data, undefinedLoading: u.loading };
  return (
    <div>
      <output id="q-state" data-loading={String(q.loading)} data-error={q.error ?? ""} data-status={String(q.errorStatus ?? "")}>
        {q.data == null ? "null" : String(q.data.d) + "#" + String(q.data.n)}
      </output>
      <button id="dep-b" onClick={() => setDep("b")}>dep b</button>
      <button id="dep-a" onClick={() => setDep("a")}>dep a</button>
      <button id="reload" onClick={() => q.reload()}>reload</button>
      <button id="rerender" onClick={() => setOther((n) => n + 1)}>re-render {other}</button>
    </div>
  );
}

/* ------------------------------------------------------------------ shared: keyed reads */
function PolicyReader({ id }: { id: string }) {
  const specs = useFieldPolicy("FACILITY");
  return <output id={id}>{specs.map((s) => s.field).join(",")}</output>;
}
function PiiReader({ id }: { id: string }) {
  const { actor } = React.useContext(AppContext);
  const pii = usePiiPolicy(actor);
  return <output id={id} data-source={pii.source}>{String(pii.policy.identifiers[0]?.keepLast ?? "")}</output>;
}
function SharedScenario() {
  const [who, setWho] = useState<"a.user" | "b.user">("a.user");
  const [mounted, setMounted] = useState(true);
  return (
    <AppContext.Provider value={ctxFor(who, ["RM"])}>
      <button id="as-b" onClick={() => { setAuthToken("tok-b"); setWho("b.user"); }}>as b</button>
      <button id="as-a" onClick={() => { setAuthToken("tok-a"); setWho("a.user"); }}>as a</button>
      <button id="remount" onClick={() => { setMounted(false); setTimeout(() => setMounted(true), 30); }}>remount</button>
      {mounted && <>
        <PolicyReader id="fp-1" /><PolicyReader id="fp-2" />
        <PiiReader id="pii-1" /><PiiReader id="pii-2" />
      </>}
    </AppContext.Provider>
  );
}

/* ------------------------------------------------------------------ refused: a 401 on a normal call */
function RefusedScenario() {
  const q = useAsync(() => masters.list("HARNESS_TYPE"), []);
  const [draft, setDraft] = useState("");
  React.useEffect(() => {
    const on = (e: Event) => { (w.__refused ??= []).push((e as CustomEvent).detail?.path ?? null); };
    window.addEventListener(SESSION_REFUSED_EVENT, on);
    return () => window.removeEventListener(SESSION_REFUSED_EVENT, on);
  }, []);
  w.__signInAgain = async (tok: string) => { setAuthToken(tok); await refetchAfterSignIn(); };
  return (
    <div>
      <output id="r-state" data-loading={String(q.loading)} data-status={String(q.errorStatus ?? "")}>
        {q.data ? `rows:${(q.data as any[]).length}` : "none"}
      </output>
      <label>Draft <input id="draft" value={draft} onChange={(e) => setDraft(e.target.value)} /></label>
    </div>
  );
}

function Root() {
  const body = scenario === "query" ? <QueryScenario />
    : scenario === "shared" ? <SharedScenario />
      : scenario === "refused" ? <RefusedScenario />
        : scenario === "dialogs" ? <DialogScenario />
          : scenario === "table" ? <TableScenario />
            : <p>unknown scenario {scenario}</p>;
  return (
    <AppContext.Provider value={ctxFor(params.get("actor") ?? "a.user", (params.get("roles") ?? "RM").split(",").filter(Boolean))}>
      {body}
      <ConfirmHost />
    </AppContext.Provider>
  );
}

if (params.get("token")) setAuthToken(params.get("token"));
ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <QueryClientProvider client={queryClient}><Root /></QueryClientProvider>
  </React.StrictMode>,
);
w.__ready = true;
