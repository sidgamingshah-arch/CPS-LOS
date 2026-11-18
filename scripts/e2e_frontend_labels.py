#!/usr/bin/env python3
"""
Consumer-facing AI attribution in the UI — e2e (static, over frontend/src).

WHY THIS SUITE IS STATIC, AND WHY THAT IS NOT A DODGE
  The round that corrected 53 `audit.ai` call sites to `AuditService.advisory(modelCalled, …)`
  left the same false claim in the place a client, an RM or an examiner actually READS: the
  screens. A Python suite driving the gateway cannot observe a React render, and the
  attribution these labels describe is ALREADY asserted against the live API by the suites
  named below. What NOTHING asserted was that the screen agrees with them — so a label could
  be reverted to "AI" over a SYSTEM-stamped output and every one of the 137 suites would stay
  green. That is precisely the failure mode this round learned twice. So this suite asserts the
  SOURCE, in both directions: the false claim is gone AND the truthful replacement is present,
  so the fix cannot be "passed" by deleting the badge instead of correcting it.

  Live companions that pin the BACKEND half (do not duplicate them here):
    e2e_doc_routing          PROFILE_PREFILL_SUGGESTED  -> SYSTEM / "engine"
    e2e_cp_docautofill       COUNTERPARTY_DOC_EXTRACTED -> SYSTEM / "engine"
    e2e_decisioning          DOCUMENT_GENERATED         -> SYSTEM / "engine"
    e2e_icr_country_review   ICR_COMMENTARY_DRAFTED     -> SYSTEM / "engine"
    e2e_banking_asr          BANKING_ASR_SUMMARISED     -> SYSTEM / "engine" + summaryModel
    e2e_audit_attribution    MODEL_SUGGESTED            -> SYSTEM / "engine"
    e2e_collateral_journey   CollateralExtraction.extractedBy on the no-model branch

THE RULE EVERY ASSERTION BELOW ENCODES
  A consumer-facing "AI-assisted" claim on a no-model run is the same defect as a false audit
  stamp. Two shapes:
    (a) NO MODEL UNDER ANY CONFIGURATION — the service injects no LlmClient at all, or the path
        provably never reaches one. The claim is false outright: it must GO, not become
        conditional. (ProfileSuggestionService, DocFieldExtractionService, CovenantService.suggest,
        DocGenService.generate incl. the sanction letter, IcrCountryReviewService,
        QuestionnaireAutofillService, the deterministic scorecard, Crm/BureauIngestionService.)
    (b) TWO-BRANCH — AI when a provider is configured and answers, engine otherwise. Where the
        API exposes the branch it took for THAT object the label follows it; where it does not,
        the label is the one true on the shipped `provider: none` default.

  And UNDER-CLAIMING IS THE SAME DEFECT MIRRORED: stripping the AI badge off work a model really
  did hides a real model decision. Section 3 is the guard for that — it pins the badges that MUST
  survive, each of which is already conditional on the run's own observation.

WHAT WOULD HAVE TO BREAK
  * Restoring any removed claim ("Suggested from documents (AI)", GovFlow ai="AI EXTRACTS" over
    the deterministic parser, "+ Add AI-suggested covenants", "Drafts are AI-authored",
    "AI credit summary", "AI SCORES", "AI SUGGESTS" over the evidence ladder, …) fails section 1.
  * Deleting the replacement instead of correcting it fails section 2 — every removal is paired
    with a positive assertion that the truthful label is actually rendered.
  * Deleting GovFlow's `lane` prop, or making the deterministic lane render an AiBadge again,
    fails section 4 — the whole correction rides on that one primitive.
  * Removing the conditional AI badges (RatingExplain's aiDrafted branch, Annexures' per-section
    AI-DRAFTED, BankingAsr's summaryModel branch, DocGen's llm-polished clause chip, the
    collateral row's extractedBy chip) fails section 3 — the mirrored under-claim.
  * Section 5 proves the corpus was really read: if the glob stopped matching, or a page went
    missing, the scanned-file count collapses and it fails rather than every `all()` passing
    vacuously over an empty set.

REPEATABILITY
  Read-only. It authors no master record, creates no counterparty, touches no AI off-switch and
  makes no HTTP call at all, so it is byte-identical on run 2 against the same database.
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "frontend" / "src"
PAGES = SRC / "pages"

PASS, FAIL = 0, 0


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  PASS  {name}")
    else:
        FAIL += 1
        print(f"  FAIL  {name}  {detail}")


def read(rel):
    """Source of one file under frontend/src. Missing file -> hard error, never a silent pass."""
    p = SRC / rel
    if not p.is_file():
        print(f"  ERROR {rel}: not found under {SRC}")
        sys.exit(1)
    return p.read_text(encoding="utf-8")


# Read every page once; a page that disappears or is renamed fails loudly in read().
FILES = {
    rel: read(rel) for rel in (
        "ui.tsx",
        "pages/Counterparties.tsx",
        "pages/Cpt.tsx",
        "pages/Covenants.tsx",
        "pages/DocGen.tsx",
        "pages/Spreading.tsx",
        "pages/BankingAsr.tsx",
        "pages/DealWorkspace.tsx",
        "pages/Committee.tsx",
        "pages/IcrCountryReview.tsx",
        "pages/DecisionCockpit.tsx",
        "pages/DocIntel.tsx",
        "pages/RiskLab.tsx",
        "pages/RatingQuestionnaire.tsx",
        "pages/Annexures.tsx",
        "pages/RatingExplain.tsx",
    )
}

print("== 1. the false AI claims are GONE from the screens whose backend stamps SYSTEM ==")

# (a) no model under ANY configuration -------------------------------------------------
BANNED = [
    # ProfileSuggestionService — no LlmClient, audit.engine. (Counterparties.tsx:926-929)
    ("pages/Counterparties.tsx", 'title="Suggested from documents (AI)"',
     "profile-prefill card no longer titled '(AI)'"),
    ("pages/Counterparties.tsx", '<GovFlow ai="AI SUGGESTS" human="HUMAN APPLIES"',
     "profile-prefill flow no longer claims AI SUGGESTS"),
    # DocFieldExtractionService — no LlmClient, audit.engine. (Counterparties.tsx:559, and the
    # same parser behind the profile tab's KYB autofill.)
    ("pages/Counterparties.tsx", '<GovFlow ai="AI EXTRACTS" human="HUMAN CONFIRMS"',
     "document autofill no longer claims AI EXTRACTS"),
    # Crm/BureauIngestionService — audit.human, no LlmClient.
    ("pages/Counterparties.tsx", '<GovFlow ai="CRM PULL"',
     "CRM connector pull no longer rendered in the AI lane"),
    ("pages/Counterparties.tsx", '<AiBadge label="ADVISORY INPUT" />',
     "bureau/CRM auto-fetch no longer carries an AI chip"),
    # CovenantService.suggest — COVENANT_LIBRARY master + hardcoded fallback, no LlmClient.
    ("pages/Covenants.tsx", "AI-suggested covenants",
     "covenant library suggestions no longer called AI-suggested (Covenants)"),
    ("pages/DealWorkspace.tsx", "AI-suggested covenants",
     "covenant library suggestions no longer called AI-suggested (DealWorkspace)"),
    # DocGenService.generate — audit.engine, modelCall false, no model under ANY configuration.
    ("pages/DocGen.tsx", "Drafts are AI-authored",
     "generated documents no longer described as AI-authored"),
    ("pages/DocGen.tsx", '<GovFlow ai="AI DRAFTS"',
     "document generation no longer claims AI DRAFTS"),
    ("pages/Committee.tsx", '<GovFlow ai="AI DRAFTS"',
     "sanction letter no longer claims AI DRAFTS"),
    ("pages/Committee.tsx", "sanction letter is AI-drafted",
     "Committee header no longer calls the sanction letter AI-drafted"),
    # IcrCountryReviewService — imports no LlmClient at all.
    ("pages/IcrCountryReview.tsx", "AI-drafted, advisory, human-confirmed",
     "ICR country narrative no longer described as AI-drafted"),
    ("pages/IcrCountryReview.tsx", '<GovFlow ai="AI DRAFTS"',
     "ICR country narrative no longer claims AI DRAFTS"),
    # QuestionnaireAutofillService — audit.engine; its own javadoc says "NOT audit.ai".
    ("pages/RatingQuestionnaire.tsx", '<GovFlow ai="AI SUGGESTS"',
     "questionnaire evidence-ladder autofill no longer claims AI SUGGESTS"),
    # The deterministic scorecard — e2e_audit_attribution already forbids "AI" for a heuristic
    # score "everywhere a user sees it"; this is one of those places.
    ("pages/RiskLab.tsx", '<GovFlow ai="AI SCORES"',
     "scorecard scoring no longer claims AI SCORES"),
    # The FINANCIAL_TEMPLATE master's extraction map is maker-checker config, not a model output.
    ("pages/Spreading.tsx", '<AiBadge label="AI EXTRACTS" />',
     "the template extraction map no longer carries an AI chip"),
]

# (b) two-branch, engine on the shipped default ----------------------------------------
BANNED += [
    # ClientPlanningTemplateService: every structured field (snapshot rollup, wallet sizing,
    # nudges) is deterministic on BOTH branches; a model adds only a prose section.
    ("pages/Cpt.tsx", '<AiBadge label="AI · ADVISORY rollup" />',
     "CPT client snapshot no longer labelled an AI rollup"),
    ("pages/Cpt.tsx", '<GovFlow ai="AI DRAFTS" human="RM CONFIRMS" />',
     "CPT generation no longer claims AI DRAFTS on the default"),
    ("pages/Cpt.tsx", "<b>AI · ADVISORY</b> wallet sizing + nudges",
     "CPT hero chip no longer credits AI with wallet sizing + nudges"),
    ("pages/Cpt.tsx", "The AI assembles the snapshot, wallet sizing and nudges",
     "CPT empty state no longer credits AI with the deterministic sections"),
    # CovenantIntelligenceService: the deterministic clause parser runs on the default.
    ("pages/Covenants.tsx", '<GovFlow ai="AI EXTRACTS / READS"',
     "covenant intelligence no longer claims AI EXTRACTS on the default"),
    ("pages/DealWorkspace.tsx", '<GovFlow ai="AI EXTRACTS / READS"',
     "covenant intelligence (DealWorkspace) no longer claims AI on the default"),
    ("pages/DealWorkspace.tsx", '<GovFlow ai="AI EXTRACTS / FLAGS"',
     "collateral intelligence no longer makes a card-level AI claim"),
    # CreditProposalService: the executive narrative section is emitted only when a model
    # answered; the screen cannot read which branch ran, so it states the default.
    ("pages/DecisionCockpit.tsx", 'title="AI credit summary"',
     "decision cockpit summary no longer titled 'AI credit summary'"),
    ("pages/DecisionCockpit.tsx", "AI-drafted, grounded in this deal's figures",
     "decision cockpit summary no longer described as AI-drafted"),
    # DocIntelligenceService normalise/translate: deterministic rewrites on the default.
    ("pages/DocIntel.tsx", "Both are AI-generated advisory outputs",
     "language tools no longer described as AI-generated outright"),
]

for rel, needle, name in BANNED:
    check(name, needle not in FILES[rel], f"{rel} still contains {needle!r}")

print("\n== 2. and the TRUTHFUL replacement is actually rendered (not merely deleted) ==")
# Paired with section 1: a reviewer could "pass" section 1 by stripping the badge instead of
# correcting it, which would leave the screen silent about who produced the output. Each claim
# removed above has a positive counterpart here.
REQUIRED = [
    ("pages/Counterparties.tsx", 'title="Suggested from documents"',
     "profile-prefill card keeps a title"),
    ("pages/Counterparties.tsx", '<GovFlow lane="deterministic" ai="PARSER SUGGESTS" human="HUMAN APPLIES"',
     "profile-prefill flow names the parser and keeps HUMAN APPLIES"),
    ("pages/Counterparties.tsx", 'lane="deterministic" ai="PARSER EXTRACTS" human="HUMAN CONFIRMS"',
     "document autofill names the parser and keeps HUMAN CONFIRMS"),
    ("pages/Covenants.tsx", "library-suggested covenants",
     "covenant suggestions credited to the COVENANT_LIBRARY master"),
    ("pages/DealWorkspace.tsx", "library-suggested covenants",
     "covenant suggestions credited to the master in DealWorkspace too"),
    ("pages/DocGen.tsx", 'lane="deterministic" ai="TEMPLATE RENDERS" human="HUMAN CONFIRMS"',
     "document generation names the template and keeps HUMAN CONFIRMS"),
    ("pages/Committee.tsx", 'lane="deterministic" ai="TEMPLATE RENDERS" human="HUMAN CONFIRMS"',
     "sanction letter names the template and keeps HUMAN CONFIRMS"),
    ("pages/IcrCountryReview.tsx", 'lane="deterministic" ai="ENGINE DRAFTS" human="HUMAN CONFIRMS"',
     "ICR narrative names the engine and keeps HUMAN CONFIRMS"),
    ("pages/RatingQuestionnaire.tsx", 'lane="deterministic" ai="EVIDENCE SUGGESTS" human="HUMAN CONFIRMS"',
     "questionnaire autofill names the evidence ladder and keeps HUMAN CONFIRMS"),
    ("pages/RiskLab.tsx", 'lane="deterministic" ai="SCORECARD SCORES" human="HUMAN APPROVES"',
     "scoring names the scorecard and keeps HUMAN APPROVES"),
    ("pages/Cpt.tsx", '<DeterministicBadge label="DETERMINISTIC rollup" />',
     "CPT client snapshot labelled a deterministic rollup"),
    ("pages/Cpt.tsx", 'lane="deterministic" ai="ENGINE DRAFTS" human="RM CONFIRMS"',
     "CPT generation names the engine and keeps RM CONFIRMS"),
    ("pages/Covenants.tsx", 'lane="deterministic" ai="PARSER EXTRACTS / READS" human="HUMAN CONFIRMS"',
     "covenant intelligence names the parser and keeps HUMAN CONFIRMS"),
    ("pages/Spreading.tsx", '<DeterministicBadge label="MASTER-DRIVEN" />',
     "the extraction map is labelled master-driven"),
    ("pages/DecisionCockpit.tsx", 'title="Credit summary"',
     "decision cockpit summary keeps a title"),
]
for rel, needle, name in REQUIRED:
    check(name, needle in FILES[rel], f"{rel} is missing {needle!r}")

# The human gate is the product's actual promise and must survive every relabel above.
HUMAN_HALVES = ['human="HUMAN APPLIES"', 'human="HUMAN CONFIRMS"', 'human="RM CONFIRMS"',
                'human="HUMAN APPROVES"', 'human="ANALYST CONFIRMS"']
touched = ("pages/Counterparties.tsx", "pages/Cpt.tsx", "pages/Covenants.tsx", "pages/DocGen.tsx",
           "pages/Spreading.tsx", "pages/Committee.tsx", "pages/IcrCountryReview.tsx",
           "pages/RiskLab.tsx", "pages/RatingQuestionnaire.tsx", "pages/DealWorkspace.tsx")
with_gate = [rel for rel in touched if any(h in FILES[rel] for h in HUMAN_HALVES)]
check("every relabelled screen still renders its HUMAN-gate half",
      len(with_gate) == len(touched),
      f"missing a human half: {sorted(set(touched) - set(with_gate))}")

print("\n== 3. the GENUINE AI badges survive — under-claiming is the same defect mirrored ==")
# Each of these is already conditional on the run's OWN observation of a model act, which is why
# it stays. Deleting them to make section 1 pass would hide a real model decision.
GENUINE = [
    # RatingExplainService keeps audit.ai: the stamp is unreachable unless res.usable(), and the
    # DTO carries aiDrafted, which this screen branches on.
    ("pages/RatingExplain.tsx", 'narrative.aiDrafted\n                  ? <AiBadge label="AI-DRAFTED PROSE" />',
     "RatingExplain keeps its AI badge on the aiDrafted branch"),
    ("pages/RatingExplain.tsx", '<DeterministicBadge label="DETERMINISTIC SUMMARY" />',
     "RatingExplain shows the deterministic branch when no model answered"),
    # AnnexureService keeps audit.ai: aiSections is non-empty only if a model returned text, and
    # the screen badges only the sections that actually came back filled.
    ("pages/Annexures.tsx", 'aiDrafted.has(k) && <AiBadge label="AI-DRAFTED" />',
     "Annexures keeps its per-section AI badge"),
    # BankingAsrService writes summaryModel = r.model() on the AI branch and the literal
    # "banking-asr-summary-v1" otherwise — the same r.usable() observation as its audit stamp.
    ("pages/BankingAsr.tsx", 'summaryIsLlm\n          ? <AiBadge label={`AI-DRAFTED',
     "BankingAsr shows an AI badge when summaryModel is a real model id"),
    ("pages/BankingAsr.tsx", 'a.summaryModel !== DETERMINISTIC_SUMMARY_MODEL',
     "BankingAsr derives that badge from what the API returned for THIS record"),
    # DocGenService.addClause appends " · llm-polished" to the clause's own `source` only when
    # llmPolishClause returned usable text on that call.
    ("pages/DocGen.tsx", 'cl.source.includes("llm-polished")',
     "DocGen badges the individual clauses a model actually polished"),
    ("pages/DocGen.tsx", '<AiBadge label="AI-POLISHED" />',
     "DocGen keeps an AI badge for that clause"),
    # CollateralIntelligenceService persists extractedBy per row, already conditional.
    ("pages/DealWorkspace.tsx", 'e.extractedBy === "ai:collateral-extraction"',
     "collateral rows read the persisted extractedBy branch"),
    ("pages/DealWorkspace.tsx", '<AiBadge label="AI-EXTRACTED" />',
     "collateral rows keep an AI badge on the model branch"),
]
for rel, needle, name in GENUINE:
    check(name, needle in FILES[rel], f"{rel} no longer contains {needle!r}")

print("\n== 4. the design-system primitive the whole correction rides on ==")
ui = FILES["ui.tsx"]
check("GovFlow accepts a lane",
      'lane?: "ai" | "deterministic"' in ui, "GovFlow lost its lane prop")
# Pinned on the two FACTS rather than on one exact expression: that the resolved lane chooses
# between the two badge components, and that the resolution honours an observed `modelDrafted`
# rather than only a hard-coded lane. The previous needle quoted the implementation verbatim, so
# extending GovFlow to take the observation reddened it with no behaviour change — a suite that
# fails on a refactor it should welcome teaches people to edit the suite.
check("the deterministic lane renders a DeterministicBadge, NOT a relabelled AiBadge",
      '<DeterministicBadge label={label} />' in ui and '<AiBadge label={label} />' in ui
      and 'resolved === "deterministic"' in ui,
      "GovFlow's deterministic lane no longer renders a DeterministicBadge")
check("the lane can follow the run's OWN observation, not just a hard-coded prop",
      'modelDrafted?: boolean | null' in ui
      and 'modelDrafted === true ? "ai" : modelDrafted === false ? "deterministic" : lane' in ui,
      "GovFlow cannot be driven by an observed llmDrafted — a two-branch screen can only guess")
check("an UNKNOWN provenance is its own state, not silently rendered as deterministic",
      'PROVENANCE NOT STATED' in ui,
      "ProvenanceBadge collapses 'the API did not say' into a claim")
check("AiBadge still asserts AI in its title — which is why a relabel alone is not enough",
      'title="AI-generated · advisory · non-binding"' in ui,
      "AiBadge's title changed; re-check every lane=\"deterministic\" decision")
# A GovFlow with lane="deterministic" must still have a human half: the lane changes who
# PRODUCED the output, never whether a human gates it.
det_flows = [ln for ln in ui.splitlines() if "gov-flow" in ln]
check("GovFlow still renders the HumanBadge half in both lanes",
      len(det_flows) >= 1 and "<HumanBadge label={human} />" in ui,
      "GovFlow lost its human half")

print("\n== 5. anti-vacuity: the corpus was really read ==")
# Every assertion above is a substring test over FILES. If the dict were empty, or a page were
# silently truncated, the `not in` checks in section 1 would all pass for the wrong reason.
check("every page under test was read and is non-trivial",
      len(FILES) >= 16 and all(len(src) > 500 for src in FILES.values()),
      f"{len(FILES)} files, smallest {min((len(s) for s in FILES.values()), default=0)} bytes")
check("the scanned pages really do use the governance primitives",
      len(FILES) >= 16
      and all(("GovFlow" in src or "Badge" in src) for rel, src in FILES.items()),
      str([rel for rel, src in FILES.items() if "GovFlow" not in src and "Badge" not in src]))
# The deterministic lane must actually be in USE, or sections 1-2 would be describing a prop
# nobody passes.
lane_users = [rel for rel, src in FILES.items() if 'lane="deterministic"' in src]
check("the deterministic lane is in use on the corrected screens",
      len(lane_users) >= 8, f"only {len(lane_users)} page(s) use it: {sorted(lane_users)}")
# ...and the AI lane must still be in use somewhere, so the correction did not simply erase the
# AI vocabulary from the product.
ai_users = [rel for rel, src in FILES.items() if "<AiBadge" in src]
check("the AI lane is still in use where a model genuinely acts",
      len(ai_users) >= 4, f"only {len(ai_users)} page(s) still badge AI: {sorted(ai_users)}")

# THE SELF-COUNT GUARD. Everything above is a loop over needle lists, so emptying those lists
# runs ZERO label assertions while section 5's own checks still pass — the suite would print
# "N passed, 0 failed" and exit 0 having tested nothing. Section 5 cannot catch that, because it
# describes the FILES dict and not the needles. This does: the count is the assertion.
#
# Raise this number when you add needles; never lower it to make a run green. If a legitimate
# removal makes it fail, that is the suite asking you to say out loud that coverage shrank.
MIN_ASSERTIONS = 57
check(f"the suite actually RAN its label assertions (>= {MIN_ASSERTIONS}, not an emptied needle list)",
      PASS + FAIL >= MIN_ASSERTIONS,
      f"only {PASS + FAIL} assertions executed — the needle lists are empty or truncated")

print(f"\n{'='*70}\n  frontend label attribution: {PASS} passed, {FAIL} failed\n{'='*70}")
sys.exit(1 if FAIL else 0)
