/**
 * The bank's own rating system on Risk Lab (roadmap D1): which rating is the rating OF RECORD (the jurisdiction's
 * governed RATING_SYSTEM_OF_RECORD mode), the system's grade beside Helix's challenger, the readiness of a rating
 * request against the governed field map, the request / response log, and the maker-checker override / fallback.
 *
 * Every figure here is read from risk-service; the screen derives none. The bank system's grade is SOURCE data (an
 * external system of record), never an AI output, so it wears the source lane; Helix's grade is deterministic. A
 * proposal moves nothing until a DIFFERENT person authorises it, and the authorised override / fallback is flagged
 * wherever the rating of record is shown.
 */
import { risk, fmt } from "../api";
import { useApp } from "../app-context";
import { sameActor } from "../authz";
import {
  Card, DataTable, DeterministicBadge, GateButton, GradeBadge, HumanBadge, KeyValue, Notice, RefusalNotice,
  SourceBadge, Stat, StatGrid, StatusChip, useAction, useAsync, type Col,
} from "../ui";

const LADDER = ["AAA", "AA", "A", "BBB", "BB", "B", "CCC", "CC", "C", "D"];

const FLAG_LABEL: Record<string, string> = {
  EXTERNAL: "BANK SYSTEM · OF RECORD",
  EXTERNAL_OVERRIDE: "OVERRIDDEN · AUTHORISED",
  FALLBACK_INTERNAL: "FALLBACK TO HELIX · AUTHORISED",
  INTERNAL: "HELIX · OF RECORD",
};

type RequestRow = {
  id: number; requestId: string; status: string; requestedBy: string; requestedAt?: string;
  payloadSha256?: string; responseSha256?: string | null; responseHttpStatus?: number | null; errorText?: string | null;
};

export function ExternalRatingCard({ refValue, ofRecord, onChanged }: {
  refValue: string; ofRecord: any; onChanged: () => void;
}) {
  const { actor } = useApp();
  const view = useAsync(() => risk.ratingOfRecord(refValue), [refValue]);
  // Readiness reads the system's governed definition; a jurisdiction with no system defined answers 409, shown inline.
  const ready = useAsync(() => risk.externalReadiness(refValue), [refValue]);
  const log = useAsync(() => risk.externalRequests(refValue), [refValue]);
  const act = useAction();
  const reloadAll = () => { view.reload(); ready.reload(); log.reload(); onChanged(); };

  const block = view.data?.ratingOfRecord ?? ofRecord ?? null;
  const lane: string | undefined = block?.lane;
  const external = view.data?.external ?? null;
  const ofRec = view.data?.ofRecord ?? null;
  const helix = view.data?.helix ?? null;
  const pending = view.data?.pendingAuthorisation ?? null;
  const rd = ready.data;
  const requests: RequestRow[] = log.data ?? [];
  const systemCode: string | undefined = block?.systemCode ?? rd?.systemCode;

  // Nothing to say: Helix is of record, no grade from the bank system has arrived and no request was ever sent.
  if (lane !== "EXTERNAL" && !external && requests.length === 0 && !rd?.connected) return null;

  const missing: string[] = rd?.missingMandatory ?? [];
  const requestBlock = !rd ? (ready.error ? `Readiness could not be read: ${ready.error}` : "Reading readiness")
    : !rd.connected ? `${systemCode} has no endpoint (not connected); it may still push grades to CPS`
      : !rd.endpointAllowed ? `${systemCode}'s endpoint is outside the deployment's egress allow-list`
        : missing.length > 0 ? `Needs ${missing.join(", ")} in CPS's records first` : null;

  const sendRequest = () => act.run(() => risk.externalRequest(refValue, actor), {
    confirm: {
      title: `Request a rating from ${systemCode}`,
      body: <>Sends the request mapped from CPS's records through the governed field map ({rd?.fields?.length ?? 0} fields).
        Nothing is keyed by hand; the exact payload and its sha256 are logged.</>,
      confirmLabel: "Send request",
      consequence: <>a rating request to {systemCode} sent by you, with its payload hash</>,
      nextOwner: <>{systemCode} answers; its grade is ingested idempotently</>,
    },
    success: (r: any) => `Request ${r?.requestId ?? ""} answered ${r?.status ?? ""}`,
    reload: reloadAll,
  });

  const propose = (kind: "OVERRIDE" | "FALLBACK") => {
    const reasons: string[] = (kind === "OVERRIDE" ? rd?.overrideReasons : rd?.fallbackReasons) ?? [];
    return act.run((v) => risk.proposeExternal(refValue, {
      kind, proposedGrade: kind === "OVERRIDE" ? String(v?.grade ?? "") : undefined,
      reasonCode: String(v?.reasonCode ?? ""), reason: String(v?.reason ?? ""),
    }, actor), {
      confirm: {
        title: kind === "OVERRIDE" ? `Propose an override of ${systemCode}'s grade` : "Propose a fallback to Helix's confirmed rating",
        body: kind === "OVERRIDE"
          ? <>Departs from the bank system's grade <b>{external?.mappedGrade ?? "—"}</b>. Nothing moves until a different
            person holding the authorising role authorises it; the PD is remapped through the grade's pinned calibration.</>
          : <>Puts Helix's confirmed grade <b>{helix?.finalGrade ?? "—"}</b> on record because {systemCode} could not rate the
            deal. Nothing moves until a different person authorises it.</>,
        confirmLabel: "Propose",
        fields: [
          ...(kind === "OVERRIDE" ? [{
            name: "grade", label: "Proposed grade", kind: "select" as const, required: true,
            options: LADDER.filter((g) => g !== external?.mappedGrade).map((g) => ({ code: g, label: g })),
          }] : []),
          { name: "reasonCode", label: "Reason code", kind: "select" as const, required: true,
            options: reasons.map((c) => ({ code: c, label: c })) },
          { name: "reason", label: "Documented reason", kind: "textarea" as const, required: true,
            validate: (x) => String(x ?? "").trim().length < 15 ? "At least 15 characters" : null },
        ],
        consequence: <>a {kind.toLowerCase()} proposal in your name, awaiting an authoriser</>,
        nextOwner: <>a credit officer, credit committee member or CRO other than you authorises or rejects it</>,
      },
      success: "Proposal recorded — awaiting an authoriser",
      reload: reloadAll,
    });
  };

  const decide = (approve: boolean) => act.run((v) => risk.decideExternal(pending.id, approve,
    v?.note ? String(v.note) : undefined, actor), {
    confirm: {
      title: approve ? `Authorise ${pending?.kind?.toLowerCase()} #${pending?.id}` : `Reject ${pending?.kind?.toLowerCase()} #${pending?.id}`,
      body: <>Grade <b>{pending?.grade}</b> ({pending?.reasonCode}) proposed by {pending?.proposedBy}: “{pending?.reason}”.</>,
      confirmLabel: approve ? "Authorise" : "Reject",
      tone: approve ? "default" : "danger",
      fields: [{ name: "note", label: "Decision note", kind: "textarea" }],
      consequence: approve ? <>grade {pending?.grade} as the rating of record, flagged and authorised by you</>
        : <>the rejection of the proposal in your name</>,
      nextOwner: approve ? <>capital and pricing use it when next run</> : <>the proposer may propose again</>,
    },
    success: approve ? "Authorised — on record, flagged" : "Rejected",
    reload: reloadAll,
  });

  const cols: Col<RequestRow>[] = [
    { key: "requestId", header: "Request", render: (r) => <span className="ref" title={r.requestId}>{r.requestId.slice(0, 12)}…</span>, value: (r) => r.requestId },
    { key: "status", header: "Status", render: (r) => <StatusChip status={r.status} />, value: (r) => r.status },
    { key: "requestedBy", header: "Sent by" },
    { key: "requestedAt", header: "Sent", render: (r) => fmt.dateTime(r.requestedAt), value: (r) => r.requestedAt ?? "" },
    { key: "payloadSha256", header: "Payload sha256", render: (r) => <span className="mono" title={r.payloadSha256}>{(r.payloadSha256 ?? "").slice(0, 12)}</span>, value: (r) => r.payloadSha256 ?? "" },
    { key: "responseHttpStatus", header: "HTTP", align: "right", value: (r) => r.responseHttpStatus ?? "" },
    { key: "errorText", header: "Note", value: (r) => r.errorText ?? "" },
  ];

  const flag: string | undefined = block?.flag;
  return (
    <Card title={lane === "EXTERNAL" ? "Rating of record · bank rating system" : "Bank rating system · reference"}
      sub={view.data?.statement ?? (block ? `${block.jurisdiction}: ${block.mode}` : undefined)}
      right={lane === "EXTERNAL" ? <StatusChip status={flag} label={FLAG_LABEL[flag ?? ""] ?? flag} />
        : <SourceBadge source={systemCode ?? "bank rating system"} />}>
      <StatGrid>
        <Stat label={lane === "EXTERNAL" ? "Grade of record" : "Bank system's grade"}
          value={<GradeBadge grade={lane === "EXTERNAL" ? ofRec?.finalGrade : external?.mappedGrade} />} />
        <Stat label="System's own grade" value={external?.systemGrade ?? "Not stated"} />
        <Stat label="PD" value={lane === "EXTERNAL" ? (ofRec?.pd != null ? fmt.pct(ofRec.pd, 2) : "Not stated")
          : external?.pd != null ? fmt.pct(external.pd, 2) : "Not stated"} />
        <Stat label={lane === "EXTERNAL" ? "Helix · challenger" : "Helix · of record"} value={<GradeBadge grade={helix?.finalGrade} />} />
      </StatGrid>
      <div className="row mt-8">
        {external && <SourceBadge source={external.systemCode} asOf={external.ratedAt} />}
        {helix && <DeterministicBadge label={lane === "EXTERNAL" ? "HELIX · CHALLENGER" : "HELIX · OF RECORD"} />}
        {view.data?.authorisation && <HumanBadge label={`AUTHORISED BY ${String(view.data.authorisation.decidedBy).toUpperCase()}`} />}
      </div>
      {external && (
        <KeyValue keyPrefix="ext" items={[
          ["Mapping", external.mapping === "UNMAPPED" ? <StatusChip status="UNMAPPED" label="NO AUTHORED EQUIVALENCE" /> : "Authored equivalence"],
          ["PD source", external.pdSource ?? "Not stated"],
          ["System approval", external.approvalStatus ?? "Not stated"],
          ["Rationale", external.rationale ?? "Not stated"],
        ]} />
      )}
      {block?.noneReason && lane === "EXTERNAL" && <Notice kind="warn">{block.noneReason}</Notice>}
      {act.refusal && <RefusalNotice message={act.refusal} kind={act.refusalKind ?? undefined} />}

      <div className="row mt-12">
        <GateButton onClick={sendRequest} busy={act.busy} allowed={!requestBlock} reason={requestBlock}
          consequence={<>a rating request to {systemCode} with its payload hash</>} nextOwner={<>{systemCode} answers</>}>
          Request rating
        </GateButton>
        {lane === "EXTERNAL" && !pending && (
          <>
            <GateButton kind="subtle" onClick={() => propose("OVERRIDE")} busy={act.busy}
              allowed={!!external} reason={external ? null : "No grade from the bank system is on record to override"}
              consequence={<>an override proposal awaiting an authoriser</>} nextOwner={<>an authoriser other than you</>}>
              Propose override…
            </GateButton>
            <GateButton kind="subtle" onClick={() => propose("FALLBACK")} busy={act.busy}
              allowed={!!helix?.confirmed} reason={helix?.confirmed ? null : "Helix's rating must be confirmed before falling back to it"}
              consequence={<>a fallback proposal awaiting an authoriser</>} nextOwner={<>an authoriser other than you</>}>
              Propose fallback…
            </GateButton>
          </>
        )}
      </div>

      {pending && (
        <Notice kind="gate" lane="human" title={`${pending.kind} #${pending.id} awaiting authorisation`}>
          Grade <b>{pending.grade}</b> · {pending.reasonCode} · proposed by {pending.proposedBy}: “{pending.reason}”
          <div className="row mt-8">
            <GateButton onClick={() => decide(true)} busy={act.busy} allowed={!sameActor(actor, pending.proposedBy)}
              reason={sameActor(actor, pending.proposedBy) ? "You proposed it — a different person authorises it" : null}
              consequence={<>grade {pending.grade} on record, flagged</>} nextOwner={<>capital and pricing when next run</>}>
              Authorise
            </GateButton>
            <GateButton kind="subtle" onClick={() => decide(false)} busy={act.busy} allowed={!sameActor(actor, pending.proposedBy)}
              reason={sameActor(actor, pending.proposedBy) ? "You proposed it — a different person decides it" : null}
              consequence={<>the rejection in your name</>} nextOwner={<>the proposer</>}>
              Reject
            </GateButton>
          </div>
        </Notice>
      )}

      {requests.length > 0 && (
        <div className="mt-12">
          <DataTable minimal id="ext-rating-requests" columns={cols} rows={requests} rowKey={(r) => String(r.id)} />
        </div>
      )}
    </Card>
  );
}
