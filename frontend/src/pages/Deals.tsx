import { useEffect, useState } from "react";
import { origination, fmt } from "../api";
import { useApp } from "../app-context";
import {
  Button, Card, CodeSelect, type Col, DataTable, EmptyState, ErrorState, Field, GateButton, Modal, NavLink, Notice,
  PageHeader, QuickCreate, Select, StatusChip, SubjectLink, humanize, reloadDeals, useAction, useCounterparties,
  useDeals, useFilter, useFocus,
} from "../ui";
import { RefusalNotice, useAsync } from "../ui";
import { mayOriginate } from "../role-scope";
import { useCodes } from "../code-values";
import { evalPolicy, useFieldPolicy } from "../field-policy";
import { PolicyField } from "../policy-field";
import { BranchPicker, useBranchLabel } from "../org-branch";
import { term } from "../nomenclature";
import { EligibilityIntakeNote } from "./EligibilityCard";

/** The counterparty a `counterparty:<ref>` filter or a `create:<ref>` focus names (reference or id). */
function findCp(cps: any[], key?: string | null): any | undefined {
  if (!key) return undefined;
  return cps.find((c) => c?.reference === key || String(c?.id) === key);
}

const cpLabel = (c: any) => [c.legalName, c.reference, c.segment, c.jurisdiction].filter(Boolean).join(" · ");

export default function Deals() {
  const ctx = useApp();
  const { deals, loading, error, errorStatus, reload } = useDeals();
  const { counterparties, loading: cpLoading, reload: reloadCps } = useCounterparties();
  const [filter, setFilter] = useFilter();
  const { run } = useAction();
  const facilities = useCodes("FACILITY_TYPE");
  const currencies = useCodes("CURRENCY");
  const purposes = useCodes("PURPOSE");
  // Theme I: the channel a deal came in through, as the CODE_VALUE/CHANNEL label (a legacy row reads Not stated).
  const channels = useCodes("CHANNEL");
  // The New-deal modal: null = closed; otherwise the counterparty it opens prefilled with ("" = none).
  const [creating, setCreating] = useState<string | null>(null);
  // Starting a deal is an originating role's act (helix-common ProtectedAction.ORIGINATE). The pipeline is also in
  // the credit / CAD / legal scopes so they can find a case; for them + New deal is a gate that says why.
  const canCreate = mayOriginate(ctx.roles);
  const createReason = canCreate ? null : "Only an originating role (RM, RM head, analyst or credit ops) can start a deal";

  const cpFilter = filter?.startsWith("counterparty:") ? filter.slice("counterparty:".length) : undefined;
  // focus=create[:<counterparty ref>] (e.g. "+ New deal for this counterparty") opens the modal,
  // prefilled with the named counterparty, else with the counterparty the filter names.
  useFocus("create", (cp) => { if (!canCreate) return; reloadCps(); setCreating(cp || cpFilter || ""); });
  useEffect(() => {
    if (ctx.focus !== "create") return;
    ctx.consumeFocus();
    if (!canCreate) return;
    reloadCps();
    setCreating(cpFilter ?? "");
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [ctx.focus, ctx.focusSeq]);
  const filterCp = findCp(counterparties, cpFilter);
  // channel:<code> (Theme I) narrows the pipeline to one source channel; channel:NOT_STATED to the rows with none.
  const channelFilter = filter?.startsWith("channel:") ? filter.slice("channel:".length) : undefined;
  // U3b: "My unit" (opt-in) lists the deals booked in the reader's org unit, read from the server's own scope.
  const unitView = filter === "unit:mine";
  const unit = useAsync(() => (unitView ? origination.inUnit(ctx.actor) : Promise.resolve(null)), [unitView, ctx.actor]);
  // useAsync keeps the last answer while a re-read is in flight: never list a previous reader's unit meanwhile.
  const listed: any[] = unitView ? (unit.loading ? [] : unit.data?.applications ?? []) : deals;
  const byCp = cpFilter
    ? listed.filter((d) => d?.counterpartyRef === cpFilter || String(d?.counterpartyId ?? "") === cpFilter
      || (filterCp && (d?.counterpartyRef === filterCp.reference || d?.counterpartyId === filterCp.id)))
    : listed;
  const rows = channelFilter
    ? byCp.filter((d) => (channelFilter === "NOT_STATED" ? !d?.sourceChannel : d?.sourceChannel === channelFilter))
    : byCp;
  const channelLabel = (code?: string | null) =>
    code ? (channels.find((x) => x.code === code)?.label || humanize(code)) : term("Not stated");

  const openNew = (cp?: string) => { reloadCps(); setCreating(cp ?? ""); };
  // A row, a new deal and a quick-created deal open the CASE where its work is: in case mode the
  // shell lands on the active stage's landing or its next action's tab (read from the case rules, the
  // jump replacing the history entry so Back returns here); in module mode, the Deal Workspace as before.
  const openDeal = (ref: string) => (ctx.openCase ? ctx.openCase(ref) : ctx.nav("workspace", ref));
  // The facility type as the bank's CODE_VALUE label (TERM_LOAN → its label); the raw code only
  // humanised when the code list does not hold it. Sort and CSV keep the code.
  const facilityLabel = (code?: string | null) =>
    (code && facilities.find((x) => x.code === code)?.label) || humanize(code);

  const cols: Col<any>[] = [
    { key: "reference", header: "Reference", nowrap: true, render: (a) => <span className="ref">{a.reference}</span> },
    { key: "counterpartyName", header: "Counterparty" },
    {
      key: "facilityType", header: "Facility",
      render: (a) => facilityLabel(a.facilityType), value: (a) => a.facilityType ?? "",
    },
    {
      key: "requestedAmount", header: "Requested amount", align: "right", nowrap: true,
      render: (a) => fmt.money(a.requestedAmount, a.currency ?? ""), value: (a) => a.requestedAmount ?? 0,
    },
    { key: "status", header: "Status", render: (a) => <StatusChip status={a.status} />, value: (a) => a.status ?? "" },
    {
      key: "sourceChannel", header: "Channel", nowrap: true,
      render: (a) => a.sourceChannel ? channelLabel(a.sourceChannel) : <span className="muted">{channelLabel(null)}</span>,
      value: (a) => channelLabel(a.sourceChannel),
    },
    {
      // §13.3 Deals → Customer-360: the row's own deal, never the active one.
      key: "c360", header: "", sortable: false, filterable: false, csv: false,
      // The row itself opens the case: keep this link's click from reaching the row.
      render: (a) => a.reference
        ? <span onClick={(e) => e.stopPropagation()}><NavLink to="customer360" deal={a.reference}>Customer-360</NavLink></span>
        : null,
    },
  ];

  const blank = { value: "", label: "Select…" };
  const quick = (
    <QuickCreate
      buttonLabel="+ Quick create"
      buttonKind="subtle"
      title="Quick-create a deal"
      sub="Fast path for a standard, unsecured deal. Use + New deal for collateral and sublimits."
      fields={[
        { name: "counterparty", label: "Counterparty", type: "select", required: true,
          options: [blank, ...counterparties.map((c: any) => ({ value: String(c.id), label: cpLabel(c) }))] },
        { name: "facilityType", label: "Facility type", type: "select", required: true,
          options: [blank, ...facilities.map((x) => ({ value: x.code, label: x.label }))] },
        { name: "requestedAmount", label: "Requested amount", type: "number", required: true },
        { name: "currency", label: "Currency", type: "select", required: true,
          options: [blank, ...currencies.map((x) => ({ value: x.code, label: x.label }))] },
        { name: "tenorMonths", label: "Tenor (months)", type: "number", required: true },
        { name: "purpose", label: "Purpose", type: "select", required: true,
          options: [blank, ...purposes.map((x) => ({ value: x.code, label: x.label }))] },
      ]}
      submitLabel="Create & open"
      onSubmit={async (v) => {
        const cp = counterparties.find((c: any) => String(c.id) === v.counterparty);
        if (!cp) throw new Error("Select a counterparty — onboard one first if the list is empty.");
        let failure: any = null;
        const app = await run(() => origination.create({
          counterpartyId: cp.id, counterpartyRef: cp.reference, counterpartyName: cp.legalName,
          jurisdiction: cp.jurisdiction, segment: cp.segment,
          facilityType: v.facilityType, requestedAmount: Number(v.requestedAmount),
          currency: v.currency, tenorMonths: Number(v.tenorMonths), purpose: v.purpose,
          collateralType: "", secured: false, collateralValue: 0,
        }, ctx.actor), { success: (a: any) => `Created ${a.reference}`, onError: (e) => { failure = e; } });
        if (!app) throw failure ?? new Error("The deal was not created");
        await reloadDeals();
        openDeal(app.reference);
      }}
    />
  );

  return (
    <div className="grid">
      <PageHeader lanes={[]}
        actions={<>
          <GateButton allowed={canCreate} reason={createReason} onClick={() => openNew(cpFilter)}>+ New deal</GateButton>
          {canCreate && quick}
          <Button kind="subtle" onClick={() => setFilter("unit:mine")}>My unit's deals</Button>
        </>} />

      {cpFilter && (
        <Notice kind="info" title={<>Showing deals for {filterCp?.legalName ?? "counterparty"}{" "}
          <SubjectLink type="Counterparty" id={filterCp?.reference ?? cpFilter} cp={filterCp?.reference ?? cpFilter}
            title="Open the counterparty profile" /></>}>
          <div className="row gap-6">
            <Button kind="subtle" size="sm" onClick={() => setFilter(undefined)}>Show all deals</Button>
            {canCreate && <Button kind="ghost" size="sm" onClick={() => openNew(cpFilter)}>+ New deal for this counterparty</Button>}
            <NavLink to="limits" withoutDeal opts={{ cp: filterCp?.reference ?? cpFilter }} kind="chip">Limits</NavLink>
          </div>
        </Notice>
      )}

      {channelFilter && (
        <Notice kind="info" title={<>Showing deals received via {channelFilter === "NOT_STATED" ? term("no stated channel") : channelLabel(channelFilter)}</>}>
          <Button kind="subtle" size="sm" onClick={() => setFilter(undefined)}>Show all deals</Button>
        </Notice>
      )}

      {unitView && (unit.error ? <RefusalNotice message={unit.error} /> : unit.data && !unit.loading ? (
        <Notice kind="info" title={<>Showing the {unit.data.count} deal{unit.data.count === 1 ? "" : "s"} booked in your unit</>}>
          <div>{unit.data.scope?.statement}</div>
          <Button kind="subtle" size="sm" onClick={() => setFilter(undefined)}>Show all deals</Button>
        </Notice>
      ) : null)}

      {unitView && unit.error ? null : !unitView && error && !loading && deals.length === 0 ? (
        <ErrorState what="the deal pipeline" error={error} status={errorStatus} onRetry={reload} />
      ) : (
        <Card>
          <DataTable
            id="deals"
            initialSort={{ key: "createdAt", dir: "desc" }}
            columns={cols}
            rows={rows}
            rowKey={(a) => a.reference}
            onRowClick={(a) => openDeal(a.reference)}
            loading={unitView ? (unit.loading || !unit.data) : loading && deals.length === 0}
            error={unitView ? null : error}
            empty={unitView ? (
              // U3b: the unit view's empty answer is about the unit, never the whole pipeline's empty copy.
              <EmptyState glyph="✦" title="No deals booked in your unit"
                sub="No deal is booked at a branch in your unit or below it."
                action={<Button kind="subtle" size="sm" onClick={() => setFilter(undefined)}>Show all deals</Button>} />
            ) : channelFilter ? (
              // Theme I: a channel filter that matches nothing says so — never the whole pipeline's empty copy.
              <EmptyState glyph="✦" title={`No deals received via ${channelFilter === "NOT_STATED" ? term("no stated channel") : channelLabel(channelFilter)}`}
                sub="No deal on the pipeline matches this channel filter."
                action={<Button kind="subtle" size="sm" onClick={() => setFilter(undefined)}>Show all deals</Button>} />
            ) : cpFilter ? (
              <EmptyState glyph="✦" title="No deals for this counterparty yet"
                sub={canCreate ? "Start one with + New deal for this counterparty." : "A deal for this counterparty appears here once its relationship team starts one."}
                action={canCreate ? <Button size="sm" onClick={() => openNew(cpFilter)}>+ New deal</Button> : undefined} />
            ) : (
              <EmptyState glyph="✦" title="No deals on the pipeline yet"
                sub={canCreate
                  ? "Start a deal with + New deal: facility, sublimits and collateral. The lifecycle takes it from intake through spreading, rating, pricing, approval and booking."
                  : "Deals appear here once a relationship team starts one. The lifecycle takes each from intake through spreading, rating, pricing, approval and booking."}
                action={canCreate ? <Button size="sm" onClick={() => openNew()}>+ New deal</Button> : undefined} />
            )}
          />
        </Card>
      )}

      {creating !== null && (
        <NewDealModal cps={counterparties} cpLoading={cpLoading} initialCp={creating}
          onClose={() => setCreating(null)}
          onCreated={(ref) => { setCreating(null); openDeal(ref); }} />
      )}
    </div>
  );
}

/** The new-deal form's own labels (FIELD_POLICY ORIGINATION_APPLICATION), for a policy-required message. */
const DEAL_LABELS: Record<string, string> = {
  facilityType: "Facility type", requestedAmount: "Requested amount", currency: "Currency", tenorMonths: "Tenor (months)",
  collateralType: "Collateral type", collateralValue: "Collateral value", purpose: "Purpose", scheme: "Scheme",
  sourceChannel: "Channel", branchCode: "Branch",
};

type DealForm = {
  facilityType: string; requestedAmount: string; currency: string; tenorMonths: string;
  purpose: string; collateralType: string; collateralValue: string; scheme: string; sourceChannel: string;
  branchCode: string;
};

/** The full New-deal form (hoisted: it no longer remounts and loses typed input on a toast). */
function NewDealModal({ cps, cpLoading, initialCp, onClose, onCreated }: {
  cps: any[]; cpLoading: boolean; initialCp: string; onClose: () => void; onCreated: (ref: string) => void;
}) {
  const ctx = useApp();
  const { run, busy } = useAction();
  const [cpId, setCpId] = useState<string>(() => {
    const cp = findCp(cps, initialCp);
    return cp ? String(cp.id) : "";
  });
  // Re-resolve the prefill once the counterparty list arrives (a deep link opens before it loads).
  const pre = findCp(cps, initialCp);
  const effectiveCp = cpId || (pre ? String(pre.id) : "");
  const [f, setF] = useState<DealForm>({
    facilityType: "", requestedAmount: "", currency: "", tenorMonths: "",
    purpose: "", collateralType: "", collateralValue: "", scheme: "", sourceChannel: "", branchCode: "",
  });
  const [errs, setErrs] = useState<Record<string, string>>({});
  // Config-driven field behaviour (FIELD_POLICY): label/help overrides + conditional
  // visibility/required, evaluated against the live form values. Empty policy ⇒ the default form.
  const specs = useFieldPolicy("ORIGINATION_APPLICATION");
  const branchLabel = useBranchLabel();
  const policy = evalPolicy(specs, f);
  const set = (patch: Partial<DealForm>) => setF((x) => ({ ...x, ...patch }));

  const validate = (): Record<string, string> => {
    const e: Record<string, string> = {};
    if (!effectiveCp) e.cp = "Select a counterparty";
    if (!f.facilityType) e.facilityType = "Select a facility type";
    const amt = Number(f.requestedAmount);
    if (!f.requestedAmount.trim() || !Number.isFinite(amt) || amt <= 0) e.requestedAmount = "Enter the requested amount";
    if (!f.currency) e.currency = "Select the deal currency";
    const ten = Number(f.tenorMonths);
    if (!f.tenorMonths.trim() || !Number.isInteger(ten) || ten <= 0) e.tenorMonths = "Enter the tenor in whole months";
    if (f.scheme.trim() && !/^[A-Za-z0-9_-]{2,80}$/.test(f.scheme.trim())) e.scheme = "2-80 letters, digits, '_' or '-'";
    if (f.collateralType && !policy.collateralValue?.hidden) {
      const cv = Number(f.collateralValue);
      if (!f.collateralValue.trim() || !Number.isFinite(cv) || cv < 0) e.collateralValue = "Enter the collateral value";
    }
    // Any further field the policy makes required (statically or by condition), shown under that field.
    for (const [field, st] of Object.entries(policy)) {
      if (!st.required || st.hidden || e[field]) continue;
      const val = (f as any)[field];
      if (val == null || String(val).trim() === "") e[field] = `${term(st.label || DEAL_LABELS[field] || field)} is required`;
    }
    return e;
  };

  const submit = async () => {
    const e = validate();
    setErrs(e);
    if (Object.keys(e).length > 0) return;
    const cp = cps.find((c) => String(c.id) === effectiveCp);
    if (!cp) { setErrs({ cp: "Select a counterparty" }); return; }
    const secured = !!f.collateralType;
    const app = await run(() => origination.create({
      counterpartyId: cp.id, counterpartyRef: cp.reference, counterpartyName: cp.legalName,
      jurisdiction: cp.jurisdiction, segment: cp.segment,
      facilityType: f.facilityType, requestedAmount: Number(f.requestedAmount), currency: f.currency,
      tenorMonths: Number(f.tenorMonths), purpose: f.purpose,
      collateralType: f.collateralType, secured,
      collateralValue: secured && f.collateralValue.trim() ? Number(f.collateralValue) : 0,
      ...(f.scheme.trim() ? { scheme: f.scheme.trim().toUpperCase() } : {}),
      ...(f.sourceChannel ? { sourceChannel: f.sourceChannel } : {}),
      ...(f.branchCode ? { branchCode: f.branchCode } : {}),
    }, ctx.actor), { success: (a: any) => `Created ${a.reference}` });
    if (app?.reference) { await reloadDeals(); onCreated(app.reference); }
  };

  return (
    <Modal wide title="+ New deal" sub="Facility, collateral and purpose. The deal opens as soon as it is created."
      onClose={onClose}
      footer={<>
        <Button kind="subtle" onClick={onClose}>Cancel</Button>
        {cps.length > 0 && <Button busy={busy} onClick={submit}>Create &amp; open</Button>}
      </>}>
      {cps.length === 0 && !cpLoading ? (
        <Notice kind="warn" title="No counterparty yet">
          Onboard a counterparty first on <NavLink to="counterparties">Counterparties</NavLink>, then start its deal here.
        </Notice>
      ) : (<>
        <div className="form-grid">
          <Field label="Counterparty" required error={errs.cp ?? null}>
            <Select value={effectiveCp} placeholder="Select a counterparty" autoSingle={false}
              onChange={(id) => {
                // The facility types on offer are the counterparty's jurisdiction's: a type chosen under another one
                // may not be offered any more, so it is cleared rather than submitted unseen.
                const was = cps.find((c) => String(c.id) === effectiveCp)?.jurisdiction;
                const now = cps.find((c) => String(c.id) === id)?.jurisdiction;
                if (was !== now) set({ facilityType: "" });
                setCpId(id);
              }}
              options={cps.map((c) => ({ code: String(c.id), label: cpLabel(c) }))} />
          </Field>
          <PolicyField policy={policy} name="facilityType" label="Facility type" required error={errs.facilityType ?? null}>
            <CodeSelect domain="FACILITY_TYPE" value={f.facilityType} placeholder="Select…"
              jurisdiction={cps.find((c) => String(c.id) === effectiveCp)?.jurisdiction}
              onChange={(v) => set({ facilityType: v })} />
          </PolicyField>
          <PolicyField policy={policy} name="requestedAmount" label="Requested amount" required error={errs.requestedAmount ?? null}>
            <input type="number" inputMode="decimal" value={f.requestedAmount}
              onChange={(e) => set({ requestedAmount: e.target.value })} />
          </PolicyField>
          <PolicyField policy={policy} name="currency" label="Currency" required error={errs.currency ?? null}>
            <CodeSelect domain="CURRENCY" value={f.currency} placeholder="Select…" onChange={(v) => set({ currency: v })} />
          </PolicyField>
          <PolicyField policy={policy} name="tenorMonths" label="Tenor (months)" required error={errs.tenorMonths ?? null}>
            <input type="number" inputMode="numeric" value={f.tenorMonths}
              onChange={(e) => set({ tenorMonths: e.target.value })} />
          </PolicyField>
          <PolicyField policy={policy} name="collateralType" label="Collateral type" error={errs.collateralType ?? null}>
            <CodeSelect domain="COLLATERAL_TYPE" value={f.collateralType} autoSingle={false}
              onChange={(v) => set({ collateralType: v })} placeholder="(unsecured)" />
          </PolicyField>
          {f.collateralType && (
            <PolicyField policy={policy} name="collateralValue" label="Collateral value" required error={errs.collateralValue ?? null}>
              <input type="number" inputMode="decimal" value={f.collateralValue}
                onChange={(e) => set({ collateralValue: e.target.value })} />
            </PolicyField>
          )}
          <PolicyField policy={policy} name="purpose" label="Purpose" error={errs.purpose ?? null}>
            <CodeSelect domain="PURPOSE" value={f.purpose} placeholder="Select…" onChange={(v) => set({ purpose: v })} />
          </PolicyField>
          <PolicyField policy={policy} name="scheme" label="Scheme" error={errs.scheme ?? null}
            hint="Optional product-programme code (e.g. a fast-track SME scheme). Eligibility and any automated policy apply only to the scheme named here.">
            <input type="text" value={f.scheme} onChange={(e) => set({ scheme: e.target.value })} />
          </PolicyField>
          <PolicyField policy={policy} name="sourceChannel" label="Channel" error={errs.sourceChannel ?? null}
            hint="How the request reached the bank. A channel's own deliveries arrive through the intake, not this form.">
            <CodeSelect domain="CHANNEL" value={f.sourceChannel} placeholder="Select…" ariaLabel={term("Channel")}
              filter={(code) => code !== "PORTAL"}
              onChange={(v) => set({ sourceChannel: v })} />
          </PolicyField>
          <PolicyField policy={policy} name="branchCode" label={branchLabel} error={errs.branchCode ?? null}
            hint="Optional: the branch the deal is booked at. Recorded on the deal; nothing routes on it yet.">
            <BranchPicker value={f.branchCode} onChange={(v) => set({ branchCode: v })} ariaLabel={term(branchLabel)} />
          </PolicyField>
        </div>
        <EligibilityIntakeNote />
      </>)}
    </Modal>
  );
}
