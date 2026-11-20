/**
 * The rating-confirm maker ≠ checker pre-check, shared by Risk Lab (Approve score) and the Deal
 * Workspace (Confirm rating) so the same act is never allowed on one screen and refused on the other.
 *
 * Mirrors RiskService.confirm: the server refuses the confirmer who OVERRODE the rating
 * (`overriddenBy`, whatever the `overridden` flag says) and the confirmer who last MOVED the grade
 * of record through a confirmed rating modifier (`gradeMovedBy`). The server stays authoritative;
 * this only says so before the click.
 */
import { sameActor } from "../authz";

export const RULE_OVERRIDER = "CONFIRMER ≠ OVERRIDER";
export const RULE_GRADE_MOVER = "CONFIRMER ≠ GRADE MOVER";

export type RatingConfirmBlock = { reason: string; rule: string };

export function ratingConfirmBlock(actor: string | null | undefined, rating: any): RatingConfirmBlock | null {
  if (!actor || !rating) return null;
  if (sameActor(actor, rating.overriddenBy)) {
    return { rule: RULE_OVERRIDER, reason: `You (${actor}) overrode this rating — a different person must confirm it (SoD · ${RULE_OVERRIDER})` };
  }
  if (sameActor(actor, rating.gradeMovedBy)) {
    return { rule: RULE_GRADE_MOVER, reason: `You (${actor}) last moved this grade of record — a different person must confirm it (SoD · ${RULE_GRADE_MOVER})` };
  }
  return null;
}

/** The rule a server refusal of a rating confirm names (for RefusalNotice's SoD chip). */
export function ratingRefusalRule(message?: string | null): string {
  return /moved this grade/i.test(String(message ?? "")) ? RULE_GRADE_MOVER : RULE_OVERRIDER;
}
