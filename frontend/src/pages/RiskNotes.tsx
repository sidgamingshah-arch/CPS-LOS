/**
 * Independent Risk Note (CLoM R1-13) — the risk function's OWN narrative opinion on a credit, with
 * a governed lifecycle (draft → submit → review → approve, plus reassign / reject / reverse).
 *
 * Governance: the note is a HUMAN-authored opinion record, distinct from the statistical RAG
 * overlay. It quotes a snapshot of the rating but writes nothing back — the GovSplit shows the
 * opinion (human lane) beside the rating of record marked UNCHANGED. A model can be asked to draft
 * BLANK sections (capability `commentary`), but the API does not say which sections it filled, so
 * the narrative's provenance renders as NOT STATED. Review, approval and rejection must be a human
 * other than the author (server-enforced; GateButtons pre-check it).
 */
import { useEffect, useState } from "react";
import { risk, riskNotes, fmt } from "../api";
import { useApp } from "../app-context";
import { sameActor, sodReason } from "../authz";
import {
  Badge, Button, Card, Col, DataTable, DegradedNotice, DeterministicBadge, EmptyState, ErrorState, Field, GateButton,
  GovSplit, GradeBadge, KeyValue, LoadingState, NavLink, Notice, PageHeader, ProvenanceBadge, RefusalNotice,
  RequireDeal, Select, StatusChip, SubjectLink, Tabs, humanize, useAction, useAiCapability, useAsync,
} from "../ui";
import type { AskResult, AskSpec, AsyncResult, Tone } from "../ui";

const SECTIONS: { key: string; label: string; hint: string }[] = [
  { key: "RISK_OPINION", label: "Risk opinion", hint: "Independent risk view on the credit overall" },
  { key: "KEY_RISKS", label: "Key risks", hint: "Principal financial / business / structural / ESG risks" },
  { key: "MITIGANTS", label: "Mitigants", hint: "Structural protections that offset those risks" },
  { key: "RECOMMENDATION", label: "Recommendation", hint: "Risk-function recommendation and any conditions" },
];

/** RiskNote.RecommendedAction — a server enum with no CODE_VALUE domain. */
const ACTIONS = ["SUPPORT", "SUPPORT_WITH_CONDITIONS", "DECLINE"];
const ACTION_OPTIONS = ACTIONS.map((a) => ({ code: a, label: humanize(a) }));
const ACTION_TONE: Record<string, Tone> = { SUPPORT: "ok", SUPPORT_WITH_CONDITIONS: "warn", DECLINE: "bad" };
const AI_OFF = "AI capability commentary is switched off — see AI Governance";

/** A recommended action is an opinion, not a workflow status: humanised label, tone given explicitly. */
function ActionChip({ action }: { action?: string | null }) {
  if (!action) return <span className="muted small">not set</span>;
  return <StatusChip label={humanize(action).toUpperCase()} tone={ACTION_TONE[action] ?? "neutral"} />;
}

/** REVERSED is a risk-note-only terminal state (not in the shared vocabulary): neutral, stated explicitly. */
function NoteStatus({ status }: { status?: string | null }) {
  return <StatusChip status={status} tone={status === "REVERSED" ? "neutral" : undefined} />;
}

type Selected = { ref: string; subject: string } | null;

/** The inbox ("All open", contract §2.4): notes still being authored or reviewed. */
const OPEN_NOTE = new Set(["DRAFT", "SUBMITTED", "REVIEWED"]);

export default function RiskNotes() {
  const ctx = useApp();
  // Opens on This deal; with no active deal its body is the deal picker prompt and All notes is one tap away.
  const [scope, setScope] = useState<"deal" | "all">("deal");
  const [selected, setSelected] = useState<Selected>(null);
  const [tick, setTick] = useState(0);
  const changed = () => setTick((t) => t + 1);
  const inbox = useAsync<any[]>(() => riskNotes.list(), [tick]);
  const openCount = inbox.data ? inbox.data.filter((r) => OPEN_NOTE.has(r.status)).length : null;
  // A note belongs to its deal: a different active deal closes the open note.
  const shown = selected && (scope === "all" || selected.subject === ctx.ref) ? selected : null;

  return (
    <div className="grid">
      <PageHeader context="deal" lanes={["ai", "human", "det"]} aiCapability="commentary"
        laneLabels={{ human: "AUTHOR ≠ REVIEWER", det: "RATING OF RECORD · UNCHANGED" }} />
      <Tabs active={scope} onChange={(k) => setScope(k as "deal" | "all")}
        tabs={[{ key: "deal", label: "This deal" }, { key: "all", label: `All open${openCount != null ? ` (${openCount})` : ""}` }]} />
      <div role="tabpanel" id={`tabpanel-${scope}`} aria-labelledby={`tab-${scope}`} className="stack">
        {scope === "deal" ? (
          <RequireDeal sub="Choose a deal in the Deal picker above to see and raise its risk notes, or open All open.">
            {(ref) => <DealNotes key={`${ref}:${tick}`} dealRef={ref} selected={shown?.ref ?? null}
              onSelect={(r) => setSelected({ ref: r, subject: ref })} onCreated={(r) => { setSelected({ ref: r, subject: ref }); changed(); }} />}
          </RequireDeal>
        ) : (
          <AllNotes q={inbox} selected={shown?.ref ?? null}
            onSelect={(r) => { ctx.setDeal(r.subjectRef); setSelected({ ref: r.riskNoteRef, subject: r.subjectRef }); setScope("deal"); }} />
        )}
        {shown && <RiskNoteDetail key={shown.ref} refId={shown.ref} onChange={changed} />}
      </div>
    </div>
  );
}

function noteColumns(withSubject: boolean): Col<any>[] {
  return [
    { key: "riskNoteRef", header: "Note", nowrap: true, render: (r) => <span className="ref">{r.riskNoteRef}</span> },
    ...(withSubject ? [{ key: "subjectRef", header: "Deal", nowrap: true, render: (r: any) => <span className="ref">{r.subjectRef}</span> }] : []),
    { key: "recommendedAction", header: "Recommendation", render: (r) => <ActionChip action={r.recommendedAction} /> },
    { key: "author", header: "Author" },
    { key: "assignedTo", header: "Assigned" },
    { key: "status", header: "Status", render: (r) => <NoteStatus status={r.status} /> },
    { key: "createdAt", header: "Created", value: (r) => r.createdAt || "", render: (r) => fmt.dateTime(r.createdAt) },
  ];
}

function DealNotes({ dealRef, selected, onSelect, onCreated }: {
  dealRef: string; selected: string | null; onSelect: (ref: string) => void; onCreated: (ref: string) => void;
}) {
  const q = useAsync<any[]>(() => riskNotes.list(dealRef), [dealRef]);
  const rows = q.data ?? [];
  // The deal's single record auto-selects (contract §2.4).
  useEffect(() => { if (!selected && rows.length === 1) onSelect(rows[0].riskNoteRef); }, [rows.length]); // eslint-disable-line react-hooks/exhaustive-deps
  return (
    <>
      <Card title={`Risk notes on ${dealRef}`} sub="Click a row to open its lifecycle below.">
        <DataTable id="risk-notes-deal" columns={noteColumns(false)} rows={rows} rowKey={(r) => r.riskNoteRef}
          loading={q.loading} error={q.error} onRowClick={(r) => onSelect(r.riskNoteRef)} initialPageSize={10}
          rowClassName={(r) => (r.riskNoteRef === selected ? "is-selected" : undefined)}
          empty={<EmptyState glyph="◲" title={`No risk notes on ${dealRef} yet`} sub="Raise one below — it is created as a DRAFT under your name." />} />
      </Card>
      <CreateRiskNote dealRef={dealRef} onDone={onCreated} />
    </>
  );
}

function AllNotes({ q, selected, onSelect }: { q: AsyncResult<any[]>; selected: string | null; onSelect: (row: any) => void }) {
  const rows = (q.data ?? []).filter((r: any) => OPEN_NOTE.has(r.status));
  return (
    <Card title="All open risk notes" sub="Every deal's notes still being authored or reviewed. Opening one makes its deal the active deal.">
      <DataTable id="risk-notes-all" columns={noteColumns(true)} rows={rows} rowKey={(r) => r.riskNoteRef}
        loading={q.loading} error={q.error} onRowClick={onSelect} initialPageSize={10}
        rowClassName={(r) => (r.riskNoteRef === selected ? "is-selected" : undefined)}
        empty={<EmptyState glyph="◲" title="No open risk notes" sub="Pick a deal to see its decided notes, or raise one on the This deal tab." />} />
    </Card>
  );
}

function CreateRiskNote({ dealRef, onDone }: { dealRef: string; onDone: (ref: string) => void }) {
  const { actor } = useApp();
  const { run, busy, refusal } = useAction();
  const [action, setAction] = useState("");
  const create = () => run(
    () => riskNotes.create({ subjectRef: dealRef, recommendedAction: action || undefined }, actor),
    { success: (n: any) => `Risk note ${n.riskNoteRef} raised as DRAFT`, onDone: (n: any) => { setAction(""); onDone(n.riskNoteRef); } },
  );
  return (
    <Card title="Raise an independent risk note" sub={`Created as a DRAFT on ${dealRef} under your name; author the sections next, then submit it.`}>
      <div className="form-grid">
        <Field label="Recommended action" hint="Optional at draft; set it before approval">
          <Select value={action} onChange={setAction} placeholder="— not set —" autoSingle={false} options={ACTION_OPTIONS} />
        </Field>
      </div>
      <div className="btnrow"><Button onClick={create} busy={busy}>Create draft</Button></div>
      {refusal && <div className="mt-8"><RefusalNotice message={refusal} /></div>}
    </Card>
  );
}

function RiskNoteDetail({ refId, onChange }: { refId: string; onChange: () => void }) {
  const { actor } = useApp();
  const view = useAsync<any>(() => riskNotes.get(refId), [refId]);
  const n = view.data;
  const ratingQ = useAsync<any>(() => (n?.subjectRef ? risk.summary(n.subjectRef) : Promise.resolve(null)), [n?.subjectRef]);
  const { run, busy, refusal } = useAction();

  if (view.loading && !n) return <LoadingState label={`Loading ${refId}`} />;
  if (view.error) return <ErrorState what={`risk note ${refId}`} error={view.error} status={view.errorStatus} onRetry={view.reload} />;
  if (!n) return null;
  const st: string = n.status;
  const rating = ratingQ.data?.rating ?? null;
  const authorGate = sodReason(actor, { maker: n.author, rule: "REVIEWER ≠ AUTHOR", makerRole: "author" });
  const done = () => { view.reload(); onChange(); };

  const act = (fn: (input?: AskResult) => Promise<any>, success: string, confirm?: AskSpec) =>
    run(fn, { success, reload: done, confirm });

  return (
    <div className="stack">
      <Card title={n.riskNoteRef} sub="Independent risk note — an opinion record; it never moves the rating of record."
        right={<NoteStatus status={st} />}>
        <Notice lane="human" laneLabel="SoD · REVIEWER ≠ AUTHOR">
          Every transition is a named-human action, audited. Review, approval and rejection must be done by someone other than the author.
        </Notice>
        <div className="mt-12">
          <KeyValue items={[
            ["Deal", <SubjectLink type="Application" id={n.subjectRef} deal={n.subjectRef} />],
            ["Author", n.author],
            ["Assigned to", n.assignedTo || "—"],
            ...(n.reviewer ? [["Reviewer / approver", n.reviewer] as [string, string]] : []),
            ["Recommended action", <ActionChip action={n.recommendedAction} />],
            ...(n.gradeSnapshot ? [["Grade at authoring", <><GradeBadge grade={n.gradeSnapshot} /> <DeterministicBadge label="SNAPSHOT · DETERMINISTIC" /></>] as [string, React.ReactNode]] : []),
            ...(n.decisionNote ? [["Note", n.decisionNote] as [string, string]] : []),
          ]} />
        </div>
      </Card>

      {ratingQ.error ? (
        <DegradedNotice source="Rating of record" error={ratingQ.error}>the opinion-beside-rating view is not shown</DegradedNotice>
      ) : (
        <GovSplit advisoryLabel="Independent risk opinion" advisoryLane="human"
          advisory={<div className="row gap-6"><ActionChip action={n.recommendedAction} /><NoteStatus status={st} /></div>}
          authLabel="Rating of record" authBadgeLabel="OF RECORD" unchangedLabel="UNCHANGED"
          auth={rating
            ? <div className="row gap-6"><GradeBadge grade={rating.finalGrade} /><span className="small muted">PD {fmt.pct(rating.pd, 2)}</span></div>
            : <span className="small muted">{ratingQ.loading ? "Loading…" : <>Not rated yet — <NavLink to="risklab" opts={{ focus: "tab:rating" }}>rate it in Risk Lab</NavLink>.</>}</span>} />
      )}

      {st === "DRAFT" ? <SectionsEditor n={n} onDone={done} /> : <SectionsView sections={n.sections} />}

      <Card title="Workflow" right={<span className="small muted">server-enforced</span>}>
        <div className="btnrow">
          {st === "DRAFT" && <Button busy={busy} onClick={() => act(() => riskNotes.submit(refId, actor), "Submitted for review")}>Submit for approval</Button>}
          {st === "SUBMITTED" && (
            <GateButton allowed={!authorGate} reason={authorGate} busy={busy}
              onClick={() => act(() => riskNotes.review(refId, actor), "Marked reviewed",
                { title: `Mark ${refId} reviewed?`, body: "You record that you reviewed this independent risk note.", confirmLabel: "Mark reviewed" })}>
              Mark reviewed
            </GateButton>
          )}
          {st === "REVIEWED" && (
            <GateButton allowed={!authorGate} reason={authorGate} busy={busy}
              onClick={() => act((i) => riskNotes.approve(refId, String(i?.note ?? "").trim() || undefined, actor), "Approved",
                { title: `Approve ${refId}?`, body: "Approving records the risk function's opinion. It changes no figure.", confirmLabel: "Approve",
                  fields: [{ name: "note", label: "Approval note (optional)", kind: "textarea" }] })}>
              Approve
            </GateButton>
          )}
          {(st === "SUBMITTED" || st === "REVIEWED") && !authorGate && (
            <Button kind="danger" busy={busy}
              onClick={() => act((i) => riskNotes.reject(refId, String(i?.reason ?? "").trim(), actor), "Rejected",
                { title: `Reject ${refId}?`, tone: "danger", confirmLabel: "Reject",
                  fields: [{ name: "reason", label: "Rejection reason", kind: "textarea", required: true }] })}>
              Reject
            </Button>
          )}
          {(st === "DRAFT" || st === "SUBMITTED" || st === "REVIEWED") && (
            <Button kind="ghost" busy={busy}
              onClick={() => act((i) => riskNotes.reassign(refId, String(i?.toActor ?? "").trim(), actor), "Reassigned",
                { title: `Reassign ${refId}?`, confirmLabel: "Reassign",
                  fields: [{ name: "toActor", label: "Reassign to (user name)", required: true, placeholder: "the colleague's sign-in name" }] })}>
              Reassign
            </Button>
          )}
          {st === "APPROVED" && (
            <Button kind="danger" busy={busy}
              onClick={() => act((i) => riskNotes.reverse(refId, String(i?.reason ?? "").trim(), actor), "Reversed",
                { title: `Reverse ${refId}?`, tone: "danger", confirmLabel: "Reverse",
                  body: "This records a reversal of the approved opinion. It changes no figure.",
                  fields: [{ name: "reason", label: "Reversal reason", kind: "textarea", required: true }] })}>
              Reverse
            </Button>
          )}
        </div>
        {refusal && <div className="mt-8"><RefusalNotice message={refusal} /></div>}
        {sameActor(actor, n.author) && (st === "SUBMITTED" || st === "REVIEWED") && (
          <div className="small muted mt-8">Reject is also reserved for a human other than the author.</div>
        )}
        <div className="row mt-12">
          <span className="small muted">The opinion carries into:</span>
          <NavLink to="creditproposal" kind="chip" deal={n.subjectRef}>Credit Proposal</NavLink>
          <NavLink to="committee" kind="chip" deal={n.subjectRef}>Committee Room</NavLink>
        </div>
      </Card>
    </div>
  );
}

function SectionsEditor({ n, onDone }: { n: any; onDone: () => void }) {
  const { actor } = useApp();
  const aiOn = useAiCapability("commentary");
  const { run, busy, refusal } = useAction();
  const [sections, setSections] = useState<Record<string, string>>(
    () => Object.fromEntries(SECTIONS.map((s) => [s.key, String(n.sections?.[s.key] ?? "")])));
  const [action, setAction] = useState<string>(n.recommendedAction ?? "");
  const [aiDraft, setAiDraft] = useState(false);

  const save = () => run(
    () => riskNotes.updateSections(n.riskNoteRef, { sections, aiDraft: aiOn && aiDraft, recommendedAction: action || undefined }, actor),
    {
      success: aiOn && aiDraft
        ? "Sections saved. Model drafting was requested for blank sections — the response does not state which, if any, a model filled."
        : "Sections saved",
      onDone: (updated: any) => {
        setSections(Object.fromEntries(SECTIONS.map((s) => [s.key, String(updated?.sections?.[s.key] ?? "")])));
        setAiDraft(false);
        onDone();
      },
    },
  );

  return (
    <Card title="Author sections"
      sub="Draft the narrative while the note is a DRAFT. The optional model draft fills only blank sections and never overwrites your text."
      right={<ProvenanceBadge />}>
      {SECTIONS.map((s) => (
        <Field key={s.key} label={s.label} hint={s.hint}>
          <textarea rows={3} value={sections[s.key]} placeholder={`Author the ${s.label.toLowerCase()}…`}
            onChange={(e) => setSections((m) => ({ ...m, [s.key]: e.target.value }))} />
        </Field>
      ))}
      <div className="form-grid">
        <Field label="Recommended action">
          <Select value={action} onChange={setAction} placeholder="— not set —" autoSingle={false} options={ACTION_OPTIONS} />
        </Field>
      </div>
      {aiOn ? (
        <label className="row gap-6 mb-8">
          {/* Width override only: the global input rule stretches a checkbox to 100% (foundation follow-up: a .w-auto utility). */}
          <input type="checkbox" style={{ width: "auto" }} checked={aiDraft} onChange={(e) => setAiDraft(e.target.checked)} />
          <span>Ask the model to draft blank sections <Badge kind="info">OPTIONAL · ADVISORY</Badge></span>
        </label>
      ) : (
        <div className="small muted mb-8">{AI_OFF}. <NavLink to="governance" opts={{ focus: "capability:commentary" }}>AI Governance</NavLink></div>
      )}
      <div className="btnrow"><Button busy={busy} onClick={save}>Save sections</Button></div>
      {refusal && <div className="mt-8"><RefusalNotice message={refusal} /></div>}
    </Card>
  );
}

function SectionsView({ sections }: { sections?: Record<string, any> }) {
  const present = SECTIONS.filter((s) => sections?.[s.key]);
  return (
    <Card title="Risk note narrative" sub="Read-only once submitted. The API does not state which sections, if any, a model drafted."
      right={<ProvenanceBadge />}>
      {present.length === 0 ? (
        <EmptyState glyph="◲" title="No sections were authored" sub="The note was submitted without narrative sections." />
      ) : (
        <div className="rn-narrative">
          {present.map((s) => (
            <div key={s.key} className="rn-section">
              <h4>{s.label}</h4>
              <p>{String(sections?.[s.key])}</p>
            </div>
          ))}
        </div>
      )}
    </Card>
  );
}
