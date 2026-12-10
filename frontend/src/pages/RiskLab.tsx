/**
 * Risk Lab — the rating of record, capital and the scoring model, with the advisory overlays
 * (statistical RAG band, macro directional impact) shown BESIDE the authoritative grade, which they
 * never move. Every overlay figure (band, score, PD deltas, composite) is deterministic; only the
 * prose narratives can be a model's, and their chip reads the object's own llmDrafted flag.
 */
import { useState, type ReactNode } from "react";
import { risk, models, peers, audit, fmt, withdrawalNotice, autoscoringAnswers } from "../api";
import { useApp } from "../app-context";
import {
  Badge, Button, Card, CodeSelect, DataTable, DegradedNotice, DeterministicBadge, EmptyState, ErrorState, FallbackBadge, Field,
  GateButton, GovFlow, GovSplit, GradeBadge, HumanBadge, LoadingState, ModuleFlow, ModuleStatus, NavLink, Notice,
  PageHeader, ProvenanceBadge, RefusalNotice, RequireDeal, Select, Stat, StatGrid, StatusChip, TableScroll, Tabs,
  Unchanged, humanizeKey, isOpaqueId, shortId, useAction, useAiCapability, useAsync, useDeal, useFocus, type Col,
  type ModuleStatusValue,
} from "../ui";

/** A module id / hash: short when it is a UUID or a long hash, the full value in a title. */
function OpaqueId({ v }: { v: unknown }) {
  if (v == null || v === "") return <span className="muted">—</span>;
  const s = String(v);
  return <span className="mono" title={s}>{isOpaqueId(s) ? shortId(s) : s}</span>;
}
import { CAPABILITY_CONTROLS } from "../screens";
import { ReRateBanner } from "../governed";
import { CalibrationChip } from "./CalibrationPreview";
import { PeerBenchmark } from "../PeerBenchmark";
import { CitationList, ExplainCard, type XaiCitation, type XaiFactor } from "../xai";
import { RatingExplainPanel } from "./RatingExplain";
import { RatingValidityPanel } from "./RatingValidityPanel";
import {
  CurrentGradeValue, GradeDivergence, SanctionGradeValue, authPaneLabels, currentGrade, currentGradeStat, modelResultLabel,
  sanctionGrade, sanctionOf,
  useDecisionHistory,
} from "./rating-grades";
import { EcraReadout } from "./EcraReadout";
import { useCodes } from "../code-values";
import { bandTone } from "./rating-bands";
import { AUTHORITY_RANK, authorityLabel, meetsAuthority, sameActor } from "../authz";
import { ratingConfirmBlock, ratingRefusalRule } from "./rating-sod";
import { ratingConfirmConsequence } from "./gate-consequence";
import { ExternalRatingCard } from "./ExternalRatingCard";

const CAP_RAG = CAPABILITY_CONTROLS["risklab.rag"];
const CAP_MACRO = CAPABILITY_CONTROLS["risklab.macro"];
const CAP_AUTOSCORING = CAPABILITY_CONTROLS["risklab.autoscoring"];

const TABS = [
  { key: "rating", label: "Rating & scorecard" },
  { key: "trail", label: "Rating trail" },
  { key: "explain", label: "Explainability" },
  { key: "rag", label: "RAG overlay" },
  { key: "capital", label: "Capital" },
  { key: "macro", label: "Macro" },
  { key: "model", label: "Model" },
  { key: "peers", label: "Peers" },
  { key: "override", label: "Override" },
];
const TAB_KEYS = new Set(TABS.map((t) => t.key));

/** Section bands meaning "nothing was scored" (Scorer.BAND_NOT_SCORED = "N/A", and HELD). */
const NOT_SCORED_BANDS = new Set(["N/A", "NOT_SCORED", "HELD"]);

interface MacroForm {
  scenarioName: string;
  interestRateBps: string;
  gdpGrowthDeltaPct: string;
  fxDepreciationPct: string;
  sectorOutlook: string;
  commodityShockPct: string;
}

const BLANK_MACRO: MacroForm = {
  scenarioName: "",
  interestRateBps: "0",
  gdpGrowthDeltaPct: "0",
  fxDepreciationPct: "0",
  sectorOutlook: "STABLE",
  commodityShockPct: "0",
};

/** The "rate the deal first" state — a domain state, shown only after a GOOD read said so. */
function RateFirst({ what }: { what: string }) {
  return (
    <EmptyState glyph="◎" title="Rate the deal first"
      sub={`This deal has no rating of record yet, so ${what} cannot be shown. Rating runs on the Deal Workspace's rating section.`}
      action={<NavLink to="workspace" opts={{ focus: "section:rating" }} kind="button">Rate on the Deal Workspace →</NavLink>} />
  );
}

/** A capability-off line for an AI control (contract §3.7). */
function CapabilityOff({ capability }: { capability: string }) {
  return (
    <Notice kind="warn">
      AI capability {capability} is switched off —{" "}
      <NavLink to="governance" opts={{ focus: `capability:${capability}` }}>see AI Governance</NavLink>.
    </Notice>
  );
}

/**
 * Configurable, parameter-routed scoring approval. The score is computed deterministically; a named
 * human holding the routed authority CONFIRMS it. Approval is a gate — it never moves the grade / PD.
 */
function ScoringApproval({ refValue, rating, approval, latestDecision, onDone }: {
  refValue: string; rating: any; approval: { data: any; error: string | null; reload: () => void };
  /** The deal's latest credit decision: null when never routed, undefined while unread. */
  latestDecision: any | null | undefined; onDone: () => void;
}) {
  const { actor, roles } = useApp();
  const { run, busy, refusal } = useAction();
  const a = approval.data;
  const authority: string = a?.requiredAuthority ?? rating?.requiredAuthority ?? "CREDIT_OFFICER";
  const confirmed = !!rating?.confirmed;
  const status: string = a?.approvalStatus ?? rating?.approvalStatus ?? (confirmed ? "APPROVED" : "PENDING_APPROVAL");
  const required: boolean = (a?.approvalRequired ?? rating?.approvalRequired) !== false;
  const decided = status === "APPROVED" || confirmed;
  // Advisory mirror of the server's confirm-rank gate. An authority the client cannot rank stays
  // permissive here — the server is the source of truth.
  const ranked = AUTHORITY_RANK[String(authority).toUpperCase()] != null;
  const mayApprove = !ranked || meetsAuthority(roles, authority);
  // The same maker ≠ checker pre-check as the Deal Workspace's Confirm rating (pages/rating-sod.ts):
  // the overrider, then whoever last moved the grade of record through a confirmed modifier.
  const sod = ratingConfirmBlock(actor, rating);
  const reason = decided ? null
    : !actor ? "Sign in to approve the score"
    : sod ? sod.reason
    : !mayApprove ? `Requires ${authorityLabel(authority)} authority — your roles: ${(roles ?? []).join(", ") || "none"}`
    : null;
  // What confirming records, and who acts next given the deal's routing (gate-consequence.tsx).
  const consequence = ratingConfirmConsequence(rating, latestDecision);
  return (
    <div className="mt-16">
      <div className="row">
        <GovFlow lane="det" ai="SCORECARD SCORES" human="HUMAN CONFIRMS" note="deterministic figure · human gate" />
        <Badge kind="info">Routed to {authorityLabel(authority)}</Badge>
        <StatusChip status={status} />
        {!required && <StatusChip status="NOT_APPLICABLE" label="APPROVAL NOT REQUIRED" />}
      </div>
      {approval.error && (
        // The routed authority is an enrichment: the rating's own requiredAuthority is the fallback.
        <Notice kind="warn">Scoring-approval routing could not be read ({approval.error}) — showing the rating&apos;s own routed authority.</Notice>
      )}
      <div className="row mt-8">
        <GateButton busy={busy} allowed={!decided && !reason} reason={reason}
          consequence={consequence.consequence} nextOwner={consequence.nextOwner}
          onClick={() => run(() => risk.confirmRating(refValue, actor), {
            confirm: {
              title: `Approve the score on ${refValue}`,
              body: <>Confirms grade <b>{rating?.finalGrade}</b> / PD <b>{fmt.pct(rating?.pd, 2)}</b> as the rating of record.
                The approving human must hold {authorityLabel(authority)} authority; approval never moves the grade or PD.</>,
              confirmLabel: "Approve score",
            },
            success: "Score approved (rating confirmed)",
            reload: () => { approval.reload(); onDone(); },
          })}>
          {decided ? "Approved" : `Approve score (${authorityLabel(authority)} authority)`}
        </GateButton>
        {decided && rating?.confirmedBy && <span className="small muted">confirmed by {rating.confirmedBy}{rating.confirmedAt ? ` · ${fmt.dateTime(rating.confirmedAt)}` : ""}</span>}
      </div>
      {refusal && <RefusalNotice message={refusal} rule={ratingRefusalRule(refusal)} />}
    </div>
  );
}

export default function RiskLab() {
  const { actor } = useApp();
  const { ref, deal } = useDeal();
  const [tab, setTab] = useState<string>("rating");
  const [focusMiss, setFocusMiss] = useState<string | null>(null);
  useFocus("tab", (t) => {
    if (TAB_KEYS.has(t)) { setTab(t); setFocusMiss(null); } else setFocusMiss(t);
  });

  // The rating of record (risk summary: rating, capital, pricing). A deal with no rating answers
  // 200 with rating = null — "Rate the deal first" is shown only then (or on a 404).
  const ratingAsync = useAsync(() => (ref ? risk.summary(ref) : Promise.resolve(null)), [ref]);
  const ragAsync = useAsync(() => (ref ? risk.ragHistory(ref) : Promise.resolve([] as any[])), [ref]);
  const macroAsync = useAsync(() => (ref ? risk.macroHistory(ref) : Promise.resolve([] as any[])), [ref]);
  // The scoring model — shared so the override card can echo the composite as read-only context.
  const modelAsync = useAsync(() => (ref ? models.render(ref) : Promise.resolve(null)), [ref]);
  const approvalAsync = useAsync(() => (ref ? risk.scoringApproval(ref) : Promise.resolve(null)), [ref]);
  // The grade the sanction of record approved (decision history, newest first) — shown beside the
  // current grade on the rating card, never in its place.
  const decisionHist = useDecisionHistory(ref);
  const sanctionAt = sanctionGrade(sanctionOf(decisionHist.data), decisionHist.data?.[0] ?? null);
  // Fetched lazily (only while the trail tab is open), in a result envelope: a failure is an
  // in-panel state, never a page-level error.
  const trailAsync = useAsync<{ ok: boolean; source?: TrailSource; data?: any; error?: string } | null>(
    () => (ref && tab === "trail" ? loadRatingTrail(ref) : Promise.resolve(null)),
    [ref, tab],
  );

  const [macroForm, setMacroForm] = useState<MacroForm>(BLANK_MACRO);
  const [macroError, setMacroError] = useState<string | null>(null);
  const ragOn = useAiCapability(CAP_RAG);
  const macroOn = useAiCapability(CAP_MACRO);
  const rag = useAction();
  const macro = useAction();

  const reloadAll = () => {
    ratingAsync.reload(); helixAsync.reload(); ragAsync.reload(); macroAsync.reload(); modelAsync.reload();
    approvalAsync.reload(); trailAsync.reload(); decisionHist.reload();
  };

  const ccy: string | undefined = deal?.currency ?? undefined;
  const dealTitle = ref ? [deal?.counterpartyName, ref].filter(Boolean).join(" · ") : "";
  const sum = ratingAsync.data;
  // Roadmap D1: when the jurisdiction's governed mode is EXTERNAL_OF_RECORD the summary's rating is the bank rating
  // system's grade of record; every Helix card on this tab (override, confirm, approval, calibration) works on Helix's
  // own row — the challenger — read on its own.
  const ofRecord = sum?.ratingOfRecord ?? null;
  const externalLane = ofRecord?.lane === "EXTERNAL";
  const helixAsync = useAsync(() => (ref && externalLane ? risk.helixRating(ref) : Promise.resolve(null)),
    [ref, externalLane]);
  const rating = externalLane ? (helixAsync.data ?? null) : (sum?.rating ?? null);
  const capital = sum?.capital ?? null;
  const pricing = sum?.pricing ?? null;
  const perFacilityCapital: any[] = capital?.trace?.perFacility ?? [];
  const summaryNotFound = ratingAsync.errorStatus === 404;
  const summaryFailed = !!ratingAsync.error && !summaryNotFound;
  const ratingLoading = ratingAsync.loading && !sum;

  // Peer-cohort benchmark — reuses the figures already loaded (rating / capital / pricing) plus the
  // deal's segment / sector. Deterministic statistics; PeerBenchmark carries its own peer chip.
  const peerSegment: string | undefined = deal?.segment ?? undefined;
  const peerReady = !!(ref && peerSegment);
  const peersKey = [
    ref, peerSegment ?? "", rating?.finalGrade ?? "", rating?.pd ?? "", capital?.ead ?? "",
    capital?.rwa ?? "", pricing?.raroc ?? "", pricing?.recommendedRate ?? "",
  ].join(":");
  const loadPeers = () =>
    peers.adhoc({
      segment: peerSegment as string, sector: deal?.sector, grade: rating?.finalGrade, pd: rating?.pd,
      lgd: rating?.lgd, ead: capital?.ead, rwa: capital?.rwa, raroc: pricing?.raroc,
      rate: pricing?.recommendedRate, excludeRef: ref,
    });
  const latestRag = (ragAsync.data ?? [])[0] ?? null;
  const latestMacro = (macroAsync.data ?? [])[0] ?? null;

  const ragFactors: XaiFactor[] = (latestRag?.factors?.breakdown ?? []).map((r: any) => ({
    label: <span className="mono">{r.key}</span>,
    value: fmt.num(r.value, 2),
    subScore: fmt.num(r.subScore, 1),
    weight: fmt.num(r.weight, 2),
    contribution: fmt.num(r.contribution, 2),
    tag: r.imputed ? { label: "imputed", kind: "info" } : undefined,
  }));

  const macroFactors: XaiFactor[] = latestMacro?.contributions
    ? Object.entries(latestMacro.contributions).map(([k, v]: [string, any]) => {
        const isObj = v && typeof v === "object";
        const isNet = k === "net_multiplier";
        const deltaVal = isNet ? v : (isObj ? v.pdMultiplierDelta : v);
        const note = isNet ? "applied to baseline PD" : (isObj ? v.note : "");
        return {
          label: isNet ? <b>{k}</b> : <span className="mono">{k}</span>,
          contribution: isNet
            ? <b>×{typeof v === "number" ? v.toFixed(2) : String(v)}</b>
            : (typeof deltaVal === "number" ? (deltaVal >= 0 ? "+" : "") + (deltaVal * 100).toFixed(1) + "%" : String(deltaVal)),
          note: note ? <small className="muted">{note}</small> : undefined,
          emphasise: isNet,
        } as XaiFactor;
      })
    : [];

  // The quantitative scorecard: every factor is a ratio auto-derived from the analyst-confirmed
  // spread; the weighted roll-up is deterministic and AI-free.
  const scorecardFactors: XaiFactor[] = Object.entries(rating?.scoreBreakdown?.factors ?? {}).map(
    ([k, v]: [string, any]) => ({
      label: <span className="mono">{k}</span>,
      value: fmt.num(v.value, 2),
      subScore: fmt.num(v.score, 1),
      weight: fmt.num(v.weight, 2),
      contribution: fmt.num(v.contribution, 2),
    }),
  );
  const gradeSource: string | undefined = rating?.scoreBreakdown?.gradeSource;
  const scorecardSource: string | undefined = rating?.scoreBreakdown?.scorecardSource;

  /** The rating summary's own state for a tab that needs the rating: loading / error / rate first. */
  const ratingGate = (what: string): ReactNode | null => {
    if (ratingLoading) return <LoadingState label="Loading the rating of record" />;
    if (summaryFailed) return <ErrorState what="the rating of record" error={ratingAsync.error} status={ratingAsync.errorStatus} onRetry={ratingAsync.reload} />;
    if (!rating) return <RateFirst what={what} />;
    return null;
  };

  const runRag = () => rag.run(() => risk.assessRag(ref as string, actor), {
    success: "RAG assessment complete", reload: ragAsync.reload,
  });
  const runMacro = () => {
    if (!macroForm.scenarioName.trim()) { setMacroError("Enter a scenario name first"); return; }
    setMacroError(null);
    macro.run(() => risk.macroImpact(ref as string, {
      scenarioName: macroForm.scenarioName,
      interestRateBps: Number(macroForm.interestRateBps),
      gdpGrowthDeltaPct: Number(macroForm.gdpGrowthDeltaPct),
      fxDepreciationPct: Number(macroForm.fxDepreciationPct),
      sectorOutlook: macroForm.sectorOutlook,
      commodityShockPct: Number(macroForm.commodityShockPct),
    }, actor), { success: "Macro impact assessment complete", reload: macroAsync.reload });
  };
  const applyPreset = (preset: Partial<MacroForm>) => setMacroForm((f) => ({ ...f, ...preset }));

  const facilityCols: Col<any>[] = [
    { key: "facilityReference", header: "Facility", nowrap: true, render: (f) => <span className="ref">{f.facilityReference}</span> },
    { key: "facilityType", header: "Type" },
    { key: "nominalAmount", header: "Amount", align: "right", nowrap: true, render: (f) => fmt.money(f.nominalAmount, ccy) },
    { key: "ccf", header: "CCF", align: "right", render: (f) => fmt.num(f.ccf, 2) },
    { key: "exposureAfterCcf", header: "Exposure", align: "right", nowrap: true, render: (f) => fmt.money(f.exposureAfterCcf, ccy) },
    { key: "collateralCover", header: "Collateral cover", align: "right", nowrap: true, render: (f) => fmt.money(f.collateralCover, ccy) },
    { key: "rwa", header: "RWA", align: "right", nowrap: true, render: (f) => fmt.money(f.rwa, ccy) },
    { key: "capitalRequired", header: "Capital", align: "right", nowrap: true, render: (f) => fmt.money(f.capitalRequired, ccy) },
  ];

  return (
    <div className="grid">
      <PageHeader context="deal" lanes={["ai", "human", "det"]} aiCapability={CAP_RAG}
        actions={ref ? (
          <span className="row gap-6">
            {/* §13.3 spine: Spreading → Risk Lab → Pricing Lab (Pricing Lab links back to tab:capital). */}
            <NavLink to="pricinglab" kind="chip">Pricing Lab →</NavLink>
            <Button kind="subtle" onClick={reloadAll}>Refresh</Button>
          </span>
        ) : undefined} />

      <RequireDeal title="Pick a deal to open its rating"
        sub="Choose a deal in the Deal picker above. Risk Lab shows its rating of record, capital and scoring model, with the advisory overlays beside them.">
        {(r) => (
          <>
            {focusMiss && <Notice kind="warn">Risk Lab has no section “{focusMiss}” — showing {TABS.find((t) => t.key === tab)?.label}.</Notice>}
            <Tabs tabs={TABS} active={tab} onChange={setTab} />

            {/* ── Rating & scorecard ── */}
            {tab === "rating" && (
              <div role="tabpanel" id="tabpanel-rating" aria-labelledby="tab-rating" className="grid">
                <ReRateBanner reference={r} />
                <ExternalRatingCard refValue={r} ofRecord={ofRecord} onChanged={() => { ratingAsync.reload(); helixAsync.reload(); }} />
                <Card title={externalLane ? "Helix rating · challenger"
                  : rating && !currentGrade(rating).ofRecord ? "Rating · proposed, pending approval" : "Rating of record"} sub={dealTitle}
                  right={<DeterministicBadge label={externalLane ? "CHALLENGER · NOT OF RECORD"
                    : rating && !currentGrade(rating).ofRecord ? "DETERMINISTIC · PENDING APPROVAL" : "OF RECORD"} />}>
                  {ratingGate("the rating") ?? (
                    <>
                      {/* The three grades kept apart (rating-grades.tsx): the model result, the current
                          grade with its approval state (never "of record" while unconfirmed), and the
                          grade the sanction of record approved. */}
                      <StatGrid>
                        <Stat label={modelResultLabel(rating)} value={<GradeBadge grade={rating.modelGrade} />} />
                        <Stat label={currentGrade(rating).label} value={<CurrentGradeValue rating={rating} />} />
                        <Stat label={sanctionAt.label} value={<SanctionGradeValue s={sanctionAt} />} />
                        <Stat label="PD" value={fmt.pct(rating.pd, 2)} />
                        {rating.overridden && <Stat label="Override" value={fmt.notchMovement(rating)} />}
                      </StatGrid>
                      <div className="mt-8"><GradeDivergence rating={rating} s={sanctionAt} /></div>
                      {decisionHist.error && <DegradedNotice source="Decision history" error={decisionHist.error}>the grade approved at sanction is not shown</DegradedNotice>}
                      <div className="row mt-8">
                        <span className="small muted">Calibration of record</span>
                        <CalibrationChip rating={rating} />
                      </div>
                      <ScoringApproval refValue={r} rating={rating} approval={approvalAsync} onDone={ratingAsync.reload}
                        latestDecision={decisionHist.loading || decisionHist.error ? undefined : decisionHist.data?.[0] ?? null} />

                      {scorecardFactors.length > 0 && (
                        <div className="mt-16">
                          <div className="row">
                            <DeterministicBadge label="QUANTITATIVE · AUTO FROM SPREAD" />
                            <span className="small muted">
                              The default scorecard is 100% quantitative — computed from ratios in the analyst-confirmed
                              spread. Qualitative parameters live in the scoring model (Model tab).
                              {gradeSource === "MODEL_OF_RECORD" &&
                                " This deal's grade of record is the qualitative model composite; the scorecard is the quantitative reference."}
                            </span>
                          </div>
                          <ExplainCard
                            title="Quantitative scorecard — auto from spread"
                            subtitle="Each factor is a ratio derived from the analyst-confirmed financial spread; the weighted roll-up is the deterministic scorecard score."
                            compact
                            modelDrafted={false}
                            explanation={{
                              factors: scorecardFactors,
                              factorHeaders: { factor: "Factor", value: "Ratio", subScore: "Score / 100", weight: "Weight", contribution: "Contribution" },
                              method: `Deterministic scorecard · source ${scorecardSource ?? "built-in"}`,
                            }}
                          />
                        </div>
                      )}
                    </>
                  )}
                </Card>
                <RatingValidityPanel reference={r} confirmer={rating?.confirmedBy} ratingId={rating?.id}
                  grade={rating?.finalGrade} gradeLabel={rating ? currentGrade(rating).label : undefined} />
              </div>
            )}

            {/* ── Rating trail — the append-only rating history ── */}
            {tab === "trail" && (
              <div role="tabpanel" id="tabpanel-trail" aria-labelledby="tab-trail" className="grid">
                <RatingTrailCard dealTitle={dealTitle} loading={trailAsync.loading} result={trailAsync.data}
                  onReload={() => trailAsync.reload()} />
              </div>
            )}

            {/* ── Explainability — deterministic factors, the narrative beside the unchanged grade ── */}
            {tab === "explain" && (
              <div role="tabpanel" id="tabpanel-explain" aria-labelledby="tab-explain" className="grid">
                <RatingExplainPanel reference={r} dealTitle={dealTitle} />
              </div>
            )}

            {/* ── RAG overlay — the signature advisory ↔ authoritative-unchanged split ── */}
            {tab === "rag" && (
              <div role="tabpanel" id="tabpanel-rag" aria-labelledby="tab-rag" className="grid">
                <Card title="RAG overlay"
                  sub="A statistical roll-up of deal-level risk indicators into a RED / AMBER / GREEN band, beside the current grade (of record once confirmed), which it never moves."
                  right={<DeterministicBadge label="DETERMINISTIC · ADVISORY" />}>
                  {ragAsync.error && <ErrorState what="RAG assessments" error={ragAsync.error} status={ragAsync.errorStatus} onRetry={ragAsync.reload} />}
                  {ratingGate("the overlay beside it") ?? (
                    <GovSplit
                      advisoryLane="det"
                      advisoryLabel="Statistical RAG band (advisory)"
                      advisory={ragAsync.loading && !ragAsync.data ? <LoadingState label="Loading RAG history" rows={1} />
                        : latestRag ? (
                          <div className="row">
                            {/* tone from bandTone(): a RAG colour, not a workflow status */}
                            <StatusChip status={latestRag.band} tone={bandTone(latestRag.band)} />
                            <span className="num"><b>{latestRag.score}</b> <span className="muted small">/ 100</span></span>
                          </div>
                        ) : <span className="muted">No RAG assessment yet — run “Assess RAG” below.</span>}
                      // The current grade with its approval state (rating-grades.tsx): an unconfirmed
                      // override is the proposed grade, never labelled of record or AUTHORITATIVE.
                      {...authPaneLabels(rating, "THE OVERLAY")}
                      auth={
                        <div className="row">
                          <CurrentGradeValue rating={rating} />
                          <span className="muted small">PD {fmt.pct(rating.pd, 2)}</span>
                        </div>
                      }
                    />
                  )}

                  <div className="row mt-12">
                    <GateButton onClick={runRag} busy={rag.busy} allowed={ragOn}
                      reason={ragOn ? null : `AI capability ${CAP_RAG} is switched off — see AI Governance`}>
                      Assess RAG
                    </GateButton>
                  </div>
                  {!ragOn && <CapabilityOff capability={CAP_RAG} />}
                  {rag.refusal && <RefusalNotice message={rag.refusal} />}

                  {latestRag && (
                    <>
                      <StatGrid>
                        <Stat label="Band" value={<StatusChip status={latestRag.band} tone={bandTone(latestRag.band)} />} />
                        <Stat label="Score" value={`${latestRag.score} / 100`} />
                        <Stat label="Grade snapshot" value={<GradeBadge grade={latestRag.gradeSnapshot} />} />
                      </StatGrid>
                      {/* The narrative lives in factors.narrative (RagAssessment); `advisory` is the always-true flag. */}
                      {typeof latestRag.factors?.narrative === "string" && latestRag.factors.narrative.trim() && (
                        <div className="mt-12">
                          {/* Only the prose can be a model's: its chip follows the assessment's own llmDrafted. */}
                          <Notice kind="info" title={<ProvenanceBadge modelDrafted={latestRag.llmDrafted}
                            aiLabel="AI NARRATIVE · ADVISORY" engineLabel="ADVISORY · DETERMINISTIC" />}>
                            {latestRag.factors.narrative}
                          </Notice>
                        </div>
                      )}
                      <div className="mt-12">
                        <ExplainCard
                          title="Why this RAG band"
                          subtitle="Statistical roll-up of deal-level risk indicators into the advisory band."
                          compact
                          modelDrafted={false}
                          explanation={{
                            factors: ragFactors,
                            factorHeaders: { factor: "Factor", value: "Value", subScore: "Sub-score", weight: "Weight", contribution: "Contribution" },
                            method: `Assessed ${fmt.dateTime(latestRag.createdAt)} · method: ${latestRag.method}`,
                          }}
                        />
                      </div>
                    </>
                  )}
                  {!ragAsync.loading && !ragAsync.error && !latestRag && (
                    <EmptyState glyph="◴" title="No RAG assessments yet" sub="Run Assess RAG to compute the advisory band for this deal." />
                  )}
                </Card>
              </div>
            )}

            {/* ── Capital ── */}
            {tab === "capital" && (
              <div role="tabpanel" id="tabpanel-capital" aria-labelledby="tab-capital" className="grid">
                <Card title="Capital — RWA of record"
                  sub="Standardised-approach RWA and capital. Multi-facility deals aggregate a per-facility RWA (each facility's CCF and its linked collateral)."
                  right={<DeterministicBadge label="OF RECORD" />}>
                  {ratingLoading ? <LoadingState label="Loading capital" />
                    : summaryFailed ? <ErrorState what="capital" error={ratingAsync.error} status={ratingAsync.errorStatus} onRetry={ratingAsync.reload} />
                    : !capital ? (
                      <EmptyState glyph="◴" title="No capital projection yet"
                        sub="Rate the deal and compute capital on the Deal Workspace to see RWA here."
                        action={<NavLink to="workspace" opts={{ focus: rating ? "section:capital" : "section:rating" }} kind="button">{rating ? "Compute capital on the Deal Workspace →" : "Rate on the Deal Workspace →"}</NavLink>} />
                    ) : (
                      <>
                        <StatGrid>
                          <Stat label="Exposure class" value={capital.exposureClass} />
                          <Stat label="EAD (post-CCF)" value={<span className="num">{fmt.money(capital.ead, ccy)}</span>} />
                          <Stat label="Applied risk weight" value={fmt.pct(capital.appliedRiskWeight, 0)} />
                          <Stat label="Secured portion" value={<span className="num">{fmt.money(capital.securedPortion, ccy)}</span>} />
                          <Stat label="RWA" value={<span className="num">{fmt.money(capital.rwa, ccy)}</span>} />
                          <Stat label="Capital required" value={<span className="num">{fmt.money(capital.capitalRequired, ccy)}</span>} />
                        </StatGrid>
                        {perFacilityCapital.length > 0 ? (
                          <div className="mt-12">
                            <div className="small muted">Per-facility RWA (aggregates to the deal RWA above)</div>
                            <DataTable minimal id="risklab-capital-facilities" columns={facilityCols} rows={perFacilityCapital}
                              rowKey={(f: any) => String(f.facilityReference)} />
                          </div>
                        ) : (
                          <div className="small muted mt-8">Single-facility deal — RWA is the single-figure computation (no per-facility split).</div>
                        )}
                      </>
                    )}
                </Card>
                <Card title="External rating → ECRA"
                  sub="Which accepted external rating the ECRA_MAPPING pack would consume, beside the RWA of record it leaves untouched."
                  right={<DeterministicBadge label="DETERMINISTIC · ADVISORY" />}>
                  <EcraReadout counterpartyRef={deal?.counterpartyRef ?? rating?.counterpartyRef} capital={capital} currency={ccy} />
                </Card>
              </div>
            )}

            {/* ── Macro ── */}
            {tab === "macro" && (
              <div role="tabpanel" id="tabpanel-macro" aria-labelledby="tab-macro" className="grid">
                {/* Every PD, Δbps, notch and direction is deterministic; a configured model only
                    rewrites the rationale text, whose chip follows the assessment's own llmDrafted. */}
                <Card title="Macro impact"
                  sub="Directional overlay estimating PD impact under macro scenario assumptions. Non-binding; never overwrites the rating of record."
                  right={<DeterministicBadge label="DETERMINISTIC · ADVISORY" />}>
                  <div className="btnrow">
                    <Button kind="ghost" onClick={() => applyPreset({ scenarioName: "Stagflation", interestRateBps: "200", gdpGrowthDeltaPct: "-2", sectorOutlook: "DETERIORATING" })}>
                      Stagflation preset
                    </Button>
                    <Button kind="ghost" onClick={() => applyPreset({ scenarioName: "Soft landing", interestRateBps: "-100", gdpGrowthDeltaPct: "2", sectorOutlook: "IMPROVING" })}>
                      Soft landing preset
                    </Button>
                  </div>
                  <div className="form-grid mt-8">
                    <Field label="Scenario name" required error={macroError ?? undefined}>
                      <input value={macroForm.scenarioName} placeholder="e.g. Stagflation"
                        onChange={(e) => { setMacroError(null); setMacroForm((f) => ({ ...f, scenarioName: e.target.value })); }} />
                    </Field>
                    <Field label="Sector outlook">
                      <CodeSelect domain="SECTOR_OUTLOOK" value={macroForm.sectorOutlook}
                        onChange={(v) => setMacroForm((f) => ({ ...f, sectorOutlook: v }))} />
                    </Field>
                    <Field label="Interest rate shift (bps)">
                      <input type="number" value={macroForm.interestRateBps}
                        onChange={(e) => setMacroForm((f) => ({ ...f, interestRateBps: e.target.value }))} />
                    </Field>
                    <Field label="GDP growth delta (%)">
                      <input type="number" value={macroForm.gdpGrowthDeltaPct}
                        onChange={(e) => setMacroForm((f) => ({ ...f, gdpGrowthDeltaPct: e.target.value }))} />
                    </Field>
                    <Field label="FX depreciation (%)">
                      <input type="number" value={macroForm.fxDepreciationPct}
                        onChange={(e) => setMacroForm((f) => ({ ...f, fxDepreciationPct: e.target.value }))} />
                    </Field>
                    <Field label="Commodity shock (%)">
                      <input type="number" value={macroForm.commodityShockPct}
                        onChange={(e) => setMacroForm((f) => ({ ...f, commodityShockPct: e.target.value }))} />
                    </Field>
                  </div>
                  <div className="row mt-8">
                    <GateButton onClick={runMacro} busy={macro.busy} allowed={macroOn}
                      reason={macroOn ? null : `AI capability ${CAP_MACRO} is switched off — see AI Governance`}>
                      Run macro impact
                    </GateButton>
                  </div>
                  {!macroOn && <CapabilityOff capability={CAP_MACRO} />}
                  {macro.refusal && <RefusalNotice message={macro.refusal} />}

                  {macroAsync.loading && !macroAsync.data && <LoadingState label="Loading macro history" rows={2} />}
                  {macroAsync.error && <ErrorState what="macro assessments" error={macroAsync.error} status={macroAsync.errorStatus} onRetry={macroAsync.reload} />}

                  {latestMacro && (
                    <>
                      <div className="mt-12">
                        <StatGrid>
                          {/* tone from bandTone(): a PD direction, not a workflow status */}
                          <Stat label="Direction" value={<StatusChip status={latestMacro.direction} tone={bandTone(latestMacro.direction)} />} />
                          <Stat label="PD delta (bps)" value={<span className="num">{latestMacro.pdDeltaBps}</span>}
                            tone={latestMacro.pdDeltaBps > 0 ? "bad" : undefined} />
                          <Stat label="Notch estimate" value={latestMacro.notchEstimate ?? "—"} />
                          <Stat label="Baseline PD" value={fmt.pct(latestMacro.baselinePd, 2)} />
                          <Stat label="Stressed PD" value={fmt.pct(latestMacro.stressedPd, 2)} />
                        </StatGrid>
                      </div>
                      {latestMacro.rationale && (
                        <div className="mt-12">
                          <Notice kind="info" title={<ProvenanceBadge modelDrafted={latestMacro.llmDrafted}
                            aiLabel="AI RATIONALE · ADVISORY" engineLabel="ADVISORY · DETERMINISTIC" />}>
                            {latestMacro.rationale}
                          </Notice>
                        </div>
                      )}
                      {latestMacro.advisory && <div className="small muted mt-8">{latestMacro.advisory}</div>}
                      <div className="mt-12">
                        <ExplainCard
                          title="Why this macro impact"
                          subtitle="Each driver's directional PD-multiplier contribution, and the net multiplier applied to the baseline PD."
                          compact
                          modelDrafted={false}
                          explanation={{
                            factors: macroFactors,
                            factorHeaders: { factor: "Driver", contribution: "PD multiplier Δ", note: "Basis" },
                            whatIf: `Under "${latestMacro.scenarioName}", modelled PD moves ${fmt.pct(latestMacro.baselinePd, 2)} → ${fmt.pct(latestMacro.stressedPd, 2)} (${latestMacro.pdDeltaBps >= 0 ? "+" : ""}${latestMacro.pdDeltaBps} bps). Directional overlay only — the rating of record is unchanged.`,
                            method: `Scenario: ${latestMacro.scenarioName} · assessed ${fmt.dateTime(latestMacro.createdAt)}`,
                          }}
                        />
                      </div>
                    </>
                  )}
                  {!macroAsync.loading && !macroAsync.error && !latestMacro && (
                    <EmptyState glyph="◴" title="No macro assessments yet" sub="Configure a scenario above and run it." />
                  )}
                </Card>
              </div>
            )}

            {/* ── Model ── */}
            {tab === "model" && (
              <div role="tabpanel" id="tabpanel-model" aria-labelledby="tab-model" className="grid">
                <ModelCard refValue={r} rating={rating} model={modelAsync} />
              </div>
            )}

            {/* ── Peers — PeerBenchmark carries the one peer chip (DETERMINISTIC · ADVISORY) ── */}
            {tab === "peers" && (
              <div role="tabpanel" id="tabpanel-peers" aria-labelledby="tab-peers" className="grid">
                <Card title="Peer cohort benchmark"
                  sub="Where this deal sits within comparable booked exposures — PD · LGD · RWA density · EAD · RAROC · priced rate. Advisory context, never a figure of record.">
                  {peerReady ? (
                    <PeerBenchmark key={peersKey} load={loadPeers} />
                  ) : (
                    <EmptyState glyph="◴" title="Segment unavailable"
                      sub="The peer cohort is keyed on the deal's segment. Once the deal carries a segment, the benchmark appears here." />
                  )}
                </Card>
              </div>
            )}

            {/* ── Override ── */}
            {tab === "override" && (
              <div role="tabpanel" id="tabpanel-override" aria-labelledby="tab-override" className="grid">
                {rating ? (
                  <ManualOverrideCard refValue={r} rating={rating} model={modelAsync.data} onChanged={reloadAll} />
                ) : (
                  <Card title="Manual rating override" right={<HumanBadge label="NAMED HUMAN DECIDES" />}>
                    {ratingGate("an override") }
                  </Card>
                )}
              </div>
            )}
          </>
        )}
      </RequireDeal>
    </div>
  );
}

/**
 * Rating trail — the append-only history of the authoritative rating for one deal: when, what
 * happened, the from→to grade, the notch movement, the reason and the named actor. Risk Lab had
 * no rating-history surface at all before this panel.
 *
 * TWO sources, in preference order:
 *   1. risk-service {@code GET /api/risk/{ref}/rating/trail} — the purpose-built endpoint. It is
 *      delivered by a sibling unit and may be absent in a given build, so the rendering is
 *      deliberately DEFENSIVE: it accepts a bare array or an object wrapping one under
 *      entries/trail/events/history and tolerates alternative field names and extra fields.
 *   2. the universal append-only audit trail ({@code GET /api/audit/subject} on risk-service,
 *      auto-exposed by helix-common) filtered to the deal's RATING_* events. Always available, so
 *      the panel is useful with or without (1).
 *
 * Read-only surface: it displays history and never writes or moves a figure.
 *
 * NOTCH DIRECTION is DERIVED, never taken on trust. Two traps make every stored notch field
 * unusable as the movement:
 *   - the two services sign notches OPPOSITELY (risk-service {@code Rating.overrideNotches} is
 *     {@code index(from) - index(to)}, i.e. POSITIVE = UPGRADE; portfolio-service
 *     {@code GradeLadder.downgradeNotches} is the reverse); and
 *   - risk-service measures an override against the MODEL grade, which {@code overrideRating}
 *     never updates — so on a second override {@code model_grade}/{@code override_notches} is
 *     model-relative, NOT the movement from the previous grade of record.
 * So the movement is computed on the local ladder from the grade of record BEFORE the event to
 * the grade after it (for the audit-derived trail, the "before" is chained off the preceding
 * entry). Where a direction cannot be established we show an undirected magnitude rather than
 * inventing an arrow: rendering a credit-consequential figure upside-down here is not acceptable.
 */
type TrailSource = "RATING_TRAIL" | "AUDIT_TRAIL";

type TrailEntry = {
  at?: string; event?: string; fromGrade?: string; toGrade?: string;
  /** Signed, POSITIVE = DOWNGRADE (this component's single convention). */
  notchesDown?: number;
  /** Unsigned fallback when the direction cannot be established. */
  notchMagnitude?: number;
  reason?: string; actor?: string; actorType?: string;
};

/** The master ladder, best→worst — mirrors risk-service MasterScale.GRADES. */
const TRAIL_LADDER = ["AAA", "AA", "A", "BBB", "BB", "B", "CCC", "CC", "C", "D"];

/** HTTP statuses that mean "the route isn't deployed" — the only ones that fall back silently. */
const ROUTE_ABSENT = [404, 405, 501];

async function loadRatingTrail(ref: string):
    Promise<{ ok: boolean; source?: TrailSource; data?: any; error?: string }> {
  try {
    const rows = normaliseTrail(await risk.ratingTrail(ref));
    if (rows.length > 0) return { ok: true, source: "RATING_TRAIL", data: rows };
    // Reached the endpoint but it has nothing yet — the audit trail may still have history.
  } catch (e: any) {
    // A genuine failure of a DEPLOYED trail endpoint must NOT be masked by the fallback:
    // only an absent route (or a transport error with no status) degrades quietly.
    const status = e?.status;
    if (status !== undefined && !ROUTE_ABSENT.includes(status)) {
      return { ok: false, error: `rating-trail endpoint failed (HTTP ${status}): ${e?.message}` };
    }
  }
  try {
    const events = await audit.subject("risk", "Application", ref);
    return { ok: true, source: "AUDIT_TRAIL", data: trailFromAudit(events) };
  } catch (e: any) {
    return { ok: false, error: e?.message || "unavailable" };
  }
}

function firstOf(row: any, keys: string[]): any {
  for (const k of keys) {
    const v = row?.[k];
    if (v !== undefined && v !== null && v !== "") return v;
  }
  return undefined;
}

function asText(v: any): string | undefined {
  if (v === undefined || v === null) return undefined;
  if (typeof v === "string") return v;
  if (typeof v === "number" || typeof v === "boolean") return String(v);
  return undefined;
}

function asNumber(v: any): number | undefined {
  if (typeof v === "number" && Number.isFinite(v)) return v;
  if (typeof v === "string" && v.trim() !== "" && Number.isFinite(Number(v))) return Number(v);
  return undefined;
}

/**
 * Resolve the notch movement into this component's convention (positive = DOWNGRADE).
 *
 * ONLY the two grades decide it — they are unambiguous on the local ladder. Every stored notch
 * field is deliberately refused as a direction: risk-service's `overrideNotches` is signed the
 * other way round AND measured against the never-updated MODEL grade, so on a second override it
 * is not the movement at all. Such a field survives only as an UNDIRECTED magnitude, never as an
 * arrow.
 */
function resolveNotches(row: any, fromGrade?: string, toGrade?: string):
    { notchesDown?: number; notchMagnitude?: number } {
  const fi = fromGrade ? TRAIL_LADDER.indexOf(fromGrade.toUpperCase()) : -1;
  const ti = toGrade ? TRAIL_LADDER.indexOf(toGrade.toUpperCase()) : -1;
  if (fi >= 0 && ti >= 0) return { notchesDown: ti - fi };
  const magnitude = asNumber(firstOf(row,
    ["notches", "notchesDown", "notchChange", "notchDelta", "notchMovement", "overrideNotches"]));
  return magnitude === undefined ? {} : { notchMagnitude: Math.abs(magnitude) };
}

/** Pull a trail list out of whatever envelope the purpose-built endpoint returns. */
function normaliseTrail(payload: any): TrailEntry[] {
  const raw: any[] = Array.isArray(payload) ? payload
    : Array.isArray(payload?.entries) ? payload.entries
    : Array.isArray(payload?.trail) ? payload.trail
    : Array.isArray(payload?.events) ? payload.events
    : Array.isArray(payload?.history) ? payload.history
    : [];
  const rows: TrailEntry[] = raw
    .filter((r) => r && typeof r === "object")
    .map((r) => {
      // Deliberately NOT `modelGrade`: risk-service never updates it, so it is the scorecard
      // grade, not the grade of record this event moved away from.
      const fromGrade = asText(firstOf(r,
        ["fromGrade", "from", "previousGrade", "priorGrade", "oldGrade"]));
      const toGrade = asText(firstOf(r, ["toGrade", "to", "newGrade", "grade", "finalGrade"]));
      return {
        at: asText(firstOf(r,
          ["at", "occurredAt", "when", "timestamp", "createdAt", "recordedAt", "effectiveAt"])),
        event: asText(firstOf(r, ["event", "eventType", "type", "action", "stage"])),
        fromGrade,
        toGrade,
        ...resolveNotches(r, fromGrade, toGrade),
        reason: asText(firstOf(r, ["reason", "reasonCode", "rationale", "note", "summary", "comment"])),
        actor: asText(firstOf(r, ["actor", "actorName", "by", "user", "recordedBy"])),
        actorType: asText(firstOf(r, ["actorType", "actorKind"])),
      };
    });
  return timeOrder(rows);
}

/**
 * Map the deal's append-only audit events onto the same trail shape. Only the rating events are
 * kept, and the resulting grade of record is read from the detail map the writer actually stamps
 * (RiskService: RATING_PROPOSED → grade, RATING_OVERRIDDEN → final_grade, RATING_CONFIRMED →
 * final_grade).
 *
 * The from-grade is CHAINED off the preceding entry's grade of record — never read from the
 * event. `model_grade`/`override_notches` are stamped relative to the scorecard's model grade,
 * which an override never updates, so on a deal overridden twice they would report the wrong
 * movement (e.g. "A → B, 3 notches" for what was really AAA → B, 5 notches).
 */
function trailFromAudit(events: any[]): TrailEntry[] {
  const rows: TrailEntry[] = timeOrder((events ?? [])
    .filter((e) => e && typeof e === "object" && String(e.eventType ?? "").startsWith("RATING_"))
    .map((e) => {
      const d = (e.detail ?? {}) as Record<string, any>;
      return {
        at: asText(e.occurredAt),
        event: asText(e.eventType),
        toGrade: asText(firstOf(d, ["final_grade", "grade", "to_grade"])),
        reason: asText(firstOf(d, ["reason_code", "required_authority"])) ?? asText(e.summary),
        actor: asText(e.actor),
        actorType: asText(e.actorType),
      };
    }));
  let previous: string | undefined;
  for (const r of rows) {
    r.fromGrade = previous;
    Object.assign(r, resolveNotches({}, previous, r.toGrade));
    if (r.toGrade) previous = r.toGrade;
  }
  return rows;
}

/** Oldest-first when every row carries a parseable timestamp; otherwise trust the source order. */
function timeOrder(rows: TrailEntry[]): TrailEntry[] {
  const stamps = rows.map((r) => (r.at ? Date.parse(r.at) : NaN));
  if (rows.length > 1 && stamps.every((t) => Number.isFinite(t))) {
    return rows
      .map((r, i) => ({ r, t: stamps[i], i }))
      .sort((x, y) => (x.t - y.t) || (x.i - y.i))
      .map((x) => x.r);
  }
  return rows;
}

/** Renders the movement. An arrow is shown ONLY when the direction is established. */
function notchTag(r: TrailEntry) {
  if (r.notchesDown !== undefined) {
    if (r.notchesDown === 0) return <span className="muted">—</span>;
    if (r.notchesDown < 0) return <Badge kind="ok">{`↑ ${-r.notchesDown}`}</Badge>;
    return <Badge kind={r.notchesDown >= 3 ? "bad" : "warn"}>{`↓ ${r.notchesDown}`}</Badge>;
  }
  if (r.notchMagnitude !== undefined && r.notchMagnitude !== 0) {
    return (
      <span title="Direction not derivable from this record">
        <Badge>{`${r.notchMagnitude}`}</Badge>
      </span>
    );
  }
  return <span className="muted">—</span>;
}

function RatingTrailCard({ dealTitle, loading, result, onReload }: {
  dealTitle: string;
  loading: boolean;
  result: { ok: boolean; source?: TrailSource; data?: any; error?: string } | null;
  onReload: () => void;
}) {
  const rows: TrailEntry[] = result?.ok && Array.isArray(result.data) ? result.data : [];
  const cols: Col<TrailEntry & { i: number }>[] = [
    { key: "at", header: "When", nowrap: true, value: (r) => r.at ?? "", render: (r) => (r.at ? fmt.dateTime(r.at) : <span className="muted">—</span>) },
    { key: "event", header: "Event", render: (r) => (r.event ? <Badge kind="info">{r.event}</Badge> : <span className="muted">—</span>) },
    {
      key: "grade", header: "Grade", sortable: false, value: (r) => r.toGrade ?? "",
      render: (r) => (r.fromGrade || r.toGrade ? (
        <span className="row gap-6">
          {r.fromGrade ? <GradeBadge grade={r.fromGrade} /> : <span className="muted">—</span>}
          <span className="muted">→</span>
          {r.toGrade ? <GradeBadge grade={r.toGrade} /> : <span className="muted">—</span>}
        </span>
      ) : <span className="muted">—</span>),
    },
    { key: "notches", header: "Notches", align: "right", sortable: false, value: (r) => r.notchesDown ?? r.notchMagnitude ?? 0, render: (r) => notchTag(r) },
    { key: "reason", header: "Reason", render: (r) => r.reason ?? <span className="muted">—</span> },
    {
      key: "actor", header: "Actor", value: (r) => r.actor ?? "",
      render: (r) => <span className="nowrap"><span className="mono">{r.actor ?? "—"}</span>{r.actorType && <span className="muted small"> · {r.actorType}</span>}</span>,
    },
  ];
  return (
    <Card title="Rating trail"
      sub={`${dealTitle} · every proposal, override and confirmation of the rating of record, oldest first. Read-only.`}
      right={<span className="row gap-6">
        <DeterministicBadge label="APPEND-ONLY HISTORY" />
        {result?.source === "AUDIT_TRAIL" && <Badge kind="info">from the audit trail</Badge>}
      </span>}>
      {loading && <LoadingState label="Loading rating trail" />}

      {!loading && result && !result.ok && (
        <ErrorState what="the rating trail" error={`Neither the rating-trail endpoint nor the audit trail answered (${result.error}). The rating of record is unaffected.`} onRetry={onReload} />
      )}

      {!loading && result?.ok && rows.length === 0 && (
        <EmptyState glyph="◷" title="No rating history yet"
          sub="Rate the deal (and record any override / confirmation) — each step appears here in time order." />
      )}

      {!loading && result?.ok && rows.length > 0 && (
        <>
          <DataTable id="risklab-rating-trail" columns={cols} rows={rows.map((r, i) => ({ ...r, i }))}
            rowKey={(r) => `${r.at ?? "?"}-${r.event ?? "?"}-${r.i}`} />
          <div className="small muted mt-8">
            {rows.length} trail entr{rows.length === 1 ? "y" : "ies"}
            {result.source === "AUDIT_TRAIL"
              ? " (from the deal's append-only audit trail; each row's from-grade is the grade of record carried by the preceding entry)"
              : ""}.
            A downgrade shows as ↓ and an upgrade as ↑, computed on the AAA..D ladder from the from→to grades; a record
            that does not establish a direction shows an undirected magnitude.
          </div>
        </>
      )}
    </Card>
  );
}

/**
 * Manual rating override — a named human changes the grade of record. Deliberately 100% manual:
 * nothing here is model-derived, no notch is suggested, and the model composite is READ-ONLY
 * context the human may weigh. The backend enforces the per-role notch limit, reason code and
 * segregation of duties; the implied-notch hint below is plain arithmetic on the human's selection.
 */
function ManualOverrideCard({ refValue, rating, model, onChanged }: {
  refValue: string; rating: any; model: any; onChanged: () => void;
}) {
  const { actor, roles: actorRoles } = useApp();
  const grades = useCodes("GRADE_SCALE");
  const roles = useCodes("OVERRIDE_ROLE");
  const gradeCodes = grades.map((g) => g.code);
  // Per-role notch ceilings from the SAME OVERRIDE_ROLE master the backend reads (score = limit).
  const roleLimits: Record<string, number> = Object.fromEntries(
    roles.map((r) => [r.code.toUpperCase(), r.score ?? 1]),
  );
  // The actor's OWN override authority — the max ceiling across their real roles, mirroring the
  // server's resolveNotchLimit. Roles loaded but none mapped → 0 (block); roles not loaded → open.
  const rolesLoaded = (actorRoles ?? []).length > 0;
  const knownActorRoles = (actorRoles ?? []).filter((r) => roleLimits[r.toUpperCase()] != null);
  const actorLimit = knownActorRoles.length
    ? Math.max(...knownActorRoles.map((r) => roleLimits[r.toUpperCase()]))
    : (rolesLoaded ? 0 : 99);
  const [proposedGrade, setProposedGrade] = useState("");
  const [reasonCode, setReasonCode] = useState("");
  const { run, busy, refusal } = useAction();

  const modelGrade: string | undefined = rating?.modelGrade;
  const finalGrade: string | undefined = rating?.finalGrade;
  // + = upgrade (toward AAA), matching MasterScale.notches on the server.
  const notch = proposedGrade && modelGrade
    ? gradeCodes.indexOf(modelGrade) - gradeCodes.indexOf(proposedGrade)
    : 0;
  const exceedsLimit = Math.abs(notch) > actorLimit;
  const notchLabel = notch === 0
    ? "no change"
    : `${Math.abs(notch)}-notch ${notch > 0 ? "upgrade" : "downgrade"}`;

  const reason = !actor ? "Sign in to override"
    : !proposedGrade ? "Pick the grade you are overriding to"
    : !reasonCode ? "Select a reason code"
    : exceedsLimit ? `Beyond your override authority (≤ ${actorLimit} notch) — escalate to a higher authority`
    : null;

  const submit = () => run((input) =>
    // `role` is intentionally NOT sent — the server resolves notch authority from the actor.
    risk.overrideRating(refValue, { proposedGrade, reasonCode, note: String(input?.note ?? "") }, actor), {
    confirm: {
      // An override re-opens the confirmation gate (RiskService.overrideRating sets confirmed=false):
      // the new grade is PROPOSED, not of record, until a different named human confirms it.
      title: `Override the current grade to ${proposedGrade}`,
      body: <>Applying sets the current grade from <b>{finalGrade ?? "—"}</b> to <b>{proposedGrade}</b> ({notchLabel} from
        model grade {modelGrade ?? "—"}). PD and capital are re-derived deterministically from the new grade. The rating
        returns to pending approval: <b>{proposedGrade}</b> is not the grade of record until it is confirmed.</>,
      confirmLabel: "Apply override",
      tone: "danger",
      consequence: <>an override of the current grade to <b>{proposedGrade}</b> in your name, with this justification — the rating
        is re-opened for approval, so the grade is proposed (pending approval), not of record</>,
      nextOwner: "A different named human holding the routed rating authority · Approve score (SoD: confirmer ≠ overrider)",
      fields: [{ name: "note", label: "Justification (audited)", kind: "textarea", required: true,
        placeholder: "Why is the model grade being overridden?" }],
    },
    // Same receipt, same words, as the re-score button and the deal-workspace override dialog: an
    // override is where signed-off uplift actually gets overruled, so this screen must say so.
    success: (r: any) => {
      const w = withdrawalNotice(r?.scoreBreakdown?.supersededModifiers);
      return w ? `Rating overridden to ${proposedGrade} — ${w}` : `Rating overridden to ${proposedGrade}`;
    },
    onDone: () => { setProposedGrade(""); setReasonCode(""); onChanged(); },
  });

  return (
    <Card title="Manual rating override"
      sub="A named human overrides the grade — notch-limited by the actor's own role authority, reason-coded and segregation-of-duties checked — and a different named human confirms it before it is the grade of record. No model recommendation pre-fills or drives this."
      right={<HumanBadge label="NAMED HUMAN DECIDES" />}>

      <StatGrid>
        <Stat label="Model grade" value={<GradeBadge grade={modelGrade} />} />
        {/* The current grade with its approval state — an unconfirmed override is proposed, not of record. */}
        <Stat label={currentGrade(rating).label} value={<CurrentGradeValue rating={rating} />} />
        <Stat label="PD" value={fmt.pct(rating?.pd, 2)} />
      </StatGrid>

      {/* Read-only model composite — informs the human, never pre-fills the grade. */}
      <div className="mt-12">
        <Notice kind="info" title={<DeterministicBadge label="DETERMINISTIC · ADVISORY" />}>
          {model && model.answeredCount > 0 ? (
            <span className="row">
              <span>Model composite</span>
              <b>{(model.compositeScore ?? 0).toFixed(1)}/100</b>
              {/* tone from bandTone(): a composite band, not a workflow status */}
              {model.compositeBand && <StatusChip status={model.compositeBand} tone={bandTone(model.compositeBand)} />}
              {model.status !== "CONFIRMED" && <span className="muted">(not yet confirmed)</span>}
              <span className="muted">— read-only reference; it suggests no grade and does not drive this override.</span>
            </span>
          ) : (
            <span className="muted">No model assessment yet — score the model (Model tab) for advisory context. It is optional and never pre-fills the override.</span>
          )}
        </Notice>
      </div>

      <div className="form-grid mt-12">
        <Field label="Override to grade">
          <CodeSelect domain="GRADE_SCALE" value={proposedGrade} onChange={setProposedGrade} placeholder="— select grade —" />
        </Field>
        <Field label="Reason code">
          <CodeSelect domain="OVERRIDE_REASON" value={reasonCode} onChange={setReasonCode} placeholder="— select reason —" />
        </Field>
        <Field label="Your override authority" hint="Resolved by the server from your roles — not a picker.">
          <span className="row gap-6">
            <span className="mono">{actor}</span>
            <span className="muted small">
              {knownActorRoles.length ? knownActorRoles.map((r) => r.replace(/_/g, " ")).join(", ") : "no mapped override role"}
              {" · "}
              <b>{actorLimit >= 99 ? "unlimited notches" : `≤ ${actorLimit} notch`}</b>
            </span>
          </span>
        </Field>
      </div>

      {proposedGrade && (
        <div className="small mt-8">
          Implied move from model grade <b>{modelGrade}</b> → <b>{proposedGrade}</b>: <b>{notchLabel}</b>.
        </div>
      )}
      {exceedsLimit && (
        <Notice kind="warn">Exceeds your authority of {actorLimit} notch(es) — the server will refuse it; escalate to a higher authority.</Notice>
      )}

      <Notice kind="gate" lane="human" laneLabel="NAMED HUMAN DECIDES">
        Applying re-opens the rating for approval: the overridden grade is proposed, not of record, until a different named
        human with the routed authority confirms it. The justification is asked for in the confirmation step and audited.
      </Notice>
      <div className="row mt-8">
        <GateButton busy={busy} onClick={submit} allowed={!reason} reason={proposedGrade && reasonCode ? reason : null}>
          Apply manual override
        </GateButton>
      </div>
      {refusal && <RefusalNotice message={refusal} />}
    </Card>
  );
}

/**
 * Scoring-model runtime — renders the MODEL_DEFINITION resolved for this deal (sections of typed
 * questions, visibility rules, master-driven options, iterative groups), captures answers, computes a
 * deterministic weighted composite, and is confirmed by a named human. The composite never moves
 * the grade of record.
 */

/**
 * The words for a built-in fallback's reason code (module step 3a). The code is the server's
 * ("CODE" or "CODE: detail"); anything unknown is shown literally rather than guessed at.
 */
function fallbackText(reason?: string | null): string {
  if (!reason) return "";
  const i = reason.indexOf(":");
  const code = i < 0 ? reason : reason.slice(0, i);
  const detail = i < 0 ? "" : reason.slice(i + 1).trim();
  switch (code) {
    case "UNMAPPED": return "no Auto-scoring mapping for this question";
    case "MODULE_NO_ANSWER": return `Auto-scoring gave no answer${detail ? ` — ${detail}` : ""}`;
    case "MODULE_UNREACHABLE": return "Auto-scoring not reachable";
    case "MODULE_TIMEOUT": return "Auto-scoring did not answer in time (a later Auto-score replays its result)";
    case "MODULE_REFUSED": return "Auto-scoring refused the request";
    case "MODULE_KIND_REFUSED": return "Auto-scoring's parameter is not a qualitative one";
    case "OPTION_UNMAPPED": return "Auto-scoring's option has no mapped label";
    case "NO_DOCUMENTS": return "no mappable document with text on this deal";
    case "MAPPING_DISABLED": return "Auto-scoring switched off for this model";
    case "MAPPING_INVALID_TARGET": return `the mapping points at a question Auto-scoring may not answer${detail ? ` (${detail})` : ""}`;
    default: return reason;
  }
}


/** A module evidence citation → the shared XAI citation shape (rendered by CitationList). */
function moduleCitations(ev: any): XaiCitation[] {
  return (ev?.citations || []).map((c: any) => ({
    source: `“${c.quote ?? ""}”`,
    locator: [c.fileName, c.docType, `${c.pageBasis === "chunk" ? "chunk" : "page"} ${c.pageNo ?? "?"}`, c.sourceTier != null ? `tier ${c.sourceTier}` : null]
      .filter(Boolean).join(" · "),
    detail: [
      c.claim && c.claim !== c.quote ? c.claim : null,
      c.quoteVerified ? "✓ quote verified against the stored page" : "✗ quote not verified",
      c.polarity ?? null,
    ].filter(Boolean).join(" · "),
  }));
}

function ModelCard({ refValue, rating, model }: {
  refValue: string; rating: any | null; model: { data: any; error: string | null; errorStatus?: number; loading: boolean; reload: () => void };
}) {
  const { actor } = useApp();
  const { run, busy, refusal } = useAction();
  const asStatus = useAsync(() => autoscoringAnswers.status(), []);
  const autoscoringOn = useAiCapability(CAP_AUTOSCORING);
  const [openEvidence, setOpenEvidence] = useState<string | null>(null);
  // A failed status read is "STATUS UNKNOWN", never a guessed ONLINE / OFFLINE.
  const moduleStatus: ModuleStatusValue = asStatus.error || !asStatus.data ? (asStatus.loading ? undefined : null) : {
    available: asStatus.data.available, message: asStatus.data.message ?? undefined,
    clientCallsAModel: asStatus.data.clientCallsAModel ?? undefined,
  };
  const v = model.error && model.errorStatus === 404 ? null : model.data;

  const submit = (answers: any[]) =>
    run(() => models.answer(refValue, answers, actor), { success: "Answer captured", reload: model.reload });

  if (model.loading && !model.data) {
    return <Card title="Scoring model — qualitative path" right={<ModuleStatus module="Auto-scoring" status={moduleStatus} />}><LoadingState label="Loading the scoring model" /></Card>;
  }
  if (model.error && model.errorStatus !== 404) {
    return (
      <Card title="Scoring model — qualitative path" right={<ModuleStatus module="Auto-scoring" status={moduleStatus} />}>
        <ErrorState what="the scoring model" error={model.error} status={model.errorStatus} onRetry={model.reload} />
      </Card>
    );
  }
  if (!v) {
    // Nothing has been drafted yet, by anything: the module's status chip alone, no lane claim.
    return (
      <Card title="Scoring model — qualitative path" right={<ModuleStatus module="Auto-scoring" status={moduleStatus} />}>
        <EmptyState glyph="◷" title="No scoring model resolved yet"
          sub="The qualitative parameters live in the MODEL_DEFINITION model of record (human input, or a machine recommendation a named human adopts). Rate the deal first; then resolve the model for this jurisdiction / segment and score it here."
          action={<Button kind="subtle" busy={busy} onClick={() => run(() => models.resolve(refValue, actor), { success: "Model resolved", reload: model.reload })}>
            Resolve model
          </Button>} />
      </Card>
    );
  }

  // Every question whose slot holds an unadopted machine RECOMMENDATION — the set a named human has to
  // act on before the model can be confirmed. Deliberately NOT `heldQuestions`, which is only what
  // withholds the COMPOSITE: a recommendation on a hidden question holds no figure but still blocks
  // confirmation, so a screen driven by the narrower list would leave the flow with no way forward.
  const heldKeys: string[] = v.outstandingRecommendations || v.heldQuestions || [];
  const allQuestions: any[] = (v.sections || []).flatMap((s: any) => s.questions || []);
  /** A question key ("as_mgmt") → the question's own label, for every place a key would otherwise show. */
  const questionLabel = (key: string) => allQuestions.find((q: any) => q.key === key)?.label || humanizeKey(key);
  // ADOPTER ≠ CONFIRMER, scoped as the server scopes it (ModelEngine.confirm): only a question that is
  // VISIBLE and SCORED with a positive weight — the set that can reach the composite. The set counts
  // whoever ADOPTED a recommendation and whoever DISCARDED one and answered in its place
  // (q.disposedBy). A view from a service that predates disposedBy simply contributes adopters only;
  // the server stays authoritative either way.
  const questionScored = (q: any) => {
    const t = String(q?.type ?? "").toUpperCase();
    return (t === "DROPDOWN" && (!!q.optionsFromMaster || (q.options || []).length > 0))
      || (t === "NUMBER" && (q.scoreBands || []).length > 0);
  };
  const adopters = new Set(allQuestions
    .filter((q: any) => q.visible !== false && Number(q.weight) > 0 && questionScored(q))
    .flatMap((q: any) => [q.adoptedBy, q.disposedBy])
    .map((who: any) => String(who ?? "").trim().toLowerCase()).filter(Boolean));
  const iAdopted = !!actor && adopters.has(actor.trim().toLowerCase());

  // The latest Auto-scoring run on this instance (null when no Auto-scoring map was ever in play).
  const as = v.autoscoring || null;
  const asAnswered: number = as ? (as.answeredCount ?? (as.answered || []).length) : 0;
  const asFallbacks: number = as ? Object.keys(as.fallbacks || {}).length : 0;
  // The flow's lane follows what actually produced the recommendations on file: true only when the
  // latest Auto-scoring run WROTE at least one recommendation a model produced (the module run's own
  // record). A run that answered nothing, a scripted client, or no run at all means every
  // recommendation here came from the built-in heuristic or the module's no-model client.
  const suggestModelDrafted: boolean = as ? (as.recommendationsFromModel ?? 0) > 0 : false;
  const asNote = as
    ? `Auto-scoring run #${as.runId} ${as.status}${as.status === "CONSULTED" ? "" : ` (${fallbackText(as.fallbackReason)})`} · ${asAnswered} answered · ${asFallbacks} built-in`
    : "no Auto-scoring map for this model · built-in heuristic recommends";

  // The server's composite (Scorer.score) is a weighted MEAN over the sections that were actually
  // scored: Σ(sectionScore × weight) / Σ(weight of scored sections). A section with nothing scored
  // carries sectionScore 0.0 and band N/A and is left out of both sums — so it shows "—", never a
  // scored 0.0, and each scored section's weighted share is divided by the SAME Σw, which makes the
  // column add up to the composite printed beside it. Weights are shown as the model defines them:
  // shipped models do not normalise them to 1, so a percentage would misstate them.
  const sectionScored = (s: any) => !s.sectionHeld && s.sectionScore != null && Number(s.weight) > 0
    && !NOT_SCORED_BANDS.has(String(s.sectionBand ?? "").toUpperCase());
  const scoredWeight: number = (v.sections || []).filter(sectionScored).reduce((t: number, s: any) => t + Number(s.weight), 0);
  const modelFactors: XaiFactor[] = (v.sections || []).map((s: any) => {
    const scored = sectionScored(s);
    return {
      label: s.label,
      // A HELD section scored only the questions not awaiting a human — a partial figure, shown, but
      // never a weighted share of a composite that does not exist.
      subScore: scored || s.sectionHeld ? fmt.num(s.sectionScore, 1) : undefined,
      weight: s.weight != null ? fmt.num(s.weight, 2) : undefined,
      contribution: scored && scoredWeight > 0 && !v.compositeHeld ? fmt.num((s.sectionScore * s.weight) / scoredWeight, 1) : undefined,
      tag: s.sectionHeld ? { label: "HELD", kind: "warn" }
        : !scored ? { label: "NOT SCORED", kind: "neutral" }
        : s.sectionBand ? { label: s.sectionBand, kind: bandTone(s.sectionBand) } : undefined,
    };
  });

  const confirmReason = heldKeys.length > 0
    ? `A named human must adopt or discard ${heldKeys.length} recommendation(s) first`
    : !v.valid ? "Unmet constraints — see below"
    : iAdopted ? `You (${actor}) adopted or discarded a recommendation on a scored question of this model — a different person must confirm the answers (SoD · ADOPTER ≠ CONFIRMER)`
    : v.status === "CONFIRMED" ? "The model answers are already confirmed"
    : null;

  // The rating summary's row when it answered; else the model view's authoritativeGrade (the latest
  // rating's finalGrade whatever its state) with its approval state NOT STATED.
  const gradeStat = currentGradeStat(rating, v.authoritativeGrade, "THE MODEL");

  const discardSpec = (what: string) => ({
    title: `Discard ${what}`,
    body: "Discarding writes no answer; the question stays open for a human to answer.",
    confirmLabel: "Discard",
    tone: "danger" as const,
    fields: [{ name: "reason", label: "Reason", kind: "textarea" as const, required: true }],
  });

  return (
    <Card title={`Scoring model (qualitative path) · ${v.displayName}`}
      sub={`Model ${v.modelKey} v${v.modelVersion} — qualitative parameters are human input, or a recommendation (Auto-scoring where mapped, the built-in heuristic elsewhere) that a named human adopts. The grade of record is never changed here.`}
      right={<ModuleStatus module="Auto-scoring" status={moduleStatus} />}>
      <div className="row">
        {as && asAnswered > 0
          ? <ModuleFlow module="Auto-scoring" verb="ANSWERS" modelCalled={suggestModelDrafted}
              human="NAMED HUMAN ADOPTS OR DISCARDS" note={asNote} />
          : <GovFlow lane="det" ai="BUILT-IN HEURISTIC RECOMMENDS" human="NAMED HUMAN ADOPTS OR DISCARDS" note={asNote} />}
        {(!as || asFallbacks > 0 || asAnswered === 0) && <FallbackBadge />}
        <NavLink to="ratingquestionnaire" title="Same model, guided view">Rating Questionnaire →</NavLink>
      </div>
      {!autoscoringOn && (
        <Notice kind="warn">
          AI capability {CAP_AUTOSCORING} is switched off — recommendations come from the built-in fallback; the adopt and
          confirm gates are unchanged.{" "}
          <NavLink to="governance" opts={{ focus: `capability:${CAP_AUTOSCORING}` }}>See AI Governance</NavLink>
        </Notice>
      )}
      {moduleStatus && !moduleStatus.available && (
        <Notice kind="gate">
          {moduleStatus.message} Recommendations on this card come from the built-in heuristic and are marked BUILT-IN FALLBACK · NO MODEL.
        </Notice>
      )}
      {as && (
        <div className="small muted mt-8">
          Auto-scoring run #{as.runId}
          {as.moduleCaseId ? <> · module case <OpaqueId v={as.moduleCaseId} /></> : ""}
          {as.moduleAssessmentRunId ? <> · run <OpaqueId v={as.moduleAssessmentRunId} /></> : ""}
          {as.assessmentClient ? ` · client ${as.assessmentClient}` : ""}
          {as.replayed ? " · replayed" : ""} · {asAnswered} answered · {asFallbacks} built-in ·
          documents sent {as.documentsSent ?? 0} / withheld {as.documentsWithheld ?? 0}
          {as.textTruncated ? " · a document's text was cut at origination's 40,000-character limit" : ""}
          {as.status !== "CONSULTED" && as.fallbackReason ? ` · not used: ${fallbackText(as.fallbackReason)}` : ""}
        </div>
      )}

      <div className="mt-12">
        <StatGrid>
          <Stat label="Composite" value={v.compositeHeld ? "HELD" : `${(v.compositeScore ?? 0).toFixed(1)}/100`} />
          {/* tone from bandTone(): a composite band, not a workflow status */}
          <Stat label="Band" value={v.compositeBand ? <StatusChip status={v.compositeBand} tone={bandTone(v.compositeBand)} /> : "—"} />
          <Stat label="Model answers" value={<StatusChip status={v.status} />} />
          {/* The current grade with its approval state; the model answers never move it either way. */}
          <Stat label={gradeStat.label} value={gradeStat.value} />
        </StatGrid>
      </div>

      <div className="btnrow mt-12">
        <Button busy={busy}
          onClick={() => run(() => models.suggest(refValue, actor), {
            success: "Auto-scored — module parameters pulled; standalone parameters recommended (Auto-scoring where mapped, built-in fallback elsewhere); adopt or discard each",
            reload: model.reload,
          })}>
          Auto-score
        </Button>
        {heldKeys.length > 0 && (
          <Button kind="subtle" busy={busy}
            onClick={() => run(() => models.adopt(refValue, heldKeys, actor), {
              success: `Adopted ${heldKeys.length} recommendation(s) — now human-owned and scored`, reload: model.reload,
            })}>
            Adopt {heldKeys.length} recommendation(s)
          </Button>
        )}
        {heldKeys.length > 0 && (
          <Button kind="ghost" busy={busy}
            onClick={() => run((input) => models.discard(refValue, heldKeys, String(input?.reason ?? ""), actor), {
              confirm: discardSpec(`${heldKeys.length} recommendation(s)`),
              success: `Discarded ${heldKeys.length} recommendation(s) — no answer written`, reload: model.reload,
            })}>
            Discard
          </Button>
        )}
        {/* Gated on the OUTSTANDING RECOMMENDATIONS as well as on `valid`: a recommendation on a
            hidden / unscored question leaves `valid` true while the server still refuses. */}
        <GateButton kind="subtle" busy={busy} allowed={!confirmReason} reason={confirmReason}
          onClick={() => run(() => models.confirm(refValue, actor), {
            confirm: {
              title: "Confirm model answers",
              body: "Confirms the answered parameters and the deterministic composite. The grade of record does not move; whoever adopted, or discarded and answered, a recommendation on a scored question may not confirm.",
              confirmLabel: "Confirm model answers",
            },
            success: "Model answers confirmed", reload: model.reload,
          })}>
          Confirm model answers
        </GateButton>
      </div>
      {refusal && <RefusalNotice message={refusal} rule="ADOPTER ≠ CONFIRMER" />}

      {/* A recommendation is not an answer: it is not scored, and the composite is WITHHELD (not
          quietly computed from the rest) until a named human adopts or discards each one. */}
      {heldKeys.length > 0 && (
        <Notice kind="info" lane="human" laneLabel="HUMAN CONFIRMS">
          {v.compositeHeld
            ? `Composite withheld — ${heldKeys.length} machine recommendation(s) await a named human: `
            : `${heldKeys.length} machine recommendation(s) await a named human before the answers can be confirmed: `}
          {heldKeys.map((k, i) => (
            <span key={k}>{i > 0 ? " · " : ""}<span title={k}>{questionLabel(k)}</span></span>
          ))}. Adopting one makes it a HUMAN answer and scores it; a different human must then confirm the model answers.
        </Notice>
      )}

      {!v.valid && (v.errors || []).length > 0 && (
        <Notice kind="err">Unmet constraints: {v.errors.join(" · ")}</Notice>
      )}

      {modelFactors.length > 0 && (
        <div className="mt-12">
          <ExplainCard
            title="Why this composite score"
            subtitle="Deterministic weighted roll-up of the model's sections — advisory context for the credit decision, never a driver of the grade of record."
            compact
            modelDrafted={false}
            explanation={{
              factors: modelFactors,
              factorHeaders: { factor: "Section", subScore: "Score / 100", weight: "Weight", contribution: "Share of composite" },
              method: `Model ${v.modelKey} v${v.modelVersion} · composite ${v.compositeHeld ? "HELD" : `${(v.compositeScore ?? 0).toFixed(1)}/100 (${v.compositeBand ?? "—"})`} = Σ(score × weight) ÷ Σ(weight of scored sections); a section with nothing scored is left out`,
            }}
          />
        </div>
      )}

      {(v.sections || []).map((s: any) => (
        <div key={s.key} className="mt-16">
          <div className="flexbetween">
            <b>{s.label} <span className="muted">· weight {fmt.num(s.weight, 2)} · {s.kind}</span></b>
            <span className="row gap-6">
              {s.sectionBand && <StatusChip status={s.sectionBand} tone={bandTone(s.sectionBand)} />}
              {s.sectionScore != null && <span className="mono">{s.sectionScore.toFixed(1)}/100</span>}
              <DeterministicBadge label="SECTION SCORE · DETERMINISTIC" />
            </span>
          </div>
          <TableScroll>
            {/* ui-contract: allow raw-table — answer-editor grid: inline inputs per question and an expandable evidence row */}
            <table>
              {/* The Answer select is width:100% of its cell, so in auto layout its column would shrink to
                  nothing beside the badge-heavy Recommendation column ("Ad…" / "Mo…" at 1460 px). The col
                  width is the Answer column's floor; the Recommendation cell's badges wrap (.row). */}
              <colgroup>
                <col />
                <col />
                <col />
                <col width={220} />
                <col />
                <col />
                <col />
              </colgroup>
              <thead><tr><th>Question</th><th>Source</th><th>Recommendation</th><th>Answer</th><th className="num">Weight</th><th className="num">Score</th><th>Gate</th></tr></thead>
              <tbody>
                {(s.questions || []).filter((q: any) => q.visible).flatMap((q: any) => {
                  const isModule = q.source && q.source !== "STANDALONE";
                  const ev = q.autoscoring;
                  const fromAutoscoring = q.recommendationOrigin === "AUTOSCORING"
                    || q.recommendationOrigin === "AUTOSCORING_OVERRIDDEN";
                  const rows = [(
                    <tr key={q.key}>
                      <td>{q.label}{q.required && <span className="muted"> *</span>}
                        {q.visibleWhen && <div className="muted small">shown when {q.visibleWhen}</div>}
                        {q.rationale && <div className="muted small" title={q.rationale}>{q.rationale.length > 90 ? q.rationale.slice(0, 90) + "…" : q.rationale}</div>}</td>
                      <td title={isModule ? `Sourced from ${q.source}` : "Standalone — not fed by another module"}>
                        {isModule ? <Badge kind="info">{q.source}</Badge> : <span className="badge neutral">standalone</span>}
                        {q.answerSource && <span className="muted small"> {q.answerSource}</span>}</td>
                      <td>
                        {fromAutoscoring && (
                          <span className="row gap-6">
                            <Badge kind="info">AUTO-SCORING</Badge>
                            <ProvenanceBadge modelDrafted={q.recommendationModelCalled} aiLabel="MODEL-ASSESSED" engineLabel="NO MODEL CALLED" />
                            {ev && (
                              <Button kind="ghost" size="sm" onClick={() => setOpenEvidence(openEvidence === q.key ? null : q.key)}>
                                {q.recommendationOrigin === "AUTOSCORING_OVERRIDDEN" ? "What the module proposed" : "Evidence"} ({(ev.citations || []).length})
                              </Button>
                            )}
                          </span>
                        )}
                        {q.recommendationOrigin === "BUILT_IN" && (
                          <span>
                            <FallbackBadge />
                            {q.fallbackReason && <div className="muted small">{fallbackText(q.fallbackReason)}</div>}
                          </span>
                        )}
                        {q.held && q.recommendedValue != null && <div className="small">recommends <b>{q.recommendedValue}</b></div>}
                        {q.adoptedBy && q.recommendationOrigin === "AUTOSCORING_OVERRIDDEN" &&
                          <div className="muted small">overridden by {q.adoptedBy}</div>}
                        {q.adoptedBy && q.recommendationOrigin !== "AUTOSCORING_OVERRIDDEN" &&
                          <div className="muted small">adopted by {q.adoptedBy}</div>}
                      </td>
                      <td><QuestionInput q={q} disabled={busy || isModule} onAnswer={submit} /></td>
                      <td className="num">{q.weight ? fmt.num(q.weight, 2) : "—"}</td>
                      {/* A held slot holds a RECOMMENDATION, so it has no score — HELD, with what adopting it would score. */}
                      <td className="num">{q.held
                        ? <span title="Machine recommendation — not scored until a named human adopts it">
                            HELD{q.recommendedScore == null ? "" : ` (${q.recommendedScore.toFixed(0)})`}
                          </span>
                        : q.score == null ? "—" : q.score.toFixed(0)}</td>
                      <td>
                        {q.held ? (
                          <span className="row gap-6">
                            <StatusChip status="PENDING" label="AWAITING NAMED HUMAN" />
                            <Button kind="subtle" size="sm" busy={busy}
                              onClick={() => run(() => models.adopt(refValue, [q.key], actor), {
                                success: `Adopted the recommendation on ${q.label}`, reload: model.reload,
                              })}>
                              Adopt
                            </Button>
                            <Button kind="ghost" size="sm" busy={busy}
                              onClick={() => run((input) => models.discard(refValue, [q.key], String(input?.reason ?? ""), actor), {
                                confirm: discardSpec(`the recommendation on ${q.label}`),
                                success: `Discarded the recommendation on ${q.label}`, reload: model.reload,
                              })}>
                              Discard
                            </Button>
                          </span>
                        ) : q.adoptedBy ? <StatusChip status="ADOPTED" /> : <span className="muted">—</span>}
                      </td>
                    </tr>
                  )];
                  if (openEvidence === q.key && ev) {
                    rows.push(
                      <tr key={`${q.key}-evidence`}>
                        <td colSpan={7}>
                          <div className="stack gap-6">
                            <div>
                              <b>{ev.parameter}</b>: module option <b>{ev.moduleOption}</b>
                              {ev.moduleOptionDescription ? ` — ${ev.moduleOptionDescription}` : ""} → &apos;{ev.mappedValue}&apos;
                              {ev.confidence != null ? ` · confidence ${ev.confidence}` : ""}
                              {ev.overridden && <span className="muted"> · a named human answered a different value; this is what the module proposed</span>}
                            </div>
                            {ev.rationale && <div className="muted">{ev.rationale}</div>}
                            <CitationList citations={moduleCitations(ev)} empty="The module cited no source." />
                            {(ev.reviewReasons || []).length > 0 && (
                              <ul className="muted small mb-0">
                                {(ev.reviewReasons || []).map((rr: string, i: number) => <li key={i}>{rr}</li>)}
                              </ul>
                            )}
                            <div className="muted small">
                              module case <OpaqueId v={ev.moduleCaseId} /> · run <OpaqueId v={ev.moduleAssessmentRunId} /> · frozen snapshot <OpaqueId v={ev.snapshotSha256} />
                            </div>
                          </div>
                        </td>
                      </tr>);
                  }
                  return rows;
                })}
              </tbody>
            </table>
          </TableScroll>
        </div>
      ))}
      <div className="small muted mt-8">
        The composite is a deterministic weighted roll-up of the answers; it is advisory context for the
        credit decision and never pre-fills or moves the grade of record.
      </div>
    </Card>
  );
}

/** Renders the input for one question by type, submitting answers on change. */
function QuestionInput({ q, disabled, onAnswer }: { q: any; disabled: boolean; onAnswer: (a: any[]) => void }) {
  const [newItem, setNewItem] = useState<Record<string, string>>({});
  if (q.type === "DROPDOWN") {
    return (
      <Select disabled={disabled} value={q.answer ?? ""} autoSingle={false}
        onChange={(v) => onAnswer([{ questionKey: q.key, value: v }])}
        placeholder="— select —"
        options={(q.options || []).map((o: any) => ({ code: o.label, label: `${o.label} (${o.score})` }))} />
    );
  }
  if (q.type === "ITERATIVE") {
    const items: any[] = q.items || [];
    const fields: any[] = q.itemFields || [];
    const addItem = () => {
      const idx = items.reduce((m, it) => Math.max(m, (it._index ?? 0) + 1), 0);
      const answers = fields
        .filter((f) => (newItem[f.key] ?? "").trim() !== "")
        .map((f) => ({ questionKey: q.key, itemIndex: idx, itemFieldKey: f.key, value: newItem[f.key] }));
      if (answers.length) { onAnswer(answers); setNewItem({}); }
    };
    const removeItem = (it: any) =>
      onAnswer(fields.map((f) => ({ questionKey: q.key, itemIndex: it._index, itemFieldKey: f.key, value: "" })));
    return (
      <div>
        {items.length > 0 && (
          <TableScroll>
            {/* ui-contract: allow raw-table — iterative-group editor: one row per captured item with a remove control */}
            <table>
              <tbody>
                {items.map((it) => (
                  <tr key={it._index}>
                    {fields.map((f) => <td key={f.key} className="mono">{it[f.key] ?? "—"}</td>)}
                    <td><Button kind="ghost" size="sm" ariaLabel="Remove item" onClick={() => removeItem(it)}>×</Button></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </TableScroll>
        )}
        <div className="row gap-6">
          {fields.map((f) => (
            <input key={f.key} placeholder={f.label} disabled={disabled} value={newItem[f.key] ?? ""}
              onChange={(e) => setNewItem((m) => ({ ...m, [f.key]: e.target.value }))} />
          ))}
          <Button kind="subtle" size="sm" disabled={disabled} onClick={addItem}>Add</Button>
        </div>
        <span className="muted small">{items.length} item(s){q.min ? ` · min ${q.min}` : ""}{q.max ? ` · max ${q.max}` : ""}</span>
      </div>
    );
  }
  // INPUT / NUMBER
  return (
    <input type={q.type === "NUMBER" ? "number" : "text"} disabled={disabled}
      defaultValue={q.answer ?? ""}
      onBlur={(e) => { if ((e.target.value ?? "") !== (q.answer ?? "")) onAnswer([{ questionKey: q.key, value: e.target.value }]); }} />
  );
}
