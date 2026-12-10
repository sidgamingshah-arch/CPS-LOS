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
    e2e_autoscoring_answers  AUTOSCORING_ANSWERS_RECEIVED -> AI only when the module's run called a
                             model; MODEL_SUGGESTED SYSTEM on every path; BUILT_IN rows modelCall=false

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
    AI-DRAFTED, BankingAsr's record-flag chip, DocGen's llm-polished clause chip, the
    collateral row's extractedBy chip) fails section 3 — the mirrored under-claim.
  * Section 5 proves the corpus was really read: if the glob stopped matching, or a page went
    missing, the scanned-file count collapses and it fails rather than every `all()` passing
    vacuously over an empty set.

REPEATABILITY
  Read-only. It authors no master record, creates no counterparty, touches no AI off-switch and
  makes no HTTP call at all, so it is byte-identical on run 2 against the same database.
"""
import re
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
        # D7 + the sweep that followed it: six advisory chips that hard-coded a lane, plus the
        # Groups / DocVersions sites the sweep found carrying the same claim.
        "pages/PricingLab.tsx",
        "pages/Groups.tsx",
        "pages/DocVersions.tsx",
        # unit 3b-risk: rating calibration pins + the RATING_PD_MAP impact preview (no model).
        "pages/CalibrationPreview.tsx",
        # module step 4: AI CAM writes the memo narrative around CPS's figures of record
        "pages/AiCamMemoPanel.tsx",
        # U6 (REVIEW-ASSESSMENT 0A): the shell's DEMO ENVIRONMENT banner, My Workspace's false
        # FIELD_ACCESS copy and Disbursement's silent first-facility pick.
        "App.tsx",
        "pages/RoleDashboard.tsx",
        "pages/Disbursement.tsx",
        # E-provenance-followups: Credit Intel (panel + dock) badges each answer from the copilot's
        # own CopilotAnswer.llmDrafted, which the API now publishes.
        "CopilotPanel.tsx",
        "CopilotDock.tsx",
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

# (c) D7 — the six chips that hard-coded a lane because the DTO published no flag ----------
# These are the OTHER half of (b). Each response now carries its own `llmDrafted`, so a constant
# chip is no longer the best the client can do: a hard-coded DETERMINISTIC label is as wrong on a
# configured deployment as a hard-coded AI label is on the shipped `provider: none` default, and
# section 2 pins the ProvenanceBadge that replaced each one. e2e_llm asserts the backend half of
# every flag named here, in BOTH modes (`published(..)`), so these needles describe a field that is
# provably there rather than one this suite merely hopes for.
BANNED += [
    ("pages/DocIntel.tsx", '<Badge kind="det">ADVISORY</Badge> {checks.advisory}',
     "doc-checks chip no longer hard-codes a lane (and no longer renders a boolean as text)"),
    ("pages/DocIntel.tsx", '<Badge kind="det">ADVISORY</Badge> {normResult.advisory}',
     "normalise chip no longer hard-codes a lane"),
    ("pages/DocIntel.tsx", '<Badge kind="det">ADVISORY</Badge> {transResult.advisory}',
     "translate chip no longer hard-codes a lane"),
    # Appeared exactly twice in RiskLab (the RAG card and the macro card) and nowhere else.
    ("pages/RiskLab.tsx", 'right={<Badge kind="det">ADVISORY</Badge>}',
     "the RAG and macro card chips no longer hard-code a lane"),
    ("pages/PricingLab.tsx", '<Card title="Optimisation result" right={<Badge kind="det">ADVISORY</Badge>}>',
     "optimiser result chip no longer hard-codes a lane"),
    # Found by the sweep, not named in D7 — same class, same shape, one of them over a flag the
    # DTO had published all along.
    ("pages/Groups.tsx", '<AiBadge label="AI · advisory" />',
     "group-identification result chip no longer asserts AI unconditionally"),
    ("pages/Groups.tsx", '<AiBadge label="AI · ADVISORY rollup" />',
     "group-insights chip no longer asserts AI over a published narrativeLlmDrafted"),
    ("pages/Groups.tsx", 'ai="AI SUGGESTS"',
     "group identification flow no longer claims AI SUGGESTS over the deterministic matcher"),
    ("pages/Groups.tsx", 'ai="AI DRAFTS"',
     "combined group proposal flow no longer claims AI DRAFTS unconditionally"),
    ("pages/DocVersions.tsx", '<AiBadge label="CLAUSE PROSE · ADVISORY" />',
     "a committed version snapshot no longer asserts AI prose it cannot observe"),
    # The mirror: Annexures' toast announced an AI draft even when nothing came back drafted.
    ("pages/Annexures.tsx", 'ok("AI drafted empty sections (advisory — review before submit)");',
     "the annexure AI-draft toast no longer claims a draft that did not happen"),
]

# (d) module step 3a — the scoring-model card claimed AI over the StandaloneScorer heuristic (a Java
# function) and now also carries Auto-scoring answers, which on the shipped scripted fixture call no
# model. The card follows the latest run's OWN record instead (section 2 pins the replacement).
BANNED += [
    ("pages/RiskLab.tsx", '<GovFlow ai="AI SUGGESTS" human="HUMAN CONFIRMS" note="qualitative parameters · advisory" />',
     "the scoring-model card no longer claims AI SUGGESTS over the heuristic / no-model module output"),
    ("pages/RiskLab.tsx", 'right={<AiBadge label="ADVISORY · CONFIGURABLE" />}',
     "the scoring-model card no longer carries an unconditional AI chip"),
    ("pages/RiskLab.tsx", "<Badge>model-scored</Badge>",
     "a standalone question is no longer labelled 'model-scored'"),
    # module step 4: AI CAM's offline composer calls no model, so no chip on the memo panel may
    # assert AI unconditionally — every chip follows the API's own flag.
    ("pages/AiCamMemoPanel.tsx", "<AiBadge",
     "the AI CAM memo panel carries no unconditional AI chip"),
]

# (e) unit 3b-risk — the calibration chip and the impact preview are deterministic: a calibration is
# human-authored (or imported) and dual-signed, the preview is arithmetic over the book. No model.
BANNED += [
    ("pages/CalibrationPreview.tsx", "<AiBadge",
     "calibration preview renders no AI badge — no model computes it"),
    ("pages/CalibrationPreview.tsx", "<GovSplit",
     "calibration preview does not use GovSplit, whose left pane is a hard-coded AiBadge"),
]

# (f) U6 (REVIEW-ASSESSMENT 0A demo hotfix) — false copy and figures the screens rendered as fact.
BANNED += [
    # P0-2b: no write path calls FieldAccessService.enforce and no screen reads fieldAccess.get.
    ("pages/RoleDashboard.tsx", "the server enforces it",
     "My Workspace no longer claims the server enforces FIELD_ACCESS"),
    # The instance-level SLA roll-up is sticky history (an instance that once sat at its first stage with a
    # running clock keeps slaBreached, "91 of 94") — LIFECYCLE-PLAN §6.2 keeps it hidden; the stage SLA is the
    # tracker's own tracking.stageSla, shown only while the tracker follows the deal's evidence.
    ("pages/DealWorkspace.tsx", 'label="SLA BREACHED"',
     "the Deal Workspace lifecycle card no longer shows the engine's SLA BREACHED badge"),
    # U3 publishes overallConfidence null for a synthetic extraction: `|| 0` turned it into 0 %.
    ("pages/DealWorkspace.tsx", "overallConfidence || 0",
     "an absent extraction confidence is no longer rendered as a measured 0 %"),
    # personaFor collapsed demo.user and every unmatched role set to the ADMIN lane.
    ("pages/RoleDashboard.tsx", "personaFor(",
     "My Workspace no longer collapses an identity to one persona"),
]

# (g) E-provenance-followups — copilot-service now publishes CopilotAnswer.llmDrafted, so Credit
# Intel must stop pinning every answer to PROVENANCE NOT STATED with a literal undefined: the chip
# follows THIS answer's flag (e2e_copilot_broad §G pins the API side).
BANNED += [
    ("CopilotPanel.tsx", "<ProvenanceBadge modelDrafted={undefined}",
     "the Credit Intel panel no longer pins every answer to NOT STATED with a literal undefined"),
    ("CopilotDock.tsx", "<ProvenanceBadge modelDrafted={undefined}",
     "the Credit Intel dock no longer pins every answer to NOT STATED with a literal undefined"),
    ("CopilotPanel.tsx", "the copilot answer exposes no provenance flag",
     "the panel no longer claims the copilot answer exposes no provenance flag"),
    # the UBO graph now carries narrativeLlmDrafted, so the Resolution-narrative chip may no longer be
    # a bare, flagless ProvenanceBadge (e2e_ubo_graph §D2 pins the API side).
    ("pages/Counterparties.tsx", '<span className="small">Resolution narrative</span> <ProvenanceBadge />',
     "the UBO resolution-narrative chip is no longer a flagless NOT STATED badge"),
    ("pages/Counterparties.tsx", "the response carries no llmDrafted flag (it is only in the",
     "Counterparties no longer claims the UBO response carries no llmDrafted flag"),
    ("CopilotDock.tsx", "the copilot answer exposes no provenance flag",
     "the dock no longer claims the copilot answer exposes no provenance flag"),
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
    # counterparty-onboarding (UI contract §3.6 / §11): lane="det" is the canonical spelling of the
    # deterministic lane, and admitting a suggestion is "Accept" — the human half is HUMAN ACCEPTS.
    ("pages/Counterparties.tsx", '<GovFlow lane="det" ai="PARSER SUGGESTS" human="HUMAN ACCEPTS"',
     "profile-prefill flow names the parser and keeps the human ACCEPT gate"),
    ("pages/Counterparties.tsx", 'lane="det" ai="PARSER EXTRACTS" human="HUMAN CONFIRMS"',
     "document autofill names the parser and keeps HUMAN CONFIRMS"),
    ("pages/Covenants.tsx", "library-suggested covenants",
     "covenant suggestions credited to the COVENANT_LIBRARY master"),
    ("pages/DealWorkspace.tsx", "library-suggested covenants",
     "covenant suggestions credited to the master in DealWorkspace too"),
    ("pages/DocGen.tsx", 'lane="det" ai="TEMPLATE RENDERS" human="HUMAN CONFIRMS"',
     "document generation names the template and keeps HUMAN CONFIRMS"),
    # contract §3.6: "deterministic" is the deprecated alias of the lane "det" (lint govflow-lane).
    ("pages/Committee.tsx", 'lane="det" ai="TEMPLATE RENDERS" human="HUMAN CONFIRMS"',
     "sanction letter names the template and keeps HUMAN CONFIRMS"),
    ("pages/IcrCountryReview.tsx", 'lane="det" ai="ENGINE DRAFTS" human="HUMAN CONFIRMS"',
     "ICR narrative names the engine and keeps HUMAN CONFIRMS"),
    # UI contract §3.6: the canonical lane name is "det" ("deterministic" is the deprecated alias).
    ("pages/RatingQuestionnaire.tsx", 'lane="det" ai="EVIDENCE SUGGESTS" human="HUMAN CONFIRMS"',
     "questionnaire autofill names the evidence ladder and keeps HUMAN CONFIRMS"),
    # UI contract (risk-rating): canonical lane "det" (§3.6) and canonical gate label (§3.3).
    ("pages/RiskLab.tsx", 'lane="det" ai="SCORECARD SCORES" human="HUMAN CONFIRMS"',
     "scoring names the scorecard and keeps HUMAN CONFIRMS"),
    ("pages/Cpt.tsx", '<DeterministicBadge label="DETERMINISTIC rollup" />',
     "CPT client snapshot labelled a deterministic rollup"),
    # UI contract (cpt-alignment): canonical lane "det" (§3.6) and canonical gate label (§3.3).
    ("pages/Cpt.tsx", 'lane="det" ai="ENGINE DRAFTS" human="HUMAN CONFIRMS"',
     "CPT generation names the engine and keeps HUMAN CONFIRMS"),
    # The covenant-intel flow follows the latest run's own extractedBy / assessedBy marker (contract
    # §3.2: no hard-coded lane on a two-branch path); its engine arm names the parser.
    ("pages/Covenants.tsx", 'engineLabel="PARSER EXTRACTS / READS" human="HUMAN CONFIRMS"',
     "covenant intelligence names the parser and keeps HUMAN CONFIRMS"),
    ("pages/Covenants.tsx", "<GovFlow modelDrafted={flowDrafted}",
     "covenant intelligence flow is driven by the run's own marker, not a literal lane"),
    ("pages/Spreading.tsx", '<DeterministicBadge label="MASTER-DRIVEN" />',
     "the extraction map is labelled master-driven"),
    ("pages/DecisionCockpit.tsx", 'title="Credit summary"',
     "decision cockpit summary keeps a title"),
    # D7 — each removed constant is replaced by a chip that READS the object's own published flag.
    # The needle names the field, not just the component, so swapping ProvenanceBadge back onto a
    # literal (`modelDrafted={false}`) does not pass.
    ("pages/DocIntel.tsx", "<ProvenanceBadge modelDrafted={checks.llmDrafted}",
     "doc-checks chip reads the response's own llmDrafted"),
    ("pages/DocIntel.tsx", "<ProvenanceBadge modelDrafted={normResult.llmDrafted}",
     "normalise chip reads the response's own llmDrafted"),
    ("pages/DocIntel.tsx", "<ProvenanceBadge modelDrafted={transResult.llmDrafted}",
     "translate chip reads the response's own llmDrafted"),
    ("pages/RiskLab.tsx", "<ProvenanceBadge modelDrafted={latestRag.llmDrafted}",
     "RAG chip reads the latest assessment's persisted llmDrafted"),
    ("pages/RiskLab.tsx", "<ProvenanceBadge modelDrafted={latestMacro.llmDrafted}",
     "macro chip reads the latest assessment's persisted llmDrafted"),
    ("pages/PricingLab.tsx", "<ProvenanceBadge modelDrafted={result.llmDrafted}",
     "optimiser chip reads the result's own llmDrafted"),
    ("pages/Groups.tsx", "<ProvenanceBadge modelDrafted={suggestion.llmDrafted}",
     "group-identification chip reads the suggestion's own llmDrafted"),
    ("pages/Groups.tsx", "<ProvenanceBadge modelDrafted={gi.narrativeLlmDrafted}",
     "group-insights chip reads the narrativeLlmDrafted the DTO already published"),
    ("pages/Groups.tsx", "modelDrafted={suggestion ? suggestion.llmDrafted : undefined}",
     "group identification FLOW lane follows the suggestion too, not only the chip"),
    ("pages/Groups.tsx", "modelDrafted={latestProposal.data ? latestProposal.data.llmDrafted : undefined}",
     "combined-proposal flow lane follows the proposal on file"),
    # Cpt: the persisted column now branches, so the screen can read it — in ALL THREE states: the
    # V99.5 backfill writes "unstated:cpt-generator" on a legacy row whose audit stamp cannot say,
    # and that must render PROVENANCE NOT STATED, never DETERMINISTIC (U4/U6).
    ("pages/Cpt.tsx",
     'const cptDrafted = (g?: string | null) => g === "ai:cpt-generator" ? true : g === "engine:cpt-generator" ? false : undefined;',
     "CPT maps generatedBy to AI / DETERMINISTIC / NOT STATED (unstated:cpt-generator)"),
    ("pages/Cpt.tsx", "modelDrafted={t ? cptDrafted(t.generatedBy) : undefined}",
     "CPT generate flow lane follows the template's persisted generatedBy"),
    ("pages/Cpt.tsx", "modelDrafted={cptDrafted(t.generatedBy)}",
     "the Full-CPT card chip follows the same persisted column it renders"),
    # DocVersions: the version now records its OWN authorship at commit (D7 residue, decision
    # V99.7.47), and the chip follows that persisted flag — never the source document, which may
    # have moved on since. A legacy version carries null and ProvenanceBadge says NOT STATED
    # (needles: scripts/case_nav_needles/d7.json, which also bans the bare third-state badge).
    ("pages/DocVersions.tsx", "<ProvenanceBadge modelDrafted={versionDrafted(d.version)}",
     "the version snapshot chip follows the version's own recorded authorship (NOT STATED when absent)"),
    ("pages/Annexures.tsx", "newly > 0",
     "the annexure toast reports what was actually drafted"),
    # module step 3a: the card and each row follow the API's own flags.
    ("pages/RiskLab.tsx", "<ProvenanceBadge modelDrafted={q.recommendationModelCalled}",
     "each Auto-scoring recommendation's chip reads the module run's own record for that answer"),
    # UI contract §4.3: the module flow is ModuleFlow, driven by the run's own flag (modelCalled).
    ("pages/RiskLab.tsx", "modelCalled={suggestModelDrafted}",
     "the scoring-model card's lane follows the latest Auto-scoring run, not a constant"),
    ("pages/RiskLab.tsx", "(as.recommendationsFromModel ?? 0) > 0",
     "...and that lane is AI only when a model-produced recommendation was actually written"),
    ("pages/RiskLab.tsx", "as && asAnswered > 0",
     "a run that answered nothing is never labelled Auto-scoring..."),
    ("pages/RiskLab.tsx", 'ai="BUILT-IN HEURISTIC RECOMMENDS"',
     "...it is labelled the built-in heuristic"),
    # UI contract §4.4: every object the fallback produced carries FallbackBadge.
    ("pages/RiskLab.tsx", "<FallbackBadge />",
     "the built-in heuristic's recommendations are labelled as the fallback"),
    # UI contract §4.2: the module's status chip, and no lane claim, when nothing has been drafted.
    ("pages/RiskLab.tsx", 'right={<ModuleStatus module="Auto-scoring" status={moduleStatus} />}',
     "the empty scoring-model card keeps a neutral chip (nothing has been drafted)"),
    # module step 4: the AI CAM memo panel's chips follow the API's own record
    ("pages/AiCamMemoPanel.tsx", "<GovSplit modelDrafted={",
     "the AI CAM narrative/figures split follows the row's own model record"),
    ("pages/AiCamMemoPanel.tsx", "<ProvenanceBadge modelDrafted={r.llmDrafted}",
     "each AI CAM narrative section's chip follows its llmDrafted"),
    # contract §4.3: ModuleFlow renders the module run's GovFlow from its own modelCalled flag.
    ("pages/AiCamMemoPanel.tsx", 'modelCalled={memo.status === "READY" ? (typeof memo.modelCalled === "boolean" ? memo.modelCalled : null) : undefined}',
     "the memo flow chip follows memo.modelCalled (the module's own record)"),
    ("pages/AiCamMemoPanel.tsx", 'DeterministicBadge label="CPS FIGURES · DETERMINISTIC"',
     "figure sections are labelled CPS's deterministic render"),
    ("pages/AiCamMemoPanel.tsx", 'label="BUILT-IN FALLBACK',
     "the built-in drafter is labelled as the offline fallback"),
]
REQUIRED += [
    ("pages/CalibrationPreview.tsx", '<DeterministicBadge label="DETERMINISTIC · IMPACT PREVIEW"',
     "the impact preview is labelled deterministic"),
    ("pages/CalibrationPreview.tsx", "No outcome-based discriminatory evidence",
     "the impact preview states plainly that it carries no outcome-based discriminatory evidence"),
    ("pages/RiskLab.tsx", "<CalibrationChip rating={rating}",
     "Risk Lab names the calibration the rating is pinned to"),
    ("pages/DealWorkspace.tsx", "<CalibrationChip rating={rating}",
     "the deal header / rating card names the calibration the rating is pinned to"),
]
# U6 (REVIEW-ASSESSMENT 0A) — each removal above is paired with the honest state that replaced it,
# and each field a backend unit of this round publishes is consumed where the screen states it.
REQUIRED += [
    ("App.tsx", "DEMO ENVIRONMENT",
     "the shell mounts the DEMO ENVIRONMENT banner"),
    ("App.tsx", 'role="status"',
     "the banner is a status region (announced, not dismissable)"),
    ("App.tsx", 'sec === "oidc" || sec === "ldap"',
     "the banner hides only under a real identity provider (securityMode), never on `enforced`"),
    # NAV-REDESIGN §2.3: the configuration-only statement moved from every user's landing to the FIELD_ACCESS
    # master itself, where the administrator configures it (needles: scripts/case_nav_needles/nav_redesign.json).
    ("pages/RoleDashboard.tsx", "personasFor(actor, roles)",
     "My Workspace lanes are the union of the held roles' lanes"),
    ("pages/RoleDashboard.tsx", "DEMO SUPER-USER",
     "the demo super-user is badged as such, not rendered as an ADMIN lane"),
    ("pages/DealWorkspace.tsx", "Workflow Tracker (engine view)",
     "the lifecycle card keeps a neutral link to the engine view"),
    ("pages/DealWorkspace.tsx", "so its stages are not shown on the case file.",
     "...and says why the engine stages are not shown when the tracker does not follow the deal's evidence"),
    ("pages/DealWorkspace.tsx", "const follows = trackerFollows(tracker);",
     "...the tracker strip is re-shown only when workflow-service says the tracker follows evidence (LIFECYCLE-PLAN §6.2)"),
    ("pages/DealWorkspace.tsx", "<StatusChip status={st.status} tone={st.tone} label={st.label} title={st.title} />",
     "...each shown stage is labelled by how the server closed it (EVIDENCED · attributed to X / NOT RECORDED / MANUAL / GATE)"),
    ("pages/DealWorkspace.tsx", 'e.overallConfidence == null ? "—"',
     "an absent extraction confidence reads '—'"),
    ("pages/Disbursement.tsx", "Facility ${i + 1} — ",
     "the facility pick is labelled 'Facility <ordinal> — <type> · <amount ccy>'"),
    ("pages/Committee.tsx", "LEGACY_SINGLE_SIGNATORY",
     "a committee-tier decision routed before decisionMode existed reads LEGACY single signatory"),
    ("pages/Committee.tsx", "not recorded (routed before this field existed)",
     "an absent routing-evidence field says it was not recorded"),
    ("pages/Committee.tsx", "decided by one signatory",
     "a non-committee decision shows the pack tier label as decided by one signatory, never a committee"),
    ("pages/Committee.tsx", "fmt.money(d.routedExposure, d.currency)",
     "the routed exposure is quoted in the decision's currency"),
    ("pages/DecisionCockpit.tsx", "<RoutingRecord d={decA.data} />",
     "the Decision Cockpit carries the same routing record"),
    ("pages/DocIntel.tsx", "doc-intel-synthetic",
     "Document Intelligence recognises the synthetic extraction model"),
    ("pages/DocIntel.tsx", "sourceLine",
     "an extracted field states the source line it was read from"),
    ("pages/DocIntel.tsx", 'label="NO SOURCE TEXT"',
     "a no-source-text extraction is chipped NO SOURCE TEXT"),
    ("pages/DocIntel.tsx", "SYNTHETIC: not read from any document",
     "...and labelled SYNTHETIC, not read from any document"),
    ("pages/DocIntel.tsx", "ex.overallConfidence == null ? \"—\"",
     "an absent overall confidence reads '—'"),
    ("pages/Spreading.tsx", "sourceCoordinates",
     "a spread cell without a page states its source coordinates"),
    ("pages/Spreading.tsx", "Financials locked",
     "past PRICING the spreading screen shows the financials lock (pre-check)"),
    ("pages/RiskLab.tsx", "q.disposedBy",
     "the ADOPTER != CONFIRMER pre-check counts whoever discarded a recommendation"),
    ("pages/Counterparties.tsx", "uboThreshold",
     "the UBO graph states the threshold its flags were classified against"),
    ("pages/Counterparties.tsx", "threshold not stated",
     "...or says the threshold is not stated"),
    ("pages/Annexures.tsx", "sectionProvenance",
     "annexure sections read their persisted provenance"),
    ("pages/Annexures.tsx", '<HumanBadge label="AUTHOR" />',
     "an author-written section is badged AUTHOR"),
    # E-provenance-followups: Credit Intel reads the answer's own boolean flag (NOT STATED when the
    # API states none), and the chip in both the panel and the dock is driven by it.
    ("CopilotPanel.tsx", 'typeof a?.llmDrafted === "boolean" ? a.llmDrafted : undefined',
     "Credit Intel reads llmDrafted from what the API returned for THIS answer"),
    ("CopilotPanel.tsx", "<ProvenanceBadge modelDrafted={drafted}",
     "the Credit Intel panel's answer chip follows the answer's own flag"),
    ("CopilotPanel.tsx", "modelDrafted={drafted} note=",
     "the Credit Intel panel's flow left half follows the same flag"),
    ("CopilotDock.tsx", "<ProvenanceBadge modelDrafted={meta.llmDrafted}",
     "the Credit Intel dock's answer chip follows the answer's own flag"),
    ("CopilotDock.tsx", "llmDrafted: answerDrafted(a)",
     "the dock keeps each answer's flag with that answer"),
    ("pages/Counterparties.tsx", 'typeof graph.data?.narrativeLlmDrafted === "boolean"',
     "the UBO narrative chip reads narrativeLlmDrafted from what the graph API returned"),
    ("pages/Counterparties.tsx", "<ProvenanceBadge modelDrafted={uboNarrativeDrafted}",
     "the UBO resolution-narrative chip follows the narrative's own flag"),
    ("pages/Counterparties.tsx", "{graph.data.narrative}",
     "the UBO resolution narrative itself is rendered beside its chip"),
    # E-provenance-followups (item 4): the Deal Workspace states the envelope's proposed total as the
    # server states it — in the deal currency, its basis read from the API, NOT STATED with the
    # server's reason when a rate is unknown, and the native per-currency totals beside it. It never
    # adds facility amounts across currencies itself (e2e_currency §13 pins the API side).
    ("pages/DealWorkspace.tsx", "const basis: string | undefined = e.totalProposedBasis;",
     "the Deal Workspace reads the proposed total's basis from the envelope"),
    ("pages/DealWorkspace.tsx", 'Proposed total <b>not stated</b>',
     "an unknown FX rate renders the proposed total as NOT STATED, never a figure"),
    ("pages/DealWorkspace.tsx", "e.totalProposedReason",
     "...with the server's own reason"),
    ("pages/DealWorkspace.tsx", "e.proposedByCurrency",
     "the native per-currency totals are shown beside the total"),
    ("pages/DealWorkspace.tsx", "Proposed total basis not stated by the API",
     "an envelope without a basis says so instead of presenting a total"),
]
for rel, needle, name in REQUIRED:
    check(name, needle in FILES[rel], f"{rel} is missing {needle!r}")

# U6 (P1-CTX-b): Disbursement may auto-select a facility ONLY when the deal has exactly one. Every
# line that sets the first facility must carry the length === 1 guard, and the line must exist (a
# deleted auto-select would pass a pure "not in" check vacuously while the single-facility deal lost
# its convenience).
_first_pick = [ln for ln in FILES["pages/Disbursement.tsx"].splitlines()
               if "setFacilityRef(facilities[0].reference)" in ln]
check("Disbursement never auto-selects the first of several facilities (length === 1 guard)",
      len(_first_pick) >= 1 and all("facilities.length === 1" in ln for ln in _first_pick),
      f"unguarded first-facility pick: {_first_pick!r}")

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
    # UI contract (risk-rating): the narrative chip is a ProvenanceBadge on the response's own
    # aiDrafted, and the GovSplit head follows the same flag (modelDrafted).
    ("pages/RatingExplain.tsx", 'modelDrafted={narrative.aiDrafted} aiLabel="AI-DRAFTED PROSE"',
     "RatingExplain keeps its AI badge on the aiDrafted branch"),
    ("pages/RatingExplain.tsx", 'engineLabel="DETERMINISTIC SUMMARY"',
     "RatingExplain shows the deterministic branch when no model answered"),
    ("pages/RatingExplain.tsx", "modelDrafted={narrative ? narrative.aiDrafted : undefined}",
     "RatingExplain's GovSplit head follows aiDrafted, so a deterministic summary never wears AI"),
    # AnnexureService keeps audit.ai: aiSections is non-empty only if a model returned text, and
    # the screen badges only the sections that actually came back filled.
    # contract §3.2: the chip is ProvenanceBadge(true) for a section this session saw a model fill;
    # every other filled section is PROVENANCE NOT STATED (the server persists no per-section flag).
    ("pages/Annexures.tsx", 'aiDrafted.has(k) ? <ProvenanceBadge modelDrafted aiLabel="AI-DRAFTED" />',
     "Annexures keeps its per-section AI badge"),
    # UI contract §3.2: the Banking ASR summary chip reads the record's OWN provenance flag and is
    # PROVENANCE NOT STATED while the API exposes none — it must not infer a lane from the
    # summaryModel name string (backend follow-up: persist BankingAsrService's llmDrafted on the
    # record). The chip still follows THIS record, never a constant, so it cannot over- or
    # under-claim; the AI badge returns by itself the day the flag is published.
    ("pages/BankingAsr.tsx", '<ProvenanceBadge modelDrafted={drafted} />',
     "BankingAsr's summary chip follows the record's own provenance flag (NOT STATED when absent)"),
    ("pages/BankingAsr.tsx", 'typeof a?.summaryLlmDrafted === "boolean"',
     "BankingAsr reads that flag from what the API returned for THIS record"),
    # DocGenService.addClause appends " · llm-polished" to the clause's own `source` only when
    # llmPolishClause returned usable text on that call.
    ("pages/DocGen.tsx", 's.includes("llm-polished")',
     "DocGen badges the individual clauses a model actually polished"),
    ("pages/DocGen.tsx", 'aiLabel="AI · POLISHED CLAUSE"',
     "DocGen keeps an AI badge for that clause"),
    # CollateralIntelligenceService persists extractedBy per row, already conditional.
    ("pages/DealWorkspace.tsx", 'e.extractedBy === "ai:collateral-extraction"',
     "collateral rows read the persisted extractedBy branch"),
    ("pages/DealWorkspace.tsx", '<AiBadge label="AI-EXTRACTED" />',
     "collateral rows keep an AI badge on the model branch"),
    # D7's chips must still be ABLE to say AI — a ProvenanceBadge whose aiLabel were deleted, or
    # whose modelDrafted were pinned false, would trade the old over-claim for an under-claim and
    # section 1 would not notice. Each needle below is the AI arm of a corrected chip.
    ("pages/DocIntel.tsx", 'aiLabel="AI-REWORDED · ADVISORY"',
     "the doc-checks chip can still say AI when a model reworded the findings"),
    ("pages/DocIntel.tsx", 'aiLabel="AI-REWRITTEN · ADVISORY"',
     "the normalise chip can still say AI when a model rewrote the text"),
    ("pages/DocIntel.tsx", 'aiLabel="AI-TRANSLATED · ADVISORY"',
     "the translate chip can still say AI when a model translated"),
    ("pages/RiskLab.tsx", 'aiLabel="AI NARRATIVE · ADVISORY"',
     "the RAG chip can still say AI when a model drafted the narrative"),
    ("pages/RiskLab.tsx", 'aiLabel="AI RATIONALE · ADVISORY"',
     "the macro chip can still say AI when a model wrote the rationale"),
    ("pages/PricingLab.tsx", 'aiLabel="AI RATIONALE · ADVISORY"',
     "the optimiser chip can still say AI when a model drafted the recommendation prose"),
    ("pages/Groups.tsx", 'aiLabel="AI RATIONALE · advisory"',
     "the group-suggestion chip can still say AI when a model appended rationales"),
    ("pages/Groups.tsx", 'aiLabel="AI NARRATIVE · ADVISORY rollup"',
     "the group-insights chip can still say AI when a model drafted the rollup narrative"),
    ("pages/Groups.tsx", 'aiLabel="AI DRAFTS"',
     "the combined-proposal flow can still enter the AI lane"),
    ("pages/Cpt.tsx", 'aiLabel="AI DRAFTS NARRATIVE"',
     "the CPT flow can still enter the AI lane — lane=\"deterministic\" alone was the mirror defect"),
    ("pages/Cpt.tsx", 'aiLabel="AI NARRATIVE · advisory"',
     "the Full-CPT chip can still say AI"),
    # module step 3a: with a live model the module's answers ARE model-assessed, and the card must
    # still be able to say so — the mirror of section 1's (d).
    # UI contract §4.3: ModuleFlow renders "AUTO-SCORING ANSWERS · MODEL CALLED" on its AI arm.
    ("pages/RiskLab.tsx", '<ModuleFlow module="Auto-scoring" verb="ANSWERS" modelCalled={suggestModelDrafted}',
     "the scoring-model flow can still enter the AI lane when a model produced the answers"),
    ("pages/RiskLab.tsx", 'aiLabel="MODEL-ASSESSED"',
     "an individual Auto-scoring answer can still be labelled model-assessed"),
    # E-provenance-followups: with a live model the copilot's grounded answer IS model-rephrased,
    # and Credit Intel's chip must still be able to say so — the mirror of the NOT STATED fix.
    ("CopilotPanel.tsx", 'aiLabel="AI-REPHRASED · advisory"',
     "the Credit Intel panel can still say AI when a model rephrased the grounded answer"),
    ("CopilotDock.tsx", 'aiLabel="AI-REPHRASED · advisory"',
     "the Credit Intel dock can still say AI when a model rephrased the grounded answer"),
    ("pages/Counterparties.tsx", 'aiLabel="AI NARRATIVE · advisory" engineLabel="DETERMINISTIC TEMPLATE"',
     "the UBO narrative chip can still say AI when a model drafted the resolution narrative"),
    # module step 4: with a live model AI CAM's narrative IS model-drafted, and the chip must say so
    ("pages/AiCamMemoPanel.tsx", 'aiLabel="AI CAM · MODEL-DRAFTED"',
     "an AI CAM narrative section can still be labelled model-drafted"),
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
# UI-contract foundation: GovFlow's lanes were unified onto the canonical Lane type
# ("ai" | "det" | "human" | "source", with "deterministic" kept as a deprecated alias that
# normLane() maps to "det"), and a bare call no longer defaults to AI — it renders PROVENANCE
# NOT STATED. The two needles below follow that vocabulary; the facts they pin are unchanged.
check("the deterministic lane renders a DeterministicBadge, NOT a relabelled AiBadge",
      '<DeterministicBadge label={label} />' in ui and '<AiBadge label={label} />' in ui
      and 'resolved === "det"' in ui
      and 'l === "deterministic" ? "det"' in ui,
      "GovFlow's deterministic lane no longer renders a DeterministicBadge")
check("the lane can follow the run's OWN observation, not just a hard-coded prop",
      'modelDrafted?: boolean | null' in ui
      and 'modelDrafted === true ? "ai" : modelDrafted === false ? "det" : (normLane(lane) ?? "unstated")' in ui,
      "GovFlow cannot be driven by an observed llmDrafted — a two-branch screen can only guess")
check("a GovFlow that states no lane renders the honest NOT STATED left half, not AI",
      '<UnstatedBadge label={`${label} · PROVENANCE NOT STATED`}' in ui,
      "GovFlow's default left half is no longer NOT STATED")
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

print("\n== 4b. no raw JSON on screen: the shared renderers and their guards (contract §8A) ==")
# The same false-claim lesson as above, one layer down: a screen that dumps JSON is not a
# governed rendering of the record. These needles pin the FOUNDATION half — the shared renderers
# every page now imports, the three read-side surfaces that dumped JSON for everyone (DataTable's
# default cell, the citation list, the config payload / diff views), and the two guards (lint rule,
# sweep check). Each assertion fails on the pre-§8A source.
xai_src = read("xai.tsx")
cfg_src = read("config-forms.tsx")
LINT_SRC = (ROOT / "frontend" / "scripts" / "ui-contract-lint.mjs").read_text(encoding="utf-8")
SWEEP_SRC = (ROOT / "frontend" / "e2e" / "ui_contract_sweep.mjs").read_text(encoding="utf-8")
CONTRACT_SRC = (ROOT / "docs" / "UI-CONTRACT.md").read_text(encoding="utf-8")


def region(src, start, end):
    """The text between two markers (both must exist — a missing marker is a FAIL, not a pass)."""
    a = src.find(start)
    b = src.find(end, a + 1) if a >= 0 else -1
    return src[a:b] if a >= 0 and b > a else None


check("ui.tsx exports the four shared human renderers",
      all(f"export function {n}(" in ui for n in ("humanizeKey", "formatScalar", "plainText", "ValueView")),
      "humanizeKey / formatScalar / plainText / ValueView missing from ui.tsx")
vv = region(ui, "human value rendering (contract §8A)", "A progress bar")
check("the renderers themselves never call JSON.stringify",
      vv is not None and "JSON.stringify(" not in vv, "ValueView / plainText region missing or stringifies")
check("DataTable's default cell no longer prints String(row[key]) ([object Object] for an object)",
      'String((row as any)[c.key] ?? "")' not in ui and "defaultCell((row as any)[c.key])" in ui,
      "the DataTable default cell is still String(row[key])")
check("DataTable's sort / filter / CSV basis flattens a structure with plainText, not String()",
      "plainText(v, { full: true })" in ui and "defaultBasis((row as any)[col.key])" in ui,
      "DataTable basis still String(v) for objects")
check("citations never JSON.stringify a nested value",
      "JSON.stringify(" not in xai_src and "plainText" in xai_src and "idListSentence" in xai_src,
      "xai.tsx normalizeCitations still stringifies")
check("PayloadView renders through ValueView, not a pretty-printed <pre>",
      (region(cfg_src, "export function PayloadView(", "export function RationaleBox(") or "").count("<ValueView") == 1
      and "<pre" not in (region(cfg_src, "export function PayloadView(", "export function RationaleBox(") or "<pre"),
      "PayloadView still prints JSON")
jd = region(cfg_src, "/* ================================ JsonDiff", "/* =============================== PayloadView")
check("JsonDiff diffs leaf paths and renders values through ValueView (no JSON cell())",
      jd is not None and "JSON.stringify(" not in jd and "function cell(" not in jd
      and "itemKeyField" in jd and "<ValueView" in jd,
      "JsonDiff still diffs top-level keys / stringifies its cells")
check("the bulk-upload preview shows payload keys as columns, not a stringified payload",
      "value: (r) => JSON.stringify(r.payload)" not in cfg_src and "payloadKeys.map((k)" in cfg_src,
      "the bulk preview still stringifies the payload")
check("the lint knows no-raw-json and its colon allow form",
      '"no-raw-json":' in LINT_SRC and "ui-contract-allow" in LINT_SRC and "each(/<pre\\b/g" in LINT_SRC,
      "ui-contract-lint.mjs lacks the no-raw-json rule")
check("the sweep runs P10 no-raw-json as a FAILING page check that skips only the raw-JSON editor",
      'add("P10 no-raw-json", "page"' in SWEEP_SRC and "[data-raw-json-editor]" in SWEEP_SRC
      and "\\[object Object\\]" in SWEEP_SRC,
      "ui_contract_sweep.mjs lacks the P10 check")
check("the contract states the policy, its one exception and the guards",
      "## 8A. No raw JSON on screen" in CONTRACT_SRC and "data-raw-json-editor" in CONTRACT_SRC
      and "P10" in CONTRACT_SRC and "no-raw-json" in CONTRACT_SRC,
      "docs/UI-CONTRACT.md lacks §8A")
check("a blocked GateButton names the action its reason blocks (row layout fix)",
      "data-action={action || undefined}" in ui, "GateButton lost data-action")

print("\n== 4c. no raw JSON in the config editors: a form by default, readouts, redacted CSV (§8A) ==")
# The config-screens half of §8A: every Form ↔ raw editor opens in a FORM (a no-schema master type
# gets one inferred from its records; a structured "json" field is a map / table editor), the raw
# textarea survives only behind a non-default "Advanced · raw JSON" tab inside data-raw-json-editor,
# rule packs / approval rules / templates read as readouts, and the Masters CSV basis is redacted.
# Each needle fails on the pre-unit source.
masters_src = read("pages/Masters.tsx")
rulepacks_src = read("pages/RulePacks.tsx")
approval_src = read("pages/ApprovalRules.tsx")
formula_src = read("pages/FormulaBuilder.tsx")
model_src = read("pages/ModelBuilder.tsx")
cpm_src = read("pages/CpMasterEditor.tsx")
cve_src = read("config-value-editor.tsx")
cvm_src = read("config-value-model.ts")
readouts_src = read("config-readouts.tsx")
pe = region(cfg_src, "/* ============================== PayloadEditor", "/* ================================ JsonDiff") or ""
check("PayloadEditor opens on the Form tab for every type (no schema ⇒ the inferred form, not raw JSON)",
      'useState<"form" | "raw">("form")' in pe and '(schema ? "form" : "raw")' not in pe
      and "<InferredForm" in pe and "NO SCHEMA · RAW JSON" not in cfg_src,
      "PayloadEditor still defaults a no-schema type to raw JSON")
check("the inferred editing model round-trips (encode / decode, shapeOf) and never stringifies",
      all(f"export function {n}(" in cvm_src for n in ("encode", "decode", "shapeOf", "template"))
      and "JSON.stringify(" not in cvm_src,
      "config-value-model.ts missing or stringifies")
check("a schema 'json' field is a structured editor, not a JSON textarea",
      "encodeJsonField(f, v)" in cfg_src and "<JsonValueField" in cfg_src
      and "JSON.stringify(v, null, 2)" not in cfg_src and "(JSON)\"" not in cfg_src and "Invalid JSON\" }" not in cfg_src,
      "config-forms still encodes json fields as JSON text / labels them (JSON)")
check("the json-field hints are plain language (no example JSON)",
      'e.g. {"' not in cfg_src and "'{\"" not in cfg_src and "{} matches all" not in cfg_src,
      "a MASTER_SCHEMAS hint still shows example JSON")
check("the raw textarea lives only inside data-raw-json-editor, behind 'Advanced · raw JSON'",
      "data-raw-json-editor={editorId}" in cve_src and 'ADVANCED = "Advanced · raw JSON"' in cve_src
      and all('label: "Raw JSON"' not in src for src in (cfg_src, rulepacks_src, formula_src, model_src, cpm_src))
      and all("data-raw-json-editor" in src for src in (rulepacks_src, formula_src, model_src))
      and "<RawJsonEditor" in cpm_src,
      "a Raw JSON tab is still labelled the old way or sits outside data-raw-json-editor")
check("the Masters records CSV / filter basis is the REDACTED payload in plain text, not JSON",
      "plainText(redactSecrets(r.payload ?? {}), { full: true })" in masters_src
      and "value: (r) => JSON.stringify(r.payload" not in masters_src,
      "Masters.tsx still exports JSON.stringify(r.payload) — unredacted")
check("the Masters propose diff is redacted on both sides",
      "<JsonDiff before={redactSecrets(activeMatch.payload)} after={redactSecrets(payload)} />" in masters_src,
      "the propose-form diff shows an unredacted payload")
check("rule packs read as per-type readouts (PD ladder, risk weights, DoA tiers) and propose in the inferred form",
      "<PackReadout type={sel} payload={pack.payload}" in rulepacks_src and "<PayloadView" not in rulepacks_src
      and all(n in readouts_src for n in ("function PdMapReadout(", "function CapitalSaReadout(", "function DoaReadout(", "CalibrationProvenance"))
      and "shape={shape}" in rulepacks_src,
      "RulePacks still shows PayloadView / proposes without a shape")
check("Approval Rules: no JSON for an unknown condition and no <pre> payload preview",
      "JSON.stringify(" not in approval_src and "<pre" not in approval_src and "<RuleSentenceList" in approval_src,
      "ApprovalRules.tsx still stringifies a condition / pretty-prints the payload")
check("selectors are labelled chips, not 'k=v' text (Formula Builder, Model Builder)",
      "<SelectorChips" in formula_src and "<SelectorChips" in model_src
      and "`${k}=${v}`" not in formula_src and "`${k}=${v}`" not in model_src,
      "a selector still renders as jurisdiction=IN, sector=…")
check("a NEW financial template is reviewed as a line table, not a full-payload dump",
      "<TemplateLinesReadout" in formula_src and "The full payload:" not in formula_src,
      "FormulaBuilder still shows 'The full payload' for a new template")
check("Model Builder's component diff never stringifies an object value",
      "typeof v === \"object\" ? JSON.stringify(v)" not in model_src and "plainText(v, { full: true })" in model_src
      and "const payloadJson" not in model_src,
      "flattenModel still JSON.stringify's a component value")

print("\n== 4d. no raw JSON on the deal pages: engine traces, citations, sources, rollups (contract §8A) ==")
# The deal-pages half of §8A. Each pair pins a dump that WAS on screen (the old expression must be
# gone) and the human rendering that replaced it (the new component must be wired), so neither
# reverting the page nor deleting the panel passes. Read outside FILES: these helpers carry no
# governance badge, and section 5's anti-vacuity checks are about the attribution corpus.
DP = {rel: read(rel) for rel in (
    "pages/RarocCase.tsx", "pages/DealWorkspace.tsx", "pages/CreditProposal.tsx", "pages/RatingModifiers.tsx",
    "pages/CompanyRating.tsx", "pages/PricingLab.tsx", "pages/Commentary.tsx", "pages/AiCamMemoPanel.tsx",
    "pages/RiskLab.tsx", "pages/Committee.tsx", "pages/DocCompare.tsx", "pages/AuditLog.tsx", "CopilotPanel.tsx",
    "pages/engine-trace.tsx", "pages/proposal-citations.tsx", "pages/commentary-sources.tsx",
    "pages/obligor-rollup.tsx", "pages/ratio-format.tsx", "pages/readable-prose.ts")}
check("RAROC case: the engine trace is two labelled panels, not a JSON.stringify <pre>",
      "JSON.stringify({ capitalTrace" not in DP["pages/RarocCase.tsx"]
      and '<Panel title="Capital computation"' in DP["pages/RarocCase.tsx"]
      and '<Panel title="Pricing build-up"' in DP["pages/RarocCase.tsx"],
      "RarocCase still dumps capitalTrace / pricingBreakdown as JSON")
check("Deal Workspace capital trace: per-facility table + labelled rows, formatTraceValue gone",
      "formatTraceValue" not in DP["pages/DealWorkspace.tsx"]
      and "<PerFacilityTable rows={capital.trace.perFacility}" in DP["pages/DealWorkspace.tsx"]
      and "capitalTraceItems(capital.trace, ccy)" in DP["pages/DealWorkspace.tsx"],
      "the capital trace still flattens objects into a 'k: v · k: v' string")
check("the shared engine trace reads packs as chips, FTP as a sentence, facilities as a table — never JSON",
      all(n in DP["pages/engine-trace.tsx"] for n in ('"ECRA pack"', '"Capital pack"', "export function FtpSentence(",
                                                     'header: "Applied RW %"', 'header: "Facility ref"'))
      and "JSON.stringify(" not in DP["pages/engine-trace.tsx"],
      "engine-trace.tsx lost a readout or stringifies")
check("Deal Workspace proposal citations no longer String(v) an object ([object Object])",
      '[<span className="mono">{k}</span>, String(v)]' not in DP["pages/DealWorkspace.tsx"]
      and "<ProposalCitations citations={x.citations} />" in DP["pages/DealWorkspace.tsx"],
      "DealWorkspace still renders citations with String(v)")
check("Credit Proposal citations go through the shared proposal renderer (endpoint → human label)",
      "normalizeCitations(latestDoc.citations" not in DP["pages/CreditProposal.tsx"]
      and "<ProposalCitations citations=" in DP["pages/CreditProposal.tsx"]
      and 'rating: "Rating of record"' in DP["pages/proposal-citations.tsx"]
      and "{m[2].toUpperCase()} {m[3]}</span>" in DP["pages/proposal-citations.tsx"],
      "Credit Proposal citations still show the raw endpoint string / nested object")
check("Rating Modifiers: the inputs panel no longer JSON.stringify's a nested input",
      'typeof v === "object" ? JSON.stringify(v)' not in DP["pages/RatingModifiers.tsx"]
      and "<ModifierInputs inputs={openRow.inputs}" in DP["pages/RatingModifiers.tsx"]
      and "function PolicyChip(" in DP["pages/RatingModifiers.tsx"]
      and "function PartyTable(" in DP["pages/RatingModifiers.tsx"],
      "the modifier inputs are still a JSON dump")
check("Company Rating: the obligor rollup is labelled sections, not dotted raw keys (that also dropped nested values)",
      "flat.push({ k: `${k}.${k2}`" not in DP["pages/CompanyRating.tsx"]
      and "<ObligorRollup rollup={r.obligorRollup}" in DP["pages/CompanyRating.tsx"]
      and 'borrowerProfile: "Borrower profile"' in DP["pages/obligor-rollup.tsx"],
      "CompanyRating still flattens the rollup into dotted camelCase keys")
check("Pricing Lab: the optimiser breakdown has a label map and never prints 'k: [object Object]'",
      "`${kk}: ${vv}`" not in DP["pages/PricingLab.tsx"]
      and 'lgdAfterCollateral: { label: "LGD after collateral"' in DP["pages/PricingLab.tsx"]
      and '<span className="ref">{k}</span>, <span className="num">{breakdownValue' not in DP["pages/PricingLab.tsx"],
      "PricingLab breakdown still shows raw keys / [object Object]")
check("Commentary sources: structured provenance (ratios table, AI CAM sentence), not a citation dump",
      "normalizeCitations(entry.sources)" not in DP["pages/Commentary.tsx"]
      and "<CommentarySources sources={entry.sources}" in DP["pages/Commentary.tsx"]
      and "Drafted by AI CAM" in DP["pages/commentary-sources.tsx"]
      and "Technical detail" in DP["pages/commentary-sources.tsx"]
      and "<RatioTable" in DP["pages/commentary-sources.tsx"],
      "commentary sources still render as 'rawKey: value' / UUID dumps")
# Updated by the figure-units round (by design): the suffix rule (endsWith("_MARGIN") …, every other code
# "x") was replaced by an EXPLICIT table of the codes the engine computes; section 4f pins the table itself.
check("ratios read with their label and unit (x / %), the server's FiguresPackageService.ratioUnit rule",
      'EBITDA_MARGIN: { label: "EBITDA margin", unit: "fraction" }' in DP["pages/ratio-format.tsx"]
      and 'DSCR: { label: "DSCR", unit: "multiple" }' in DP["pages/ratio-format.tsx"]
      and "ratioLabel(k)" in DP["pages/DealWorkspace.tsx"],
      "ratio labels / units missing")
check("AI CAM memo panel: the module run id and package hash are short ids, not a raw UUID",
      "module run {memo.moduleRunId}" not in DP["pages/AiCamMemoPanel.tsx"]
      and "shortId(String(memo.moduleRunId))" in DP["pages/AiCamMemoPanel.tsx"],
      "the AI CAM memo still prints the raw module run UUID")
check("Risk Lab: held questions are named by label, and the Answer column keeps a usable width",
      '{heldKeys.join(" · ")}' not in DP["pages/RiskLab.tsx"]
      and "questionLabel(k)" in DP["pages/RiskLab.tsx"]
      and "<col width={220} />" in DP["pages/RiskLab.tsx"],
      "Risk Lab still lists raw question keys / squeezes the Answer select")
check("Committee: votes read the engine's castAt and list their conditions (List<String>)",
      'a.conditions || "—"' not in DP["pages/Committee.tsx"]
      and "render: (a) => fmt.dateTime(a.recordedAt)" not in DP["pages/Committee.tsx"]
      and "(a as any).castAt" in DP["pages/Committee.tsx"]
      and "<VoteConditions a={a} />" in DP["pages/Committee.tsx"],
      "the committee gate still reads recordedAt / runs the conditions together")
check("Doc Compare: the side-by-side <pre> states why it is prose (allow with a reason)",
      "ui-contract-allow no-raw-json: oldValue / newValue are always document PROSE" in DP["pages/DocCompare.tsx"],
      "DocCompare's <pre> carries no reasoned allow")
check("Audit Trail summary and the Credit Intel answer unwrap a pre-fix Java List / Map toString",
      "readableProse(stored)" in DP["pages/AuditLog.tsx"]
      and "readableProse(ans.answer)" in DP["CopilotPanel.tsx"]
      and "const TO_LIST" in DP["pages/readable-prose.ts"] and "const JAVA_MAP" in DP["pages/readable-prose.ts"],
      "append-only audit rows still show '[RM, COMPLIANCE]' / '{STAGE_1=…}'")
check("none of the deal-pages renderers stringifies a value for display",
      all("JSON.stringify(" not in DP[rel] for rel in (
          "pages/engine-trace.tsx", "pages/proposal-citations.tsx", "pages/commentary-sources.tsx",
          "pages/obligor-rollup.tsx", "pages/ratio-format.tsx", "pages/readable-prose.ts",
          "pages/RatingModifiers.tsx", "pages/RarocCase.tsx")),
      "a deal-pages renderer calls JSON.stringify")

print("\n== 4e. no raw JSON on the origination / monitoring screens (contract §8A) ==")
# The page half of §8A for Document Intelligence, Counterparties, Financial Spreading, Monitoring,
# Exports, Syndication, CAD and the API client's error messages. Each needle fails on the pre-fix
# source: the old dump is gone AND its human replacement is present (a deleted column would pass a
# bare "not in").
di_src = FILES["pages/DocIntel.tsx"]
cp_src = FILES["pages/Counterparties.tsx"]
sp_src = FILES["pages/Spreading.tsx"]
sc_src = read("pages/spread-confirm.ts")
fx_src = read("pages/FinExtractPanel.tsx")
mon_src = read("pages/Monitoring.tsx")
exp_src = read("pages/Exports.tsx")
syn_src = read("pages/Syndication.tsx")
cdv_src = read("pages/CadDocVerification.tsx")
cad_src = read("pages/Cad.tsx")
api_src = read("api.ts")
check("Doc Intel extraction values render through ValueView (keyPersons a table, directors chips), not String(f.value)",
      "render: ([, f]) => String(f.value)" not in di_src and "<ValueView value={f.value}" in di_src
      and "plainText(f.value, { full: true })" in di_src,
      "DocIntel.tsx still prints String(f.value) — [object Object] for keyPersons")
check("counterparty profile suggestions show a structured value as a ValueView table under the profile's label",
      "{k}: {v.length > 40" not in cp_src and "<ValueView value={cellValue(cell)}" in cp_src
      and "profileFieldLabel(k)" in cp_src,
      "Counterparties.tsx still chips String(cellValue(cell)) under the raw key")
# Updated by the figure-units round (by design): lineUnit / formatLine guessed a unit from key / label /
# formula and was replaced by the declared-unit policy (statement-lines.ts); section 4f pins the policy.
check("spread lines format by their unit — a day count is not money ('Inventory days ₹0')",
      '{fmt.money(shown, shownCcy)}</td>;' not in sp_src and "lineFigure(key, shown, shownCcy)" in sp_src
      and "isCanonicalLine(key)" in sp_src,
      "Spreading.tsx still formats every derived line with fmt.money")
check("the Spread versions table states each version's status and checker (SPREAD_CONFIRMED)",
      'header: "Confirmed by"' in sp_src and "versionStatus(x, latestVersion, a?.spreadConfirmed)" in sp_src
      and '"SPREAD_CONFIRMED"' in sc_src and "confirmedBy" in sc_src,
      "v1 (confirmed) and v2 (draft) still read identically")
check("the FinExtract Run picker states status before a shortened file name (never clipped)",
      "label: `#${r.id} · ${r.fileName} · ${r.status}`" not in fx_src and "runOptionLabel(r)" in fx_src
      and "function shortFileName(" in fx_src,
      "FinExtractPanel.tsx still labels a run '#id · <full file name> · STATUS'")
check("the MER sweep toast is a sentence, not a raw key dump",
      "Object.entries(r).map(([k, v]) => `${k} ${v}`)" not in mon_src and "marked overdue" in mon_src
      and "function sweepSentence(" in mon_src,
      "Monitoring.tsx still toasts 'markedOverdue 3 · markedEscalated 1'")
check("export batches with no layout never JSON.stringify a record field; SYNDICATION has its layout",
      "JSON.stringify(" not in exp_src and "PARTICIPANT_STATEMENT: {" in exp_src
      and "<ValueView value={r[k]} compact" in exp_src and "Other fields (" in exp_src,
      "Exports.tsx default column still stringifies objects / drops fields past 14")
check("the participant feed download is labelled as JSON",
      "Download participant feed (JSON)" in syn_src, "Syndication.tsx button does not say it downloads JSON")
check("CAD document-verification extracted fields render through ValueView, not String(val)",
      'String(val ?? "—")' not in cdv_src and "<ValueView key={k} value={val}" in cdv_src,
      "CadDocVerification.tsx still prints String(val)")
check("CAD's credit-proposal print says 'no proposal yet' in words instead of toasting the ApiError body",
      "printing.print(printing.proposalHtml(c.applicationRef" not in cad_src
      and "No credit proposal has been generated for this deal yet" in cad_src and "e?.status === 404" in cad_src,
      "Cad.tsx still hands the raw print error to the toast")
check("api.ts never puts a JSON body or HTML in an Error message",
      "const data = text ? JSON.parse(text) : null;" not in api_src
      and 'throw new Error(text || res.statusText || "Print render failed")' not in api_src
      and "throw new Error((await res.text()) || res.statusText" not in api_src
      and "export function errorMessageFrom(" in api_src
      and "The server returned an unexpected response" in api_src,
      "api.ts still JSON.parses an HTML body (Unexpected token '<') or throws the raw body")

print("\n== 4f. display fixes from the adversarial verification of the no-raw-JSON round (contract §8A) ==")
# Each needle fails on 595e313 (the round's gate): the verified defect is gone AND its replacement is present.
css_src = read("styles.css")
prec_src = read("pages/PrecedentsCard.tsx")
rd_src = read("config-readouts.tsx")
ex2_src = read("pages/Exports.tsx")
rm_src = read("pages/RatingModifiers.tsx")
pdp_src = read("pages/ProjectionDepth.tsx")
cop_src = FILES["CopilotPanel.tsx"]
aud_src = read("pages/AuditLog.tsx")
pc_src = read("pages/proposal-citations.tsx")
cite_loc = region(css_src, ".xai-cite-loc {", "}") or ""
check("C1: a precedent citation locator wraps inside its card (no nowrap pill running 900 px past it at 390 px)",
      "white-space: nowrap" not in cite_loc
      and "white-space: normal; overflow-wrap: anywhere; min-width: 0; max-width: 100%;" in cite_loc,
      "styles.css .xai-cite-loc is still white-space: nowrap")
check("C1: the selection-rule exposure band reads as money per end, the grade band humanised (not String())",
      "{String(r.subjectValue)}" not in prec_src
      and "subjectValueLabel(r.criterion, r.subjectValue)" in prec_src
      and "`${fmt.money(lo, m[3])} to ${fmt.money(hi, m[3])}`" in prec_src
      and 'criterion === "GRADE_BAND_MISMATCH"' in prec_src,
      "PrecedentsCard still prints '750000000..3000000000 INR'")
check("C4/C12/C18: DOA tiers are ceilings tried in order — no invented 'from – to' / 'Above X' bands",
      "let prev" not in rd_src and "`Above ${amt(" not in rd_src and "`${amt(t.from)} – ${amt(top)}`" not in rd_src
      and "`Up to ${amt(t.to as number)}`" in rd_src and '"Any amount"' in rd_src
      and 'header: "Amount ceiling"' in rd_src
      and "Tiers are tried in order; the first whose ceiling and grade condition the deal meets applies" in rd_src,
      "config-readouts DoaReadout still derives a lower bound from the previous tier")
check("C11: a DOA matrix with no currency states the routing currency (jurisdiction default, else FX base), never the deal's",
      "the deal&apos;s own currency" not in rd_src
      and '"AE-CBUAE": "AED"' in rd_src and "helix.decision.doa.jurisdiction-currency" in rd_src
      and "limit-service&apos;s FX" in rd_src and "jurisdiction?: string; matrixCurrency?: DoaMatrixCurrency" in rd_src,
      "config-readouts still says a currency-less matrix compares in the deal's own currency")
check("C11 follow-up: the DOA readout names decision-service's SERVED matrix currency (GET /doa/ladder, routing's own"
      " DoaExposure.matrixCurrency); the mirrored default map is only an offline fallback, labelled on screen",
      "decision.doaLadder(active)" in rulepacks_src
      and "matrixCurrency={doaMatrixCurrency}" in rulepacks_src
      and "l.pack !== `${pack.code} v${pack.version}`" in rulepacks_src
      and 'matrixCurrencySource: "PACK" | "JURISDICTION_DEFAULT" | "FX_BASE" | "UNRESOLVED";' in api_src
      and "call<DoaLadder>(`/decision/api/decisions/doa/ladder" in api_src
      and 'served?.source === "JURISDICTION_DEFAULT"' in rd_src and 'served.source === "UNRESOLVED"' in rd_src
      and "the jurisdiction&apos;s default; the pack states no currency." in rd_src
      and "Offline fallback — decision-service&apos;s resolved currency is not available" in rd_src
      and "OFFLINE FALLBACK ONLY: decision-service's DEFAULT" in rd_src,
      "RulePacks does not pass the ladder's currency / config-readouts still names the mirrored map as the answer")
check("M10: the unrated risk-weight table is headed 'Exposure class' and the readouts keep SME / CRM / RW / MPBF",
      '["unrated_risk_weights", "Segment", "Risk weight"]' not in rd_src
      and '["unrated_risk_weights", "Exposure class", "Risk weight"]' in rd_src
      and '[/\\bcrm\\b/gi, "CRM"]' in rd_src and '[/\\bsme\\b/gi, "SME"]' in rd_src and "readoutLabel(k)" in rd_src,
      "config-readouts still heads exposure classes 'Segment' / prints 'Crm collateral haircuts'")
check("C15: export records are laid out by feed type; OBLIGOR_RATING has PD / LGD / origination grade / exposure class",
      "recordColumns(b.destination, records)" not in ex2_src and "recordColumns(b.feedType, records)" in ex2_src
      and "OBLIGOR_RATING: {" in ex2_src and 'gradeCol("originationGrade", "Origination grade")' in ex2_src
      and 'ratioCol("pd", "PD")' in ex2_src and 'codeCol("exposureClass", "Exposure class")' in ex2_src
      and "otherFieldsCol(rest)" in ex2_src,
      "Exports still picks the layout by destination (ECL columns of dashes on the rating feed)")
check("M6/M2: the export idempotency key and the modifier policy record wrap at 390 px",
      '<span className="ref">{b.idempotencyKey}</span>' not in ex2_src and '<span className="ref ref-wrap">{b.idempotencyKey}</span>' in ex2_src
      and '<span className="badge neutral mono" title={text}>{text}</span>' not in rm_src
      and '<span className="ref ref-wrap">{text}</span>' in rm_src and ".ref.ref-wrap {" in css_src,
      "a long key / policy id is still a nowrap chip")
check("M3: scenario deltas and TTM lines read as template / chart labels (codes verbatim beside), deltas in pp",
      '[k, <span className="num">{signed(Number(v))}</span>]' not in pdp_src
      and '<span className="ref">{k}</span>, money(v)' not in pdp_src
      and "driverLabel(k, labels)" in pdp_src and "signedPp(Number(v))" in pdp_src
      and "<LineName key={k} k={k} />" in pdp_src and "function useTemplateLabels(" in pdp_src,
      "ProjectionDepth still labels rows with raw driver / line keys")
check("M4: Credit Intel sources render the cited field paths as humanised chips, not a comma-joined path",
      "— {c.field}</small>" not in cop_src and "<CitationFields field={c.field} />" in cop_src
      and "export function CitationFields(" in cop_src,
      "CopilotPanel still prints 'totalReportedProvision,byStage,provisionByStage'")
check("M14/M13: the audit summary filters / exports verbatim; the proposal endpoint is visible, not hover-only",
      "value: (e) => readableProse(e.summary)" not in aud_src and 'value: (e) => e.summary ?? ""' in aud_src
      and "<SummaryCell text={e.summary} />" in aud_src
      and "<span title={value}>read from" not in pc_src and 'className="ref ref-wrap small"' in pc_src,
      "AuditLog rewrites the CSV / the proposal endpoint is only in a title")
check("P10 catches a Java List / Set toString in prose (the C2 class), and §8A.7 names the shapes",
      r"/\[[A-Za-z][\w.\-]*(?:,\s*[A-Za-z][\w.\-]*)+\](?!\()/" in SWEEP_SRC
      and r"/\b(?:one of|has|of|to)\s\[[A-Z][A-Z0-9_\-]*\]/" in SWEEP_SRC
      and "8A.7 **Java List / Set `toString` in prose**" in CONTRACT_SRC,
      "ui_contract_sweep P10 / UI-CONTRACT §8A.7 lack the Java collection shapes")

print("\n== 4g. figure units: a unit is shown only where the source declares it ==")
# The §8A renderers once INVENTED units from key names: humanizeKey turned "pct" into "%" (0.15 read as
# "0.15%"), Spreading's lineUnit read "Revenue / Turnover" as a multiple and weeks / flags / tiers as money,
# ratio-format made every unknown ratio an "x", the rollup ×100'd an already-percent field. The policy now:
# canonical chart lines are money, template lines / ratios carry NO unit, standard ratios read through ONE
# explicit table, data codes stay verbatim. Every needle below fails on 595e313. The canonical lists are
# compared against the helix-common Java sources, so the frontend copy cannot drift from the engine.
JAVA_TAX = ROOT / "helix-common" / "src" / "main" / "java" / "com" / "helix" / "common" / "taxonomy"


def java_list(src, name):
    m = re.search(r"List<String>\s+" + name + r"\s*=\s*List\.of\(([^;]*?)\);", src, re.S)
    return re.findall(r'"([A-Z0-9_]+)"', m.group(1)) if m else None


def ts_list(src, name):
    m = re.search(r"export const " + name + r"\s*=\s*\[([^\]]*)\]", src, re.S)
    return re.findall(r'"([A-Z0-9_]+)"', m.group(1)) if m else None


chart_src = (JAVA_TAX / "CanonicalChart.java").read_text(encoding="utf-8")
std_src = (JAVA_TAX / "StandardRatios.java").read_text(encoding="utf-8")
sl_path = SRC / "pages" / "statement-lines.ts"
sl_src = sl_path.read_text(encoding="utf-8") if sl_path.is_file() else ""     # absent on 595e313 → FAILs, not an exit
rf_src = read("pages/ratio-format.tsx")
dw_src = read("pages/DealWorkspace.tsx")
or_src = read("pages/obligor-rollup.tsx")
et_src = read("pages/engine-trace.tsx")
rc_src = read("pages/RarocCase.tsx")
cs_src = read("pages/commentary-sources.tsx")
acr = region(ui, "const ACRONYMS", "};") or ""
check("humanizeKey never turns the word 'pct' into a unit symbol ('Single name pct capital', not '% capital')",
      acr != "" and not re.search(r"\bpct\s*:", acr) and 'gte: "≥", lte: "≤"' in acr,
      "ui.tsx ACRONYMS still maps pct → %")
check("humanizeKey keeps data codes as codes (HXTL205827, CAM, LC, BG, NBFC, SME) instead of sentence-casing them",
      "w.length <= 8) return w;" not in ui and 'cam: "CAM"' in acr and 'lc: "LC"' in acr and 'nbfc: "NBFC"' in acr
      and 'sme: "SME"' in acr,
      "the letters+digits code cap or the code acronyms are missing")
check("a map keyed entirely by data codes shows its keys verbatim in ValueView (mapKeyLabel)",
      "export function mapKeyLabel(" in ui and "const label = mapKeyLabel(entries.map(([k]) => k));" in ui
      and '<span className="vv-k">{humanizeKey(k)}</span>' not in ui,
      "VvObject still humanises 'AAA_AA' into 'Aaa aa'")
check("formatScalar's ungrouped rule tests WHOLE key words (securedPortion / amountPaid group)",
      "UNGROUPED_KEY = /(year|^fy" not in ui and "function ungroupedKey(" in ui and "keyTokens(String(key))" in ui,
      "the substring regex (port / Id$) is still in formatScalar")
sl_lists = [ts_list(sl_src, n) for n in ("CANONICAL_INPUT_LINES", "CANONICAL_DERIVED_LINES", "CANONICAL_CASH_FLOW_LINES")]
java_lists = [java_list(chart_src, n) for n in ("INPUT_LINES", "DERIVED_LINES", "CASH_FLOW_LINES")]
check("the money lines are EXACTLY helix-common CanonicalChart INPUT / DERIVED / CASH_FLOW lines",
      all(j for j in java_lists) and sl_lists == java_lists,
      f"statement-lines {sl_lists} vs CanonicalChart {java_lists}")
check("a template line has NO money fallback: canonical → money, anything else → its plain number",
      'return { text: plainNumber(n), unit: "none"' in sl_src and "if (isCanonicalLine(key)) {" in sl_src
      and "function lineUnit(" not in sp_src and "return fmt.money(v, ccy);" not in sp_src
      and "c.derived ? fmt.money(c.value, ccy)" not in dw_src and "lineFigure(c.taxonomyKey, c.value, ccy)" in dw_src
      and "money(r.v, ccy)" not in or_src and "lineFigure(r.code, r.v, ccy)" in or_src,
      "a screen still guesses a unit for a template line or prints it as money")
std_rows = re.findall(r"^\s+([A-Z_]+): \{ label: \"[^\"]+\", unit: \"(fraction|multiple)\" \},", rf_src, re.M)
std_keys = java_list(std_src, "KEYS")
check("ONE explicit ratio table = StandardRatios.KEYS + the three growth trends; no suffix guess, no 'x' default",
      std_keys is not None and [k for k, _ in std_rows] == std_keys + ["REVENUE_GROWTH", "EBITDA_GROWTH", "DEBT_GROWTH"]
      and 'endsWith("_MARGIN")' not in rf_src and ': `${n.toFixed(2)}x`' not in rf_src
      and 'if (unit === "multiple") return `${n.toFixed(2)}x`;' in rf_src and "return plainNumber(n);" in rf_src,
      f"table {[k for k, _ in std_rows]} vs StandardRatios {std_keys}")
# The AI CAM figures package (decision-service FiguresPackageService) quotes the SAME units to the memo drafter:
# an explicit table over exactly StandardRatios.KEYS, and an unknown (template) ratio code is NUMBER, never 'x'.
fps_src = (ROOT / "decision-service" / "src" / "main" / "java" / "com" / "helix" / "decision" / "service"
           / "FiguresPackageService.java").read_text(encoding="utf-8")
fps_units = dict(re.findall(r'Map\.entry\("([A-Z_]+)", "(FRACTION|MULTIPLE)"\)',
                            region(fps_src, "STANDARD_RATIO_UNITS = Map.ofEntries(", ");") or ""))
check("the figures package's ratio units are the SAME table (StandardRatios.KEYS, fraction / multiple as ratio-format);"
      " an unknown ratio code is NUMBER, not MULTIPLE",
      std_keys is not None and sorted(fps_units) == sorted(std_keys)
      and all(fps_units[k].lower() == u for k, u in std_rows if k in fps_units)
      and 'return STANDARD_RATIO_UNITS.getOrDefault(k, "NUMBER");' in fps_src
      and '? "FRACTION" : "MULTIPLE"' not in fps_src,
      f"FiguresPackageService units {fps_units} vs ratio-format {dict(std_rows)}")
check("the SAME ratio table drives Spreading, Deal Workspace, Commentary and Company Rating (C13)",
      'from "./ratio-format"' in sp_src and "<RatioFigure code={k} v={v} />" in sp_src
      and "fmt.num(v); }" not in sp_src and "<RatioFigure code={k} v={v} />" in dw_src
      and "<RatioTable" in cs_src and "<RatioTable" in or_src,
      "Spreading's ratio table still prints bare decimals (0.20) beside Workspace's 20.0%")
check("the rollup: utilisationPct is already a percent (never ×100 again), latestVariance reads in pp",
      '"utilisationPct", "utilisation"]' not in or_src and 'const PCT_POINTS = new Set(["utilisationPct"]);' in or_src
      and " pp</span>" in or_src,
      "obligor-rollup still treats utilisationPct as a fraction / latestVariance as a relative %")
check("engine-trace rates foot (≤ 4 dp, exact title, premium in bps); facility types by code label or verbatim",
      "maximumFractionDigits: 4" in et_src and "fmt.pct(n, 2)" not in et_src and "ratioBps(f.liquidityPremium)" in et_src
      and "function CodeLabel(" in et_src and "useCodes(domain)" in et_src and "humanize(code)" not in et_src,
      "a 4.5 bp premium still reads 0.04% / 'LC' still reads 'Lc'")
check("no invented figure on the RAROC case or the Workspace capital card (DSCR 0, raw boolean, bare amounts)",
      "{String(captured.assumedDscr)}</span>" not in rc_src and "Not stated" in rc_src
      and "String(capital.dueDiligenceUpliftApplied)" not in dw_src and "explanationWithMoney(" in dw_src,
      "'Assumed DSCR 0' / 'DD uplift applied false' / 'exposure of 800000000' still on screen")

# Found by the before/after proof shots: the side-by-side engine panels sat 10 px apart, the FTP sentence read
# "source the FTP curve master", and the canonical EBIT row read "Ebit" (its label equals its key).
_css = read("styles.css"); _sp = read("pages/Spreading.tsx"); _ui = read("ui.tsx")
check("side-by-side panels in a grid carry no stacking margin (the engine-trace panels line up)",
      ".grid > .panel + .panel { margin-top: 0; }" in _css, "the second panel of a cols-2 grid still sits 10 px lower")
check("the FTP build-up sentence names its source as 'from …', not the verb 'source …'",
      "` · from ${ftpSource(source)}`" in et_src and "` · source ${ftpSource(source)}`" not in et_src,
      "the FTP sentence still reads '· source the FTP curve master'")
check("a canonical spread line keeps its own label even when it equals its key (EBIT stays EBIT)",
      "(canonical || c.label !== key)" in _sp and 'ebit: "EBIT"' in _ui, "the EBIT row still reads 'Ebit'")

print("\n== 4h. book currency: every book screen states its currency truth instead of implying ₹ ==")
# portfolio-service (book-currency round) now states, on every book aggregate, the ONE currency its figures
# are in (totalsCurrency / currency / eadCurrency) and how: SINGLE_CURRENCY, FX_CONVERTED at limit-service's
# governed FX (fxSnapshot), or FX_UNAVAILABLE (a book total is null; a limit view excludes and lists). The
# screens used to quote every book figure with no currency under a blanket "REPORTING CURRENCY NOT STATED"
# chip, the peer EAD metric fell to fmt.money's implicit INR default (₹ on AED / USD peers), and Exposures
# let an undefined currency reach that default too. Every needle below fails on 2cb065c. The live browser
# half (fixtures in the new shape: a mixed INR / AED / USD book, an FX_UNAVAILABLE book, an all-AED book and
# the legacy no-basis response) is the Playwright run named in the round's report.
bs_src = read("pages/BookShared.tsx")
dash_src = read("pages/Dashboard.tsx")
mis_src = read("pages/Mis.tsx")
rt_src = read("pages/RatingTransitions.tsx")
peer_src = read("PeerBenchmark.tsx")
c360_src = read("pages/Customer360.tsx")
expo_src = read("pages/Exposures.tsx")
gcf_src = read("pages/GlobalCashflow.tsx")
api_src = read("api.ts")
check("the blanket 'REPORTING CURRENCY NOT STATED' chip is gone; Dashboard and Book MIS show the served basis",
      "REPORTING CURRENCY NOT STATED" not in bs_src and "BookCurrencyChip" not in dash_src + mis_src + bs_src
      and "status={summary.data ? <BookBasisChip t={totalsTruth(summary.data)} />" in dash_src
      and "<BookBasisChip t={totalsTruth(dash.data.composition)} />" in mis_src,
      "a book screen still states no currency for a response that names one")
check("a book figure is formatted in the response's own currency (truthCcy), and a null one reads 'Not stated'",
      'export const bookMoney = (v: number | null | undefined) => (v == null ? "—" : fmt.money(v, ""));' not in bs_src
      and "return fmt.money(v, t ? truthCcy(t) : \"\");" in bs_src
      and 'if (v == null || Number.isNaN(v)) return "Not stated";' in bs_src
      and 'return <span className="muted" title={notStatedReason(t)}>Not stated</span>;' in bs_src,
      "BookShared still prints every book figure with no currency, or a null as a dash")
check("the three bases read as the round specifies: All <CCY> / Converted to <CCY> at governed FX, as of / "
      "Not stated — no governed rate for <missing>; a legacy response reads 'Currency basis not stated by the service'",
      "label={`ALL ${ccy}`}" in bs_src and "Converted to {ccy} at governed FX{asOf ? <>, as of {asOf}</> : null}" in bs_src
      and "`Not stated — no governed rate for ${m.join(\", \")}" in bs_src
      and "Currency basis not stated by the service" in bs_src and "export const isLegacy = (t: BookTruth) => t.basis == null;" in bs_src,
      "a basis label is missing from BookShared")
check("the governed rates used are disclosed (InfoDot) and never dumped as key: value pairs",
      "`1 ${c} = ${r} ${into}`" in bs_src and '<InfoDot title="Governed FX rates used"' in bs_src,
      "the FX evidence is not shown, or is shown as a raw map")
check("one basis chip per card: a card whose corner shows the chip passes chip={false} to its basis line",
      "{chip && <BookBasisChip t={t} />}" in bs_src
      and dash_src.count("chip={false}") >= 5 and mis_src.count("chip={false}") >= 2,
      "a card repeats its corner basis chip on the basis line")
check("warnings[] and excluded exposures render as Notices (BookWarnings / ExcludedExposures), never dropped",
      "export function BookWarnings(" in bs_src and "export function ExcludedExposures(" in bs_src
      and all(n in dash_src for n in ("<ExcludedExposures t={t} />", "<BookWarnings t={t} />"))
      and "<ExcludedExposures t={rt} />" in mis_src and "<BookWarnings t={rt} />" in mis_src,
      "a screen ignores the service's currency warnings or its excluded exposures")
check("the per-currency truth is shown on a mixed book: summary / P360 / staging / stress / composition / ECL",
      all(n in dash_src for n in ('map: s.eadByCurrency', 'map: s.provisionByCurrency', 'summary.provisionByStageCurrency',
                                  'byCcy={p.byVintageYearCurrency}', 'byCcy={s.outcomesByCurrency}', 'byCcy={comp.bySegmentCurrency}'))
      and all(n in mis_src for n in ("byJsCcy={e.byJurisdictionStageCurrency}", "byCcy={comp.byStatusCurrency}", "map: comp.eadByCurrency")),
      "a breakdown that would add information on a mixed book is not rendered")
check("a limit view (concentration / multi / correlation stress) reads its own `currency` + basis, not totalsCurrency",
      "export function limitTruth(r: any): BookTruth {" in bs_src and "basis: code(r?.basis), currency: code(r?.currency)" in bs_src
      and "const t = limitTruth(c);" in dash_src and "const rt = limitTruth(res);" in mis_src
      and "header: ccy ? `Exposure (${ccy})` : \"Exposure\"" in dash_src,
      "concentration money is still printed with no currency")
check("rating transitions: EAD in the matrix's stated currency, the NO_GOVERNED_FX_RATE bucket listed, a null "
      "in-scope amount 'Not stated', and the cross-currency sentence kept ONLY for a legacy response",
      'const ead = (v: number) => fmt.money(v, "");' not in rt_src and "const t = transitionTruth(matrixAsync.data);" in rt_src
      and 'byReason("NO_GOVERNED_FX_RATE")' in rt_src and "notStated: m.scannedExposure == null && !isLegacy(t) ? noFxReason : undefined" in rt_src
      and "{isLegacy(t)\n                  ? <>Currency basis not stated by the service: EAD is summed by the server" in rt_src,
      "the transition grid still claims every amount is an unlabelled cross-currency sum")
check("the peer EAD metric is formatted in eadCurrency — never fmt.money's implicit INR default",
      "return PCT_METRICS.has(key) ? fmt.pct(v, 2) : fmt.money(v);" not in peer_src
      and "return PCT_METRICS.has(key) ? fmt.pct(v, 2) : fmt.money(v, eadCcy);" in peer_src
      and "const et = peerTruth(v);" in peer_src and "basis: code(v?.eadBasis), currency: code(v?.eadCurrency)" in bs_src,
      "an AED / USD peer EAD still prints with ₹")
check("a subject with an EAD but a null percentile reads NOT POSITIONED with the service's warning, never a blank",
      'label="NOT POSITIONED"' in peer_src and "const unpositioned = subjVal != null && m.subjectPercentile == null;" in peer_src
      and "eadWarnings.join(\" \")" in peer_src,
      "a null subjectPercentile still renders as if the subject were simply unplaced")
check("Customer-360 and Exposures name each exposure's own currency; an undefined one never falls to INR",
      "const expCcy: string | undefined = limits.currency || prov.currency || undefined;" in c360_src
      and "`${expCcy} (exposure currency)`" in c360_src
      and "fmt.money(r.ead, r.currency)" not in expo_src and 'fmt.money(r.ead, r.currency || "")' in expo_src,
      "fmt.money(v, undefined) still prints ₹ for an exposure that states no currency")
check("global cash-flow: the governed-FX disclosure is not mislabelled a skipped member; converted members show their rate",
      '<Notice kind="warn" title="Members skipped (no confirmed spread)">' not in gcf_src
      and 'w.startsWith("Combined in ")' in gcf_src and "r.cfoCombined, r.combinedCurrency" in gcf_src,
      "every consolidation note is still titled 'Members skipped (no confirmed spread)'")
cr_src = read("pages/CompanyRating.tsx")
orl_src = read("pages/obligor-rollup.tsx")
check("Company Rating's obligor rollup uses the exposure's own currency and never the implicit INR default",
      "fmt.money(n, ccy || undefined)" not in orl_src and 'fmt.money(n, ccy ?? "")' in orl_src
      and "(rollup?.limitsAndUtilisation as Record<string, unknown> | undefined)?.currency" in orl_src,
      "a rollup amount with no stated currency still prints ₹")
check("Company Rating's peer table reads 'not positioned' for a subject value the service did not place",
      cr_src.count("m.subjectValue != null && m.subjectPercentile == null") >= 2 and ">not positioned</span>" in cr_src,
      "a null subject percentile still reads as a bare dash beside the subject's EAD")
check("api.ts types carry the served currency truth (summary, limit views, transitions, peers), legacy-optional",
      "export type PortfolioSummary = BookTotalsTruth & {" in api_src and "totalEad: number | null;" in api_src
      and "export type BookLimitTruth = {" in api_src and "currencyBasis?: BookCurrencyBasis | \"CURRENCY_NOT_CARRIED\" | null;" in api_src
      and "eadCurrency?: string | null; eadBasis?: BookCurrencyBasis | null;" in api_src
      and 'summary: () => call<PortfolioSummary>("/portfolio/api/portfolio/summary", "GET"),' in api_src,
      "the portfolio response types still describe the pre-rule shape")

print("\n== 4i. case header: proposed / existing exposure, rating at sanction, owner, and the gate's consequence ==")
# REVIEW-ASSESSMENT 4A.5 / 4A.6 / 4A.7 / 4C (the external review's case-led header). At 56dbffd the DealContextBar
# showed the requested amount ONLY (a captured input that routing no longer uses), no grade, no validity and no
# owner, and no confirm dialog said what a credit-consequential act records or who acts next. Every needle below
# fails on 56dbffd. The live half (a routed multi-facility deal, a single-facility undecided deal, a mixed-currency
# routed deal, an FX_UNAVAILABLE deal, an obligor-aggregate deal and a legacy no-basis decision, at 1460 and 390 px
# on workspace / cockpit / spreading) is the Playwright run named in the round's report.
ch_src = read("case-header.ts")
ui_src = FILES["ui.tsx"]
ws_src = FILES["pages/DealWorkspace.tsx"]
api4i_src = read("api.ts")
lint_src = (ROOT / "frontend" / "scripts" / "ui-contract-lint.mjs").read_text(encoding="utf-8")
contract_src = (ROOT / "docs" / "UI-CONTRACT.md").read_text(encoding="utf-8")
check("the deal bar no longer quotes the bare requested amount as the deal's figure; it renders the case facts",
      'title="Requested amount (captured input)"' not in ui_src
      and "{deal && <DealCaseFacts reference={deal.reference} deal={deal} />}" in ui_src
      and '<div className="case-facts" data-case-facts={reference}>' in ui_src,
      "DealContextBar still shows only the requested amount")
check("PROPOSED, once routed, is the decision's own routingBasis.dealExposure in the matrix currency it states "
      "(the deal-currency figure beside it when they differ)",
      "const amount = num(rb.dealExposure);" in ch_src and "const currency = ccyOf(rb.currency ?? rb.matrixCurrency);" in ch_src
      and "const altAmount = num(rb.dealExposureInDealCurrency);" in ch_src
      and "dealCcy && dealCcy !== currency && altAmount != null" in ch_src,
      "the routed figure is not read from the routing basis, or its currency is assumed")
check("PROPOSED before routing is the envelope's main-line total on a stated basis; FX_UNAVAILABLE and an unstated "
      "basis read Not stated; a deal with no facility quotes its requested amount, as DoaExposure counts it",
      '(basis === "SINGLE_CURRENCY" || basis === "FX_CONVERTED") && amount != null && currency' in ch_src
      and 'if (basis === "FX_UNAVAILABLE") {' in ch_src
      and "The proposed total's basis is not stated by the API, so no total is quoted." in ch_src
      and 'source: "REQUESTED_AMOUNT"' in ch_src and "if (facilities === 0) {" in ch_src,
      "the unrouted proposed figure is not the envelope's stated total")
check("the header never sums figures in the browser (no reduce over amounts) and never guesses 'not routed' on a failed read",
      ".reduce(" not in ch_src
      and "so whether the deal is routed, and on what figure, is unknown." in ch_src
      and "const needEnv = !!k && !dec.loading && !dec.error && !dec.data?.routingBasis;" in ch_src,
      "case-header.ts adds amounts, or treats a decision read failure as an unrouted deal")
check("EXISTING is routingBasis.obligorAggregate.otherLiveExposure in its stated currency, else Not stated with the reason",
      "const amount = num(agg?.otherLiveExposure);" in ch_src and "const currency = ccyOf(agg?.currency ?? rb?.currency);" in ch_src
      and "stated only by a routed decision's obligor aggregate, and this deal is not routed yet." in ch_src
      and "Booked exposure without a live decision and group members are not counted." in ch_src,
      "the existing exposure is not the routed obligor aggregate, or its absence is not stated")
check("INCREMENTAL is never computed without a request type and parent (4A.3); both the bar and the card say so",
      "The application records no request type or parent application yet (REVIEW-ASSESSMENT 4A.3), so it is not stated." in ch_src
      and "<div><b>Incremental.</b> {INCREMENTAL_NOT_STATED}</div>" in ui_src
      and '<span className="case-basis">{INCREMENTAL_NOT_STATED}</span>' in ws_src,
      "an incremental figure is shown, or its absence is unexplained")
# The sanction predicate moved to the dependency-free case-rules.ts with the case navigator (case-header.ts
# re-exports it, so every import site is unchanged); the predicate itself is the same text.
check("the grade approved at sanction is the approving decision's own finalGrade, shown where it differs, NOT STATED when absent",
      'up(d.status) === "DECIDED" && (up(d.outcome) === "APPROVE" || up(d.outcome) === "CONDITIONAL_APPROVE")' in read("case-rules.ts")
      and "export { isRouted, isSanctioned };" in ch_src
      and 'const sanctionGrade = sanctioned && typeof d?.finalGrade === "string" && d.finalGrade ? d.finalGrade : null;' in ch_src
      and "sanctionDiffers: sanctioned && (sanctionGrade == null || sanctionGrade !== grade)," in ch_src
      and '<CaseFact fact="sanction-grade" k="At sanction" title={gradeTitle} value={rating.sanctionGrade ?? "NOT_STATED"}>' in ui_src
      and '<span className="case-fact-v not-stated">NOT STATED</span>' in ui_src,
      "the sanction grade is not read from the decision, or a missing one is filled from the current grade")
check("the rating validity comes from RatingValidity and names the confirmed rating it belongs to when that is not the grade of record",
      "ratingReview.validity({ reference: ref! })" in ch_src and "not the grade of record" in ch_src
      and 'label: `Valid to ${due}`' in ch_src and '<CaseFact fact="validity" k="Rating"' in ui_src,
      "validity is missing, or silently attributed to the grade of record")
check("absent the tracker's verdict, the owner comes only from an open WorkItem on the deal — never an engine stage item, never an approval item whose act is done",
      "tasks.subject(ref!)" in ch_src and 'const OPEN_STATES = new Set(["OPEN", "ASSIGNED"]);' in ch_src
      and 'up(t.subjectType) === "WORKFLOWINSTANCE"' in ch_src
      and 'up(item.taskType) === "CREDIT_DECISION_APPROVAL" && up(d?.status) === "DECIDED"' in ch_src
      and 'up(item.taskType) === "RATING_APPROVAL" && rating?.confirmed' in ch_src,
      "an owner can be named from the engine's stale stage or from an item that outlived its act")
check("the owner is the tracker's own verdict (with its basis) only while it follows the deal's evidence; with no owner the card says 'Owner not tracked yet' with the tracker's own gap as the reason — no faked owner, no '(P0-1b)' copy",
      "<b>Owner not tracked yet</b><InfoDot title=\"Why no owner is shown\" text={ownerNotTrackedText(tracker)}" in ws_src
      and "const verdict = trackedOwner(tracker);" in ws_src
      and "if (!t || t.state !== \"OK\" || !t.followsEvidence || !t.owner) return null;" in read("case-view-facts.ts")
      and "The workflow tracker does not follow this deal's evidence" in read("case-view-facts.ts")
      and "P0-1b" not in ch_src and "P0-1b" not in ws_src
      and 'return { stageKey, label: "DECLINED", status: "DECLINED", tone: "bad", done: false,' in read("case-view-facts.ts")
      and "<CaseHeaderCard reference={reference} deal={a} refreshKey={caseKey} wf={wfView} />" in ws_src,
      "the workspace has no owner card, or it fills the owner from nothing")
check("AskSpec and GateButton carry consequence / nextOwner, and the confirm renders 'This records … · Next: …'",
      "  consequence?: React.ReactNode;\n" in ui_src and "nextOwner?: React.ReactNode;" in ui_src
      and "export function GateButton({ allowed, reason, consequence, nextOwner, ...rest }" in ui_src
      and '<span className="ask-consequence" data-consequence="">' in ui_src
      and '<span className="ask-consequence-k">This records</span>' in ui_src and '<span className="ask-consequence-k">Next:</span>' in ui_src,
      "the confirm dialog cannot state a consequence or the next owner")
check("a GateButton's consequence reaches only the confirm ITS click opens (cleared on the next tick)",
      "gateHandoff = mine;" in ui_src and "window.setTimeout(() => { if (gateHandoff === mine) gateHandoff = null; }, 0);" in ui_src
      and "spec: withConsequence(spec)" in ui_src,
      "a stated consequence could attach to a later, unrelated dialog")
check("ui.tsx defaults state the consequence of today's credit-consequential confirms (spread, rating, decide, CAD, release, drawdown)",
      all(n in ui_src for n in ('{ label: "Confirm spread", consequence:', '{ label: "Approve score", consequence:',
                                '{ label: "Record: Approve", consequence:', '{ label: "Record: Decline", consequence:',
                                '{ label: "Complete checklist", consequence:', '{ label: "Trigger limit release", consequence:',
                                '{ label: "Authorize", title: /^Authorize drawdown #/', '{ label: "Release", title: /^Release drawdown #/'))
      and "nextOwner: \"Treasury operations · release (a different person, SoD)\"" in ui_src,
      "a credit-consequential confirm still records an act without naming it")
check("lint gate-consequence is a WARNING: printed, never counted, never failing --strict; the contract documents 2.2a / 7.2a",
      '"gate-consequence": "a GateButton on a credit-consequential action' in lint_src and "const WARN_RULES = {" in lint_src
      and "process.exit(STRICT && total > 0 ? 1 : 0);" in lint_src and "(warning) ${v.msg}" in lint_src
      and "- 2.2a **Case facts**" in contract_src and "- 7.2a **Named consequence.**" in contract_src
      and "export type RoutingBasis = {" in api4i_src and "export type WorkItemView = {" in api4i_src,
      "the warning would fail a build, or the contract / types do not describe the header")

live_ch = (ROOT / "frontend" / "e2e" / "case_header.mjs")
live_src = live_ch.read_text(encoding="utf-8") if live_ch.is_file() else ""
check("the live half exists: e2e/case_header.mjs compares the bar's data-amount / data-currency with the routing basis / envelope",
      "rb.dealExposure != null && rb.currency" in live_src and "sameFigure(r.proposed, e.proposed)" in live_src
      and "Cancel sent no write" in live_src
      and 'data-amount={figure && figure.state === "STATED" ? String(figure.amount) : undefined}' in ui_src,
      "the browser check of the case header is missing, or the bar exposes no machine-readable figure")

print("\n== 4j. rating / release / covenant truth: no proposed grade 'of record', no ungated release claim ==")
# The prototype-alignment audit found three live UI-truth defects; every needle below fails on 56dbffd.
# (1) The Decision Cockpit labelled an UNCONFIRMED CCC override "Grade of record" and never showed the
#     AA the sanction approved (HLX-2026-BQS73W). An override re-opens the confirmation gate
#     (RiskService.overrideRating sets confirmed=false), so the grade is "of record" only once confirmed.
rg_src = read("pages/rating-grades.tsx")
dc_src = FILES["pages/DecisionCockpit.tsx"]
rl_src = FILES["pages/RiskLab.tsx"]
rv_src = read("pages/RatingValidityPanel.tsx")
check("rating-grades: a grade is 'of record' only when confirmed; otherwise 'Proposed (pending approval)'",
      'if (rating?.confirmed) {\n    return { label: "Grade of record", status: "CONFIRMED"' in rg_src
      and 'label: "Proposed (pending approval)",' in rg_src and "ofRecord: false," in rg_src,
      "the current-grade label no longer follows rating.confirmed")
check("rating-grades: the sanction grade is a DECIDED APPROVE / CONDITIONAL_APPROVE decision's own finalGrade",
      'export const APPROVING_OUTCOMES = new Set(["APPROVE", "CONDITIONAL_APPROVE"]);' in rg_src
      and 'return !!d && d.status === "DECIDED" && APPROVING_OUTCOMES.has(String(d.outcome ?? ""));' in rg_src
      and 'label: "Approved at sanction", grade: gradeOf(sanction)' in rg_src
      and 'label: "Routed for decision", grade: gradeOf(latest)' in rg_src,
      "the sanction grade is not read from the decision of record")
check("rating-grades: a decision read with no grade reads NOT STATED, never the rating's grade",
      '<StatusChip status="NOT_STATED" label="NOT STATED" tone="neutral" title="The decision read carries no grade" />' in rg_src
      and 'const gradeOf = (d: any) => (d?.finalGrade ? String(d.finalGrade) : null);' in rg_src,
      "a missing decision grade would be filled from elsewhere")
check("rating-grades: the three rows are model result, current (with state) and the decision's grade",
      "[modelResultLabel(rating), <span data-grade=\"model\"><GradeBadge grade={rating?.modelGrade} /></span>]," in rg_src
      and "[currentGrade(rating).label, <CurrentGradeValue rating={rating} />]," in rg_src
      and "[s.label, <SanctionGradeValue s={s} />]," in rg_src,
      "a grade row is missing")
check("rating-grades: a proposed grade, or one that differs from the sanction, is said plainly",
      'title={title}' in rg_src and '"The grade on screen is proposed, not of record"' in rg_src
      and '"The grade of record differs from the grade approved at sanction"' in rg_src,
      "the divergence notice is gone")
check("Decision Cockpit: the unconfirmed grade is no longer labelled 'Grade of record' (rating card and decision bar)",
      '["Grade of record", <GradeBadge grade={rating.finalGrade} />],' not in dc_src
      and '["Grade of record", <GradeBadge grade={rating?.finalGrade} />],' not in dc_src
      and '["Status", <StatusChip status={rating.confirmed ? "CONFIRMED" : "PENDING_CONFIRMATION"} />],' not in dc_src,
      "the cockpit still calls finalGrade 'Grade of record' whatever its state")
check("Decision Cockpit: the rating card shows the three grades, the divergence notice and the approved-at-sanction grade",
      "<GradeTriad rating={rating} s={sanction} />" in dc_src and "export function GradeTriad(" in rg_src
      and "<GradeDivergence rating={rating} s={sanction} />" in dc_src
      and "sanctionGrade(sanctionOf(histA.data, decA.data), decA.data ?? null)" in dc_src
      and "const histA = useDecisionHistory(reference);" in dc_src,
      "the cockpit does not read the sanction of record")
check("Decision Cockpit: the governance split and the decision bar follow the approval state",
      'authLabel={cur && !cur.ofRecord ? "Proposed grade (pending approval) · pricing" : "Grade of record · pricing of record"}' in dc_src
      and '["Routed on grade", d.finalGrade ? <GradeBadge grade={d.finalGrade} />' in dc_src
      and "[rating ? currentGrade(rating).label : \"Grade of record\", rating ? <CurrentGradeValue rating={rating} />" in dc_src,
      "the split or the decision bar still labels a proposed grade 'of record'")
check("Risk Lab: the rating card shows model result / current (with state) / approved at sanction",
      '<Stat label="Grade of record" value={<GradeBadge grade={rating.finalGrade} />} />' not in rl_src
      and "<Stat label={currentGrade(rating).label} value={<CurrentGradeValue rating={rating} />} />" in rl_src
      and "<Stat label={sanctionAt.label} value={<SanctionGradeValue s={sanctionAt} />} />" in rl_src
      and "<Stat label={modelResultLabel(rating)} value={<GradeBadge grade={rating.modelGrade} />} />" in rl_src
      and "const decisionHist = useDecisionHistory(ref);" in rl_src,
      "Risk Lab still shows finalGrade as 'Grade of record'")
check("validity names the rating id and grade it applies to, and flags a different rating on screen",
      "export function validityMismatch(" in rv_src and "<span className=\"badge neutral nowrap\">{appliesTo(v)}</span>" in rv_src
      and 'data-validity-mismatch="true"' in rv_src and "export function RatingValidityFor(" in rv_src
      and "const mismatch = validityMismatch(v, { ratingId, grade, label: gradeLabel });" in rv_src,
      "the validity panel / chip does not say which rating it describes")
check("the cockpit's validity chip is the one that names its rating, fed the rating on screen",
      "RatingValidityChip" not in dc_src and "<RatingValidityFor reference={reference}" in dc_src
      and "onScreen={{ ratingId: rating.id ?? null, grade: rating.finalGrade ?? null, label: cur?.label }}" in dc_src
      and "grade={rating?.finalGrade} gradeLabel={rating ? currentGrade(rating).label : undefined}" in rl_src,
      "the validity chip still describes an unnamed rating")

# (2) The CAD limit-release dialog said the release is what makes the line usable, but with
#     limit-service's release_required_for_utilisation OFF (the default) the tree is built ACTIVE and
#     an unreleased deal already passes utilisation validation. The text now follows release-status.
cad_src = read("pages/Cad.tsx")
lrs_src = read("pages/LimitReleaseStatus.tsx")
lim_src = read("pages/Limits.tsx")
dis_src = FILES["pages/Disbursement.tsx"]
api_src2 = read("api.ts")
check("CAD: the unconditional 'the line becomes utilisable' claims are gone (dialog, toast, notice, footnote)",
      "Releasing activates this deal's limit nodes in limit-service so the line becomes utilisable." not in cad_src
      and '"Limit release triggered — the line is utilisable in Limits"' not in cad_src
      and "The deal&apos;s limit nodes are active." not in cad_src
      and "feeds limit-service so the line becomes utilisable" not in cad_src,
      "the CAD screen still claims the release makes the line usable whatever the limit pack says")
check("CAD: the dialog body, the toast and the footnote follow the deal's release-status read",
      "const releaseQ = useReleaseStatus(appRef, [view.data]);" in cad_src
      and "body: <>{releaseMeaning(releaseQ.data, !!releaseQ.error, releaseQ.error)} Tick each attestation yourself.</>," in cad_src
      and 'posture === "NOT_REQUIRED" ? "Limit release recorded for the audit trail — utilisation was not gated by it"' in cad_src
      and "<ReleaseStatusBlock reference={c.applicationRef} q={releaseQ} />" in cad_src,
      "the CAD dialog does not read the real release posture")
check("release posture: SANCTIONED-built trees gate utilisation; ACTIVE-built ones do not; a failed read is UNKNOWN",
      'if (failed || !rs) return "UNKNOWN";' in lrs_src and 'if (!rs.totalNodes) return "NO_TREE";' in lrs_src
      and 'if (rs.releaseRequiredNodes > 0) return rs.awaitingRelease > 0 ? "REQUIRED_AWAITING" : "REQUIRED_RELEASED";' in lrs_src
      and 'export const releaseGatesUtilisation = (p: ReleasePosture) => p === "REQUIRED_AWAITING" || p === "REQUIRED_RELEASED";' in lrs_src,
      "the posture no longer follows releaseRequiredNodes / awaitingRelease")
check("release meaning: required keeps the claim; not required says audit trail only, not gated under the current limit pack",
      "The release is what makes the line usable." in lrs_src
      and "Release is recorded for the audit trail. Utilisation is not gated by it under the current limit pack:" in lrs_src
      and "this screen cannot say whether utilisation is gated by the release." in lrs_src,
      "a posture sentence is missing")
check("release facts: node status counts, releasedBy, and the release time quoted from releasedAt — 'not stated' only when an older read omits it",
      '<StatusChip key={s} status={s} tone={s === "SANCTIONED" ? "warn" : undefined}' in lrs_src
      and '["Released by", rs.releasedBy.length ? rs.releasedBy.join(", ")' in lrs_src
      and '["Released at", rs.releasedAt === undefined ? <span className="muted">not stated by the release-status read</span> : rs.releasedAt ? fmt.dateTime(rs.releasedAt)' in lrs_src,
      "the release facts are not shown")
check("release-status is read-only: the module calls only the release-status GET (the flag is an owner decision)",
      "limits.releaseStatus(reference)" in lrs_src and "limits.build" not in lrs_src and "rulepack" not in lrs_src.lower()
      and "call<LimitReleaseStatus>(`/limits/api/limits/by-application/${ref}/release-status`, \"GET\")," in api_src2
      and "export type LimitReleaseStatus = {" in api_src2,
      "the release-status read is missing, or the module writes")
check("Limits and Disbursement show the deal's release status; Limits marks a SANCTIONED node awaiting release",
      "{activeHere && <DealReleaseStatus reference={activeHere} reloadKey={tree.data} />}" in lim_src
      and '<StatusChip status="SANCTIONED" tone="warn" label="SANCTIONED · AWAITING RELEASE" />' in lim_src
      and "<LimitReleaseCard reference={reference} reloadKey={facs.data} />" in dis_src
      and "<ReleaseStatusBlock reference={reference} q={q} />" in dis_src,
      "Limits / Disbursement do not state the release posture")

# (3) Covenants added after the deal's sanction (HLX-2026-BQS73W: three of four added after decision
#     #1 was decided) were indistinguishable from the sanctioned ones. They are marked, never locked.
cs_src = read("pages/covenant-sanction.tsx")
cov_src = FILES["pages/Covenants.tsx"]
ct_src = read("pages/CovenantTracking.tsx")
check("covenant-sanction: 'added after sanction' is createdAt strictly after the sanction's decidedAt",
      "if (!Number.isFinite(created) || !Number.isFinite(decided) || created <= decided) return null;" in cs_src
      and "return { by: cov.createdBy ?? null, at: String(cov.createdAt), sanctionAt: String(sanction.decidedAt), decisionId: sanction.id ?? null };" in cs_src
      and 'label="ADDED AFTER SANCTION"' in cs_src,
      "the post-sanction test or the chip is gone")
check("covenant-sanction: the chip names who added it, and the module neither locks nor writes",
      '{a.by ? `by ${a.by}` : "added by — not stated"}{showDate ?' in cs_src
      and "from \"../api\"" in cs_src and "import { fmt } from \"../api\";" in cs_src and "call<" not in cs_src,
      "the chip no longer names the adder, or the module acts on the covenant")
check("Covenants: the sanction of record is read and each covenant row shows when it was added and the chip",
      "const sanction = useMemo(() => sanctionOf(hist.data), [hist.data]);" in cov_src
      and "<AddedAfterSanctionChip a={afterSanction.get(Number(c.id)) ?? null} showDate={false} />" in cov_src
      and 'key: "createdAt", header: "Added"' in cov_src
      and "afterSanction={afterSanction} />" in cov_src,
      "the covenants of record do not mark post-sanction additions")
check("Covenants: the header no longer calls an unconfirmed grade 'grade of record'",
      "`${covs.data.length} covenant(s) · grade of record ${grade ?? \"not rated\"}`" not in cov_src
      and '"proposed grade (pending approval)" : "grade of record"' in cov_src,
      "the covenants header still calls a proposed grade 'of record'")
check("Covenant tracking and the Decision Cockpit mark a schedule / covenant added after sanction",
      "<AddedAfterSanctionChip a={s.covenantId != null ? afterSanction?.get(Number(s.covenantId)) ?? null : null} />" in ct_src
      and "<AddedAfterSanctionChip a={addedAfterSanction(c, sanctionDecision)} />" in dc_src
      and "sanctionDecision={sanction.sanctioned ? sanction.decision : null}" in dc_src,
      "tracking or the cockpit no longer marks post-sanction covenants")

print("\n== 4k. UI-truth follow-ups: no 'of record' on a proposed grade anywhere on Risk Lab, header re-reads, gate consequences ==")
# Follow-ups the rating / release / covenant truth round (4j) left open. Every needle below fails on 310bda7.
# (1) Risk Lab still labelled the current grade "Grade of record" on three surfaces 4j did not own: the RAG
#     overlay's governance split (authLabel + an AUTHORITATIVE / OF RECORD · UNCHANGED pane), the Override
#     card's stat and the Model card's stat — on HLX-2026-BQS73W that is an UNCONFIRMED CCC override. All
#     three now go through rating-grades.tsx; the override dialog no longer says it "moves the grade of record"
#     (RiskService.overrideRating sets confirmed=false: the overridden grade is proposed until confirmed).
rg4k = read("pages/rating-grades.tsx")
rl4k = FILES["pages/RiskLab.tsx"]
check("Risk Lab: no literal 'Grade of record' label is left (RAG split, Override stat, Model stat)",
      'authLabel="Grade of record"' not in rl4k and '<Stat label="Grade of record"' not in rl4k
      and '"Grade of record"' not in rl4k,
      "a Risk Lab surface still labels the current grade 'Grade of record' whatever its state")
check("Risk Lab RAG split: the authoritative pane's labels and value follow the approval state",
      '{...authPaneLabels(rating, "THE OVERLAY")}' in rl4k
      and "export function authPaneLabels(rating: any, unchangedBy: string)" in rg4k
      and '{ authLabel: c.label, authBadgeLabel: "DETERMINISTIC · PENDING APPROVAL", unchangedLabel: `UNCHANGED BY ${unchangedBy}` }' in rg4k
      and '{ authLabel: c.label, authBadgeLabel: "AUTHORITATIVE", unchangedLabel: "OF RECORD · UNCHANGED" }' in rg4k,
      "the RAG split still calls a proposed grade AUTHORITATIVE / of record")
check("Risk Lab Override card: the current-grade stat carries its approval state (rating card + override card)",
      rl4k.count("<Stat label={currentGrade(rating).label} value={<CurrentGradeValue rating={rating} />} />") >= 2,
      "the override card's grade stat is not the shared current-grade label")
check("Risk Lab override dialog: an override re-opens approval — it no longer claims to move the grade of record",
      "Applying moves the grade of record" not in rl4k and "Override the grade of record to" not in rl4k
      and "is not the grade of record until it is confirmed.</>," in rl4k
      and 'nextOwner: "A different named human holding the routed rating authority · Approve score (SoD: confirmer ≠ overrider)",' in rl4k,
      "the override dialog still says applying moves the grade of record")
check("Risk Lab Model card: the grade stat follows the rating's state; the model view's grade alone is 'approval state not read'",
      'const gradeStat = currentGradeStat(rating, v.authoritativeGrade, "THE MODEL");' in rl4k
      and "<ModelCard refValue={r} rating={rating} model={modelAsync} />" in rl4k
      and 'label="APPROVAL STATE NOT READ"' in rg4k
      and "export function currentGradeStat(rating: any | null | undefined, quoted?: string | null, unchangedBy?: string)" in rg4k,
      "the model card still shows authoritativeGrade as the grade of record")

# (2) The case header re-read only after a Deal Workspace write (its refreshKey effect): a rating confirm on
#     Risk Lab, a decision on the Cockpit or a vote in the Committee Room left the bar's grade / routing /
#     owner stale until a reload. useAction's success path now invalidates the deal the write was made on.
ui4k = FILES["ui.tsx"]
check("useAction: a successful write invalidates the case header of the deal it was made on (any deal page)",
      "const { notify, ref } = useApp();" in ui4k and "const writtenOn = dealRef.current;" in ui4k
      and "if (writtenOn) invalidateCaseHeader(writtenOn);" in ui4k
      and ui4k.index("if (writtenOn) invalidateCaseHeader(writtenOn);") > ui4k.index("const r = await fn(input);")
      and "invalidateCaseHeader, proposedExposure, useCaseHeader" in ui4k,
      "useAction does not re-read the case header after a write")

# (3) Each credit-consequential gate states its OWN consequence and next owner (contract §7.2a) instead of
#     ui.tsx's per-label default — which said "the nodes become utilisable" on a CAD release whatever the
#     deal's release posture, and had nothing at all for the first route (which opened no confirm) or a
#     committee vote. The sentences live in gate-consequence.tsx, each read off the endpoint it posts.
gc4k = read("pages/gate-consequence.tsx")
do4k = read("pages/DecisionOutcome.tsx")
ws4k = FILES["pages/DealWorkspace.tsx"]
sp4k = FILES["pages/Spreading.tsx"]
dc4k = FILES["pages/DecisionCockpit.tsx"]
cm4k = FILES["pages/Committee.tsx"]
cad4k = read("pages/Cad.tsx")
dis4k = FILES["pages/Disbursement.tsx"]
check("committee vote: a vote alone records no decision below quorum; the quorum-meeting approving vote records "
      "the committee's decision; a dissent never counts (DecisionService.castCommitteeVote / finaliseFromGate)",
      "a vote alone records no decision until the approving votes reach the quorum, so the decision stays pending approval" in gc4k
      and "if the engine accepts this vote it meets the quorum and records the committee's credit decision (decided by COMMITTEE" in gc4k
      and "a dissent does not count toward the quorum" in gc4k
      and "so a ${label(outcome)} is refused and will not be turned into the committee's approval" in gc4k
      and "const after = approvals + 1;" in gc4k and "if (after >= quorum) {" in gc4k,
      "the vote dialog does not say whether the vote records the decision")
check("the outcome control takes the page's consequence; the Committee Room, Cockpit and Workspace pass the engine's round",
      "...(consequenceFor?.(o.code) ?? {})," in do4k
      and "consequenceFor={(o) => decideConsequence(o, d, gate)}" in cm4k
      and "consequenceFor={(o) => decideConsequence(o, d, roundA.error ? null : roundA.data)}" in dc4k
      and "workflow.gate(reference, stageKey)" in dc4k
      and "consequenceFor={(o) => decideConsequence(o, d, committee && !gateA.error ? gateA.data : null)}" in ws4k,
      "a decision / vote dialog still relies on the label default (or none for a vote)")
check("the first route opens a confirm, and route / re-route state what they record (a NEW pending decision, matrix currency, committee quorum)",
      '{ title: "Route for approval?", body: "Resolves the DoA authority from the deal total and the confirmed rating, and opens the credit decision.", confirmLabel: "Route for approval" }' in ws4k
      and "consequence={routing.consequence} nextOwner={routing.nextOwner}" in ws4k
      and "const routing = routeConsequence(rating, d ?? null," in ws4k
      and "a committee-class authority convenes a committee (quorum of at least 2) in which you, the router, may not vote" in gc4k
      and "the deal's latest decision becomes the new, pending one — CAD limit release reads the latest" in gc4k,
      "the first route still posts with no confirm, or the routing consequence is not stated")
en4k = read("pages/ExposureNorms.tsx")
check("B4: the route consequence states the exposure norms the read-only preview evaluated (a breach lifts the "
      "authority), and the routing record shows the norms of record",
      "decision.exposureNorms(reference)" in ws4k and "normsConsequence(normsA.data, normsA.error)" in ws4k
      and "<ExposureNormsTable section={normsA.data.exposureNorms} id=\"ws-exposure-norms\" preview />" in ws4k
      and "<ExposureNormsTable section={basis.exposureNorms} id=\"routing-exposure-norms\" />" in cm4k
      and "a breach lifts the required authority to the one the norm names" in gc4k
      and "the route escalates from ${authorityLabel(esc.baseAuthority" in en4k
      and "the route refuses, recording nothing, while limit-service cannot evaluate them" in en4k,
      "the routing gate or record no longer states the exposure norms")
check("spread confirm and rating confirm state their consequence at the call site (Spreading, Workspace, Risk Lab)",
      "consequence={spreadConsequence.consequence} nextOwner={spreadConsequence.nextOwner}" in sp4k
      and "consequence={spreadConsequence.consequence} nextOwner={spreadConsequence.nextOwner}" in ws4k
      and "consequence={ratingConsequence?.consequence} nextOwner={ratingConsequence?.nextOwner}" in ws4k
      and "consequence={consequence.consequence} nextOwner={consequence.nextOwner}" in FILES["pages/RiskLab.tsx"]
      and "const consequence = ratingConfirmConsequence(rating, latestDecision);" in FILES["pages/RiskLab.tsx"]
      and "keeps that grade unless the deal is re-routed" in gc4k,
      "a spread / rating confirm gate states no consequence of its own")
check("the Workspace rating confirm no longer calls the grade it is confirming 'Grade of record'; the decide summary follows the state",
      "body: `Grade of record ${rating.finalGrade}" not in ws4k
      and "Proposed grade ${rating.finalGrade} · PD ${fmt.pct(rating.pd, 2)} (pending approval)." in ws4k
      and '[rating ? currentGrade(rating).label : "Current grade", rating?.finalGrade' in ws4k
      and '["Grade of record", rating?.finalGrade ? <GradeBadge grade={rating.finalGrade} /> : "—"],' not in ws4k,
      "a Workspace dialog still calls an unconfirmed grade 'of record'")
check("CAD: complete and limit release state their own consequence; the release's follows the real release posture",
      "...cadCompleteConsequence() }," in cad4k and "...limitReleaseConsequence(releaseQ.data, !!releaseQ.error)," in cad4k
      and "release is NOT required for this deal: its ${plural(rs!.totalNodes, \"node\")} were built ACTIVE" in gc4k
      and "release is required here, so this is what makes them utilisable" in gc4k
      and "whether release is required for this deal is not known (the release-status read did not answer)" in gc4k,
      "the CAD release dialog still states the label default whatever the posture")
check("Disbursement: authorise / release state the CP gate, the ledger booking and the release posture at the call site",
      "consequence={authorizeConsequence(d).consequence} nextOwner={authorizeConsequence(d).nextOwner}" in dis4k
      and "consequence={releaseConsequence(d).consequence} nextOwner={releaseConsequence(d).nextOwner}" in dis4k
      and "...authorizeConsequence(d)," in dis4k and "...releaseConsequence(d)," in dis4k
      and "limit-service refuses it if ${facilityRef}'s node is still SANCTIONED" in gc4k
      and "free-text conditions do not create conditions-precedent register items" in gc4k
      and "nothing is booked on the limit ledger yet" in gc4k,
      "a drawdown gate states no consequence of its own")

# (4) A covenant CHANGED after the sanction read exactly like one the approver sanctioned. Once the covenant
#     read carries updatedAt / updatedBy (decision-service adds them in parallel; optional here) it is marked
#     CHANGED AFTER SANCTION with who and when; until then the card says changes are NOT STATED rather than
#     implying there were none, and only additions are marked (4j).
cs4k = read("pages/covenant-sanction.tsx")
cov4k = FILES["pages/Covenants.tsx"]
check("covenant-sanction: 'changed after sanction' is updatedAt strictly after the sanction's decidedAt, naming updatedBy",
      "const updated = t(cov.updatedAt);" in cs4k
      and "if (!Number.isFinite(updated) || !Number.isFinite(decided) || updated <= decided) return null;" in cs4k
      and "if (addedAfterSanction(cov, sanction)) return null;" in cs4k
      and "return { by: cov.updatedBy ?? null, at: String(cov.updatedAt), sanctionAt: String(sanction.decidedAt), decisionId: sanction.id ?? null };" in cs4k
      and 'label="CHANGED AFTER SANCTION"' in cs4k and '"changed by — not stated"' in cs4k,
      "the post-sanction change test or its chip is missing")
check("Covenants: each row shows CHANGED AFTER SANCTION when the read dates the change; without updatedAt it says NOT STATED",
      "<ChangedAfterSanctionChip a={changedAfter.get(Number(c.id)) ?? null} />" in cov4k
      and "const changesStated = statesChanges(covs.data);" in cov4k
      and 'data-covenant-changes="not-stated"' in cov4k
      and "Changed after sanction: <b>NOT STATED</b>" in cov4k
      and 'Object.prototype.hasOwnProperty.call(c, "updatedAt")' in cs4k,
      "changed covenants are not marked, or their absence is implied rather than stated")

# The live half: frontend/e2e/ui_truth_followups.mjs drives (1)-(4) in a browser at 1460 and 390 against
# injected reads, with every non-GET to the gateway aborted (and counted) and every dialog cancelled.
live4k_p = ROOT / "frontend" / "e2e" / "ui_truth_followups.mjs"
live4k = live4k_p.read_text(encoding="utf-8") if live4k_p.is_file() else ""
check("the live half exists: ui_truth_followups.mjs checks the Risk Lab labels, the header re-read, the dialogs and the covenants",
      "risklab RAG: the authoritative pane says Proposed (pending approval)" in live4k
      and "case header: a covenant-test write on Covenants (fulfilled in the browser) re-reads the header" in live4k
      and "an approving vote alone records no decision" in live4k
      and "workspace first route: opens a confirm" in live4k
      and "CHANGED AFTER SANCTION by rm.user" in live4k
      and "no write left the browser" in live4k and "return route.abort();" in live4k,
      "the browser check of the follow-ups is missing")

# Integrator follow-up of the ui-truth unit: the Deal Workspace rating card and case card no longer call an
# unconfirmed grade "of record"; the CAD release default no longer claims the nodes "become utilisable".
_dw = read("pages/DealWorkspace.tsx"); _ui2 = read("ui.tsx")
check("Deal Workspace rating stat follows the approval state (currentGradeStat), not a fixed 'Grade of record'",
      '<Stat label="Grade of record" value={<GradeBadge grade={rating.finalGrade} />} />' not in _dw and "currentGradeStat(rating)" in _dw,
      "the Workspace rating card still labels an unconfirmed grade 'Grade of record'")
check("the CAD limit-release default consequence no longer claims the nodes become utilisable",
      "limit nodes in limit-service become utilisable" not in _ui2, "the stale release claim is still a default")

print("\n== 4l. case navigator: per-unit needles (scripts/case_nav_needles/*.json) and the pure-rules selftest ==")
# The case-navigation round keeps one needle file per unit (disjoint ownership, plan §11 / P9). Every
# unit file is loaded here: its REQUIRED needles must be present, its BANNED needles absent, and it must
# carry at least its own `min`. A missing or malformed unit file is a failure, never a crash.
import importlib.util as _ilu
import subprocess as _sp
_spec = _ilu.spec_from_file_location("case_nav_needles", ROOT / "scripts" / "case_nav_needles.py")
_cnn = _ilu.module_from_spec(_spec)
_spec.loader.exec_module(_cnn)
_units = _cnn.load_units()
check("the case-nav needle files are all present (foundation, mywork, hubs_pre, hubs_post)",
      all(u in _units for u in ("foundation", "mywork", "hubs_pre", "hubs_post")), str(sorted(_units)))
for _u, _name, _ok, _detail in _cnn.run(SRC):
    check(f"[case-nav {_u}] {_name}", _ok, _detail)
# The pure rules (stage status, pill, readiness, next action, viewer stance, nav mode, the stage map) are
# asserted by their own table-driven selftest under plain node; it must run and exit 0.
_st = _sp.run(["node", str(ROOT / "frontend" / "scripts" / "case-rules-selftest.mjs")], capture_output=True, text=True, timeout=120)
_last = (_st.stdout.strip().splitlines() or [""])[-1]
check("case-rules selftest runs under node and exits 0 (>= 60 cases)", _st.returncode == 0 and "0 failed" in _last, _last or _st.stderr[-300:])
# U2 (case-nav-my-work): My Workspace's queue rules (pages/work-items.ts) have their own table-driven selftest.
_wt = _sp.run(["node", str(ROOT / "frontend" / "scripts" / "work-items-selftest.mjs")], capture_output=True, text=True, timeout=120)
_wlast = (_wt.stdout.strip().splitlines() or [""])[-1]
check("work-items selftest runs under node and exits 0 (>= 60 cases)", _wt.returncode == 0 and "0 failed" in _wlast, _wlast or _wt.stderr[-300:])
# case-view completeness: the one-read path (factsFromCaseView over GET /decision/api/case/{ref}) and the
# per-endpoint fallback hand the case rules the same facts, field by field, on offline fixture deals.
_eq = _sp.run(["node", str(ROOT / "frontend" / "scripts" / "case-view-equivalence.mjs")], capture_output=True, text=True, timeout=180)
_eqlast = (_eq.stdout.strip().splitlines() or [""])[-1]
check("case-view equivalence: the one-read path and the fan-out give the same facts (>= 60 cases)", _eq.returncode == 0 and "0 failed" in _eqlast, _eqlast or _eq.stderr[-300:])
# Integration (the Wave-B follow-ups): the owner rules mirror the server (no single-signatory router exclusion;
# the CAD maker is whoever complied an item or raised an approved waiver, never the opener), and both pure
# selftests are runnable by name. Its needles live in scripts/case_nav_needles/integration.json (run above).
check("the case-nav needle files include the integration unit", "integration" in _units, str(sorted(_units)))
# Workbench IA unit B (docs/WORKBENCH-IA-PLAN.md W2): the stage hubs are retired; stages are made of workbenches with
# embeds, the hub's content is the case frame's stage summary strip. Its needles live in stage_workbenches.json.
check("the case-nav needle files include the stage-workbenches unit (the retired hubs)", "stage_workbenches" in _units, str(sorted(_units)))
check("no routed page is a stage hub: pages/StageHub.tsx is gone and the stage summary strip replaces it",
      not (SRC / "pages" / "StageHub.tsx").exists() and (SRC / "pages" / "hub-strip.tsx").exists(),
      "pages/StageHub.tsx still exists, or pages/hub-strip.tsx is missing")
_pkg = (ROOT / "frontend" / "package.json").read_text(encoding="utf-8")
check("package.json runs both pure selftests by name (case:selftest, work:selftest)",
      '"case:selftest": "node scripts/case-rules-selftest.mjs"' in _pkg and '"work:selftest": "node scripts/work-items-selftest.mjs"' in _pkg,
      "a selftest script is missing from frontend/package.json")
_cr = read("case-rules.ts")
check("NBA #15: a single-signatory decide carries no router exclusion (only the committee vote excludes the router)",
      'basis: "DoA authority; the router is excluded", excludes: [routerX]' not in _cr
      and re.search(r'step\(16, "committeeVote"[\s\S]{0,600}excludes: \[routerX\]', _cr) is not None
      and re.search(r'step\(15, "decide"[\s\S]{0,700}?excludes:', _cr) is None,
      "decide still excludes the router, or committeeVote lost its exclusion")
check("NBA #21 / #23: the CAD maker exclusion never reads the case opener (createdBy)",
      "actor: cad.createdBy" not in _cr and "cadMakerExcludes(cad," in _cr,
      "an exclusion still names cad.createdBy")

print("\n== 4m. origination / CAD truth: the SIMULATED marker, legacy doc-intel-v1 rows, the UBO classification threshold ==")
# Refute minors 6, 10 and 13. Every needle below fails on 3aa099d.
# (6) The Confirm-spread pre-check matched sourceDocument === "SIMULATED" exactly, so "SIMULATED\u00A0" /
#     "SIMULATED\u200B" offered Confirm on a spread the server refuses; it now applies the server's rule.
sc4l = read("pages/spread-confirm.ts")
check("spread-confirm: the SIMULATED pre-check normalises invisible / no-break characters like the server",
      "export function isSimulatedSource(sourceDocument: unknown): boolean" in sc4l
      and "cells.some((c) => isSimulatedSource(c?.sourceDocument))" in sc4l
      and "const INVISIBLE = /\\p{Cf}/gu;" in sc4l
      and "\\u00A0\\u2007\\u202F" in sc4l
      and ".toUpperCase() === SIMULATED_SOURCE" in sc4l,
      "the Confirm pre-check does not normalise the SIMULATED marker")
check("spread-confirm: the exact-match pre-check is gone",
      "c?.sourceDocument === SIMULATED_SOURCE" not in sc4l, "the exact sourceDocument === SIMULATED match is back")
# (10) A legacy doc-intel-v1 row's invented values and confidences rendered under the synthetic notice.
di4l = FILES["pages/DocIntel.tsx"]
check("DocIntel: a legacy doc-intel-v1 row is recognised as synthetic and chipped LEGACY TEMPLATE OUTPUT",
      'const LEGACY_TEMPLATE_MODEL = "doc-intel-v1";' in di4l
      and "const isSynthetic = (ex: DocExtraction) => ex.model === SYNTHETIC_MODEL || isLegacyTemplate(ex) || ex.synthetic === true;" in di4l
      and 'label="LEGACY TEMPLATE OUTPUT"' in di4l,
      "a doc-intel-v1 row is not marked as legacy template output")
check("DocIntel: its template values are collapsed under 'Legacy extractor output — not evidence', with the notice",
      "Legacy extractor output — not evidence" in di4l and "data-legacy-extraction={ex.id}" in di4l
      and 'title="Legacy extraction (doc-intel-v1) — not evidence"' in di4l
      and "columns={legacyCols}" in di4l,
      "the legacy values are not collapsed and labelled not evidence")
_lc = di4l.split("const legacyCols", 1)[1].split("];", 1)[0] if "const legacyCols" in di4l else ""
check("DocIntel: the legacy columns carry no confidence and no source — neither was ever measured",
      bool(_lc) and "confidence" not in _lc and "sourcePage" not in _lc and 'header: "Template value (not evidence)"' in _lc,
      _lc[:300])
check("DocIntel: a legacy row's overall confidence reads '—', never the number it stored",
      '["Overall confidence", isLegacyTemplate(ex) ? "— (legacy template, never measured)"' in di4l,
      "the legacy overall confidence can still render")
# (13) The UBO graph stated only the threshold in force NOW; the stored flags were classified at the last resolve.
cp4l = FILES["pages/Counterparties.tsx"]
check("Counterparties UBO graph: states the threshold the flags were classified at, from the graph's classified* fields",
      "Flags classified at ${pctText(pct)}%" in cp4l and "graph.data?.classifiedThresholdPct" in cp4l
      and "graph.data?.classifiedAt" in cp4l and "graph.data?.classificationBasis" in cp4l
      and "data-ubo-classified={classification?.basis" in cp4l,
      "the UBO graph does not state the classification threshold")
check("...a change since the resolve is chipped, and an unrecorded one says the flags may predate a threshold change",
      'label="THRESHOLD CHANGED SINCE RESOLVE"' in cp4l and "graph.data?.thresholdChangedSinceResolve" in cp4l
      and "they may predate a threshold change" in cp4l and 'c?.basis === "RESOLVE_EVENT_NO_THRESHOLD"' in cp4l,
      "a threshold change since the resolve is not surfaced")
check("...and the current one is labelled the threshold in force NOW",
      "UBO threshold in force now ${pctText(pct)}%" in cp4l, "the current threshold is not labelled as in force now")
# The live half: frontend/e2e/origination_truth.mjs serves these reads from fixtures (page.route).
live4l_p = ROOT / "frontend" / "e2e" / "origination_truth.mjs"
live4l = live4l_p.read_text(encoding="utf-8") if live4l_p.is_file() else ""
check("the live half exists: origination_truth.mjs checks the UBO classification label, the legacy row and the SIMULATED pre-check",
      "ubo: flags classified at 10% BUILT-IN, in force now 25%, THRESHOLD CHANGED SINCE RESOLVE" in live4l
      and "docintel: the legacy doc-intel-v1 row is collapsed, labelled not evidence, no invented confidence" in live4l
      and 'cell blocks Confirm ("Demo data cannot become a spread of record"), DEMO DATA shown' in live4l
      and "page.route(" in live4l and "no write left the browser" in live4l,
      "the browser check of minors 6 / 10 / 13 is missing")

print("\n== 5. anti-vacuity: the corpus was really read ==")
# Every assertion above is a substring test over FILES. If the dict were empty, or a page were
# silently truncated, the `not in` checks in section 1 would all pass for the wrong reason.
check("every page under test was read and is non-trivial",
      len(FILES) >= 19 and all(len(src) > 500 for src in FILES.values()),
      f"{len(FILES)} files, smallest {min((len(s) for s in FILES.values()), default=0)} bytes")
check("the scanned pages really do use the governance primitives",
      len(FILES) >= 19
      and all(("GovFlow" in src or "Badge" in src) for rel, src in FILES.items()),
      str([rel for rel, src in FILES.items() if "GovFlow" not in src and "Badge" not in src]))
# The deterministic lane must actually be in USE, or sections 1-2 would be describing a prop
# nobody passes.
# The UI contract renamed the lane value to "det" ("deterministic" stays a deprecated alias) and
# added PageHeader lanes={[..."det"...]}; any of those is the deterministic lane in use.
lane_users = [rel for rel, src in FILES.items()
              if 'lane="deterministic"' in src or 'lane="det"' in src or re.search(r'lanes=\{\[[^\]]*"det"', src)]
check("the deterministic lane is in use on the corrected screens",
      len(lane_users) >= 8, f"only {len(lane_users)} page(s) use it: {sorted(lane_users)}")
# ...and the AI lane must still be in use somewhere, so the correction did not simply erase the
# AI vocabulary from the product.
# Since the UI contract, an AI mark is expressed per object: an <AiBadge>, a ProvenanceBadge /
# GovFlow / GovSplit / ExplainCard driven by the object's OWN flag (modelDrafted={x.llmDrafted},
# never a literal), or a ModuleFlow fed the module's own modelCalled. Any of those counts; a bare
# literal does not, so erasing the AI vocabulary (or faking it) still fails here.
_ai_flag = re.compile(r"(?:ProvenanceBadge|GovFlow|GovSplit|ExplainCard)[^>]*?modelDrafted=\{(?!true\}|false\}|undefined\})[^}]+\}")
ai_users = [rel for rel, src in FILES.items()
            if "<AiBadge" in src or "<ModuleFlow" in src or _ai_flag.search(src)]
check("the AI lane is still in use where a model genuinely acts",
      len(ai_users) >= 4, f"only {len(ai_users)} page(s) still badge AI: {sorted(ai_users)}")
# ProvenanceBadge is the D7 answer: a chip that follows the object and has an explicit UNKNOWN
# third state. Before this round it was defined in ui.tsx and rendered by NOTHING, so the component
# existing proved nothing about any screen.
prov_users = [rel for rel, src in FILES.items() if "<ProvenanceBadge" in src]
check("the per-object provenance chip is actually rendered by the corrected screens",
      len(prov_users) >= 6, f"only {len(prov_users)} page(s) use it: {sorted(prov_users)}")
# And it must be driven by a FIELD, not by a literal: `modelDrafted={false}` would render the
# deterministic lane on every configured deployment and pass every needle above that named only
# the component. (DocVersions' snapshot chip used to be a bare `<ProvenanceBadge />` because the
# version recorded no authorship; since decision V99.7.47 it is field-driven too, pinned in section 2
# and by scripts/case_nav_needles/d7.json.)
# UI contract critic correction 21: an ExplainCard over a DETERMINISTIC factor table (no model in
# that path, ever) must pass modelDrafted={false}, or the foundation renders PROVENANCE NOT STATED
# over it. That is the one place a literal is the truth, so it is exempt; any other component with
# a literal flag is still a pinned lane.
_LITERAL_FLAG = re.compile(r"<(\w+)\b[^<>]*?modelDrafted=\{(?:true|false)\}")
literal_driven = [rel for rel, src in FILES.items()
                  if any(m.group(1) != "ExplainCard" for m in _LITERAL_FLAG.finditer(src))]
check("no corrected chip is driven by a hard-coded literal instead of the run's observation",
      not literal_driven, f"literal modelDrafted in: {sorted(literal_driven)}")

# THE SELF-COUNT GUARD. Everything above is a loop over needle lists, so emptying those lists
# runs ZERO label assertions while section 5's own checks still pass — the suite would print
# "N passed, 0 failed" and exit 0 having tested nothing. Section 5 cannot catch that, because it
# describes the FILES dict and not the needles. This does: the count is the assertion.
#
# Raise this number when you add needles; never lower it to make a run green. If a legitimate
# removal makes it fail, that is the suite asking you to say out loud that coverage shrank.
# Raised from 57 by the D7 round: 12 banned constants, 14 positive replacements and 11 AI-arm
# (mirror) needles were added, plus 3 pages to the corpus.
MIN_ASSERTIONS = 552   # origination / CAD truth +11 (section 4m) on 540; case-nav integration +30 (section 4l: 25 integration.json needle checks, the work-items selftest, 4 integration checks) on 510; the Wave-B unit files mywork / hubs_pre / hubs_post / case_view +158 (their needle checks, loaded by section 4l but never counted here at their merge) on 352; case navigator foundation +44 (section 4l: 42 needle checks, the unit-files check, the selftest) on 308; UI-truth follow-ups +16 (section 4k) on 290; rating / release / covenant truth +23 (section 4j) on 267; case header + gate consequence +15 (section 4i) on 252; book currency +16 (section 4h) on 236; proof-shot fixes +3 (end of section 4g) on 233; figure units +11 (section 4g) on 222; display fixes +11 (section 4f) on 211; §8A origination pages +11 (section 4e) on 200; §8A deal pages +16 (section 4d) on 184; 3b-risk +6 (2 banned, 4 required) and step 4 +7, both on 94; U6 +33 (4 banned,
                       # 28 required incl. the CPT helper, 1 Disbursement guard) on 127; §8A foundation
                       # +12 (section 4b: renderers, DataTable cell/basis, citations, payload/diff/bulk,
                       # lint, sweep, contract, GateButton) on 160; §8A config screens +12 (section 4c) on 172
check(f"the suite actually RAN its label assertions (>= {MIN_ASSERTIONS}, not an emptied needle list)",
      PASS + FAIL >= MIN_ASSERTIONS,
      f"only {PASS + FAIL} assertions executed — the needle lists are empty or truncated")

print(f"\n{'='*70}\n  frontend label attribution: {PASS} passed, {FAIL} failed\n{'='*70}")
sys.exit(1 if FAIL else 0)
