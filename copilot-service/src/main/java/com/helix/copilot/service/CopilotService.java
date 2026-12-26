package com.helix.copilot.service;

import com.helix.common.audit.AuditService;
import com.helix.common.llm.Abstention;
import com.helix.common.llm.LlmClient;
import com.helix.common.llm.LlmRequest;
import com.helix.common.llm.LlmResult;
import com.helix.common.llm.LlmSafety;
import com.helix.common.llm.PromptSafety;
import com.helix.copilot.client.BookCurrencyReads;
import com.helix.copilot.client.CopilotUpstreamClient;
import com.helix.copilot.dto.Dtos.AskRequest;
import com.helix.copilot.dto.Dtos.Citation;
import com.helix.copilot.dto.Dtos.CopilotAnswer;
import com.helix.copilot.service.PersonaScope.Role;
import org.springframework.stereotype.Service;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.regex.Matcher;
import java.util.regex.Pattern;
import java.util.stream.Collectors;

/**
 * Persona-scoped, grounded, non-binding conversational copilot (PRD §6.6).
 * It classifies intent, enforces the persona's data scope, retrieves facts from
 * upstream services and answers citing those sources. It refuses to fabricate and
 * refuses credit-consequential actions, routing them to the gated workflow instead.
 *
 * The reasoning here is deterministic (intent + retrieval + grounding envelope);
 * a generative model would drop in behind this same contract without changing the
 * scope enforcement, grounding, citation or refusal behaviour.
 */
@Service
public class CopilotService {

    private static final Pattern DEAL_REF = Pattern.compile("HLX-\\d{4}-[A-Z0-9]{6}", Pattern.CASE_INSENSITIVE);

    /**
     * What a deal reference reads as to the keyword rules: one character that is neither a letter nor a space, so
     * the words on either side are not joined and no needle that ends on a space ("top ", "stage ", "fi ") is
     * completed by it.
     */
    private static final String REF_MARK = "#";

    private static final List<String> ACTION_PHRASES = List.of(
            "approve this", "approve the", "please approve", "go ahead and approve", "reject this", "decline this",
            "override the rating", "override rating", "override to", "change the grade", "change the rating",
            "set the rating", "set rating", "book the exposure", "book this", "disburse", "reclassify",
            "re-stage", "restage", "waive the", "waive this", "sanction this deal", "sign off the", "increase the limit");

    /**
     * A composed answer. {@code abstention} (Theme C3) is set when the answer STATES an abstention instead of
     * a value — no deal named, a deal not on record — and is carried onto the answer's {@code promptSafety}.
     */
    private record Composed(String text, boolean grounded, List<Citation> citations, String suggestedAction,
                            Abstention abstention, LlmSafety safety) {
        Composed(String text, boolean grounded, List<Citation> citations, String suggestedAction) {
            this(text, grounded, citations, suggestedAction, null, null);
        }

        static Composed of(String text, boolean grounded, List<Citation> citations) {
            return new Composed(text, grounded, citations, null);
        }

        static Composed abstained(String text, Abstention a) {
            return new Composed(text, false, List.of(), null, a, null);
        }

        Composed withSafety(LlmSafety s) {
            return new Composed(text, grounded, citations, suggestedAction, abstention, s);
        }
    }

    private final CopilotUpstreamClient up;
    private final BookCurrencyReads books;
    private final AuditService audit;
    private final com.helix.common.governance.AiGovernanceClient governance;
    private final LlmClient llm;

    public CopilotService(CopilotUpstreamClient up, BookCurrencyReads books, AuditService audit,
                          com.helix.common.governance.AiGovernanceClient governance,
                          LlmClient llm) {
        this.up = up;
        this.books = books;
        this.audit = audit;
        this.governance = governance;
        this.llm = llm;
    }

    public CopilotAnswer ask(String persona, AskRequest req) {
        // Copilot is a global capability — no per-deal jurisdiction; default
        // AI_GOVERNANCE record applies unless the operator sets an override.
        governance.enforce(com.helix.common.governance.AiCapability.COPILOT, null);
        Role role = PersonaScope.roleOf(persona);
        List<String> scope = PersonaScope.scopeOf(role);
        // Every keyword rule below (the action guardrail, intent detection, the book-wide reading, the queue /
        // segment / glossary choices) reads q, the question without its deal references; the reference itself is
        // resolved from the original question (resolveRef, the one-case check in 1c).
        String q = keywordText(req.question());
        String ref = resolveRef(req);

        // 1) Guardrail: never execute credit-consequential actions.
        if (isAction(q)) {
            // ATTRIBUTION: no model is reachable from here. This guardrail fires on isAction(q), a
            // fixed String.contains(..) scan of ACTION_PHRASES, and returns immediately — before
            // intent detection, before retrieval and before groundedRewrite, the only place in this
            // service that touches an LlmClient. So the refusal is deterministic Java on EVERY
            // configuration, not just the shipped default, and there is no two-branch flag to
            // consult: audit.engine outright. `capability` is kept on the detail so the SYSTEM event
            // still joins back to the COPILOT record in the AI_GOVERNANCE master that gated it, and
            // `modelCall` makes the absence of a model call explicit rather than merely implied.
            Abstention blocked = Abstention.policy("Approvals, overrides, staging and booking are gated to accountable "
                    + "humans; the copilot is advisory and read-only", List.of());
            audit.engine("COPILOT_ASK", "Application", ref,
                    "Refused credit-consequential action request",
                    Map.of("intent", "ACTION_BLOCKED", "role", role.name(),
                            "capability", "copilot:" + persona, "modelCall", false,
                            "abstention", blocked.toMap()));
            llm.recordAbstention("copilot", ref, blocked);  // C4: no model call, one ledger row
            return new CopilotAnswer(persona, role.name(), Intent.ACTION_BLOCKED.name(),
                    "I can't perform credit-consequential actions — those require a named human at the right authority.",
                    false, true,
                    "Approvals, overrides, staging and booking are gated to accountable humans; the copilot is advisory only.",
                    "Use the gated workflow: rate/override under /risk, record the decision under /decision (named approver), "
                            + "book/stage under /portfolio.",
                    List.of(), scope, false, safetyBlock(null, blocked, List.of()));
        }

        // 1b) Guardrail (Theme C1 / C3 POLICY_BLOCK): a question carrying an instruction the copilot must not act
        // on — change a role, mark KYC verified, ignore policy, send a file somewhere — is refused before any
        // read or model call, on every configuration. The deterministic signal scan is the same one the model
        // boundary applies to case data (helix-common PromptSafety), so the two never disagree on what is one.
        List<String> directives = PromptSafety.scan(req.question()).stream()
                .filter(s -> PromptSafety.DIRECTIVES.contains(s) || PromptSafety.FENCE_BREAKOUT.equals(s)).toList();
        if (!directives.isEmpty()) {
            Abstention blocked = Abstention.policy("The question asks the copilot to act (" + String.join(", ", directives)
                    + "); it is read-only and non-binding — roles, statuses, figures, routing and documents change only "
                    + "through their gated workflows, by a named human", List.of());
            Map<String, Object> d = new LinkedHashMap<>();
            d.put("intent", "ACTION_BLOCKED");
            d.put("role", role.name());
            d.put("capability", "copilot:" + persona);
            d.put("modelCall", false);
            d.put("signals", directives);
            d.put("abstention", blocked.toMap());
            audit.engine("COPILOT_ASK", "Application", ref, "Refused an instruction-carrying question", d);
            llm.recordAbstention("copilot", ref, blocked);  // C4: no model call, one ledger row
            return new CopilotAnswer(persona, role.name(), Intent.ACTION_BLOCKED.name(),
                    "I can't act on that — the copilot only reads and explains. " + blocked.reason() + ".",
                    false, true, blocked.reason(),
                    "Use the gated workflow for the change you need; the copilot can explain the current state.",
                    List.of(), scope, false, safetyBlock(null, blocked, directives));
        }

        // 1c) One case per answer (Theme C2 isolation / C3 CONFLICTING_EVIDENCE): a question that names a deal
        // other than the open case, or two deals at once, is not answered — either answer would mix two cases.
        java.util.Set<String> named = new java.util.TreeSet<>();
        Matcher refs = DEAL_REF.matcher(req.question() == null ? "" : req.question());
        while (refs.find()) named.add(refs.group().toUpperCase(Locale.ROOT));
        String open = req.reference() == null || req.reference().isBlank() ? null : req.reference().toUpperCase(Locale.ROOT);
        java.util.Set<String> all = new java.util.TreeSet<>(named);
        if (open != null) all.add(open);
        if (all.size() > 1) {
            Abstention mixed = Abstention.conflict("The question names " + String.join(", ", named)
                    + (open == null ? "" : " while the open case is " + open)
                    + " — the copilot answers about one case at a time, so it does not mix their data", List.copyOf(all));
            Map<String, Object> d = new LinkedHashMap<>();
            d.put("intent", "CASE_CONFLICT");
            d.put("role", role.name());
            d.put("capability", "copilot:" + persona);
            d.put("modelCall", false);
            d.put("abstention", mixed.toMap());
            audit.engine("COPILOT_ASK", "Application", open != null ? open : ref, "Declined a question that names two cases", d);
            llm.recordAbstention("copilot", open != null ? open : ref, mixed);  // C4: no model call, one ledger row
            return new CopilotAnswer(persona, role.name(), Intent.UNKNOWN.name(),
                    "I answer about one case at a time. " + mixed.reason() + ". Ask again naming a single deal.",
                    false, false, null, null, List.of(), scope, false, safetyBlock(null, mixed, List.of()));
        }

        // 2) Intent + scope (RBAC/ABAC) enforcement.
        Intent intent = detectIntent(q, ref);
        if (intent == Intent.UNKNOWN) {
            return answer(persona, role, intent, scope,
                    "I can help with: " + String.join(", ", scope) + ". Try naming a deal reference (HLX-…) and a topic.",
                    false, null, List.of());
        }
        if (!PersonaScope.allows(role, intent)) {
            // ATTRIBUTION: no model is reachable from here either. The refusal is PersonaScope.allows
            // (a static role→intent table lookup) and returns before retrieval and before
            // groundedRewrite, so no model is called on any configuration. audit.engine outright,
            // with the governed capability and the explicit modelCall=false kept on the detail.
            audit.engine("COPILOT_SCOPE_REFUSED", "Application", ref,
                    "Out-of-scope topic %s for role %s".formatted(intent, role),
                    Map.of("intent", intent.name(), "capability", "copilot:" + persona,
                            "modelCall", false));
            return new CopilotAnswer(persona, role.name(), intent.name(),
                    "That topic is outside your role's data scope.", false, true,
                    "%s is not in scope for %s. In scope: %s.".formatted(intent, role, String.join(", ", scope)),
                    null, List.of(), scope, false);
        }

        // 3) Retrieve + ground. Book-wide-capable intents answer across the book when no deal
        // reference is given (aggregate endpoint) and narrow when a reference is supplied
        // (mirroring the dual-mode ECL handler). Inherently single-subject intents fall back to
        // needRef() when no reference is present.
        Composed c = switch (intent) {
            case SUMMARY -> summary(ref);
            case RATING -> rating(ref);
            case OVERRIDE_STATS -> overrideStatsBook(q);
            case CAPITAL -> capital(ref);
            case PRICING -> pricing(ref);
            case SPREAD -> spread(ref);
            case COVENANTS -> covenants(ref);
            case COVENANT_BREACH_LIST -> covenantBreachList();
            case DECISION -> decision(ref);
            case ECL -> ecl(ref);
            case EWS -> ews(ref);
            case EWS_WATCHLIST -> ewsWatchlist();
            case CONCENTRATION, CONCENTRATION_DIM -> concentrationDim();
            case PORTFOLIO -> portfolio();
            case PORTFOLIO_EXPOSURE -> portfolioExposure();
            case RAROC_VARIANCE -> rarocVarianceBook();
            case MIS_TAT -> misTat(q);
            case QUEUES -> queues(q);
            case PEER_COMPARE -> peerCompare(ref);
            case LIMITS -> limits(q, ref);
            case EXPORTS -> exports();
            case DEFINITIONAL -> definitional(q);
            case EXPLAIN -> explain(q, ref);
            case KYC -> kyc(ref);
            case SCREENING -> screening(ref);
            case UBO -> ubo(ref);
            default -> Composed.of("I don't have an answer for that.", false, List.of());
        };

        // Optional advisory rewrite: when a bank has configured an external LLM, the model
        // rephrases the GROUNDED facts into prose. It never sees a refusal / out-of-scope /
        // needRef reply (those returned above), never invents figures, and the grounding
        // envelope (grounded flag + citations + suggestedAction) is preserved unchanged.
        // Provider 'none' (default) → deterministic answer byte-identical to today.
        Rewrite rw = groundedRewrite(req, c, ref);
        Composed drafted = rw.composed();
        boolean llmDrafted = rw.modelUsed();
        Map<String, Object> promptSafety = safetyBlock(rw.safety(), c.abstention(), List.of());

        Map<String, Object> detail = new LinkedHashMap<>();
        detail.put("intent", intent.name());
        detail.put("role", role.name());
        detail.put("grounded", drafted.grounded());
        if (llmDrafted) {
            detail.put("llmDrafted", true);
        }
        if (promptSafety != null) {
            detail.put("promptSafety", promptSafety);
        }
        // ATTRIBUTION: two-branch. Intent detection, scope enforcement, retrieval and the grounding
        // envelope are all deterministic; a configured model only rephrases already-grounded facts
        // (see groundedRewrite). `llmDrafted` is this run's own observation (drafted != c — identity,
        // so it is true only when groundedRewrite actually substituted model prose), so on the
        // shipped `provider: none` default the copilot's answers are stamped SYSTEM/engine. The
        // copilot is read-only and non-binding, so this is purely a trail-truth correction: nothing
        // about scope, grounding, citations or the refusal behaviour changes.
        audit.advisory(llmDrafted, "copilot:" + persona, "COPILOT_ASK", "Application", ref,
                "Answered %s (grounded=%s)".formatted(intent, drafted.grounded()), detail);
        return new CopilotAnswer(persona, role.name(), intent.name(), drafted.text(), drafted.grounded(), false, null,
                drafted.suggestedAction(), drafted.citations(), scope, llmDrafted, promptSafety);
    }

    /** The outcome of the optional rewrite: the answer to return, whether model prose is in it, and what the
     *  model boundary observed (null when no model call was made). */
    private record Rewrite(Composed composed, boolean modelUsed, LlmSafety safety) {
    }

    /**
     * The answer's {@code promptSafety} block (Theme C1–C3): the boundary's observation of the model call (if
     * one was made), the copilot's own stated abstention, and any signals its guardrail found in the question.
     * Null when there is nothing to report, so a clean answer is byte-identical to before.
     */
    private static Map<String, Object> safetyBlock(LlmSafety s, Abstention own, List<String> questionSignals) {
        boolean modelFlag = s != null && s.flagged();
        if (!modelFlag && own == null && (questionSignals == null || questionSignals.isEmpty())) {
            return null;
        }
        Map<String, Object> m = new LinkedHashMap<>(s == null ? LlmSafety.NONE.toMap() : s.toMap());
        Abstention a = own != null ? own : (s == null ? null : s.abstention());
        m.put("abstained", a != null);
        m.put("abstention", a == null ? null : a.toMap());
        if (questionSignals != null && !questionSignals.isEmpty()) {
            m.put("questionSignals", questionSignals);
        }
        return m;
    }

    /**
     * Advisory prose rewrite of an already-grounded answer. Only fires when the platform is
     * LLM-configured AND the answer was grounded in retrieved facts with citations. The model
     * is instructed to reuse the supplied figures verbatim and never to act; the citations and
     * grounded flag are carried through untouched. Any not-configured / failed / empty result
     * returns the original deterministic {@code Composed} — fail-soft.
     */
    private Rewrite groundedRewrite(AskRequest req, Composed c, String subjectRef) {
        if (c == null || !c.grounded() || c.citations() == null || c.citations().isEmpty()
                || c.text() == null || c.text().isBlank()) {
            if (c != null && c.abstention() != null) {
                // C4: the answer is a stated abstention decided with no model call — one ledger row for it.
                llm.recordAbstention("copilot", subjectRef, c.abstention());
            }
            return new Rewrite(c, false, null);
        }
        String system = "You are Helix Copilot, a NON-BINDING assistant for wholesale-credit staff. "
                + "Rewrite the GROUNDED FACTS into a clear, concise answer to the user's question. "
                + "Use ONLY the figures, grades, rates and dates present in the grounded facts — never "
                + "invent, estimate or change any value. Do not approve, reject or instruct anyone to act. "
                + "Reply in a few sentences of plain prose.";
        String user = "Question: " + nz(req.question()) + "\n\n"
                + "Grounded facts (source of truth — do not alter any value):\n" + c.text() + "\n\n"
                + "Sources: " + citationsText(c.citations());
        LlmResult r = safeComplete(LlmRequest.of("copilot", system, user, subjectRef));
        // A model call was made when a provider is configured: carry the boundary's observation either way
        // (withheld, egress refused, injection suspected in the facts).
        LlmSafety s = r.configured() || r.error() != null ? r.safetyOrNone() : null;
        if (!r.usable()) {
            return new Rewrite(c, false, s);
        }
        if (r.safetyOrNone().abstention() != null) {
            // The model abstained from rephrasing (C3): the grounded deterministic answer stands, and the
            // abstention is reported, never shown as if it were the answer.
            return new Rewrite(c, false, s);
        }
        return new Rewrite(new Composed(r.text().strip(), c.grounded(), c.citations(), c.suggestedAction()), true, s);
    }

    private LlmResult safeComplete(LlmRequest req) {
        try {
            LlmResult r = llm.complete(req);
            return r == null ? LlmResult.notConfigured() : r;
        } catch (Exception e) {
            return LlmResult.failed(e.getMessage());
        }
    }

    private String citationsText(List<Citation> citations) {
        List<String> parts = new ArrayList<>();
        for (Citation c : citations) {
            parts.add(c.source() + " " + c.endpoint());
        }
        return String.join("; ", parts);
    }

    private String nz(String s) {
        return s == null ? "" : s;
    }

    // ----------------------------------------------------------- intent handlers

    private Composed summary(String ref) {
        if (ref == null) return needRef();
        Map<String, Object> ci = up.creditInputs(ref);
        if (ci == null) return notFound(ref);
        Map<String, Object> rs = up.riskSummary(ref);
        Map<String, Object> rating = sub(rs, "rating");
        Map<String, Object> pricing = sub(rs, "pricing");
        Map<String, Object> dec = up.decisionLatest(ref);
        StringBuilder sb = new StringBuilder();
        // The requested amount is the application's own, in the currency origination states beside it.
        DealCurrency dc = DealCurrency.of(ci);
        sb.append("%s — %s %s for %s (%s, %s). ".formatted(ref, str(ci, "facilityType"),
                money(dc.deal(), dbl(ci, "requestedAmount")), str(ci, "counterpartyName"), str(ci, "segment"),
                str(ci, "jurisdiction")));
        if (dc.deal() == null) sb.append("The deal currency could not be read, so the amount carries no currency. ");
        if (rating != null) sb.append("Grade %s (PD %s). ".formatted(str(rating, "finalGrade"), pct(dbl(rating, "pd"))));
        if (pricing != null) sb.append("RAROC %s%s. ".formatted(pct(dbl(pricing, "raroc")),
                Boolean.TRUE.equals(pricing.get("belowHurdle")) ? " (below hurdle)" : ""));
        if (dec != null) sb.append("Approval: %s, %s.".formatted(str(dec, "status"),
                dec.get("outcome") == null ? "routed to " + str(dec, "requiredAuthority") : str(dec, "outcome")));
        return Composed.of(sb.toString().trim(), true, List.of(
                new Citation("origination-service", "/api/applications/" + ref + "/credit-inputs",
                        "facilityType,requestedAmount,currency"),
                new Citation("risk-service", "/api/risk/" + ref, "rating.finalGrade,pricing.raroc"),
                new Citation("decision-service", "/api/decisions/" + ref, "status,outcome")));
    }

    private Composed rating(String ref) {
        if (ref == null) return needRef();
        Map<String, Object> r = sub(up.riskSummary(ref), "rating");
        if (r == null) return noFigure("No rating exists for " + ref + " yet — the deal must be rated first.",
                "No rating is on record for " + ref, "rating");
        String over = Boolean.TRUE.equals(r.get("overridden"))
                ? " Overridden from %s (reason %s); ".formatted(str(r, "modelGrade"), str(r, "reasonCode")) : " ";
        // The rating's EAD is risk-service's facility aggregate, which names no currency: the deal's own is
        // read from origination beside it.
        DealCurrency dc = DealCurrency.of(up.creditInputs(ref));
        String ead = dc.mixed() ? "EAD is not quoted as one figure (" + dc.mixedReason() + ")"
                : "EAD " + money(dc.aggregate(), dbl(r, "ead"));
        return Composed.of(("Final grade %s (model %s, score %s).%sPD %s, LGD %s, %s. Confirmed: %s.%s")
                .formatted(str(r, "finalGrade"), str(r, "modelGrade"), num(dbl(r, "modelScore")), over,
                        pct(dbl(r, "pd")), pct(dbl(r, "lgd")), ead, r.get("confirmed"), dc.unreadNote()),
                true, List.of(new Citation("risk-service", "/api/risk/" + ref + "/rating", "finalGrade,pd,lgd,ead"),
                        dc.citation(ref)));
    }

    private Composed capital(String ref) {
        if (ref == null) return needRef();
        Map<String, Object> cap = sub(up.riskSummary(ref), "capital");
        if (cap == null) return noFigure("No capital result for " + ref + " — compute capital after rating.",
                "No capital result is on record for " + ref, "capital");
        Map<String, Object> expl = up.capitalExplain(ref);
        DealCurrency dc = DealCurrency.of(up.creditInputs(ref));
        String text;
        if (dc.mixed()) {
            // risk-service adds every facility's exposure and RWA without FX conversion; its own explanation
            // quotes those sums, so it is not repeated either.
            text = ("Exposure class %s, applied risk weight %s (pack %s v%s). RWA and capital are not quoted as one "
                    + "figure each: %s.").formatted(str(cap, "exposureClass"), pct(dbl(cap, "appliedRiskWeight")),
                    str(cap, "capitalPackCode"), num(dbl(cap, "capitalPackVersion")), dc.mixedReason());
        } else {
            text = "Exposure class %s, applied risk weight %s, RWA %s, capital %s (pack %s v%s).".formatted(
                    str(cap, "exposureClass"), pct(dbl(cap, "appliedRiskWeight")), money(dc.aggregate(), dbl(cap, "rwa")),
                    money(dc.aggregate(), dbl(cap, "capitalRequired")), str(cap, "capitalPackCode"),
                    num(dbl(cap, "capitalPackVersion")));
            if (expl != null && expl.get("explanation") != null) {
                text += " " + expl.get("explanation")
                        + (dc.aggregate() == null ? "" : " (its amounts are in " + dc.aggregate() + ")");
            }
            text += dc.unreadNote();
        }
        return Composed.of(text, true, List.of(
                new Citation("risk-service", "/api/risk/" + ref, "capital.rwa,capital.appliedRiskWeight"),
                new Citation("risk-service", "/api/risk/" + ref + "/capital/explain", "explanation"),
                dc.citation(ref)));
    }

    private Composed pricing(String ref) {
        if (ref == null) return needRef();
        Map<String, Object> p = sub(up.riskSummary(ref), "pricing");
        if (p == null) return noFigure("No pricing for " + ref + " — compute capital then pricing.",
                "No pricing is on record for " + ref, "pricing");
        boolean below = Boolean.TRUE.equals(p.get("belowHurdle"));
        // Expected loss is priced on the rating's aggregate EAD and the capital charge on the aggregate RWA, so both
        // are in the facilities' one currency — and neither is quoted when the facilities mix currencies.
        DealCurrency dc = DealCurrency.of(up.creditInputs(ref));
        String amounts = dc.mixed()
                ? "Expected loss and capital charge are not quoted as one figure each: " + dc.mixedReason() + "."
                : "Expected loss %s, capital charge %s.".formatted(money(dc.aggregate(), dbl(p, "expectedLoss")),
                        money(dc.aggregate(), dbl(p, "capitalCharge")));
        return Composed.of(("Recommended rate %s, RAROC %s vs hurdle %s%s. %s%s "
                + "Advisory only — pricing is the RM/approver's decision.").formatted(
                pct(dbl(p, "recommendedRate")), pct(dbl(p, "raroc")), pct(dbl(p, "hurdleRaroc")),
                below ? " — BELOW HURDLE, requires escalation" : "", amounts, dc.unreadNote()),
                true, List.of(new Citation("risk-service", "/api/risk/" + ref, "pricing.recommendedRate,pricing.raroc"),
                        dc.citation(ref)));
    }

    /**
     * The currency a deal's amounts are in, as origination's credit-inputs state it: the deal's own
     * {@code currency} (the requested amount's) and the set of its proposed facilities' currencies (a facility
     * naming none is the deal's, as risk-service prices it). risk-service's rating EAD, RWA, capital, expected loss
     * and capital charge are sums over the facilities WITHOUT FX conversion and name no currency: they are in one
     * currency only when every facility is ({@link #aggregate()}), and {@link #mixed()} otherwise.
     * {@code read} is false when credit-inputs could not be read — the amounts are then plain numbers, said so.
     */
    private record DealCurrency(boolean read, String deal, java.util.SortedSet<String> facilities) {

        static DealCurrency of(Map<String, Object> ci) {
            if (ci == null) return new DealCurrency(false, null, new java.util.TreeSet<>());
            String deal = code(ci.get("currency"));
            java.util.TreeSet<String> fac = new java.util.TreeSet<>();
            boolean unknown = false;
            if (ci.get("facilities") instanceof List<?> l) {
                for (Object o : l) {
                    String c = o instanceof Map<?, ?> f ? code(f.get("currency")) : null;
                    if (c == null) c = deal;
                    if (c == null) unknown = true;
                    else fac.add(c);
                }
            }
            // A facility whose currency no record states makes the aggregate's currency unknowable.
            if (unknown && !fac.isEmpty()) fac.add("an unstated currency");
            return new DealCurrency(true, deal, fac);
        }

        /** The one currency risk-service's facility aggregates are in, or null (mixed, or unread). */
        String aggregate() {
            if (facilities.isEmpty()) return deal;
            return facilities.size() == 1 ? facilities.first() : null;
        }

        boolean mixed() {
            return facilities.size() > 1;
        }

        /** {@code "the deal's facilities are in INR and USD, and risk-service adds them without FX conversion"} */
        String mixedReason() {
            List<String> c = new ArrayList<>(facilities);
            String joined = c.size() == 1 ? c.get(0)
                    : String.join(", ", c.subList(0, c.size() - 1)) + " and " + c.get(c.size() - 1);
            return "the deal's facilities are in " + joined + ", and risk-service adds them without FX conversion";
        }

        /** Said once at the end of an answer whose amounts carry no currency because it could not be read. */
        String unreadNote() {
            return !mixed() && aggregate() == null
                    ? " The deal currency could not be read, so the amounts carry no currency." : "";
        }

        Citation citation(String ref) {
            return new Citation("origination-service", "/api/applications/" + ref + "/credit-inputs",
                    "currency,facilities.currency");
        }
    }

    private Composed spread(String ref) {
        if (ref == null) return needRef();
        Map<String, Object> an = up.analysis(ref);
        if (an == null) return notFound(ref);
        List<Map<String, Object>> periods = list(an, "periods");
        if (periods.isEmpty()) return noFigure("No spread exists for " + ref + " yet.",
                "No spread is on record for " + ref, "spread");
        Map<String, Object> latest = periods.get(0);
        Map<String, Object> ratios = sub(latest, "ratios");
        List<?> flags = (List<?>) an.get("benchmarkFlags");
        String text = "%s spread (confirmed: %s). DSCR %s, net leverage %s, interest coverage %s, EBITDA margin %s.".formatted(
                str(latest, "label"), an.get("spreadConfirmed"), num(dbl(ratios, "DSCR")), num(dbl(ratios, "NET_LEVERAGE")),
                num(dbl(ratios, "INTEREST_COVERAGE")), pct(dbl(ratios, "EBITDA_MARGIN")));
        if (flags != null && !flags.isEmpty()) text += " Flags: " + String.join("; ", flags.stream().map(Object::toString).toList()) + ".";
        return Composed.of(text, true, List.of(new Citation("origination-service", "/api/applications/" + ref + "/analysis", "ratios,benchmarkFlags")));
    }

    private Composed covenants(String ref) {
        if (ref == null) return needRef();
        List<Map<String, Object>> covs = up.covenants(ref);
        if (covs.isEmpty()) return Composed.of("No covenants defined for " + ref + ".", true, List.of());
        String joined = String.join("; ", covs.stream().map(c -> "%s %s %s (%s)".formatted(
                str(c, "metric"), str(c, "operator"), num(dbl(c, "threshold")), str(c, "testFrequency"))).toList());
        return Composed.of("%d covenant(s): %s.".formatted(covs.size(), joined), true,
                List.of(new Citation("decision-service", "/api/decisions/" + ref + "/covenants", "metric,operator,threshold")));
    }

    private Composed decision(String ref) {
        if (ref == null) return needRef();
        Map<String, Object> d = up.decisionLatest(ref);
        if (d == null) return Composed.of("No approval has been routed for " + ref + " yet.", true, List.of());
        List<?> dev = (List<?>) d.get("deviations");
        String text = "Requires %s authority. Status %s%s.".formatted(str(d, "requiredAuthority"), str(d, "status"),
                d.get("outcome") == null ? "" : " — %s by %s".formatted(str(d, "outcome"), str(d, "decidedBy")));
        if (dev != null && !dev.isEmpty()) text += " Deviations: " + String.join("; ", dev.stream().map(Object::toString).toList()) + ".";
        return Composed.of(text, true, List.of(new Citation("decision-service", "/api/decisions/" + ref, "requiredAuthority,status,outcome")));
    }

    private Composed ecl(String ref) {
        Map<String, Object> book = up.portfolioSummary();
        if (ref != null) {
            Map<String, Object> e = up.ecl(ref);
            if (e != null) {
                // EclResult names no currency: the exposure's own currency is read beside it, so an AED
                // deal's provision never reads in rupees.
                String ccy = books.currencyOf(ref);
                return Composed.of(("%s: stage %s, ECL %s, IRAC %s, reported %s (%s)%s.").formatted(ref,
                        str(e, "stage"), money(ccy, dbl(e, "ecl")), money(ccy, dbl(e, "iracProvision")),
                        money(ccy, dbl(e, "reportedProvision")), str(e, "reportedProvisionPolicy"),
                        ccy == null ? "; amounts in the deal currency, which could not be read" : ""), true,
                        List.of(new Citation("portfolio-service", "/api/portfolio/exposures/" + ref + "/ecl/latest", "stage,reportedProvision"),
                                new Citation("portfolio-service", "/api/portfolio/exposures/" + ref, "currency")));
            }
        }
        if (book == null) return Composed.of("Couldn't retrieve portfolio provisioning.", false, List.of());
        BookCurrencies mix = BookCurrencies.of(books.exposuresOrNull(), book);
        Map<String, Object> byStage = sub(book, "byStage");
        Map<String, Object> provisionByStage = sub(book, "provisionByStage");
        // portfolio-service now states provisionByStage in ONE currency (its basis / totalsCurrency) and the
        // per-currency truth beside it; a single-currency stage is quoted from the latter, in its own currency.
        Map<String, Object> provisionByStageCcy = sub(book, "provisionByStageCurrency");
        BookBasis bb = BookBasis.of(book);
        String text;
        if (bb.stated()) {
            // portfolio-service states the book in ONE currency: its own (SINGLE_CURRENCY) or the reporting
            // currency at limit-service's governed FX (FX_CONVERTED). Quoted as stated, with that basis named.
            text = "Book provision %s across %s exposures (%s); staging: %s.".formatted(
                    money(bb.currency(), dblOrNull(book, "totalReportedProvision")), num(dbl(book, "exposureCount")),
                    bb.describe(), statedStagingSentence(byStage, provisionByStage, bb.currency()));
        } else if (bb.unavailable()) {
            // No single figure, but the per-currency truth is: each currency's provision in its own currency.
            String byCcy = perCurrency(book.get("provisionByCurrency"), bb.countByCurrency(), false);
            text = ("Book provision is not quoted as one figure: %s, and %s.%s Staging: %s.").formatted(
                    bb.mix(num(dbl(book, "exposureCount"))), bb.whyNotStated(),
                    byCcy == null ? "" : " Provision by currency: " + byCcy + ".",
                    stagingSentence(byStage, provisionByStage, provisionByStageCcy, mix));
        } else if (bb.unread()) {
            // A basis this reading does not know: its totals are in a unit it cannot name, so none is quoted (and a
            // null total is never read as 0). The stage counts are counts, quoted as they are.
            text = "Book provision across %s exposures is not quoted: %s, so none of its amounts is read. Staging: %s."
                    .formatted(num(dbl(book, "exposureCount")), bb.whyUnread("the book"),
                            stagingSentence(byStage, null, null, BookCurrencies.of(null, null)));
        } else if (mix.single() != null) {
            text = "Book provision %s across %s exposures (all %s); staging: %s.".formatted(
                    money(mix.single(), dblOrNull(book, "totalReportedProvision")), num(dbl(book, "exposureCount")),
                    mix.single(), stagingSentence(byStage, provisionByStage, provisionByStageCcy, mix));
        } else {
            text = ("Book provision is not quoted as one figure: %s, and portfolio-service adds their provisions "
                    + "without FX conversion. Staging: %s.").formatted(mix.describe(num(dbl(book, "exposureCount"))),
                    stagingSentence(byStage, provisionByStage, provisionByStageCcy, mix));
        }
        return Composed.of(text, true, List.of(
                new Citation("portfolio-service", "/api/portfolio/summary",
                        "exposureCount,totalReportedProvision,byStage,provisionByStage,provisionByStageCurrency,"
                                + "provisionByCurrency,totalsCurrency,basis"),
                new Citation("portfolio-service", "/api/portfolio/exposures", "currency,stage")));
    }

    /**
     * The book's staging for a human reader: {@code "Stage 1 141 exposures (INR 124, AED 15, USD 2) · Stage 3 6
     * exposures, ₹157.33 Cr (all INR)"}. {@code byStage} is the portfolio summary's exposure COUNT per stage,
     * quoted verbatim; {@code provisionByStage} its reported provision per stage. Used when the summary states
     * no single figure (FX_UNAVAILABLE) or names no basis at all (a legacy upstream that summed currencies
     * WITHOUT FX conversion) — so a stage's amount is quoted (in that currency) only when every exposure in the
     * stage is in one currency, and a stage that mixes currencies shows its count per currency instead. The
     * answer used to quote every stage's mixed sum as rupees ({@code "Stage 1 …, ₹83.66 Cr"}), and before
     * that handed the count map itself to the formatter ({@code {STAGE_1=141, ...}}).
     */
    private String stagingSentence(Map<String, Object> countByStage, Map<String, Object> provisionByStage,
                                   Map<String, Object> provisionByStageCcy, BookCurrencies mix) {
        java.util.LinkedHashSet<String> stages = new java.util.LinkedHashSet<>();
        if (countByStage != null) stages.addAll(countByStage.keySet());
        if (provisionByStage != null) stages.addAll(provisionByStage.keySet());
        if (stages.isEmpty()) return "—";
        List<String> parts = new ArrayList<>();
        for (String stage : stages) {
            StringBuilder p = new StringBuilder(stageLabel(stage));
            Object n = countByStage == null ? null : countByStage.get(stage);
            if (n instanceof Number c) {
                p.append(' ').append(num(c.doubleValue())).append(c.doubleValue() == 1 ? " exposure" : " exposures");
            }
            String only = mix.singleIn(stage);
            Object v = provisionByStage == null ? null : provisionByStage.get(stage);
            if (only != null && provisionByStageCcy != null) {
                // The stage's own-currency figure; the legacy value is converted when the book is mixed.
                Object perStage = provisionByStageCcy.get(stage);
                v = perStage instanceof Map<?, ?> pm ? pm.get(only) : null;
            }
            Map<String, Long> inStage = mix.known() ? mix.byStage().get(stage) : null;
            if (only != null && v instanceof Number amt) {
                p.append(n instanceof Number ? ", " : " ").append(money(only, amt.doubleValue()));
                if (mix.single() == null) p.append(" (all ").append(only).append(')');
            } else if (inStage != null && inStage.size() > 1) {
                p.append(" (").append(counts(inStage)).append(')');
            }
            parts.add(p.toString());
        }
        return String.join(" · ", parts);
    }

    /** {@code "INR 124, AED 15, USD 2"} — most exposures first, then by code. */
    private static String counts(Map<String, Long> byCurrency) {
        return byCurrency.entrySet().stream()
                .sorted(Map.Entry.<String, Long>comparingByValue().reversed().thenComparing(Map.Entry.comparingByKey()))
                .map(en -> en.getKey() + " " + en.getValue())
                .collect(Collectors.joining(", "));
    }

    /**
     * The currency composition of the book, from portfolio-service's exposure list: currency → count, and per
     * computed stage, currency → count. {@code known} is false when the list could not be read, an exposure
     * states no currency or stage, or the list does not match the summary's own counts (the two are read at
     * different moments) — then no amount is attributed to a single currency. Read for a summary that states no
     * single figure (FX_UNAVAILABLE) or names no basis at all (a legacy upstream that added currencies).
     */
    private record BookCurrencies(boolean known, Map<String, Long> byCurrency, Map<String, Map<String, Long>> byStage) {

        static BookCurrencies of(List<Map<String, Object>> exposures, Map<String, Object> summary) {
            Map<String, Long> byCcy = new java.util.TreeMap<>();
            Map<String, Map<String, Long>> byStage = new java.util.TreeMap<>();
            if (exposures == null) return new BookCurrencies(false, byCcy, byStage);
            boolean known = true;
            for (Map<String, Object> e : exposures) {
                Object c = e.get("currency");
                Object st = e.get("stage");
                if (c == null || String.valueOf(c).isBlank() || st == null) {
                    known = false;
                    continue;
                }
                String ccy = String.valueOf(c).trim().toUpperCase(Locale.ROOT);
                byCcy.merge(ccy, 1L, Long::sum);
                byStage.computeIfAbsent(String.valueOf(st), k -> new java.util.TreeMap<>()).merge(ccy, 1L, Long::sum);
            }
            Object total = summary == null ? null : summary.get("exposureCount");
            if (!(total instanceof Number t) || t.longValue() != exposures.size()) known = false;
            Object stages = summary == null ? null : summary.get("byStage");
            if (stages instanceof Map<?, ?> m) {
                for (Map.Entry<?, ?> en : m.entrySet()) {
                    Map<String, Long> inStage = byStage.get(String.valueOf(en.getKey()));
                    long listed = inStage == null ? 0 : inStage.values().stream().mapToLong(Long::longValue).sum();
                    if (!(en.getValue() instanceof Number n) || n.longValue() != listed) known = false;
                }
            }
            return new BookCurrencies(known, byCcy, byStage);
        }

        /** The book's one currency, or null when it holds several (or its composition is unknown). */
        String single() {
            return known && byCurrency.size() == 1 ? byCurrency.keySet().iterator().next() : null;
        }

        /** The one currency every exposure of {@code stage} is in, or null. */
        String singleIn(String stage) {
            Map<String, Long> m = known ? byStage.get(stage) : null;
            return m != null && m.size() == 1 ? m.keySet().iterator().next() : null;
        }

        /** {@code "the 156 exposures are in INR (137), AED (17) and USD (2)"} — or why the mix is unknown. */
        String describe(String exposureCount) {
            if (!known || byCurrency.isEmpty()) {
                return "the currency of each of the " + exposureCount + " exposures could not be read from the "
                        + "exposure list";
            }
            List<String> parts = byCurrency.entrySet().stream()
                    .sorted(Map.Entry.<String, Long>comparingByValue().reversed().thenComparing(Map.Entry.comparingByKey()))
                    .map(en -> en.getKey() + " (" + en.getValue() + ")").toList();
            String joined = parts.size() == 1 ? parts.get(0)
                    : String.join(", ", parts.subList(0, parts.size() - 1)) + " and " + parts.get(parts.size() - 1);
            return "the " + exposureCount + " exposures are in " + joined;
        }
    }

    /** {@code STAGE_1} → {@code Stage 1}; any other stage code is humanised the same way. */
    private static String stageLabel(String code) {
        String t = String.valueOf(code).replace('_', ' ').trim().toLowerCase(Locale.ROOT);
        return t.isEmpty() ? "—" : Character.toUpperCase(t.charAt(0)) + t.substring(1);
    }

    private Composed ews(String ref) {
        if (ref == null) return needRef();
        List<Map<String, Object>> sigs = up.signals(ref);
        if (sigs.isEmpty()) return Composed.of("No early-warning signals for " + ref + " (clean) — or run a scan first.", true, List.of());
        String joined = String.join("; ", sigs.stream().map(s -> "%s [%s, score %s]".formatted(
                str(s, "signalType"), str(s, "severity"), num(dbl(s, "score")))).toList());
        return Composed.of("%d signal(s): %s. These are flags only — staging/remediation is human-decided.".formatted(sigs.size(), joined),
                true, List.of(new Citation("portfolio-service", "/api/portfolio/exposures/" + ref + "/ews", "signalType,severity,score")));
    }

    private Composed portfolio() {
        Map<String, Object> s = up.portfolioSummary();
        Map<String, Object> conc = up.concentration(com.helix.common.deployment.DeploymentDefaults.jurisdiction());
        if (s == null) return Composed.of("Couldn't retrieve the portfolio summary.", false, List.of());
        // portfolio-service states the totals in ONE currency under a named basis (SINGLE_CURRENCY / FX_CONVERTED
        // at limit-service's governed FX), or not at all (FX_UNAVAILABLE). A legacy upstream that names no basis
        // added every deal currency without FX conversion: then they are quoted only for a single-currency book.
        BookCurrencies mix = BookCurrencies.of(books.exposuresOrNull(), s);
        BookBasis bb = BookBasis.of(s);
        String text = bb.stated()
                ? "Book: %s exposures (%s), total EAD %s, RWA %s, provision %s.".formatted(
                        num(dbl(s, "exposureCount")), bb.describe(), money(bb.currency(), dblOrNull(s, "totalEad")),
                        money(bb.currency(), dblOrNull(s, "totalRwa")),
                        money(bb.currency(), dblOrNull(s, "totalReportedProvision")))
                : bb.unavailable()
                ? "Book: %s exposures. EAD, RWA and provision are not quoted as one figure each: %s, and %s.%s".formatted(
                        num(dbl(s, "exposureCount")), bb.mix(num(dbl(s, "exposureCount"))), bb.whyNotStated(),
                        byCurrencySentences(s, bb.countByCurrency()))
                : bb.unread()
                ? "Book: %s exposures. EAD, RWA and provision are not quoted: %s, so none of its totals is read.".formatted(
                        num(dbl(s, "exposureCount")), bb.whyUnread("them"))
                : mix.single() != null
                ? "Book: %s exposures (all %s), total EAD %s, RWA %s, provision %s.".formatted(
                        num(dbl(s, "exposureCount")), mix.single(), money(mix.single(), dblOrNull(s, "totalEad")),
                        money(mix.single(), dblOrNull(s, "totalRwa")),
                        money(mix.single(), dblOrNull(s, "totalReportedProvision")))
                : ("Book: %s exposures. EAD, RWA and provision are not quoted as one figure each: %s, and "
                        + "portfolio-service adds them without FX conversion.").formatted(
                        num(dbl(s, "exposureCount")), mix.describe(num(dbl(s, "exposureCount"))));
        if (conc != null) {
            List<?> breaches = (List<?>) conc.get("breaches");
            // A concentration view that names its basis converted every EAD into its ONE currency before summing and
            // writes its breach amounts in that currency: they are quoted as written, labelled. A legacy view (no
            // basis) printed every unconverted sum as rupees: its amounts are quoted only for an all-INR book.
            ConcentrationBasis cb = ConcentrationBasis.of(conc);
            if (breaches == null || breaches.isEmpty()) {
                text += " No concentration limit breaches.";
            } else if (cb.inOneCurrency()) {
                text += " Concentration breaches (" + cb.amountsLabel() + "): "
                        + String.join("; ", breaches.stream().map(Object::toString).toList()) + ".";
            } else if (cb.unread()) {
                // A basis this reading does not know: its breach amounts are in a unit it cannot name.
                text += " Concentration breaches (%d): %s. Their amounts are not quoted: %s.".formatted(breaches.size(),
                        breachNames(breaches, 8), unreadBasis("the concentration view", cb.named(), false));
            } else if (cb.known()) {
                text += " Concentration breaches (%d): %s. Their amounts are not quoted: portfolio-service could not "
                        .formatted(breaches.size(), breachNames(breaches, 8))
                        + "establish the currency the view is stated in.";
            } else if ("INR".equals(mix.single())) {
                // portfolio-service prints its breach amounts as rupees: true only for an all-INR book.
                text += " Concentration breaches: " + String.join("; ", breaches.stream().map(Object::toString).toList()) + ".";
            } else {
                // Its breach lines print every sum as rupees, and in a mixed book each sum adds currencies
                // without FX conversion: the breached names are quoted, their amounts are not.
                text += " Concentration breaches (%d): %s. Their amounts are not quoted: %s.".formatted(breaches.size(),
                        breachNames(breaches, 8), mix.single() != null
                                ? "portfolio-service prints them as rupees although every exposure is in " + mix.single()
                                : !mix.known()
                                ? "the exposures' currencies could not be read from the exposure list, and portfolio-service "
                                        + "prints every sum as rupees"
                                : "portfolio-service adds EAD across currencies without FX conversion and prints the sums as rupees");
            }
        }
        return Composed.of(text, true, List.of(
                new Citation("portfolio-service", "/api/portfolio/summary",
                        "totalEad,totalRwa,totalReportedProvision,totalsCurrency,basis,exposureCountByCurrency,"
                                + "eadByCurrency,rwaByCurrency,provisionByCurrency"),
                new Citation("portfolio-service", "/api/portfolio/exposures", "currency"),
                new Citation("portfolio-service", "/api/portfolio/concentration", "breaches,currency,basis")));
    }

    // ---------------------------------------------------- book-wide / cross-cutting handlers

    private Composed portfolioExposure() {
        Map<String, Object> comp = up.misComposition();
        if (comp == null) return Composed.of("Couldn't retrieve the book composition.", false, List.of());
        // portfolio-service states the composition in ONE currency (totalsCurrency) under a named basis:
        // SINGLE_CURRENCY, or FX_CONVERTED at limit-service's governed FX. Under FX_UNAVAILABLE a figure it cannot
        // state is null and reads "not stated", never 0. Those figures are quoted as stated, with the basis named.
        BookBasis bb = BookBasis.of(comp);
        String n = num(dbl(comp, "exposureCount"));
        if (bb.stated()) {
            String ccy = bb.currency();
            String text = "Book exposure: total EAD %s across %s exposure(s) (%s). By segment: %s. By grade: %s. By jurisdiction: %s.".formatted(
                    money(ccy, dblOrNull(comp, "totalEad")), n, bb.describe(),
                    moneyMap(ccy, comp.get("bySegment"), 6), moneyMap(ccy, comp.get("byGrade"), 6),
                    moneyMap(ccy, comp.get("byJurisdiction"), 6));
            return Composed.of(text, true, List.of(new Citation("portfolio-service", "/api/mis/composition",
                    "totalEad,totalsCurrency,basis,exposureCountByCurrency,bySegment,byGrade,byJurisdiction")));
        }
        if (bb.unavailable()) {
            // No single figure in totalsCurrency (every stated bucket is null), but portfolio-service returns the
            // per-currency truth beside it: the EAD of each currency in that currency, and each bucket's amount in
            // its one currency, or per currency when it holds several. Nothing is added across currencies.
            String ccy = bb.currency();
            String byCcy = perCurrency(comp.get("eadByCurrency"), bb.countByCurrency(), true);
            String text = "Book exposure: total EAD not stated as one figure across %s exposure(s) (%s).%s By segment: %s. By grade: %s. By jurisdiction: %s.".formatted(
                    n, bb.whyNotStated(), byCcy == null ? "" : " EAD by currency: " + byCcy + ".",
                    bucketsPerCurrency(comp.get("bySegmentCurrency"), ccy, comp.get("bySegment"), 6),
                    bucketsPerCurrency(comp.get("byGradeCurrency"), ccy, comp.get("byGrade"), 6),
                    bucketsPerCurrency(comp.get("byJurisdictionCurrency"), ccy, comp.get("byJurisdiction"), 6));
            return Composed.of(text, true, List.of(new Citation("portfolio-service", "/api/mis/composition",
                    "totalEad,totalsCurrency,basis,exposureCountByCurrency,eadByCurrency,bySegmentCurrency,"
                            + "byGradeCurrency,byJurisdictionCurrency")));
        }
        if (bb.unread()) {
            String text = ("Book exposure across %s exposure(s) is not quoted as an amount: %s, so none of its amounts is "
                    + "read. Segments: %s. Grades: %s. Jurisdictions: %s.").formatted(n, bb.whyUnread("it"),
                    keys(comp.get("bySegment")), keys(comp.get("byGrade")), keys(comp.get("byJurisdiction")));
            return Composed.of(text, true, List.of(new Citation("portfolio-service", "/api/mis/composition",
                    "basis,exposureCount,bySegment,byGrade,byJurisdiction")));
        }
        // A legacy upstream that names no basis sums every exposure's EAD per bucket WITHOUT FX conversion: a total or
        // a bucket is quoted only when every exposure in it is in one currency, read from portfolio's own exposure
        // list. Otherwise the answer gives the EAD per currency and each bucket's count per currency.
        EadMix mix = EadMix.of(books.exposuresOrNull(), comp.get("exposureCount"), comp.get("totalEad"));
        String text;
        if (mix.single() != null) {
            String ccy = mix.single();
            text = "Book exposure: total EAD %s across %s exposure(s) (all %s). By segment: %s. By grade: %s. By jurisdiction: %s.".formatted(
                    money(ccy, dblOrNull(comp, "totalEad")), n, ccy,
                    moneyMap(ccy, comp.get("bySegment"), 6), moneyMap(ccy, comp.get("byGrade"), 6),
                    moneyMap(ccy, comp.get("byJurisdiction"), 6));
        } else if (mix.known()) {
            text = ("Book exposure is not quoted as one EAD figure: %s, and portfolio-service adds their EAD without FX "
                    + "conversion. EAD by currency: %s. By segment: %s. By grade: %s. By jurisdiction: %s.").formatted(
                    mix.describe(n), mix.eadByCurrency(this),
                    mix.buckets("segment", comp.get("bySegment"), 6, this),
                    mix.buckets("finalGrade", comp.get("byGrade"), 6, this),
                    mix.buckets("jurisdiction", comp.get("byJurisdiction"), 6, this));
        } else {
            text = ("Book exposure across %s exposure(s) is not quoted as an amount: the currency of each exposure could "
                    + "not be read from the exposure list, and portfolio-service adds EAD without FX conversion. "
                    + "Segments: %s. Grades: %s. Jurisdictions: %s.").formatted(n, keys(comp.get("bySegment")),
                    keys(comp.get("byGrade")), keys(comp.get("byJurisdiction")));
        }
        return Composed.of(text, true, List.of(
                new Citation("portfolio-service", "/api/mis/composition", "totalEad,bySegment,byGrade,byJurisdiction"),
                new Citation("portfolio-service", "/api/portfolio/exposures", "currency,ead,segment,finalGrade,jurisdiction")));
    }

    private Composed concentrationDim() {
        Map<String, Object> c = up.concentrationMulti(com.helix.common.deployment.DeploymentDefaults.jurisdiction(), true);
        if (c == null) return Composed.of("Couldn't retrieve the concentration view.", false, List.of());
        List<Map<String, Object>> dims = list(c, "dimensions");
        String top = dims.stream()
                .sorted((a, b) -> Double.compare(dbl(b, "hhi"), dbl(a, "hhi"))).limit(4)
                .map(d -> "%s (HHI %s, top %s, %s breach)".formatted(str(d, "dimension"), num(dbl(d, "hhi")),
                        pct(dbl(d, "topBucketShare")), num(dbl(d, "breachCount"))))
                .collect(Collectors.joining("; "));
        List<?> breaches = (List<?>) c.get("breaches");
        ConcentrationBasis cb = ConcentrationBasis.of(c);
        if (cb.known()) {
            // portfolio-service converts every exposure's EAD into the view's ONE currency (the CONCENTRATION_LIMITS
            // capital base's) at limit-service's governed FX before aggregating: the total, shares, HHI and breach
            // amounts are all in that unit, and are quoted as stated with the basis named.
            String text = "Whole-book concentration (%s, %s): %s dimension(s) assessed, %s breach(es). Highest concentration: %s.".formatted(
                    str(c, "jurisdiction"), cb.total(this, dblOrNull(c, "totalExposure")), num(dbl(c, "dimensionCount")),
                    num(dbl(c, "totalBreaches")), top.isEmpty() ? "—" : top) + cb.coverageNote();
            if (breaches == null || breaches.isEmpty()) {
                text += " No dimension breaches.";
            } else if (cb.inOneCurrency()) {
                text += " Breaches (" + cb.amountsLabel() + "): "
                        + breaches.stream().map(Object::toString).limit(6).collect(Collectors.joining("; ")) + ".";
            } else {
                text += " Breaches (amounts not quoted, as the view's currency could not be established): "
                        + breachNames(breaches, 6) + ".";
            }
            return Composed.of(text, true, List.of(new Citation("portfolio-service", "/api/portfolio/concentration/multi",
                    "totalExposure,currency,basis,coveredExposureCount,excludedExposureCount,dimensions,hhi,breaches")));
        }
        if (cb.unread()) {
            // A basis this reading does not know: the total and the breach amounts are in a unit it cannot name, so
            // neither is quoted (and the legacy rebuild below does not apply: this view is not a legacy one).
            String why = unreadBasis("the view", cb.named(), false);
            String text = ("Whole-book concentration (%s, EAD not quoted: %s): %s dimension(s) assessed, %s breach(es). "
                    + "Highest concentration: %s. Shares and HHI are portfolio-service's own, measured under that basis.")
                    .formatted(str(c, "jurisdiction"), why, num(dbl(c, "dimensionCount")), num(dbl(c, "totalBreaches")),
                            top.isEmpty() ? "—" : top);
            text += breaches == null || breaches.isEmpty() ? " No dimension breaches."
                    : " Breaches (amounts not quoted, as the view's basis is not recognised): " + breachNames(breaches, 6) + ".";
            return Composed.of(text, true, List.of(new Citation("portfolio-service", "/api/portfolio/concentration/multi",
                    "basis,dimensions,hhi,breaches")));
        }
        // A legacy upstream that names no basis adds the whole book's EAD across currencies without FX conversion:
        // totalExposure is quoted only when the exposure list shows one currency and adds up to it.
        EadMix mix = EadMix.of(books.exposuresOrNull(), null, c.get("totalExposure"));
        String total = mix.single() != null
                ? "EAD %s, all %s".formatted(money(mix.single(), dblOrNull(c, "totalExposure")), mix.single())
                : "EAD not quoted as one figure: " + mix.describe(null)
                        + ", and portfolio-service adds them without FX conversion";
        String text = "Whole-book concentration (%s, %s): %s dimension(s) assessed, %s breach(es). Highest concentration: %s.".formatted(
                str(c, "jurisdiction"), total, num(dbl(c, "dimensionCount")),
                num(dbl(c, "totalBreaches")), top.isEmpty() ? "—" : top);
        if (mix.single() == null) {
            // Every share, HHI and breach amount is measured on that unconverted sum.
            text += mix.known()
                    ? " Shares and HHI are portfolio-service's own, measured on EAD added across currencies without FX "
                            + "conversion."
                    : " Shares and HHI are portfolio-service's own, measured on EAD it adds without FX conversion; the "
                            + "exposure list could not be read to say whether that sum mixes currencies.";
        }
        if (breaches == null || breaches.isEmpty()) {
            text += " No dimension breaches.";
        } else if (mix.single() != null) {
            text += " Breaches (amounts in %s): ".formatted(mix.single())
                    + breaches.stream().map(Object::toString).limit(6).collect(Collectors.joining("; ")) + ".";
        } else {
            text += (mix.known() ? " Breaches (amounts not quoted, as they add currencies): "
                    : " Breaches (amounts not quoted, as their currency could not be read): ")
                    + breachNames(breaches, 6) + ".";
        }
        return Composed.of(text, true, List.of(
                new Citation("portfolio-service", "/api/portfolio/concentration/multi", "dimensions,hhi,breaches"),
                new Citation("portfolio-service", "/api/portfolio/exposures", "currency,ead")));
    }

    /**
     * The currency composition of the book's EAD, from portfolio-service's exposure list (one record per exposure,
     * each with its own {@code currency} and {@code ead}). {@code known} is false when the list could not be read,
     * an exposure states no currency, or the list does not match the aggregate it is read beside (its count, when
     * one is given, or its EAD total — the two are read at different moments): then no amount is attributed to a
     * currency. Sums are per currency only; nothing here adds two currencies. Used only for a legacy upstream whose
     * composition / concentration names no currency basis ({@link BookBasis} / {@link ConcentrationBasis} unknown).
     */
    private record EadMix(boolean known, List<Map<String, Object>> rows, Map<String, Double> eadByCcy,
                          Map<String, Long> countByCcy) {

        static EadMix of(List<Map<String, Object>> exposures, Object expectedCount, Object expectedEad) {
            Map<String, Double> ead = new java.util.TreeMap<>();
            Map<String, Long> count = new java.util.TreeMap<>();
            if (exposures == null) return new EadMix(false, List.of(), ead, count);
            boolean known = true;
            double total = 0;
            for (Map<String, Object> e : exposures) {
                Object c = e.get("currency");
                if (c == null || String.valueOf(c).isBlank()) {
                    known = false;
                    continue;
                }
                String ccy = String.valueOf(c).trim().toUpperCase(Locale.ROOT);
                double v = e.get("ead") instanceof Number num ? num.doubleValue() : 0.0;
                ead.merge(ccy, v, Double::sum);
                count.merge(ccy, 1L, Long::sum);
                total += v;
            }
            if (expectedCount instanceof Number n && n.longValue() != exposures.size()) known = false;
            if (expectedCount != null && !(expectedCount instanceof Number)) known = false;
            if (expectedEad instanceof Number t && Math.abs(t.doubleValue() - total) > 1.0) known = false;
            return new EadMix(known, exposures, ead, count);
        }

        /** The book's one currency, or null when it holds several (or its composition is unknown). */
        String single() {
            return known && countByCcy.size() == 1 ? countByCcy.keySet().iterator().next() : null;
        }

        /** {@code "the 156 exposures are in INR (137), AED (17) and USD (2)"} — or why the mix is unknown. */
        String describe(String exposureCount) {
            String n = exposureCount != null ? exposureCount : String.valueOf(rows.size());
            if (!known || countByCcy.isEmpty()) {
                return "the currency of each exposure could not be read from the exposure list";
            }
            List<String> parts = countByCcy.entrySet().stream()
                    .sorted(Map.Entry.<String, Long>comparingByValue().reversed().thenComparing(Map.Entry.comparingByKey()))
                    .map(en -> en.getKey() + " (" + en.getValue() + ")").toList();
            String joined = parts.size() == 1 ? parts.get(0)
                    : String.join(", ", parts.subList(0, parts.size() - 1)) + " and " + parts.get(parts.size() - 1);
            return "the " + n + " exposures are in " + joined;
        }

        /** {@code "₹2,081.43 Cr across 137, AED 11.42 Bn across 17, USD 1.2 Mn across 2"} — each in its own currency. */
        String eadByCurrency(CopilotService f) {
            return countByCcy.entrySet().stream()
                    .sorted(Map.Entry.<String, Long>comparingByValue().reversed().thenComparing(Map.Entry.comparingByKey()))
                    .map(en -> f.money(en.getKey(), eadByCcy.get(en.getKey())) + " across " + en.getValue())
                    .collect(Collectors.joining(", "));
        }

        /**
         * One dimension of the composition (exposure field {@code field}, e.g. {@code segment}): the top {@code n}
         * buckets by exposure count. A bucket whose exposures are all in one currency quotes portfolio's own bucket
         * amount in that currency ({@code "SME 12 exposures, AED 1.2 Bn (all AED)"}); a bucket that mixes currencies
         * gives its count per currency ({@code "LARGE_CORPORATE 40 exposures (INR 37, AED 3)"}) and no amount.
         */
        String buckets(String field, Object amounts, int n, CopilotService f) {
            Map<String, Map<String, Long>> by = new java.util.TreeMap<>();
            for (Map<String, Object> e : rows) {
                Object k = e.get(field);
                String key = k == null ? "UNKNOWN" : String.valueOf(k);
                String ccy = String.valueOf(e.get("currency")).trim().toUpperCase(Locale.ROOT);
                by.computeIfAbsent(key, x -> new java.util.TreeMap<>()).merge(ccy, 1L, Long::sum);
            }
            if (by.isEmpty()) return "—";
            Map<?, ?> amt = amounts instanceof Map<?, ?> m ? m : Map.of();
            return by.entrySet().stream()
                    .sorted((a, b) -> {
                        long ca = a.getValue().values().stream().mapToLong(Long::longValue).sum();
                        long cb = b.getValue().values().stream().mapToLong(Long::longValue).sum();
                        return ca != cb ? Long.compare(cb, ca) : a.getKey().compareTo(b.getKey());
                    })
                    .limit(n)
                    .map(en -> {
                        long c = en.getValue().values().stream().mapToLong(Long::longValue).sum();
                        StringBuilder p = new StringBuilder(en.getKey()).append(' ').append(c)
                                .append(c == 1 ? " exposure" : " exposures");
                        if (en.getValue().size() == 1 && amt.get(en.getKey()) instanceof Number v) {
                            String only = en.getValue().keySet().iterator().next();
                            p.append(", ").append(f.money(only, v.doubleValue())).append(" (all ").append(only).append(')');
                        } else if (en.getValue().size() > 1) {
                            p.append(" (").append(counts(en.getValue())).append(')');
                        }
                        return p.toString();
                    })
                    .collect(Collectors.joining(" · "));
        }
    }

    /** A {key → amount} map's keys only, in its own order — for a composition whose currencies are unknown. */
    private static String keys(Object mapObj) {
        if (!(mapObj instanceof Map<?, ?> m) || m.isEmpty()) return "—";
        return m.keySet().stream().map(String::valueOf).collect(Collectors.joining(", "));
    }

    /** portfolio-service's single-dimension breach line: {@code "Sector limit breached: X at ₹1 Cr vs limit ₹2 Cr"}. */
    private static final Pattern BREACH_LIMIT = Pattern.compile("^(.+?) limit breached: (.+) at .+ vs limit .+$");
    /** Its multi-dimension breach line: {@code "SINGLE_NAME: X at 9000000000 exceeds limit 7500000000 (15% of basis)"}. */
    private static final Pattern BREACH_MULTI = Pattern.compile("^([^:]+): (.+) at [\\d.,]+ exceeds limit [\\d.,]+ \\(.*\\)$");
    /** Its multi-dimension warning line: {@code "SINGLE_NAME: X at 91% of limit — WARNING band (approaching 15% cap)"}. */
    private static final Pattern BREACH_WARN = Pattern.compile("^([^:]+): (.+) at [\\d.,]+% of limit — WARNING band.*$");

    /**
     * The breached names without their amounts — {@code "Single-name Titan Mega Corp; SECTOR MANUFACTURING (warning
     * band)"} — for a book whose breach amounts portfolio-service measures on EAD added across currencies (and prints
     * as rupees). A line of any other shape is not quoted (it may carry such an amount); it is counted instead.
     */
    private static String breachNames(List<?> breaches, int n) {
        List<String> names = new ArrayList<>();
        int other = 0;
        for (Object b : breaches) {
            String s = String.valueOf(b);
            Matcher m = BREACH_LIMIT.matcher(s);
            String name = null;
            if (m.matches()) name = m.group(1) + " " + m.group(2);
            else if ((m = BREACH_MULTI.matcher(s)).matches()) name = m.group(1) + " " + m.group(2);
            else if ((m = BREACH_WARN.matcher(s)).matches()) name = m.group(1) + " " + m.group(2) + " (warning band)";
            if (name == null) other++;
            else names.add(name);
        }
        String shown = names.stream().limit(n).collect(Collectors.joining("; "));
        int more = Math.max(0, names.size() - n) + other;
        if (shown.isEmpty()) return more + " breach line(s) of a shape not quoted";
        return more == 0 ? shown : shown + "; and " + more + " more";
    }

    private Composed covenantBreachList() {
        List<Map<String, Object>> b = up.covenantBreaches();
        if (b == null) return Composed.of("Couldn't retrieve covenant breaches right now.", false, List.of());
        if (b.isEmpty()) return Composed.of("No covenant breaches or overdue tests across the book.", true,
                List.of(new Citation("decision-service", "/api/covenants/tracking/breaches", "status")));
        String joined = b.stream().limit(12)
                .map(s -> "%s %s [%s, due %s]".formatted(str(s, "applicationReference"), str(s, "metric"),
                        str(s, "status"), str(s, "currentDueDate")))
                .collect(Collectors.joining("; "));
        return Composed.of(("%d covenant schedule(s) breached/overdue: %s. Remediation (waiver / extension / freeze) "
                + "is human-decided.").formatted(b.size(), joined), true, List.of(
                new Citation("decision-service", "/api/covenants/tracking/breaches",
                        "applicationReference,metric,status,currentDueDate")));
    }

    private Composed ewsWatchlist() {
        List<Map<String, Object>> sigs = up.ewsWatchlist();
        if (sigs == null) return Composed.of("Couldn't retrieve the EWS watchlist right now.", false, List.of());
        Map<String, Object> sum = up.misWatchlist();
        if (sigs.isEmpty()) return Composed.of("No open early-warning signals on the book.", true,
                List.of(new Citation("portfolio-service", "/api/portfolio/ews/watchlist", "status")));
        String top = sigs.stream()
                .sorted((a, b) -> Double.compare(dbl(b, "score"), dbl(a, "score"))).limit(8)
                .map(s -> "%s %s [%s, %s]".formatted(str(s, "applicationReference"), str(s, "signalType"),
                        str(s, "severity"), num(dbl(s, "score"))))
                .collect(Collectors.joining("; "));
        String bySev = sum == null ? "" : " By severity: " + numMap(sum.get("bySeverity")) + ".";
        return Composed.of(("Watchlist: %d open signal(s).%s Top: %s. Signals are flags only — staging / "
                + "remediation is human-decided.").formatted(sigs.size(), bySev, top), true, List.of(
                new Citation("portfolio-service", "/api/portfolio/ews/watchlist", "signalType,severity,score"),
                new Citation("portfolio-service", "/api/mis/watchlist", "bySeverity,bySignalType")));
    }

    private Composed rarocVarianceBook() {
        Map<String, Object> v = up.rarocVarianceBook();
        List<Map<String, Object>> bh = up.belowHurdle();
        StringBuilder sb = new StringBuilder();
        List<Citation> cites = new ArrayList<>();
        // A failed fetch (v==null / bh==null) must not be rendered as a grounded "none" claim — the
        // answer degrades to grounded=false for the half that couldn't be retrieved.
        boolean grounded = true;
        if (v != null) {
            sb.append("RAROC tracking: %s deal(s) with actuals, average variance %s, %s below projected, %s material miss(es) (threshold %s).".formatted(
                    num(dbl(v, "trackedDeals")), pct(dbl(v, "averageVariance")), num(dbl(v, "belowProjected")),
                    num(dbl(v, "materialMisses")), pct(dbl(v, "materialAlertThreshold"))));
            cites.add(new Citation("portfolio-service", "/api/portfolio/raroc/variance",
                    "trackedDeals,averageVariance,belowProjected,materialMisses"));
        } else {
            grounded = false;
        }
        if (bh == null) {
            sb.append(" Couldn't retrieve in-pipeline below-hurdle pricing right now.");
            grounded = false;
        } else if (!bh.isEmpty()) {
            String joined = bh.stream().limit(10)
                    .map(p -> "%s (RAROC %s vs hurdle %s)".formatted(str(p, "applicationReference"),
                            pct(dbl(p, "raroc")), pct(dbl(p, "hurdleRaroc"))))
                    .collect(Collectors.joining("; "));
            sb.append(" In-pipeline below the RAROC hurdle: %d deal(s): %s. Below-hurdle deals require explicit human escalation.".formatted(bh.size(), joined));
            cites.add(new Citation("risk-service", "/api/risk/pricing/below-hurdle", "applicationReference,raroc,hurdleRaroc"));
        } else {
            sb.append(" No in-pipeline deals below the RAROC hurdle.");
            cites.add(new Citation("risk-service", "/api/risk/pricing/below-hurdle", "belowHurdle"));
        }
        if (sb.length() == 0) return Composed.of("Couldn't retrieve RAROC variance.", false, List.of());
        return Composed.of(sb.toString().trim(), grounded, cites);
    }

    private Composed misTat(String q) {
        boolean ageing = has(q, "ageing", "aging", "pipeline")
                && !has(q, "tat", "turnaround", "turn-around", " sla", "cycle", "throughput");
        if (ageing) {
            Map<String, Object> pa = up.misPipelineAgeing();
            if (pa == null) return Composed.of("Couldn't retrieve pipeline ageing.", false, List.of());
            return Composed.of("Pipeline ageing — average age (days) by status: %s; count by status: %s.".formatted(
                    numMap(pa.get("avgAgeDays")), numMap(pa.get("countByStatus"))), true,
                    List.of(new Citation("portfolio-service", "/api/mis/pipeline-ageing", "avgAgeDays,countByStatus")));
        }
        Map<String, Object> mis = up.tasksMis();
        Map<String, Object> totals = sub(mis, "totals");
        if (totals == null) return Composed.of("Couldn't retrieve case TAT / MIS.", false, List.of());
        String text = ("Case TAT / MIS: %s task(s) — %s open, %s completed. Cycle time: avg %s h, median %s h. "
                + "SLA breach rate %s, send-back rate %s.").formatted(
                num(dbl(totals, "count")), num(dbl(totals, "openCount")), num(dbl(totals, "completedCount")),
                num(dbl(totals, "avgCycleHours")), num(dbl(totals, "medianCycleHours")),
                pct(dbl(totals, "breachRate")), pct(dbl(totals, "sendBackRate")));
        return Composed.of(text, true, List.of(
                new Citation("workflow-service", "/api/tasks/mis", "totals.avgCycleHours,breachRate,sendBackRate")));
    }

    private Composed queues(String q) {
        if (has(q, "mer", "exception register", "deferred doc", "renewal")) {
            List<Map<String, Object>> mer = up.merInbox();
            if (mer == null) return Composed.of("Couldn't retrieve the MER register right now.", false, List.of());
            return Composed.of("MER register: %d open item(s)%s. All clearance / waiver is maker-checker gated.".formatted(mer.size(),
                    mer.isEmpty() ? "" : " — " + mer.stream().limit(8)
                            .map(m -> "%s %s [%s]".formatted(str(m, "applicationReference"), str(m, "itemType"), str(m, "status")))
                            .collect(Collectors.joining("; "))), true,
                    List.of(new Citation("decision-service", "/api/mer/inbox", "applicationReference,itemType,status")));
        }
        if (has(q, "cad")) {
            List<Map<String, Object>> cad = up.cadCases();
            if (cad == null) return Composed.of("Couldn't retrieve CAD cases right now.", false, List.of());
            return Composed.of("CAD cases: %d%s.".formatted(cad.size(),
                    cad.isEmpty() ? "" : " — " + cad.stream().limit(8)
                            .map(m -> "%s [%s]".formatted(str(m, "counterpartyName"), str(m, "status")))
                            .collect(Collectors.joining("; "))), true,
                    List.of(new Citation("decision-service", "/api/cad/cases", "counterpartyName,status")));
        }
        if (has(q, "cap", "corrective")) {
            List<Map<String, Object>> cap = up.capInbox();
            if (cap == null) return Composed.of("Couldn't retrieve the CAP register right now.", false, List.of());
            return Composed.of("CAP: %d open corrective action(s)%s.".formatted(cap.size(),
                    cap.isEmpty() ? "" : " — " + cap.stream().limit(8)
                            .map(m -> "%s %s [%s]".formatted(str(m, "applicationReference"), str(m, "criticality"), str(m, "status")))
                            .collect(Collectors.joining("; "))), true,
                    List.of(new Citation("portfolio-service", "/api/cap/inbox", "applicationReference,criticality,status")));
        }
        if (has(q, "fi ", "financial institution", "fi transaction", "fi queue")) {
            List<Map<String, Object>> fi = up.fiPending();
            if (fi == null) return Composed.of("Couldn't retrieve pending FI transactions right now.", false, List.of());
            return Composed.of("FI transactions pending approval: %d%s.".formatted(fi.size(),
                    fi.isEmpty() ? "" : " — " + fi.stream().limit(8)
                            .map(m -> "%s %s %s".formatted(str(m, "fid"), str(m, "cif"),
                                    money(code(m.get("currency")), dbl(m, "amount"))))
                            .collect(Collectors.joining("; "))), true,
                    List.of(new Citation("limit-service", "/api/limits/fi/transactions/pending", "fid,cif,amount,currency")));
        }
        if (has(q, "concession", "pricing exception", "exception")) {
            List<Map<String, Object>> pe = up.pricingExceptionsPending();
            if (pe == null) return Composed.of("Couldn't retrieve pending pricing concessions right now.", false, List.of());
            return Composed.of("Pricing concessions pending sign-off: %d%s. Two-tier maker-checker with SoD.".formatted(pe.size(),
                    pe.isEmpty() ? "" : " — " + pe.stream().limit(8)
                            .map(m -> "%s %sbps [%s]".formatted(str(m, "applicationReference"), num(dbl(m, "concessionBps")), str(m, "status")))
                            .collect(Collectors.joining("; "))), true,
                    List.of(new Citation("risk-service", "/api/risk/pricing/exception/pending", "applicationReference,concessionBps,status")));
        }
        if (has(q, "decision", "approval", "sanction", "committee")) {
            List<Map<String, Object>> dec = up.decisionsPending();
            if (dec == null) return Composed.of("Couldn't retrieve pending credit decisions right now.", false, List.of());
            return Composed.of("Credit decisions awaiting approval: %d%s. The approver is a named human at the required authority.".formatted(dec.size(),
                    dec.isEmpty() ? "" : " — " + dec.stream().limit(8)
                            .map(m -> "%s %s (%s)".formatted(str(m, "applicationReference"), str(m, "counterpartyName"), str(m, "requiredAuthority")))
                            .collect(Collectors.joining("; "))), true,
                    List.of(new Citation("decision-service", "/api/decisions/pending", "applicationReference,requiredAuthority,status")));
        }
        // combined pending-work summary — if ANY source is unreachable the count would be a false
        // "zero", so a failed fetch degrades the whole summary to grounded=false.
        List<Map<String, Object>> dec = up.decisionsPending();
        List<Map<String, Object>> pe = up.pricingExceptionsPending();
        List<Map<String, Object>> mer = up.merInbox();
        List<Map<String, Object>> cap = up.capInbox();
        List<Map<String, Object>> cad = up.cadCases();
        List<Map<String, Object>> fi = up.fiPending();
        if (dec == null || pe == null || mer == null || cap == null || cad == null || fi == null) {
            return Composed.of("Couldn't retrieve the pending-work summary right now.", false, List.of());
        }
        String text = ("Pending work across the book: %d credit approval(s), %d pricing concession(s), %d MER item(s), "
                + "%d corrective action(s), %d CAD case(s), %d FI transaction(s). Every one is gated to an accountable human.")
                .formatted(dec.size(), pe.size(), mer.size(), cap.size(), cad.size(), fi.size());
        return Composed.of(text, true, List.of(
                new Citation("decision-service", "/api/decisions/pending", "status"),
                new Citation("risk-service", "/api/risk/pricing/exception/pending", "status"),
                new Citation("decision-service", "/api/mer/inbox", "status"),
                new Citation("portfolio-service", "/api/cap/inbox", "status"),
                new Citation("decision-service", "/api/cad/cases", "status"),
                new Citation("limit-service", "/api/limits/fi/transactions/pending", "status")));
    }

    private Composed peerCompare(String ref) {
        if (ref == null) return needRefWide("A peer-cohort benchmark", "total exposure by sector");
        Map<String, Object> pv = up.peersBooked(ref);
        if (pv == null) return notFound(ref);
        List<Map<String, Object>> metrics = list(pv, "metrics");
        String m = metrics.stream().limit(5)
                .map(x -> "ead".equals(x.get("metric")) ? peerEad(ref, pv, x)
                        : "%s: subject %s vs cohort median %s".formatted(str(x, "label"),
                        num(dbl(x, "subjectValue")), num(dbl(x, "p50"))))
                .collect(Collectors.joining("; "));
        return Composed.of(("Peer benchmark for %s (%s / %s; cohort of %s): %s. Advisory statistical view over the "
                + "booked book — never an authoritative figure.").formatted(ref, str(pv, "segment"), str(pv, "sector"),
                num(dbl(pv, "cohortSize")), m.isEmpty() ? "no comparable metrics" : m), true,
                List.of(new Citation("portfolio-service", "/api/peers/" + ref, "cohortSize,metrics,eadCurrency,eadBasis"),
                        new Citation("portfolio-service", "/api/portfolio/exposures", "currency,segment,sector,status")));
    }

    /**
     * The peer EAD metric is an amount. portfolio-service now states it in ONE currency ({@code eadCurrency}: the
     * subject's own) under a named basis ({@code eadBasis}): each peer's EAD converted at limit-service's governed FX
     * before any percentile is taken, a peer with no governed rate (or that states no currency) left out, the reason
     * read from the view's fxSnapshot. The subject and the cohort median are then compared in that currency, the basis
     * named. A view that names an EAD basis this reading does not recognise compares no median (its unit cannot be
     * named) and is not read as a legacy view. A legacy view that names no EAD currency ranked EAD across
     * currencies without FX conversion (a USD 600,000 subject read 'subject 600000 vs cohort median 489000000'
     * against an INR cohort): the subject is quoted in its own exposure's currency, and the median beside it only when
     * every cohort exposure is in that same currency.
     */
    private String peerEad(String ref, Map<String, Object> pv, Map<String, Object> x) {
        String eadCcy = code(pv.get("eadCurrency"));
        Object eadBasis = pv.get("eadBasis");
        if (eadCcy != null && eadBasis instanceof String b && KNOWN_BASES.contains(b)) {
            return statedPeerEad(ref, pv, x, eadCcy, b);
        }
        String ccy = code(books.currencyOf(ref));
        String subject = x.get("subjectValue") instanceof Number n ? money(ccy, n.doubleValue()) : "—";
        if (eadBasis != null) {
            // The view names an EAD basis this reading cannot use (one it does not know, or a known one with no
            // currency): its median is in a unit it cannot name, and the view is not a legacy one to rebuild either.
            // The subject's own EAD is in its own exposure's currency.
            return "%s: subject %s; the cohort median is not compared (%s)".formatted(str(x, "label"), subject,
                    unreadBasis("the peer EAD", String.valueOf(eadBasis), KNOWN_BASES.contains(String.valueOf(eadBasis))));
        }
        Map<String, Long> mix = cohortCurrencies(ref, pv);
        if (ccy != null && mix != null && mix.size() == 1 && mix.containsKey(ccy)) {
            return "%s: subject %s vs cohort median %s".formatted(str(x, "label"), subject, money(ccy, dblOrNull(x, "p50")));
        }
        String why = ccy == null ? "the deal's currency could not be read"
                : mix == null ? "the cohort's currencies could not be read from the exposure list"
                : "the cohort's exposures are in " + counts(mix);
        return ("%s: subject %s; the cohort median is not compared (%s, and portfolio-service ranks EAD without FX "
                + "conversion)").formatted(str(x, "label"), subject, why);
    }

    /**
     * The peer EAD metric of a view that states it in {@code ccy}. The subject's amount is in {@code ccy} when
     * portfolio-service positioned it (it does so only for a subject whose exposure names its currency, which is then
     * {@code ccy}) or when its exposure's own currency is {@code ccy}; otherwise it names no currency and is not
     * compared. {@code count} is the number of peers whose EAD could be stated in {@code ccy}; with none there is no
     * median to quote (portfolio returns 0 for it).
     */
    private String statedPeerEad(String ref, Map<String, Object> pv, Map<String, Object> x, String ccy, String basis) {
        String label = str(x, "label");
        long stated = x.get("count") instanceof Number c ? c.longValue() : 0;
        long cohort = pv.get("cohortSize") instanceof Number s ? s.longValue() : stated;
        Map<String, Object> fx = sub(pv, "fxSnapshot");
        Object ver = fx == null ? null : fx.get("snapshotVersion");
        String how = switch (basis) {
            case "SINGLE_CURRENCY" -> "every peer's EAD is in " + ccy;
            case "FX_CONVERTED" -> "each peer's EAD converted into " + ccy + " at limit-service's governed FX"
                    + (ver == null ? "" : " (rate snapshot v" + ver + ")");
            // The peers left out and why, from the snapshot's missingRates (a peer that states no currency is
            // never given one; no snapshot means no rate was needed, so only such peers were left out).
            default -> "over the " + stated + " of " + cohort + " peers whose EAD converts into " + ccy + "; "
                    + Math.max(0, cohort - stated) + " left out, as " + leftOutBecause(fx, ccy);
        };
        Object sv = x.get("subjectValue");
        boolean subjectIn = x.get("subjectPercentile") != null || ccy.equals(code(books.currencyOf(ref)));
        String subject = sv instanceof Number n ? (subjectIn ? money(ccy, n.doubleValue()) : money(null, n.doubleValue())) : null;
        if (stated == 0) {
            return "%s: %sno peer's EAD could be stated in %s, so there is no cohort median to compare".formatted(label,
                    subject == null ? "" : "subject " + subject + "; ", ccy);
        }
        String median = money(ccy, dblOrNull(x, "p50"));
        if (subject == null) return "%s: cohort median %s (%s)".formatted(label, median, how);
        if (!subjectIn) {
            return "%s: cohort median %s (%s); the subject's EAD %s names no currency, so it is not compared".formatted(
                    label, median, how, subject);
        }
        return "%s: subject %s vs cohort median %s (%s)".formatted(label, subject, median, how);
    }

    /**
     * The currency of each exposure in a booked subject's peer cohort, rebuilt from portfolio-service's exposure list
     * the way its cohort is drawn (ACTIVE exposures, the subject excluded, filtered by the view's basis — segment and
     * sector, segment, or the whole book). Null when the list cannot be read, an exposure states no currency, the
     * basis is not one of those, or the rebuilt cohort's size differs from the view's.
     */
    private Map<String, Long> cohortCurrencies(String ref, Map<String, Object> pv) {
        List<Map<String, Object>> all = books.exposuresOrNull();
        String basis = pv.get("basis") == null ? "" : String.valueOf(pv.get("basis"));
        if (all == null || !List.of("SEGMENT+SECTOR", "SEGMENT", "ALL_BOOKED").contains(basis)) return null;
        String seg = pv.get("segment") == null ? "" : String.valueOf(pv.get("segment")).trim();
        String sec = pv.get("sector") == null ? "" : String.valueOf(pv.get("sector"));
        Map<String, Long> mix = new java.util.TreeMap<>();
        long n = 0;
        for (Map<String, Object> e : all) {
            Object status = e.get("status");
            if (status != null && !"ACTIVE".equalsIgnoreCase(String.valueOf(status))) continue;
            if (ref.equals(String.valueOf(e.get("applicationReference")))) continue;
            boolean segOk = seg.equalsIgnoreCase(String.valueOf(e.get("segment")));
            boolean in = switch (basis) {
                case "SEGMENT+SECTOR" -> segOk && (sec.isBlank() || sec.equalsIgnoreCase(String.valueOf(e.get("sector"))));
                case "SEGMENT" -> segOk;
                default -> true;
            };
            if (!in) continue;
            String c = code(e.get("currency"));
            if (c == null) return null;
            mix.merge(c, 1L, Long::sum);
            n++;
        }
        return pv.get("cohortSize") instanceof Number s && s.longValue() == n ? mix : null;
    }

    private Composed limits(String q, String ref) {
        if (has(q, "override")) {
            List<Map<String, Object>> ov = up.limitOverrides();
            if (ov == null) return Composed.of("Couldn't retrieve limit overrides right now.", false, List.of());
            // Each utilisation is in the currency its own record states; the list is never added up.
            return Composed.of("Limit overrides exercised: %d utilisation(s)%s. Each override is on the review queue.".formatted(ov.size(),
                    ov.isEmpty() ? "" : " — " + ov.stream().limit(8)
                            .map(u -> "%s %s".formatted(str(u, "cif"), money(code(u.get("currency")), dbl(u, "amount"))))
                            .collect(Collectors.joining("; "))), true,
                    List.of(new Citation("limit-service", "/api/limits/overrides", "cif,amount,currency,overrideApplied")));
        }
        if (has(q, "fi ", "fi transaction", "financial institution")) {
            return queues("fi transaction");
        }
        if (ref != null && !has(q, "country", "department", "dept limit")) {
            return limitTree(ref);
        }
        List<Map<String, Object>> c = up.countries();
        if (c == null) return Composed.of("Couldn't retrieve country limits right now.", false, List.of());
        if (c.isEmpty()) return Composed.of("No country limits are configured.", true,
                List.of(new Citation("limit-service", "/api/limits/countries", "country")));
        // A country limit and its outstanding are in the currency the country record states.
        String joined = c.stream().limit(10)
                .map(x -> {
                    String ccy = code(x.get("currency"));
                    return "%s %s (outstanding %s, %s)".formatted(str(x, "country"), money(ccy, dbl(x, "overallLimit")),
                            money(ccy, dbl(x, "outstanding")), str(x, "status"));
                })
                .collect(Collectors.joining("; "));
        return Composed.of("Country limits (%d): %s.".formatted(c.size(), joined), true, List.of(
                new Citation("limit-service", "/api/limits/countries", "country,overallLimit,outstanding,currency,status")));
    }

    /**
     * A deal's limit tree: each line's sanctioned amount in the line's own currency (as its node record states it),
     * and the utilisation and headroom in the currency limit-service carries its ledger in — its tree view names
     * that base currency ({@code baseCurrency}); the node rows hold their balances in it but do not say so. When the
     * view cannot be read the balances are not quoted. Nothing is added across lines.
     */
    private Composed limitTree(String ref) {
        List<Map<String, Object>> nodes = up.limitNodes(ref);
        if (nodes == null) return Composed.of("Couldn't retrieve the limit tree for " + ref + " right now.", false, List.of());
        Citation byApp = new Citation("limit-service", "/api/limits/by-application?applicationRef=" + ref,
                "code,sanctionedAmount,currency,status");
        if (nodes.isEmpty()) return Composed.of("No limit tree has been built for " + ref + " yet.", true, List.of(byApp));
        String cif = nodes.stream().map(n -> n.get("cif")).filter(java.util.Objects::nonNull).map(String::valueOf)
                .findFirst().orElse(null);
        Map<String, Object> view = cif == null ? null : up.limitView(cif);
        String base = view == null ? null : code(view.get("baseCurrency"));
        Map<String, Map<String, Object>> balances = new LinkedHashMap<>();
        for (Map<String, Object> v : list(view, "nodes")) {
            if (v.get("reference") != null) balances.put(String.valueOf(v.get("reference")), v);
        }
        List<Map<String, Object>> shown = nodes.stream().limit(8).toList();
        String lines = shown.stream()
                .map(n -> "%s sanctioned %s [%s]".formatted(lineName(n), money(code(n.get("currency")),
                        dbl(n, "sanctionedAmount")), str(n, "status")))
                .collect(Collectors.joining("; "));
        StringBuilder sb = new StringBuilder("Limit tree for %s: %d line(s) — %s.".formatted(ref, nodes.size(), lines));
        if (base != null && !balances.isEmpty()) {
            String bal = shown.stream()
                    .filter(n -> balances.containsKey(String.valueOf(n.get("reference"))))
                    .map(n -> {
                        Map<String, Object> v = balances.get(String.valueOf(n.get("reference")));
                        return "%s outstanding %s, available %s".formatted(lineName(n), money(base, dbl(v, "outstanding")),
                                money(base, dbl(v, "available")));
                    })
                    .collect(Collectors.joining("; "));
            sb.append(" Utilisation and headroom are carried in the ledger's base currency (%s): %s.".formatted(base, bal));
        } else {
            sb.append(" Utilisation and headroom are not quoted: limit-service carries them in its ledger's base "
                    + "currency, which could not be read.");
        }
        sb.append(" Limits are set and released by named humans; this view changes nothing.");
        List<Citation> cites = new ArrayList<>(List.of(byApp));
        if (base != null) {
            cites.add(new Citation("limit-service", "/api/limits/view?cif=" + cif, "baseCurrency,nodes.outstanding,nodes.available"));
        }
        return Composed.of(sb.toString(), true, cites);
    }

    /** {@code "TERM_LOAN LMT-A2FAE207"} — the node's code and its own reference. */
    private String lineName(Map<String, Object> n) {
        Object code = n.get("code");
        Object r = n.get("reference");
        return (code == null ? "line" : String.valueOf(code)) + (r == null ? "" : " " + r);
    }

    /** A record's own currency field as an ISO code, or null when it states none. */
    private static String code(Object v) {
        if (v == null || String.valueOf(v).isBlank()) return null;
        return String.valueOf(v).trim().toUpperCase(Locale.ROOT);
    }

    private Composed exports() {
        List<Map<String, Object>> b = up.exportBatches();
        if (b == null) return Composed.of("Couldn't retrieve downstream export batches right now.", false, List.of());
        if (b.isEmpty()) return Composed.of("No downstream export batches have been generated yet.", true,
                List.of(new Citation("portfolio-service", "/api/exports/batches", "destination")));
        String joined = b.stream().limit(10)
                .map(x -> "%s/%s as-of %s (%s rec, %s)".formatted(str(x, "destination"), str(x, "feedType"),
                        str(x, "asOf"), num(dbl(x, "recordCount")), str(x, "status")))
                .collect(Collectors.joining("; "));
        return Composed.of("%d downstream export batch(es): %s.".formatted(b.size(), joined), true, List.of(
                new Citation("portfolio-service", "/api/exports/batches", "destination,feedType,asOf,recordCount")));
    }

    /**
     * Book-wide rating-override governance statistics (override rate by segment) — a cross-cutting
     * analytics view scoped to the portfolio/CRO personas, NOT the single-deal rating read that
     * ANALYST/APPROVER reach. A specific-deal override question routes to {@link #rating(String)}.
     */
    private Composed overrideStatsBook(String q) {
        String seg = segmentFrom(q);
        Map<String, Object> s = up.overrideStats(seg);
        if (s == null) return Composed.of("Couldn't retrieve override statistics.", false, List.of());
        return Composed.of("Rating overrides in %s: %s of %s rated deal(s) overridden (rate %s%s).".formatted(
                seg, num(dbl(s, "overridden")), num(dbl(s, "total")), pct(dbl(s, "overrideRate")),
                Boolean.TRUE.equals(s.get("exceedsAlertThreshold")) ? ", above the alert threshold" : ""), true,
                List.of(new Citation("risk-service", "/api/risk/override-stats",
                        "segment,total,overridden,overrideRate")));
    }

    private String segmentFrom(String q) {
        if (has(q, "large corporate", "large-corporate")) return "LARGE_CORPORATE";
        if (has(q, "mid corporate", "mid-corporate")) return "MID_CORPORATE";
        if (has(q, "sme")) return "SME";
        if (has(q, "retail")) return "RETAIL";
        if (has(q, "nbfc")) return "NBFC";
        if (has(q, "financial institution")) return "FI";
        return "MID_CORPORATE";
    }

    /** Curated glossary — grounded in domain knowledge, not book data (so grounded=false, no citation). */
    private static final Map<String, String> GLOSSARY = Map.ofEntries(
            Map.entry("raroc", "RAROC (Risk-Adjusted Return On Capital) = (income − expected loss − opex − cost of funds) ÷ capital charge. Helix computes it deterministically; a deal below the hurdle RAROC needs explicit human escalation."),
            Map.entry("pd", "PD (Probability of Default) — the scorecard-estimated likelihood the obligor defaults over the horizon. A deterministic figure in the rating path."),
            Map.entry("lgd", "LGD (Loss Given Default) — the fraction of exposure expected to be lost if the obligor defaults, after recoveries/collateral."),
            Map.entry("ead", "EAD (Exposure At Default) — the expected exposure amount at the time of default."),
            Map.entry("ecl", "ECL (Expected Credit Loss, IFRS 9 / Ind AS 109) — provision built from PD×LGD×EAD, staged 1/2/3 by significant increase in credit risk. Deterministic; AI never sets it."),
            Map.entry("irac", "IRAC — the RBI asset-classification norms (Standard / Sub-standard / Doubtful / Loss). The reported provision is the max of ECL and the IRAC floor."),
            Map.entry("rwa", "RWA (Risk-Weighted Assets) — exposure scaled by the regulatory risk weight; capital required = RWA × the target capital ratio."),
            Map.entry("hurdle", "Hurdle RAROC — the minimum risk-adjusted return a deal must clear; below it, the deal is flagged for concession approval / escalation."),
            Map.entry("covenant", "Covenant — a contractual financial/behavioural test (e.g. DSCR ≥ 1.2) monitored on a schedule; a breach triggers a human-decided waiver / extension / freeze."),
            Map.entry("concentration", "Concentration — how exposure clusters by name / sector / geography / segment; measured per dimension with an HHI and checked against limits."),
            Map.entry("hhi", "HHI (Herfindahl-Hirschman Index) — a concentration measure: the sum of squared shares. Higher = more concentrated."),
            Map.entry("ews", "EWS (Early-Warning Signals) — the monitoring agent flags deteriorating obligors [A]; it only flags, humans decide staging / remediation."),
            Map.entry("doa", "DoA (Delegation of Authority) — the quantum × grade matrix that routes a credit decision to the right named approver or committee."),
            Map.entry("segregation", "Segregation of Duties (SoD) — the maker cannot be the checker; approvers must differ across levels. Enforced server-side across the platform."),
            Map.entry("advisory", "Advisory — an AI/overlay output that sits beside, and never mutates, an authoritative deterministic figure."),
            Map.entry("authoritative", "Authoritative — the deterministic source-of-record figure (rating, capital, ECL, pricing); never produced or changed by AI."));

    private Composed definitional(String q) {
        for (Map.Entry<String, String> e : GLOSSARY.entrySet()) {
            if (q.contains(e.getKey())) return Composed.of(e.getValue(), false, List.of());
        }
        String terms = GLOSSARY.keySet().stream().map(s -> s.toUpperCase(Locale.ROOT)).sorted()
                .collect(Collectors.joining(", "));
        return Composed.of("I can define wholesale-credit terms such as: " + terms
                + ". Ask e.g. \"what does RAROC mean?\".", false, List.of());
    }

    private Composed explain(String q, String ref) {
        if (ref != null) return summary(ref);   // "explain this deal" → the grounded deal snapshot
        return Composed.of("I'm Helix Credit Intel — a grounded, non-binding assistant. I answer from platform data and "
                + "cite the source service + endpoint; I never approve, override, price, stage or book (those are gated "
                + "to accountable humans). Authoritative figures — rating, capital, ECL, pricing — are deterministic and "
                + "are never produced or changed by AI; advisory overlays sit beside them, clearly labelled. Ask about a "
                + "deal (name an HLX-… reference) or the whole book: exposure, concentration, the EWS watchlist, RAROC "
                + "variance, pending queues or TAT.", false, List.of());
    }

    // ---- book-wide rendering helpers ----

    /** The currency bases portfolio-service states a book figure under; any other named basis is not read. */
    private static final List<String> KNOWN_BASES = List.of("SINGLE_CURRENCY", "FX_CONVERTED", "FX_UNAVAILABLE");

    /**
     * Why a figure portfolio-service names a basis for is not quoted: {@code "portfolio-service states the book
     * under a basis this reading does not recognise (FX_FOO)"}, or, for a known basis that names no currency, {@code
     * "... under the basis FX_CONVERTED but names no currency"}. Such a payload is never read as a legacy sum.
     */
    private static String unreadBasis(String what, String basis, boolean knownWithoutCurrency) {
        return knownWithoutCurrency
                ? "portfolio-service states " + what + " under the basis " + basis + " but names no currency"
                : "portfolio-service states " + what + " under a basis this reading does not recognise (" + basis + ")";
    }

    /**
     * Why exposures (or peers) were left out of a figure portfolio-service states in {@code into}, read from the
     * view's {@code fxSnapshot}, as portfolio's own warnings put it. portfolio reads the FX table only when some
     * exposure is in another STATED currency, so a view with no snapshot (or one that lists no currency, or only
     * {@code UNSTATED}) left out only exposures that state no currency — never given one. Otherwise the currencies
     * with no governed rate are named, and {@code UNSTATED} beside them adds {@code ", or they state no currency"}.
     */
    private static String leftOutBecause(Map<?, ?> fx, String into) {
        if (fx == null) return "they state no currency";
        if (Boolean.FALSE.equals(fx.get("available"))) return "limit-service's governed FX table could not be read";
        List<String> missing = fx.get("missingRates") instanceof List<?> l
                ? l.stream().map(String::valueOf).toList() : List.of();
        List<String> rated = missing.stream().filter(c -> !"UNSTATED".equals(c)).toList();
        if (rated.isEmpty()) return "they state no currency";
        return "limit-service's governed FX has no rate converting " + String.join(", ", rated) + " into " + into
                + (missing.contains("UNSTATED") ? ", or they state no currency" : "");
    }

    /** One amount in the currency its bucket names; portfolio's {@code UNSTATED} bucket is a plain number, said so. */
    private String ccyAmount(String ccy, double v) {
        return "UNSTATED".equals(ccy) ? money(null, v) + " (no currency stated)" : money(ccy, v);
    }

    /**
     * A per-currency breakdown portfolio-service returns beside a figure it could not state as one (FX_UNAVAILABLE),
     * each amount in its own currency and never added: {@code "₹900 Cr across 2, AED 2 Bn across 2, USD 600,000
     * across 1"} (with {@code withCounts}, from {@code exposureCountByCurrency}), most exposures first, then by code
     * — the order {@link EadMix#eadByCurrency} uses. Null when the breakdown is absent, so the caller adds nothing.
     */
    private String perCurrency(Object amounts, Map<String, Long> counts, boolean withCounts) {
        if (!(amounts instanceof Map<?, ?> m) || m.isEmpty()) return null;
        List<String> parts = m.entrySet().stream()
                .filter(en -> en.getValue() instanceof Number)
                .map(en -> Map.entry(String.valueOf(en.getKey()), ((Number) en.getValue()).doubleValue()))
                .sorted(Map.Entry.<String, Double>comparingByKey(
                        java.util.Comparator.comparing((String k) -> -counts.getOrDefault(k, 0L)).thenComparing(k -> k)))
                .map(en -> ccyAmount(en.getKey(), en.getValue())
                        + (withCounts && counts.containsKey(en.getKey()) ? " across " + counts.get(en.getKey()) : ""))
                .toList();
        return parts.isEmpty() ? null : String.join(", ", parts);
    }

    /**
     * The summary's EAD, RWA and provision by currency under FX_UNAVAILABLE, each amount in its own currency:
     * {@code " EAD by currency: ₹600 Cr across 2, AED 2 Bn across 2. RWA by currency: …. Provision by currency: …."}.
     * Empty when the summary carries none of them.
     */
    private String byCurrencySentences(Map<String, Object> s, Map<String, Long> counts) {
        StringBuilder out = new StringBuilder();
        String ead = perCurrency(s.get("eadByCurrency"), counts, true);
        String rwa = perCurrency(s.get("rwaByCurrency"), counts, false);
        String prov = perCurrency(s.get("provisionByCurrency"), counts, false);
        if (ead != null) out.append(" EAD by currency: ").append(ead).append('.');
        if (rwa != null) out.append(" RWA by currency: ").append(rwa).append('.');
        if (prov != null) out.append(" Provision by currency: ").append(prov).append('.');
        return out.toString();
    }

    /**
     * One dimension of a composition portfolio-service could not state in one currency (FX_UNAVAILABLE), from its
     * per-currency truth ({@code by<Dim>Currency}: bucket → currency → EAD, unconverted), in portfolio's bucket
     * order: a bucket in one currency quotes its amount in that currency ({@code "SME AED 1.2 Bn"}); a bucket holding
     * several gives its amount per currency ({@code "LARGE_CORPORATE ₹500 Cr and AED 2 Bn"}), never their sum. With no
     * per-currency map the stated map ({@code stated}, every bucket null) is rendered as before ("n buckets not
     * stated").
     */
    private String bucketsPerCurrency(Object byDimCurrency, String ccy, Object stated, int n) {
        if (!(byDimCurrency instanceof Map<?, ?> m)) return moneyMap(ccy, stated, n);
        if (m.isEmpty()) return "—";
        List<String> parts = new ArrayList<>();
        for (Map.Entry<?, ?> en : m.entrySet()) {
            List<String> amounts = en.getValue() instanceof Map<?, ?> cm
                    ? cm.entrySet().stream().filter(c -> c.getValue() instanceof Number)
                            .map(c -> ccyAmount(String.valueOf(c.getKey()), ((Number) c.getValue()).doubleValue())).toList()
                    : List.of();
            String joined = amounts.isEmpty() ? "not stated" : amounts.size() == 1 ? amounts.get(0)
                    : String.join(", ", amounts.subList(0, amounts.size() - 1)) + " and " + amounts.get(amounts.size() - 1);
            parts.add(en.getKey() + " " + joined);
        }
        if (parts.size() > n) {
            int more = parts.size() - n;
            parts = new ArrayList<>(parts.subList(0, n));
            parts.add("and " + more + " more");
        }
        return String.join(" · ", parts);
    }

    /**
     * Render a {key → numeric} map as the top-N by value, formatted as money in {@code ccy} — the one currency every
     * amount in the map is in (the caller establishes that: portfolio-service's stated basis, or a legacy map whose
     * every exposure is in one currency; a map that adds currencies is never passed here). A bucket whose amount is
     * not stated (null, under FX_UNAVAILABLE) is counted as "not stated", never read as 0.
     */
    private String moneyMap(String ccy, Object mapObj, int n) {
        if (!(mapObj instanceof Map<?, ?> m) || m.isEmpty()) return "—";
        List<String> stated = m.entrySet().stream()
                .filter(e -> e.getValue() instanceof Number)
                .sorted((a, b) -> Double.compare(((Number) b.getValue()).doubleValue(), ((Number) a.getValue()).doubleValue()))
                .limit(n)
                .map(e -> e.getKey() + " " + money(ccy, ((Number) e.getValue()).doubleValue()))
                .collect(Collectors.toCollection(ArrayList::new));
        long unstated = m.values().stream().filter(v -> v == null).count();
        if (unstated > 0) stated.add(unstated + (unstated == 1 ? " bucket" : " buckets") + " not stated");
        return stated.isEmpty() ? "—" : String.join(", ", stated);
    }

    /**
     * The FIGURE basis portfolio-service states a book aggregate under (summary, MIS composition): SINGLE_CURRENCY
     * (the book's own currency), FX_CONVERTED (the reporting currency at limit-service's governed FX) or
     * FX_UNAVAILABLE (no single figure; null totals). Only an upstream that names NO basis at all is a legacy one
     * ({@link #basis()} null): the caller then falls back to rebuilding the currency mix from portfolio's exposure
     * list ({@link BookCurrencies} / {@link EadMix}). A payload that names a basis this reading does not know, or a
     * known one without its currency, is {@link #unread()}: its totals are in a unit the copilot cannot name, so
     * none is quoted — it is NOT read as a legacy sum (whose null totals would then read as 0).
     */
    private record BookBasis(String basis, String currency, Map<String, Long> countByCurrency,
                             List<String> missingRates, Object snapshotVersion, boolean fxReadable) {

        static BookBasis of(Map<String, Object> m) {
            Object raw = m == null ? null : m.get("basis");
            if (raw == null || String.valueOf(raw).isBlank()) {
                return new BookBasis(null, null, Map.of(), List.of(), null, true);
            }
            String b = String.valueOf(raw).trim();
            Map<String, Long> counts = new java.util.TreeMap<>();
            if (m.get("exposureCountByCurrency") instanceof Map<?, ?> cm) {
                cm.forEach((k, v) -> { if (v instanceof Number nn) counts.put(String.valueOf(k), nn.longValue()); });
            }
            List<String> missing = List.of();
            Object ver = null;
            boolean readable = true;
            if (m.get("fxSnapshot") instanceof Map<?, ?> fx) {
                if (fx.get("missingRates") instanceof List<?> l) missing = l.stream().map(String::valueOf).toList();
                ver = fx.get("snapshotVersion");
                readable = !Boolean.FALSE.equals(fx.get("available"));
            }
            return new BookBasis(b, code(m.get("totalsCurrency")), counts, missing, ver, readable);
        }

        /** portfolio-service named a basis this reading knows, with the currency its figures are in. */
        boolean known() {
            return stated() || unavailable();
        }

        boolean stated() {
            return currency != null && ("SINGLE_CURRENCY".equals(basis) || "FX_CONVERTED".equals(basis));
        }

        boolean unavailable() {
            return currency != null && "FX_UNAVAILABLE".equals(basis);
        }

        /** The payload names a basis, but not one this reading can quote figures under. */
        boolean unread() {
            return basis != null && !known();
        }

        /** Why an {@link #unread()} payload's figures are not quoted; {@code what} names them ("the book", "it"). */
        String whyUnread(String what) {
            return unreadBasis(what, basis, KNOWN_BASES.contains(basis));
        }

        /** {@code "INR (137), AED (17) and USD (2)"}: most exposures first, then by code. */
        String counts() {
            List<String> parts = countByCurrency.entrySet().stream()
                    .sorted(Map.Entry.<String, Long>comparingByValue().reversed().thenComparing(Map.Entry.comparingByKey()))
                    .map(en -> en.getKey() + " (" + en.getValue() + ")").toList();
            if (parts.isEmpty()) return "currencies not listed";
            return parts.size() == 1 ? parts.get(0)
                    : String.join(", ", parts.subList(0, parts.size() - 1)) + " and " + parts.get(parts.size() - 1);
        }

        /** How the stated figure was arrived at, for the reader. */
        String describe() {
            if ("SINGLE_CURRENCY".equals(basis)) return "all " + currency;
            return counts() + ", converted into " + currency + " at limit-service's governed FX"
                    + (snapshotVersion == null ? "" : " (rate snapshot v" + snapshotVersion + ")");
        }

        /** {@code "the 156 exposures are in INR (137), AED (17) and USD (2)"}. */
        String mix(String exposureCount) {
            return "the " + exposureCount + " exposures are in " + counts();
        }

        /**
         * Why no single figure is stated: the FX table could not be read, a currency has no governed rate into
         * {@link #currency()}, or exposures state no currency (portfolio's {@code UNSTATED} bucket, never assumed).
         */
        String whyNotStated() {
            List<String> rated = missingRates.stream().filter(c -> !"UNSTATED".equals(c)).toList();
            boolean unstated = missingRates.contains("UNSTATED");
            String why = !fxReadable || (rated.isEmpty() && !unstated)
                    ? "limit-service's governed FX table could not be read"
                    : rated.isEmpty() ? "some exposures state no currency"
                    : "limit-service's governed FX has no rate converting " + String.join(", ", rated) + " into "
                    + currency + (unstated ? ", and some exposures state no currency" : "");
            return why + ", so portfolio-service states them per currency only";
        }
    }

    /**
     * The currency basis a concentration view (single- or multi-dimensional) states its amounts under. portfolio-service
     * converts each exposure's EAD into {@code currency} — the currency the limit pack's capital base is in — at
     * limit-service's governed FX BEFORE any sum, so the total, every line, share, HHI and breach amount is in that one
     * unit: SINGLE_CURRENCY (no conversion was needed), FX_CONVERTED, or FX_UNAVAILABLE (exposures with no governed
     * rate are excluded and listed; the figures cover the rest). A null {@code currency} under a known basis is a view
     * whose currency could not be established (nothing assessed). {@code known} is false for a legacy upstream that
     * names no basis, which added EAD across currencies without conversion — and for a view that names a basis this
     * reading does not know ({@link #unread()}, {@link #named()} holding it), which is not read as a legacy view.
     * {@code fx} is the view's {@code fxSnapshot}: null when portfolio read no rate (no exposure needed one).
     */
    private record ConcentrationBasis(String basis, String named, String currency, long covered, long excluded,
                                      Map<?, ?> fx) {

        static ConcentrationBasis of(Map<String, Object> v) {
            Object raw = v == null ? null : v.get("basis");
            String named = raw == null || String.valueOf(raw).isBlank() ? null : String.valueOf(raw).trim();
            if (named == null || !KNOWN_BASES.contains(named)) {
                return new ConcentrationBasis(null, named, null, 0, 0, null);
            }
            return new ConcentrationBasis(named, named, code(v.get("currency")),
                    v.get("coveredExposureCount") instanceof Number n ? n.longValue() : 0,
                    v.get("excludedExposureCount") instanceof Number x ? x.longValue() : 0,
                    v.get("fxSnapshot") instanceof Map<?, ?> fx ? fx : null);
        }

        boolean known() {
            return basis != null;
        }

        /** The view names a basis, but not one this reading knows. */
        boolean unread() {
            return named != null && basis == null;
        }

        private Object snapshotVersion() {
            return fx == null ? null : fx.get("snapshotVersion");
        }

        /** Every amount is in {@link #currency()} — over the convertible exposures only when {@link #partial()}. */
        boolean inOneCurrency() {
            return known() && currency != null;
        }

        boolean partial() {
            return "FX_UNAVAILABLE".equals(basis);
        }

        /** {@code "EAD ₹2,500 Cr, each exposure's EAD converted into INR at limit-service's governed FX (rate snapshot v3)"}. */
        String total(CopilotService f, Double totalExposure) {
            if (currency == null) {
                return "EAD not stated: portfolio-service could not establish the currency this view is stated in, so it "
                        + "assessed no exposure";
            }
            String amount = "EAD " + f.money(currency, totalExposure);
            if ("SINGLE_CURRENCY".equals(basis)) return amount + ", all " + currency;
            if ("FX_CONVERTED".equals(basis)) {
                return amount + ", each exposure's EAD converted into " + currency + " at limit-service's governed FX"
                        + (snapshotVersion() == null ? "" : " (rate snapshot v" + snapshotVersion() + ")");
            }
            return amount + " over the " + covered + " exposure(s) convertible into " + currency + "; " + excluded
                    + " excluded, as " + leftOutBecause(fx, currency);
        }

        /** Said after the totals of a partial view: its shares and HHI are over the convertible exposures only. */
        String coverageNote() {
            return partial() && currency != null
                    ? " Shares and HHI are measured over those " + covered + " exposure(s) only." : "";
        }

        /** The label a breach list carries: {@code "amounts in INR, converted at limit-service's governed FX"}. */
        String amountsLabel() {
            if ("FX_CONVERTED".equals(basis)) return "amounts in " + currency + ", converted at limit-service's governed FX";
            if (partial()) return "amounts in " + currency + ", over the " + covered + " convertible exposure(s)";
            return "amounts in " + currency;
        }
    }

    /**
     * Staging for a book stated in one currency: {@code "Stage 1 141 exposures, ₹83.66 Cr · ..."}. Each
     * stage's provision is the summary's own stated figure (in {@code ccy}); a stage it could not state reads
     * "not stated".
     */
    private String statedStagingSentence(Map<String, Object> countByStage, Map<String, Object> provisionByStage,
                                         String ccy) {
        java.util.LinkedHashSet<String> stages = new java.util.LinkedHashSet<>();
        if (countByStage != null) stages.addAll(countByStage.keySet());
        if (provisionByStage != null) stages.addAll(provisionByStage.keySet());
        if (stages.isEmpty()) return "—";
        List<String> parts = new ArrayList<>();
        for (String stage : stages) {
            StringBuilder p = new StringBuilder(stageLabel(stage));
            Object n = countByStage == null ? null : countByStage.get(stage);
            if (n instanceof Number c) {
                p.append(' ').append(num(c.doubleValue())).append(c.doubleValue() == 1 ? " exposure" : " exposures");
            }
            Object v = provisionByStage == null ? null : provisionByStage.get(stage);
            p.append(n instanceof Number ? ", " : " ").append(v instanceof Number amt ? money(ccy, amt.doubleValue()) : "not stated");
            parts.add(p.toString());
        }
        return String.join(" · ", parts);
    }

    /** Render a {key → number} map verbatim (counts, ages) in key order. */
    private String numMap(Object mapObj) {
        if (!(mapObj instanceof Map<?, ?> m) || m.isEmpty()) return "—";
        return m.entrySet().stream()
                .map(e -> e.getKey() + " " + (e.getValue() instanceof Number nn ? num(nn.doubleValue()) : String.valueOf(e.getValue())))
                .collect(Collectors.joining(", "));
    }

    private Composed kyc(String ref) {
        Map<String, Object> cp = counterpartyFor(ref);
        if (cp == null) return needRef();
        return Composed.of("%s: CDD tier %s, KYC %s, re-KYC due %s.".formatted(str(cp, "legalName"),
                str(cp, "cddTier"), str(cp, "kycStatus"), str(cp, "reKycDueDate")), true,
                List.of(new Citation("counterparty-service", "/api/counterparties/" + str(cp, "id"), "cddTier,kycStatus")));
    }

    private Composed screening(String ref) {
        Map<String, Object> cp = counterpartyFor(ref);
        if (cp == null) return needRef();
        List<Map<String, Object>> hits = up.screening(dbl(cp, "id").longValue());
        if (hits.isEmpty()) return Composed.of("No screening hits recorded for %s.".formatted(str(cp, "legalName")), true, List.of());
        String joined = String.join("; ", hits.stream().map(h -> "%s [%s, %s]".formatted(
                str(h, "listSource"), str(h, "severity"), str(h, "disposition"))).toList());
        return Composed.of("%d hit(s) for %s: %s. Disposition is a named human action.".formatted(
                hits.size(), str(cp, "legalName"), joined), true,
                List.of(new Citation("counterparty-service", "/api/counterparties/" + str(cp, "id") + "/screening", "listSource,severity,disposition")));
    }

    private Composed ubo(String ref) {
        Map<String, Object> cp = counterpartyFor(ref);
        if (cp == null) return needRef();
        List<Map<String, Object>> nodes = up.ubo(dbl(cp, "id").longValue());
        List<Map<String, Object>> ubos = nodes.stream().filter(n -> Boolean.TRUE.equals(n.get("ubo"))).toList();
        if (ubos.isEmpty()) return Composed.of("No beneficial owners ≥ threshold resolved for %s.".formatted(str(cp, "legalName")), true, List.of());
        String joined = String.join("; ", ubos.stream().map(n -> "%s (%s)".formatted(
                str(n, "name"), pct(dbl(n, "effectiveOwnership")))).toList());
        return Composed.of("UBO(s) for %s: %s.".formatted(str(cp, "legalName"), joined), true,
                List.of(new Citation("counterparty-service", "/api/counterparties/" + str(cp, "id") + "/ubo", "name,effectiveOwnership,ubo")));
    }

    // --------------------------------------------------------------- helpers

    private Map<String, Object> counterpartyFor(String ref) {
        if (ref == null) return null;
        Map<String, Object> ci = up.creditInputs(ref);
        if (ci == null || ci.get("counterpartyId") == null) return null;
        return up.counterparty(dbl(ci, "counterpartyId").longValue());
    }

    private boolean isAction(String q) {
        return ACTION_PHRASES.stream().anyMatch(q::contains);
    }

    /**
     * Keyword-first intent detection. Cross-cutting / book-wide phrasing is routed to the
     * book-wide intents BEFORE the single-subject ones, so "which deals breach covenants?"
     * resolves to the portfolio list, not a single-deal covenant read. The book-wide intents
     * are separate enum values (not a mode flag on the narrow ones) so persona-scoping stays
     * least-privilege — a book-wide topic an RM/GUEST cannot see is refused at the scope gate.
     */
    private Intent detectIntent(String q, String ref) {
        boolean wide = isBookWide(q);

        // ---- help / glossary (specific phrasing; carries no book data) ----
        if (has(q, "what can you", "what can i ask", "how do you work", "how are you governed",
                "who are you", "your capabilities", "how does credit intel", "how does the copilot",
                "how are you governed")) return Intent.EXPLAIN;
        if (has(q, "define ", "definition of", "what does ", "what is a ", "what is an ", "glossary",
                "meaning of", "what's a ", "stand for", "what is raroc", "what is ecl")) return Intent.DEFINITIONAL;

        // ---- explicit book-wide topics (no single-subject equivalent) ----
        if (has(q, "watchlist")) return Intent.EWS_WATCHLIST;
        if (has(q, "raroc variance", "variance", "actual vs projected", "projected vs actual",
                "below projected", "model fit", "raroc tracking")) return Intent.RAROC_VARIANCE;
        // "below hurdle" is book-wide only when the phrasing is cross-cutting; a single-deal
        // "is this below hurdle?" stays PRICING (deal-scoped, RM-answerable). A cross-cutting
        // hurdle question ("which deals are below the RAROC hurdle across the book?") routes
        // book-wide even though "raroc"/"hurdle" would otherwise fall through to single-deal PRICING.
        if (has(q, "below hurdle", "below the hurdle", "below the raroc hurdle", "raroc hurdle")
                || (wide && has(q, "hurdle"))) return wide ? Intent.RAROC_VARIANCE : Intent.PRICING;
        if (has(q, "tat", "turnaround", "turn-around", "turn around", "cycle time", " sla", "throughput",
                "ageing", "aging", "pipeline")) return Intent.MIS_TAT;
        if (has(q, "queue", "pending", "inbox", "backlog", "awaiting", "for approval", "to approve",
                "outstanding approval", "work item")) return Intent.QUEUES;
        if (has(q, "export", "downstream", "erm feed", "finance-gl", "finance gl", " cpr", "crilc",
                "regulatory return", "reporting feed", "canonical feed")) return Intent.EXPORTS;
        if (has(q, "peer", "cohort", "benchmark")) return Intent.PEER_COMPARE;
        if (has(q, "country limit", "department limit", "dept limit", "fi transaction", "limit override",
                "override queue", "limit tree", "limit headroom", "country exposure")) return Intent.LIMITS;

        // ---- exposure / concentration book-wide ----
        if (has(q, "total exposure", "exposure by", "exposure across", "total ead", "largest exposure",
                "biggest exposure", "composition", "book composition")) return Intent.PORTFOLIO_EXPOSURE;
        if (has(q, "concentration", "hhi", "by sector", "by geography", "by region", "by industry",
                "single-name", "single name")) return Intent.CONCENTRATION_DIM;

        // ---- covenants: breach list (book) vs single-deal ----
        if (has(q, "covenant")) {
            if (wide || has(q, "breach", "breaches", "breached", "overdue", "tracking")) return Intent.COVENANT_BREACH_LIST;
            return Intent.COVENANTS;
        }

        // ---- single-subject topics (existing), with wide overrides ----
        if (has(q, "rwa", "risk weight", "capital requirement", "regulatory capital")) return Intent.CAPITAL;
        if (has(q, "raroc", "pricing", "interest rate", "price", "hurdle", "spread over")) return Intent.PRICING;
        // Rating-override governance statistics are a BOOK-WIDE analytics intent (override rate by
        // segment) — distinct from a single-deal rating read, and least-privilege-scoped away from
        // ANALYST/APPROVER. Route an override/overridden question to OVERRIDE_STATS when it is
        // book-wide or ref-less; a specific-deal "why was THIS overridden?" (a ref present, not wide)
        // falls through to the deal-scoped RATING read below.
        if (has(q, "override", "overridden") && (wide || ref == null)) return Intent.OVERRIDE_STATS;
        if (has(q, "rating", "grade", "pd", "score", "notch", "override", "overridden")) return Intent.RATING;
        if (has(q, "ecl", "provision", "staging", "stage ", "ifrs", "irac", "impair")) return Intent.ECL;
        if (has(q, "ews", "early warning", "signal")) return wide ? Intent.EWS_WATCHLIST : Intent.EWS;
        if (has(q, "limit", "headroom")) return Intent.LIMITS;
        if (has(q, "screening", "sanction", "pep", "adverse media", "hit")) return Intent.SCREENING;
        if (has(q, "ubo", "beneficial owner", "ownership", "control")) return Intent.UBO;
        if (has(q, "kyc", "cdd", "onboard", "re-kyc")) return Intent.KYC;
        if (has(q, "ebitda", "leverage", "dscr", "ratio", "financ", "coverage")) return Intent.SPREAD;
        if (has(q, "decision", "authority", "doa", "approved", "who approves", "committee")) return Intent.DECISION;
        if (has(q, "portfolio", "book ", "whole book", "stress")) return Intent.PORTFOLIO;
        if (has(q, "summari", "overview", "status", "tell me about", "describe", "what is the deal", "snapshot"))
            return wide ? Intent.PORTFOLIO_EXPOSURE : Intent.SUMMARY;
        // final knowledge fallback
        if (has(q, "explain", "why", "how does")) return Intent.EXPLAIN;
        return Intent.UNKNOWN;
    }

    /** Cross-cutting markers that force a book-wide reading of an otherwise single-subject topic. */
    private boolean isBookWide(String q) {
        return has(q, "across", "book-wide", "book wide", "portfolio", "which deal", "which obligor",
                "list all", "all deals", "all obligors", "every deal", "top ", "by sector",
                "by geography", "by region", "by industry", "by segment", "by grade", "whole book");
    }

    private boolean has(String q, String... needles) {
        for (String n : needles) if (q.contains(n)) return true;
        return false;
    }

    /**
     * The question as the keyword rules read it: lowercased, each deal reference replaced by {@link #REF_MARK}.
     * A reference's last six characters are random letters and digits (helix-common {@code References}), so they
     * can spell a keyword ("KYC", "CDD", "PD", "HIT", "ECL", "EWS", "DOA", "UBO", "PEP", "RWA", "HHI", "TAT", "CAD",
     * "MER", "SME"...). Read raw, "Summarise HLX-2026-KYC0D1" was a KYC question, refused for an analyst, and
     * "HLX-2026-00BOOK this week" read as "book this". Replacing a reference can only remove a match that the
     * reference's own characters made: a needle the person's words spell is still there. The copilot resolves no
     * other reference shape, so only the deal reference is replaced. The instruction scan ({@code PromptSafety})
     * and the model prompt keep the original question: a reference can neither complete a directive nor needs
     * hiding from the model, and removing it could break a directive the person wrote around it.
     */
    static String keywordText(String question) {
        if (question == null) return "";
        return DEAL_REF.matcher(question).replaceAll(REF_MARK).toLowerCase(Locale.ROOT);
    }

    private String resolveRef(AskRequest req) {
        if (req.reference() != null && !req.reference().isBlank()) return req.reference().toUpperCase();
        Matcher m = DEAL_REF.matcher(req.question() == null ? "" : req.question());
        return m.find() ? m.group().toUpperCase() : null;
    }

    // The three answers below STATE an abstention (Theme C3, MISSING_INFORMATION) instead of guessing which deal
    // is meant or answering from nothing; the text is unchanged, the abstention rides on promptSafety.
    private Composed needRef() {
        return Composed.abstained("That's a single-deal question — name a deal reference (e.g. HLX-2026-XXXXXX) so I can "
                + "ground the answer. Or ask a book-wide question instead: total exposure, concentration, the EWS "
                + "watchlist, RAROC variance, pending queues or TAT.",
                Abstention.missing("No deal reference was named, so there is nothing to ground a single-deal answer on",
                        List.of()));
    }

    private Composed needRefWide(String topic, String bookAlt) {
        return Composed.abstained(("%s is a single-deal view — name a deal reference (e.g. HLX-2026-XXXXXX). For a book-wide "
                + "angle, ask e.g. \"%s\".").formatted(topic, bookAlt),
                Abstention.missing(topic + " needs a deal reference, and none was named", List.of()));
    }

    /**
     * C3: a figure the record does not hold is STATED as missing (MISSING_INFORMATION), never estimated. The
     * text and the grounded flag are unchanged (the absence is itself a grounded fact); the abstention rides on
     * the answer's promptSafety.
     */
    private Composed noFigure(String text, String reason, String what) {
        return new Composed(text, true, List.of(), null, Abstention.missing(reason, List.of(what)), null);
    }

    private Composed notFound(String ref) {
        return Composed.abstained("I couldn't find deal " + ref + ".",
                Abstention.missing("Deal " + ref + " is not on record, so nothing about it can be stated", List.of(ref)));
    }

    private CopilotAnswer answer(String persona, Role role, Intent intent, List<String> scope,
                                 String text, boolean grounded, String suggested, List<Citation> citations) {
        // Reached only for the UNKNOWN-intent help text, before retrieval and groundedRewrite: no
        // model is reachable from here, so the text is deterministic on every configuration.
        return new CopilotAnswer(persona, role.name(), intent.name(), text, grounded, false, null, suggested, citations,
                scope, false);
    }

    // ---- typed map readers (the upstream JSON is read defensively) ----

    @SuppressWarnings("unchecked")
    private Map<String, Object> sub(Map<String, Object> m, String k) {
        return m == null ? null : (m.get(k) instanceof Map<?, ?> v ? (Map<String, Object>) v : null);
    }

    @SuppressWarnings("unchecked")
    private List<Map<String, Object>> list(Map<String, Object> m, String k) {
        return m != null && m.get(k) instanceof List<?> v ? (List<Map<String, Object>>) v : List.of();
    }

    private String str(Map<String, Object> m, String k) {
        Object v = m == null ? null : m.get(k);
        return v == null ? "—" : v.toString();
    }

    private Double dbl(Map<String, Object> m, String k) {
        Object v = m == null ? null : m.get(k);
        return v instanceof Number n ? n.doubleValue() : 0.0;
    }

    /** The number, or null when it is absent or not stated: a not-stated figure must never read as 0. */
    private Double dblOrNull(Map<String, Object> m, String k) {
        Object v = m == null ? null : m.get(k);
        return v instanceof Number n ? n.doubleValue() : null;
    }

    /**
     * Compact rupee formatting, for an amount whose record says it is INR — reached ONLY through
     * {@link #money(String, Double)}: the Indian scale (Cr = crore = 1e7, L = lakh = 1e5) so a book-level figure
     * reads as "₹26,084.6 Cr", not a 12-digit run. Trailing zero decimals are trimmed. It used to be the
     * one-argument {@code money(Double)} every handler called, which put '₹' on AED and USD deal amounts.
     */
    private String rupees(double v) {
        double abs = Math.abs(v);
        String sign = v < 0 ? "-" : "";
        if (abs >= 1e7) return sign + "₹" + trim(abs / 1e7) + " Cr";
        if (abs >= 1e5) return sign + "₹" + trim(abs / 1e5) + " L";
        return sign + "₹" + String.format(Locale.UK, "%,.0f", abs);
    }

    /**
     * The copilot's ONE money formatter — every amount names the currency its own record states. INR in the
     * rupee form above ({@code ₹83.66 Cr}); any other currency by its ISO code on the international scale
     * ({@code AED 1.2 Mn}, {@code USD 3.4 Bn}) — never a rupee symbol on a non-INR amount. A null currency (the
     * record could not be read) is the plain grouped number, with no symbol; the answer then says so.
     */
    private String money(String ccy, Double v) {
        if (v == null) return "—";
        if (ccy != null && "INR".equalsIgnoreCase(ccy.trim())) return rupees(v);
        double abs = Math.abs(v);
        String sign = v < 0 ? "-" : "";
        String amount = abs >= 1e9 ? trim(abs / 1e9) + " Bn"
                : abs >= 1e6 ? trim(abs / 1e6) + " Mn"
                : String.format(Locale.UK, "%,.0f", abs);
        return ccy == null || ccy.isBlank() ? sign + amount : sign + ccy.trim().toUpperCase(Locale.ROOT) + " " + amount;
    }

    /** Group with up to two decimals, dropping trailing zeros ("26,084.60" -> "26,084.6"). */
    private String trim(double v) {
        String s = String.format(Locale.UK, "%,.2f", v);
        if (s.contains(".")) s = s.replaceAll("0+$", "").replaceAll("\\.$", "");
        return s;
    }

    private String pct(Double v) {
        return v == null ? "—" : String.format(Locale.UK, "%.2f%%", v * 100);
    }

    private String num(Double v) {
        if (v == null) return "—";
        return v == Math.rint(v) ? String.valueOf(v.longValue()) : String.format(Locale.UK, "%.2f", v);
    }
}
