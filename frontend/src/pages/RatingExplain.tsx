/**
 * RatingExplainPanel — why this grade, and the risk-entity manual reference.
 *
 * Every figure rendered here is DETERMINISTIC: the server recomputes each factor's
 * contribution from the rating's persisted scoreBreakdown and re-grades counterfactuals on
 * the same ladder the rating path used. Nothing is narrated by a model, which is why the
 * figures wear DeterministicBadge and the panel publishes its own reconciliation against
 * the stored total.
 *
 * The optional AI narrative sits in a GovSplit — advisory prose on the left, the
 * authoritative grade UNCHANGED on the right — so it is impossible to mistake the prose
 * for the figure.
 *
 * Mounted as a tab inside RiskLab (see RiskLab.tsx).
 */
import { useState } from "react";
import { ratingExplain, fmt } from "../api";
import { useApp } from "../app-context";
import {
  AiBadge, Badge, Button, Card, DeterministicBadge, EmptyState, Field, GovSplit, GradeBadge,
  HumanBadge, InfoDot, Select, Stat, Unchanged, useAsync,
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
  reasonCode: string | null;
  summary: string;
  deterministic: boolean;
}

const BLANK_REF = {
  referenceType: "", referenceLabel: "", referenceValue: "",
  referenceSource: "", referenceAsOf: "", justification: "",
};

export function RatingExplainPanel({ reference, dealTitle }: { reference: string; dealTitle?: string }) {
  const { actor, notify } = useApp();
  const [narrative, setNarrative] = useState<{ aiDrafted: boolean; llmModel: string | null; text: string } | null>(null);
  const [narrateBusy, setNarrateBusy] = useState(false);
  const [refBusy, setRefBusy] = useState(false);
  const [form, setForm] = useState({ ...BLANK_REF });

  const explain = useAsync<Explanation | null>(
    () => (reference ? (ratingExplain.explain(reference) as Promise<Explanation>) : Promise.resolve(null)),
    [reference],
  );
  const types = useAsync<string[]>(
    () => ratingExplain.referenceTypes().catch(() => [] as string[]),
    [],
  );
  const refs = useAsync<any[]>(
    () => (reference ? ratingExplain.references(reference).catch(() => [] as any[]) : Promise.resolve([])),
    [reference],
  );

  const ex = explain.data;

  const runNarrative = async () => {
    if (!reference) return;
    setNarrateBusy(true);
    try {
      const res = await ratingExplain.narrative(reference, actor);
      setNarrative({ aiDrafted: !!res.aiDrafted, llmModel: res.llmModel ?? null, text: res.narrative });
      notify(res.aiDrafted
        ? "Advisory narrative drafted over the unchanged figures"
        : "No external model configured — showing the deterministic explanation verbatim");
    } catch (e: any) {
      notify(e.message, true);
    } finally {
      setNarrateBusy(false);
    }
  };

  const recordReference = async () => {
    if (!reference) return;
    if (!form.referenceType || !form.referenceValue.trim() || !form.justification.trim()) {
      notify("Type, value and justification are all required", true);
      return;
    }
    setRefBusy(true);
    try {
      await ratingExplain.recordReference(reference, {
        referenceType: form.referenceType,
        referenceLabel: form.referenceLabel || undefined,
        referenceValue: form.referenceValue,
        referenceSource: form.referenceSource || undefined,
        referenceAsOf: form.referenceAsOf || undefined,
        justification: form.justification,
      }, actor);
      notify("Reference recorded — audited against the rating, which is unchanged");
      setForm({ ...BLANK_REF });
      refs.reload();
    } catch (e: any) {
      notify(e.message, true);
    } finally {
      setRefBusy(false);
    }
  };

  const withdraw = async (id: number) => {
    const reason = window.prompt("Reason to withdraw this reference?") ?? "";
    if (!reason.trim()) {
      notify("A reason is mandatory to withdraw a reference", true);
      return;
    }
    setRefBusy(true);
    try {
      await ratingExplain.withdrawReference(id, reason, actor);
      notify("Reference withdrawn (retained as a record)");
      refs.reload();
    } catch (e: any) {
      notify(e.message, true);
    } finally {
      setRefBusy(false);
    }
  };

  return (
    <div className="grid">
      <Card
        title="Why this grade"
        sub={dealTitle}
        right={<div className="inline" style={{ gap: 8, flexWrap: "wrap" }}>
          <DeterministicBadge label="RECOMPUTED FROM THE BREAKDOWN" />
          <InfoDot text={<>
            Every number here is recomputed server-side from the rating's persisted
            <b> scoreBreakdown</b> and re-graded on the same ladder the rating path used. No model
            produces or alters a figure; the panel publishes its own reconciliation so you can see that.
          </>} />
        </div>}
      >
        {explain.loading && <div className="loading">Recomputing the explanation…</div>}
        {!explain.loading && explain.error && (
          <div className="muted">{explain.error}</div>
        )}
        {!explain.loading && !explain.error && !ex && (
          <EmptyState title="Nothing to explain yet" sub="Score the deal first." />
        )}
        {ex && (
          <>
            <div className="grid cols-4">
              <Stat label="Grade of record" value={<GradeBadge grade={ex.finalGrade} />}
                    delta={ex.overridden ? `${ex.overrideNotches}-notch override (${ex.reasonCode ?? "—"})` : "model grade stands"} />
              <Stat label="Deterministic score" value={fmt.num(ex.authoritativeScore, 2)}
                    delta={ex.gradeSource === "MODEL_OF_RECORD"
                      ? "from the confirmed model composite"
                      : `from ${ex.scorecardSource}`} />
              <Stat label="To the next grade up"
                    value={ex.distanceToUpgrade
                      ? `${fmt.num(Math.max(0, ex.distanceToUpgrade.points), 2)} pts → ${ex.distanceToUpgrade.grade}`
                      : "at the top of the ladder"}
                    delta={ex.distanceToUpgrade ? `cut-point ${fmt.num(ex.distanceToUpgrade.cutoff, 2)}` : undefined} />
              <Stat label="Headroom before a downgrade"
                    value={ex.distanceToDowngrade
                      ? `${fmt.num(Math.max(0, ex.distanceToDowngrade.points), 2)} pts → ${ex.distanceToDowngrade.grade}`
                      : "at the bottom of the ladder"}
                    delta={ex.distanceToDowngrade ? `floor ${fmt.num(ex.distanceToDowngrade.cutoff, 2)}` : undefined} />
            </div>

            <div className="inline" style={{ gap: 10, marginTop: 12, alignItems: "center", flexWrap: "wrap" }}>
              <Badge kind={ex.reconciles ? "ok" : "bad"}>
                {ex.reconciles ? "Reconciles" : "Does not reconcile"}
              </Badge>
              <span className="muted" style={{ fontSize: 12 }}>
                Recomputed {fmt.num(ex.recomputedScore, 4)} vs persisted {fmt.num(ex.explainedScore, 4)}
                {" "}(Δ {fmt.num(ex.reconciliationDelta, 4)}, tolerance {fmt.num(ex.reconciliationTolerance, 4)})
              </span>
              {!ex.explainsAuthoritativeScore && (
                <Badge kind="warn">factors explain the quantitative reference, not the grade of record</Badge>
              )}
              {!ex.ladderMatchesRating && (
                <Badge kind="warn">
                  graded on {ex.scorecardSource}, no longer available ({ex.ladderSource} active)
                </Badge>
              )}
            </div>

            <div className="muted" style={{ marginTop: 10, fontSize: 13 }}>{ex.summary}</div>

            {/* Per-factor contribution — the deterministic figure table */}
            {ex.factors.length > 0 && (
              <div style={{ marginTop: 14, overflowX: "auto" }}>
                <table className="table">
                  <thead>
                    <tr>
                      <th>#</th>
                      <th>Factor</th>
                      <th>Value</th>
                      <th>Score / 100</th>
                      <th>Weight</th>
                      <th>Contribution</th>
                      <th>Share of score</th>
                    </tr>
                  </thead>
                  <tbody>
                    {ex.factors.map((f) => (
                      <tr key={f.key}>
                        <td className="mono">{f.rank}</td>
                        <td className="mono">{f.key}</td>
                        <td>{fmt.num(f.value, 2)}</td>
                        <td>{fmt.num(f.score, 1)}</td>
                        <td>{fmt.num(f.weight, 2)}</td>
                        <td><b>{fmt.num(f.contribution, 2)}</b></td>
                        <td>{fmt.num(f.contributionPct, 1)}%</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}

            {!ex.bandAnalysisAvailable && (
              <div className="muted" style={{ marginTop: 14, fontSize: 12 }}>
                Band-boundary analysis and the distance to the next grade are withheld for this
                rating: {ex.explainsAuthoritativeScore
                  ? `the ladder that graded it (${ex.scorecardSource}) is no longer available.`
                  : "the grade of record came from the confirmed qualitative model composite, so the scorecard factors below do not decide it."}
              </div>
            )}

            {/* Which factors carry the grade across a band edge. Withheld by the server unless
                the factors graded the deal AND the ladder in hand is the grading one — better an
                absent figure than a right-looking one computed on the wrong ladder. */}
            {ex.bandAnalysisAvailable && (
              <div style={{ marginTop: 16, paddingTop: 12, borderTop: "1px solid var(--border, #e5e7eb)" }}>
                <div className="inline" style={{ gap: 10, marginBottom: 8, alignItems: "center", flexWrap: "wrap" }}>
                  <DeterministicBadge label="BAND-BOUNDARY COUNTERFACTUAL" />
                  <span className="muted" style={{ fontSize: 12 }}>
                    Remove one factor's contribution and re-grade on the same ladder. A grade that
                    changes means that factor alone carries the rating across a band edge.
                  </span>
                </div>
                {ex.boundaryDrivers.length === 0 ? (
                  <div className="muted" style={{ fontSize: 12 }}>
                    No single factor decides the grade — the band holds even with any one factor removed.
                  </div>
                ) : (
                  <div style={{ overflowX: "auto" }}>
                    <table className="table">
                      <thead>
                        <tr>
                          <th>Factor</th>
                          <th>Contribution</th>
                          <th>Score without it</th>
                          <th>Grade without it</th>
                          <th>Notches</th>
                        </tr>
                      </thead>
                      <tbody>
                        {ex.boundaryDrivers.map((d) => (
                          <tr key={d.key}>
                            <td className="mono">{d.key}</td>
                            <td>{fmt.num(d.contribution, 2)}</td>
                            <td>{fmt.num(d.scoreWithoutFactor, 2)}</td>
                            <td><GradeBadge grade={d.gradeWithoutFactor} /></td>
                            <td>{d.notchesLost == null ? "—" : d.notchesLost}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
                {ex.swings.length > 0 && (
                  <div style={{ overflowX: "auto", marginTop: 12 }}>
                    <table className="table">
                      <thead>
                        <tr>
                          <th>Factor</th>
                          <th>Weight</th>
                          <th>Worst case</th>
                          <th>Best case</th>
                          <th>Grade range</th>
                        </tr>
                      </thead>
                      <tbody>
                        {ex.swings.map((s) => (
                          <tr key={s.key}>
                            <td className="mono">{s.key}</td>
                            <td>{fmt.num(s.weight, 2)}</td>
                            <td>{fmt.num(s.worstCaseScore, 2)}</td>
                            <td>{fmt.num(s.bestCaseScore, 2)}</td>
                            <td>
                              <GradeBadge grade={s.worstCaseGrade} /> … <GradeBadge grade={s.bestCaseGrade} />
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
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
          right={<Button busy={narrateBusy} disabled={narrateBusy} onClick={runNarrative}>
            Draft narrative
          </Button>}
        >
          <GovSplit
            advisoryLabel={narrative?.aiDrafted
              ? `AI narrative${narrative.llmModel ? ` · ${narrative.llmModel}` : ""}`
              : "Narrative (deterministic until a model is configured)"}
            advisory={<>
              <div style={{ fontSize: 13 }}>
                {narrative?.text ?? "Draft a narrative to read this explanation as prose. The figures never change."}
              </div>
              <div className="inline" style={{ gap: 8, marginTop: 8, flexWrap: "wrap" }}>
                {narrative && (narrative.aiDrafted
                  ? <AiBadge label="AI-DRAFTED PROSE" />
                  : <DeterministicBadge label="DETERMINISTIC SUMMARY" />)}
              </div>
            </>}
            authLabel={`Grade of record · PD ${fmt.pct(ex.pd, 2)}`}
            auth={<div className="inline" style={{ gap: 8, alignItems: "center", flexWrap: "wrap" }}>
              <GradeBadge grade={ex.finalGrade} />
              <Unchanged label="UNCHANGED" />
            </div>}
          />
        </Card>
      )}

      {/* Risk-entity manual reference */}
      <Card
        title="Manual reference &amp; justification"
        sub="An external rating, committee note or regulatory reference recorded against this rating as audited data."
        right={<HumanBadge label="NAMED HUMAN RECORD" />}
      >
        <div className="grid cols-3">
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
          <Field label="As of" hint="the reference's own date (ISO)">
            <input type="date" value={form.referenceAsOf}
                   onChange={(e) => setForm((f) => ({ ...f, referenceAsOf: e.target.value }))} />
          </Field>
          <Field label="Justification" required hint="why this reference is relevant to the rating">
            <input value={form.justification}
                   onChange={(e) => setForm((f) => ({ ...f, justification: e.target.value }))} />
          </Field>
        </div>
        <div className="inline" style={{ gap: 10, marginTop: 10, alignItems: "center", flexWrap: "wrap" }}>
          <Button kind="primary" busy={refBusy} disabled={refBusy || !reference} onClick={recordReference}>
            Record reference
          </Button>
          <Unchanged label="GRADE / PD PRESERVED" />
          <span className="muted" style={{ fontSize: 12 }}>
            Acting as {actor} · stored as a first-class record with a read-only grade/PD snapshot.
          </span>
        </div>

        {(refs.data ?? []).length > 0 && (
          <div style={{ overflowX: "auto", marginTop: 14 }}>
            <table className="table">
              <thead>
                <tr>
                  <th>Type</th>
                  <th>Value</th>
                  <th>Source</th>
                  <th>As of</th>
                  <th>Grade at record</th>
                  <th>Justification</th>
                  <th>Status</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {(refs.data ?? []).map((r: any) => (
                  <tr key={r.id}>
                    <td className="mono">{r.referenceType}</td>
                    <td>{r.referenceLabel ? `${r.referenceValue} · ${r.referenceLabel}` : r.referenceValue}</td>
                    <td>{r.referenceSource ?? "—"}</td>
                    <td>{r.referenceAsOf ? fmt.date(r.referenceAsOf) : "—"}</td>
                    <td>
                      <GradeBadge grade={r.gradeSnapshot} />{" "}
                      <span className="muted">{fmt.pct(r.pdSnapshot, 2)}</span>
                    </td>
                    <td style={{ maxWidth: 300 }}><small className="prov">{r.justification}</small></td>
                    <td><Badge kind={r.status === "WITHDRAWN" ? "" : "ok"}>{r.status}</Badge></td>
                    <td>
                      {r.status === "RECORDED" && (
                        <Button kind="subtle" busy={refBusy} disabled={refBusy}
                                onClick={() => withdraw(r.id)}>Withdraw</Button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
    </div>
  );
}

export default RatingExplainPanel;
