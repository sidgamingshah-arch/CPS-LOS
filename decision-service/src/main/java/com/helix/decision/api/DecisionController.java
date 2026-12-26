package com.helix.decision.api;

import com.helix.decision.dto.Dtos.AddCovenantRequest;
import com.helix.decision.dto.Dtos.DecisionRequest;
import com.helix.decision.entity.Covenant;
import com.helix.decision.entity.CovenantTest;
import com.helix.decision.entity.CreditDecision;
import com.helix.decision.entity.CreditProposal;
import com.helix.decision.entity.GeneratedDocument;
import com.helix.decision.service.CovenantService;
import com.helix.decision.service.CreditProposalService;
import com.helix.decision.service.DecisionService;
import com.helix.decision.service.DocGenService;
import com.helix.decision.service.LifecycleNotifier;
import jakarta.servlet.http.HttpServletResponse;
import jakarta.validation.Valid;
import org.springframework.web.bind.annotation.DeleteMapping;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

import java.util.List;
import java.util.Map;

@RestController
@RequestMapping("/api/decisions")
public class DecisionController {

    private final DecisionService decisions;
    private final CovenantService covenants;
    private final CreditProposalService proposals;
    private final DocGenService docGen;
    private final com.helix.decision.service.AiCamMemoService aiCam;
    /** Mirrors route / decide into approval.queue — after the service's transaction, fail-soft. */
    private final com.helix.decision.service.DecisionQueueMirror queue;
    /** Tells origination / workflow THAT the act happened — after the commit, fail-loud (LIFECYCLE-PLAN §4.1). */
    private final LifecycleNotifier lifecycle;
    /** "Is this a person?" for the proposal sign-off (P0-3c principal kind), run before its transaction. */
    private final com.helix.decision.service.PersonGate personGate;
    /** U1 lane b: the renewal pack's reads, taken here before the proposal's transaction opens. */
    @org.springframework.beans.factory.annotation.Autowired
    private com.helix.decision.service.RenewalPackReads renewalReads;

    public DecisionController(DecisionService decisions, CovenantService covenants, CreditProposalService proposals,
                             DocGenService docGen, com.helix.decision.service.AiCamMemoService aiCam,
                             com.helix.decision.service.DecisionQueueMirror queue, LifecycleNotifier lifecycle,
                             com.helix.decision.service.PersonGate personGate) {
        this.personGate = personGate;
        this.queue = queue;
        this.lifecycle = lifecycle;
        this.decisions = decisions;
        this.covenants = covenants;
        this.proposals = proposals;
        this.docGen = docGen;
        this.aiCam = aiCam;
    }

    @PostMapping("/{reference}/route")
    public CreditDecision route(@PathVariable String reference,
                                @RequestHeader(value = "X-Actor", required = false) String actor,
                                HttpServletResponse response) {
        actor = namedActor(actor, "routing a deal for its credit decision");
        CreditDecision routed = decisions.initiate(reference, actor);
        // initiate's transaction has committed by now: the approval-queue item is created outside it.
        queue.onRouted(routed, actor);
        // Then the lifecycle: origination derives PENDING_APPROVAL from the history, workflow evidences the
        // route. The body stays the CreditDecision; the result is the header (and LIFECYCLE_SYNC_FAILED).
        // H.3: a route the automated policy declined comes back DECIDED — its DECIDED rows are delivered now
        // (no approval-queue item was ever created for it, so there is none to close).
        lifecycleHeader(response, routed != null && "DECIDED".equals(routed.getStatus())
                ? lifecycle.onDecided(routed) : lifecycle.onRouted(routed));
        return routed;
    }

    @PostMapping("/{reference}/decide")
    public CreditDecision decide(@PathVariable String reference, @Valid @RequestBody DecisionRequest req,
                                 @RequestHeader(value = "X-Actor", required = false) String actor,
                                 HttpServletResponse response) {
        actor = namedActor(actor, "recording a credit decision");
        CreditDecision decided = decisions.decide(reference, req, actor);
        queue.onDecided(decided, actor);
        lifecycleHeader(response, lifecycle.onDecided(decided));
        return decided;
    }

    /**
     * The credit decision's two acts name their person: a missing or blank X-Actor is 400. They used to default to
     * 'credit.ops' / 'credit.officer', so an unnamed request was routed or decided under a seeded person's name.
     */
    private static String namedActor(String actor, String act) {
        if (actor == null || actor.isBlank()) {
            throw com.helix.common.web.ApiException.badRequest("X-Actor is required: " + act
                    + " is a named person's act, and no default name stands in for one");
        }
        return actor.strip();
    }

    static void lifecycleHeader(HttpServletResponse response, String value) {
        if (response != null && value != null && !value.isBlank()) {
            response.setHeader(LifecycleNotifier.HEADER, headerSafe(value));
        }
    }

    /**
     * An HTTP header value must be printable ASCII here: Tomcat DROPS a header holding a character outside
     * ISO-8859-1 (an upstream's "—" in a refusal message), so the very failure the header exists to state would
     * vanish. Dashes and quotes are mapped, anything else non-printable becomes '?'.
     */
    static String headerSafe(String v) {
        String s = v.replace('—', '-').replace('–', '-').replace('‘', '\'').replace('’', '\'')
                .replace('“', '"').replace('”', '"').replace("…", "...").replace(' ', ' ');
        StringBuilder out = new StringBuilder(s.length());
        for (int i = 0; i < s.length(); i++) {
            char c = s.charAt(i);
            out.append(c >= 0x20 && c < 0x7F ? c : '?');
        }
        return out.toString();
    }

    /** Book-wide queue of decisions awaiting approval (literal path; matched ahead of /{reference}). */
    @GetMapping("/pending")
    public List<CreditDecision> pending() {
        return decisions.pending();
    }

    @GetMapping("/{reference}")
    public CreditDecision latest(@PathVariable String reference) {
        return decisions.latest(reference);
    }

    @GetMapping("/{reference}/history")
    public List<CreditDecision> history(@PathVariable String reference) {
        return decisions.history(reference);
    }

    @GetMapping("/{reference}/committee-note")
    public Map<String, String> committeeNote(@PathVariable String reference) {
        return decisions.committeeNote(reference);
    }

    /**
     * Committee votes cast against the latest decision (committee/quorum tiers). For a committee tier
     * these are READ BACK FROM workflow-service's approval gate — this service keeps no parallel
     * ledger — so an unreachable engine is a 502 here, never an empty list.
     */
    @GetMapping("/{reference}/votes")
    public List<DecisionService.CommitteeVoteView> votes(@PathVariable String reference) {
        return decisions.votes(reference);
    }

    /**
     * The governed Stage-4 DoP / committee ladder for a jurisdiction: active quantum×grade tiers with
     * their named committee + composition, the full PSB committee ladder reference, the cross-cutting
     * escalation matrix, and the three lines of defence — all config-as-data from the DOA_MATRIX pack.
     */
    @GetMapping("/doa/ladder")
    public Map<String, Object> doaLadder(@RequestParam(defaultValue = "${helix.deployment.jurisdiction}") String jurisdiction) {
        return decisions.doaLadder(jurisdiction);
    }

    /**
     * READ-ONLY preview of the exposure norms (B4) a route of the deal would evaluate now — limit-service's
     * evaluation verbatim plus the authority the DoA tier resolves and the one a breach lifts it to. Writes nothing;
     * the route re-evaluates when it routes. 502 when limit-service cannot be read, 409 when it refuses.
     */
    @GetMapping("/{reference}/exposure-norms")
    public Map<String, Object> exposureNorms(@PathVariable String reference) {
        return decisions.exposureNormsPreview(reference);
    }

    /** Generate the sanction letter for an approved deal (DRAFT + advisory; human-confirm via /api/docs). */
    @PostMapping("/{reference}/sanction-letter")
    public GeneratedDocument sanctionLetter(@PathVariable String reference,
                                            @RequestHeader(value = "X-Actor", defaultValue = "cad.officer") String actor) {
        return docGen.generateSanctionLetter(reference, actor);
    }

    // ---- covenants ----

    @PostMapping("/{reference}/covenants")
    public Covenant addCovenant(@PathVariable String reference, @Valid @RequestBody AddCovenantRequest req,
                                @RequestHeader(value = "X-Actor", defaultValue = "analyst.user") String actor) {
        return covenants.add(reference, req, actor);
    }

    @GetMapping("/{reference}/covenants")
    public List<Covenant> covenants(@PathVariable String reference) {
        return covenants.list(reference);
    }

    @GetMapping("/{reference}/covenants/suggest")
    public List<AddCovenantRequest> suggest(@RequestParam(defaultValue = "BBB") String grade) {
        return covenants.suggest(grade.toUpperCase());
    }

    @DeleteMapping("/covenants/{id}")
    public void deactivate(@PathVariable Long id,
                           @RequestHeader(value = "X-Actor", defaultValue = "analyst.user") String actor) {
        covenants.deactivate(id, actor);
    }

    @PostMapping("/{reference}/covenants/test")
    public List<CovenantTest> testCovenants(@PathVariable String reference,
                                            @RequestHeader(value = "X-Actor", defaultValue = "analyst.user") String actor) {
        return covenants.testAll(reference, actor);
    }

    @GetMapping("/{reference}/covenants/tests")
    public List<CovenantTest> covenantTestHistory(@PathVariable String reference) {
        return covenants.testHistory(reference);
    }

    // ---- credit proposal ----

    /** Available CAM formats for the picker; optional {@code segment} flags/sorts the default first. */
    @GetMapping("/proposal-formats")
    public List<CreditProposalService.ProposalFormatView> proposalFormats(
            @RequestParam(required = false) String segment) {
        return proposals.proposalFormats(segment);
    }

    /**
     * Generate the credit proposal. The optional body {@code {"format": "..."}} selects a CAM format;
     * an empty body (or null format) resolves the deal-segment default, else STANDARD — byte-identical
     * to the pre-format universal proposal.
     */
    @PostMapping("/{reference}/credit-proposal/generate")
    public CreditProposal generateProposal(@PathVariable String reference,
                                           @RequestBody(required = false) ProposalGenerateRequest req,
                                           @RequestHeader(value = "X-Actor", defaultValue = "analyst.user") String actor) {
        String format = req == null ? null : req.format();
        // Module step 4: the AI CAM weave (approved, still-fresh narrative) is computed HERE, before the
        // proposal's transaction opens — its freshness check reads upstream over HTTP.
        return proposals.generate(reference, format, actor, aiCam.weave(reference), renewalReads.pack(reference));
    }

    /** Optional generate body — carries the chosen CAM format code (nullable). */
    public record ProposalGenerateRequest(String format) {
    }

    @GetMapping("/{reference}/credit-proposal")
    public CreditProposal latestProposal(@PathVariable String reference) {
        return proposals.latest(reference);
    }

    @GetMapping("/{reference}/credit-proposal/versions")
    public List<CreditProposal> proposalVersions(@PathVariable String reference) {
        return proposals.versions(reference);
    }

    /**
     * A named person signs off the credit proposal of record — its latest version (owner decision D-L2 (d),
     * 2026-12-03): the act the workflow's CREDIT_PROPOSAL stage closes on. X-Actor is REQUIRED (400); person-only (a
     * SERVICE / AI_AGENT principal is 403, checked here, outside the transaction); the signer is not the person who
     * generated that version (403); 409 with no proposal, a superseded {@code version}, or a version already signed.
     * Writes only {@code signedOffBy} / {@code signedOffAt}; the document is unchanged.
     */
    @PostMapping("/{reference}/credit-proposal/sign-off")
    public CreditProposal signOffProposal(@PathVariable String reference,
                                          @RequestBody(required = false) ProposalSignOffRequest req,
                                          @RequestHeader(value = "X-Actor", required = false) String actor) {
        actor = namedActor(actor, "signing off a credit proposal");
        personGate.requirePerson(actor, "signing off a credit proposal");
        return proposals.signOff(reference, req == null ? null : req.version(), actor);
    }

    /** Optional sign-off body: the version the person read (refused 409 when a re-generate superseded it). */
    public record ProposalSignOffRequest(Integer version) {
    }

    /**
     * Render a credit proposal under a chosen CAM {@code format} WITHOUT persisting a version — no
     * DB write, no CREDIT_PROPOSAL_GENERATED audit. Reuses the format-aware assembly, render-only,
     * so the side-by-side compare on the Credit-Proposal screen can show the actual output of each
     * format without spamming proposal versions. The persisting {@code generate} stays the real action.
     */
    @GetMapping("/{reference}/credit-proposal/preview")
    public CreditProposalService.ProposalPreview previewProposal(
            @PathVariable String reference,
            @RequestParam(required = false) String format,
            // Optional, and deliberately not defaulted: this GET invokes real model calls against a
            // named deal and is now audited for that, but the frontend sends no X-Actor when there
            // is no identity, and fabricating a principal to fill the column would be its own lie.
            @RequestHeader(value = "X-Actor", required = false) String actor) {
        return proposals.preview(reference, format, actor, aiCam.weave(reference), renewalReads.pack(reference));
    }
}
