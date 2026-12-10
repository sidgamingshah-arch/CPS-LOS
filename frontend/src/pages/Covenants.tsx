/**
 * Covenants — the decision-service covenant surface for the active deal (contract §2.2):
 *  - covenants of record, and library suggestions from the COVENANT_LIBRARY master tightened for
 *    the deal's grade of record (CovenantService has no LlmClient: master data, never a model);
 *  - covenant testing against the latest confirmed spread (deterministic);
 *  - the tracking state machine with maker-checker waiver / extension (CovenantTracking);
 *  - covenant intelligence: extraction from CP free text and compliance-certificate assessment,
 *    each a DRAFT a named human confirms or rejects. The lane of every row follows its own
 *    extractedBy / assessedBy marker (provenanceFromActor), never the screen.
 */
import { useCallback, useEffect, useMemo, useState } from "react";
import { decision, fmt, risk, tracking } from "../api";
import { useApp } from "../app-context";
import {
  AsyncState, Button, Card, DataTable, DegradedNotice, DeterministicBadge, Field, Fold, GateButton, GovFlow, NavLink,
  Notice, PageHeader, Panel, ProvenanceBadge, RefusalNotice, RequireDeal, SafetyFlags, StatusChip, Unchanged, humanize,
  provenanceFromActor, useAction, useAiCapability, useAsync, useFocus, type Col, type Tone,
} from "../ui";
import CovenantTracking from "./CovenantTracking";
import {
  AddedAfterSanctionChip, ChangedAfterSanctionChip, addedAfterSanction, changedAfterSanction, statesChanges, type AfterSanction,
} from "./covenant-sanction";
import { CurrentGradeValue, currentGrade, sanctionOf, useDecisionHistory } from "./rating-grades";

const COV_CAP = "covenant-intel";

/** Book-wide schedule reads, each carrying applicationReference: `breaches` places BREACHED /
 *  OVERDUE schedules, `upcoming` every non-waived schedule due from today on. */
type ScheduleRead = () => Promise<any[]>;
const BOOK_SCHEDULE_READS: ScheduleRead[] = [
  () => tracking.breaches(),
  () => tracking.upcoming(36500),
];

/**
 * The deal that owns schedule `id` (contract §2.6: a focused record of another deal moves the deal
 * FIRST): the active deal when it lists the schedule, else the first book-wide read that places it.
 */
async function scheduleOwner(id: string, active?: string): Promise<{ owner?: string; failed: string[] }> {
  const failed: string[] = [];
  const reads: { what: string; read: ScheduleRead }[] = [
    ...(active ? [{ what: `the schedules of ${active}`, read: () => tracking.list(active) }] : []),
    ...BOOK_SCHEDULE_READS.map((read) => ({ what: "the book-wide covenant schedules", read })),
  ];
  for (const { what, read } of reads) {
    let rows: any[] = [];
    try { rows = (await read()) ?? []; } catch (e: any) { failed.push(`${what}: ${e?.message ?? e}`); continue; }
    const hit = rows.find((x: any) => String(x.id) === id);
    if (hit) return { owner: hit.applicationReference ?? active, failed };
  }
  return { failed };
}

export default function Covenants() {
  const ctx = useApp();
  const [focusSchedule, setFocusSchedule] = useState<string | null>(null);
  const [focusAssessment, setFocusAssessment] = useState<string | null>(null);
  // A schedule link carries no deal (dealFromFocus): resolve its deal, switch to it, then select —
  // never report it missing on whichever deal happened to be active.
  const [resolving, setResolving] = useState<string | null>(null);
  const [unplaced, setUnplaced] = useState<{ id: string; failed: string[] } | null>(null);
  useFocus("schedule", (id) => {
    setUnplaced(null);
    setResolving(id);
    scheduleOwner(id, ctx.ref).then(({ owner, failed }) => {
      if (!owner) { setUnplaced({ id, failed }); return; }
      if (owner !== ctx.ref) ctx.setDeal(owner);
      setFocusSchedule(id);
    }).finally(() => setResolving(null));
  });
  useFocus("assessment", (id) => setFocusAssessment(id));
  const scheduleFocused = useCallback(() => setFocusSchedule(null), []);
  const assessmentFocused = useCallback(() => setFocusAssessment(null), []);
  return (
    <div className="grid">
      <PageHeader lanes={["ai", "human", "det"]} aiCapability={COV_CAP} context="deal" />
      {resolving && <Notice kind="info">Locating covenant schedule {resolving} and its deal…</Notice>}
      {unplaced && (unplaced.failed.length > 0 ? (
        <DegradedNotice source="Covenant schedules" error={unplaced.failed.join(" · ")}>
          schedule {unplaced.id} could not be placed on its deal — pick its deal in the Deal picker above
        </DegradedNotice>
      ) : (
        <Notice kind="warn" title={`Covenant schedule ${unplaced.id} could not be placed`}>
          It is not on {ctx.ref ?? "the active deal"}, and no book-wide covenant read lists it. Pick its deal in the
          Deal picker above to open it.
        </Notice>
      ))}
      <RequireDeal>
        {(ref, deal) => (
          <CovenantsBody key={ref} reference={ref} deal={deal}
            focusSchedule={focusSchedule} onScheduleFocused={scheduleFocused}
            focusAssessment={focusAssessment} onAssessmentFocused={assessmentFocused} />
        )}
      </RequireDeal>
    </div>
  );
}

function CovenantsBody({ reference, deal, focusSchedule, onScheduleFocused, focusAssessment, onAssessmentFocused }: {
  reference: string; deal: any;
  focusSchedule: string | null; onScheduleFocused: () => void;
  focusAssessment: string | null; onAssessmentFocused: () => void;
}) {
  const ctx = useApp();
  const summary = useAsync(() => risk.summary(reference), [reference]);
  const covs = useAsync(() => decision.covenants(reference), [reference]);
  const tests = useAsync(() => decision.covenantTests(reference), [reference]);
  const { run, busy, refusal, refusalKind } = useAction();
  const [testsRun, setTestsRun] = useState(false);
  // The sanction of record (latest DECIDED APPROVE / CONDITIONAL_APPROVE): a covenant created after
  // its decidedAt was not part of what the approver sanctioned, and is marked so (never locked here).
  const hist = useDecisionHistory(reference);
  const sanction = useMemo(() => sanctionOf(hist.data), [hist.data]);
  const afterSanction = useMemo(() => {
    const m = new Map<number, AfterSanction>();
    for (const c of covs.data ?? []) {
      const a = addedAfterSanction(c, sanction);
      if (a && c.id != null) m.set(Number(c.id), a);
    }
    return m;
  }, [covs.data, sanction]);
  // Changed after the sanction: only once the covenant read carries updatedAt / updatedBy (optional);
  // without it a change cannot be dated, and the card says so instead of implying none happened.
  const changesStated = statesChanges(covs.data);
  const changedAfter = useMemo(() => {
    const m = new Map<number, AfterSanction>();
    for (const c of covs.data ?? []) {
      const a = changedAfterSanction(c, sanction);
      if (a && c.id != null) m.set(Number(c.id), a);
    }
    return m;
  }, [covs.data, sanction]);

  const rating = summary.data?.rating ?? null;
  const grade: string | undefined = rating?.finalGrade ?? undefined;
  // The grade's state: an unconfirmed (e.g. overridden) grade is proposed, never "of record".
  const gradeState = rating ? currentGrade(rating) : null;
  const testList: any[] = useMemo(() => tests.data ?? [], [tests.data]);
  // The latest test per covenant is the test of record; the history keeps every observation.
  const latestTests = useMemo(() => {
    const byCov = new Map<string, any>();
    for (const t of testList) {
      const k = String(t.covenantId ?? t.metric);
      const prev = byCov.get(k);
      if (!prev || String(t.testedAt) > String(prev.testedAt)) byCov.set(k, t);
    }
    return [...byCov.values()];
  }, [testList]);
  const breaches = latestTests.filter((t) => t.passed === false);
  const spreadConfirmed = deal?.spreadConfirmed === true;

  const addSuggested = () => run(async () => {
    const sugg = await decision.suggest(String(grade));
    for (const s of sugg) await decision.addCovenant(reference, s, ctx.actor);
    return sugg.length;
  }, {
    confirm: {
      title: "Add the library-suggested covenants",
      body: `Adds the COVENANT_LIBRARY covenants for grade ${grade} to ${reference} as covenants of record.`,
      confirmLabel: "Add covenants",
    },
    success: (n: number) => `Added ${n} library covenant(s)`,
    reload: covs.reload,
  });

  const runTests = () => run(() => decision.testCovenants(reference, ctx.actor), {
    success: (r: any[]) => `Tested ${r?.length ?? 0} covenant(s)`,
    reload: () => { tests.reload(); setTestsRun(true); },
  });

  return (
    <>
      {breaches.length > 0 && (
        <Notice kind="err" title={`${breaches.length} covenant breach(es) on the latest tests`}>
          {breaches.map((t) => `${t.metric} ${t.operator} ${t.threshold} (observed ${fmt.num(t.observed, 2)})`).join(", ")} — deterministic recompute. Remediation is tracked in{" "}
          <NavLink to="exceptions" showDisabled>Exceptions & Reminders</NavLink> and{" "}
          <NavLink to="monitoring" showDisabled>Deferrals & Conditions (MER)</NavLink>; waivers and extensions are requested on the schedule below.
        </Notice>
      )}

      <Card title="Covenants of record"
        sub={covs.data ? `${covs.data.length} covenant(s)`
          + ` · ${gradeState && !gradeState.ofRecord ? "proposed grade (pending approval)" : "grade of record"} ${grade ?? "not rated"}`
          + `${sanction ? ` · sanctioned ${fmt.dateTime(sanction.decidedAt)} (decision #${sanction.id})` : " · no sanction yet"}`
          + `${afterSanction.size > 0 ? ` · ${afterSanction.size} added after sanction` : ""}`
          + `${changedAfter.size > 0 ? ` · ${changedAfter.size} changed after sanction` : ""}` : undefined}
        right={
          <div className="row gap-6">
            {rating && <CurrentGradeValue rating={rating} />}
            <GateButton kind="subtle" size="sm" busy={busy} allowed={!!grade}
              reason={grade ? null : "Rate the deal first — the library tightens covenants by grade"}
              onClick={addSuggested}>+ Add library-suggested covenants…</GateButton>
          </div>
        }>
        {!summary.loading && !summary.error && !grade && (
          <Notice kind="warn" title="Rate the deal first">
            Library covenants are tightened for the grade of record, and this deal has none yet.{" "}
            <NavLink to="risklab" showDisabled>Open Risk Lab →</NavLink>
          </Notice>
        )}
        {hist.error && (
          <DegradedNotice source="Decision history" error={hist.error}>covenants added after the sanction cannot be marked</DegradedNotice>
        )}
        {afterSanction.size > 0 && (
          <Notice kind="warn" title={`${afterSanction.size} covenant(s) added after the sanction of record`}>
            Added after decision #{sanction?.id} was decided ({fmt.dateTime(sanction?.decidedAt)}), so the approver did not
            sanction them. They are marked below; nothing here locks or re-approves them.
          </Notice>
        )}
        {changedAfter.size > 0 && (
          <Notice kind="warn" title={`${changedAfter.size} covenant(s) changed after the sanction of record`}>
            Changed after decision #{sanction?.id} was decided ({fmt.dateTime(sanction?.decidedAt)}), so they no longer read as
            the approver sanctioned them. Who changed each and when is marked below; nothing here locks or re-approves them.
          </Notice>
        )}
        {sanction && covs.data && covs.data.length > 0 && !changesStated && (
          <div className="small muted mb-8" data-covenant-changes="not-stated">
            Changed after sanction: <b>NOT STATED</b> — the covenant read carries no updated-at, so only covenants added after
            the sanction are marked; a later change to one that existed at the sanction cannot be dated here.
          </div>
        )}
        <AsyncState q={covs} what="covenants" isEmpty={(d) => (d ?? []).length === 0}
          empty={{ title: "No covenants yet", sub: "Add the library-suggested covenants, or confirm one extracted from the CP text below." }}>
          {(rows) => (
            <DataTable<any> id="covenants-of-record" minimal={rows.length <= 12} rows={rows} rowKey={(c) => String(c.id)}
              columns={([
                {
                  key: "metric", header: "Metric", render: (c: any) => (
                    <div><b>{c.metric}</b><div className="small muted">{humanize(c.covenantType)}{c.createdBy && <> · {c.createdBy}</>}</div></div>
                  ),
                },
                {
                  key: "createdAt", header: "Added", value: (c: any) => String(c.createdAt ?? ""),
                  render: (c: any) => (
                    <div>
                      <span className="nowrap">{c.createdAt ? fmt.dateTime(c.createdAt) : "—"}</span>
                      <AddedAfterSanctionChip a={afterSanction.get(Number(c.id)) ?? null} showDate={false} />
                      <ChangedAfterSanctionChip a={changedAfter.get(Number(c.id)) ?? null} />
                    </div>
                  ),
                },
                { key: "test", header: "Test", value: (c: any) => `${c.operator} ${c.threshold}`, render: (c: any) => <span className="mono nowrap">{c.operator} {c.threshold ?? "—"}</span> },
                { key: "testFrequency", header: "Frequency", render: (c: any) => humanize(c.testFrequency) },
                { key: "curePeriodDays", header: "Cure (days)", align: "right" },
                { key: "breachSeverity", header: "Severity", render: (c: any) => <StatusChip status={c.breachSeverity} /> },
              ] as Col<any>[]).map((col) => ({ ...col, sortable: false }))} />
          )}
        </AsyncState>
      </Card>

      <Card title="Covenant testing"
        sub="Tests every active covenant against the latest confirmed spread ratios; each observation is kept."
        right={
          <div className="row gap-6">
            <DeterministicBadge label="COVENANT TEST · OF RECORD" />
            <Button kind="subtle" size="sm" busy={busy} disabled={(covs.data ?? []).length === 0} onClick={runTests}>Run covenant tests</Button>
          </div>
        }>
        {!spreadConfirmed && (
          <Notice kind="warn" title="No confirmed spread">
            A test reads the confirmed spread&apos;s ratios; without one every observation reads 0.{" "}
            <NavLink to="spreading" showDisabled>Open Financial Spreading →</NavLink>
          </Notice>
        )}
        <AsyncState q={tests} what="covenant tests" isEmpty={(d) => (d ?? []).length === 0}
          empty={{ title: "No tests yet", sub: "Set up covenants, then run the covenant tests." }}>
          {(rows) => (
            <Fold label="Show the test history" count={rows.length} forceOpen={testsRun}>
              <DataTable<any> id="covenant-tests" rows={rows} rowKey={(t) => String(t.id)} initialSort={{ key: "testedAt", dir: "desc" }}
                initialPageSize={10}
                columns={[
                  { key: "testedAt", header: "When", nowrap: true, render: (t) => fmt.dateTime(t.testedAt) },
                  { key: "metric", header: "Metric" },
                  { key: "test", header: "Test", value: (t) => `${t.operator} ${t.threshold}`, render: (t) => <span className="mono nowrap">{t.operator} {t.threshold}</span> },
                  { key: "observed", header: "Observed", align: "right", render: (t) => fmt.num(t.observed, 2) },
                  { key: "passed", header: "Result", value: (t) => (t.passed ? "PASS" : "BREACH"), render: (t) => <StatusChip status={t.passed ? "PASS" : "BREACH"} /> },
                  { key: "breachSeverity", header: "Severity", render: (t) => <StatusChip status={t.breachSeverity} /> },
                ]} />
            </Fold>
          )}
        </AsyncState>
        {refusal && <div className="mt-8"><RefusalNotice message={refusal} kind={refusalKind ?? undefined} /></div>}
      </Card>

      <CovenantTracking reference={reference} focusSchedule={focusSchedule} onFocusHandled={onScheduleFocused}
        afterSanction={afterSanction} />

      <CovenantIntel reference={reference} latestTests={latestTests} onConfirmed={covs.reload}
        noCovenants={Array.isArray(covs.data) && covs.data.length === 0}
        focusAssessment={focusAssessment} onAssessmentFocused={onAssessmentFocused} />
    </>
  );
}

// Reported statuses on a borrower certificate: NOT_COMPLIED is not in the shared vocabulary
// (foundation follow-up) — it is the borrower declaring a breach, so it takes the bad tone.
const REPORTED_TONE: Record<string, Tone> = { NOT_COMPLIED: "bad" };

// ── Covenant intelligence: extraction from CP free text + certificate assessment ──
function CovenantIntel({ reference, latestTests, onConfirmed, noCovenants, focusAssessment, onAssessmentFocused }: {
  reference: string; latestTests: any[]; onConfirmed: () => void;
  /** The deal has no covenant of record yet: extracting them is the next thing to do here. */
  noCovenants: boolean;
  focusAssessment: string | null; onAssessmentFocused: () => void;
}) {
  const ctx = useApp();
  const aiOn = useAiCapability(COV_CAP);
  const extractions = useAsync(() => decision.covExtractions(reference), [reference]);
  const assessments = useAsync(() => decision.certAssessments(reference), [reference]);
  const { run, busy, refusal, refusalKind } = useAction();
  const [clauseText, setClauseText] = useState("");
  const [certText, setCertText] = useState("");
  const [highlight, setHighlight] = useState<number | null>(null);
  const [missing, setMissing] = useState<string | null>(null);

  const scrollToAssessment = useCallback((id: number) => {
    setHighlight(id);
    // DataTable rows carry no id; the row is found by its key cell.
    // Two frames: the assessments' fold opens on the highlight (an effect) before the row is scrolled to.
    requestAnimationFrame(() => requestAnimationFrame(() => document.getElementById(`cert-assessment-${id}`)?.scrollIntoView({ block: "center", behavior: "smooth" })));
  }, []);

  // {focus assessment:<id>} — select the row once the deal's assessments are loaded.
  useEffect(() => {
    if (!focusAssessment || !assessments.data) return;
    const a = assessments.data.find((x: any) => String(x.id) === focusAssessment);
    if (a) { setMissing(null); scrollToAssessment(a.id); } else setMissing(focusAssessment);
    onAssessmentFocused();
  }, [focusAssessment, assessments.data, scrollToAssessment, onAssessmentFocused]);

  const extract = () => run(() => decision.covExtract(reference, clauseText, ctx.actor), {
    success: (r: any[]) => `${r?.length ?? 0} candidate(s) extracted — review below`,
    reload: extractions.reload,
  });
  const assess = () => run(() => decision.certAssess(reference, certText, ctx.actor), {
    success: (r: any[]) => `${r?.length ?? 0} certificate line(s) assessed — review below`,
    reload: assessments.reload,
  });

  const confirmExtraction = (e: any) => run((input) => {
    const body: any = { note: String(input?.note ?? "").trim() || undefined };
    if (e.threshold == null) body.threshold = Number(input?.threshold);
    return decision.covConfirmExtraction(e.id, body, ctx.actor);
  }, {
    confirm: {
      title: `Confirm ${e.metric} as a covenant of record`,
      body: `“${e.reportedLabel ?? e.sourceText ?? e.metric}” → ${e.metric} ${e.operator} ${e.threshold ?? "?"} · ${humanize(e.testFrequency)} · ${e.breachSeverity ?? "—"}`,
      confirmLabel: "Confirm covenant",
      fields: [
        ...(e.threshold == null ? [{
          name: "threshold", label: `Threshold (${e.metric} ${e.operator} …)`, kind: "number" as const, required: true,
          hint: "The text named no threshold — type the one the sanction states.",
        }] : []),
        { name: "note", label: "Note (optional)", kind: "textarea" as const },
      ],
    },
    success: "Covenant of record created",
    reload: () => { extractions.reload(); onConfirmed(); },
  });
  const rejectExtraction = (e: any) => run((input) => decision.covRejectExtraction(e.id, {
    note: String(input?.note ?? "").trim(),
  }, ctx.actor), {
    confirm: {
      title: `Reject the ${e.metric} candidate`, tone: "danger", confirmLabel: "Reject",
      body: `“${e.reportedLabel ?? e.metric}”`,
      fields: [{ name: "note", label: "Reason", kind: "textarea", required: true }],
    },
    success: "Candidate rejected",
    reload: extractions.reload,
  });

  const reviewAssessment = (a: any, confirm: boolean) => run((input) => (confirm ? decision.certConfirm : decision.certReject)(a.id, {
    note: String(input?.note ?? "").trim() || undefined,
  }, ctx.actor), {
    confirm: confirm
      ? {
        title: `Confirm the ${a.systemMetric ?? "certificate"} assessment`,
        body: "Confirming records your review of this certificate line. It does not change the covenant test of record.",
        confirmLabel: "Confirm", fields: [{ name: "note", label: "Note (optional)", kind: "textarea" }],
      }
      : {
        title: `Reject the ${a.systemMetric ?? "certificate"} assessment`, tone: "danger", confirmLabel: "Reject",
        body: `“${a.sourceLine ?? a.reportedLabel ?? ""}”`,
        fields: [{ name: "note", label: "Reason", kind: "textarea", required: true }],
      },
    success: confirm ? "Assessment confirmed" : "Assessment rejected",
    reload: assessments.reload,
    conflict: "This assessment was already decided — reload to see who decided it.",
  });

  const disagreeing = (assessments.data ?? []).filter((a: any) => a.agreement === false);
  // The flow's left half follows the most recent run's own marker (extractedBy / assessedBy), so
  // a configured model reads AI and the shipped parser reads DETERMINISTIC; before any run the
  // API has said nothing, and the flow says PROVENANCE NOT STATED.
  const latestRun = [...(extractions.data ?? []), ...(assessments.data ?? [])]
    .sort((x: any, y: any) => String(y.createdAt ?? "").localeCompare(String(x.createdAt ?? "")))[0];
  const flowDrafted = latestRun ? provenanceFromActor(latestRun.extractedBy ?? latestRun.assessedBy) : undefined;

  return (
    <Card title="Covenant intelligence"
      sub="Candidate covenants from CP free text, and a borrower certificate read against the deterministic recompute."
      right={<GovFlow modelDrafted={flowDrafted} ai="COVENANTS EXTRACTED / READ" aiLabel="MODEL EXTRACTS / READS"
        engineLabel="PARSER EXTRACTS / READS" human="HUMAN CONFIRMS" note="the deterministic recompute is the arbiter" />}>
      {!aiOn && (
        <Notice kind="warn">
          AI capability {COV_CAP} is switched off — see{" "}
          <NavLink to="governance" opts={{ focus: `capability:${COV_CAP}` }} showDisabled>AI Governance</NavLink>.
          Existing candidates and assessments can still be confirmed or rejected.
        </Notice>
      )}

      <Panel title="Extraction from CP text">
        {/* A setup act (the covenants of record come from it): open while the deal has no covenant of record yet, while a
            candidate awaits review or when the read failed; folded once its candidates are decided. */}
        <Fold label="Show the extraction and its candidates" count={extractions.data ? extractions.data.length : null}
          defaultOpen={noCovenants || (extractions.data ?? []).some((e: any) => e.status === "DRAFT") || !!extractions.error}>
          <div className="form-grid">
            <Field label="Covenant clauses (free text from the CP)" hint="Paste the covenant clauses as written in the credit proposal or sanction.">
              <textarea rows={4} value={clauseText} onChange={(e) => setClauseText(e.target.value)} />
            </Field>
          </div>
          <GateButton busy={busy} allowed={aiOn} reason={aiOn ? null : `AI capability ${COV_CAP} is off`}
            disabled={!clauseText.trim()} onClick={extract}>Extract covenants</GateButton>
          <div className="mt-12">
            <AsyncState q={extractions} what="extracted covenants" isEmpty={(d) => (d ?? []).length === 0}
              empty={{ title: "No candidates yet", sub: "Paste CP text above and extract." }}>
              {(rows) => (
                <DataTable<any> id="covenant-extractions" rows={rows} rowKey={(e) => String(e.id)} initialSort={{ key: "id", dir: "desc" }}
                  initialPageSize={10}
                  columns={[
                    {
                      key: "metric", header: "Metric", render: (e) => (
                        <div><b>{e.metric}</b>{e.reportedLabel && <div className="small muted">“{e.reportedLabel}”</div>}</div>
                      ),
                    },
                    { key: "test", header: "Test", value: (e) => `${e.operator} ${e.threshold ?? ""}`, render: (e) => <span className="mono nowrap">{e.operator} {e.threshold ?? "—"}</span> },
                    { key: "testFrequency", header: "Frequency", render: (e) => humanize(e.testFrequency) },
                    { key: "confidence", header: "Confidence", align: "right", render: (e) => fmt.pct(e.confidence ?? 0, 0) },
                    {
                      key: "extractedBy", header: "Produced by", value: (e) => String(e.extractedBy ?? ""),
                      render: (e) => <span className="row gap-6">
                        <ProvenanceBadge modelDrafted={provenanceFromActor(e.extractedBy)} aiLabel="AI · EXTRACTED" engineLabel="PARSER · DETERMINISTIC" />
                        <SafetyFlags safety={e.promptSafety} />
                      </span>,
                    },
                    // ABSTAINED (Theme C3): a stated abstention, never a candidate — it has no threshold and no
                    // Confirm button (the gate refuses it); its reason is the SafetyFlags chip beside it.
                    { key: "status", header: "Status", render: (e) => <StatusChip status={e.status} /> },
                    {
                      key: "review", header: "Review", sortable: false, filterable: false, csv: false, render: (e) => (
                        e.status === "DRAFT" ? (
                          <div className="btnrow">
                            <Button size="sm" busy={busy} onClick={() => confirmExtraction(e)}>Confirm…</Button>
                            <Button size="sm" kind="danger" busy={busy} onClick={() => rejectExtraction(e)}>Reject…</Button>
                          </div>
                        ) : <span className="small muted">{e.reviewedBy ?? "—"}{e.reviewNote && <> — {e.reviewNote}</>}</span>
                      ),
                    },
                  ]} />
              )}
            </AsyncState>
          </div>
        </Fold>
      </Panel>

      <div className="hr" />

      <Panel title="Compliance certificate assessment">
        <div className="form-grid">
          <Field label="Compliance certificate (borrower-submitted)" hint="Paste the certificate text; each line is matched to a covenant and recomputed.">
            <textarea rows={4} value={certText} onChange={(e) => setCertText(e.target.value)} />
          </Field>
        </div>
        <GateButton busy={busy} allowed={aiOn} reason={aiOn ? null : `AI capability ${COV_CAP} is off`}
          disabled={!certText.trim()} onClick={assess}>Assess certificate</GateButton>

        {disagreeing.length > 0 && (
          <div className="mt-12">
            <Notice kind="warn" lane="det" laneLabel="RECOMPUTE · DETERMINISTIC" title="Borrower status disagrees with the recompute">
              {disagreeing.map((a: any) => (
                <span key={a.id} className="nowrap">
                  <Button kind="ghost" size="sm" onClick={() => scrollToAssessment(a.id)}>{a.systemMetric ?? `#${a.id}`} ↓</Button>
                </span>
              ))}{" "}— analyst review required before the certificate is accepted.
            </Notice>
          </div>
        )}
        {missing && (
          <div className="mt-8">
            <Notice kind="warn" title={`Certificate assessment ${missing} is not on ${reference}`}>
              No read locates an assessment by its id alone, so this screen cannot switch to its deal — pick the deal
              the assessment belongs to in the Deal picker above.
            </Notice>
          </div>
        )}

        <div className="mt-12">
          <div>
            <AsyncState q={assessments} what="certificate assessments" isEmpty={(d) => (d ?? []).length === 0}
              empty={{ title: "No assessments yet", sub: "Paste a compliance certificate above and assess it." }}>
              {(rows) => (
                <Fold label="Show the certificate assessments" count={rows.length}
                  defaultOpen={rows.some((a) => a.status === "DRAFT")} forceOpen={highlight != null}>
                  <DataTable<any> id="covenant-cert-assessments" rows={rows} rowKey={(a) => String(a.id)} initialSort={{ key: "id", dir: "desc" }}
                    initialPageSize={10}
                    rowClassName={(a) => (a.id === highlight ? "is-selected" : undefined)}
                    columns={[
                      {
                        key: "systemMetric", header: "Metric", render: (a) => (
                          <div id={`cert-assessment-${a.id}`}>
                            <b>{a.systemMetric ?? "—"}</b>
                            {a.taxonomyMismatch && <div><StatusChip status="DIFFERS" label="TAXONOMY MISMATCH" /></div>}
                            {a.reportedLabel && <div className="small muted">“{a.reportedLabel}”</div>}
                          </div>
                        ),
                      },
                      {
                        key: "reportedStatus", header: "Reported", render: (a) => (
                          // tone override: NOT_COMPLIED is a borrower-declared breach (see REPORTED_TONE)
                          <StatusChip status={a.reportedStatus} tone={REPORTED_TONE[String(a.reportedStatus ?? "")]} />
                        ),
                      },
                      {
                        key: "recompute", header: "Recompute", sortable: false, value: (a) => a.recomputedObserved ?? "",
                        render: (a) => (a.recomputedObserved == null
                          ? <span className="muted">{a.recomputeAvailable === false ? "no spread" : "—"}</span>
                          : (
                            <div>
                              <span className="mono nowrap">{fmt.num(a.recomputedObserved, 2)} {a.operator} {a.threshold}</span>
                              {a.recomputedPassed != null && <div><StatusChip status={a.recomputedPassed ? "PASS" : "BREACH"} /></div>}
                            </div>
                          )),
                      },
                      {
                        key: "agreement", header: "Verdict", value: (a) => (a.agreement == null ? "" : a.agreement ? "AGREES" : "DISAGREES"),
                        render: (a) => (a.agreement == null ? <span className="muted">—</span> : <StatusChip status={a.agreement ? "AGREES" : "DISAGREES"} />),
                      },
                      {
                        key: "assessedBy", header: "Produced by", value: (a) => String(a.assessedBy ?? ""),
                        render: (a) => <ProvenanceBadge modelDrafted={provenanceFromActor(a.assessedBy)} aiLabel="AI · READ" engineLabel="PARSER · DETERMINISTIC" />,
                      },
                      { key: "status", header: "Status", render: (a) => <StatusChip status={a.status} /> },
                      {
                        key: "review", header: "Review", sortable: false, filterable: false, csv: false, render: (a) => (
                          a.status === "DRAFT" ? (
                            <div className="btnrow">
                              <Button size="sm" busy={busy} onClick={() => reviewAssessment(a, true)}>Confirm…</Button>
                              <Button size="sm" kind="danger" busy={busy} onClick={() => reviewAssessment(a, false)}>Reject…</Button>
                            </div>
                          ) : <span className="small muted">{a.reviewedBy ?? "—"}{a.reviewNote && <> — {a.reviewNote}</>}</span>
                        ),
                      },
                    ]} />
                </Fold>
              )}
            </AsyncState>
          </div>
          <div className="mt-12">
            <Panel title="Covenant tests of record" right={<Unchanged label="OF RECORD · UNCHANGED" />}>
              <div className="small muted">
                A certificate assessment, confirmed or rejected, never moves these. They change only when the covenant tests run.
              </div>
              <div className="mt-8">
                <DataTable<any> id="covenant-tests-of-record" minimal rows={latestTests} rowKey={(t) => String(t.id)}
                  empty="No covenant test of record yet."
                  columns={[
                    { key: "metric", header: "Metric" },
                    { key: "test", header: "Test", value: (t) => `${t.operator} ${t.threshold}`, render: (t) => <span className="mono nowrap">{t.operator} {t.threshold}</span> },
                    { key: "observed", header: "Observed", align: "right", render: (t) => fmt.num(t.observed, 2) },
                    { key: "passed", header: "Result", value: (t) => (t.passed ? "PASS" : "BREACH"), render: (t) => <StatusChip status={t.passed ? "PASS" : "BREACH"} /> },
                    { key: "testedAt", header: "Tested", nowrap: true, render: (t) => fmt.date(t.testedAt) },
                  ]} />
              </div>
            </Panel>
          </div>
        </div>
      </Panel>
      {refusal && <div className="mt-8"><RefusalNotice message={refusal} kind={refusalKind ?? undefined} /></div>}
    </Card>
  );
}
