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
import { servicing } from "../api";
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

export function ServicingCard({ reference, facilities }: { reference: string; facilities?: any[] }) {
  const q = useAsync<any>(() => servicing.status(reference), [reference]);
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
            { key: "servicingStatus", header: "Servicing", render: (f) => <StatusChip status={f.servicingStatus} /> },
          ] as Col<any>[]} />
      )}
      {fac && <FacilitySchedules key={fac.facilityRef} reference={reference} fac={fac} reload={q.reload} />}
      <Fold label="Repayment simulator" id="servicing-simulator">
        <RepaymentSimulator dealRef={reference} facilities={facilities} />
      </Fold>
    </Card>
  );
}

function FacilitySchedules({ reference, fac, reload }: { reference: string; fac: any; reload: () => void }) {
  const { actor } = useApp();
  const act = useAction();
  const fref = String(fac.facilityRef);
  const ccy = String(fac.currency ?? "");
  const vq = useAsync<any[]>(() => servicing.schedules(reference, fref), [reference, fref]);
  const versions = [...(vq.data ?? [])].sort((a, b) => b.versionNo - a.versionNo);
  const ofRecord = versions.find((v) => v.status === "ACTIVE");
  const draft = versions.find((v) => v.status === "DRAFT");
  const reloadAll = () => { vq.reload(); reload(); };
  const islamic = !!fac.islamic;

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
        <GateButton allowed={!islamic && !draft} busy={act.busy} onClick={propose}
          reason={islamic ? "Islamic facilities are not scheduled here" : draft ? `Draft v${draft.versionNo} awaits a decision` : null}>
          Propose schedule
        </GateButton>
        {draft && (
          <>
            <GateButton allowed={!ownDraft} busy={act.busy} onClick={() => confirmDraft(draft)}
              reason={ownDraft ? "You proposed this draft — another person confirms it" : null}>
              Confirm v{draft.versionNo}
            </GateButton>
            <Button kind="ghost" busy={act.busy} onClick={() => rejectDraft(draft)}>Reject v{draft.versionNo}</Button>
          </>
        )}
      </div>
      {ofRecord ? <ScheduleView s={ofRecord} ccy={ccy} title={`Schedule of record v${ofRecord.versionNo}`} />
        : <p className="muted">No schedule of record yet.</p>}
      {draft && <ScheduleView s={draft} ccy={ccy} title={`Draft v${draft.versionNo} (proposed by ${draft.proposedBy})`} />}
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
