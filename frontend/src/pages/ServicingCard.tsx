/**
 * ServicingCard — a sanctioned deal's servicing (Theme Q): each facility's outstanding principal, its repayment
 * schedule of record and the schedule versions, plus the repayment simulator. Not a routed screen: it is a section of
 * the Deal Workspace.
 *
 * A schedule of record is proposed by one person and confirmed by ANOTHER (maker-checker, enforced by the server; the
 * buttons pre-check the proposer). Every figure is the schedule engine's own, quoted from the server; nothing here
 * computes a figure.
 */
import { useState } from "react";
import { amendments, masters, printing, servicing } from "../api";
import { useApp } from "../app-context";
import { sameActor } from "../authz";
import {
  Button, Card, type Col, DataTable, DeterministicBadge, EmptyState, Fold, GateButton, KeyValue, Notice, RefusalNotice,
  StatusChip, useAction, useAsync,
} from "../ui";
import { amt, RepaymentSimulator, scheduleColumns } from "./RepaymentSimulator";

const METHOD_OPTIONS = [
  { code: "EMI", label: "Equal instalment (EMI)" },
  { code: "EQUAL_PRINCIPAL", label: "Equal principal" },
  { code: "BULLET", label: "Bullet (principal at maturity)" },
];
const FREQUENCY_OPTIONS = [
  { code: "MONTHLY", label: "Monthly" },
  { code: "QUARTERLY", label: "Quarterly" },
];

/** The servicing statuses under which no servicing act is offered (the server refuses each one too). */
const CLOSING_STATUSES = new Set(["CLOSED", "CLOSURE_REQUESTED", "LIMIT_CANCELLED"]);
const isClosing = (f: any) => CLOSING_STATUSES.has(String(f?.servicingStatus ?? ""));
const closingReason = (f: any) => f?.servicingStatus === "CLOSED" ? "The facility is closed"
  : f?.servicingStatus === "LIMIT_CANCELLED" ? "The facility's limit is cancelled"
  : "A closure of this facility awaits a decision";

/** The servicing status as stated: CLOSED with its closure reason, LIMIT_CANCELLED with its cancellation. */
function ServicingStatus({ f }: { f: any }) {
  const note = f.servicingStatus === "CLOSED" && f.closureReason ? String(f.closureReason)
    : f.servicingStatus === "LIMIT_CANCELLED" && f.limitCancellationRef ? String(f.limitCancellationRef) : null;
  return (
    <span data-servicing-status={String(f.servicingStatus ?? "")}>
      <StatusChip status={f.servicingStatus} />{note && <span className="muted"> · {note}</span>}
    </span>
  );
}

export function ServicingCard({ reference, facilities }: { reference: string; facilities?: any[] }) {
  // One revision for the whole card: an act in any panel bumps it, so every panel re-reads (a settlement approved in
  // one fold changes the closure fold's readiness, a re-cut proposed changes the schedule versions, and so on).
  const [rev, setRev] = useState(0);
  const q = useAsync<any>(() => servicing.status(reference), [reference, rev]);
  const reloadCard = () => setRev((r) => r + 1);
  // The servicing policy in force decides which amendment types are offered (the server refuses a disabled type).
  const pq = useAsync<any>(() => masters.active("SERVICING_POLICY", "DEFAULT"), [rev]);
  // Every amendment on the deal: the server refuses a servicing proposal while ANY amendment on the facility is
  // PROPOSED, an ordinary tenor / amount change included.
  const hq = useAsync<any[]>(() => amendments.history(reference), [reference, rev]);
  const facs: any[] = q.data?.facilities ?? [];
  const [picked, setPicked] = useState<string>("");
  const fac = facs.find((f) => f.facilityRef === picked) ?? facs[0];

  return (
    <Card title="Servicing" sub="Repayment schedule of record per facility, and the repayment simulator"
      right={<DeterministicBadge label="DETERMINISTIC · SCHEDULE OF RECORD" />}>
      {q.error && <Notice kind="err">Servicing cannot be read — {q.error}</Notice>}
      {!q.error && !q.loading && facs.length === 0 && <EmptyState title="No facility of record on this deal yet" />}
      {facs.length > 0 && (
        <DataTable id="servicing-facilities" minimal rows={facs} rowKey={(f) => String(f.facilityRef)}
          columns={[
            { key: "facilityRef", header: "Facility", render: (f) => (
              <Button kind="ghost" size="sm" onClick={() => setPicked(String(f.facilityRef))}>{f.facilityRef}</Button>) },
            { key: "facilityType", header: "Type" },
            { key: "outstandingPrincipal", header: "Outstanding principal", render: (f) => amt(f.outstandingPrincipal, f.currency) },
            { key: "scheduleOfRecordVersion", header: "Schedule of record", render: (f) => (
              f.scheduleOfRecordVersion ? `v${f.scheduleOfRecordVersion}` : <span className="muted">None</span>) },
            { key: "servicingStatus", header: "Servicing", render: (f) => <ServicingStatus f={f} /> },
          ] as Col<any>[]} />
      )}
      {fac && <FacilitySchedules key={fac.facilityRef} reference={reference} fac={fac} reload={reloadCard} rev={rev} />}
      {fac && <SettlementPanel key={`s-${fac.facilityRef}`} reference={reference} fac={fac} reload={reloadCard} rev={rev}
        gate={gateFor(pq, hq, fac, "settlement")} />}
      {fac && <RecutPanel key={`r-${fac.facilityRef}`} reference={reference} fac={fac} reload={reloadCard} rev={rev}
        gate={gateFor(pq, hq, fac, "deferral")} gatePostponement={gateFor(pq, hq, fac, "postponement")} />}
      {fac && <FacilityClosurePanel key={`c-${fac.facilityRef}`} reference={reference} fac={fac} reload={reloadCard} rev={rev} />}
      {fac && <LimitCancelPanel key={`l-${fac.facilityRef}`} reference={reference} fac={fac} reload={reloadCard} rev={rev} />}
      <Fold label="Repayment simulator" id="servicing-simulator">
        <RepaymentSimulator dealRef={reference} facilities={facilities} />
      </Fold>
    </Card>
  );
}

/**
 * Why a servicing amendment of one kind cannot be proposed on this facility now, or null when it can: the type is not
 * enabled in the servicing policy in force (or the policy cannot be read), or an amendment of any type on the facility
 * awaits a decision. The server checks both again; this only says so before the click.
 */
function gateFor(pq: { data?: any; error?: any }, hq: { data?: any[] | null; error?: any },
                 fac: any, kind: "settlement" | "deferral" | "postponement"): string | null {
  const label = kind[0].toUpperCase() + kind.slice(1);
  if (pq.error) return "The servicing policy cannot be read";
  if (!pq.data) return "Reading the servicing policy";
  if (pq.data?.payload?.[kind]?.enabled !== true) return `${label} is not enabled in the servicing policy`;
  if (hq.error) return "The deal's amendments cannot be read";
  const pending = (hq.data ?? []).find((a) => a.facilityRef === fac.facilityRef && a.status === "PROPOSED");
  if (pending) return `Amendment #${pending.id} (${String(pending.amendmentType ?? "").toLowerCase()}) on this facility awaits a decision`;
  return null;
}

function FacilitySchedules({ reference, fac, reload, rev }: { reference: string; fac: any; reload: () => void; rev: number }) {
  const { actor } = useApp();
  const act = useAction();
  const fref = String(fac.facilityRef);
  const ccy = String(fac.currency ?? "");
  const vq = useAsync<any[]>(() => servicing.schedules(reference, fref), [reference, fref, rev]);
  const versions = [...(vq.data ?? [])].sort((a, b) => b.versionNo - a.versionNo);
  const ofRecord = versions.find((v) => v.status === "ACTIVE");
  const draft = versions.find((v) => v.status === "DRAFT" && (v.basis ?? "ORIGINAL") === "ORIGINAL");
  const recutDraft = versions.find((v) => v.status === "DRAFT" && (v.basis ?? "ORIGINAL") !== "ORIGINAL");
  const reloadAll = () => { vq.reload(); reload(); };
  const islamic = !!fac.islamic;
  const closing = isClosing(fac);

  const propose = () => act.run((v) => servicing.proposeSchedule(reference, fref, {
    method: String(v?.method ?? ""), frequency: String(v?.frequency ?? ""), firstDueDate: String(v?.firstDueDate ?? ""),
    tenorMonths: v?.tenorMonths === "" || v?.tenorMonths == null ? undefined : Number(v.tenorMonths),
    moratoriumMonths: v?.moratoriumMonths === "" || v?.moratoriumMonths == null ? undefined : Number(v.moratoriumMonths),
  }, actor), {
    confirm: {
      title: `Propose a schedule of record for ${fref}`,
      body: "The schedule engine computes it on the outstanding principal at the rate of record. Another person confirms it before it becomes the schedule of record.",
      confirmLabel: "Propose schedule",
      fields: [
        { name: "method", label: "Method", kind: "select", required: true, options: METHOD_OPTIONS },
        { name: "frequency", label: "Frequency", kind: "select", required: true, options: FREQUENCY_OPTIONS },
        { name: "firstDueDate", label: "First due date (yyyy-mm-dd)", kind: "text", required: true },
        { name: "tenorMonths", label: `Tenor in months (blank = the facility's ${fac.tenorMonths ?? ""})`, kind: "number", min: 1 },
        { name: "moratoriumMonths", label: "Moratorium in months (blank = none)", kind: "number", min: 0 },
      ],
    },
    success: "Schedule proposed", reload: reloadAll,
  });
  const confirmDraft = (d: any) => act.run(() => servicing.confirmSchedule(d.id, actor), {
    confirm: {
      title: `Confirm schedule v${d.versionNo} for ${fref}`,
      body: "It becomes the schedule of record; the prior one is superseded and kept.",
      confirmLabel: "Confirm schedule",
    },
    success: "Schedule of record confirmed", reload: reloadAll,
  });
  const rejectDraft = (d: any) => act.run((v) => servicing.rejectSchedule(d.id, String(v?.reason ?? "").trim(), actor), {
    confirm: {
      title: `Reject schedule v${d.versionNo}`, tone: "danger", confirmLabel: "Reject",
      fields: [{ name: "reason", label: "Reason", kind: "textarea", required: true }],
    },
    success: "Schedule rejected", reload: reloadAll,
  });

  const ownDraft = !!draft && sameActor(draft.proposedBy, actor);
  return (
    <div className="stack" data-servicing-facility={fref}>
      <h4>Facility {fref}</h4>
      {act.refusal && <RefusalNotice message={act.refusal} kind={act.refusalKind ?? undefined} rule="MAKER ≠ CHECKER" />}
      {vq.error && <Notice kind="err">Schedules cannot be read — {vq.error}</Notice>}
      {islamic && <Notice kind="info">An Islamic facility has no interest schedule here: servicing of Murabaha / Ijara / Musharaka is not built.</Notice>}
      <div className="row">
        <GateButton allowed={!islamic && !draft && !closing} busy={act.busy} onClick={propose}
          reason={islamic ? "Islamic facilities are not scheduled here"
            : closing ? closingReason(fac)
            : draft ? `Draft v${draft.versionNo} awaits a decision` : null}>
          Propose schedule
        </GateButton>
        {draft && (
          <>
            <GateButton allowed={!ownDraft} busy={act.busy} onClick={() => confirmDraft(draft)}
              reason={ownDraft ? "You proposed this draft — another person confirms it" : null}>
              Confirm v{draft.versionNo}
            </GateButton>
            <GateButton allowed={!ownDraft} busy={act.busy} onClick={() => rejectDraft(draft)}
              reason={ownDraft ? "You proposed this draft — another person decides it" : null}>
              Reject v{draft.versionNo}
            </GateButton>
          </>
        )}
      </div>
      {ofRecord ? <ScheduleView s={ofRecord} ccy={ccy} title={`Schedule of record v${ofRecord.versionNo}`} />
        : <p className="muted">No schedule of record yet.</p>}
      {draft && <ScheduleView s={draft} ccy={ccy} title={`Draft v${draft.versionNo} (proposed by ${draft.proposedBy})`} />}
      {recutDraft && <ScheduleView s={recutDraft} ccy={ccy}
        title={`Draft v${recutDraft.versionNo} — ${String(recutDraft.basis).toLowerCase()}, decided through amendment #${recutDraft.amendmentId}`} />}
      {versions.length > 0 && (
        <Fold label="Schedule versions" count={versions.length}>
          <DataTable id={`servicing-versions-${fref}`} minimal rows={versions} rowKey={(v) => String(v.id)}
            columns={[
              { key: "versionNo", header: "Version", render: (v) => `v${v.versionNo}` },
              { key: "status", header: "Status", render: (v) => <StatusChip status={v.status} /> },
              { key: "basis", header: "Basis" },
              { key: "method", header: "Method" },
              { key: "frequency", header: "Frequency" },
              { key: "proposedBy", header: "Proposed by" },
              { key: "decidedBy", header: "Decided by", render: (v) => v.decidedBy ?? <span className="muted">—</span> },
              { key: "decisionNote", header: "Note", render: (v) => v.decisionNote ?? "" },
            ] as Col<any>[]} />
        </Fold>
      )}
    </div>
  );
}

function ScheduleView({ s, ccy, title }: { s: any; ccy: string; title: string }) {
  const c = String(s.currency ?? ccy);
  return (
    <Card title={title} right={<DeterministicBadge label={String(s.label ?? "DETERMINISTIC · SCHEDULE OF RECORD")} />}>
      <KeyValue items={[
        ["Status", <StatusChip key="s" status={s.status} />],
        ["Principal", amt(s.principal, c)],
        ["Annual rate", `${s.annualRate} (${s.rateSource ?? "source not stated"})`],
        ["Method · frequency", `${s.method} · ${s.frequency}`],
        ["Tenor · moratorium", `${s.tenorMonths} months · ${s.moratoriumMonths} months`],
        ["Total interest", amt(s.totalInterest, c)],
        ["Total payment", amt(s.totalPayment, c)],
        ["Engine · policy", `${s.engineVersion} · policy v${s.policyVersion ?? "?"}`],
      ]} />
      <DataTable id={`servicing-rows-${s.id}`} minimal rows={s.rows ?? []} columns={scheduleColumns(c)} rowKey={(r) => String(r.n)} />
    </Card>
  );
}

/** Facility closure (A2): the readiness checks, and request / approve / reject (maker ≠ checker, server-enforced). */
function FacilityClosurePanel({ reference, fac, reload, rev }: { reference: string; fac: any; reload: () => void; rev: number }) {
  const { actor } = useApp();
  const act = useAction();
  const fref = String(fac.facilityRef);
  const rq = useAsync<any>(() => servicing.closureReadiness(reference, fref), [reference, fref, rev]);
  const cq = useAsync<any[]>(() => servicing.closures(reference), [reference, rev]);
  const mine = (cq.data ?? []).filter((c) => c.facilityRef === fref);
  const open = mine.find((c) => c.status === "REQUESTED");
  const closed = mine.find((c) => c.status === "APPROVED");
  const reloadAll = () => { rq.reload(); cq.reload(); reload(); };
  const ready = !!rq.data?.ready;
  const ownRequest = !!open && sameActor(open.requestedBy, actor);
  const aq = useAsync<any[]>(() => servicing.servicingAmendments(reference, fref), [reference, fref, rev]);
  const settlement = (aq.data ?? []).find((a) => a.amendmentType === "SETTLEMENT" && a.status === "APPROVED");

  const restructured = rq.data?.closesAs === "RESTRUCTURED";
  const link = rq.data?.restructureLink;
  const request = (reason: "REPAID" | "SETTLED" | "RESTRUCTURED") => act.run((v) => servicing.requestClosure(reference, fref, {
    reason, note: String(v?.note ?? "").trim() || undefined,
    ...(reason === "SETTLED" ? { settlementAmendmentId: settlement?.id } : {}),
  } as any, actor), {
    confirm: {
      title: reason === "SETTLED" ? `Request the closure of ${fref} (settled under amendment #${settlement?.id})`
        : reason === "RESTRUCTURED" ? `Request the closure of ${fref} (restructured by ${link?.facilityRef} on ${link?.applicationReference})`
        : `Request the closure of ${fref} (repaid)`,
      body: "Every readiness check is read again by the server. Another person approves; the approval cancels the facility's limit.",
      confirmLabel: "Request closure",
      fields: [{ name: "note", label: "Note", kind: "textarea" }],
    },
    success: "Closure requested", reload: reloadAll,
  });
  const approve = (c: any) => act.run((v) => servicing.approveClosure(c.id, String(v?.reason ?? "").trim() || undefined, actor), {
    confirm: {
      title: `Approve closure ${c.closureRef}`,
      body: "Re-runs every check, cancels the facility's limit line and closes the facility to drawdowns, repayments and amendments.",
      confirmLabel: "Approve closure",
      fields: [{ name: "reason", label: "Comment", kind: "textarea" }],
    },
    success: "Facility closed", reload: reloadAll,
  });
  const reject = (c: any) => act.run((v) => servicing.rejectClosure(c.id, String(v?.reason ?? "").trim(), actor), {
    confirm: {
      title: `Reject closure ${c.closureRef}`, tone: "danger", confirmLabel: "Reject",
      fields: [{ name: "reason", label: "Reason", kind: "textarea", required: true }],
    },
    success: "Closure rejected", reload: reloadAll,
  });

  return (
    <Fold label={`Facility closure · ${fref}`} id={`servicing-closure-${fref}`} defaultOpen={!!open}>
      <div className="stack" data-servicing-closure={fref}>
        {act.refusal && <RefusalNotice message={act.refusal} kind={act.refusalKind ?? undefined} rule="MAKER ≠ CHECKER" />}
        {rq.error && (String(rq.error).includes("LIMIT_NODE_NOT_FOUND")
          ? <Notice kind="info">No limit line is built for {fref} yet — a closure applies once the facility is booked on the limit tree.</Notice>
          : <Notice kind="err">Closure readiness cannot be read — {rq.error}</Notice>)}
        {closed && <Notice kind="info">Closed ({closed.reason}) under {closed.closureRef}, approved by {closed.decidedBy}; limit cancellation {closed.limitCancellationRef ?? "not stated"}.</Notice>}
        {rq.data && (
          <DataTable id={`servicing-closure-checks-${fref}`} minimal rows={rq.data.checks ?? []} rowKey={(c) => String(c.code)}
            columns={[
              { key: "label", header: "Check" },
              { key: "blocking", header: "Blocks", render: (c) => <StatusChip status={c.blocking ? "BLOCKED" : "OK"} /> },
              { key: "value", header: "Value", render: (c) => String(c.value ?? "") },
              { key: "source", header: "Source" },
            ] as Col<any>[]} />
        )}
        {link && <Notice kind="info">Taken out by facility {link.facilityRef} on {link.applicationReference} (restructure link #{link.id}): it closes only as restructured, once that deal is decided and this facility is repaid.</Notice>}
        {rq.data && <p className="muted">Interest receivable: Not stated — Helix holds no interest receivable; the core-banking system states it.</p>}
        <div className="row">
          {!closed && !open && restructured && (
            <GateButton allowed={ready} busy={act.busy} onClick={() => request("RESTRUCTURED")}
              reason={ready ? null : `Blocked: ${(rq.data?.blockers ?? []).join(", ") || "readiness not read"}`}>
              Request closure (restructured)
            </GateButton>
          )}
          {!closed && !open && !restructured && (
            <GateButton allowed={ready} busy={act.busy} onClick={() => request("REPAID")}
              reason={ready ? null : `Blocked: ${(rq.data?.blockers ?? []).join(", ") || "readiness not read"}`}>
              Request closure (repaid)
            </GateButton>
          )}
          {!closed && !open && settlement && !restructured && (
            <GateButton allowed={ready} busy={act.busy} onClick={() => request("SETTLED")}
              reason={ready ? null : `Blocked: ${(rq.data?.blockers ?? []).join(", ") || "readiness not read"}`}>
              Request closure (settled)
            </GateButton>
          )}
          {open && (
            <>
              <GateButton allowed={!ownRequest} busy={act.busy} onClick={() => approve(open)}
                reason={ownRequest ? "You requested this closure — another person approves it" : null}>
                Approve {open.closureRef}
              </GateButton>
              <GateButton allowed={!ownRequest} busy={act.busy} onClick={() => reject(open)}
                reason={ownRequest ? "You requested this closure — another person decides it" : null}>
                Reject {open.closureRef}
              </GateButton>
            </>
          )}
        </div>
      </div>
    </Fold>
  );
}

/**
 * Settlement (A3): the settlement quotes and their print, and the SETTLEMENT concession — proposed with a governed
 * reason code, decided through the amendment approve / reject (the proposer never decides). Figures are the server's.
 */
function SettlementPanel({ reference, fac, reload, rev, gate }: {
  reference: string; fac: any; reload: () => void; rev: number; gate: string | null;
}) {
  const { actor, notify } = useApp();
  const act = useAction();
  const fref = String(fac.facilityRef);
  const ccy = String(fac.currency ?? "");
  const qq = useAsync<any[]>(() => servicing.settlementQuotes(reference, fref), [reference, fref, rev]);
  const aq = useAsync<any[]>(() => servicing.servicingAmendments(reference, fref), [reference, fref, rev]);
  const quotesList = qq.data ?? [];
  const settlements = (aq.data ?? []).filter((a) => a.amendmentType === "SETTLEMENT");
  const pending = settlements.find((a) => a.status === "PROPOSED");
  const latest = quotesList.find((x) => !x.expired);
  const closing = isClosing(fac);
  const reloadAll = () => { qq.reload(); aq.reload(); reload(); };
  const ownPending = !!pending && sameActor(pending.proposedBy, actor);

  const quote = () => act.run((v) => servicing.quoteSettlement(reference, fref, String(v?.settlementDate ?? "").trim(), actor), {
    confirm: {
      title: `Quote a settlement of ${fref}`,
      body: "The server states the outstanding principal, the interest accrued since the last due date and the prepayment fee, on the schedule of record. A quote is not a closure.",
      confirmLabel: "Quote",
      fields: [{ name: "settlementDate", label: "Settlement date (yyyy-mm-dd, blank = today)", kind: "text" }],
    },
    success: "Settlement quoted", reload: reloadAll,
  });
  const print = async (x: any) => {
    try {
      printing.openHtmlWindow(await servicing.quotePrintHtml(x.id, actor), notify);
    } catch (e: any) {
      notify(e?.message ?? String(e), true);
    }
  };
  const propose = (x: any) => act.run((v) => servicing.proposeServicingAmendment(reference, fref, {
    type: "SETTLEMENT", reasonCode: String(v?.reasonCode ?? "").trim(), reason: String(v?.reason ?? "").trim() || undefined,
    terms: { quoteId: x.id, waive: {
      ...(String(v?.accrued ?? "").trim() !== "" ? { ACCRUED_INTEREST: Number(v?.accrued) } : {}),
      ...(String(v?.fee ?? "").trim() !== "" ? { PREPAYMENT_FEE: Number(v?.fee) } : {}),
    } },
  }, actor), {
    confirm: {
      title: `Propose a settlement concession on ${x.quoteRef}`,
      body: `Only accrued interest (up to ${amt(x.accruedInterest, ccy)}) and the prepayment fee (up to ${amt(x.prepaymentFee, ccy)}) may be waived; principal never. The concession is routed through the DoA matrix and decided by another person. Approving it moves no figure.`,
      confirmLabel: "Propose settlement",
      fields: [
        { name: "accrued", label: "Accrued interest waived", kind: "number", min: 0 },
        { name: "fee", label: "Prepayment fee waived", kind: "number", min: 0 },
        { name: "reasonCode", label: "Reason code (AMENDMENT_REASON)", kind: "text", required: true, placeholder: "AR_SETTLEMENT" },
        { name: "reason", label: "Reason", kind: "textarea" },
      ],
    },
    success: "Settlement proposed", reload: reloadAll,
  });
  const decide = (approve: boolean) => act.run((v) => (approve
    ? amendments.approve(pending.id, { comment: String(v?.reason ?? "").trim() || undefined }, actor)
    : amendments.reject(pending.id, { reason: String(v?.reason ?? "").trim() }, actor)), {
    confirm: {
      title: approve ? `Approve settlement #${pending?.id}` : `Reject settlement #${pending?.id}`,
      tone: approve ? "default" : "danger", confirmLabel: approve ? "Approve" : "Reject",
      body: approve ? "The quote is verified again; nothing on the facility, the limit or the schedule moves." : undefined,
      fields: [{ name: "reason", label: approve ? "Comment" : "Reason", kind: "textarea", required: !approve }],
    },
    success: approve ? "Settlement approved" : "Settlement rejected", reload: reloadAll,
  });

  return (
    <Fold label={`Settlement · ${fref}`} id={`servicing-settlement-${fref}`} defaultOpen={!!pending}>
      <div className="stack" data-servicing-settlement={fref}>
        {act.refusal && <RefusalNotice message={act.refusal} kind={act.refusalKind ?? undefined} rule="MAKER ≠ CHECKER" />}
        {qq.error && <Notice kind="err">Settlement quotes cannot be read — {qq.error}</Notice>}
        {aq.error && <Notice kind="err">Servicing amendments cannot be read — {aq.error}</Notice>}
        {quotesList.length > 0 && (
          <DataTable id={`servicing-quotes-${fref}`} minimal rows={quotesList} rowKey={(x) => String(x.id)}
            columns={[
              { key: "quoteRef", header: "Quote" },
              { key: "settlementDate", header: "Settlement date" },
              { key: "principal", header: "Principal", render: (x) => amt(x.principal, x.currency) },
              { key: "accruedInterest", header: "Accrued interest", render: (x) => amt(x.accruedInterest, x.currency) },
              { key: "prepaymentFee", header: "Prepayment fee", render: (x) => amt(x.prepaymentFee, x.currency) },
              { key: "total", header: "Total", render: (x) => amt(x.total, x.currency) },
              { key: "expired", header: "Valid", render: (x) => <StatusChip status={x.expired ? "EXPIRED" : "VALID"} /> },
              { key: "print", header: "Print", exportable: false,
                render: (x) => <Button kind="ghost" size="sm" onClick={() => print(x)}>Print / PDF</Button> },
            ] as Col<any>[]} />
        )}
        {settlements.length > 0 && (
          <DataTable id={`servicing-settlements-${fref}`} minimal rows={settlements} rowKey={(a) => String(a.id)}
            columns={[
              { key: "id", header: "Amendment", render: (a) => `#${a.id}` },
              { key: "status", header: "Status", render: (a) => <StatusChip status={a.status} /> },
              { key: "requiredAuthority", header: "Authority" },
              { key: "reasonCode", header: "Reason code" },
              { key: "concession", header: "Concession", render: (a) => amt(a.servicingTerms?.concession, ccy) },
              { key: "amountToSettle", header: "Amount to settle", render: (a) => amt(a.servicingTerms?.amountToSettle, ccy) },
              { key: "proposedBy", header: "Proposed by" },
              { key: "decidedBy", header: "Decided by", render: (a) => a.decidedBy ?? <span className="muted">—</span> },
            ] as Col<any>[]} />
        )}
        <div className="row">
          <GateButton allowed={!closing} busy={act.busy} onClick={quote}
            reason={closing ? "The facility is closed or closing" : null}>Quote a settlement</GateButton>
          {latest && !pending && (
            <GateButton allowed={!closing && !gate} busy={act.busy} onClick={() => propose(latest)}
              reason={closing ? "The facility is closed or closing" : gate}>Propose concession on {latest.quoteRef}</GateButton>
          )}
          {pending && (
            <>
              <GateButton allowed={!ownPending} busy={act.busy} onClick={() => decide(true)}
                reason={ownPending ? "You proposed this settlement — another person decides it" : null}>Approve #{pending.id}</GateButton>
              <GateButton allowed={!ownPending} busy={act.busy} onClick={() => decide(false)}
                reason={ownPending ? "You proposed this settlement — another person decides it" : null}>Reject #{pending.id}</GateButton>
            </>
          )}
        </div>
      </div>
    </Fold>
  );
}

/**
 * Deferral and postponement (A4): each re-cuts the schedule of record into a DRAFT version the server computes and
 * stores with the proposal; approving the amendment makes it the schedule of record (a postponement also moves the
 * facility's and the limit's tenor). Proposed by one person, decided by another with the DoA authority.
 */
function RecutPanel({ reference, fac, reload, rev, gate, gatePostponement }: {
  reference: string; fac: any; reload: () => void; rev: number; gate: string | null; gatePostponement: string | null;
}) {
  const { actor } = useApp();
  const act = useAction();
  const fref = String(fac.facilityRef);
  const aq = useAsync<any[]>(() => servicing.servicingAmendments(reference, fref), [reference, fref, rev]);
  const all = aq.data ?? [];
  const recuts = all.filter((a) => a.amendmentType === "DEFERRAL" || a.amendmentType === "POSTPONEMENT");
  const pending = recuts.find((a) => a.status === "PROPOSED");
  const anyPending = all.some((a) => a.status === "PROPOSED");
  const closing = isClosing(fac);
  const islamic = !!fac.islamic;
  const ownPending = !!pending && sameActor(pending.proposedBy, actor);
  const reloadAll = () => { aq.reload(); reload(); };
  const blocked = islamic ? "Islamic facilities are not re-cut here"
    : closing ? "The facility is closed or closing"
    : anyPending ? "A servicing amendment on this facility awaits a decision" : null;

  const num = (v: any) => (String(v ?? "").trim() === "" ? undefined : Number(v));
  const proposeDeferral = () => act.run((v) => servicing.proposeServicingAmendment(reference, fref, {
    type: "DEFERRAL", reasonCode: String(v?.reasonCode ?? "").trim(), reason: String(v?.reason ?? "").trim() || undefined,
    terms: { fromInstalment: num(v?.fromInstalment), count: num(v?.count), recovery: String(v?.recovery ?? "") },
  }, actor), {
    confirm: {
      title: `Propose a deferral on ${fref}`,
      body: "The instalments deferred carry interest only; their principal is recovered over the later instalments (spread) or on the last one (end). The server stores the re-cut schedule as a draft; another person with the authority decides it.",
      confirmLabel: "Propose deferral",
      fields: [
        { name: "fromInstalment", label: "From instalment", kind: "number", required: true, min: 1 },
        { name: "count", label: "Instalments deferred", kind: "number", required: true, min: 1 },
        { name: "recovery", label: "Recovery", kind: "select", required: true,
          options: [{ code: "SPREAD", label: "Spread over the later instalments" }, { code: "END", label: "On the last instalment" }] },
        { name: "reasonCode", label: "Reason code (AMENDMENT_REASON)", kind: "text", required: true, placeholder: "AR_DEFERRAL" },
        { name: "reason", label: "Reason", kind: "textarea" },
      ],
    },
    success: "Deferral proposed", reload: reloadAll,
  });
  const proposePostponement = () => act.run((v) => servicing.proposeServicingAmendment(reference, fref, {
    type: "POSTPONEMENT", reasonCode: String(v?.reasonCode ?? "").trim(), reason: String(v?.reason ?? "").trim() || undefined,
    terms: { fromInstalment: num(v?.fromInstalment), months: num(v?.months) },
  }, actor), {
    confirm: {
      title: `Propose a postponement on ${fref}`,
      body: "Interest-only instalments fill the gap and the later instalments move by the months asked. The facility's tenor and its limit's grow by the same months when approved.",
      confirmLabel: "Propose postponement",
      fields: [
        { name: "fromInstalment", label: "From instalment", kind: "number", required: true, min: 1 },
        { name: "months", label: "Months postponed (a multiple of the period)", kind: "number", required: true, min: 1 },
        { name: "reasonCode", label: "Reason code (AMENDMENT_REASON)", kind: "text", required: true, placeholder: "AR_POSTPONEMENT" },
        { name: "reason", label: "Reason", kind: "textarea" },
      ],
    },
    success: "Postponement proposed", reload: reloadAll,
  });
  const decide = (approve: boolean) => act.run((v) => (approve
    ? amendments.approve(pending.id, { comment: String(v?.reason ?? "").trim() || undefined }, actor)
    : amendments.reject(pending.id, { reason: String(v?.reason ?? "").trim() }, actor)), {
    confirm: {
      title: `${approve ? "Approve" : "Reject"} ${String(pending?.amendmentType ?? "").toLowerCase()} #${pending?.id}`,
      tone: approve ? "default" : "danger", confirmLabel: approve ? "Approve" : "Reject",
      body: approve ? "Its draft schedule becomes the schedule of record; the one it re-cut is superseded and kept." : undefined,
      fields: [{ name: "reason", label: approve ? "Comment" : "Reason", kind: "textarea", required: !approve }],
    },
    success: approve ? "Amendment approved" : "Amendment rejected", reload: reloadAll,
  });

  return (
    <Fold label={`Deferral / postponement · ${fref}`} id={`servicing-recut-${fref}`} defaultOpen={!!pending}>
      <div className="stack" data-servicing-recut={fref}>
        {act.refusal && <RefusalNotice message={act.refusal} kind={act.refusalKind ?? undefined} rule="MAKER ≠ CHECKER" />}
        {aq.error && <Notice kind="err">Servicing amendments cannot be read — {aq.error}</Notice>}
        {recuts.length > 0 && (
          <DataTable id={`servicing-recuts-${fref}`} minimal rows={recuts} rowKey={(a) => String(a.id)}
            columns={[
              { key: "id", header: "Amendment", render: (a) => `#${a.id}` },
              { key: "amendmentType", header: "Type" },
              { key: "status", header: "Status", render: (a) => <StatusChip status={a.status} /> },
              { key: "fromInstalment", header: "From instalment", render: (a) => a.servicingTerms?.fromInstalment ?? "" },
              { key: "terms", header: "Terms", render: (a) => a.amendmentType === "DEFERRAL"
                ? `${a.servicingTerms?.count ?? ""} instalment(s), recovery ${String(a.servicingTerms?.recovery ?? "").toLowerCase()}`
                : `${a.servicingTerms?.months ?? ""} month(s), tenor ${a.servicingTerms?.newTenorMonths ?? ""} months` },
              { key: "scheduleVersionNo", header: "Draft", render: (a) => a.servicingTerms?.scheduleVersionNo ? `v${a.servicingTerms.scheduleVersionNo}` : "" },
              { key: "requiredAuthority", header: "Authority" },
              { key: "reasonCode", header: "Reason code" },
              { key: "proposedBy", header: "Proposed by" },
              { key: "decidedBy", header: "Decided by", render: (a) => a.decidedBy ?? <span className="muted">—</span> },
            ] as Col<any>[]} />
        )}
        <div className="row">
          <GateButton allowed={!blocked && !gate} busy={act.busy} onClick={proposeDeferral}
            reason={blocked ?? gate}>Propose deferral</GateButton>
          <GateButton allowed={!blocked && !gatePostponement} busy={act.busy} onClick={proposePostponement}
            reason={blocked ?? gatePostponement}>Propose postponement</GateButton>
          {pending && (
            <>
              <GateButton allowed={!ownPending} busy={act.busy} onClick={() => decide(true)}
                reason={ownPending ? "You proposed this amendment — another person decides it" : null}>Approve #{pending.id}</GateButton>
              <GateButton allowed={!ownPending} busy={act.busy} onClick={() => decide(false)}
                reason={ownPending ? "You proposed this amendment — another person decides it" : null}>Reject #{pending.id}</GateButton>
            </>
          )}
        </div>
      </div>
    </Fold>
  );
}

/** Limit cancellation (A2): a person requests, a different person approves / rejects. */
function LimitCancelPanel({ reference, fac, reload, rev }: { reference: string; fac: any; reload: () => void; rev: number }) {
  const { actor } = useApp();
  const act = useAction();
  const fref = String(fac.facilityRef);
  const lq = useAsync<any[]>(() => servicing.limitCancellations(reference), [reference, rev]);
  const rows = (lq.data ?? []).filter((c) => c.facilityRef === fref);
  const open = rows.find((c) => c.status === "REQUESTED");
  const done = rows.find((c) => c.status === "CANCELLED");
  const own = !!open && sameActor(open.requestedBy, actor);
  const reloadAll = () => { lq.reload(); reload(); };

  const request = () => act.run((v) => servicing.requestLimitCancel(reference, fref, String(v?.reason ?? "").trim(), actor), {
    confirm: {
      title: `Request the cancellation of ${fref}'s limit`,
      body: "Only a line with nothing outstanding can be cancelled. Another person approves; its reservations are then released and the line closed.",
      confirmLabel: "Request cancellation",
      fields: [{ name: "reason", label: "Reason", kind: "textarea", required: true }],
    },
    success: "Limit cancellation requested", reload: reloadAll,
  });
  const decide = (approve: boolean) => act.run((v) => (approve
    ? servicing.approveLimitCancel(open.id, String(v?.reason ?? "").trim() || undefined, actor)
    : servicing.rejectLimitCancel(open.id, String(v?.reason ?? "").trim(), actor)), {
    confirm: {
      title: approve ? `Approve cancellation ${open?.ref}` : `Reject cancellation ${open?.ref}`,
      tone: approve ? "default" : "danger", confirmLabel: approve ? "Approve" : "Reject",
      fields: [{ name: "reason", label: approve ? "Comment" : "Reason", kind: "textarea", required: !approve }],
    },
    success: approve ? "Limit cancelled" : "Cancellation rejected", reload: reloadAll,
  });

  return (
    <Fold label={`Limit cancellation · ${fref}`} id={`servicing-limit-cancel-${fref}`} defaultOpen={!!open}>
      <div className="stack" data-servicing-limit-cancel={fref}>
        {act.refusal && <RefusalNotice message={act.refusal} kind={act.refusalKind ?? undefined} rule="MAKER ≠ CHECKER" />}
        {lq.error && <Notice kind="err">Limit cancellations cannot be read — {lq.error}</Notice>}
        {done && <Notice kind="info">Limit cancelled under {done.ref} ({done.source === "FACILITY_CLOSURE" ? `facility closure ${done.sourceRef}` : "a person's request"}), decided by {done.decidedBy}.</Notice>}
        {rows.length > 0 && (
          <DataTable id={`servicing-limit-cancels-${fref}`} minimal rows={rows} rowKey={(c) => String(c.id)}
            columns={[
              { key: "ref", header: "Cancellation" },
              { key: "status", header: "Status", render: (c) => <StatusChip status={c.status} /> },
              { key: "source", header: "Source" },
              { key: "requestedBy", header: "Requested by" },
              { key: "decidedBy", header: "Decided by", render: (c) => c.decidedBy ?? <span className="muted">—</span> },
              { key: "reason", header: "Reason" },
            ] as Col<any>[]} />
        )}
        <div className="row">
          {!done && !open && <Button kind="ghost" busy={act.busy} onClick={request}>Request limit cancellation</Button>}
          {open && (
            <>
              <GateButton allowed={!own} busy={act.busy} onClick={() => decide(true)}
                reason={own ? "You requested this cancellation — another person approves it" : null}>Approve {open.ref}</GateButton>
              <GateButton allowed={!own} busy={act.busy} onClick={() => decide(false)}
                reason={own ? "You requested this cancellation — another person decides it" : null}>Reject {open.ref}</GateButton>
            </>
          )}
        </div>
      </div>
    </Fold>
  );
}
