/**
 * The four DoA outcomes as named-human actions — shared by the Decision Cockpit's decision bar and
 * the Committee Room's vote card, so both screens label and post the same codes (contract §11:
 * Approve · Approve with conditions · Decline · Refer back; DECLINE is "Decline", never "Reject").
 *
 * Each outcome opens an outcome-summary confirm FIRST (contract §7.2): the rationale is typed in
 * that dialog (mandatory), conditions are mandatory for a conditional approval, and Cancel sends
 * no request (useAction). The caller posts the outcome with ctx.actor; the server resolves the
 * qualifying role from the verified identity and stays authoritative on authority and SoD.
 *
 * With `coiGate` (the decision's own requireCoiAttestation), an approver with no conflict-of-interest declaration
 * on the deal meets the pre-vote prompt first (coi-prompt.tsx); the server's COI refusal stays the gate.
 */
import React from "react";
import { GateButton, HumanBadge, NavLink, RefusalNotice, useAction, type AskResult } from "../ui";
import { useCoiPreVote, type CoiGate } from "./coi-prompt";
import { chosenReasonCode, reasonCodeFields, useReasonCodes, withReasonCodeNotice } from "../components/ReasonCodePicker";

export type OutcomeCode = "APPROVE" | "CONDITIONAL_APPROVE" | "DECLINE" | "REFER";

export const OUTCOMES: { code: OutcomeCode; label: string; kind: string }[] = [
  { code: "APPROVE", label: "Approve", kind: "" },
  { code: "CONDITIONAL_APPROVE", label: "Approve with conditions", kind: "ghost" },
  { code: "DECLINE", label: "Decline", kind: "danger" },
  { code: "REFER", label: "Refer back", kind: "subtle" },
];

/** The glossary label for an outcome code (raw codes never reach the screen). */
export function outcomeLabel(code?: string | null): string {
  return OUTCOMES.find((o) => o.code === code)?.label ?? (code ? String(code).replace(/_/g, " ") : "—");
}

/** `reasonCode`: a DECLINE_REASON code, set only on a DECLINE and only when one was chosen (else absent). */
export type OutcomeInput = { outcome: OutcomeCode; rationale: string; conditions: string[]; reasonCode?: string };

/**
 * The decide body for an outcome. With no reason code chosen it is exactly the body sent before the picker existed
 * (the key is left out); a code is sent only on a DECLINE.
 */
export function decideBody(o: OutcomeInput, role: string | null | undefined): Record<string, unknown> {
  return {
    outcome: o.outcome, role, rationale: o.rationale, conditions: o.conditions,
    ...(o.outcome === "DECLINE" && o.reasonCode ? { reasonCode: o.reasonCode } : {}),
  };
}

/**
 * Outcome buttons. `onDecide` performs the write (with ctx.actor); `allowed` / `reason` carry the
 * client-side SoD pre-check as visible text. `summary` is shown in every confirm dialog — the deal,
 * the authority it is decided at, and the figures it is decided on.
 */
export function DecisionOutcome({
  onDecide, allowed = true, reason, summary, verb = "decision", rule, success, reload, consequenceFor, coiGate,
  declineReasonCodes = false,
}: {
  onDecide: (input: OutcomeInput) => Promise<unknown>;
  allowed?: boolean;
  reason?: string | null;
  summary: React.ReactNode;
  /** "decision" (Cockpit) or "vote" (Committee) — the dialog and toast wording. */
  verb?: "decision" | "vote";
  /** The SoD rule chip shown on an inline refusal, e.g. "ROUTER ≠ VOTER". */
  rule?: string;
  success?: (o: OutcomeCode) => string;
  reload?: () => void;
  /**
   * What this outcome records and who acts next (contract §7.2a), stated by the page that knows the
   * decision (single signatory or a committee vote, and the round's approvals / quorum). Without it,
   * ui.tsx's per-label default applies to "Record: …" and a vote states none.
   */
  consequenceFor?: (o: OutcomeCode) => { consequence?: React.ReactNode; nextOwner?: React.ReactNode } | undefined;
  /**
   * The decision's conflict-of-interest requirement (its own `requireCoiAttestation`) and the deal. When it is
   * required and the signed-in approver has no declaration recorded, an outcome click first opens the pre-vote
   * prompt (coi-prompt.tsx) — a front for the server's refusal, never the gate: the outcome is still posted and
   * the server still decides.
   */
  coiGate?: CoiGate;
  /**
   * Offer the optional DECLINE_REASON picker on a Decline (Theme K). Only for a single-signatory decide: the server
   * refuses a reason code on a committee vote (REASON_CODE_COMMITTEE_UNSUPPORTED), so a vote never offers one.
   */
  declineReasonCodes?: boolean;
}) {
  const { run, busy, refusal, refusalKind } = useAction();
  const declineCodes = useReasonCodes("DECLINE_REASON", declineReasonCodes);
  const coiPre = useCoiPreVote(coiGate, verb);
  const pending = React.useRef(false);
  const record = (o: (typeof OUTCOMES)[number]) => run(
    (input?: AskResult) => {
      const rationale = String(input?.rationale ?? "").trim();
      const conditions = String(input?.conditions ?? "").split("\n").map((s) => s.trim()).filter(Boolean);
      const reasonCode = o.code === "DECLINE" && declineReasonCodes ? chosenReasonCode(input?.reasonCode) : undefined;
      return onDecide({ outcome: o.code, rationale, conditions, ...(reasonCode ? { reasonCode } : {}) });
    },
    {
      confirm: {
        title: `${o.label} — record your ${verb}`,
        // On a Decline whose DECLINE_REASON list could not be read the body says so (a DegradedNotice naming the list);
        // every other dialog's body is the summary itself, unchanged.
        body: o.code === "DECLINE" && declineReasonCodes ? withReasonCodeNotice(summary, "DECLINE_REASON", declineCodes) : summary,
        confirmLabel: verb === "vote" ? `Cast vote: ${o.label}` : `Record: ${o.label}`,
        tone: o.code === "DECLINE" ? "danger" : "default",
        wide: true,
        ...(consequenceFor?.(o.code) ?? {}),
        fields: [
          { name: "rationale", label: "Rationale (audited)", kind: "textarea", required: true,
            placeholder: "The basis for this outcome" },
          ...(o.code === "CONDITIONAL_APPROVE"
            ? [{ name: "conditions", label: "Conditions (one per line)", kind: "textarea" as const, required: true,
                 validate: (v: string | boolean) =>
                   String(v ?? "").split("\n").some((s) => s.trim()) ? null : "At least one condition" }]
            : []),
          ...(o.code === "DECLINE" && declineReasonCodes ? reasonCodeFields("DECLINE_REASON", declineCodes) : []),
        ],
      },
      success: () => (success ? success(o.code) : `${verb === "vote" ? "Vote" : "Decision"} recorded: ${o.label}`),
      reload,
    },
  );
  const decide = async (o: (typeof OUTCOMES)[number]) => {
    if (pending.current) return;
    pending.current = true;
    try {
      // Required and none recorded: the declaration first (Cancel casts nothing); otherwise straight to the outcome.
      if (await coiPre.ensure()) await record(o);
    } finally {
      pending.current = false;
    }
  };
  return (
    <div className="stack">
      <div className="row">
        <HumanBadge label="NAMED HUMAN DECIDES" />
        {OUTCOMES.map((o) => (
          <GateButton key={o.code} kind={o.kind} allowed={allowed} reason={null} busy={busy || coiPre.busy}
            onClick={() => { void decide(o); }}>{o.label}</GateButton>
        ))}
      </div>
      {!allowed && reason && <span className="gate-reason">{reason}</span>}
      {allowed && coiPre.missing && (
        <span className="small muted" data-coi-required="">
          A conflict-of-interest declaration is required on this deal before you {verb === "vote" ? "vote" : "decide"}; you have
          none recorded, so you will be asked for it first.
        </span>
      )}
      {coiPre.refusal && <RefusalNotice message={coiPre.refusal} kind={coiPre.refusalKind ?? undefined} />}
      {refusal && <RefusalNotice message={refusal} rule={refusalKind === "sod" ? rule : undefined} kind={refusalKind ?? undefined} />}
      {refusal && /conflict[- ]of[- ]interest|\bCOI\b|attestation/i.test(refusal) && (
        <span className="small">The DoA pack requires a conflict-of-interest declaration first —{" "}
          <NavLink to="coi">Conflict of Interest →</NavLink></span>
      )}
    </div>
  );
}
