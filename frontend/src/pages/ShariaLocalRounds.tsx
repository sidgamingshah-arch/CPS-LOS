/**
 * Theme T3 — decision-local Sharia rounds (an amendment's review, a re-review after the credit decision).
 *
 * The rounds and their status are decision-service's own (GET /decision/api/sharia/{ref} `localRounds`, and
 * GET /decision/api/sharia/{ref}/amendments/{id}); nothing here re-derives a rule. The buttons show why the signed-in
 * person may not act BEFORE the click (a board member holds SHARIA_BOARD; never the convener, the RM of record or the
 * amendment's proposer; one opinion per scholar; a closed or stale round takes none); the server re-checks every rule,
 * the jurisdiction's SHARIA_REVIEW_POLICY included.
 */
import type { ShariaLocalRound } from "../api";
import { sameActor } from "../authz";
import { DataTable, GateButton, KeyValue, Notice, StatusChip, type Col, type Tone } from "../ui";

export const LOCAL_STATUS_LABEL: Record<string, string> = {
  IN_REVIEW: "In review",
  APPROVED: "Approved by the board",
  REJECTED: "Rejected by the board",
  STALE: "Stale — the pins moved after the round",
  CLOSED: "Closed — the amendment is no longer proposed",
  NOT_CONVENED: "Not convened",
  NOT_APPLICABLE: "No Sharia review applies",
  NOT_STATED: "Not stated",
};
export const LOCAL_STATUS_TONE: Record<string, Tone> = {
  IN_REVIEW: "info", APPROVED: "ok", REJECTED: "bad", STALE: "warn", CLOSED: "neutral", NOT_CONVENED: "neutral",
  NOT_APPLICABLE: "neutral", NOT_STATED: "neutral",
};

/** What one dissent does in this local round: an amendment round rejects the amendment, a re-review the deal. */
export function localRejectConsequence(r: Pick<ShariaLocalRound, "kind">): string {
  return r.kind === "AMENDMENT" ? "one dissent rejects this amendment" : "one dissent on a re-review rejects the deal";
}

/** Why the signed-in person may not give an opinion on this local round, or null. */
export function localVoteBlock(r: ShariaLocalRound, actor: string, roles: string[], rmOfRecord?: string | null,
  mustDiffer?: boolean | null): string | null {
  if (!actor) return "Sign in as a named person first";
  if (r.closedByVotes) return "The round is closed";
  if (r.status === "CLOSED") return r.reason || "The amendment is no longer proposed";
  if (r.status === "STALE") return r.reason || "The round no longer covers the deal";
  if (r.status !== "IN_REVIEW") return "The round takes no opinion";
  if (roles.length > 0 && !roles.includes("SHARIA_BOARD")) {
    return `You (${actor}) do not hold SHARIA_BOARD — only a Sharia board member gives an opinion`;
  }
  if (sameActor(actor, r.convenedBy)) return `You (${actor}) convened this round (SoD · CONVENER ≠ VOTER)`;
  if (rmOfRecord && sameActor(actor, rmOfRecord)) return `You (${actor}) are the RM of record (SoD · RM ≠ SHARIA VOTER)`;
  if (sameActor(actor, r.amendmentProposedBy)) return `You (${actor}) proposed the amendment (SoD · PROPOSER ≠ SHARIA VOTER)`;
  if ((r.opinions ?? []).some((o) => sameActor(o.voter, actor))) return `You (${actor}) already gave an opinion in this round`;
  // Absent (undefined) = the caller holds no policy fact; null = the policy could not be read, so it is not assumed off.
  if (mustDiffer !== undefined && mustDiffer !== false
    && (r.standingRoundScholars ?? []).some((s) => sameActor(s, actor))) {
    return `You (${actor}) gave an opinion in round ${r.standingRoundBefore ?? ""}, the standing round — the jurisdiction's SHARIA_REVIEW_POLICY requires other scholars`;
  }
  return null;
}

type Op = NonNullable<ShariaLocalRound["opinions"]>[number];

export function LocalRoundView({ round, actor, roles, rmOfRecord, busy, onOpinion, mustDiffer }: {
  round: ShariaLocalRound; actor: string; roles: string[]; rmOfRecord?: string | null; busy?: boolean;
  /** SHARIA_REVIEW_POLICY.rereviewScholarsMustDiffer (null: not stated, treated as on). */
  mustDiffer?: boolean | null;
  onOpinion: (round: ShariaLocalRound, outcome: "APPROVE" | "REJECT") => void;
}) {
  const r = round;
  const vb = localVoteBlock(r, actor, roles, rmOfRecord, mustDiffer);
  const cols: Col<Op>[] = [
    { key: "voter", header: "Scholar", render: (o) => <span className="ref">{o.voter}</span> },
    { key: "outcome", header: "Opinion", render: (o) => <StatusChip status={o.outcome === "APPROVE" ? "APPROVED" : "REJECTED"}
      tone={o.outcome === "APPROVE" ? "ok" : "bad"} label={o.outcome === "APPROVE" ? "Approve" : "Reject"} /> },
    { key: "rationale", header: "Rationale", render: (o) => o.rationale || <span className="muted">Not stated</span> },
    { key: "castAt", header: "Given", render: (o) => o.castAt || <span className="muted">Not stated</span> },
  ];
  return (
    <div data-sharia-local-round={r.roundNo} data-status={r.status}>
      <div className="row">
        <span className="ref">{`Round ${r.roundNo}`}</span>
        <span className="muted">{r.kind === "AMENDMENT" ? `Amendment #${r.amendmentId ?? ""}` : "Re-review after the decision"}</span>
        <StatusChip status={r.status} tone={LOCAL_STATUS_TONE[r.status] ?? "neutral"} label={LOCAL_STATUS_LABEL[r.status] ?? r.status} />
      </div>
      {r.reason && <Notice kind={r.status === "APPROVED" ? "info" : "warn"}>{r.reason}</Notice>}
      <KeyValue keyPrefix={`local-${r.roundNo}`} items={[
        ["Quorum", `${r.approvals ?? 0} of ${r.quorum} approvals`],
        ["Convened by", r.convenedBy ? <span className="ref">{r.convenedBy}</span> : "Not stated"],
        ["Price of record reviewed", r.pricingId != null ? `#${r.pricingId}` : "Not stated"],
      ]} />
      <div className="row">
        <GateButton allowed={!vb} reason={vb} busy={busy}
          consequence="your opinion is recorded with your name in this round; it closes at the quorum or at the first dissent"
          onClick={() => onOpinion(r, "APPROVE")}>Approve…</GateButton>
        <GateButton allowed={!vb} reason={vb} busy={busy} kind="ghost"
          consequence={localRejectConsequence(r)}
          onClick={() => onOpinion(r, "REJECT")}>Reject…</GateButton>
      </div>
      {(r.opinions ?? []).length > 0 && <DataTable id={`sharia-local-${r.roundNo}`} minimal rows={r.opinions ?? []} columns={cols}
        rowKey={(o) => `${o.voter}-${o.castAt ?? ""}`} />}
    </div>
  );
}

const minRationale = (v: unknown) => (String(v ?? "").trim().length < 10 ? "Give the reasoning (at least 10 characters)" : null);

/** The confirm spec for an opinion on a local round (shared by the board card and the amendment status). */
export function localOpinionConfirm(round: ShariaLocalRound, outcome: "APPROVE" | "REJECT") {
  return outcome === "REJECT"
    ? {
      title: `Reject round ${round.roundNo}`, confirmLabel: "Reject", tone: "danger" as const,
      fields: [{ name: "rationale", label: "Why it is not permissible (at least 10 characters)", kind: "textarea" as const,
        required: true, validate: minRationale }],
    }
    : {
      title: `Approve round ${round.roundNo}`, confirmLabel: "Approve",
      fields: [
        { name: "rationale", label: "Your reasoning (at least 10 characters)", kind: "textarea" as const, required: true,
          validate: minRationale },
        { name: "conditions", label: "Conditions (one per line)", kind: "textarea" as const },
      ],
    };
}
