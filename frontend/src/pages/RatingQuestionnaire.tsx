/**
 * RatingQuestionnaire — the GUIDED DYNAMIC QUESTIONNAIRE for a deal's scoring model.
 *
 * Nothing on this screen is hard-coded: the steps are the resolved MODEL_DEFINITION's
 * sections and every question, type, option list, weight and visibility rule comes from
 * that master. A question the model's rules hide is not rendered AND is refused by the
 * server, so the flow can never capture an answer the definition says should not exist.
 *
 * Governance, in the layout itself:
 *   · the answering flow (left/main) is pure HUMAN work and carries no AI dependency —
 *     with AI switched off the entire questionnaire still works, by design;
 *   · the ETB auto-fill panel is the only AI surface: AI SUGGESTS → HUMAN CONFIRMS, every
 *     suggestion showing its confidence and the provenance record it came from;
 *   · the advisory composite sits beside the authoritative grade, tagged PRESERVED.
 */
import { useEffect, useMemo, useState } from "react";
import { origination, questionnaire, models, fmt } from "../api";
import { useApp } from "../app-context";
import {
  AiBadge, Badge, Button, Card, DeterministicBadge, EmptyState, Field, GovFlow, GradeBadge,
  HumanBadge, InfoDot, Select, Stat, Tabs, Unchanged, useAsync,
} from "../ui";

/** The capability that gates ONLY the auto-fill — never the questionnaire itself. */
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

/** Slim, dependency-free progress bar (reuses the governance CSS variables). */
function Progress({ pct, tone = "var(--human, #16a34a)" }: { pct: number; tone?: string }) {
  const clamped = Math.max(0, Math.min(100, pct || 0));
  return (
    <div
      role="progressbar"
      aria-valuenow={Math.round(clamped)}
      aria-valuemin={0}
      aria-valuemax={100}
      style={{
        background: "var(--border, #e5e7eb)", borderRadius: 999, height: 8,
        overflow: "hidden", minWidth: 120,
      }}
    >
      <div style={{ width: `${clamped}%`, height: "100%", background: tone, transition: "width .25s" }} />
    </div>
  );
}

function confidenceTone(c: number): string {
  if (c >= 0.85) return "ok";
  if (c >= 0.6) return "info";
  return "warn";
}

export default function RatingQuestionnaire() {
  const { actor, notify, ref: ctxRef, aiEnabled } = useApp();
  const apps = useAsync(() => origination.list(), []);
  const [ref, setRef] = useState<string>(ctxRef ?? "");
  const [step, setStep] = useState<string>("");
  const [busy, setBusy] = useState(false);
  const [autofillBusy, setAutofillBusy] = useState(false);
  const [draft, setDraft] = useState<Record<string, string>>({});
  const [rows, setRows] = useState<Record<string, Array<Record<string, string>>>>({});
  const [rejecting, setRejecting] = useState<Record<number, string>>({});

  // The auto-fill capability's off-switch. When it is off the panel disappears — the
  // answering flow below is untouched (turning AI off must never remove human capability).
  const autofillEnabled = aiEnabled[AUTOFILL_CAPABILITY] !== false;

  const view = useAsync<QView | null>(
    () => (ref ? (questionnaire.view(ref) as Promise<QView>) : Promise.resolve(null)),
    [ref],
  );
  const data = view.data;

  // Land on the server-computed resume point on first load of a deal, then respect the
  // step the user picked.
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

  const saveStep = async (goNext: boolean) => {
    if (!ref || !active) return;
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
            answers.push({
              questionKey: q.key, itemIndex: current.length + i, itemFieldKey: f.key, value: "",
            });
          }
        }
      } else {
        answers.push({ questionKey: q.key, value: draft[q.key] ?? "" });
      }
    }
    if (!answers.length) {
      notify("Nothing to save on this step", true);
      return;
    }
    setBusy(true);
    try {
      const next = (await questionnaire.answerStep(ref, active.key, answers, actor)) as QView;
      notify(`Step “${active.label}” saved — ${next.totalAnswered}/${next.totalAskable} answered`);
      view.reload();
      if (goNext) {
        const i = next.steps.findIndex((s) => s.key === active.key);
        const following = next.steps[i + 1];
        if (following) setStep(following.key);
      }
    } catch (e: any) {
      notify(e.message, true);
    } finally {
      setBusy(false);
    }
  };

  const runAutofill = async () => {
    if (!ref) return;
    setAutofillBusy(true);
    try {
      const res = await questionnaire.autofill(ref, actor);
      notify(res.existingToBank
        ? `Auto-fill proposed ${res.suggested} advisory answer(s) — grade ${res.authoritativeGrade ?? "n/a"} unchanged`
        : "This borrower is New-To-Bank — nothing on file to auto-fill");
      view.reload();
    } catch (e: any) {
      notify(e.message, true);
    } finally {
      setAutofillBusy(false);
    }
  };

  const confirmOne = async (id: number) => {
    if (!ref) return;
    setBusy(true);
    try {
      await questionnaire.confirmSuggestion(ref, id, actor);
      notify("Suggestion confirmed — written as your answer");
      view.reload();
    } catch (e: any) {
      notify(e.message, true);
    } finally {
      setBusy(false);
    }
  };

  const rejectOne = async (id: number) => {
    if (!ref) return;
    const reason = (rejecting[id] ?? "").trim();
    if (!reason) {
      notify("A reason is required to reject a suggestion", true);
      return;
    }
    setBusy(true);
    try {
      await questionnaire.rejectSuggestion(ref, id, reason, actor);
      notify("Suggestion rejected — no answer written");
      setRejecting((r) => ({ ...r, [id]: "" }));
      view.reload();
    } catch (e: any) {
      notify(e.message, true);
    } finally {
      setBusy(false);
    }
  };

  const confirmAll = async () => {
    if (!ref) return;
    setBusy(true);
    try {
      await questionnaire.confirmAllSuggestions(ref, undefined, actor);
      notify("All outstanding suggestions confirmed as your answers");
      view.reload();
    } catch (e: any) {
      notify(e.message, true);
    } finally {
      setBusy(false);
    }
  };

  const confirmModel = async () => {
    if (!ref) return;
    setBusy(true);
    try {
      await models.confirm(ref, actor);
      notify("Questionnaire confirmed — advisory composite locked; the rating of record is unchanged");
      view.reload();
    } catch (e: any) {
      notify(e.message, true);
    } finally {
      setBusy(false);
    }
  };

  const selected = (apps.data ?? []).find((a: any) => a.reference === ref) ?? null;
  const dealTitle = ref ? [selected?.counterpartyName, ref].filter(Boolean).join(" · ") : "";
  const hidden = (active?.questions ?? []).filter((q) => !q.askable);

  return (
    <div className="grid">
      <div className="gov-banner">
        <h3>
          The model asks. A human answers. The rating of record never moves. <InfoDot text={<>
            Every step, question, option list and rule on this screen comes from the deal's
            resolved <b>MODEL_DEFINITION</b> master — nothing is hard-coded. AI may propose answers for a
            borrower we already know; a named human confirms each one before it can count.
          </>} />
        </h3>
        <div className="gb-chips">
          <span className="gb-chip"><b>Master-driven</b> · questions from config</span>
          <span className="gb-chip"><b>Human</b> · answers &amp; confirmation</span>
          <span className="gb-chip"><b>Advisory</b> · AI auto-fill with provenance</span>
          <span className="gb-chip">Composite is <b>deterministic</b> from the answers</span>
        </div>
      </div>

      <Card title="Deal selector">
        <div className="grid cols-2" style={{ alignItems: "end" }}>
          <Field label="Application">
            <Select
              value={ref}
              onChange={setRef}
              placeholder="— select a deal —"
              options={(apps.data ?? []).map((a: any) => ({
                code: a.reference, label: `${a.reference} · ${a.counterpartyName} · ${a.status}`,
              }))}
            />
          </Field>
          <Button kind="subtle" onClick={() => view.reload()} disabled={!ref}>Refresh</Button>
        </div>
      </Card>

      {!ref && (
        <Card>
          <EmptyState
            title="Select a deal to begin"
            sub="The questionnaire resolves the right scoring model for the deal's jurisdiction, sector and segment."
          />
        </Card>
      )}

      {ref && view.loading && <Card><div className="loading">Resolving the model…</div></Card>}

      {ref && !view.loading && view.error && (
        <Card title="Questionnaire unavailable" sub={dealTitle}>
          <div className="muted">{view.error}</div>
        </Card>
      )}

      {ref && data && (
        <>
          {/* Progress + the advisory-vs-authoritative pairing */}
          <Card
            title={`${data.displayName ?? data.modelKey} · v${data.modelVersion}`}
            sub={`${dealTitle} · model ${data.modelKey}`}
            right={<div className="inline" style={{ gap: 8, flexWrap: "wrap" }}>
              <Badge kind={data.status === "CONFIRMED" ? "ok" : "warn"}>{data.status}</Badge>
              <DeterministicBadge label="COMPOSITE · DETERMINISTIC" />
            </div>}
          >
            <div className="grid cols-4">
              <Stat
                label="Progress"
                value={<div className="inline" style={{ gap: 8, alignItems: "center" }}>
                  <Progress pct={data.progressPct} />
                  <span>{data.totalAnswered}/{data.totalAskable}</span>
                </div>}
                delta={`${fmt.num(data.progressPct, 1)}% of askable questions`}
              />
              <Stat
                label="Advisory composite"
                value={`${fmt.num(data.compositeScore, 1)} · ${data.compositeBand}`}
                delta="never the grade of record"
              />
              <Stat
                label="Authoritative grade"
                value={<div className="inline" style={{ gap: 8, alignItems: "center" }}>
                  <GradeBadge grade={data.authoritativeGrade ?? undefined} />
                  <Unchanged label="PRESERVED" />
                </div>}
                delta={data.authoritativePd == null ? undefined : `PD ${fmt.pct(data.authoritativePd, 2)}`}
              />
              <Stat
                label="Resume at"
                value={data.steps.find((s) => s.key === data.resumeStepKey)?.label ?? "—"}
                delta="answers persist as you go"
              />
            </div>
            {data.confirmedBy && (
              <div className="inline" style={{ gap: 8, marginTop: 10, alignItems: "center" }}>
                <HumanBadge label={`CONFIRMED BY ${data.confirmedBy}`} />
              </div>
            )}
            {!data.valid && data.errors.length > 0 && (
              <div style={{ marginTop: 12 }}>
                <div className="inline" style={{ gap: 8, marginBottom: 6, alignItems: "center" }}>
                  <Badge kind="warn">{data.errors.length} constraint(s) outstanding</Badge>
                  <span className="muted" style={{ fontSize: 12 }}>
                    Enforced server-side — confirmation is refused until these are met.
                  </span>
                </div>
                <ul className="muted" style={{ margin: 0, paddingLeft: 18, fontSize: 12 }}>
                  {data.errors.map((e) => <li key={e}>{e}</li>)}
                </ul>
              </div>
            )}
            <div className="inline" style={{ gap: 10, marginTop: 12, alignItems: "center", flexWrap: "wrap" }}>
              <Button kind="primary" busy={busy} disabled={busy || !data.valid} onClick={confirmModel}>
                Confirm questionnaire
              </Button>
              <HumanBadge label="NAMED HUMAN GATE" />
              <span className="muted" style={{ fontSize: 12 }}>
                Acting as {actor} · confirming locks the advisory composite; the authoritative grade is untouched.
              </span>
            </div>
          </Card>

          {/* Evidence-ladder auto-fill. NOT an AI surface: QuestionnaireAutofillService calls no
              model (audit.engine, "engine": "questionnaire-autofill"); it proposes only answers it
              can evidence from data the platform already holds, and a human confirms each. */}
          {autofillEnabled ? (
            <Card
              title="Auto-fill from what we already know (Existing-To-Bank)"
              sub="Proposes answers it can evidence from prior confirmed questionnaires, prior ratings, booked exposure and the confirmed spread."
              right={<GovFlow lane="deterministic" ai="EVIDENCE SUGGESTS" human="HUMAN CONFIRMS"
                              note="advisory until confirmed · never scored unconfirmed" />}
            >
              <div className="inline" style={{ gap: 10, alignItems: "center", flexWrap: "wrap" }}>
                <Button busy={autofillBusy} disabled={autofillBusy || busy} onClick={runAutofill}>
                  Run auto-fill
                </Button>
                <Badge kind="info">{data.pendingSuggestions} awaiting a human</Badge>
                {pending.length > 0 && (
                  <Button kind="primary" busy={busy} disabled={busy} onClick={confirmAll}>
                    Confirm all {pending.length}
                  </Button>
                )}
                <Unchanged label="GRADE / PD PRESERVED" />
              </div>
              {pending.length === 0 && (
                <div className="muted" style={{ marginTop: 10, fontSize: 12 }}>
                  No outstanding suggestions. Run auto-fill to see what the platform can evidence for this
                  borrower — anything it proposes stays advisory until you confirm it.
                </div>
              )}
              {pending.length > 0 && (
                <div style={{ overflowX: "auto", marginTop: 12 }}>
                  <table className="table">
                    <thead>
                      <tr>
                        <th>Question</th>
                        <th>Suggested</th>
                        <th>Confidence</th>
                        <th>Provenance</th>
                        <th>Decision</th>
                      </tr>
                    </thead>
                    <tbody>
                      {pending.map((s) => (
                        <tr key={s.id}>
                          <td>
                            <span className="mono">{s.questionKey}</span>
                            {s.itemFieldKey && <span className="muted"> · {s.itemFieldKey}[{s.itemIndex}]</span>}
                          </td>
                          <td><b>{s.suggestedValue}</b></td>
                          <td><Badge kind={confidenceTone(s.confidence)}>{fmt.num(s.confidence * 100, 0)}%</Badge></td>
                          <td style={{ maxWidth: 340 }}>
                            <div><Badge>{s.provenanceKind}</Badge> <span className="mono">{s.provenanceRef}</span></div>
                            {s.provenanceDetail && <small className="prov">{s.provenanceDetail}</small>}
                          </td>
                          <td>
                            <div className="inline" style={{ gap: 6, flexWrap: "wrap" }}>
                              <Button kind="primary" busy={busy} disabled={busy}
                                      onClick={() => confirmOne(s.id)}>Confirm</Button>
                              <input
                                aria-label={`Reason to reject ${s.questionKey}`}
                                placeholder="reason to reject"
                                value={rejecting[s.id] ?? ""}
                                onChange={(e) => setRejecting((r) => ({ ...r, [s.id]: e.target.value }))}
                                style={{ maxWidth: 160 }}
                              />
                              <Button kind="subtle" busy={busy} disabled={busy}
                                      onClick={() => rejectOne(s.id)}>Reject</Button>
                            </div>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </Card>
          ) : (
            <Card title="Auto-fill is switched off" sub="AI governance · this jurisdiction">
              <div className="inline" style={{ gap: 10, alignItems: "center", flexWrap: "wrap" }}>
                <AiBadge label="AI DISABLED" />
                <HumanBadge label="QUESTIONNAIRE STILL FULLY USABLE" />
              </div>
              <div className="muted" style={{ marginTop: 8, fontSize: 12 }}>
                The <span className="mono">{AUTOFILL_CAPABILITY}</span> capability is disabled, so the platform
                will not propose answers. Turning AI off removes AI — never the human capability: every step
                below is answered, scored and confirmed exactly as normal.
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
              right={<div className="inline" style={{ gap: 8, flexWrap: "wrap" }}>
                {active.sectionScore != null && (
                  <Badge kind="info">section {fmt.num(active.sectionScore, 1)} · {active.sectionBand}</Badge>
                )}
                {active.outstandingMandatory > 0
                  ? <Badge kind="warn">{active.outstandingMandatory} mandatory outstanding</Badge>
                  : <Badge kind="ok">no blockers</Badge>}
              </div>}
            >
              <div className="grid cols-2">
                {active.questions.filter((q) => q.askable).map((q) => (
                  <div key={q.key}>
                    {q.type === "ITERATIVE" ? (
                      <Field
                        label={`${q.label ?? q.key}${q.min ? ` (min ${q.min})` : ""}`}
                        required={q.mandatory}
                        hint={`repeating group${q.max ? ` · max ${q.max}` : ""} · from the model master`}
                      >
                        <div>
                          <div style={{ overflowX: "auto" }}>
                            <table className="table">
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
                                      <Button kind="subtle" onClick={() => setRows((r) => ({
                                        ...r, [q.key]: (r[q.key] ?? []).filter((_, j) => j !== i),
                                      }))}>Remove</Button>
                                    </td>
                                  </tr>
                                ))}
                              </tbody>
                            </table>
                          </div>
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
                          options={(q.options ?? []).map((o) => ({
                            code: o.label, label: `${o.label} (${o.score})`,
                          }))}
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
                    <div className="inline" style={{ gap: 8, marginTop: 4, flexWrap: "wrap" }}>
                      {q.score != null && <Badge kind="info">scores {fmt.num(q.score, 0)}/100</Badge>}
                      {(q.suggestions ?? []).length > 0 && (
                        <Badge kind="warn">{q.suggestions.length} AI suggestion awaiting you</Badge>
                      )}
                      {q.rationale && <small className="prov">{q.rationale}</small>}
                    </div>
                  </div>
                ))}
              </div>

              {hidden.length > 0 && (
                <div style={{ marginTop: 14, paddingTop: 10, borderTop: "1px solid var(--border, #e5e7eb)" }}>
                  <div className="inline" style={{ gap: 8, alignItems: "center", flexWrap: "wrap" }}>
                    <Badge>{hidden.length} question(s) hidden by the model's own rules</Badge>
                    <span className="muted" style={{ fontSize: 12 }}>
                      Not asked, not scored, not enforced — and refused by the server if submitted.
                    </span>
                  </div>
                  <ul className="muted" style={{ margin: "6px 0 0", paddingLeft: 18, fontSize: 12 }}>
                    {hidden.map((q) => (
                      <li key={q.key}>
                        <span className="mono">{q.key}</span> — shown only when
                        <span className="mono"> {q.visibleWhen}</span>
                      </li>
                    ))}
                  </ul>
                </div>
              )}

              <div className="inline" style={{ gap: 10, marginTop: 14, alignItems: "center", flexWrap: "wrap" }}>
                <Button kind="primary" busy={busy} disabled={busy} onClick={() => saveStep(false)}>
                  Save step
                </Button>
                <Button busy={busy} disabled={busy} onClick={() => saveStep(true)}>Save &amp; next</Button>
                <span className="muted" style={{ fontSize: 12 }}>
                  Saved immediately — leave and come back and the flow resumes here.
                </span>
              </div>
            </Card>
          )}
        </>
      )}
    </div>
  );
}
