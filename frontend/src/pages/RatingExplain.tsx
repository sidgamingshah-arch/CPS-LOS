/**
 * RatingExplainPanel — why this grade, and the risk-entity manual reference.
 *
 * Every figure rendered here is DETERMINISTIC: the server recomputes each factor's contribution
 * from the rating's persisted scoreBreakdown and re-grades counterfactuals on the same ladder the
 * rating path used. The panel publishes the server's own reconciliation against the stored total.
 *
 * The optional narrative sits in a GovSplit — prose on the left, the grade of record UNCHANGED on
 * the right. Its lane follows the response's own `aiDrafted`: a model's prose reads AI, the
 * deterministic summary reads DETERMINISTIC, and before anything is drafted the head says so.
 *
 * Mounted as a tab inside RiskLab (no PageHeader of its own).
 */
import { useState } from "react";
import { ratingExplain, fmt } from "../api";
import { useApp } from "../app-context";
import { CAPABILITY_CONTROLS } from "../screens";
import {
  Card, DataTable, DatePicker, DegradedNotice, DeterministicBadge, EmptyState, ErrorState, Field, GateButton,
  GovSplit, GradeBadge, LoadingState, NavLink, Notice, ProvenanceBadge, RefusalNotice, Select, Stat, StatGrid,
  StatusChip, useAction, useAiCapability, useAsync, type Col,
} from "../ui";

interface FactorContribution {
  key: string;
  rank: number;
  value: number;
  score: number;
  weight: number;
  contribution: number;
  contributionPct: number;
}

interface GradeDistance { grade: string; cutoff: number; points: number }

interface Explanation {
  applicationReference: string;
  ratingId: number;
  modelGrade: string;
  finalGrade: string;
  pd: number;
  authoritativeScore: number;
  gradeSource: string;
  scorecardSource: string;
  explainsAuthoritativeScore: boolean;
  ladderSource: string;
  ladderMatchesRating: boolean;
  bandAnalysisAvailable: boolean;
  explainedScore: number;
  recomputedScore: number;
  reconciliationDelta: number;
  reconciliationTolerance: number;
  reconciles: boolean;
  factors: FactorContribution[];
  ladder: Array<{ grade: string; minScore: number }>;
  distanceToUpgrade: GradeDistance | null;
  distanceToDowngrade: GradeDistance | null;
  boundaryDrivers: Array<{
    key: string; contribution: number; scoreWithoutFactor: number;
    gradeWithoutFactor: string; notchesLost: number | null;
  }>;
  swings: Array<{
    key: string; weight: number; worstCaseScore: number; worstCaseGrade: string;
    bestCaseScore: number; bestCaseGrade: string;
  }>;
  overridden: boolean;
  overrideNotches: number;
  overrideNotchMovement?: number;
  reasonCode: string | null;
  summary: string;
  deterministic: boolean;
}

type Driver = Explanation["boundaryDrivers"][number];
type Swing = Explanation["swings"][number];

const CAP_NARRATIVE = CAPABILITY_CONTROLS["ratingexplain.narrative"];

const BLANK_REF = {
  referenceType: "", referenceLabel: "", referenceValue: "",
  referenceSource: "", referenceAsOf: "", justification: "",
};

const FACTOR_COLS: Col<FactorContribution>[] = [
  { key: "rank", header: "#", align: "right" },
  { key: "key", header: "Factor", render: (f) => <span className="mono">{f.key}</span> },
  { key: "value", header: "Value", align: "right", render: (f) => fmt.num(f.value, 2) },
  { key: "score", header: "Score / 100", align: "right", render: (f) => fmt.num(f.score, 1) },
  { key: "weight", header: "Weight", align: "right", render: (f) => fmt.num(f.weight, 2) },
  { key: "contribution", header: "Contribution", align: "right", render: (f) => <b>{fmt.num(f.contribution, 2)}</b> },
  { key: "contributionPct", header: "Share of score", align: "right", render: (f) => `${fmt.num(f.contributionPct, 1)}%` },
];

const DRIVER_COLS: Col<Driver>[] = [
  { key: "key", header: "Factor", render: (d) => <span className="mono">{d.key}</span> },
  { key: "contribution", header: "Contribution", align: "right", render: (d) => fmt.num(d.contribution, 2) },
  { key: "scoreWithoutFactor", header: "Score without it", align: "right", render: (d) => fmt.num(d.scoreWithoutFactor, 2) },
  { key: "gradeWithoutFactor", header: "Grade without it", render: (d) => <GradeBadge grade={d.gradeWithoutFactor} /> },
  { key: "notchesLost", header: "Notches", align: "right", value: (d) => d.notchesLost ?? 0, render: (d) => (d.notchesLost == null ? "—" : String(d.notchesLost)) },
];

const SWING_COLS: Col<Swing>[] = [
  { key: "key", header: "Factor", render: (s) => <span className="mono">{s.key}</span> },
  { key: "weight", header: "Weight", align: "right", render: (s) => fmt.num(s.weight, 2) },
  { key: "worstCaseScore", header: "Worst case", align: "right", render: (s) => fmt.num(s.worstCaseScore, 2) },
  { key: "bestCaseScore", header: "Best case", align: "right", render: (s) => fmt.num(s.bestCaseScore, 2) },
  { key: "range", header: "Grade range", sortable: false, render: (s) => <span className="row gap-6"><GradeBadge grade={s.worstCaseGrade} /> … <GradeBadge grade={s.bestCaseGrade} /></span> },
];

export function RatingExplainPanel({ reference, dealTitle }: { reference: string; dealTitle?: string }) {
  const { actor } = useApp();
  const narrativeOn = useAiCapability(CAP_NARRATIVE);
  const [narrative, setNarrative] = useState<{ aiDrafted: boolean; llmModel: string | null; text: string } | null>(null);
  const [form, setForm] = useState({ ...BLANK_REF });
  const [formError, setFormError] = useState<string | null>(null);
  const draft = useAction();
  const refWrite = useAction();

  const explain = useAsync<Explanation | null>(
    () => (reference ? (ratingExplain.explain(reference) as Promise<Explanation>) : Promise.resolve(null)),
    [reference],
  );
  const types = useAsync<string[]>(() => ratingExplain.referenceTypes(), []);
  const refs = useAsync<any[]>(
    () => (reference ? ratingExplain.references(reference) : Promise.resolve([])),
    [reference],
  );

  const ex = explain.data;

  const runNarrative = () => draft.run(() => ratingExplain.narrative(reference, actor), {
    success: (res: any) => (res?.aiDrafted
      ? "Advisory narrative drafted over the unchanged figures"
      : "No model answered — showing the deterministic explanation verbatim"),
    onDone: (res: any) => setNarrative({ aiDrafted: !!res?.aiDrafted, llmModel: res?.llmModel ?? null, text: res?.narrative ?? "" }),
  });

  const recordReference = () => {
    if (!form.referenceType || !form.referenceValue.trim() || !form.justification.trim()) {
      setFormError("Type, value and justification are all required");
      return;
    }
    setFormError(null);
    refWrite.run(() => ratingExplain.recordReference(reference, {
      referenceType: form.referenceType,
      referenceLabel: form.referenceLabel || undefined,
      referenceValue: form.referenceValue,
      referenceSource: form.referenceSource || undefined,
      referenceAsOf: form.referenceAsOf || undefined,
      justification: form.justification,
    }, actor), {
      success: "Reference recorded — audited against the rating, which is unchanged",
      reload: refs.reload,
      onDone: () => setForm({ ...BLANK_REF }),
    });
  };

  const withdraw = (r: any) => refWrite.run((input) => ratingExplain.withdrawReference(r.id, String(input?.reason ?? ""), actor), {
    confirm: {
      title: `Withdraw reference ${r.referenceValue}`,
      body: "The reference is retained as a record and marked WITHDRAWN. The grade and PD of record do not move.",
      confirmLabel: "Withdraw reference",
      tone: "danger",
      fields: [{ name: "reason", label: "Reason", kind: "textarea", required: true }],
    },
    success: "Reference withdrawn (retained as a record)",
    reload: refs.reload,
  });

  const refCols: Col<any>[] = [
    { key: "referenceType", header: "Type", render: (r) => <span className="mono">{r.referenceType}</span> },
    { key: "referenceValue", header: "Value", render: (r) => (r.referenceLabel ? `${r.referenceValue} · ${r.referenceLabel}` : r.referenceValue) },
    { key: "referenceSource", header: "Source", render: (r) => r.referenceSource ?? "—" },
    { key: "referenceAsOf", header: "As of", nowrap: true, render: (r) => (r.referenceAsOf ? fmt.date(r.referenceAsOf) : "—") },
    { key: "gradeSnapshot", header: "Grade at record", render: (r) => <span className="row gap-6"><GradeBadge grade={r.gradeSnapshot} /><span className="muted">{fmt.pct(r.pdSnapshot, 2)}</span></span> },
    { key: "justification", header: "Justification", render: (r) => <small className="muted">{r.justification}</small> },
    { key: "status", header: "Status", render: (r) => <StatusChip status={r.status} /> },
    {
      key: "actions", header: "", sortable: false, filterable: false, csv: false,
      render: (r) => (r.status === "RECORDED"
        ? <GateButton kind="subtle" size="sm" busy={refWrite.busy} allowed={!!actor} reason={actor ? null : "Sign in to withdraw"}
            onClick={() => withdraw(r)}>Withdraw</GateButton>
        : null),
    },
  ];

  return (
    <div className="grid">
      <Card
        title="Why this grade"
        sub={`${dealTitle ? `${dealTitle} · ` : ""}every number is recomputed server-side from the rating's persisted scoreBreakdown and re-graded on the ladder the rating path used.`}
        right={<DeterministicBadge label="RECOMPUTED FROM THE BREAKDOWN" />}
      >
        {explain.loading && !ex && <LoadingState label="Recomputing the explanation" />}
        {explain.error && explain.errorStatus === 404 && (
          <EmptyState glyph="◎" title="Rate the deal first" sub={explain.error}
            action={<NavLink to="workspace" opts={{ focus: "section:rating" }} kind="button">Rate on the Deal Workspace →</NavLink>} />
        )}
        {explain.error && explain.errorStatus !== 404 && (
          <ErrorState what="the rating explanation" error={explain.error} status={explain.errorStatus} onRetry={explain.reload} />
        )}
        {!explain.loading && !explain.error && !ex && (
          <EmptyState title="Nothing to explain yet" sub="Score the deal first." />
        )}
        {ex && (
          <>
            <StatGrid>
              <Stat label="Grade of record" value={<GradeBadge grade={ex.finalGrade} />}
                    delta={ex.overridden ? `${fmt.notchMovement(ex)} override (${ex.reasonCode ?? "—"})` : "model grade stands"} />
              <Stat label="Deterministic score" value={fmt.num(ex.authoritativeScore, 2)}
                    delta={ex.gradeSource === "MODEL_OF_RECORD"
                      ? "from the confirmed model composite"
                      : `from ${ex.scorecardSource}`} />
              <Stat label="To the next grade up"
                    value={ex.distanceToUpgrade
                      ? `${fmt.num(Math.max(0, ex.distanceToUpgrade.points), 2)} → ${ex.distanceToUpgrade.grade}`
                      : "top"}
                    delta={ex.distanceToUpgrade ? `points · cut-point ${fmt.num(ex.distanceToUpgrade.cutoff, 2)}` : "at the top of the ladder"} />
              <Stat label="Headroom before a downgrade"
                    value={ex.distanceToDowngrade
                      ? `${fmt.num(Math.max(0, ex.distanceToDowngrade.points), 2)} → ${ex.distanceToDowngrade.grade}`
                      : "bottom"}
                    delta={ex.distanceToDowngrade ? `points · floor ${fmt.num(ex.distanceToDowngrade.cutoff, 2)}` : "at the bottom of the ladder"} />
            </StatGrid>

            <div className="row mt-12">
              {/* The reconciliation is the SERVER's own check against the persisted total. */}
              <StatusChip status={ex.reconciles ? "RECONCILES" : "DOES_NOT_RECONCILE"} />
              <span className="small muted">
                Recomputed {fmt.num(ex.recomputedScore, 4)} vs persisted {fmt.num(ex.explainedScore, 4)}
                {" "}(Δ {fmt.num(ex.reconciliationDelta, 4)}, tolerance {fmt.num(ex.reconciliationTolerance, 4)})
              </span>
              {!ex.explainsAuthoritativeScore && (
                <StatusChip status="WARNING" label="FACTORS EXPLAIN THE QUANTITATIVE REFERENCE, NOT THE GRADE OF RECORD" />
              )}
              {!ex.ladderMatchesRating && (
                <StatusChip status="STALE" label={`GRADED ON ${ex.scorecardSource}, NO LONGER AVAILABLE (${ex.ladderSource} ACTIVE)`} />
              )}
            </div>

            <div className="small muted mt-8">{ex.summary}</div>
            <div className="row mt-8 small">
              {ex.overridden && <NavLink to="risklab" opts={{ focus: "tab:override" }}>Override in Risk Lab →</NavLink>}
              <NavLink to="ratingmodifiers">Rating Modifiers →</NavLink>
            </div>

            {ex.factors.length > 0 && (
              <div className="mt-12">
                <DataTable minimal id="rating-explain-factors" columns={FACTOR_COLS} rows={ex.factors} rowKey={(f) => f.key} />
              </div>
            )}

            {!ex.bandAnalysisAvailable && (
              <div className="small muted mt-12">
                Band-boundary analysis and the distance to the next grade are withheld for this
                rating: {ex.explainsAuthoritativeScore
                  ? `the ladder that graded it (${ex.scorecardSource}) is no longer available.`
                  : "the grade of record came from the confirmed qualitative model composite, so the scorecard factors do not decide it."}
              </div>
            )}

            {/* Which factors carry the grade across a band edge. Withheld by the server unless the
                factors graded the deal AND the ladder in hand is the grading one. */}
            {ex.bandAnalysisAvailable && (
              <div className="mt-16">
                <div className="row">
                  <DeterministicBadge label="BAND-BOUNDARY COUNTERFACTUAL" />
                  <span className="small muted">
                    Remove one factor's contribution and re-grade on the same ladder. A grade that
                    changes means that factor alone carries the rating across a band edge.
                  </span>
                </div>
                {ex.boundaryDrivers.length === 0 ? (
                  <div className="small muted mt-8">
                    No single factor decides the grade — the band holds even with any one factor removed.
                  </div>
                ) : (
                  <div className="mt-8">
                    <DataTable minimal id="rating-explain-drivers" columns={DRIVER_COLS} rows={ex.boundaryDrivers} rowKey={(d) => d.key} />
                  </div>
                )}
                {ex.swings.length > 0 && (
                  <div className="mt-12">
                    <DataTable minimal id="rating-explain-swings" columns={SWING_COLS} rows={ex.swings} rowKey={(s) => s.key} />
                  </div>
                )}
              </div>
            )}
          </>
        )}
      </Card>

      {/* Advisory prose beside the untouched figure of record */}
      {ex && (
        <Card
          title="Narrative"
          sub="Optional prose over the same figures — advisory, and never a number of its own."
          right={<GateButton busy={draft.busy} allowed={narrativeOn} onClick={runNarrative}
            reason={narrativeOn ? null : `AI capability ${CAP_NARRATIVE} is switched off — see AI Governance`}>
            Draft narrative
          </GateButton>}
        >
          {!narrativeOn && (
            <Notice kind="warn">
              AI capability {CAP_NARRATIVE} is switched off —{" "}
              <NavLink to="governance" opts={{ focus: `capability:${CAP_NARRATIVE}` }}>see AI Governance</NavLink>.
            </Notice>
          )}
          {draft.refusal && <RefusalNotice message={draft.refusal} />}
          <GovSplit
            modelDrafted={narrative ? narrative.aiDrafted : undefined}
            advisoryLabel={narrative?.aiDrafted
              ? `Narrative${narrative.llmModel ? ` · ${narrative.llmModel}` : ""}`
              : narrative ? "Deterministic summary (no model answered)" : "Narrative — not drafted yet"}
            advisory={<>
              <div>
                {narrative?.text ?? "Draft a narrative to read this explanation as prose. The figures never change."}
              </div>
              {narrative && (
                <div className="row mt-8">
                  <ProvenanceBadge modelDrafted={narrative.aiDrafted} aiLabel="AI-DRAFTED PROSE" engineLabel="DETERMINISTIC SUMMARY" />
                </div>
              )}
            </>}
            authLabel={`Grade of record · PD ${fmt.pct(ex.pd, 2)}`}
            auth={<GradeBadge grade={ex.finalGrade} />}
            unchangedLabel="OF RECORD · UNCHANGED"
          />
        </Card>
      )}

      {/* Risk-entity manual reference */}
      <Card
        title="Manual reference & justification"
        sub="An external rating, committee note or regulatory reference recorded against this rating as audited data. The grade and PD of record do not move."
        right={<span className="badge neutral nowrap">NAMED-HUMAN RECORD · AUDITED</span>}
      >
        {types.error && (
          <DegradedNotice source="RATING_REFERENCE_TYPE master" error={types.error}>
            the reference-type list is empty
          </DegradedNotice>
        )}
        <div className="form-grid">
          <Field label="Reference type" required hint="taxonomy from the RATING_REFERENCE_TYPE master">
            <Select
              value={form.referenceType}
              onChange={(v) => setForm((f) => ({ ...f, referenceType: v }))}
              autoSingle={false}
              placeholder="— select —"
              options={(types.data ?? []).map((t) => ({ code: t, label: t.replace(/_/g, " ") }))}
            />
          </Field>
          <Field label="Reference value" required hint="the agency grade, report number or citation">
            <input value={form.referenceValue}
                   onChange={(e) => setForm((f) => ({ ...f, referenceValue: e.target.value }))} />
          </Field>
          <Field label="Label" hint="short human label, e.g. CRISIL AA-/Stable">
            <input value={form.referenceLabel}
                   onChange={(e) => setForm((f) => ({ ...f, referenceLabel: e.target.value }))} />
          </Field>
          <Field label="Source" hint="agency, committee, regulator or author">
            <input value={form.referenceSource}
                   onChange={(e) => setForm((f) => ({ ...f, referenceSource: e.target.value }))} />
          </Field>
          <Field label="As of" hint="the reference's own date">
            <DatePicker value={form.referenceAsOf} ariaLabel="Reference as-of date"
              onChange={(v) => setForm((f) => ({ ...f, referenceAsOf: v }))} />
          </Field>
          <Field label="Justification" required hint="why this reference is relevant to the rating" error={formError ?? undefined}>
            <input value={form.justification}
                   onChange={(e) => { setFormError(null); setForm((f) => ({ ...f, justification: e.target.value })); }} />
          </Field>
        </div>
        <div className="small mt-4">
          <NavLink to="masters" opts={{ focus: "type:RATING_REFERENCE_TYPE" }}>Reference types in Master Data →</NavLink>
        </div>
        <div className="row mt-8">
          <GateButton busy={refWrite.busy} allowed={!!actor && !!reference} reason={actor ? null : "Sign in to record a reference"}
            onClick={recordReference}>
            Record reference
          </GateButton>
          <span className="small muted">Stored as a first-class record with a read-only grade / PD snapshot.</span>
        </div>
        {refWrite.refusal && <RefusalNotice message={refWrite.refusal} />}

        <div className="mt-12">
          {refs.error
            ? <ErrorState what="recorded references" error={refs.error} status={refs.errorStatus} onRetry={refs.reload} />
            : (refs.data ?? []).length > 0 && (
              <DataTable minimal id="rating-explain-references" columns={refCols} rows={refs.data ?? []}
                rowKey={(r: any) => String(r.id)} loading={refs.loading} />
            )}
        </div>
      </Card>
    </div>
  );
}

export default RatingExplainPanel;
