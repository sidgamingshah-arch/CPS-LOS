/**
 * Precedents — deterministic precedent retrieval with its PUBLISHED selection rule, and the
 * advisory rationale synthesis over it (decision-service /api/rationale/*).
 *
 * Selection is an exact / canonical-vocabulary / band match over attributes the platform already
 * holds (no text similarity, no embedding); every quote is verbatim with its citation. Decision
 * support only: it moves no figure and expresses no view on the deal. The synthesis is two-branch
 * (model prose when a provider answers, else the deterministic composer), so its lane follows the
 * row's own `llmDrafted`; a second human (not the drafter) confirms or rejects it.
 *
 * Rendered on the Decision Cockpit (with the synthesis actions) and read-only in the Committee Room.
 */
import { useState } from "react";
import { rationale, fmt } from "../api";
import { useApp } from "../app-context";
import { sameActor, sodReason } from "../authz";
import {
  AsyncState, Badge, Button, Card, DataTable, DeterministicBadge, ErrorState, Field, Fold, GateButton, GovFlow,
  GradeBadge, KeyValue, LoadingState, NavLink, Notice, Panel, ProvenanceBadge, RefusalNotice, StatusChip,
  SubjectLink, humanize, useAction, useAiCapability, useAsync, type Col, type Tone,
} from "../ui";
import { CitationList } from "../xai";
import { outcomeLabel } from "./DecisionOutcome";

/** The synthesis capability (CAPABILITY_CONTROLS "cockpit.precedentSynthesis"). */
const SYNTHESIS_CAPABILITY = "commentary";
const SYNTHESIS_RULE = "REVIEWER ≠ DRAFTER";

/** Sufficiency is the retrieval's own verdict; these values are not workflow statuses. */
const SUFFICIENCY_TONE: Record<string, Tone> = {
  ADEQUATE: "ok", THIN: "warn", SINGLE_COMPARABLE: "warn", NO_COMPARABLE_PRECEDENT: "warn",
};

type Precedent = {
  applicationReference: string; decisionId: number; counterpartyName?: string; outcome?: string;
  decidedBy?: string; deciderRole?: string; decidedAt?: string; currency?: string; amount?: number;
  finalGrade?: string; matchedCriteria?: string[]; deviations?: string[]; conditions?: string[];
  quotes?: { author?: string; authorRole?: string; outcome?: string; rationale?: string; citation?: string; source?: string }[];
};
type Excluded = { applicationReference: string; decisionId: number; failedCriteria?: string[] };
/** One published selection criterion (RationaleDtos.CriterionView). */
type Criterion = { criterion: string; rule?: string; subjectValue?: string | null; excludedCount?: number };

/**
 * The subject's value for one selection criterion, for a reader. The engine states two of them in a machine
 * form: the exposure band as `<floor>..<ceiling> <CCY>` (each end is a money figure in the deal currency, so
 * each goes through fmt.money) and the grade band as `<grade> -> <BAND_CODE>`. Every other value is already
 * prose or a code and is shown as stated, its `->` resolution drawn as an arrow. The engine's exact text stays
 * in the chip's title (subjectValueTitle), so nothing is lost.
 */
function subjectValueLabel(criterion: string, value: unknown): string {
  const raw = value == null ? "" : String(value);
  if (raw === "") return "—";
  if (criterion === "EXPOSURE_BAND_MISMATCH") {
    const m = /^\s*(-?\d+(?:\.\d+)?)\.\.(-?\d+(?:\.\d+)?)\s+(\S+)\s*$/.exec(raw);
    if (m) {
      const lo = Number(m[1]), hi = Number(m[2]);
      return m[3] === "(unstated)"
        ? `${lo.toLocaleString("en-IN")} to ${hi.toLocaleString("en-IN")} (currency unstated)`
        : `${fmt.money(lo, m[3])} to ${fmt.money(hi, m[3])}`;
    }
  }
  if (criterion === "GRADE_BAND_MISMATCH") {
    const m = /^\s*(\S+)\s*->\s*(.+?)\s*$/.exec(raw);
    if (m) return `${m[1]} → ${m[2] === "(unstated)" ? "band unstated" : humanize(m[2])}`;
  }
  // SAME_OBLIGOR's note names the response field ("excludedCount is how many …"): the table shows that count as "Excluded".
  return raw.replace(/\s->\s/g, " → ").replace(/\bexcludedCount\b/g, "the Excluded count");
}

/** The value cell's title: the engine's exact value whenever the label reformatted it. */
function subjectValueTitle(r: Criterion): string | undefined {
  const raw = r.subjectValue == null ? "" : String(r.subjectValue);
  return raw !== "" && subjectValueLabel(r.criterion, r.subjectValue) !== raw ? `As the engine states it: ${raw}` : undefined;
}

export default function PrecedentsCard({ reference, readOnly = false }: { reference: string; readOnly?: boolean }) {
  const q = useAsync<any>(() => rationale.precedents(reference), [reference]);
  const [open, setOpen] = useState<string | null>(null);
  return (
    <Card title="Precedents" sub="Comparable decided deals, selected by a published rule and quoted verbatim."
      right={<DeterministicBadge label="DETERMINISTIC · DECISION SUPPORT ONLY" />}>
      <AsyncState q={q} what="precedents" notFoundIsEmpty
        empty={{ title: "No precedent set for this deal", sub: "Precedents are selected once the deal carries the attributes the rule matches on." }}>
        {(set) => {
          const precedents: Precedent[] = set.precedents ?? [];
          const excluded: Excluded[] = set.excluded ?? [];
          const sel = precedents.find((p) => `${p.applicationReference}#${p.decisionId}` === open) ?? null;
          const cols: Col<Precedent>[] = [
            { key: "applicationReference", header: "Deal", nowrap: true,
              render: (p) => <SubjectLink type="Application" id={p.applicationReference} /> },
            { key: "counterpartyName", header: "Counterparty", render: (p) => p.counterpartyName ?? "—" },
            { key: "outcome", header: "Outcome", render: (p) => <StatusChip status={p.outcome} label={outcomeLabel(p.outcome).toUpperCase()} /> },
            { key: "finalGrade", header: "Grade", render: (p) => <GradeBadge grade={p.finalGrade} /> },
            { key: "amount", header: "Amount", align: "right", nowrap: true, value: (p) => p.amount ?? 0,
              render: (p) => (p.amount != null && p.currency ? fmt.money(p.amount, p.currency) : "—") },
            { key: "decidedBy", header: "Decided by", render: (p) => <span>{p.decidedBy ?? "—"}{p.deciderRole ? <span className="muted small"> · {p.deciderRole}</span> : null}</span> },
            { key: "decidedAt", header: "Decided", nowrap: true, value: (p) => p.decidedAt ?? "", render: (p) => fmt.date(p.decidedAt) },
            { key: "matchedCriteria", header: "Matched", align: "right", value: (p) => (p.matchedCriteria ?? []).length,
              render: (p) => <span title={(p.matchedCriteria ?? []).map(humanize).join(", ")}>{(p.matchedCriteria ?? []).length} criteria</span> },
          ];
          return (
            <div className="stack">
              <div className="row">
                <StatusChip status={set.sufficiency} tone={SUFFICIENCY_TONE[set.sufficiency] ?? "neutral"} />
                <span className="muted small">{set.sufficiencyNote}</span>
              </div>
              {set.criteriaRelaxed && (
                <Notice kind="warn" title="A selection criterion was relaxed">
                  Too few precedents matched on every criterion, so the retrieval relaxed at least one. Read the matched
                  criteria per row before relying on a precedent.
                </Notice>
              )}
              <DataTable<Precedent> id="cockpit-precedents" columns={cols} rows={precedents}
                rowKey={(p) => `${p.applicationReference}#${p.decisionId}`}
                onRowClick={(p) => setOpen((o) => (o === `${p.applicationReference}#${p.decisionId}` ? null : `${p.applicationReference}#${p.decisionId}`))}
                rowClassName={(p) => (`${p.applicationReference}#${p.decisionId}` === open ? "is-selected" : undefined)}
                empty="No comparable precedent matched the published rule." />
              {sel && (
                <Panel title={<>Quoted rationale · <span className="ref">{sel.applicationReference}</span></>}
                  right={<Button kind="ghost" size="sm" onClick={() => setOpen(null)}>Close</Button>}>
                  <CitationList empty="No quotable rationale on this record."
                    citations={(sel.quotes ?? []).map((qt) => ({
                      source: `${qt.author ?? "—"}${qt.authorRole ? ` (${qt.authorRole})` : ""} · ${outcomeLabel(qt.outcome)}`,
                      locator: qt.citation, detail: qt.rationale ? `“${qt.rationale}”` : undefined,
                    }))} />
                  {(sel.deviations ?? []).length > 0 && (
                    <KeyValue items={[["Deviations", (sel.deviations ?? []).join("; ")]]} />
                  )}
                  {(sel.conditions ?? []).length > 0 && (
                    <KeyValue items={[["Conditions", (sel.conditions ?? []).join("; ")]]} />
                  )}
                </Panel>
              )}
              <Fold label="Show the published selection rule and what it excluded" count={(set.selectionRule ?? []).length}>
                <Panel title="Published selection rule" right={<span className="muted small">{set.candidatesConsidered} decision record(s) considered · {set.matched} matched</span>}>
                  {/* A small table, not a row of chips: a nowrap chip ellipsised the value and the excluded count on a phone. */}
                  <DataTable<Criterion> id="cockpit-precedent-rule" minimal rows={set.selectionRule ?? []} rowKey={(r) => r.criterion}
                    columns={[
                      { key: "criterion", header: "Criterion", sortable: false, value: (r) => humanize(r.criterion),
                        render: (r) => <span title={r.rule}>{humanize(r.criterion)}</span> },
                      { key: "subjectValue", header: "This deal", sortable: false, value: (r) => subjectValueLabel(r.criterion, r.subjectValue),
                        render: (r) => <span title={subjectValueTitle(r)}>{subjectValueLabel(r.criterion, r.subjectValue)}</span> },
                      { key: "excludedCount", header: "Excluded", align: "right", sortable: false, value: (r) => r.excludedCount ?? 0,
                        render: (r) => <span className="num">{r.excludedCount ?? 0}</span> },
                    ]} />
                  {set.selectionBasis && <div className="muted small mt-8">{set.selectionBasis}</div>}
                </Panel>
                {excluded.length > 0 && (
                  <details>
                    <summary className="small">Excluded ({set.excludedShown ?? excluded.length}/{set.excludedTotal ?? excluded.length})</summary>
                    <DataTable<Excluded> id="cockpit-precedents-excluded" rows={excluded} initialPageSize={10}
                      rowKey={(e) => `${e.applicationReference}#${e.decisionId}`}
                      columns={[
                        { key: "applicationReference", header: "Deal", nowrap: true, render: (e) => <SubjectLink type="Application" id={e.applicationReference} /> },
                        { key: "failedCriteria", header: "Failed criteria", value: (e) => (e.failedCriteria ?? []).join(" "),
                          render: (e) => (e.failedCriteria ?? []).map(humanize).join(", ") || "—" },
                      ]} />
                  </details>
                )}
              </Fold>
              <WhyNot reference={reference} />
              <SynthesisPanel reference={reference} readOnly={readOnly} canDraft={precedents.length > 0} />
            </div>
          );
        }}
      </AsyncState>
    </Card>
  );
}

/** "Why not <ref>?" — the per-criterion verdicts for one candidate deal. A read, never a write. */
function WhyNot({ reference }: { reference: string }) {
  const [candidate, setCandidate] = useState("");
  const [asked, setAsked] = useState<string | null>(null);
  const q = useAsync<any>(() => (asked ? rationale.candidate(reference, asked) : Promise.resolve(null)), [reference, asked]);
  return (
    <Fold label="Show the “Why not another deal?” check">
    <Panel>
      <div className="form-grid">
        <Field label="Deal" hint="A decided deal you expected to see as a precedent">
          <input value={candidate} onChange={(e) => setCandidate(e.target.value)} placeholder="HLX-2026-XXXXXX" />
        </Field>
        <div className="mt-16">
          <Button kind="ghost" disabled={!candidate.trim()} onClick={() => setAsked(candidate.trim())}>Check the rule</Button>
        </div>
      </div>
      {asked && (q.loading ? <LoadingState label={`Checking ${asked}`} rows={2} />
        : q.error ? <ErrorState what={`the verdicts for ${asked}`} error={q.error} status={q.errorStatus} onRetry={q.reload} />
        : q.data && ((q.data.verdicts ?? []).length === 0
          ? <Notice kind="warn">Record {asked} not found — it has no decision row to test.</Notice>
          : (q.data.verdicts ?? []).map((v: any) => (
            <div key={v.decisionId} className="stack mt-8">
              <div className="row">
                <span className="ref">{v.applicationReference} · decision #{v.decisionId}</span>
                {/* Inclusion is the rule's verdict on this row, not a workflow status. */}
                <StatusChip status={v.included ? "INCLUDED" : "EXCLUDED"} tone={v.included ? "ok" : "bad"} />
              </div>
              <DataTable minimal id="cockpit-whynot" rows={v.verdicts ?? []} rowKey={(r: any) => r.criterion}
                columns={[
                  { key: "criterion", header: "Criterion", render: (r: any) => <span title={r.rule}>{humanize(r.criterion)}</span> },
                  { key: "passed", header: "Verdict", render: (r: any) => <StatusChip status={r.passed ? "PASS" : "FAIL"} /> },
                  { key: "subjectValue", header: "This deal", render: (r: any) => String(r.subjectValue ?? "—") },
                  { key: "candidateValue", header: "Candidate", render: (r: any) => String(r.candidateValue ?? "—") },
                ]} />
            </div>
          ))))}
    </Panel>
    </Fold>
  );
}

/** The advisory synthesis over the precedent set, with its second-human review gate. */
function SynthesisPanel({ reference, readOnly, canDraft }: { reference: string; readOnly: boolean; canDraft: boolean }) {
  const { actor } = useApp();
  const aiOn = useAiCapability(SYNTHESIS_CAPABILITY);
  const list = useAsync<any[]>(() => rationale.syntheses(reference), [reference]);
  const { run, busy, refusal, refusalKind } = useAction();
  const [hint, setHint] = useState("");
  const rows = [...(list.data ?? [])].sort((a, b) => (b.id ?? 0) - (a.id ?? 0));
  const latest = rows[0];
  const pendingReview = !readOnly && rows.some((s) => s.status === "DRAFT");
  // Open while a draft waits for its second-human review, or when the read failed (its error is never hidden).
  const readFailed = !!list.error && list.errorStatus !== 404;
  return (
    <Fold label="Show the rationale synthesis" count={list.data ? rows.length : null} defaultOpen={pendingReview || readFailed}>
    <Panel title="Rationale synthesis"
      right={latest ? <GovFlow modelDrafted={latest.llmDrafted} ai="RATIONALE SYNTHESISED" human="SECOND HUMAN CONFIRMS"
        note="over the quoted precedents — advisory" /> : undefined}>
      {!readOnly && (
        aiOn ? (
          <div className="form-grid">
            <Field label="Hint (optional)">
              <input value={hint} onChange={(e) => setHint(e.target.value)} placeholder="What the synthesis should focus on" />
            </Field>
            <div className="mt-16">
              <GateButton kind="ghost" allowed={canDraft} reason="No comparable precedent to synthesise" busy={busy}
                onClick={() => run(() => rationale.synthesise(reference, hint.trim() || undefined, actor), {
                  success: "Synthesis drafted — a second human confirms it", reload: list.reload, onDone: () => setHint(""),
                })}>Draft synthesis</GateButton>
            </div>
          </div>
        ) : (
          <Notice kind="info">
            AI capability {SYNTHESIS_CAPABILITY} is switched off —{" "}
            <NavLink to="governance" opts={{ focus: `capability:${SYNTHESIS_CAPABILITY}` }}>see AI Governance</NavLink>.
            Existing syntheses below can still be reviewed.
          </Notice>
        )
      )}
      {refusal && <RefusalNotice message={refusal} rule={refusalKind === "sod" ? SYNTHESIS_RULE : undefined} kind={refusalKind ?? undefined} />}
      <AsyncState q={list} what="rationale syntheses" notFoundIsEmpty isEmpty={(d) => d.length === 0}
        empty={{ title: "No synthesis drafted", sub: readOnly ? "A synthesis is drafted on the Decision Cockpit." : "Draft one over the quoted precedents above." }}>
        {() => (
          <div className="stack">
            {rows.map((s) => {
              const sod = sodReason(actor, { maker: s.draftedBy, rule: SYNTHESIS_RULE, makerRole: "drafter" });
              return (
                <div key={s.id} className="stack">
                  <div className="row">
                    <span className="ref">#{s.id}</span>
                    <StatusChip status={s.status} />
                    <ProvenanceBadge modelDrafted={s.llmDrafted} aiLabel="AI · ADVISORY" engineLabel="DETERMINISTIC · ADVISORY" />
                    <span className="muted small">drafted by {s.draftedBy ?? "—"} · {fmt.dateTime(s.createdAt)}</span>
                  </div>
                  <div className="small">{s.synthesis}</div>
                  {(s.themes ?? []).length > 0 && (
                    <div className="row">{(s.themes ?? []).map((t: string) => <Badge key={t} kind="info">{t}</Badge>)}</div>
                  )}
                  {(s.citedReferences ?? []).length > 0 && (
                    <div className="row small">
                      <span className="muted">Cites</span>
                      {(s.citedReferences ?? []).map((r: string) => <SubjectLink key={r} type="Application" id={r} />)}
                    </div>
                  )}
                  {s.reviewedBy && (
                    <div className="muted small">reviewed by {s.reviewedBy} · {fmt.dateTime(s.reviewedAt)}{s.reviewNote ? ` · “${s.reviewNote}”` : ""}</div>
                  )}
                  {!readOnly && s.status === "DRAFT" && (
                    <div className="row">
                      <GateButton size="sm" allowed={!sameActor(actor, s.draftedBy)} reason={sod} busy={busy}
                        onClick={() => run((input) => rationale.review(s.id, { approve: true, note: String(input?.note ?? "").trim() || undefined }, actor), {
                          confirm: { title: `Confirm synthesis #${s.id}`, confirmLabel: "Confirm",
                            body: "Confirming records you, a second human, as having read this advisory synthesis. It does not decide the deal.",
                            fields: [{ name: "note", label: "Note (optional)", kind: "textarea" }] },
                          success: "Synthesis confirmed", reload: list.reload,
                        })}>Confirm</GateButton>
                      <GateButton size="sm" kind="danger" allowed={!sameActor(actor, s.draftedBy)} reason={sod} busy={busy}
                        onClick={() => run((input) => rationale.review(s.id, { approve: false, note: String(input?.reason ?? "").trim() }, actor), {
                          confirm: { title: `Reject synthesis #${s.id}`, confirmLabel: "Reject", tone: "danger",
                            fields: [{ name: "reason", label: "Reason", kind: "textarea", required: true }] },
                          success: "Synthesis rejected", reload: list.reload,
                        })}>Reject</GateButton>
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        )}
      </AsyncState>
    </Panel>
    </Fold>
  );
}
