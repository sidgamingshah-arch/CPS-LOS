/**
 * Theme T1 — the Sharia board's review of an Islamic deal, on the Deal Workspace.
 *
 * The verdict is decision-service's own (GET /decision/api/sharia/{ref}), the very one routing reads: the card renders
 * it and never re-derives the rule. The buttons show why the signed-in person may not act BEFORE the click (the
 * convener does not vote, one vote per scholar, a closed, stale or voided round takes no vote, a board member holds
 * SHARIA_BOARD, the RM of record does not vote, the deal's lifecycle carries the stage, on a stage the workflow entered
 * again only its last convener convenes, a stage the workflow closed again opens no round, and an entry holding an
 * approval given on other pins takes no round on the pins as they stand); the server re-checks every rule.
 */
import { useState } from "react";
import { decision, sharia, type ShariaOpinion, type ShariaVerdict } from "../api";
import { LocalRoundView, localOpinionConfirm } from "./ShariaLocalRounds";
import { WORKFLOW_ADVANCE_ROLES } from "./ShariaAmendmentStatus";
import { useApp } from "../app-context";
import { sameActor } from "../authz";
import {
  Card, DataTable, ErrorState, GateButton, HumanBadge, KeyValue, LoadingState, Notice, RefusalNotice, StatusChip,
  useAction, useAsync, type Col, type Tone,
} from "../ui";

const STATUS_LABEL: Record<string, string> = {
  NOT_CONVENED: "Not convened",
  IN_REVIEW: "In review",
  APPROVED: "Approved by the board",
  REJECTED: "Rejected by the board",
  STALE: "Stale — the deal moved after the review",
};

const STATUS_TONE: Record<string, Tone> = {
  NOT_CONVENED: "neutral", IN_REVIEW: "info", APPROVED: "ok", REJECTED: "bad", STALE: "warn",
};

const minRationale = (v: unknown) => (String(v ?? "").trim().length < 10 ? "Give the reasoning (at least 10 characters)" : null);

/** Why the signed-in person may not convene the board now, or null. */
export function conveneBlock(v: ShariaVerdict | null | undefined, actor: string, decided?: boolean | null): string | null {
  if (!actor) return "Sign in as a named person first";
  if (!v) return "Reading the review…";
  if (v.refusal === "ISLAMIC_DEAL_MIXED") return v.reason || "The deal mixes Islamic and conventional facilities";
  if (v.status === "REJECTED") {
    return "The board rejected the structure — a dissent stands, so the board is not convened again; the RM may withdraw the deal";
  }
  if (decided === true) return "After the credit decision the board is convened through the re-review or an amendment's review";
  if (v.status === "STALE") {
    return "The review no longer covers the deal — a send-back of the workflow to or before the SHARIA_REVIEW stage voids this round, and the board is then convened again on the deal as it stands";
  }
  if (v.standingRound) return "After the credit decision the board is convened through the re-review or an amendment's review";
  if (v.status !== "NOT_CONVENED") return "The board is already convened on this deal — a send-back of the workflow voids this round";
  if (v.stageInFlow === false) {
    return "The deal's lifecycle carries no SHARIA_REVIEW stage for the Sharia board — the bank's WORKFLOW_DEFINITION adds it before the deal is created";
  }
  if (v.voidedRound?.stageClosed) {
    return `The workflow's SHARIA_REVIEW stage is ${v.voidedRound.liveStageStatus === "SKIPPED" ? "skipped" : "complete"} on its current entry and opens no new round there — a send-back of the workflow to or before the stage re-opens it, and the board is then convened again`;
  }
  if (v.currentPricing === "NOT_STATED") return v.currentPricingReason || "The price of record could not be read";
  if (v.currentPricingId == null || !v.currentAcceptedBy) {
    return "The price of record must be accepted by a named person before the board is convened";
  }
  const heldStale = (v.voidedRound?.heldOnEntry ?? []).filter((h) => h.samePins !== true);
  if (heldStale.length > 0) {
    return `The workflow holds the approval of ${heldStale.map((h) => h.voter).join(", ")} on the SHARIA_REVIEW stage's current entry, given on an earlier round on another price of record or other facilities — a round convened there would not count it, and the workflow takes no second vote there; a send-back of the workflow to before the SHARIA_REVIEW stage opens a fresh entry`;
  }
  const onlyBy = v.voidedRound?.reconveneOnlyBy;
  if (onlyBy && !sameActor(actor, onlyBy)) {
    return `Only ${onlyBy} may convene the next round on the re-entered SHARIA_REVIEW stage — the workflow lets only the person who convened its gate last re-arm it; a send-back to before the stage lets any holder of WORKFLOW_ADVANCE convene`;
  }
  return null;
}

/** Why the signed-in person may not vote now, or null. */
export function voteBlock(v: ShariaVerdict | null | undefined, actor: string, roles: string[]): string | null {
  if (!actor) return "Sign in as a named person first";
  if (!v) return "Reading the review…";
  if (v.status === "NOT_CONVENED") {
    return v.voidedRound
      ? `Round ${v.voidedRound.roundNo ?? ""} was voided by the workflow — the board is convened again before anyone votes`
      : "The board has not been convened";
  }
  if (v.status === "STALE") return "The review is stale: the price of record or the facilities moved after it";
  if (v.status === "APPROVED" || v.status === "REJECTED") return "The round is closed";
  if (v.status !== "IN_REVIEW") return "No Sharia review applies to this deal";
  if (v.engineStageStatus === "COMPLETE") {
    return "The workflow's round is complete and takes no further vote — a send-back voids it and the board is convened again";
  }
  if (roles.length > 0 && !roles.includes("SHARIA_BOARD")) {
    return `You (${actor}) do not hold SHARIA_BOARD — only a Sharia board member votes`;
  }
  if (sameActor(actor, v.rmOfRecord)) {
    return `You (${actor}) are the RM of record of this deal — a different person must give the opinion (SoD · RM ≠ SHARIA VOTER)`;
  }
  if (sameActor(actor, v.convenedBy)) {
    return `You (${actor}) convened this round — a different person must vote (SoD · CONVENER ≠ VOTER)`;
  }
  if ((v.opinions ?? []).some((o) => sameActor(o.voter, actor))) {
    return `You (${actor}) already gave an opinion in this round`;
  }
  // The workflow takes no second vote from one person on one entry of the stage: a vote it already holds there, but the
  // verdict does not count, blocks the click too (the engine would refuse it 403), with the reason shown before it.
  const held = (v.uncountedEngineVotes ?? []).find((u) => sameActor(u.voter, actor));
  if (held) {
    return held.basis === "OTHER_PINS"
      ? `The workflow already holds your (${actor}) approval on this entry of the SHARIA_REVIEW stage, given on another round's price and facilities — it is not counted here and the workflow takes no second vote from you on this entry; a send-back of the workflow to before the stage lets you give the opinion again`
      : `The workflow already holds your (${actor}) vote on this entry of the SHARIA_REVIEW stage, cast on its gate directly — it is not counted as a Sharia board opinion and the workflow takes no second vote from you on this entry`;
  }
  return null;
}

/** The note an opinion act answers with when the workflow recorded the vote on another entry of the stage, or null. */
export function recordedNoteOf(result: unknown): string | null {
  const note = (result as { recorded?: { note?: unknown } } | null | undefined)?.recorded?.note;
  return typeof note === "string" && note.trim() ? note : null;
}

/**
 * T3: why the signed-in person may not convene a re-review now, or null. A re-review is for a STALE review after the
 * credit decision (the server refuses it before a DECIDED decision, naming the send-back), never over a dissent.
 */
export function rereviewBlock(v: ShariaVerdict | null | undefined, actor: string, roles: string[],
  decided?: boolean | null): string | null {
  if (!actor) return "Sign in as a named person first";
  if (!v) return "Reading the review…";
  const open = (v.localRounds ?? []).find((r) => r.open);
  if (open) return `Round ${open.roundNo} is open — one round is open per deal at a time`;
  if (v.status === "REJECTED") return "The board rejected the deal — a dissent stands, so it is not re-reviewed";
  if (v.status !== "STALE") return "A re-review is for a STALE review after the credit decision";
  if (decided === false) {
    return "The credit decision is not taken yet — before it, a STALE review is re-reviewed through a send-back of the workflow to or before the SHARIA_REVIEW stage and the board's convene there";
  }
  if (decided === null && !v.standingRound) return "Whether the credit decision is taken could not be read — a re-review follows the decision";
  if (roles.length > 0 && !roles.some((r) => WORKFLOW_ADVANCE_ROLES.includes(r))) {
    return `You (${actor}) do not hold a role with WORKFLOW_ADVANCE — convening the board is that action`;
  }
  return null;
}

type StandingDissent = NonNullable<ShariaVerdict["standingDissents"]>[number];

export function ShariaBoardView({ verdict, actor, roles, busy, onConvene, onOpinion, recordedNote, onRereview,
  onLocalOpinion, decided }: {
  verdict: ShariaVerdict; actor: string; roles: string[]; busy?: boolean;
  /** Whether the deal's latest credit decision is DECIDED (null: it could not be read; absent: not asked). */
  decided?: boolean | null;
  onConvene: () => void; onOpinion: (outcome: "APPROVE" | "REJECT") => void;
  /** T3: convene a re-review of a STALE review after the credit decision. */
  onRereview?: () => void;
  /** T3: an opinion on a decision-local round. */
  onLocalOpinion?: (round: NonNullable<ShariaVerdict["localRounds"]>[number], outcome: "APPROVE" | "REJECT") => void;
  /** The server's note on the signed-in person's last opinion (`recorded.note`), when it landed on another entry. */
  recordedNote?: string | null;
}) {
  const v = verdict;
  const opinions = v.opinions ?? [];
  const standing = v.standingDissents ?? [];
  const uncounted = v.uncountedEngineVotes ?? [];
  const engineOnly = uncounted.filter((u) => u.basis !== "OTHER_PINS");
  const otherPins = uncounted.filter((u) => u.basis === "OTHER_PINS");
  const dissentCols: Col<StandingDissent>[] = [
    { key: "voter", header: "Scholar", render: (r) => <span className="ref">{r.voter}</span> },
    { key: "rationale", header: "Rationale", render: (r) => r.rationale || <span className="muted">Not stated</span> },
    { key: "castAt", header: "Given", render: (r) => r.castAt || <span className="muted">Not stated</span> },
  ];
  const cols: Col<ShariaOpinion>[] = [
    { key: "voter", header: "Scholar", render: (r) => <span className="ref">{r.voter}</span> },
    { key: "outcome", header: "Opinion", render: (r) => <StatusChip status={r.outcome === "APPROVE" ? "APPROVED" : "REJECTED"}
      tone={r.outcome === "APPROVE" ? "ok" : "bad"} label={r.outcome === "APPROVE" ? "Approve" : "Reject"} /> },
    { key: "rationale", header: "Rationale", render: (r) => r.rationale || <span className="muted">Not stated</span> },
    { key: "conditions", header: "Conditions", render: (r) => ((r.conditions ?? []).length > 0 ? (r.conditions ?? []).join("; ")
      : <span className="muted">None</span>) },
    { key: "castAt", header: "Given", render: (r) => r.castAt || <span className="muted">Not stated</span> },
  ];
  const cb = conveneBlock(v, actor, decided);
  const vb = voteBlock(v, actor, roles);
  return (
    <div data-sharia-card={v.status}>
      <div className="row">
        <StatusChip status={v.status} tone={STATUS_TONE[v.status] ?? "neutral"}
          label={v.status === "NOT_CONVENED" && v.voidedRound ? `Not convened — round ${v.voidedRound.roundNo ?? ""} voided`
            : STATUS_LABEL[v.status] ?? v.status} />
        {v.contract && <span className="muted">{v.contract}{v.nature ? ` (${v.nature.toLowerCase()})` : ""}</span>}
      </div>
      {v.reason && <Notice kind={v.status === "APPROVED" ? "info" : "warn"}>{v.reason}</Notice>}
      {v.islamicWindowNote && <Notice kind="info">{v.islamicWindowNote}</Notice>}
      <KeyValue keyPrefix="sharia" items={[
        ["Quorum", v.quorum != null ? `${v.approvals ?? 0} of ${v.quorum} approvals` : "Not convened"],
        ["Convened by", v.convenedBy ? <span className="ref">{v.convenedBy}</span> : "Not convened"],
        ["Price of record reviewed", v.pricingId != null ? `#${v.pricingId}${v.pricingAcceptedBy ? ` (accepted by ${v.pricingAcceptedBy})` : ""}`
          : "Not convened"],
        ["Price of record now", v.currentPricingId != null ? `#${v.currentPricingId}${v.currentAcceptedBy ? ` (accepted by ${v.currentAcceptedBy})`
          : " (not accepted)"}` : "Not stated"],
      ]} />
      <div className="row">
        <GateButton allowed={!cb} reason={cb} busy={busy}
          consequence="the board's round opens on the deal's SHARIA_REVIEW stage, pinned to the accepted price and the facilities as they stand; the convener does not vote"
          onClick={onConvene}>Convene the Sharia board…</GateButton>
        <GateButton allowed={!vb} reason={vb} busy={busy}
          consequence="your opinion is recorded with your name; the deal routes only when the quorum approves and no scholar dissents"
          onClick={() => onOpinion("APPROVE")}>Approve…</GateButton>
        <GateButton allowed={!vb} reason={vb} busy={busy} kind="ghost"
          consequence="one dissent rejects the review; the deal cannot route for its credit decision"
          onClick={() => onOpinion("REJECT")}>Reject…</GateButton>
      </div>
      {recordedNote && <Notice kind="info" title="Where the workflow recorded your opinion">{recordedNote}</Notice>}
      {standing.length > 0 && (
        <Notice kind="warn" title="Dissent held on another entry of the stage">
          <DataTable id="sharia-standing-dissents" minimal rows={standing} columns={dissentCols}
            rowKey={(r) => `${r.voter}-${r.castAt ?? ""}`} />
        </Notice>
      )}
      {uncounted.length > 0 && (
        <Notice kind="warn" title="Votes not counted">
          {engineOnly.length > 0 && <>
            {engineOnly.map((u) => `${u.voter} (${u.outcome === "APPROVE" ? "approve" : "reject"})`).join(", ")}
            {" — recorded on the workflow gate without a Sharia board opinion, so they do not count towards the review."}
          </>}
          {otherPins.map((u) => (
            <div key={`${u.voter}-${u.castAt ?? ""}`} data-uncounted-basis="OTHER_PINS">
              {`${u.voter} (${u.outcome === "APPROVE" ? "approve" : "reject"}) — ${u.reason || "given on an earlier round on another price of record or other facilities, so it does not count in this round."}`}
            </div>
          ))}
        </Notice>
      )}
      {opinions.length > 0 && <DataTable id="sharia-opinions" minimal rows={opinions} columns={cols}
        rowKey={(r) => `${r.voter}-${r.castAt ?? ""}`} />}
      {onRereview && (v.status === "STALE" || v.standingRound) && (
        <div className="row">
          <GateButton allowed={!rereviewBlock(v, actor, roles, decided)} reason={rereviewBlock(v, actor, roles, decided)} busy={busy}
            consequence="after the credit decision a decision-local round opens on the deal as it stands, pinned afresh; before it the server refuses and names the send-back"
            onClick={onRereview}>Convene a re-review…</GateButton>
        </div>
      )}
      {v.standingRound && (
        <KeyValue keyPrefix="sharia-standing" items={[
          ["Standing round", `Round ${v.standingRound.roundNo ?? ""} (${String(v.standingRound.kind ?? "").toLowerCase()})`],
          ["Re-review policy", v.reviewPolicy?.basis === "NOT_STATED" ? (v.reviewPolicy?.reason || "Not stated")
            : `${v.reviewPolicy?.rereviewScholarsMustDiffer ? "Scholars of the standing round must differ" : "Scholars may give an opinion again"}${v.reviewPolicy?.basis === "BUILT_IN_DEFAULT" ? " (built-in default)" : ""}`],
        ]} />
      )}
      {(v.localRounds ?? []).map((r) => (
        <LocalRoundView key={r.roundNo} round={r} actor={actor} roles={roles} rmOfRecord={v.rmOfRecord} busy={busy}
          mustDiffer={v.reviewPolicy ? (v.reviewPolicy.rereviewScholarsMustDiffer ?? null) : null}
          onOpinion={(round, outcome) => onLocalOpinion?.(round, outcome)} />
      ))}
    </div>
  );
}

/**
 * `refreshKey` changes whenever the workspace's own reads move (the price of record, its acceptance, the facilities),
 * so the verdict — and every reason shown before a click — is re-read with them.
 */
export function ShariaBoardCard({ reference, refreshKey, onChange }: {
  reference: string; refreshKey?: string; onChange?: () => void;
}) {
  const q = useAsync<ShariaVerdict>(() => sharia.verdict(reference), [reference, refreshKey]);
  // The credit decision decides which door re-convenes the board (a send-back before it, the re-review after it).
  const d = useAsync<boolean | null>(() => decision.latest(reference).then(
    (x: { status?: string } | null) => x?.status === "DECIDED",
    (e: { status?: number }) => (e?.status === 404 ? false : null)), [reference, refreshKey]);
  if (q.loading && !q.data) return <LoadingState label="Reading the Sharia review" />;
  if (q.error) return <ErrorState what="the Sharia review" error={q.error} onRetry={q.reload} />;
  if (!q.data) return null;
  const decided = d.loading && d.data === undefined ? null : (d.data ?? null);
  return <ShariaBoardCardBody reference={reference} verdict={q.data} decided={decided}
    onChanged={() => { q.reload(); d.reload(); onChange?.(); }} />;
}

/** The card for a verdict already read: nothing for a conventional deal (NOT_APPLICABLE), else the human gate. */
export function ShariaBoardCardBody({ reference, verdict, onChanged, decided }: {
  reference: string; verdict: ShariaVerdict; onChanged: () => void; decided?: boolean | null;
}) {
  const { actor, roles } = useApp();
  const act = useAction();
  const [recordedNote, setRecordedNote] = useState<string | null>(null);
  const v = verdict;
  if (v.status === "NOT_APPLICABLE") return null;
  const reload = onChanged;
  return (
    <Card title="Sharia board review"
      sub="An Islamic deal routes for its credit decision only after at least the quorum of Sharia scholars approves it, with no dissent, on the price of record they reviewed."
      right={<HumanBadge label="HUMAN GATE" />}>
      {act.refusal && <RefusalNotice message={act.refusal} kind={act.refusalKind ?? undefined}
        rule="SHARIA_BOARD · NOT THE CONVENER · NOT THE RM OF RECORD" />}
      <ShariaBoardView verdict={v} actor={actor} roles={roles} busy={act.busy} recordedNote={recordedNote} decided={decided}
        onConvene={() => act.run((i) => sharia.convene(reference, String(i?.note ?? "").trim(), actor), {
          confirm: {
            title: "Convene the Sharia board", confirmLabel: "Convene",
            fields: [{ name: "note", label: "Note to the board (optional)", kind: "textarea" }],
          },
          success: "The Sharia board is convened", onDone: () => { setRecordedNote(null); reload(); },
        })}
        onOpinion={(outcome) => act.run((i) => sharia.opinion(reference, {
          outcome, rationale: String(i?.rationale ?? "").trim(),
          conditions: String(i?.conditions ?? "").split("\n").map((c) => c.trim()).filter(Boolean),
        }, actor), {
          confirm: outcome === "REJECT"
            ? {
              title: "Reject the deal's Sharia review", confirmLabel: "Reject", tone: "danger",
              fields: [{ name: "rationale", label: "Why the structure is not permissible (at least 10 characters)", kind: "textarea",
                required: true, validate: minRationale }],
            }
            : {
              title: "Approve the deal's Sharia review", confirmLabel: "Approve",
              fields: [
                { name: "rationale", label: "Your reasoning (at least 10 characters)", kind: "textarea", required: true, validate: minRationale },
                { name: "conditions", label: "Conditions (one per line)", kind: "textarea" },
              ],
            },
          success: outcome === "REJECT" ? "Your dissent is recorded" : "Your approval is recorded",
          onDone: (r) => { setRecordedNote(recordedNoteOf(r)); reload(); },
        })}
        onRereview={() => act.run((i) => sharia.rereview(reference, String(i?.note ?? "").trim(), actor), {
          confirm: {
            title: "Convene a Sharia re-review", confirmLabel: "Convene",
            fields: [{ name: "note", label: "Note to the board (optional)", kind: "textarea" }],
          },
          success: "The Sharia board is convened on a re-review", onDone: () => reload(),
        })}
        onLocalOpinion={(round, outcome) => act.run((i) => sharia.opinion(reference, {
          outcome, rationale: String(i?.rationale ?? "").trim(), roundNo: round.roundNo,
          conditions: String(i?.conditions ?? "").split("\n").map((c) => c.trim()).filter(Boolean),
        }, actor), {
          confirm: localOpinionConfirm(round, outcome),
          success: outcome === "REJECT" ? "Your dissent is recorded" : "Your approval is recorded", onDone: () => reload(),
        })} />
    </Card>
  );
}
