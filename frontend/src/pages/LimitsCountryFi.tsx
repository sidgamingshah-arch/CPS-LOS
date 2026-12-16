import React, { useMemo, useState } from "react";
import { fmt, limits as L } from "../api";
import { useApp } from "../app-context";
import { sodReason } from "../authz";
import { useCodes } from "../code-values";
import {
  AsyncState, Button, Card, CodeSelect, type Col, DataTable, DeterministicBadge, EmptyState, Field, GateButton,
  HumanBadge, KeyValue, NavLink, Notice, Panel, RefusalNotice, Select, Stat, StatGrid, StatusChip, SubjectLink,
  useAction, useAsync, useCanOpen, useCounterparty,
} from "../ui";

/**
 * Country limits, department limits and the FI-transaction maker-checker (contract §12 Limits).
 * The three tabs Limits hosts beside the tree. Every figure is quoted from limit-service as it
 * stands (DETERMINISTIC · OF RECORD); the only computation in the browser is formatting.
 */

const money = (v: number | null | undefined, ccy?: string | null) => (v == null ? "—" : fmt.money(v, ccy ?? ""));

function useCurrencyOptions() {
  const codes = useCodes("CURRENCY");
  return useMemo(() => codes.map((c) => ({ code: c.code, label: `${c.code} · ${c.label}` })), [codes]);
}

function positive(v: string | boolean): string | null {
  const n = Number(v);
  if (String(v).trim() === "" || !Number.isFinite(n)) return "Enter a number";
  return n > 0 ? null : "Must be greater than zero";
}
function nonNegative(v: string | boolean): string | null {
  if (String(v).trim() === "") return null;
  const n = Number(v);
  return Number.isFinite(n) && n >= 0 ? null : "Must be zero or more";
}

/* ------------------------------------------------------------------ country limits */

export function CountryLimitsTab({ country, onCountry }: { country?: string; onCountry: (c?: string) => void }) {
  const ctx = useApp();
  const act = useAction();
  const currencies = useCurrencyOptions();
  const countryCodes = useCodes("COUNTRY");
  const list = useAsync(() => L.countries(), []);
  const known = (list.data ?? []).some((c: any) => c.country === country);

  const upsert = (existing?: any) => act.run(
    (v) => L.upsertCountry({
      country: existing ? existing.country : String(v!.country),
      overallLimit: Number(v!.overallLimit),
      currency: String(v!.currency),
      externalRating: String(v!.externalRating ?? "").trim() || null,
    }, ctx.actor),
    {
      confirm: {
        title: existing ? `Change the country limit for ${existing.country}` : "New country limit",
        body: existing
          ? <>The overall limit of record for <span className="ref">{existing.country}</span> is {money(existing.overallLimit, existing.currency)}. The change is recorded in the audit trail under your name.</>
          : <>Sets the overall country limit of record. Department limits are allocated beneath it.</>,
        confirmLabel: existing ? "Change limit" : "Create limit",
        fields: [
          ...(existing ? [] : [{
            name: "country", label: "Country", kind: "select" as const, required: true,
            options: countryCodes.map((c) => ({ code: c.code, label: `${c.code} · ${c.label}` })),
          }]),
          { name: "overallLimit", label: "Overall limit", kind: "number", required: true, validate: positive,
            hint: existing ? `Currently ${money(existing.overallLimit, existing.currency)}` : undefined },
          { name: "currency", label: "Currency", kind: "select", required: true, options: currencies,
            initial: existing?.currency ?? undefined },
          { name: "externalRating", label: "External rating (lowest agency)", initial: existing?.externalRating ?? "",
            placeholder: "e.g. BBB" },
        ],
      },
      success: (r: any) => `Country limit ${r.country} · ${money(r.overallLimit, r.currency)}`,
      reload: list.reload,
      onDone: (r: any) => onCountry(r.country),
    });

  const cols: Col<any>[] = [
    { key: "country", header: "Country", nowrap: true, render: (c) => <span className="ref">{c.country}</span> },
    { key: "overallLimit", header: "Overall limit", align: "right", nowrap: true, render: (c) => money(c.overallLimit, c.currency), value: (c) => c.overallLimit ?? 0 },
    { key: "outstanding", header: "Outstanding", align: "right", nowrap: true, render: (c) => money(c.outstanding, c.currency), value: (c) => c.outstanding ?? 0 },
    { key: "currency", header: "Ccy", nowrap: true },
    { key: "externalRating", header: "External rating", render: (c) => c.externalRating ?? "—" },
    { key: "status", header: "Status", render: (c) => <StatusChip status={c.status} />, value: (c) => c.status ?? "" },
    { key: "updatedAt", header: "Updated", nowrap: true, render: (c) => fmt.dateTime(c.updatedAt), value: (c) => c.updatedAt ?? "" },
  ];

  return (
    <>
      <Card title="Country limits" sub="Overall country caps of record. Select a country to see its department allocation."
        right={<DeterministicBadge label="OF RECORD" />}>
        {act.refusal && <RefusalNotice message={act.refusal} />}
        <AsyncState q={list} what="country limits" isEmpty={(d) => d.length === 0}
          empty={{ title: "No country limits yet", sub: "Create the first overall country cap.",
            action: <Button kind="ghost" onClick={() => upsert()}>+ New country limit</Button> }}>
          {(rows) => (
            <DataTable id="limits-countries" columns={cols} rows={rows} rowKey={(c) => String(c.country)}
              onRowClick={(c) => onCountry(c.country)}
              rowClassName={(c) => (c.country === country ? "is-selected" : undefined)}
              toolbarRight={<Button kind="ghost" size="sm" onClick={() => upsert()}>+ New country limit</Button>} />
          )}
        </AsyncState>
      </Card>
      {country && list.data && !known && (
        <Notice kind="warn">Record {country} not found — there is no country limit for <span className="ref">{country}</span>.</Notice>
      )}
      {country && known && <CountryDetail country={country} onEdit={(c) => upsert(c)} reloadKey={list.data} />}
    </>
  );
}

function CountryDetail({ country, onEdit, reloadKey }: { country: string; onEdit: (c: any) => void; reloadKey: unknown }) {
  const view = useAsync(() => L.countryView(country), [country, reloadKey]);
  const canIcr = useCanOpen("icrcountry");
  return (
    <Card title={`Country limit · ${country}`} right={<DeterministicBadge label="OF RECORD" />}>
      <AsyncState q={view} what={`country limit ${country}`} notFoundIsEmpty
        empty={{ title: `No country limit for ${country}` }}>
        {(v: any) => (
          <div className="stack">
            <StatGrid>
              <Stat label="Overall limit" value={money(v.overallLimit, v.currency)} />
              <Stat label="Outstanding" value={money(v.outstanding, v.currency)} />
              <Stat label="Available" value={money(v.available, v.currency)} />
              <Stat label="Departments allocated" value={money(v.departmentsAllocated, v.currency)} />
              <Stat label="Departments gross OSUC" value={money(v.departmentsGrossOsuc, v.currency)} />
            </StatGrid>
            <KeyValue items={[
              ["Status", <StatusChip key="s" status={v.status} />],
              ["External rating", v.externalRating ?? "—"],
              ["Currency", v.currency],
              ...(canIcr ? [["FI review", <NavLink key="icr" to="icrcountry" kind="chip">Country FI Review (ICR) →</NavLink>] as [React.ReactNode, React.ReactNode]] : []),
            ]} />
            <div className="row">
              <Button kind="ghost" onClick={() => onEdit({ country, overallLimit: v.overallLimit, currency: v.currency, externalRating: v.externalRating })}>
                Change country limit…
              </Button>
            </div>
            <Panel title="Department allocation">
              <DepartmentTable rows={v.departments ?? []} />
            </Panel>
          </div>
        )}
      </AsyncState>
    </Card>
  );
}

function DepartmentTable({ rows }: { rows: any[] }) {
  const cols: Col<any>[] = [
    { key: "department", header: "Department", nowrap: true, render: (d) => <b>{d.department}</b> },
    { key: "limit", header: "Limit", align: "right", nowrap: true, render: (d) => money(d.limit, d.currency), value: (d) => d.limit ?? 0 },
    { key: "grossOsuc", header: "Gross OSUC", align: "right", nowrap: true, render: (d) => money(d.grossOsuc, d.currency), value: (d) => d.grossOsuc ?? 0 },
    { key: "indirectRisk", header: "Indirect risk", align: "right", nowrap: true, render: (d) => money(d.indirectRisk, d.currency), value: (d) => d.indirectRisk ?? 0 },
    { key: "sellDown", header: "Sell-down", align: "right", nowrap: true, render: (d) => money(d.sellDown, d.currency), value: (d) => d.sellDown ?? 0 },
    { key: "cashCollateral", header: "Cash collateral", align: "right", nowrap: true, render: (d) => money(d.cashCollateral, d.currency), value: (d) => d.cashCollateral ?? 0 },
    { key: "status", header: "Status", render: (d) => <StatusChip status={d.status} />, value: (d) => d.status ?? "" },
  ];
  if (rows.length === 0) return <EmptyState glyph="◔" title="No department limits under this country yet" />;
  return <DataTable minimal id="limits-departments" columns={cols} rows={rows} rowKey={(d) => String(d.id ?? d.department)} />;
}

/* ------------------------------------------------------------------ department limits */

export function DepartmentLimitsTab({ country, onCountry }: { country?: string; onCountry: (c?: string) => void }) {
  const ctx = useApp();
  const act = useAction();
  const currencies = useCurrencyOptions();
  const list = useAsync(() => L.countries(), []);
  const view = useAsync(() => (country ? L.countryView(country) : Promise.resolve(null)), [country]);

  const setDept = (v: any, existing?: any) => act.run(
    (input) => L.upsertDept({
      country: v.country,
      department: existing ? existing.department : String(input!.department).trim().toUpperCase(),
      limit: Number(input!.limit),
      currency: String(input!.currency),
      // Blank keeps what is recorded (none on a new line) — it never silently zeroes an existing figure.
      cashCollateral: String(input!.cashCollateral ?? "").trim() === ""
        ? Number(existing?.cashCollateral ?? 0) : Number(input!.cashCollateral),
    }, ctx.actor),
    {
      confirm: {
        title: existing ? `Change the ${existing.department} limit in ${v.country}` : `New department limit in ${v.country}`,
        body: <>Country cap {money(v.overallLimit, v.currency)}; departments already allocated {money(v.departmentsAllocated, v.currency)}. limit-service refuses a total above the country cap.</>,
        confirmLabel: existing ? "Change limit" : "Create limit",
        fields: [
          ...(existing ? [] : [{ name: "department", label: "Department", required: true, placeholder: "e.g. FI, CORPORATE",
            validate: (x: string | boolean) => (/^[A-Za-z_]{2,}$/.test(String(x).trim()) ? null : "Letters and underscores only") }]),
          { name: "limit", label: "Department limit", kind: "number", required: true, validate: positive,
            hint: existing ? `Currently ${money(existing.limit, existing.currency)}` : undefined },
          { name: "currency", label: "Currency", kind: "select", required: true, options: currencies,
            initial: existing?.currency ?? v.currency ?? undefined },
          { name: "cashCollateral", label: "Cash collateral", kind: "number", validate: nonNegative,
            hint: existing ? `Currently ${money(existing.cashCollateral, existing.currency)} — leave blank to keep it` : "Leave blank for none" },
        ],
      },
      success: (r: any) => `Department limit ${r.country} · ${r.department} · ${money(r.limit, r.currency)}`,
      reload: view.reload,
    });

  const options = (list.data ?? []).map((c: any) => ({ code: c.country, label: `${c.country} · ${money(c.overallLimit, c.currency)}` }));
  return (
    <Card title="Department limits" sub="Department allocations beneath a country cap. The FI department carries FI transactions."
      right={<DeterministicBadge label="OF RECORD" />}>
      <div className="stack">
        {act.refusal && <RefusalNotice message={act.refusal} />}
        <div className="form-grid">
          <Field label="Country">
            <Select value={country ?? ""} onChange={(c) => onCountry(c || undefined)} options={options}
              placeholder={list.loading ? "Loading countries…" : "Select a country"} autoSingle={false} />
          </Field>
        </div>
        {list.error && <Notice kind="err" title="Couldn't load country limits">{list.error}</Notice>}
        {!country ? (
          <EmptyState glyph="◔" title="Pick a country" sub="Department limits sit under a country limit of record." />
        ) : (
          <AsyncState q={view} what={`department limits in ${country}`} notFoundIsEmpty
            empty={{ title: `No country limit for ${country}`, sub: "Create the country limit first on the Country limits tab." }}>
            {(v: any) => (
              <div className="stack">
                <DepartmentEditor v={v} onSet={setDept} />
              </div>
            )}
          </AsyncState>
        )}
      </div>
    </Card>
  );
}

function DepartmentEditor({ v, onSet }: { v: any; onSet: (v: any, existing?: any) => void }) {
  const rows: any[] = v.departments ?? [];
  const cols: Col<any>[] = [
    { key: "department", header: "Department", nowrap: true, render: (d) => <b>{d.department}</b> },
    { key: "limit", header: "Limit", align: "right", nowrap: true, render: (d) => money(d.limit, d.currency), value: (d) => d.limit ?? 0 },
    { key: "grossOsuc", header: "Gross OSUC", align: "right", nowrap: true, render: (d) => money(d.grossOsuc, d.currency), value: (d) => d.grossOsuc ?? 0 },
    { key: "cashCollateral", header: "Cash collateral", align: "right", nowrap: true, render: (d) => money(d.cashCollateral, d.currency), value: (d) => d.cashCollateral ?? 0 },
    { key: "status", header: "Status", render: (d) => <StatusChip status={d.status} />, value: (d) => d.status ?? "" },
    { key: "edit", header: "", sortable: false, filterable: false, csv: false,
      render: (d) => <Button kind="subtle" size="sm" onClick={() => onSet(v, d)}>Change…</Button> },
  ];
  return (
    <>
      <KeyValue items={[
        ["Country cap", money(v.overallLimit, v.currency)],
        ["Departments allocated", money(v.departmentsAllocated, v.currency)],
        ["Departments gross OSUC", money(v.departmentsGrossOsuc, v.currency)],
      ]} />
      {rows.length === 0
        ? <EmptyState glyph="◔" title={`No department limits in ${v.country} yet`} />
        : <DataTable minimal id="limits-dept-editor" columns={cols} rows={rows} rowKey={(d) => String(d.id ?? d.department)} />}
      <div className="row">
        <Button kind="ghost" onClick={() => onSet(v)}>+ New department limit</Button>
      </div>
    </>
  );
}

/* ------------------------------------------------------------------ FI transactions */

export function FiTransactionsTab({ focusId }: { focusId?: string }) {
  const ctx = useApp();
  const act = useAction();
  const pending = useAsync(() => L.pendingFi(), []);

  const decide = (tx: any, approve: boolean) => act.run(
    (v) => L.decideFi(tx.id, {
      approve,
      approvedRate: approve && String(v?.approvedRate ?? "").trim() !== "" ? Number(v!.approvedRate) : null,
      comment: String(v?.comment ?? "").trim() || null,
    }, ctx.actor),
    {
      confirm: approve ? {
        title: `Approve FI transaction ${tx.fid}`,
        body: <>Books a UTILISE of {money(tx.amount, tx.currency)} on line <span className="ref">{tx.lineId}</span> for <span className="ref">{tx.cif}</span>.
          {tx.breachesLimit && <> This transaction <b>breaches the {tx.department} department limit</b>: approving it records an EXCEPTION APPROVED utilisation with override.</>}</>,
        confirmLabel: tx.breachesLimit ? "Approve as exception" : "Approve",
        fields: [
          { name: "approvedRate", label: "Approved rate (optional)", kind: "number", validate: nonNegative },
          { name: "comment", label: "Note (optional)", kind: "textarea" },
        ],
      } : {
        title: `Reject FI transaction ${tx.fid}`, tone: "danger", confirmLabel: "Reject",
        fields: [{ name: "comment", label: "Reason", kind: "textarea", required: true }],
      },
      success: (r: any) => `${r.fid} · ${String(r.status).replace(/_/g, " ")}`,
      reload: pending.reload,
      conflict: "This FI transaction was already decided — reload.",
    });

  const cols: Col<any>[] = [
    { key: "fid", header: "FID", nowrap: true, render: (t) => <span className="ref">{t.fid}</span> },
    { key: "cif", header: "Counterparty", nowrap: true, render: (t) => <SubjectLink type="Counterparty" id={t.cif} /> },
    { key: "country", header: "Country", nowrap: true },
    { key: "department", header: "Dept", nowrap: true },
    { key: "lineId", header: "Line", nowrap: true, render: (t) => <span className="ref">{t.lineId}</span> },
    { key: "facilityType", header: "Facility type" },
    { key: "amount", header: "Amount", align: "right", nowrap: true, render: (t) => money(t.amount, t.currency), value: (t) => t.amount ?? 0 },
    { key: "breachesLimit", header: "Dept limit", render: (t) => t.breachesLimit
      ? <StatusChip status="BREACH" label="BREACHES DEPT LIMIT" />
      : <StatusChip status="OK" label="WITHIN DEPT LIMIT" />, value: (t) => (t.breachesLimit ? 1 : 0) },
    { key: "submittedBy", header: "Submitted by", nowrap: true },
    { key: "submittedAt", header: "Submitted", nowrap: true, render: (t) => fmt.dateTime(t.submittedAt), value: (t) => t.submittedAt ?? "" },
    { key: "status", header: "Status", render: (t) => <StatusChip status={t.status} />, value: (t) => t.status ?? "" },
    { key: "decide", header: "Decision", sortable: false, filterable: false, csv: false, render: (t) => {
      const reason = sodReason(ctx.actor, { maker: t.submittedBy, rule: "APPROVER ≠ SUBMITTER", makerRole: "submitter" });
      return (
        <div className="row gap-6">
          <GateButton size="sm" allowed={!reason} reason={reason} busy={act.busy} onClick={() => decide(t, true)}>Approve</GateButton>
          <GateButton size="sm" kind="danger" allowed={!reason} reason={null} busy={act.busy} onClick={() => decide(t, false)}>Reject</GateButton>
        </div>
      );
    } },
  ];

  return (
    <>
      <Card title="FI transactions awaiting approval"
        sub="A product processor or an ops maker submits; a different named human approves or rejects. Approval books the utilisation on the line."
        right={<HumanBadge label="MAKER-CHECKER" />}>
        {act.refusal && <RefusalNotice message={act.refusal} rule="APPROVER ≠ SUBMITTER" />}
        <AsyncState q={pending} what="pending FI transactions" isEmpty={(d) => d.length === 0}
          empty={{ title: "No FI transactions awaiting approval", sub: "Submit one below; a different person decides it." }}>
          {(rows) => (
            <>
              {focusId && !rows.some((t: any) => String(t.id) === focusId || t.fid === focusId) && (
                <Notice kind="warn">Record {focusId} not found among the pending FI transactions — it may already be decided.</Notice>
              )}
              <DataTable id="limits-fi-pending" columns={cols} rows={rows} rowKey={(t) => String(t.id)}
                rowClassName={(t) => (focusId && (String(t.id) === focusId || t.fid === focusId) ? "is-selected" : undefined)} />
            </>
          )}
        </AsyncState>
      </Card>
      <FiSubmitCard onSubmitted={pending.reload} />
    </>
  );
}

function FiSubmitCard({ onSubmitted }: { onSubmitted: () => void }) {
  const ctx = useApp();
  const act = useAction();
  const { cpRef, cp } = useCounterparty();
  const tree = useAsync(() => (cpRef ? L.view(cpRef) : Promise.resolve(null)), [cpRef]);
  const countries = useAsync(() => L.countries(), []);
  const [country, setCountry] = useState("");
  const [department, setDepartment] = useState("FI");
  const [lineId, setLineId] = useState("");
  const [facilityType, setFacilityType] = useState("");
  const [amount, setAmount] = useState("");
  const [currency, setCurrency] = useState("");
  const [transactionRef, setTransactionRef] = useState("");
  const [cashMargin, setCashMargin] = useState("");
  const [tried, setTried] = useState(false);

  const lines = (tree.data?.nodes ?? []).filter((n: any) => n.level > 0);
  const line = lines.find((n: any) => n.reference === lineId);
  const lineCurrency = line?.currency ?? "";
  const ccy = currency || lineCurrency;
  const amountErr = amount.trim() === "" ? "Enter the amount" : (Number(amount) > 0 ? null : "Must be greater than zero");
  const errors = {
    country: country ? null : "Pick a country",
    lineId: lineId ? null : "Pick a limit line",
    facilityType: facilityType ? null : "Pick a facility type",
    amount: amountErr,
    currency: ccy ? null : "Pick a currency",
    cashMargin: nonNegative(cashMargin),
  };
  const valid = Object.values(errors).every((e) => !e);
  const show = (k: keyof typeof errors) => (tried ? errors[k] : null);

  const submit = () => {
    setTried(true);
    if (!valid || !cpRef) return;
    act.run(() => L.submitFi({
      cif: cpRef, country, department: department.trim().toUpperCase() || "FI", lineId, facilityType,
      amount: Number(amount), currency: ccy, transactionRef: transactionRef.trim() || null,
      cashMargin: cashMargin.trim() === "" ? 0 : Number(cashMargin),
    }, ctx.actor), {
      success: (r: any) => `${r.fid} submitted for approval${r.breachesLimit ? " · breaches the department limit" : ""}`,
      onDone: () => { setAmount(""); setTransactionRef(""); setCashMargin(""); setTried(false); onSubmitted(); },
    });
  };

  return (
    <Card title="Submit an FI transaction" sub="You submit as the maker; the approver must be a different person.">
      {!cpRef ? (
        <EmptyState glyph="◔" title="Pick a counterparty" sub="Choose the FI counterparty in the picker above; its limit lines carry the transaction." />
      ) : (
        <div className="stack">
          {act.refusal && <RefusalNotice message={act.refusal} />}
          {tree.error && <Notice kind="err" title="Couldn't load the limit lines">{tree.error}</Notice>}
          {tree.data && lines.length === 0 && (
            <Notice kind="warn">{cp?.legalName ?? cpRef} has no limit lines yet — build its limit tree on the Tree tab first.</Notice>
          )}
          <div className="form-grid">
            <Field label="Counterparty (CIF)"><input value={cpRef} readOnly aria-readonly="true" /></Field>
            <Field label="Country" required error={show("country")}>
              <Select value={country} onChange={setCountry} autoSingle={false}
                placeholder={countries.loading ? "Loading…" : "Select a country"}
                options={(countries.data ?? []).map((c: any) => ({ code: c.country, label: c.country }))} />
            </Field>
            <Field label="Department" hint="The country department the transaction counts against (default FI)">
              <input value={department} onChange={(e) => setDepartment(e.target.value)} />
            </Field>
            <Field label="Limit line" required error={show("lineId")}>
              <Select value={lineId} onChange={setLineId} autoSingle={false}
                placeholder={tree.loading ? "Loading lines…" : "Select a line"}
                options={lines.map((n: any) => ({ code: n.reference, label: `${n.code} · ${n.reference} · ${n.currency}` }))} />
            </Field>
            <Field label="Facility type" required error={show("facilityType")}>
              <CodeSelect domain="FACILITY_TYPE" value={facilityType} onChange={setFacilityType} placeholder="Select a facility type" />
            </Field>
            <Field label="Amount" required error={show("amount")}>
              <input type="number" inputMode="decimal" value={amount} onChange={(e) => setAmount(e.target.value)} />
            </Field>
            <Field label="Currency" required error={show("currency")} hint={lineCurrency ? `Line currency ${lineCurrency}` : undefined}>
              <CodeSelect domain="CURRENCY" value={ccy} onChange={setCurrency} placeholder="Select a currency" applyMasterDefault={false} />
            </Field>
            <Field label="Transaction reference">
              <input value={transactionRef} onChange={(e) => setTransactionRef(e.target.value)} />
            </Field>
            <Field label="Cash margin" error={show("cashMargin")}>
              <input type="number" inputMode="decimal" value={cashMargin} onChange={(e) => setCashMargin(e.target.value)} />
            </Field>
          </div>
          <div className="row">
            <Button onClick={submit} busy={act.busy}>Submit for approval</Button>
            {tried && !valid && <span className="muted small">Complete the required fields.</span>}
          </div>
        </div>
      )}
    </Card>
  );
}
