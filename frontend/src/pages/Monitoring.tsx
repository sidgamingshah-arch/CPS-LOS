import { useEffect, useState } from "react";
import { cad, fmt, mer } from "../api";
import { useApp } from "../app-context";
import { sodReason } from "../authz";
import {
  type AsyncResult, AsyncState, Badge, Button, Card, type Col, DataTable, EmptyState, ErrorState, GateButton, HumanBadge, NavLink,
  Notice, PageHeader, RefusalNotice, RequireDeal, Stat, StatGrid, StatusChip, SubjectLink, Tabs, useAction, useAsync,
  useCanOpen, useDeals, useFocus, formatScalar, humanizeKey,
} from "../ui";

/**
 * Deferrals & Conditions (MER — Monitoring of Exceptions & Renewals): deferred documents, conditions
 * subsequent and recurring renewals. Build the register from a completed CAD case, then work it:
 * the owner submits evidence (DMS feed), a DIFFERENT person verifies (verifier ≠ submitter) or a
 * person other than the owner waives (waiver ≠ owner); the sweep ages past-due items.
 */

const CLOSED = new Set(["CLEARED", "WAIVED"]);

const items = (n: number) => `${n} item${n === 1 ? "" : "s"}`;
/**
 * The sweep's result (MerService.sweep → {markedOverdue, markedEscalated}) as a sentence:
 * "Register swept: 3 items marked overdue, 1 escalated". Any other count the server adds reads with a
 * humanised label, never as a raw key dump.
 */
function sweepSentence(r: any): string {
  if (!r || typeof r !== "object") return "Register swept";
  const parts: string[] = [];
  const overdue = Number(r.markedOverdue);
  const escalated = Number(r.markedEscalated);
  if (Number.isFinite(overdue)) parts.push(`${items(overdue)} marked overdue`);
  if (Number.isFinite(escalated)) parts.push(`${Number.isFinite(overdue) ? escalated : items(escalated)} escalated`);
  for (const [k, v] of Object.entries(r)) {
    if (k === "markedOverdue" || k === "markedEscalated" || v == null || typeof v === "object") continue;
    parts.push(`${humanizeKey(k).toLowerCase()} ${formatScalar(v, k)}`);
  }
  if (parts.length === 0) return "Register swept";
  if (overdue === 0 && escalated === 0 && parts.length === 2) return "Register swept: nothing was overdue or due for escalation";
  return `Register swept: ${parts.join(", ")}`;
}

export default function Monitoring() {
  const ctx = useApp();
  const act = useAction();
  const [tab, setTab] = useState<"deal" | "book">("deal");
  const [focusItem, setFocusItem] = useState<string | undefined>();
  useFocus("item", (id) => setFocusItem(id));
  const book = useAsync(() => mer.inbox(), []);
  const reloadAll = () => book.reload();

  const reminders = () => act.run(() => mer.sendReminders(30, ctx.actor), {
    confirm: {
      title: "Send MER reminders",
      body: "Sends a reminder to the owner of every open item due in the next 30 days, across the whole book.",
      confirmLabel: "Send reminders",
    },
    // MerController answers {remindersSent: n} (the old read of r.sent never matched it, so no count showed).
    success: (r: any) => { const n = r?.remindersSent ?? r?.sent; return n != null ? `Reminders dispatched: ${Number(n)} reminder${Number(n) === 1 ? "" : "s"} sent` : "Reminders dispatched"; },
  });
  const sweep = () => act.run(() => mer.sweep(ctx.actor), {
    confirm: {
      title: "Run the MER escalation sweep",
      body: "Ages every past-due item in the book to OVERDUE, and escalates items overdue past their escalation window.",
      confirmLabel: "Run sweep",
    },
    success: (r: any) => sweepSentence(r),
    reload: reloadAll,
  });

  // Focus on item:<id>: a record of another deal moves the active deal first, then is selected.
  // An item whose reference is not a deal on the pipeline is selected in the whole-book register
  // instead, so the active deal is never re-pointed at something that is not a deal.
  const { deals, loading: dealsLoading } = useDeals();
  const focusRow = focusItem ? (book.data ?? []).find((m: any) => String(m.id) === focusItem) : undefined;
  useEffect(() => {
    if (!focusRow || dealsLoading) return;
    const owner = focusRow.applicationReference as string | undefined;
    if (!owner || !deals.some((d) => d.reference === owner)) { setTab("book"); return; }
    setTab("deal");
    if (owner !== ctx.ref) ctx.setDeal(owner);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [focusRow?.id, dealsLoading]);

  return (
    <div className="stack">
      <PageHeader lanes={["human", "det"]} context="deal"
        actions={<>
          <Button kind="ghost" onClick={reminders} busy={act.busy}>Send reminders</Button>
          <Button kind="ghost" onClick={sweep} busy={act.busy}>Run sweep</Button>
        </>} />
      {act.refusal && <RefusalNotice message={act.refusal} />}
      <Tabs tabs={[{ key: "deal", label: "This deal" }, { key: "book", label: "Whole book" }]} active={tab}
        onChange={(k) => setTab(k as "deal" | "book")} />
      {tab === "deal" ? (
        <RequireDeal sub="Choose a deal in the Deal picker above to see its MER register, or open Whole book.">
          {(ref) => <DealRegister dealRef={ref} focusItem={focusItem} bookLoaded={!!book.data} focusInBook={!!focusRow} onChanged={reloadAll} />}
        </RequireDeal>
      ) : (
        <BookRegister q={book} focusItem={focusItem} />
      )}
      <MerLinks />
    </div>
  );
}

function MerLinks() {
  const srm = useCanOpen("srm");
  const exc = useCanOpen("exceptions");
  if (!srm && !exc) return null;
  return (
    <div className="row small muted">
      {srm && <span>Annual reviews and renewals run in <NavLink to="srm">Reviews & Renewals (SRM)</NavLink>.</span>}
      {exc && <span>Every open MER item also rolls up in <NavLink to="exceptions">Exceptions & Reminders</NavLink>.</span>}
    </div>
  );
}

function Summary({ reference }: { reference?: string }) {
  const summary = useAsync(() => mer.summary(reference), [reference]);
  if (summary.error) return <ErrorState what="the MER summary" error={summary.error} status={summary.errorStatus} onRetry={summary.reload} />;
  const s = summary.data;
  const bs = s?.byStatus ?? {};
  return (
    <StatGrid>
      <Stat label="Open" value={s ? (bs.OPEN || 0) + (bs.SUBMITTED || 0) : "—"} />
      <Stat label="Overdue / escalated" value={s ? s.overdue || 0 : "—"} tone={s?.overdue ? "bad" : undefined} />
      <Stat label="Due soon" value={s ? s.dueSoon || 0 : "—"} tone={s?.dueSoon ? "warn" : undefined} />
      <Stat label="Total" value={s ? s.total ?? 0 : "—"} />
    </StatGrid>
  );
}

function DealRegister({ dealRef, focusItem, bookLoaded, focusInBook, onChanged }: {
  dealRef: string; focusItem?: string; bookLoaded: boolean; focusInBook: boolean; onChanged: () => void;
}) {
  const register = useAsync(() => mer.forApp(dealRef), [dealRef]);
  const reload = () => { register.reload(); onChanged(); };
  const inDeal = focusItem ? (register.data ?? []).some((m: any) => String(m.id) === focusItem) : false;
  const missing = !!focusItem && !!register.data && bookLoaded && !inDeal && !focusInBook;
  return (
    <>
      <Summary reference={dealRef} />
      <Card title={`MER register · ${dealRef}`}
        sub="Deferred documents, conditions subsequent and recurring renewals (insurance · valuation · annual review)."
        right={<div className="row"><HumanBadge label="SoD · VERIFIER ≠ SUBMITTER" /><HumanBadge label="SoD · WAIVER ≠ OWNER" /></div>}>
        {missing && <Notice kind="warn">Record {focusItem} not found in this deal&apos;s register or the open inbox.</Notice>}
        <AsyncState q={register} what={`the MER register for ${dealRef}`} isEmpty={(d) => d.length === 0}
          empty={{ title: "No monitoring items for this deal yet", sub: "Build the register from the deal's completed CAD case below, or complete CAD first.",
            action: <NavLink to="cad" kind="chip">Open CAD →</NavLink> }}>
          {(rows) => <RegisterTable id="mer-deal" rows={rows} focusItem={focusItem} reload={reload} showDeal={false} />}
        </AsyncState>
      </Card>
      <BuildRegister dealRef={dealRef} onBuilt={reload} />
    </>
  );
}

function BookRegister({ q, focusItem }: { q: AsyncResult<any[]>; focusItem?: string }) {
  return (
    <>
      <Summary />
      <Card title="Active register · whole book" sub="Open, submitted, overdue and escalated items across every deal."
        right={<div className="row"><HumanBadge label="SoD · VERIFIER ≠ SUBMITTER" /><HumanBadge label="SoD · WAIVER ≠ OWNER" /></div>}>
        <AsyncState q={q} what="the MER inbox" isEmpty={(d) => d.length === 0}
          empty={{ title: "No open monitoring items in the book", sub: "Registers are built from completed CAD cases.",
            action: <NavLink to="cad" kind="chip">Open CAD →</NavLink> }}>
          {(rows) => <RegisterTable id="mer-book" rows={rows} focusItem={focusItem} reload={q.reload} showDeal />}
        </AsyncState>
      </Card>
    </>
  );
}

function RegisterTable({ id, rows, focusItem, reload, showDeal }: {
  id: string; rows: any[]; focusItem?: string; reload: () => void; showDeal: boolean;
}) {
  const cols: Col<any>[] = [
    { key: "dueDate", header: "Due", nowrap: true, render: (m) => <>{fmt.date(m.dueDate)}{m.recurring && <span title={`recurring · ${m.renewalFrequency ?? ""}`}> ↻</span>}</>, value: (m) => m.dueDate ?? "" },
    { key: "description", header: "Item", render: (m) => (
      <div>
        <div>{m.description}</div>
        <div className="row gap-6 mt-4 small">
          <Badge kind="info">{m.itemType}</Badge>
          <StatusChip status={m.criticality} />
          {m.cycleCount > 0 && <span className="muted">cycle {m.cycleCount}</span>}
        </div>
      </div>
    ), value: (m) => m.description ?? "" },
    ...(showDeal ? [{ key: "applicationReference", header: "Deal", nowrap: true,
      render: (m: any) => <SubjectLink type="Application" id={m.applicationReference} />,
      value: (m: any) => m.applicationReference ?? "" } as Col<any>] : []),
    { key: "counterpartyName", header: "Counterparty", render: (m) => (
      <div>
        <div>{m.counterpartyName ?? "—"}</div>
        <NavLink to="customer360" deal={m.applicationReference}>Customer-360</NavLink>
      </div>
    ), value: (m) => m.counterpartyName ?? "" },
    { key: "cadCaseId", header: "CAD case", nowrap: true, render: (m) => (m.cadCaseId
      ? <SubjectLink type="CadCase" id={m.cadCaseId} deal={m.applicationReference} label={`#${m.cadCaseId}`} />
      : <span className="muted">manual</span>), value: (m) => m.cadCaseId ?? 0 },
    { key: "owner", header: "Owner", nowrap: true },
    { key: "docRef", header: "DMS ref", nowrap: true, render: (m) => (m.docRef ? <span className="ref">{m.docRef}</span> : "—"), value: (m) => m.docRef ?? "" },
    { key: "status", header: "Status", render: (m) => <StatusChip status={m.status} />, value: (m) => m.status ?? "" },
    { key: "actions", header: "Actions", sortable: false, filterable: false, csv: false, render: (m) => <RowActions m={m} reload={reload} /> },
  ];
  return (
    <DataTable id={id} columns={cols} rows={rows} rowKey={(m) => String(m.id)} initialSort={{ key: "dueDate", dir: "asc" }}
      rowClassName={(m) => (focusItem && String(m.id) === focusItem ? "is-selected" : undefined)} />
  );
}

function RowActions({ m, reload }: { m: any; reload: () => void }) {
  const ctx = useApp();
  const act = useAction();
  if (CLOSED.has(m.status)) {
    return <span className="small muted">{m.clearedBy ? `by ${m.clearedBy}` : "closed"}</span>;
  }
  if (m.status === "SUBMITTED") {
    const reason = sodReason(ctx.actor, { maker: m.submittedBy, rule: "VERIFIER ≠ SUBMITTER", makerRole: "submitter" });
    const verify = (approve: boolean) => act.run(
      (v) => mer.verify(m.id, { approve, comment: String(v?.comment ?? "").trim() || null }, ctx.actor),
      {
        confirm: approve ? {
          title: `Verify "${m.description}"`,
          body: <>Evidence <span className="ref">{m.docRef}</span> submitted by {m.submittedBy}. Verifying clears the item{m.recurring ? " and opens the next cycle" : ""}.</>,
          confirmLabel: "Verify",
          fields: [{ name: "comment", label: "Note (optional)", kind: "textarea" }],
        } : {
          title: `Return "${m.description}" to the owner`, tone: "danger", confirmLabel: "Return",
          body: "The item goes back to OPEN; the owner must submit evidence again.",
          fields: [{ name: "comment", label: "Reason", kind: "textarea", required: true }],
        },
        success: approve ? "Verified" : "Returned to the owner",
        reload,
      });
    return (
      <div>
        <div className="row nowrap">
          <GateButton size="sm" kind="subtle" allowed={!reason} reason={null} busy={act.busy} onClick={() => verify(true)}>Verify</GateButton>
          <GateButton size="sm" kind="subtle" allowed={!reason} reason={null} busy={act.busy} onClick={() => verify(false)}>Return</GateButton>
        </div>
        {reason && <div className="gate-reason mt-4">{reason}</div>}
        {act.refusal && <RefusalNotice message={act.refusal} rule="VERIFIER ≠ SUBMITTER" />}
      </div>
    );
  }
  // OPEN / OVERDUE / ESCALATED
  const waiveReason = sodReason(ctx.actor, { maker: m.owner, rule: "WAIVER ≠ OWNER", makerRole: "owner" });
  const submit = () => act.run(
    (v) => mer.submit(m.id, { docRef: String(v!.docRef).trim(), comment: String(v?.comment ?? "").trim() || null }, ctx.actor),
    {
      confirm: {
        title: `Submit evidence for "${m.description}"`,
        body: "The DMS reference of the document that satisfies the item. It is fed to the DMS; a different person verifies it.",
        confirmLabel: "Submit",
        fields: [
          { name: "docRef", label: "DMS document reference", required: true, placeholder: "e.g. DMS-2026-000123" },
          { name: "comment", label: "Note (optional)", kind: "textarea" },
        ],
      },
      success: "Submitted (DMS-fed)",
      reload,
    });
  const waive = () => act.run(
    (v) => mer.waive(m.id, { reason: String(v!.reason).trim() }, ctx.actor),
    {
      confirm: {
        title: `Waive "${m.description}"`, tone: "danger", confirmLabel: "Waive",
        body: <>Closes the item without a document. The owner ({m.owner}) cannot waive it.</>,
        fields: [{ name: "reason", label: "Waiver reason", kind: "textarea", required: true }],
      },
      success: "Waived",
      reload,
    });
  return (
    <div>
      <div className="row nowrap">
        <Button size="sm" kind="subtle" onClick={submit} busy={act.busy}>Submit…</Button>
        <GateButton size="sm" kind="danger" allowed={!waiveReason} reason={null} busy={act.busy} onClick={waive}>Waive…</GateButton>
      </div>
      {waiveReason && <div className="gate-reason mt-4">{waiveReason}</div>}
      {act.refusal && <RefusalNotice message={act.refusal} rule="WAIVER ≠ OWNER" />}
    </div>
  );
}

function BuildRegister({ dealRef, onBuilt }: { dealRef: string; onBuilt: () => void }) {
  const ctx = useApp();
  const act = useAction();
  const cases = useAsync(() => cad.inbox(), []);
  const buildable = (cases.data ?? []).filter((c: any) => c.applicationRef === dealRef && ["COMPLETED", "LIMIT_RELEASED"].includes(c.status));
  const build = (c: any) => act.run(
    (v) => mer.generateFromCad(c.id, String(v!.owner).trim(), ctx.actor),
    {
      confirm: {
        title: `Build the MER register from CAD case #${c.id}`,
        body: "Creates the deferred-document, condition-subsequent and renewal items the CAD case left open.",
        confirmLabel: "Build register",
        fields: [{ name: "owner", label: "Accountable owner", required: true, initial: ctx.actor,
          hint: "The RM or officer who submits the evidence for these items." }],
      },
      success: (built: any[]) => `Built ${built?.length ?? 0} monitoring item(s) for ${c.applicationRef}`,
      reload: () => { cases.reload(); onBuilt(); },
    });
  return (
    <Card title="Build the register from CAD" sub="A completed CAD case seeds the deal's MER items.">
      {act.refusal && <RefusalNotice message={act.refusal} />}
      {cases.error ? <ErrorState what="CAD cases" error={cases.error} status={cases.errorStatus} onRetry={cases.reload} />
        : cases.loading && !cases.data ? <div className="muted small">Loading CAD cases…</div>
        : buildable.length === 0 ? (
          <EmptyState glyph="◔" title="No completed CAD case for this deal"
            sub="The register is built once CAD completes." action={<NavLink to="cad" kind="chip">Open CAD →</NavLink>} />
        ) : (
          <div className="row">
            {buildable.map((c: any) => (
              <Button key={c.id} kind="ghost" onClick={() => build(c)} busy={act.busy}>Build from CAD case #{c.id} · {String(c.status).replace(/_/g, " ")}</Button>
            ))}
          </div>
        )}
    </Card>
  );
}
