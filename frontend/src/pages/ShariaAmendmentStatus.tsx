/**
 * Theme T3 — an amendment's Sharia review, beside the amendment on Structuring.
 *
 * The verdict is decision-service's own (GET /decision/api/sharia/{ref}/amendments/{id}), the very one the amendment's
 * approval reads: nothing for a conventional facility; otherwise its status, the convene action (a person holding
 * WORKFLOW_ADVANCE, on a PROPOSED amendment) and its latest round's opinions. The reasons are shown before the click;
 * the server re-checks every rule.
 */
import { sharia, type ShariaAmendmentVerdict, type ShariaLocalRound } from "../api";
import { useApp } from "../app-context";
import { GateButton, Notice, RefusalNotice, StatusChip, useAction, useAsync } from "../ui";
import { LOCAL_STATUS_LABEL, LOCAL_STATUS_TONE, LocalRoundView, localOpinionConfirm } from "./ShariaLocalRounds";

/** The roles helix-common ProtectedAction.WORKFLOW_ADVANCE names (the server re-checks it). */
export const WORKFLOW_ADVANCE_ROLES = ["RM", "CREDIT_OPS", "CREDIT_OFFICER", "CREDIT_HEAD", "RM_HEAD", "TREASURY_OPS",
  "CAD_OPS", "COLLECTIONS_OPS", "CREDIT_COMMITTEE"];

/** Why the signed-in person may not convene the board on this amendment now, or null. */
export function amendmentConveneBlock(v: ShariaAmendmentVerdict, actor: string, roles: string[]): string | null {
  if (!actor) return "Sign in as a named person first";
  if (v.amendmentStatus !== "PROPOSED") return "The board reviews a PROPOSED amendment only";
  if (v.status === "IN_REVIEW") return "The board's round on this amendment is open";
  if (v.status === "APPROVED") return "The board approved this amendment";
  if (v.status === "REJECTED") return "The board rejected this amendment — a dissent stands";
  if (v.dealStatus && v.dealStatus !== "APPROVED") {
    return `The board reviews an amendment only on an approved deal, and the deal's review reads ${v.dealStatus}${v.dealReason ? ` — ${v.dealReason}` : ""}`;
  }
  if (v.liveMurabahaTrade) {
    return `The Murabaha holds ${v.liveMurabahaTrade}: the bank ordered, owns or sold the commodity at the amount of record, so the amendment is not reviewed`;
  }
  if (roles.length > 0 && !roles.some((r) => WORKFLOW_ADVANCE_ROLES.includes(r))) {
    return `You (${actor}) do not hold a role with WORKFLOW_ADVANCE — convening the board is that action`;
  }
  return null;
}

/** The amendment's Sharia status for a verdict already read (pure: the stack-free suite renders it from fakes). */
export function ShariaAmendmentStatusView({ verdict, actor, roles, busy, refusal, refusalKind, onConvene, onOpinion }: {
  verdict: ShariaAmendmentVerdict; actor: string; roles: string[]; busy?: boolean; refusal?: string | null;
  refusalKind?: string; onConvene: () => void;
  onOpinion: (round: ShariaLocalRound, outcome: "APPROVE" | "REJECT") => void;
}) {
  const v = verdict;
  if (v.status === "NOT_APPLICABLE") return null;
  const latest: ShariaLocalRound | undefined = (v.rounds ?? [])[(v.rounds ?? []).length - 1];
  const cb = amendmentConveneBlock(v, actor, roles);
  return (
    <div data-sharia-amendment={v.amendmentId} data-status={v.status}>
      <StatusChip status={v.status} tone={LOCAL_STATUS_TONE[v.status] ?? "neutral"}
        label={`Sharia: ${LOCAL_STATUS_LABEL[v.status] ?? v.status}`} title={v.reason ?? undefined} />
      {refusal && <RefusalNotice message={refusal} kind={refusalKind as never}
        rule="WORKFLOW_ADVANCE CONVENES · SHARIA_BOARD VOTES · NOT THE PROPOSER" />}
      {v.status !== "APPROVED" && v.reason && <Notice kind="warn">{v.reason}</Notice>}
      {v.amendmentStatus === "PROPOSED" && v.status !== "IN_REVIEW" && (
        <GateButton size="sm" allowed={!cb} reason={cb} busy={busy}
          consequence="a decision-local round opens on the amendment as proposed, pinned to the price of record and the concessions"
          onClick={onConvene}>
          Convene the Sharia board…
        </GateButton>
      )}
      {latest && latest.status === "IN_REVIEW" && (
        <LocalRoundView round={latest} actor={actor} roles={roles} rmOfRecord={v.rmOfRecord} busy={busy}
          mustDiffer={v.reviewPolicy ? (v.reviewPolicy.rereviewScholarsMustDiffer ?? null) : undefined}
          onOpinion={onOpinion} />
      )}
    </div>
  );
}

export function ShariaAmendmentStatus({ reference, amendmentId, onChange }: {
  reference: string; amendmentId: number; onChange?: () => void;
}) {
  const q = useAsync<ShariaAmendmentVerdict>(() => sharia.amendmentVerdict(reference, amendmentId), [reference, amendmentId]);
  const { actor, roles } = useApp();
  const act = useAction();
  if (q.error) return <span className="muted small">Sharia review: Not stated</span>;
  const v = q.data;
  if (!v) return null;
  const reload = () => { q.reload(); onChange?.(); };
  return (
    <ShariaAmendmentStatusView verdict={v} actor={actor} roles={roles} busy={act.busy} refusal={act.refusal}
      refusalKind={act.refusalKind ?? undefined}
      onConvene={() => act.run(() => sharia.conveneAmendment(reference, amendmentId, "", actor),
        { success: "The Sharia board is convened on the amendment", onDone: reload })}
      onOpinion={(r, outcome) => act.run((i) => sharia.opinion(reference, {
        outcome, rationale: String(i?.rationale ?? "").trim(), roundNo: r.roundNo,
        conditions: String(i?.conditions ?? "").split("\n").map((c) => c.trim()).filter(Boolean),
      }, actor), {
        confirm: localOpinionConfirm(r, outcome),
        success: outcome === "REJECT" ? "Your dissent is recorded" : "Your approval is recorded", onDone: reload,
      })} />
  );
}
