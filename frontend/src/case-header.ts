/**
 * The case header's facts (REVIEW-ASSESSMENT 4A.5 exposure · 4A.6 owner · 4A.7 rating and validity),
 * composed client-side from reads that already exist — the interim header 4A names, not the CaseView.
 *
 * Every figure is QUOTED from the service that owns it, never re-derived:
 *   - PROPOSED is the routed decision's own `routingBasis.dealExposure` (in the DOA_MATRIX currency the
 *     basis states) once the deal is routed; before routing it is the origination envelope's
 *     `totalProposedAmount` (main-line facilities only — sublimits and interchangeable groups are carved
 *     inside their parent, exactly as DoaExposure counts them — in the deal currency, FX-converted at
 *     limit-service FX or NOT STATED when a rate is unknown). A deal with no proposed facility routes on its
 *     requested amount (DoaExposure BASIS_NO_FACILITY), so that is what the header quotes for it.
 *   - EXISTING is `routingBasis.obligorAggregate.otherLiveExposure` (the obligor's other live credit
 *     decisions at routing). Nothing else states it, so an unrouted or legacy deal reads NOT STATED.
 *   - INCREMENTAL needs a renewal / enhancement and its parent; the application records neither yet
 *     (4A.3 request_type / parent_application_ref is not built), so it is never computed here.
 *   - Two figures are never added together, and never across currencies.
 *
 * The owner (LIFECYCLE-PLAN §6.2) is the workflow tracker's OWNER VERDICT — computed by workflow-service with
 * its basis, quoted by the case view's `tracker` section — but only while the tracker FOLLOWS the deal's domain
 * evidence (`tracking.followsEvidence`). Otherwise (the verdict's basis NOT_TRACKED, or no / an unreadable
 * tracker) the owner is shown only from an OPEN WorkItem on the deal (the rows the My Workspace inbox reads),
 * exactly as before: workflow-engine stage items are left out, because their stage does not follow the deal, and
 * a domain item whose act the header can see is already done (a decision approval on a DECIDED decision, a
 * rating approval on a confirmed rating) has outlived it and is never shown as the owner.
 */
import { useEffect, useState, useSyncExternalStore } from "react";
import "./case-header.css";
import {
  decision, fmt, origination, ratingReview, risk, tasks,
  type CaseDecision, type CaseEnvelope, type RatingValidity, type RoutingBasis, type WorkItemView,
} from "./api";
import { isRouted, isSanctioned } from "./case-rules";
import { qk, queryClient } from "./query";

/* ------------------------------------------------------------------ derivations (pure) */

export type CaseMoney = { amount: number; currency: string };
/** A stated figure carries its currency and basis; a NOT STATED one carries the reason. */
export type CaseFigure =
  | { state: "STATED"; amount: number; currency: string; source: CaseFigureSource; basis: string; alt?: CaseMoney }
  | { state: "NOT_STATED"; source: CaseFigureSource; reason: string; perCurrency?: CaseMoney[] };
export type CaseFigureSource = "ROUTING_BASIS" | "ENVELOPE" | "REQUESTED_AMOUNT" | "NONE";

const num = (v: unknown): number | null => (typeof v === "number" && Number.isFinite(v) ? v : null);
const ccyOf = (v: unknown): string | null => (typeof v === "string" && v.trim() ? v.trim().toUpperCase() : null);
const up = (v: unknown) => String(v ?? "").toUpperCase();

/* isRouted / isSanctioned moved to the dependency-free case-rules.ts (case navigator); re-exported here so
   no import site changes. */
export { isRouted, isSanctioned };

function perCurrency(byCcy: Record<string, number> | null | undefined): CaseMoney[] {
  return Object.entries(byCcy ?? {})
    .filter(([, a]) => num(a) != null)
    .map(([currency, amount]) => ({ currency, amount }));
}

function routedFigure(d: CaseDecision, rb: RoutingBasis): CaseFigure | null {
  const amount = num(rb.dealExposure);
  const currency = ccyOf(rb.currency ?? rb.matrixCurrency);
  if (amount == null || !currency) return null;
  const at = d.createdAt ? ` on ${fmt.date(d.createdAt)}` : "";
  const n = num(rb.facilityCount);
  const counted = n == null ? "" : n === 0 ? " (no proposed facility: the requested amount)" : ` (${n} main-line facilit${n === 1 ? "y" : "ies"})`;
  const fx = rb.fxSnapshot?.snapshotVersion != null ? ` FX snapshot v${rb.fxSnapshot.snapshotVersion} of limit-service.` : "";
  const dealCcy = ccyOf(rb.dealCurrency);
  const altAmount = num(rb.dealExposureInDealCurrency);
  const alt = dealCcy && dealCcy !== currency && altAmount != null ? { amount: altAmount, currency: dealCcy } : undefined;
  return {
    state: "STATED", amount, currency, source: "ROUTING_BASIS", alt,
    basis: `Deal total as routed${at}, in ${currency} — the DoA matrix's currency${counted}. `
      + (rb.note ? rb.note.trim() : "Sum of the main-line facilities; sublimits and interchangeable groups are carved inside their parent and not added.")
      + fx,
  };
}

/**
 * PROPOSED — the deal total, mirroring decision routing. Routed: the decision's routingBasis. Not routed
 * (or a legacy row with no basis): the envelope's main-line total, or the requested amount when the deal
 * lists no facility.
 */
export function proposedExposure(d: CaseDecision | null | undefined, env: CaseEnvelope | null | undefined,
                                 deal: { requestedAmount?: number | null; currency?: string | null } | null | undefined,
                                 errors?: { decision?: string | null; envelope?: string | null }): CaseFigure {
  if (errors?.decision) {
    return { state: "NOT_STATED", source: "NONE",
      reason: `The credit decision could not be read (${errors.decision}), so whether the deal is routed, and on what figure, is unknown.` };
  }
  if (d?.routingBasis) {
    const f = routedFigure(d, d.routingBasis);
    if (f) return f;
  }
  const legacy = isRouted(d) && !d.routingBasis
    ? " The routed decision predates the routing basis (legacy row), so this is the CURRENT facility total, not the routed figure."
    : "";
  const pending = isRouted(d) ? "" : " Not routed yet: routing fixes the figure in the DoA matrix currency.";
  if (!env) {
    return { state: "NOT_STATED", source: "NONE",
      reason: errors?.envelope ? `The deal envelope could not be read (${errors.envelope}).` : "The deal envelope is not loaded." };
  }
  const facilities = Array.isArray(env.facilities) ? env.facilities.length : null;
  if (facilities === 0) {
    const amount = num(deal?.requestedAmount);
    const currency = ccyOf(deal?.currency ?? env.currency);
    if (amount == null || !currency) {
      return { state: "NOT_STATED", source: "REQUESTED_AMOUNT",
        reason: "No proposed facility, and the application states no requested amount in a currency." };
    }
    return { state: "STATED", amount, currency, source: "REQUESTED_AMOUNT",
      basis: "No proposed facility yet: the application's requested amount (captured input), which is what decision routing counts for a deal without facilities." + pending + legacy };
  }
  const by = perCurrency(env.proposedByCurrency);
  const basis = up(env.totalProposedBasis);
  const amount = num(env.totalProposedAmount);
  const currency = ccyOf(env.currency);
  if ((basis === "SINGLE_CURRENCY" || basis === "FX_CONVERTED") && amount != null && currency) {
    const rates = Object.entries(env.totalProposedFxRates ?? {}).map(([c, r]) => `${c}→${currency} ${r}`);
    return {
      state: "STATED", amount, currency, source: "ENVELOPE",
      basis: "Sum of the main-line proposed facilities at their current amounts; sublimits and interchangeable groups are carved inside their parent and not added."
        + (basis === "FX_CONVERTED"
          ? ` Converted into ${currency} (the deal currency) at limit-service FX${rates.length ? ` (${rates.join(", ")})` : ""}; per currency: ${by.map((m) => fmt.money(m.amount, m.currency)).join(" · ")}.`
          : "")
        + pending + legacy,
    };
  }
  if (basis === "FX_UNAVAILABLE") {
    return { state: "NOT_STATED", source: "ENVELOPE", perCurrency: by,
      reason: `Not stated: ${env.totalProposedReason ?? "a conversion rate is unknown"}. The facilities are never added across currencies.` };
  }
  return { state: "NOT_STATED", source: "ENVELOPE", perCurrency: by,
    reason: "The proposed total's basis is not stated by the API, so no total is quoted." };
}

/** EXISTING — the obligor's other live exposure, as the routed decision's obligor aggregate states it. */
export function existingExposure(d: CaseDecision | null | undefined, decisionError?: string | null): CaseFigure {
  if (decisionError) {
    return { state: "NOT_STATED", source: "NONE", reason: `The credit decision could not be read (${decisionError}).` };
  }
  const rb = d?.routingBasis;
  const agg = rb?.obligorAggregate;
  const amount = num(agg?.otherLiveExposure);
  const currency = ccyOf(agg?.currency ?? rb?.currency);
  if (!rb || !agg || amount == null || !currency) {
    return { state: "NOT_STATED", source: "NONE",
      reason: !isRouted(d)
        ? "Not stated: the obligor's other live exposure is stated only by a routed decision's obligor aggregate, and this deal is not routed yet."
        : "Not stated: the routed decision carries no obligor aggregate (a legacy row)." };
  }
  const counted = agg.members?.length ?? 0;
  const notCounted = num(agg.notCountedTotal) ?? agg.notCounted?.length ?? 0;
  const at = d?.createdAt ? ` at routing (${fmt.date(d.createdAt)})` : " at routing";
  return {
    state: "STATED", amount, currency, source: "ROUTING_BASIS",
    basis: `The obligor's other live credit decisions${at}: ${counted} counted${notCounted ? `, ${notCounted} not counted` : ""}`
      + " — other applications whose latest decision is pending approval, or decided Approve / Approve with conditions,"
      + " not withdrawn or declined. Booked exposure without a live decision and group members are not counted."
      + (up(rb.routedOn) === "OBLIGOR_AGGREGATE" && num(rb.routedExposure) != null
        ? ` The DoA matrix was evaluated on the aggregate, ${fmt.money(rb.routedExposure as number, currency)}.`
        : ""),
  };
}

/** Why INCREMENTAL is never computed today (stated where the header would show it). */
export const INCREMENTAL_NOT_STATED =
  "Incremental applies to a renewal or enhancement, measured against its parent facility. The application records no request type or parent application yet (REVIEW-ASSESSMENT 4A.3), so it is not stated.";

export type CaseRating = {
  /** The grade of record (risk summary's latest rating) — null when not rated. */
  grade: string | null; confirmed: boolean; ratingId: number | null; pd: number | null;
  /** The grade the sanction was decided on (decision.finalGrade) — only when sanctioned. */
  sanctioned: boolean; sanctionGrade: string | null;
  /** The sanction grade differs from the grade of record (or the sanction states none). */
  sanctionDiffers: boolean;
  /** Who confirmed the grade of record (only when it is confirmed) and the calibration it is pinned to (risk V109.15). */
  confirmedBy: string | null;
  pins: string[];
};

/**
 * Grade of record vs the grade approved at sanction. The sanction grade is the decision's own
 * `finalGrade` — the grade pinned when it was routed, i.e. the grade the approving authority decided on.
 * A sanction that states no grade reads NOT STATED, never the current grade.
 */
export function caseRating(summary: any, d: CaseDecision | null | undefined): CaseRating {
  const r = summary?.rating ?? null;
  const grade = typeof r?.finalGrade === "string" && r.finalGrade ? r.finalGrade : null;
  const sanctioned = isSanctioned(d);
  const sanctionGrade = sanctioned && typeof d?.finalGrade === "string" && d.finalGrade ? d.finalGrade : null;
  const pin = (label: string, code: unknown, version: unknown) =>
    typeof code === "string" && code ? `${label} ${code}${version != null ? ` v${version}` : ""}` : null;
  const pins = [
    pin("model", r?.modelKey, r?.modelVersion),
    pin("scorecard", r?.scorecardPackCode, r?.scorecardPackVersion),
    pin("PD map", r?.pdPackCode, r?.pdPackVersion),
  ].filter((x): x is string => !!x);
  return {
    grade, confirmed: !!r?.confirmed, ratingId: num(r?.id), pd: num(r?.pd),
    sanctioned, sanctionGrade,
    sanctionDiffers: sanctioned && (sanctionGrade == null || sanctionGrade !== grade),
    confirmedBy: r?.confirmed && typeof r?.confirmedBy === "string" && r.confirmedBy ? r.confirmedBy : null,
    pins,
  };
}

/** The validity line: due date of the latest CONFIRMED rating, and whose validity it is. */
export function validityText(v: RatingValidity | null | undefined, ratingId: number | null): { label: string; tone: "ok" | "warn" | "bad" | "neutral"; title: string } {
  if (!v) return { label: "Validity not stated", tone: "neutral", title: "The rating validity could not be read." };
  if (!v.confirmed) return { label: "No confirmed rating", tone: "neutral", title: v.note ?? "A validity period starts only once a rating is confirmed." };
  const whose = v.ratingId != null && ratingId != null && v.ratingId !== ratingId
    ? ` — of confirmed rating #${v.ratingId}${v.grade ? ` (${v.grade})` : ""}, not the grade of record`
    : "";
  if (!v.configured) return { label: "Validity not configured", tone: "neutral", title: (v.note ?? "No RATING_VALIDITY_POLICY applies.") + whose };
  if (!v.dueDate) return { label: "Validity not stated", tone: "neutral", title: (v.note ?? "No validity rule matches this rating.") + whose };
  const due = fmt.date(v.dueDate);
  if (v.expired) return { label: `Expired ${due}`, tone: "bad", title: (v.note ?? "") + whose };
  if (v.rung) return { label: `${v.rung.replace(/_/g, " ")} · due ${due}`, tone: "warn", title: (v.note ?? "") + whose };
  return { label: `Valid to ${due}`, tone: "ok", title: (v.note ?? `Rating valid until ${due}`) + whose };
}

/** Open = OPEN / ASSIGNED — WorkItemService.OPEN_STATES. */
const OPEN_STATES = new Set(["OPEN", "ASSIGNED"]);
export type CaseTask = { item: WorkItemView; stale: string | null };
export type CaseTasks = { open: CaseTask[]; owners: CaseTask[]; engineStageItems: number };

/**
 * The deal's open WorkItems, split into those that may name an owner and those that cannot: engine
 * stage items are only counted (an engine item is never the owner unless the tracker follows the deal's
 * evidence — and then the owner is the tracker's own verdict, not this list); a domain item whose act is
 * visibly done is marked stale.
 */
export function caseTasks(items: WorkItemView[] | null | undefined, d: CaseDecision | null | undefined, rating: CaseRating | null): CaseTasks {
  const open = (items ?? []).filter((t) => OPEN_STATES.has(up(t.status)));
  const engine = open.filter((t) => up(t.subjectType) === "WORKFLOWINSTANCE");
  const domain = open.filter((t) => up(t.subjectType) !== "WORKFLOWINSTANCE").map((item): CaseTask => {
    let stale: string | null = null;
    if (up(item.taskType) === "CREDIT_DECISION_APPROVAL" && up(d?.status) === "DECIDED") {
      stale = `the decision was recorded${d?.decidedAt ? ` on ${fmt.date(d.decidedAt)}` : ""}; this item was not closed with it`;
    } else if (up(item.taskType) === "RATING_APPROVAL" && rating?.confirmed) {
      stale = "the rating of record is already confirmed; this item was not closed with it";
    }
    return { item, stale };
  });
  return { open: domain, owners: domain.filter((t) => !t.stale), engineStageItems: engine.length };
}

/**
 * The generic "owner not tracked" reason, for a screen with no tracker read. Where the tracker is read, the reason
 * is re-worded from its own gap (`ownerNotTrackedText` in case-view-facts.ts).
 */
export const OWNER_NOT_TRACKED =
  "The workflow tracker states an owner only while it follows this deal's domain evidence. Until then an owner is shown only when an open queue item for this deal names one; engine stage items are not used, because their stage does not follow the deal.";

/* ------------------------------------------------------------------ reads (deduplicated) */

/**
 * In-flight / 5 s de-dup so the context bar, the workspace card and the case state share one read per deal — every
 * case read (the case view among them) is a KEYED query on the app's query client (query.ts `qk.caseRead`). A failed
 * read is not kept: the next reader asks again.
 */
const CACHE_MS = 5000;
export function shared<T>(key: string, fn: () => Promise<T>): Promise<T> {
  // Boxed: a read may answer undefined, which a query may not hold.
  return queryClient.fetchQuery({ queryKey: qk.caseRead(key), queryFn: async () => ({ v: await fn() }), staleTime: CACHE_MS })
    .then((b) => b.v as T);
}
/** 404 = none yet (no routed decision / not rated); every other failure still surfaces. */
export const maybe = <T,>(p: Promise<T>): Promise<T | null> => p.catch((e: any) => { if (e?.status === 404) return null; throw e; });

export type CaseRead<T> = { data: T | null; error: string | null; loading: boolean };
const errText = (e: any) => String(e?.message ?? e ?? "read failed");

/**
 * loading is true from the render the key changes until that key's read settles. A re-read of the SAME
 * subject (a version bump) keeps showing the previous answer meanwhile, so the bar never flashes empty.
 */
export function useRead<T>(key: string | null, subject: string | null, fn: () => Promise<T>): CaseRead<T> {
  const [s, set] = useState<{ key: string | null; subject: string | null; data: T | null; error: string | null }>(
    { key: null, subject: null, data: null, error: null });
  useEffect(() => {
    if (!key) return;
    let alive = true;
    shared(key, fn).then(
      (data) => { if (alive) set({ key, subject, data, error: null }); },
      (e) => { if (alive) set({ key, subject, data: null, error: errText(e) }); },
    );
    return () => { alive = false; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key]);
  if (!key) return { data: null, error: null, loading: false };
  if (s.key !== key) {
    return s.subject === subject && s.key != null ? { data: s.data, error: s.error, loading: false } : { data: null, error: null, loading: true };
  }
  return { data: s.data, error: s.error, loading: false };
}

/* A per-deal re-read counter: invalidateCaseHeader(ref) makes every mounted header for that deal read again. */
const bumps = new Map<string, number>();
const bumpListeners = new Set<() => void>();
const subscribeBumps = (l: () => void) => { bumpListeners.add(l); return () => { bumpListeners.delete(l); }; };
/**
 * The case navigator reads the CAD inbox book-wide under ONE key for every case (there is no
 * CAD-by-application read yet, plan §13); this epoch is part of that key, so an invalidation re-reads it.
 */
let inboxEpoch = 0;
/** Re-read the case header of `ref` everywhere it is mounted (call after a write that moves its facts). */
export function invalidateCaseHeader(ref: string): void {
  bumps.set(ref, (bumps.get(ref) ?? 0) + 1);
  // The book-wide CAD inbox key is evicted too (a write may have opened or moved this deal's CAD case).
  inboxEpoch++;
  queryClient.removeQueries({ queryKey: ["case-read"], predicate: (q) => String(q.queryKey[1] ?? "").startsWith("cad-inbox") });
  bumpListeners.forEach((l) => l());
}
export function useBump(ref: string | undefined): number {
  return useSyncExternalStore(subscribeBumps, () => (ref ? bumps.get(ref) ?? 0 : 0), () => 0);
}
/** The CAD-inbox epoch (changes on every invalidateCaseHeader), for the book-wide `cad-inbox` key. */
export function useInboxEpoch(): number {
  return useSyncExternalStore(subscribeBumps, () => inboxEpoch, () => 0);
}
/**
 * The shared cache key for a case read: `<kind>|<ref>|<version>|<bump>` — the same shape useCaseHeader and
 * useCaseTasks build (`dec|…`, `sum|…`, `val|…`, `env|…`, `tasks|…`), so the frame cards, the header and the
 * case state share one read per deal. `version` is the deal's status (what DealContextBar passes).
 */
export function caseKey(kind: string, ref: string, version: string | undefined | null, bump: number): string {
  return `${kind}|${ref}|${version ?? ""}|${bump}`;
}

export type CaseHeaderData = {
  decision: CaseRead<CaseDecision | null>;
  envelope: CaseRead<CaseEnvelope | null>;
  summary: CaseRead<any>;
  validity: CaseRead<RatingValidity>;
};

/**
 * The header's four reads for one deal. They re-read when `version` changes (the deal's status /
 * updatedAt) and on invalidateCaseHeader(ref). The envelope is read only when the decision states no
 * routing basis.
 */
export function useCaseHeader(ref: string | undefined, version?: string): CaseHeaderData {
  const bump = useBump(ref);
  const k = ref ? `${ref}|${version ?? ""}|${bump}` : null;
  const sub = (kind: string) => (ref ? `${kind}|${ref}` : null);
  const dec = useRead<CaseDecision | null>(k && `dec|${k}`, sub("dec"), () => maybe(decision.latest(ref!) as Promise<CaseDecision>));
  const needEnv = !!k && !dec.loading && !dec.error && !dec.data?.routingBasis;
  const env = useRead<CaseEnvelope | null>(needEnv ? `env|${k}` : null, sub("env"), () => maybe(origination.envelope(ref!) as Promise<CaseEnvelope>));
  const summary = useRead<any>(k && `sum|${k}`, sub("sum"), () => maybe(risk.summary(ref!)));
  const validity = useRead<RatingValidity>(k && `val|${k}`, sub("val"), () => ratingReview.validity({ reference: ref! }));
  return { decision: dec, envelope: env, summary, validity };
}

/** The deal's WorkItems (the same rows the My Workspace inbox reads), filtered by subject. */
export function useCaseTasks(ref: string | undefined, version?: string): CaseRead<WorkItemView[]> {
  const bump = useBump(ref);
  const k = ref ? `tasks|${ref}|${version ?? ""}|${bump}` : null;
  return useRead<WorkItemView[]>(k, ref ? `tasks|${ref}` : null, () => tasks.subject(ref!) as Promise<WorkItemView[]>);
}
