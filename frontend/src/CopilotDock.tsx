import { useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { copilot } from "./api";
import { useApp } from "./app-context";
import { Badge, GovFlow, Notice, ProvenanceBadge, SafetyFlags, providerIsLive } from "./ui";
import { CREDIT_INTEL_FLOW, CitationFields, answerDrafted } from "./CopilotPanel";

/**
 * CopilotDock — the persistent, floating chatbot present on EVERY screen.
 *
 * The dedicated Copilot screen (pages/Copilot.tsx → CopilotPanel.tsx) still exists;
 * this is the always-available companion. It is a real chat: history lives entirely
 * client-side (the /copilot/api/copilot/ask endpoint is stateless), each turn is a
 * fresh grounded call scoped to the active deal + the signed-in actor's role.
 *
 * Governance: strictly advisory / non-binding. It never approves, prices, or books —
 * the answer surfaces the same intent / role / grounded|refused affordances the
 * dedicated panel does, including refusal rationale and a "suggested action" hand-off
 * to the human-gated workflow.
 *
 * Truthful chrome (contract §3.7, critic 20/21): App mounts the dock only while the `copilot`
 * capability is on (the same canOpen gate as the nav entry). The launcher and the dock header
 * wear the AI colour ONLY while a model provider is live (providerIsLive(ctx.llmProvider), the
 * same test as the PageHeader AI lane chip); on provider `none` they are neutral, because no
 * model can be called. Each answer's chip follows that answer's own llmDrafted flag (answerDrafted):
 * DETERMINISTIC for the grounded composition, AI only when a model rephrased it, NOT STATED when the
 * API states no flag.
 */

type Citation = { source: string; endpoint: string; field: string };
type Meta = {
  intent?: string;
  role?: string;
  grounded?: boolean;
  refused?: boolean;
  refusalReason?: string;
  suggestedAction?: string;
  citations?: Citation[];
  scope?: string[];
  /** The answer's own provenance (CopilotAnswer.llmDrafted); undefined when the API states none. */
  llmDrafted?: boolean;
  /** The answer's own AI-safety block (CopilotAnswer.promptSafety, Theme C1–C3); undefined when nothing to report. */
  promptSafety?: Record<string, unknown> | null;
  /** Transport/gateway failure — rendered inline so the chat never appears frozen
   *  (the notify() toast can be occluded by the open dock, which shares its corner). */
  error?: boolean;
};
type Msg = { role: "user" | "assistant"; text: string; meta?: Meta };

/** Quick-prompt chips — a mix of deal-scoped and book-wide (Credit Intel answers both),
 *  plus a refusal demo. The deal reference stays optional throughout. */
const QUICK_PROMPTS = [
  "Summarise this deal",
  "Total exposure by sector",
  "Which deals breach covenants?",
  "Show the EWS watchlist",
  "RAROC variance across the book",
  "What's pending approval?",
  "Approve this deal", // demonstrates the non-binding refusal guardrail
];

/* tiny localStorage helpers (best-effort; never throw) */
const lsGet = (k: string, fallback: string) => {
  try { return localStorage.getItem(k) ?? fallback; } catch { return fallback; }
};
const lsSet = (k: string, v: string) => { try { localStorage.setItem(k, v); } catch { /* ignore */ } };

function MessageBubble({ msg }: { msg: Msg }) {
  if (msg.role === "user") {
    return <div className="cd-msg user"><div className="cd-bubble">{msg.text}</div></div>;
  }
  const meta = msg.meta || {};
  return (
    <div className="cd-msg assistant">
      <div className={`cd-bubble${meta.refused || meta.error ? " refused" : ""}`}>
        <div className="cd-badges">
          {meta.error ? <Badge kind="bad">error</Badge> : <>
            {/* THIS answer's own llmDrafted flag (copilot-service CopilotAnswer) — never the provider. */}
            <ProvenanceBadge modelDrafted={meta.llmDrafted} aiLabel="AI-REPHRASED · advisory" engineLabel="DETERMINISTIC · grounded" />
            <SafetyFlags safety={meta.promptSafety} />
            {meta.intent && <Badge kind="info">{meta.intent}</Badge>}
            {meta.role && <Badge kind="info">role: {meta.role}</Badge>}
            {meta.refused ? <Badge kind="bad">refused</Badge>
              : meta.grounded ? <Badge kind="ok">grounded</Badge> : <Badge kind="warn">no data</Badge>}
          </>}
        </div>
        <div className="cd-answer">{msg.text}</div>
        {meta.refusalReason && <div className="cd-gate"><Notice kind="gate">{meta.refusalReason}</Notice></div>}
        {meta.suggestedAction && <div className="cd-suggest">→ {meta.suggestedAction}</div>}
        {meta.citations && meta.citations.length > 0 && (
          <div className="cd-cites">
            <small className="muted">Sources:</small>
            <ul>
              {meta.citations.map((c, i) => (
                <li key={i}>
                  <small className="muted"><span className="mono">{c.source}</span> {c.endpoint} — <CitationFields field={c.field} /></small>
                </li>
              ))}
            </ul>
          </div>
        )}
        {meta.scope && meta.scope.length > 0 && (
          <small className="muted cd-inscope">In scope for {meta.role}: {meta.scope.join(", ")}</small>
        )}
      </div>
    </div>
  );
}

/**
 * `launcherSlot`: the top-bar element the launcher renders into (App's .topbar-intel). With a slot the launcher stays
 * in the bar — open or not, as a toggle — and the dock drops from the top right under it; without one (a test
 * harness) it is the floating launcher in the bottom-right corner, as before.
 */
export default function CopilotDock({ reference, launcherSlot }: { reference?: string; launcherSlot?: HTMLElement | null }) {
  const { actor, notify, llmProvider } = useApp();
  const live = providerIsLive(llmProvider);
  const tint = live ? " ai-live" : "";
  const [open, setOpen] = useState(() => lsGet("helix.copilot.dock", "closed") === "open");
  const [q, setQ] = useState("");
  const [busy, setBusy] = useState(false);
  const [messages, setMessages] = useState<Msg[]>([]);
  const bodyRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const fabRef = useRef<HTMLButtonElement>(null);
  // Focus follows the user's own open / minimise (never on a reload that restores an open dock):
  // opening moves focus into the question field (the dock is last in DOM order, so a keyboard user
  // would otherwise tab through the whole page); minimising returns it to the re-mounted launcher.
  const focusMove = useRef<"input" | "fab" | null>(null);
  const openDock = () => { focusMove.current = "input"; setOpen(true); };
  const closeDock = () => { focusMove.current = "fab"; setOpen(false); };
  useEffect(() => {
    const m = focusMove.current;
    focusMove.current = null;
    if (m === "input" && open) inputRef.current?.focus();
    else if (m === "fab" && !open) fabRef.current?.focus();
  }, [open]);

  // Persist open/closed (best-effort) so the dock keeps its state across reloads.
  useEffect(() => { lsSet("helix.copilot.dock", open ? "open" : "closed"); }, [open]);

  // Auto-scroll to the newest turn (and while the typing indicator shows).
  useEffect(() => {
    if (open && bodyRef.current) bodyRef.current.scrollTop = bodyRef.current.scrollHeight;
  }, [messages, busy, open]);

  const ask = async (question?: string) => {
    const text = (question ?? q).trim();
    if (!text || busy) return;
    setMessages((m) => [...m, { role: "user", text }]);
    setQ("");
    setBusy(true);
    try {
      // Grounded on the active deal when one is selected. The endpoint is stateless,
      // so conversation continuity is purely the client-side `messages` array.
      const a = await copilot.ask({ question: text, reference: reference || undefined }, actor);
      const meta: Meta = {
        intent: a?.intent, role: a?.role, grounded: a?.grounded, refused: a?.refused,
        refusalReason: a?.refusalReason, suggestedAction: a?.suggestedAction,
        citations: a?.citations, scope: a?.scope, llmDrafted: answerDrafted(a), promptSafety: a?.promptSafety,
      };
      setMessages((m) => [...m, { role: "assistant", text: a?.answer ?? "", meta }]);
    } catch (e: any) {
      const emsg = e?.message || "Couldn't reach Credit Intel.";
      // Surface inline too — the toast shares the dock's corner and would be hidden.
      setMessages((m) => [...m, { role: "assistant", text: emsg, meta: { error: true } }]);
      notify(emsg, true);
    } finally {
      setBusy(false);
    }
  };

  // In the top bar: the launcher is a toggle that stays put; the dock, when open, hangs under it.
  const inBar = !!launcherSlot;
  const barLauncher = inBar ? createPortal(
    <button ref={fabRef} className={`copilot-fab in-bar${tint}`} aria-label={open ? "Close Credit Intel" : "Open Credit Intel"}
      aria-expanded={open} data-provider={live ? "live" : "none"}
      title={live ? "Credit Intel — grounded, non-binding assistant" : "Credit Intel — grounded, non-binding; no model provider is configured"}
      onClick={() => (open ? closeDock() : openDock())}>
      <span className="copilot-fab-glyph" aria-hidden="true">✦</span>
      <span className="copilot-fab-label">Credit Intel</span>
    </button>, launcherSlot!) : null;

  // Collapsed → the launcher only (in the bar, or the floating one in the bottom-right corner).
  if (!open) {
    if (inBar) return barLauncher;
    return (
      <button ref={fabRef} className={`copilot-fab${tint}`} aria-label="Open Credit Intel" data-provider={live ? "live" : "none"}
        title={live ? "Credit Intel — grounded, non-binding assistant" : "Credit Intel — grounded, non-binding; no model provider is configured"}
        onClick={openDock}>
        <span className="copilot-fab-glyph" aria-hidden="true">✦</span>
        <span className="copilot-fab-label">Credit Intel</span>
      </button>
    );
  }

  return (
    <>
    {barLauncher}
    <div className={`copilot-dock${tint}${inBar ? " from-bar" : ""}`} role="dialog" aria-label="Credit Intel chat" data-provider={live ? "live" : "none"}
      onKeyDown={(e) => {
        // Escape minimises (unless something inside claimed it) and returns focus to the launcher.
        if (e.key === "Escape" && !e.defaultPrevented) { e.preventDefault(); e.stopPropagation(); closeDock(); }
      }}>
      <div className="copilot-dock-head">
        <div className="cd-title">
          <span className="cd-name">CREDIT INTEL</span>
        </div>
        <button className="cd-close" aria-label="Minimise Credit Intel" title="Minimise" onClick={closeDock}>×</button>
      </div>

      <div className="copilot-dock-sub">
        {/* ui-contract: allow govflow-lane — the dock header spans a whole chat whose answers can differ in provenance; each answer carries its own ProvenanceBadge from its llmDrafted flag */}
        <GovFlow ai={CREDIT_INTEL_FLOW.ai} human={CREDIT_INTEL_FLOW.human} note="grounded · non-binding" />
        {reference
          ? <span className="cd-scope">scoped to <b className="mono">{reference}</b></span>
          : <span className="cd-scope muted">no active deal — ask a general question</span>}
      </div>

      <div className="copilot-dock-body" ref={bodyRef}>
        {messages.length === 0 && (
          <div className="cd-empty">
            Ask about a single deal (name an HLX-… reference) <b>or the whole book</b> — total exposure,
            concentration, the EWS watchlist, RAROC variance, pending queues, TAT. Answers are scoped to <b>{actor}</b>,
            grounded in platform data, and never bind credit.
          </div>
        )}
        {messages.map((m, i) => <MessageBubble key={i} msg={m} />)}
        {busy && (
          <div className="cd-msg assistant">
            <div className="cd-bubble typing" aria-label="Credit Intel is thinking"><span /><span /><span /></div>
          </div>
        )}
      </div>

      <div className="copilot-dock-quick">
        {QUICK_PROMPTS.map((p) => (
          <button key={p} className="cd-chip" disabled={busy} onClick={() => ask(p)}>{p}</button>
        ))}
      </div>

      <div className="copilot-dock-input">
        <input
          ref={inputRef}
          value={q}
          onChange={(e) => setQ(e.target.value)}
          onKeyDown={(e) => e.key === "Enter" && ask()}
          placeholder={reference ? `Ask about ${reference}…` : "Ask Credit Intel…"}
          aria-label="Ask Credit Intel"
        />
        <button className="cd-send" aria-label="Send" disabled={busy || !q.trim()} onClick={() => ask()}>
          {busy ? "…" : "↵"}
        </button>
      </div>
    </div>
    </>
  );
}
