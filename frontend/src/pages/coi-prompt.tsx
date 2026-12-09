/**
 * The pre-vote conflict-of-interest prompt (docs/WORKBENCH-IA-PLAN.md §3 correction 7; Decision & Committee).
 *
 * The SERVER is the gate: when the deal's DoA pack sets require_coi_attestation, DecisionService captures it on the
 * decision (`requireCoiAttestation`) and refuses a decision or a committee vote (403) from an approver who holds no
 * ATTESTED, non-CONFLICTED declaration on the deal (CoiService.assertCleared). This prompt is only a front for that
 * refusal, so the approver meets the requirement BEFORE typing a rationale:
 *
 *   - attestation not required (the flag is off or absent), or the approver already holds a live (ATTESTED)
 *     declaration of ANY kind on the deal → nothing changes: the outcome dialog opens as before, and the server
 *     judges the declaration (a CONFLICTED one is still refused there, with its own message);
 *   - required and none recorded → the outcome control first opens a useConfirm dialog that says a declaration is
 *     required, links to the Conflict of Interest tab (carrying the deal), and offers the declaration inline — the
 *     same POST /decision/api/coi the Conflict of Interest screen makes, as the signed-in identity (ctx.actor) and
 *     with a role the identity holds. Cancel records nothing and casts nothing. A recorded NONE / DECLARED_MANAGED
 *     continues to the outcome dialog; a CONFLICTED one stops there (it never clears the approver to vote);
 *   - the declarations cannot be read → the prompt stands aside and the server decides (its refusal names the
 *     declaration, and DecisionOutcome links to the tab).
 * The declarations are re-read on every click, so a declaration made elsewhere is seen; the vote itself is ALWAYS
 * sent to the server once the approver goes ahead — the prompt never skips the call because it believes the
 * declaration is in place.
 */
import { useCallback, useMemo, type MouseEvent } from "react";
import { coi } from "../api";
import { useApp } from "../app-context";
import { authorityLabel, sameActor } from "../authz";
import { term } from "../nomenclature";
import { screenMeta } from "../screens";
import { NavLink, Notice, dismissConfirm, useAction, useAsync, useCanOpen, type AskSpec } from "../ui";

/** The three declarations (no CODE_VALUE domain exists for them yet: backend follow-up COI_DECLARATION). */
export const COI_DECLARATIONS = [
  { code: "NONE", label: "None — no conflict" },
  { code: "DECLARED_MANAGED", label: "Declared · managed" },
  { code: "CONFLICTED", label: "Conflicted" },
];
export const coiDeclarationLabel = (c: string | null | undefined) => COI_DECLARATIONS.find((d) => d.code === c)?.label ?? String(c ?? "—");

/** True when `actor` holds a live (ATTESTED) declaration on the deal — of any kind: the server judges which clears. */
export function hasLiveDeclaration(rows: readonly any[] | null | undefined, actor: string): boolean {
  return (rows ?? []).some((r) => sameActor(r?.actor, actor) && String(r?.status ?? "").toUpperCase() === "ATTESTED");
}

export type CoiGate = {
  /** The decision's own `requireCoiAttestation` (captured from the DoA pack at routing). */
  required: boolean;
  /** The deal the declaration is made on (subjectRef; subjectType "application", as the COI screen). */
  reference: string;
};

/**
 * The pre-vote prompt for one outcome control. `ensure()` resolves true when the outcome dialog may open (nothing
 * required, a declaration already recorded, the declarations unreadable, or one just recorded that is not
 * CONFLICTED) and false when the approver cancelled the prompt, the declaration was refused, or it is CONFLICTED.
 * `missing` is the render-time read: required and none recorded (false while unknown).
 */
export function useCoiPreVote(gate: CoiGate | undefined, verb: "decision" | "vote") {
  const { actor, roles } = useApp();
  const required = !!gate?.required && !!gate.reference;
  const reference = gate?.reference ?? "";
  const mine = useAsync<any[] | null>(() => (required ? coi.list(reference) : Promise.resolve(null)), [required, reference]);
  const missing = required && !mine.loading && !mine.error && Array.isArray(mine.data) && !hasLiveDeclaration(mine.data, actor);
  const { run, busy, refusal, refusalKind } = useAction();
  const canCoi = useCanOpen("coi");
  const coiLabel = term(screenMeta("coi")?.label ?? "Conflict of Interest");
  const act = verb === "vote" ? "vote" : "decide";

  const spec = useMemo((): AskSpec => {
    // A link that leaves the screen first cancels this dialog (as its Cancel would: nothing is recorded or cast).
    const leave = (e: MouseEvent) => {
      if (e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
      dismissConfirm();
    };
    return {
      title: "Conflict-of-interest declaration required",
      body: (
        <div className="stack" data-coi-prompt="">
          <Notice kind="warn">
            This decision's DoA pack requires every approver to declare any conflict of interest on the deal before they {act}.
            You (<span className="ref">{actor}</span>) have no declaration recorded on <span className="ref">{reference}</span>.
          </Notice>
          <span>
            Record it below{canCoi ? <>, or on the{" "}
              <span onClickCapture={leave}><NavLink to="coi" deal={reference}>{coiLabel}</NavLink></span> tab</> : null}
            {" "}— then the {verb} dialog opens. The server checks the declaration when you {act}.
          </span>
          <span className="small muted">A Conflicted declaration is recorded for the trail; it does not clear you to {act}.</span>
        </div>
      ),
      confirmLabel: verb === "vote" ? "Record declaration, then vote" : "Record declaration, then decide",
      cancelLabel: "Not now",
      consequence: <>your own conflict-of-interest declaration on <span className="ref">{reference}</span>, as <span className="ref">{actor}</span></>,
      nextOwner: verb === "vote" ? "your committee vote, checked against this declaration" : "your decision, checked against this declaration",
      fields: [
        { name: "declaration", label: "Declaration", kind: "select", required: true, options: COI_DECLARATIONS, placeholder: "Select a declaration" },
        ...(roles.length > 0
          ? [{ name: "role", label: "Role", kind: "select" as const, options: roles.map((r) => ({ code: r, label: authorityLabel(r) })),
               placeholder: "Select your role", hint: "One of the roles you hold (optional)" }]
          : []),
        { name: "note", label: "Note", kind: "text", placeholder: "Optional context" },
      ],
    };
  }, [act, actor, canCoi, coiLabel, reference, roles, verb]);

  const ensure = useCallback(async (): Promise<boolean> => {
    if (!required) return true;
    let rows: any[];
    try {
      rows = await coi.list(reference);
    } catch {
      // Unreadable: the prompt stands aside and the server's own gate decides (its refusal names the declaration).
      return true;
    }
    if (hasLiveDeclaration(rows, actor)) return true;
    const recorded = await run((input) => coi.attest({
      subjectType: "application", subjectRef: reference,
      role: input?.role ? String(input.role) : undefined,
      declaration: String(input?.declaration ?? ""),
      note: String(input?.note ?? "").trim() || undefined,
    }, actor), {
      confirm: spec,
      success: (a: any) => `Declaration recorded: ${coiDeclarationLabel(a?.declaration)}`,
      reload: mine.reload,
    });
    if (!recorded) return false;
    // A CONFLICTED declaration is recorded for the trail and never clears the approver: the outcome dialog stays shut.
    return String(recorded?.declaration ?? "").toUpperCase() !== "CONFLICTED";
  }, [actor, mine.reload, reference, required, run, spec]);

  return { ensure, busy, missing, refusal, refusalKind };
}
