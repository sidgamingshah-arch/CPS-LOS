/**
 * Theme O stack-free harness (e2e/arabic_rtl_ui.mjs). `?lang=none` mounts the primitives with the i18n layer never
 * loaded (the shipped shell); `?lang=en` / `?lang=ar` loads LANGUAGE + UI_TRANSLATION from the suite's fake gateway
 * and applies the person's preference first. The same primitives are mounted in every mode, so the suite can compare
 * the default language's markup byte for byte with the shipped one.
 */
import React from "react";
import ReactDOM from "react-dom/client";
import { QueryClientProvider } from "@tanstack/react-query";
import "../../src/styles.css";
import "../../src/studio.css";
import { queryClient } from "../../src/query";
import { AppContext, type AppCtx } from "../../src/app-context";
import { setAuthToken } from "../../src/api";
import { applyUserLanguage, loadI18n } from "../../src/i18n";
import { term, useNomenclature } from "../../src/nomenclature";
import { DataTable, Field, Fwd, GovFlow, GovSplit, KeyValue, Stat, ValueView, dirGlyph, type Col } from "../../src/ui";

const w = window as any;
const lang = new URLSearchParams(location.search).get("lang") ?? "none";

type Row = { reference: string; counterpartyName: string; requestedAmount: number };
const ROWS: Row[] = [
  { reference: "APP-000101", counterpartyName: "شركة الخليج للتجارة", requestedAmount: 125000000 },
  { reference: "APP-000102", counterpartyName: "Acme Steel Ltd", requestedAmount: 40000000 },
];
const COLS: Col<Row>[] = [
  { key: "reference", header: "Reference" },
  { key: "counterpartyName", header: "Counterparty" },
  { key: "requestedAmount", header: "Requested amount", align: "right" },
];

function Scene() {
  useNomenclature();
  return (
    <div className="stack" id="scene">
      <nav className="crumb"><span>Workspace</span><span className={dirGlyph("crumb-sep")} aria-hidden="true">›</span><strong id="t-logout">{term("Logout")}</strong></nav>
      <span id="t-missing">{term("A text no catalogue holds")}</span>
      <Field label="Legal name"><input id="f-text" type="text" defaultValue="" /></Field>
      <Field label="Requested amount"><input id="f-num" type="number" defaultValue="5" /></Field>
      <Field label="Sector"><input id="f-own" type="text" dir="ltr" defaultValue="" /></Field>
      <div id="stat"><Stat label="Exposures" value="INR 1,25,00,000" /></div>
      <div id="stat-text"><Stat label="Status" value="لم يُذكر" /></div>
      <div id="kv"><KeyValue items={[["Reference", "APP-000101"]]} /></div>
      <div id="vv"><ValueView value={1234567} /></div>
      <div id="flow"><GovFlow ai="AI EXTRACTS" human="HUMAN CONFIRMS" modelDrafted /></div>
      <div id="split"><GovSplit advisoryLabel="Advisory" advisory={<span>band B</span>} authLabel="Grade" auth={<span>BBB</span>} modelDrafted /></div>
      <a id="fwd" href="#/deals">Open the pipeline <Fwd /></a>
      <div id="table"><DataTable rows={ROWS} columns={COLS} rowKey={(r) => r.reference} /></div>
    </div>
  );
}

const CTX = {
  actor: "a.user", roles: ["RM"], notify: () => {}, nav: () => {}, aiEnabled: {}, view: "harness",
  focusSeq: 0, setDeal: () => {}, setCounterparty: () => {}, setFilter: () => {}, consumeFocus: () => {},
  refreshAi: async () => {}, recentDeals: [], registerDealBar: () => () => {}, dealBarMounted: false,
} as unknown as AppCtx;

async function boot() {
  setAuthToken("tok-i18n");
  if (lang !== "none") {
    sessionStorage.setItem("helix.actor", "a.user");
    await loadI18n(true);
    await applyUserLanguage("a.user");
  }
  ReactDOM.createRoot(document.getElementById("root")!).render(
    <QueryClientProvider client={queryClient}><AppContext.Provider value={CTX}><Scene /></AppContext.Provider></QueryClientProvider>,
  );
  w.__ready = true;
}
void boot();
