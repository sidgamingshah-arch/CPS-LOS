/**
 * RatingQuestionnaire — the GUIDED DYNAMIC QUESTIONNAIRE for a deal's scoring model.
 *
 * Nothing on this screen is hard-coded: the steps are the resolved MODEL_DEFINITION's sections and
 * every question, type, option list, weight and visibility rule comes from that master. A question
 * the model's rules hide is not rendered AND is refused by the server.
 *
 * Governance, in the layout itself:
 *   · the answering flow is HUMAN work with no model dependency;
 *   · the Existing-To-Bank auto-fill is DETERMINISTIC (QuestionnaireAutofillService calls no model:
 *     audit.engine "questionnaire-autofill") — EVIDENCE SUGGESTS → HUMAN CONFIRMS, each suggestion
 *     showing its confidence and the provenance record it came from;
 *   · the composite is a deterministic roll-up of the answers and sits beside the grade of record,
 *     tagged PRESERVED.
 */
import { useEffect, useMemo, useState } from "react";
import { questionnaire, models, fmt } from "../api";
import { useApp } from "../app-context";
import {
  Button, Card, DataTable, DeterministicBadge, ErrorState, Field, GateButton, GovFlow, GradeBadge, HumanBadge,
  KeyValue, LoadingState, NavLink, Notice, PageHeader, Progress, RefusalNotice, RequireDeal, Select, Stat,
  StatGrid, StatusChip, TableScroll, Tabs, Unchanged, useAction, useAiCapability, useAsync, useDeal, type Col,
} from "../ui";
import { bandTone } from "./rating-bands";

/**
 * The capability that gates ONLY the auto-fill — never the questionnaire itself. The server ties
 * the evidence auto-fill to the model-scoring capability even though it calls no model.
 */
const AUTOFILL_CAPABILITY = "model-scoring";


interface Suggestion {
  id: number;
  questionKey: string;
  sectionKey: string;
  itemIndex: number | null;
  itemFieldKey: string | null;
  suggestedValue: string;
  confidence: number;
  provenanceKind: string;
  provenanceRef: string | null;
  provenanceDetail: string | null;
  status: string;
  advisory: boolean;
  decidedBy: string | null;
  decisionNote: string | null;
}

interface QQuestion {
  key: string;
  type: string;
  label: string;
  weight: number;
  required: boolean;
  mandatory: boolean;
  askable: boolean;
  visibleWhen: string | null;
  source: string;
  prompt: string | null;
  answer: string | null;
  answerSource: string | null;
  rationale: string | null;
  score: number | null;
  options: Array<{ label: string; score: number }>;
  optionsFromMaster: string | null;
  scoreBands: Array<Record<string, number>>;
  min: number | null;
  max: number | null;
  itemFields: Array<{ key: string; type: string; label: string }>;
  items: Array<Record<string, any>>;
  suggestions: Suggestion[];
}

interface QStep {
  key: string;
  label: string;
  kind: string;
  index: number;
  weight: number;
  askable: number;
  answered: number;
  outstandingMandatory: number;
  complete: boolean;
  sectionScore: number | null;
  sectionBand: string;
  questions: QQuestion[];
}

interface QView {
  applicationReference: string;
  modelKey: string;
  modelVersion: number;
  displayName: string;
  status: string;
  steps: QStep[];
  stepCount: number;
  totalAskable: number;
  totalAnswered: number;
  progressPct: number;
  resumeStepKey: string | null;
  valid: boolean;
  errors: string[];
  compositeScore: number;
  compositeBand: string;
  advisory: boolean;
  authoritativeGrade: string | null;
  authoritativePd: number | null;
  pendingSuggestions: number;
  confirmedBy: string | null;
}

export default function RatingQuestionnaire() {
  const { ref } = useDeal();
  return (
    <div className="grid">
      <PageHeader context="deal" lanes={["human", "det"]}
        actions={ref ? <NavLink to="risklab" opts={{ focus: "tab:model" }} kind="button">Same model in Risk Lab →</NavLink> : undefined} />
      <RequireDeal title="Pick a deal to begin"
        sub="The questionnaire resolves the scoring model for the deal's jurisdiction, sector and segment.">
        {(r) => <QuestionnaireBody key={r} reference={r} />}
      </RequireDeal>
    </div>
  );
}

function QuestionnaireBody({ reference: ref }: { reference: string }) {
  const { actor } = useApp();
  const { deal } = useDeal();
  const [step, setStep] = useState<string>("");
  const [draft, setDraft] = useState<Record<string, string>>({});
  const [rows, setRows] = useState<Record<string, Array<Record<string, string>>>>({});
  const [stepError, setStepError] = useState<string | null>(null);
  const save = useAction();
  const gate = useAction();
  const fill = useAction();

  // The auto-fill capability's off-switch. When it is off the panel says so — the answering flow
  // below is untouched (switching a capability off must never remove human capability).
  const autofillEnabled = useAiCapability(AUTOFILL_CAPABILITY);

  const view = useAsync<QView | null>(() => questionnaire.view(ref) as Promise<QView>, [ref]);
  const data = view.data;

  // Land on the server-computed resume point on first load of a deal, then respect the step picked.
  useEffect(() => {
    if (!data) return;
    const keys = data.steps.map((s) => s.key);
    if (!step || !keys.includes(step)) setStep(data.resumeStepKey ?? keys[0] ?? "");
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [data?.applicationReference, data?.resumeStepKey, data?.steps.length]);

  const active: QStep | null = useMemo(
    () => data?.steps.find((s) => s.key === step) ?? data?.steps[0] ?? null,
    [data, step],
  );

  // Seed the local draft from the server's answers whenever the active step changes.
  useEffect(() => {
    if (!active) return;
    const seedScalars: Record<string, string> = {};
    const seedRows: Record<string, Array<Record<string, string>>> = {};
    for (const q of active.questions) {
      if (q.type === "ITERATIVE") {
        seedRows[q.key] = (q.items ?? []).map((item) => {
          const row: Record<string, string> = {};
          for (const f of q.itemFields ?? []) row[f.key] = item[f.key] == null ? "" : String(item[f.key]);
          return row;
        });
      } else {
        seedScalars[q.key] = q.answer ?? "";
      }
    }
    setDraft(seedScalars);
    setRows(seedRows);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [active?.key, data?.modelVersion, data?.totalAnswered]);

  const pending: Suggestion[] = useMemo(
    () => (data?.steps ?? []).flatMap((s) => s.questions.flatMap((q) => q.suggestions ?? [])),
    [data],
  );

  const saveStep = (goNext: boolean) => {
    if (!active) return;
    const answers: Array<{ questionKey: string; itemIndex?: number; itemFieldKey?: string; value: string }> = [];
    for (const q of active.questions) {
      if (!q.askable) continue;              // a rule-hidden question is never submitted
      if (q.type === "ITERATIVE") {
        const current = rows[q.key] ?? [];
        current.forEach((row, i) => {
          for (const f of q.itemFields ?? []) {
            answers.push({ questionKey: q.key, itemIndex: i, itemFieldKey: f.key, value: row[f.key] ?? "" });
          }
        });
        // Rows the user removed are cleared explicitly (a blank value deletes the cell).
        const removed = (q.items ?? []).length - current.length;
        for (let i = 0; i < removed; i++) {
          for (const f of q.itemFields ?? []) {
            answers.push({ questionKey: q.key, itemIndex: current.length + i, itemFieldKey: f.key, value: "" });
          }
        }
      } else {
        answers.push({ questionKey: q.key, value: draft[q.key] ?? "" });
      }
    }
    if (!answers.length) { setStepError("Nothing to save on this step"); return; }
    setStepError(null);
    save.run(() => questionnaire.answerStep(ref, active.key, answers, actor) as Promise<QView>, {
      success: (next) => `Step “${active.label}” saved — ${next.totalAnswered}/${next.totalAskable} answered`,
      reload: view.reload,
      onDone: (next) => {
        if (!goNext) return;
        const i = next.steps.findIndex((s) => s.key === active.key);
        const following = next.steps[i + 1];
        if (following) setStep(following.key);
      },
    });
  };

  const runAutofill = () => fill.run(() => questionnaire.autofill(ref, actor), {
    success: (res: any) => (res?.existingToBank
      ? `Auto-fill proposed ${res.suggested} answer(s) from evidence — grade ${res.authoritativeGrade ?? "n/a"} unchanged`
      : "This counterparty is New-To-Bank — nothing on file to auto-fill"),
    reload: view.reload,
  });

  const confirmOne = (s: Suggestion) => fill.run(() => questionnaire.confirmSuggestion(ref, s.id, actor), {
    success: "Suggestion adopted — written as your answer", reload: view.reload,
  });

  const rejectOne = (s: Suggestion) => fill.run((input) => questionnaire.rejectSuggestion(ref, s.id, String(input?.reason ?? ""), actor), {
    confirm: {
      title: `Discard the suggestion on ${s.questionKey}`,
      body: <>Discarding writes no answer. Suggested value: <b>{s.suggestedValue}</b>.</>,
      confirmLabel: "Discard suggestion",
      tone: "danger",
      fields: [{ name: "reason", label: "Reason", kind: "textarea", required: true }],
    },
    success: "Suggestion discarded — no answer written", reload: view.reload,
  });

  const confirmAll = () => fill.run(() => questionnaire.confirmAllSuggestions(ref, undefined, actor), {
    confirm: {
      title: `Adopt all ${pending.length} suggestion(s)`,
      body: "Each adopted suggestion is written as your answer and scored. The grade of record does not move.",
      confirmLabel: `Adopt ${pending.length}`,
    },
    success: "All outstanding suggestions adopted as your answers", reload: view.reload,
  });

  const confirmModel = () => gate.run(() => models.confirm(ref, actor), {
    confirm: {
      title: "Confirm model answers",
      body: "Confirming locks the composite (a deterministic roll-up of the answers). The grade of record does not move.",
      confirmLabel: "Confirm model answers",
    },
    success: "Model answers confirmed — composite locked; the rating of record is unchanged",
    reload: view.reload,
  });

  const dealTitle = [deal?.counterpartyName, ref].filter(Boolean).join(" · ");
  const hidden = (active?.questions ?? []).filter((q) => !q.askable);

  if (view.loading && !data) return <Card><LoadingState label="Resolving the model" /></Card>;
  if (view.error) {
    return (
      <Card title="Questionnaire unavailable" sub={dealTitle}>
        <ErrorState what="the questionnaire" error={view.error} status={view.errorStatus} onRetry={view.reload} />
        {view.errorStatus === 404 && (
          <div className="mt-8"><NavLink to="risklab" opts={{ focus: "tab:model" }}>Resolve the scoring model in Risk Lab →</NavLink></div>
        )}
      </Card>
    );
  }
  if (!data) return null;

  const resumeLabel = data.steps.find((s) => s.key === data.resumeStepKey)?.label ?? "—";
  const suggestionCols: Col<Suggestion>[] = [
    {
      key: "questionKey", header: "Question",
      render: (s) => <span><span className="mono">{s.questionKey}</span>{s.itemFieldKey && <span className="muted"> · {s.itemFieldKey}[{s.itemIndex}]</span>}</span>,
    },
    { key: "suggestedValue", header: "Suggested", render: (s) => <b>{s.suggestedValue}</b> },
    { key: "confidence", header: "Confidence", align: "right", render: (s) => `${fmt.num(s.confidence * 100, 0)}%` },
    {
      key: "provenanceKind", header: "Evidence",
      render: (s) => (
        <div>
          <div className="row gap-6"><span className="badge neutral">{s.provenanceKind}</span><span className="mono small">{s.provenanceRef}</span></div>
          {s.provenanceDetail && <small className="muted">{s.provenanceDetail}</small>}
        </div>
      ),
    },
    {
      key: "decision", header: "Decision", sortable: false, filterable: false, csv: false,
      render: (s) => (
        <span className="row gap-6">
          <Button size="sm" busy={fill.busy} onClick={() => confirmOne(s)}>Adopt</Button>
          <Button kind="ghost" size="sm" busy={fill.busy} onClick={() => rejectOne(s)}>Discard</Button>
        </span>
      ),
    },
  ];

  return (
    <>
      {/* Progress + the composite beside the grade of record */}
      <Card
        title={`${data.displayName ?? data.modelKey} · v${data.modelVersion}`}
        sub={`${dealTitle} · model ${data.modelKey} · every step, question, option and rule comes from the resolved MODEL_DEFINITION master`}
        right={<span className="row gap-6">
          <StatusChip status={data.status} />
          <DeterministicBadge label="COMPOSITE · DETERMINISTIC" />
        </span>}
      >
        <StatGrid>
          <Stat label="Answered" value={`${data.totalAnswered}/${data.totalAskable}`} delta={`${fmt.num(data.progressPct, 1)}% of askable questions`} />
          <Stat label="Composite" value={fmt.num(data.compositeScore, 1)} delta="deterministic · never the grade of record" />
          {/* tone from bandTone(): a composite band, not a workflow status */}
          <Stat label="Band" value={data.compositeBand ? <StatusChip status={data.compositeBand} tone={bandTone(data.compositeBand)} /> : "—"} />
          <Stat label="Grade of record"
            value={<span className="row gap-6"><GradeBadge grade={data.authoritativeGrade ?? undefined} /><Unchanged label="PRESERVED" /></span>}
            delta={data.authoritativePd == null ? undefined : `PD ${fmt.pct(data.authoritativePd, 2)}`} />
        </StatGrid>
        <div className="mt-12">
          <Progress value={data.progressPct} max={100} tone="ok" label={`${fmt.num(data.progressPct, 1)}% answered`} />
        </div>
        <div className="mt-8">
          <KeyValue items={[
            ["Resume at", resumeLabel],
            ["Confirmed by", data.confirmedBy ?? "—"],
          ]} />
        </div>
        {!data.valid && data.errors.length > 0 && (
          <Notice kind="warn" title={`${data.errors.length} constraint(s) outstanding`}>
            Enforced server-side — confirmation is refused until these are met.
            <ul className="mb-0">
              {data.errors.map((e) => <li key={e}>{e}</li>)}
            </ul>
          </Notice>
        )}
        <div className="row mt-12">
          <HumanBadge label="HUMAN CONFIRMS" />
          <GateButton busy={gate.busy}
            allowed={data.valid && data.status !== "CONFIRMED"}
            reason={data.status === "CONFIRMED" ? "The model answers are already confirmed"
              : !data.valid ? "Unmet constraints — see above" : null}
            onClick={confirmModel}>
            Confirm model answers
          </GateButton>
          <span className="small muted">Confirming locks the composite; the grade of record is untouched.</span>
        </div>
        {gate.refusal && <RefusalNotice message={gate.refusal} />}
      </Card>

      {/* Evidence-ladder auto-fill. NOT a model surface: QuestionnaireAutofillService calls no model
          (audit.engine, "engine": "questionnaire-autofill"); it proposes only answers it can
          evidence from data the platform already holds, and a human adopts or discards each. */}
      {autofillEnabled ? (
        <Card
          title="Auto-fill from what we already know (Existing-To-Bank)"
          sub="Proposes answers it can evidence from prior confirmed questionnaires, prior ratings, booked exposure and the confirmed spread."
          right={<GovFlow lane="det" ai="EVIDENCE SUGGESTS" human="HUMAN CONFIRMS"
                          note="advisory until adopted · never scored until a human adopts it" />}
        >
          <div className="row">
            <Button busy={fill.busy} onClick={runAutofill}>Run auto-fill</Button>
            <StatusChip status={data.pendingSuggestions > 0 ? "PENDING" : "NONE"} label={`${data.pendingSuggestions} AWAITING A HUMAN`} />
            {pending.length > 0 && (
              <Button kind="subtle" busy={fill.busy} onClick={confirmAll}>Adopt all {pending.length}</Button>
            )}
          </div>
          {fill.refusal && <RefusalNotice message={fill.refusal} />}
          {pending.length === 0 && (
            <div className="small muted mt-8">
              No outstanding suggestions. Run auto-fill to see what the platform can evidence for this
              counterparty — anything it proposes stays advisory until you adopt it.
            </div>
          )}
          {pending.length > 0 && (
            <div className="mt-12">
              <DataTable minimal id="questionnaire-suggestions" columns={suggestionCols} rows={pending} rowKey={(s) => String(s.id)} />
            </div>
          )}
        </Card>
      ) : (
        <Card title="Auto-fill is switched off" sub="AI Governance · this jurisdiction">
          <div className="row">
            <span className="badge neutral nowrap">AUTO-FILL · OFF</span>
            <span className="small muted">
              The <span className="mono">{AUTOFILL_CAPABILITY}</span> capability is switched off, so the platform will
              not propose answers. Every step below is still answered, scored and confirmed exactly as normal.{" "}
              <NavLink to="governance" opts={{ focus: `capability:${AUTOFILL_CAPABILITY}` }}>See AI Governance</NavLink>
            </span>
          </div>
        </Card>
      )}

      {/* The stepper */}
      <Tabs
        tabs={data.steps.map((s) => ({
          key: s.key,
          label: `${s.index + 1} · ${s.label ?? s.key}${s.complete ? " ✓" : s.outstandingMandatory > 0 ? ` (${s.outstandingMandatory})` : ""}`,
        }))}
        active={active?.key ?? ""}
        onChange={setStep}
      />

      {active && (
        <Card
          title={active.label ?? active.key}
          sub={`${active.kind} · weight ${fmt.num(active.weight, 2)} · ${active.answered}/${active.askable} answered`}
          right={<span className="row gap-6">
            {active.sectionScore != null && (
              <>
                <DeterministicBadge label={`SECTION SCORE ${fmt.num(active.sectionScore, 1)}`} />
                {/* tone from bandTone(): a section band, not a workflow status */}
                {active.sectionBand && <StatusChip status={active.sectionBand} tone={bandTone(active.sectionBand)} />}
              </>
            )}
            {active.outstandingMandatory > 0
              ? <StatusChip status="PENDING" label={`${active.outstandingMandatory} MANDATORY OUTSTANDING`} />
              : <StatusChip status="OK" label="NO BLOCKERS" />}
          </span>}
        >
          <div className="form-grid">
            {active.questions.filter((q) => q.askable).map((q) => (
              <div key={q.key}>
                {q.type === "ITERATIVE" ? (
                  <Field
                    label={`${q.label ?? q.key}${q.min ? ` (min ${q.min})` : ""}`}
                    required={q.mandatory}
                    hint={`repeating group${q.max ? ` · max ${q.max}` : ""} · from the model master`}
                  >
                    <div>
                      <TableScroll>
                        {/* ui-contract: allow raw-table — repeating-group editor: one row of inputs per item */}
                        <table>
                          <thead>
                            <tr>
                              <th>#</th>
                              {(q.itemFields ?? []).map((f) => <th key={f.key}>{f.label ?? f.key}</th>)}
                              <th />
                            </tr>
                          </thead>
                          <tbody>
                            {(rows[q.key] ?? []).map((row, i) => (
                              <tr key={`${q.key}-${i}`}>
                                <td className="mono">{i}</td>
                                {(q.itemFields ?? []).map((f) => (
                                  <td key={f.key}>
                                    <input
                                      aria-label={`${q.key} row ${i} ${f.key}`}
                                      value={row[f.key] ?? ""}
                                      onChange={(e) => setRows((r) => {
                                        const copy = (r[q.key] ?? []).map((x) => ({ ...x }));
                                        copy[i] = { ...copy[i], [f.key]: e.target.value };
                                        return { ...r, [q.key]: copy };
                                      })}
                                    />
                                  </td>
                                ))}
                                <td>
                                  <Button kind="subtle" size="sm" onClick={() => setRows((r) => ({
                                    ...r, [q.key]: (r[q.key] ?? []).filter((_, j) => j !== i),
                                  }))}>Remove</Button>
                                </td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </TableScroll>
                      <Button
                        kind="subtle"
                        disabled={q.max != null && (rows[q.key] ?? []).length >= q.max}
                        onClick={() => setRows((r) => ({
                          ...r,
                          [q.key]: [...(r[q.key] ?? []), Object.fromEntries(
                            (q.itemFields ?? []).map((f) => [f.key, ""]),
                          ) as Record<string, string>],
                        }))}
                      >
                        Add row
                      </Button>
                    </div>
                  </Field>
                ) : q.type === "DROPDOWN" ? (
                  <Field
                    label={q.label ?? q.key}
                    required={q.mandatory}
                    hint={[
                      `weight ${fmt.num(q.weight, 2)}`,
                      q.optionsFromMaster ? `options from ${q.optionsFromMaster} master` : null,
                      q.source !== "STANDALONE" ? `sourced from ${q.source}` : null,
                      q.answerSource ? `last set by ${q.answerSource}` : null,
                    ].filter(Boolean).join(" · ")}
                  >
                    <Select
                      value={draft[q.key] ?? ""}
                      onChange={(v) => setDraft((d) => ({ ...d, [q.key]: v }))}
                      autoSingle={false}
                      placeholder="— not answered —"
                      options={(q.options ?? []).map((o) => ({ code: o.label, label: `${o.label} (${o.score})` }))}
                    />
                  </Field>
                ) : (
                  <Field
                    label={q.label ?? q.key}
                    required={q.mandatory}
                    hint={[
                      `weight ${fmt.num(q.weight, 2)}`,
                      q.source !== "STANDALONE" ? `sourced from ${q.source}` : null,
                      q.answerSource ? `last set by ${q.answerSource}` : null,
                      q.prompt ?? null,
                    ].filter(Boolean).join(" · ")}
                  >
                    <input
                      type={q.type === "NUMBER" ? "number" : "text"}
                      value={draft[q.key] ?? ""}
                      onChange={(e) => setDraft((d) => ({ ...d, [q.key]: e.target.value }))}
                    />
                  </Field>
                )}
                <div className="row gap-6 mt-4">
                  {q.score != null && <DeterministicBadge label={`SCORES ${fmt.num(q.score, 0)}/100`} />}
                  {(q.suggestions ?? []).length > 0 && (
                    <StatusChip status="PENDING" label={`${q.suggestions.length} EVIDENCE SUGGESTION${q.suggestions.length === 1 ? "" : "S"} AWAITING YOU`} />
                  )}
                  {q.rationale && <small className="muted">{q.rationale}</small>}
                </div>
              </div>
            ))}
          </div>

          {hidden.length > 0 && (
            <div className="mt-12">
              <Notice kind="info" title={`${hidden.length} question(s) hidden by the model's own rules`}>
                Not asked, not scored, not enforced — and refused by the server if submitted.
                <ul className="mb-0">
                  {hidden.map((q) => (
                    <li key={q.key}>
                      <span className="mono">{q.key}</span> — shown only when <span className="mono">{q.visibleWhen}</span>
                    </li>
                  ))}
                </ul>
              </Notice>
            </div>
          )}

          {stepError && <Notice kind="warn">{stepError}</Notice>}
          <div className="row mt-12">
            <Button busy={save.busy} onClick={() => saveStep(false)}>Save step</Button>
            <Button kind="subtle" busy={save.busy} onClick={() => saveStep(true)}>Save &amp; next</Button>
            <span className="small muted">Saved immediately — leave and come back and the flow resumes here.</span>
          </div>
          {save.refusal && <RefusalNotice message={save.refusal} />}
        </Card>
      )}
    </>
  );
}
