/**
 * Per-person screening (Theme P week 4) — one person on ONE counterparty, through the governed SCREENING domain the
 * individuals policy names (GET / POST /counterparty/api/individuals/{ref}/screening).
 *
 * The state is counterparty-service's own derivation, never re-derived here: CLEAR, MATCH OPEN (a hit still open on
 * the counterparty), MATCH EXIT, DISPOSED, STALE (the identity was corrected since), EXPIRED or NONE. A screening asked
 * on another counterparty does not count here. The hits land on the counterparty's screening list, where a named person
 * disposes of each; nothing on this card writes a KYC status, the counterparty master or the person.
 */
import { individuals, fmt } from "../api";
import { useApp } from "../app-context";
import {
  Card, DataTable, DegradedNotice, DeterministicBadge, GateButton, KeyValue, Notice, RefusalNotice, StatusChip,
  useAction, useAsync, type Col, type Tone,
} from "../ui";

const MAINTAIN_ROLES = ["RM", "RM_HEAD", "ANALYST", "CREDIT_OPS", "COMPLIANCE"];
const FETCH_ROLES = ["RM", "ANALYST", "CREDIT_OPS", "CREDIT_OFFICER", "COMPLIANCE", "PORTFOLIO"];

const STATE_WORDS: Record<string, string> = {
  NONE: "Not screened on this counterparty",
  CLEAR: "Clear",
  MATCH_OPEN: "Match open",
  MATCH_EXIT: "Match: relationship exit",
  DISPOSED: "Matches disposed",
  STALE: "Stale: the identity was corrected since",
  EXPIRED: "Expired",
};

function stateTone(s?: string | null): Tone {
  switch (s) {
    case "CLEAR": case "DISPOSED": return "ok";
    case "MATCH_OPEN": case "MATCH_EXIT": return "bad";
    case "STALE": case "EXPIRED": return "warn";
    default: return "neutral";
  }
}

function ScreeningChip({ state }: { state?: string | null }) {
  const s = state || "NONE";
  // ui-contract: allow tone-override — the screening states are not in the shared status vocabulary
  return <StatusChip status={s} label={STATE_WORDS[s] ?? s.replace(/_/g, " ")} tone={stateTone(s)} />;
}

export default function IndividualScreening({ cpId, person, policy, policyRead, onChange }:
  { cpId: number; person: any; policy: any; policyRead?: { loading?: boolean; error?: string | null }; onChange?: () => void }) {
  const { actor, roles } = useApp();
  const ref = person.individualRef ?? person.reference;
  const configured = !!policy?.screening;
  const read = useAsync<any>(() => (configured ? individuals.screening(ref, cpId, actor) : Promise.resolve(null)),
    [ref, cpId, actor, configured]);
  const { run, busy, refusal } = useAction();
  // the policy not read yet, or not readable, is never "not configured" (review F4)
  if (!configured && policyRead?.error) {
    return <DegradedNotice source="Individuals policy" error={policyRead.error}>whether per-person screening is configured is not shown</DegradedNotice>;
  }
  if (!configured && policyRead?.loading) return null;
  if (!configured) {
    return <Notice kind="info" title="Per-person screening is not configured">
      The individuals policy names no screening domain, so people are screened only with their counterparty.</Notice>;
  }
  if (read.errorStatus === 403) return null;
  const mayMaintain = (roles ?? []).some((r) => MAINTAIN_ROLES.includes(r));
  const mayFetch = (roles ?? []).some((r) => FETCH_ROLES.includes(r));
  const reason = mayMaintain && mayFetch ? null
    : "A person holding individual-maintain and external-data-fetch (RM, analyst, credit ops, compliance) screens a person";
  const st = read.data?.screening ?? null;
  const rows: any[] = read.data?.screenings ?? [];
  const reload = () => { read.reload(); onChange?.(); };
  const screen = () => run(() => individuals.screen(ref, cpId, actor), {
    confirm: { title: `Screen ${ref}`, confirmLabel: "Screen",
      body: "The person's name (and nationality) is sent to the screening provider through the governed external data hub, a metered call. The date of birth is never sent. Any hit lands OPEN on this counterparty's screening list." },
    success: (r: any) => `Screened: ${String(r?.result ?? "").toLowerCase()}`, conflict: (m: string) => m, reload,
  });
  const cols: Col<any>[] = [
    { key: "id", header: "Screening", render: (r) => <span className="ref">#{r.id}</span> },
    { key: "result", header: "Result", render: (r) => <span className="stack"><span>{r.result === "CLEAR" ? "No hit" : `${r.matchCount} hit(s)`}</span>
      {r.outcome === "REPEATED_CURRENT" && <span className="muted small">the provider repeated the current record</span>}
      {r.outcome === "ADOPTED_CURRENT" && <span className="muted small">the provider repeated the record an earlier, refused screening of this person landed</span>}
      {r.identityUnchanged === false && <span className="small">⚠ the identity was corrected since</span>}</span> },
    { key: "providerCode", header: "Provider", render: (r) => <span className="stack"><span>{r.providerCode ?? "—"}</span>
      <span className="muted small">asked on {r.subjectMasked ?? "—"}</span></span> },
    { key: "recordedAt", header: "Recorded", nowrap: true, render: (r) => <span className="stack"><span>{fmt.dateTime(r.recordedAt)}</span>
      <span className="muted small">by {r.requestedBy}</span></span> },
  ];
  return (
    <Card title={`Screening · ${ref}`} sub="Sanctions and watch lists, for this counterparty only. Hits are disposed of on the counterparty's screening list."
      right={<DeterministicBadge />}>
      <div className="stack individual-screening">
        {read.error && <DegradedNotice source="Person screening" error={read.error}>the person's screening state is not shown</DegradedNotice>}
        {st && <KeyValue items={[["State", <ScreeningChip key="s" state={st.state} />],
          ["Valid until", st.validUntil ? fmt.date(st.validUntil) : "—"],
          ["Open hits", st.openHits != null ? String(st.openHits) : "—"]]} />}
        {st?.state === "MATCH_OPEN" && <Notice kind="warn" title="An open match holds this counterparty's KYC sign-off back">
          Dispose of the hit on the counterparty's screening list.</Notice>}
        <DataTable id={`person-screening-${ref}-${cpId}`} rows={rows} loading={read.loading} rowKey={(r: any) => String(r.id)} columns={cols} minimal />
        <div className="row">
          <GateButton allowed={!reason} reason={reason} busy={busy}
            consequence="a metered screening call; any hit lands OPEN on the counterparty" onClick={screen}>Screen person</GateButton>
        </div>
        {refusal && <RefusalNotice message={refusal} />}
      </div>
    </Card>
  );
}
