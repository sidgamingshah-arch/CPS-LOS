import { useState } from "react";
import { copilot } from "./api";
import { useApp } from "./app-context";
import { SCREENS } from "./screens";
import {
  Badge, Button, Field, GovFlow, Notice, NavLink, Panel, ProvenanceBadge, SafetyFlags, SubjectLink, Tabs, humanizeKey,
} from "./ui";
import { readableProse } from "./pages/readable-prose";

const EXAMPLES = [
  // deal-scoped (pick "This deal" with an active deal, or leave the scope on the whole book)
  "Summarise this deal",
  "What's the rating and why?",
  // book-wide / cross-cutting — no deal reference needed
  "Total exposure by sector",
  "Which deals breach covenants?",
  "Show the EWS watchlist",
  "RAROC variance across the book",
  "What's pending approval?",
  "TAT by queue",
  "What does RAROC mean?",
  "Approve this deal",          // demonstrates the refusal guardrail
];

/** One flow wording for Credit Intel everywhere — page and dock (contract §3.6). */
export const CREDIT_INTEL_FLOW = { ai: "CREDIT INTEL ANSWERS", human: "HUMAN ACTS" } as const;

const DEAL_REF = /HLX-\d{4}-[A-Z0-9]+/;

/** A citation's endpoint names a deal → link it; otherwise it stays a plain mono reference. */
function CitationRef({ endpoint }: { endpoint: string }) {
  const m = DEAL_REF.exec(endpoint || "");
  if (m) return <SubjectLink type="Application" id={m[0]} label={endpoint} />;
  return <span className="ref">{endpoint}</span>;
}

/**
 * A citation's `field` — one or more comma-joined response field paths ("totalReportedProvision,byStage",
 * "rating.finalGrade") — as readable chips ("Total reported provision", "By stage", "Rating · Final grade").
 * The raw paths stay in the title, so the exact fields quoted remain checkable.
 */
export function CitationFields({ field }: { field?: string | null }) {
  const parts = String(field ?? "").split(",").map((p) => p.trim()).filter(Boolean);
  if (!parts.length) return <span className="muted">—</span>;
  return (
    <span className="vv-chips" title={parts.join(", ")}>
      {parts.map((p, i) => <span key={`${p}-${i}`} className="badge neutral">{humanizeKey(p)}</span>)}
    </span>
  );
}

/** A suggested action that names a screen becomes a link to it; otherwise plain text. */
function SuggestedAction({ text }: { text: string }) {
  const hit = SCREENS.filter((s) => s.nav).find((s) => text.toLowerCase().includes(s.label.toLowerCase()));
  return (
    <Notice kind="info" title="Suggested next step">
      {text}{hit && <> <NavLink to={hit.key}>{hit.label} →</NavLink></>}
    </Notice>
  );
}

/**
 * The answer's OWN provenance flag (copilot-service CopilotAnswer.llmDrafted: true only when a
 * configured model's rewrite was substituted on that call). A response without the boolean — an
 * older copilot-service — stays undefined, so the badge reads PROVENANCE NOT STATED, never a guess.
 */
export function answerDrafted(a: any): boolean | undefined {
  return typeof a?.llmDrafted === "boolean" ? a.llmDrafted : undefined;
}

/**
 * Credit Intel, the panel form (the dedicated screen and the Deal Workspace embed). Scope follows
 * the active deal through "This deal | Whole book" — there is no free-text reference box. Each
 * answer's chip and the flow's left half follow that answer's own llmDrafted flag (answerDrafted):
 * DETERMINISTIC for the grounded composition, AI only when a model actually rephrased it, and
 * PROVENANCE NOT STATED before any answer or when the API states no flag.
 */
export default function CopilotPanel({ reference, compact }: { reference?: string; compact?: boolean }) {
  const { actor, notify, ref: activeRef } = useApp();
  const dealRef = reference ?? activeRef;
  const [scope, setScope] = useState<"deal" | "book">(dealRef ? "deal" : "book");
  const [q, setQ] = useState(dealRef ? "Summarise this deal" : "");
  const [ans, setAns] = useState<any>(null);
  const [busy, setBusy] = useState(false);
  const scopedRef = scope === "deal" ? dealRef : undefined;
  const drafted = answerDrafted(ans);

  const ask = async (question?: string) => {
    const text = question ?? q;
    if (!text.trim()) return;
    setBusy(true);
    try {
      const a = await copilot.ask({ question: text, reference: scopedRef || undefined }, actor);
      setAns(a);
    } catch (e: any) { notify(e.message, true); } finally { setBusy(false); }
  };

  return (
    <div className="stack copilot-panel">
      <GovFlow ai={CREDIT_INTEL_FLOW.ai} human={CREDIT_INTEL_FLOW.human} modelDrafted={drafted} note="grounded · non-binding" />
      {!reference && (
        <Tabs active={scope} onChange={(k) => setScope(k as "deal" | "book")}
          tabs={[
            { key: "deal", label: dealRef ? <>This deal · <span className="ref">{dealRef}</span></> : "This deal (none active)" },
            { key: "book", label: "Whole book" },
          ]} />
      )}
      {scope === "deal" && !dealRef && (
        <Notice kind="info">No deal is active. Pick one in a deal screen&apos;s Deal picker, or ask about the whole book.</Notice>
      )}
      <Field label="Question">
        <input value={q} onChange={(e) => setQ(e.target.value)} onKeyDown={(e) => e.key === "Enter" && ask()}
          placeholder={scopedRef ? `Ask about ${scopedRef}…` : "Ask about the book, or a deal HLX-2026-…"} />
      </Field>
      <div className="btnrow">
        <Button onClick={() => ask()} busy={busy}>Ask Credit Intel</Button>
        {!compact && EXAMPLES.map((ex) => (
          <Button key={ex} kind="subtle" size="sm" onClick={() => { setQ(ex); ask(ex); }}>{ex}</Button>
        ))}
      </div>

      {ans && (
        <Panel className={ans.refused ? "copilot-answer refused" : "copilot-answer"}
          title={<span className="btnrow">
            <ProvenanceBadge modelDrafted={drafted} aiLabel="AI-REPHRASED · advisory" engineLabel="DETERMINISTIC · grounded" />
            <SafetyFlags safety={ans.promptSafety} />
            {ans.intent && <Badge kind="info">{ans.intent}</Badge>}
            {ans.role && <Badge kind="info">role: {ans.role}</Badge>}
            {ans.refused ? <Badge kind="bad">refused</Badge>
              : ans.grounded ? <Badge kind="ok">grounded</Badge> : <Badge kind="warn">no data</Badge>}
          </span>}>
          <div className="copilot-answer-text">{readableProse(ans.answer)}</div>
          {ans.refusalReason && <Notice kind="gate">{ans.refusalReason}</Notice>}
          {ans.suggestedAction && <SuggestedAction text={ans.suggestedAction} />}
          {ans.citations?.length > 0 && (
            <div className="copilot-cites">
              <small className="muted">Sources:</small>
              <ul>
                {ans.citations.map((c: any, i: number) => (
                  <li key={i}><small><span className="mono">{c.source}</span> <CitationRef endpoint={c.endpoint} /> — <CitationFields field={c.field} /></small></li>
                ))}
              </ul>
            </div>
          )}
          {Array.isArray(ans.scope) && ans.scope.length > 0 && (
            <small className="muted copilot-inscope">In scope for {ans.role}: {ans.scope.join(", ")}</small>
          )}
        </Panel>
      )}
    </div>
  );
}
