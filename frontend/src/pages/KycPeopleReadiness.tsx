/**
 * The KYC sign-off people gate (Theme P week 4) — counterparty-service's own verdict, read from
 * GET /counterparty/api/individuals/kyc-readiness: whether the jurisdiction's INDIVIDUAL_IDENTITY_POLICY gate is in
 * force for this counterparty, and which of its people (by reference) or PERSON UBO nodes hold the sign-off back.
 *
 * The screen never re-derives the rule: the sign-off endpoint runs the same evaluation and refuses with
 * KYC_PEOPLE_NOT_VERIFIED. The hook only mirrors that verdict so the Verify KYC button can say why before the click.
 */
import { useQuery } from "@tanstack/react-query";
import { individuals } from "../api";
import { queryClient } from "../query";
import { useApp } from "../app-context";
import { Card, DataTable, DegradedNotice, DeterministicBadge, KeyValue, Notice, StatusChip, type Col, type Tone } from "../ui";

const GATE_WORDS: Record<string, string> = {
  OFF: "No people gate is configured",
  NOT_CONFIGURED: "No individuals policy is active",
  NOT_APPLICABLE: "The people gate does not apply to this counterparty",
  IN_FORCE: "The people gate is in force",
};

const BASIS_WORDS: Record<string, string> = {
  NO_GATE: "the individuals policy carries no KYC sign-off gate",
  NO_ACTIVE_POLICY: "no individuals policy is active",
  NO_PEOPLE: "the counterparty has no linked person and no PERSON UBO node",
  JURISDICTION_NOT_GATED: "no gate entry names this jurisdiction",
  NOT_YET_EFFECTIVE: "the gate is not yet effective",
  CREATED_BEFORE_EFFECTIVE_FROM: "the counterparty was created before the gate's effective date",
  PEOPLE_EVALUATED: "every person in a gated role was evaluated",
};

export type KycPeopleReadiness = {
  data: any | null;
  loading: boolean;
  error: string | null;
  errorStatus?: number;
  /** Why the sign-off would be refused for the people, or null (not blocked, or not readable by this person). */
  blockedReason: string | null;
  reload: () => void;
};

/**
 * The readiness verdict for one counterparty, on ONE shared query per counterparty and person: the People tab and the
 * Verify KYC button read the same answer, and a reload from either (a person linked or verified) refreshes both. A
 * person who may read neither people action gets no reason (the server decides at sign-off).
 */
export function useKycPeopleReadiness(cpId: number | null | undefined): KycPeopleReadiness {
  const { actor } = useApp();
  const key = ["kyc-people-readiness", cpId ?? null, actor] as const;
  const r = useQuery({ queryKey: key, queryFn: () => individuals.kycReadiness(cpId as number, actor), enabled: !!cpId });
  const e: any = r.error;
  const error = e ? String(e?.message ?? e) : null;
  const errorStatus = typeof e?.status === "number" ? e.status : undefined;
  let blockedReason: string | null = null;
  if (r.data?.blocked) {
    blockedReason = `Verify the counterparty's people before sign-off: ${(r.data.reasons ?? []).join("; ")}`;
  } else if (error && errorStatus === 502) {
    blockedReason = "Whether this counterparty's people must be verified before sign-off could not be read; the sign-off is refused until it can";
  } else if (error && errorStatus !== 403) {
    // any other failed read (an invalid policy 409, a directory outage, the network) is a reason too: the sign-off
    // would meet the same refusal. Only a 403 (a reader without the roles) leaves the server's own answer as the gate
    blockedReason = errorStatus === 409
      ? `The people gate refuses for now: ${error}`
      : "The counterparty's people readiness could not be read, so the sign-off may be refused; read it again before signing off";
  }
  const reload = () => { void queryClient.invalidateQueries({ queryKey: ["kyc-people-readiness", cpId ?? null] }); };
  return { data: r.data ?? null, loading: r.isFetching, error, errorStatus, blockedReason, reload };
}

function gateTone(gate?: string, blocked?: boolean): Tone {
  if (gate === "IN_FORCE") return blocked ? "bad" : "ok";
  return "neutral";
}

export default function KycPeopleReadinessCard({ readiness }: { readiness: KycPeopleReadiness }) {
  const d = readiness.data;
  if (readiness.error) {
    if (readiness.errorStatus === 403) return null;
    return <DegradedNotice source="KYC people readiness" error={readiness.error}>
      whether the people gate holds the KYC sign-off back is not shown</DegradedNotice>;
  }
  if (!d) return null;
  const persons: any[] = d.persons ?? [];
  const nodes: any[] = d.uboNodes ?? [];
  const pcols: Col<any>[] = [
    { key: "individualRef", header: "Person", render: (p) => <span className="ref">{p.individualRef}</span> },
    { key: "roles", header: "Gated roles", render: (p) => (p.roles ?? []).map((x: string) => x.replace(/_/g, " ")).join(", ") },
    { key: "idv", header: "ID&V", render: (p) => <StatusChip status={p.idv} label={String(p.idv ?? "NONE").replace(/_/g, " ")}
      tone={p.idv === "VERIFIED" ? "ok" : "warn"} /> },
    ...(d.entry?.requireScreening ? [{ key: "screening", header: "Screening", render: (p: any) => <StatusChip status={p.screening}
      label={String(p.screening ?? "NONE").replace(/_/g, " ")} tone={p.screening === "CLEAR" || p.screening === "DISPOSED" ? "ok" : "warn"} /> } as Col<any>] : []),
    { key: "reason", header: "Holds the sign-off back", render: (p) => p.passes ? <span className="muted">—</span> : p.reason },
  ];
  const ncols: Col<any>[] = [
    { key: "nodeKey", header: "UBO node", render: (n) => <span className="mono">{n.nodeKey}</span> },
    { key: "linked", header: "Linked person", render: (n) => n.linked ? <span className="ref">{n.individualRef}</span>
      : <span className="muted">No person linked</span> },
  ];
  return (
    <Card title="KYC sign-off: people" sub="The individuals policy's gate, as counterparty-service evaluates it at sign-off"
      right={<DeterministicBadge />}>
      <div className="stack kyc-people-readiness">
        <KeyValue items={[
          // ui-contract: allow tone-override — the gate's own verdict words are not in the shared status vocabulary
          ["Gate", <StatusChip key="g" status={d.gate} label={GATE_WORDS[d.gate] ?? d.gate} tone={gateTone(d.gate, d.blocked)} />],
          ["Basis", BASIS_WORDS[d.basis] ?? d.basis],
          ["Policy version", d.policyVersion != null ? `v${d.policyVersion}` : "Not stated"],
          ...(d.entry ? [["Applies to", `${String(d.entry.appliesTo).replace(/_/g, " ").toLowerCase()} from ${d.entry.effectiveFrom}`] as [string, string],
            ["Gated roles", (d.entry.roles ?? []).join(", ")] as [string, string],
            ["Screening required", d.entry.requireScreening ? "Yes: each gated person screened CLEAR or disposed on this counterparty" : "No"] as [string, string]] : []),
        ]} />
        {d.blocked && <Notice kind="warn" title="The KYC sign-off is held back by its people">
          {(d.reasons ?? []).join("; ")}</Notice>}
        {d.gate === "IN_FORCE" && persons.length > 0 && (
          <DataTable id={`kyc-people-${d.counterpartyId}`} rows={persons} rowKey={(p: any) => p.individualRef} columns={pcols} minimal />)}
        {d.gate === "IN_FORCE" && nodes.length > 0 && (
          <DataTable id={`kyc-nodes-${d.counterpartyId}`} rows={nodes} rowKey={(n: any) => n.nodeKey} columns={ncols} minimal />)}
      </div>
    </Card>
  );
}
