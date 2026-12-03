/**
 * Proposal commentary — grounded narrative drafts for credit-proposal sections.
 *
 * The drafter is two-branch: a configured model drafts the prose, otherwise the built-in drafter
 * composes it deterministically from the deal's data (the shipped provider=none default). Each
 * entry states which, from its own `llmDrafted` flag; nothing here asserts a lane for it. The
 * deterministic figure path (rating, capital, ECL, RAROC) is never modified. Every draft is
 * reviewed (CONFIRMED or REJECTED) by a named human who did not draft it before it may be
 * included in a credit proposal.
 */

import { useState } from "react";
import { commentary, fmt, aicam } from "../api";
import { useApp } from "../app-context";
import { sameActor, sodReason } from "../authz";
import {
  Button, Card, EmptyState, ErrorState, FallbackBadge, Field, GateButton, HumanBadge, KeyValue, LoadingState,
  NavLink, Notice, PageHeader, Panel, ProvenanceBadge, RefusalNotice, RequireDeal, RichText, SafetyFlags, Select, StatusChip,
  humanize, useAction, useAiCapability, useAsync, useDeal,
} from "../ui";
import AiCamMemoPanel from "./AiCamMemoPanel";
import { CommentarySources } from "./commentary-sources";

// ── types ──────────────────────────────────────────────────────────────────

type CommentaryStatus = "DRAFT" | "CONFIRMED" | "REJECTED";

interface ProposalCommentary {
  id: number;
  applicationReference: string;
  section: string;
  narrative: string;
  bulletPoints: string[];
  sources: object;
  confidence: number;
  /** Always true: commentary is advisory until confirmed, and even then it is not a figure. */
  advisory: boolean;
  /** The drafter's own record of whether a model drafted this entry. */
  llmDrafted: boolean;
  /** The boundary's AI-safety observation and any stated abstention for this draft (Theme C1–C3). */
  promptSafety?: Record<string, unknown> | null;
  status: CommentaryStatus;
  draftedBy: string;
  editedBy?: string | null;
  reviewedBy?: string;
  reviewedAt?: string;
  reviewNote?: string;
  /** null = built-in drafter; AICAM = AI CAM narrative; BUILT_IN_FALLBACK = labelled offline fallback. */
  source?: string | null;
  memoId?: number | null;
}

// ── constants ──────────────────────────────────────────────────────────────

const SECTIONS = [
  "industry_outlook",
  "management_quality",
  "financial_commentary",
  "structure_commentary",
  "risk_commentary",
] as const;

const CAPABILITY = "commentary"; // CAPABILITY_CONTROLS "commentary.draft"
const RULE = "REVIEWER ≠ DRAFTER";

// ── one commentary entry ────────────────────────────────────────────────────

function CommentaryEntry({ entry, onReload }: { entry: ProposalCommentary; onReload: () => void }) {
  const { actor } = useApp();
  const { deal } = useDeal();
  const { run, busy, refusal, refusalKind } = useAction();
  const [editing, setEditing] = useState(false);
  const [text, setText] = useState(entry.narrative);
  const fallback = entry.source === "BUILT_IN_FALLBACK";
  const sod = sodReason(actor, { maker: entry.draftedBy, checker: fallback ? entry.editedBy : null, rule: RULE, makerRole: "drafter" });
  const canReview = !sameActor(actor, entry.draftedBy) && !(fallback && sameActor(actor, entry.editedBy));
  // A fallback draft is reviewed through the AI CAM gate, which also refuses its last editor.
  const review = (approve: boolean, note?: string) => (fallback
    ? aicam.reviewNarrative(entry.id, approve, note, actor)
    : commentary.review(entry.id, { approve, note }, actor));

  return (
    <Panel
      title={<span className="row">
        <StatusChip status={entry.status} />
        {fallback ? <FallbackBadge /> : <ProvenanceBadge modelDrafted={entry.llmDrafted} aiLabel="AI · ADVISORY" engineLabel="DETERMINISTIC · ADVISORY" />}
        <SafetyFlags safety={entry.promptSafety} />
      </span>}
      right={<span className="muted small">drafted by <span className="ref">{entry.draftedBy}</span></span>}>
      <div className="stack">
        {editing ? (
          <div className="stack">
            <RichText rows={6} value={text} onChange={setText} ariaLabel="Edit narrative" />
            <div className="row">
              <Button size="sm" busy={busy} disabled={!text.trim()}
                onClick={() => run(() => commentary.edit(entry.id, { narrative: text }, actor), {
                  success: "Narrative updated", reload: onReload, onDone: () => setEditing(false),
                })}>Save</Button>
              <Button size="sm" kind="ghost" onClick={() => { setText(entry.narrative); setEditing(false); }}>Cancel</Button>
            </div>
          </div>
        ) : (
          <div>{entry.narrative}</div>
        )}
        {entry.bulletPoints && entry.bulletPoints.length > 0 && (
          <ul className="mb-0 small">{entry.bulletPoints.map((bp, i) => <li key={i}>{bp}</li>)}</ul>
        )}
        <KeyValue items={[["Confidence", fmt.pct(entry.confidence, 0)]]} />
        <details open>
          <summary className="muted small">Sources</summary>
          <CommentarySources sources={entry.sources} ccy={deal?.currency ?? undefined} empty="No sources cited for this draft." />
        </details>

        {entry.status === "DRAFT" && !editing && (
          <div className="row">
            <Button size="sm" kind="ghost" onClick={() => { setText(entry.narrative); setEditing(true); }}>Edit</Button>
            <GateButton size="sm" allowed={canReview} reason={sod} busy={busy}
              onClick={() => run((i) => review(true, String(i?.note ?? "").trim() || undefined), {
                confirm: { title: `Confirm ${humanize(entry.section)}`, confirmLabel: "Confirm",
                  body: "Only confirmed commentary reaches the credit proposal. It changes no figure.",
                  fields: [{ name: "note", label: "Note (optional)", kind: "textarea" }] },
                success: "Commentary confirmed", reload: onReload,
              })}>Confirm</GateButton>
            <GateButton size="sm" kind="danger" allowed={canReview} reason={sod} busy={busy}
              onClick={() => run((i) => review(false, String(i?.reason ?? "").trim()), {
                confirm: { title: `Reject ${humanize(entry.section)}`, confirmLabel: "Reject", tone: "danger",
                  fields: [{ name: "reason", label: "Reason", kind: "textarea", required: true }] },
                success: "Commentary rejected", reload: onReload,
              })}>Reject</GateButton>
          </div>
        )}
        {refusal && <RefusalNotice message={refusal} rule={refusalKind === "sod" ? RULE : undefined} kind={refusalKind ?? undefined} />}

        {(entry.status === "CONFIRMED" || entry.status === "REJECTED") && entry.reviewedBy && (
          <span className="muted small">
            reviewed by {entry.reviewedBy}
            {entry.reviewedAt ? ` · ${fmt.dateTime(entry.reviewedAt)}` : ""}
            {entry.reviewNote ? ` · “${entry.reviewNote}”` : ""}
          </span>
        )}
      </div>
    </Panel>
  );
}

// ── reusable commentary panel (deal-scoped) ─────────────────────────────────
// Hosted inside a Card by Credit Proposal and Proposal Commentary, so it renders Panels only.

export function CommentaryPanel({ selectedRef }: { selectedRef: string }) {
  const { actor } = useApp();
  const aiOn = useAiCapability(CAPABILITY);
  const entries = useAsync<ProposalCommentary[]>(
    () => (selectedRef ? (commentary.list(selectedRef) as Promise<ProposalCommentary[]>) : Promise.resolve([])),
    [selectedRef],
  );
  const { run, busy, refusal, refusalKind } = useAction();
  const [draftSection, setDraftSection] = useState<string>(SECTIONS[0]);
  const [draftHint, setDraftHint] = useState<string>("");

  // The built-in drafter's rows (and its labelled fallback rows); AI CAM rows live in its own panel.
  const own = (entries.data ?? []).filter((e) => e.source !== "AICAM");
  const grouped: Record<string, ProposalCommentary[]> = {};
  for (const e of own) (grouped[e.section] ??= []).push(e);
  const sectionKeys = [...SECTIONS.filter((s) => grouped[s]), ...Object.keys(grouped).filter((s) => !(SECTIONS as readonly string[]).includes(s))];

  if (!selectedRef) {
    return <EmptyState glyph="✎" title="Pick a deal to draft proposal commentary" sub="Choose a deal in the Deal picker above." />;
  }

  return (
    <div className="stack">
      <Panel title="Draft a section">
        {aiOn ? (
          <>
            <div className="form-grid">
              <Field label="Section">
                <Select value={draftSection} onChange={setDraftSection}
                  options={SECTIONS.map((s) => ({ code: s, label: humanize(s) }))} />
              </Field>
              <Field label="Hint (optional)" hint="Stored as markdown; no HTML is ever rendered.">
                <RichText rows={3} value={draftHint} onChange={setDraftHint} ariaLabel="Drafting hint"
                  placeholder="E.g. focus on leverage trend and covenant headroom" />
              </Field>
            </div>
            <div className="row">
              <Button busy={busy} onClick={() => run(
                () => commentary.draft(selectedRef, { section: draftSection, hint: draftHint.trim() || undefined }, actor),
                { success: "Commentary drafted — a reviewer confirms it below", reload: entries.reload, onDone: () => setDraftHint("") },
              )}>Draft commentary</Button>
              <span className="muted small">
                The built-in drafter composes the section from this deal's data; a configured model may draft it instead. Each entry states which.
              </span>
            </div>
          </>
        ) : (
          <Notice kind="info">
            AI capability {CAPABILITY} is switched off — <NavLink to="governance" opts={{ focus: `capability:${CAPABILITY}` }}>see AI Governance</NavLink>.
            Existing drafts below can still be confirmed or rejected.
          </Notice>
        )}
        {refusal && <RefusalNotice message={refusal} kind={refusalKind ?? undefined} />}
      </Panel>

      {entries.loading && !entries.data ? <LoadingState label="Loading commentary" />
        : entries.error ? <ErrorState what="proposal commentary" error={entries.error} status={entries.errorStatus} onRetry={entries.reload} />
        : own.length === 0 ? (
          <EmptyState glyph="✎" title="No commentary on this deal yet"
            sub="Draft the first section above. Drafts stay advisory until a reviewer who did not draft them confirms them." />
        ) : sectionKeys.map((section) => (
          <Panel key={section} title={humanize(section)} right={<HumanBadge label={`SoD · ${RULE}`} />}>
            <div className="grid cols-2">
              {(grouped[section] ?? []).map((entry) => <CommentaryEntry key={entry.id} entry={entry} onReload={entries.reload} />)}
            </div>
          </Panel>
        ))}
    </div>
  );
}

/** The built-in drafter's card (contract §4.4). Proposal Commentary is its one host (§4.1). */
function FallbackCommentaryCard({ selectedRef }: { selectedRef: string }) {
  return (
    <Card title="Advisory commentary · built-in drafter (offline fallback)"
      sub="Grounded narrative per section, confirmed by a named human who did not draft it. Confirmed commentary is woven into the generated proposal; each entry states whether a model drafted it."
      right={<HumanBadge label="HUMAN CONFIRMS" />}>
      <CommentaryPanel selectedRef={selectedRef} />
    </Card>
  );
}

// ── main page ───────────────────────────────────────────────────────────────

export default function Commentary() {
  return (
    <div className="grid">
      <PageHeader context="deal" lanes={["ai", "human", "det"]} aiCapability={CAPABILITY}
        actions={<>
          <NavLink to="creditproposal" kind="chip">Credit Proposal →</NavLink>
          <NavLink to="committee" kind="chip">Committee Room →</NavLink>
        </>} />
      <RequireDeal title="Pick a deal to draft proposal commentary">
        {(ref) => (
          <>
            {/* AI CAM is the primary narrative path; the built-in drafter below is the fallback. */}
            <AiCamMemoPanel refId={ref} />
            <FallbackCommentaryCard selectedRef={ref} />
          </>
        )}
      </RequireDeal>
    </div>
  );
}
