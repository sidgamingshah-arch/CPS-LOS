import { useEffect, useMemo, useState } from "react";
import { fmt, masters, origination, perfection } from "../api";
import { useApp } from "../app-context";
import { sameActor } from "../authz";
import { ChargePostureChip } from "../governed";
import {
  AsyncState, Button, Card, DataTable, DegradedNotice, EmptyState, Field, GateButton, HumanBadge, Modal, NavLink,
  Notice, PageHeader, RefusalNotice, RequireDeal, Select, StatusChip, SubjectLink, Tabs, useAction, useAsync, useDeal,
  useFocus, type AskField,
} from "../ui";

/**
 * MOE Perfection (contract §2.4: a record-deal screen). Steps are materialised from the
 * CHECKLIST_MASTER PERFECTION_MOE row (title search → legal opinion → valuation → MOE execution →
 * MOE vetting → CERSAI filing). Each step is completed or waived by an actor who HOLDS its owner
 * role (resolved server-side from ACTOR_ROLE — the declared role is a hint the server never
 * trusts); MOE vetting is SoD-gated against the MOE-execution actor. VENDOR steps raise an
 * EXTERNAL_VENDOR RFQ through the Query module.
 */

// ui-contract: allow raw-vocab — no CODE_VALUE domain PERFECTION_SUBJECT_TYPE (backend follow-up: seed it)
const SUBJECT_TYPES = [
  { code: "COLLATERAL", label: "Collateral" },
  { code: "FACILITY", label: "Facility" },
  { code: "OBLIGOR", label: "Counterparty" },
];
const subjectLabel = (t?: string) => SUBJECT_TYPES.find((s) => s.code === t)?.label ?? t ?? "—";
const TERMINAL = ["DONE", "WAIVED"];
/** Open for the inbox (All open, contract §2.4): PerfectionCase is OPEN | IN_PROGRESS | COMPLETED | CANCELLED. */
const isOpenPerf = (c: any) => c?.status !== "COMPLETED" && c?.status !== "CANCELLED";

export default function Perfection() {
  const ctx = useApp();
  const { ref, deal } = useDeal();
  const inbox = useAsync(() => perfection.list(), []);
  const [tab, setTab] = useState<"deal" | "all">("deal");
  const [selected, setSelected] = useState<string | null>(null);
  const [opening, setOpening] = useState(false);
  const [pendingFocus, setPendingFocus] = useState<string | null>(null);
  const [focusMissing, setFocusMissing] = useState<string | null>(null);
  useFocus("case", (id) => { setPendingFocus(id); setFocusMissing(null); });
  const cases: any[] = useMemo(() => inbox.data ?? [], [inbox.data]);

  // Focus wins over auto-select (critic 12): a focused case of another deal moves the deal first.
  useEffect(() => {
    if (!pendingFocus || !inbox.data) return;
    const c = cases.find((x) => x.perfRef === pendingFocus);
    if (!c) { setFocusMissing(pendingFocus); setPendingFocus(null); return; }
    if (c.applicationRef && c.applicationRef !== ref) ctx.setDeal(c.applicationRef);
    setSelected(c.perfRef);
    setTab("deal");
    setPendingFocus(null);
  }, [pendingFocus, inbox.data, cases, ref, ctx]);

  const caseColumns = [
    { key: "perfRef", header: "Case", nowrap: true, render: (c: any) => <span className="ref">{c.perfRef}</span> },
    { key: "subjectType", header: "Subject", value: (c: any) => `${subjectLabel(c.subjectType)} ${c.subjectRef}`, render: (c: any) => <>{subjectLabel(c.subjectType)} <span className="ref">{c.subjectRef}</span></> },
    { key: "status", header: "Status", render: (c: any) => <StatusChip status={c.status} /> },
    { key: "createdBy", header: "Opened by", render: (c: any) => c.createdBy ?? "—" },
    { key: "createdAt", header: "Opened", nowrap: true, render: (c: any) => fmt.dateTime(c.createdAt) },
  ];

  return (
    <div className="grid">
      <PageHeader lanes={["human", "det"]} context="deal"
        actions={
          <GateButton allowed={!!ref} reason={ref ? null : "Pick a deal first"} onClick={() => setOpening(true)}>+ New case</GateButton>
        } />
      <Tabs active={tab} onChange={(k) => setTab(k as "deal" | "all")}
        tabs={[{ key: "deal", label: "This deal" }, { key: "all", label: `All open${inbox.data ? ` (${cases.filter(isOpenPerf).length})` : ""}` }]} />
      {focusMissing && <Notice kind="warn">Record {focusMissing} not found.</Notice>}
      {tab === "all" ? (
        <Card title="Open perfection cases" sub="Every case not yet completed or cancelled. Click a case to open it on its deal.">
          <AsyncState q={inbox} what="perfection cases" isEmpty={(d) => (d ?? []).filter(isOpenPerf).length === 0}
            empty={{ title: "No open perfection cases", sub: "Open one on a deal with + New case; closed cases stay on their deal's This deal tab." }}>
            {(rows) => (
              <DataTable<any> id="perfection-all" rows={rows.filter(isOpenPerf)} rowKey={(c) => c.perfRef}
                rowClassName={(c) => (c.perfRef === selected ? "is-selected" : undefined)}
                onRowClick={(c) => { if (c.applicationRef) ctx.setDeal(c.applicationRef); setSelected(c.perfRef); setTab("deal"); }}
                columns={[
                  { key: "applicationRef", header: "Deal", nowrap: true, render: (c: any) => (c.applicationRef ? <span className="ref">{c.applicationRef}</span> : <span className="muted">no deal</span>) },
                  ...caseColumns,
                ]} />
            )}
          </AsyncState>
        </Card>
      ) : (
        <RequireDeal>
          {(dealRef) => (
            <AsyncState q={inbox} what="perfection cases">
              {(all) => {
                const mine = (all ?? []).filter((c: any) => c.applicationRef === dealRef);
                const sel = mine.find((c: any) => c.perfRef === selected) ?? (mine.length === 1 ? mine[0] : null);
                if (mine.length === 0) {
                  return (
                    <Card>
                      <EmptyState glyph="◰" title={`No perfection case for ${dealRef}`}
                        sub="Open one to materialise the ordered MOE-perfection steps over a collateral, facility or the counterparty."
                        action={<Button kind="ghost" onClick={() => setOpening(true)}>+ New case</Button>} />
                    </Card>
                  );
                }
                return (
                  <>
                    {mine.length > 1 && (
                      <Card title="Perfection cases on this deal">
                        <DataTable<any> id="perfection-deal" minimal={mine.length <= 12} rows={mine} rowKey={(c) => c.perfRef}
                          rowClassName={(c) => (sel?.perfRef === c.perfRef ? "is-selected" : undefined)}
                          onRowClick={(c) => setSelected(c.perfRef)} columns={caseColumns} />
                      </Card>
                    )}
                    {sel
                      ? <CaseDetail key={sel.perfRef} perfRef={sel.perfRef} counterpartyRef={deal?.counterpartyRef} onChange={inbox.reload} />
                      : <Card><EmptyState glyph="◧" title="Select a case" sub="This deal has more than one perfection case — pick one above." /></Card>}
                  </>
                );
              }}
            </AsyncState>
          )}
        </RequireDeal>
      )}
      {opening && ref && (
        <NewCase dealRef={ref} deal={deal} onClose={() => setOpening(false)}
          onDone={(perfRef) => { setOpening(false); inbox.reload(); setSelected(perfRef); setTab("deal"); }} />
      )}
    </div>
  );
}

/** Open a case on the active deal; the subject is picked from the deal's own records. */
function NewCase({ dealRef, deal, onClose, onDone }: { dealRef: string; deal: any; onClose: () => void; onDone: (perfRef: string) => void }) {
  const ctx = useApp();
  const { run, busy, refusal, refusalKind } = useAction();
  const [subjectType, setSubjectType] = useState("COLLATERAL");
  const [subjectRef, setSubjectRef] = useState("");
  const cols = useAsync(() => origination.collaterals(dealRef), [dealRef]);
  const facs = useAsync(() => origination.facilities(dealRef), [dealRef]);
  const q = subjectType === "COLLATERAL" ? cols : facs;
  const options = subjectType === "COLLATERAL"
    ? (cols.data ?? []).map((c: any) => ({ code: String(c.id), label: `#${c.id} · ${c.collateralType ?? "—"} · ${c.description ?? ""}` }))
    : subjectType === "FACILITY"
      ? (facs.data ?? []).map((f: any) => ({ code: f.reference, label: `${f.reference} · ${f.facilityType ?? "—"} · ${fmt.money(f.amount, f.currency)}` }))
      : (deal?.counterpartyRef ? [{ code: String(deal.counterpartyRef), label: `${deal.counterpartyRef} · ${deal.counterpartyName ?? ""}` }] : []);
  useEffect(() => { setSubjectRef(""); }, [subjectType]);
  const submit = () => run(
    () => perfection.create({ subjectType, subjectRef: subjectRef.trim(), applicationRef: dealRef }, ctx.actor),
    {
      success: (c: any) => `Perfection case ${c?.perfectionCase?.perfRef} opened (${c?.steps?.length ?? 0} steps)`,
      onDone: (c: any) => onDone(c?.perfectionCase?.perfRef),
    },
  );
  return (
    <Modal title="New perfection case" sub={`Deal ${dealRef} — change the deal in the Deal picker`} onClose={onClose}
      footer={<>
        <Button kind="subtle" onClick={onClose}>Cancel</Button>
        <Button busy={busy} disabled={!subjectRef.trim()} onClick={submit}>Open case</Button>
      </>}>
      <div className="form-grid">
        <Field label="Subject type" required>
          <Select value={subjectType} onChange={setSubjectType} options={SUBJECT_TYPES} autoSingle={false} />
        </Field>
        <Field label={subjectLabel(subjectType)} required
          hint={subjectType === "OBLIGOR" ? "The deal's counterparty." : `The deal's ${subjectType === "COLLATERAL" ? "collateral holdings" : "facilities"}.`}>
          {subjectType !== "OBLIGOR" && q.loading && !q.data
            ? <Select value="" onChange={() => undefined} options={[]} placeholder="Loading…" disabled />
            : <Select value={subjectRef} onChange={setSubjectRef} options={options} placeholder="Select…" />}
        </Field>
      </div>
      {subjectType !== "OBLIGOR" && q.error && <DegradedNotice source="Deal records" error={q.error}>the picker cannot list them</DegradedNotice>}
      {subjectType !== "OBLIGOR" && q.data && options.length === 0 && (
        <Notice kind="warn">This deal has no {subjectType === "COLLATERAL" ? "collateral" : "facility"} recorded yet — add it on the{" "}
          <NavLink to="workspace" opts={{ focus: "section:collateral" }}>Deal Workspace</NavLink>.</Notice>
      )}
      {refusal && <RefusalNotice message={refusal} kind={refusalKind ?? undefined} />}
    </Modal>
  );
}

function CaseDetail({ perfRef, counterpartyRef, onChange }: { perfRef: string; counterpartyRef?: string; onChange: () => void }) {
  const ctx = useApp();
  const view = useAsync(() => perfection.view(perfRef), [perfRef]);
  const vendors = useAsync(() => masters.list("VENDOR_MASTER"), []);
  const { run, busy, refusal, refusalKind } = useAction();
  const reload = () => { view.reload(); onChange(); };
  const roleOptions = ctx.roles.map((r) => ({ code: r, label: r }));

  return (
    <AsyncState q={view} what={`perfection case ${perfRef}`}>
      {(d) => {
        const c = d.perfectionCase ?? {};
        const steps: any[] = d.steps ?? [];
        const exec = steps.find((s) => s.stepKey === "MOE_EXECUTION");
        const roleField = (s: any): AskField => ({
          name: "role", label: "Acting role", kind: "select", required: true,
          options: roleOptions.length > 0 ? roleOptions : [{ code: s.ownerRole, label: s.ownerRole }],
          initial: ctx.roles.includes(s.ownerRole) ? s.ownerRole : "",
          hint: `This step is owned by ${s.ownerRole}. The server checks the roles you actually hold.`,
        });
        const gate = (s: any): string | null => {
          if (ctx.roles.length > 0 && !ctx.roles.includes(s.ownerRole)) {
            return `Owned by ${s.ownerRole} — you (${ctx.actor}) hold ${ctx.roles.join(", ")}`;
          }
          if (s.stepKey === "MOE_VETTING" && sameActor(ctx.actor, exec?.completedBy)) {
            return `You (${ctx.actor}) executed the MOE — a different person must vet it (SoD · VETTER ≠ EXECUTOR)`;
          }
          return null;
        };
        const complete = (s: any) => run((input) => perfection.complete(perfRef, s.stepKey, {
          role: String(input?.role ?? ""), evidence: String(input?.evidence ?? "").trim(), notes: String(input?.notes ?? "").trim() || undefined,
        }, ctx.actor), {
          confirm: {
            title: `Complete “${s.title}”`, confirmLabel: "Complete step",
            fields: [
              roleField(s),
              { name: "evidence", label: "Evidence reference (DMS)", required: true, hint: "The DMS reference of the report, opinion or filing." },
              { name: "notes", label: "Notes (optional)", kind: "textarea" },
            ],
          },
          success: "Step completed", reload,
        });
        const waive = (s: any) => run((input) => perfection.waive(perfRef, s.stepKey, {
          role: String(input?.role ?? ""), notes: String(input?.notes ?? "").trim(),
        }, ctx.actor), {
          confirm: {
            title: `Waive “${s.title}”`, tone: "danger", confirmLabel: "Waive step",
            fields: [roleField(s), { name: "notes", label: "Reason", kind: "textarea", required: true }],
          },
          success: "Step waived", reload,
        });
        const rfq = (s: any) => run((input) => perfection.vendorRfq(perfRef, s.stepKey, {
          vendorId: String(input?.vendor ?? ""), question: String(input?.question ?? "").trim() || undefined,
        }, ctx.actor), {
          confirm: {
            title: `Vendor RFQ for “${s.title}”`, confirmLabel: "Raise RFQ",
            fields: [
              {
                name: "vendor", label: "Vendor", kind: "select", required: true,
                options: (vendors.data ?? []).map((v: any) => ({ code: v.recordKey, label: v.payload?.name ? `${v.recordKey} · ${v.payload.name}` : v.recordKey })),
              },
              { name: "question", label: "Question (optional)", kind: "textarea", hint: "Blank sends the standard request for this step." },
            ],
          },
          success: "Vendor RFQ raised", reload,
        });
        const subjectNode = c.subjectType === "COLLATERAL" && /^\d+$/.test(String(c.subjectRef ?? "")) && counterpartyRef
          ? <SubjectLink type="Collateral" id={c.subjectRef} label={`Collateral #${c.subjectRef}`} cp={counterpartyRef} deal={c.applicationRef} />
          : <>{subjectLabel(c.subjectType)} <span className="ref">{c.subjectRef}</span></>;
        return (
          <>
            <Card title={`Perfection steps · ${c.perfRef}`}
              sub={`${subjectLabel(c.subjectType)} ${c.subjectRef} · checklist ${c.checklistKey ?? "—"}${c.masterVersion != null ? ` v${c.masterVersion}` : ""}`}
              right={<StatusChip status={c.status} />}>
              <Notice kind="gate" lane="human" laneLabel="SoD · VETTER ≠ EXECUTOR">
                Each step is completed or waived by someone who holds its owner role. MOE vetting must be done by someone other
                than the MOE-execution actor. The case completes when every step is DONE or WAIVED.
              </Notice>
              <div className="row mt-8 small">
                <span>Subject {subjectNode}</span>
                {c.applicationRef && <span>Deal <SubjectLink type="Application" id={c.applicationRef} deal={c.applicationRef} /></span>}
                <NavLink to="cad">CAD · Documentation →</NavLink>
              </div>
              {vendors.error && <DegradedNotice source="Vendor master" error={vendors.error}>vendor RFQs cannot be raised</DegradedNotice>}
              <div className="mt-8">
                <DataTable<any> id="perfection-steps" minimal rows={steps} rowKey={(s) => String(s.id)}
                  initialSort={{ key: "stepOrder", dir: "asc" }}
                  columns={[
                    { key: "stepOrder", header: "#", align: "right", render: (s) => s.stepOrder + 1 },
                    {
                      key: "title", header: "Step", render: (s) => (
                        <div>
                          <div>{s.title}</div>
                          <div className="small muted">
                            <span className="ref">{s.stepKey}</span>
                            {s.vendorQueryRef && <> · vendor RFQ <SubjectLink type="Query" id={s.vendorQueryRef} /></>}
                            {s.completedBy && <> · by {s.completedBy}{s.completedAt ? ` · ${fmt.dateTime(s.completedAt)}` : ""}</>}
                            {s.evidence && <> · evidence <span className="ref">{s.evidence}</span></>}
                          </div>
                          {s.notes && <div className="small muted">{s.notes}</div>}
                          {s.stepKey === "TITLE_SEARCH" && c.applicationRef && (
                            <div className="mt-4"><ChargePostureChip reference={c.applicationRef} /></div>
                          )}
                        </div>
                      ),
                    },
                    { key: "ownerRole", header: "Owner role", render: (s) => <span className="badge info nowrap">{s.ownerRole}</span> },
                    { key: "status", header: "Status", render: (s) => <StatusChip status={s.status} /> },
                    {
                      key: "actions", header: "Actions", sortable: false, filterable: false, csv: false, render: (s) => {
                        if (TERMINAL.includes(s.status)) return null;
                        const why = gate(s);
                        const vendorStep = s.ownerRole === "VENDOR" && !s.vendorQueryRef;
                        return (
                          <div className="btnrow">
                            <GateButton kind="subtle" size="sm" allowed={!why} reason={why} busy={busy} onClick={() => complete(s)}>Complete…</GateButton>
                            <GateButton kind="subtle" size="sm" allowed={!why} busy={busy} onClick={() => waive(s)}>Waive…</GateButton>
                            {vendorStep && (
                              <GateButton kind="ghost" size="sm" busy={busy}
                                allowed={!vendors.error && (vendors.data ?? []).length > 0}
                                reason={vendors.loading ? "Loading vendors…" : "No vendor in VENDOR_MASTER"}
                                onClick={() => rfq(s)}>Vendor RFQ…</GateButton>
                            )}
                          </div>
                        );
                      },
                    },
                  ]} />
              </div>
              <div className="row mt-8">
                <HumanBadge label="NAMED HUMAN DECIDES" />
                <span className="small muted">Signed in as {ctx.actor}. A step owned by a role you do not hold is refused by the server.</span>
              </div>
              {refusal && <RefusalNotice message={refusal} kind={refusalKind ?? undefined} />}
            </Card>
          </>
        );
      }}
    </AsyncState>
  );
}
