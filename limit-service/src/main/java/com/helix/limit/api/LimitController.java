package com.helix.limit.api;

import com.helix.limit.dto.Dtos.AddChildRequest;
import com.helix.limit.dto.Dtos.ApplicationStatusResult;
import com.helix.limit.dto.Dtos.CreateRootRequest;
import com.helix.limit.dto.Dtos.ExposureCheckResult;
import com.helix.limit.dto.Dtos.ExtendRequest;
import com.helix.limit.dto.Dtos.FreezeRequest;
import com.helix.limit.dto.Dtos.NodeView;
import com.helix.limit.dto.Dtos.RevolvingReresolution;
import com.helix.limit.dto.Dtos.TreeView;
import com.helix.limit.dto.Dtos.UtilisationRequest;
import com.helix.limit.dto.Dtos.UtilisationResponse;
import com.helix.limit.dto.Dtos.ValidationResult;
import com.helix.limit.entity.LimitNode;
import com.helix.limit.entity.Utilisation;
import com.helix.limit.service.LimitService;
import com.helix.limit.service.UtilisationService;
import jakarta.validation.Valid;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

import java.time.LocalDate;
import java.util.List;

@RestController
@RequestMapping("/api/limits")
public class LimitController {

    private final LimitService limits;
    private final UtilisationService utilisation;

    public LimitController(LimitService limits, UtilisationService utilisation) {
        this.limits = limits;
        this.utilisation = utilisation;
    }

    // ---- construction ----

    @PostMapping("/root")
    public LimitNode createRoot(@Valid @RequestBody CreateRootRequest req,
                                @RequestHeader(value = "X-Actor", defaultValue = "credit.ops") String actor) {
        return limits.createRoot(req, actor);
    }

    @PostMapping("/{parentId}/child")
    public LimitNode addChild(@PathVariable Long parentId, @Valid @RequestBody AddChildRequest req,
                              @RequestHeader(value = "X-Actor", defaultValue = "credit.ops") String actor) {
        return limits.addChild(parentId, req, actor);
    }

    @PostMapping("/build/{applicationRef}")
    public TreeView build(@PathVariable String applicationRef,
                          @RequestHeader(value = "X-Actor", defaultValue = "credit.ops") String actor) {
        return limits.buildFromDeal(applicationRef, actor);
    }

    /** G4: override review queue — confirmed utilisations where an override was exercised (optionally by CIF). */
    @GetMapping("/overrides")
    public List<Utilisation> overrides(@RequestParam(required = false) String cif) {
        return utilisation.overridesApplied(cif);
    }

    // ---- View API (product processor) ----

    @GetMapping("/view")
    public Object view(@RequestParam(required = false) String cif,
                       @RequestParam(required = false) String line) {
        if (line != null && !line.isBlank()) {
            return limits.node(line);
        }
        return limits.treeView(cif);
    }

    @GetMapping("/line/{reference}")
    public NodeView line(@PathVariable String reference) {
        return limits.node(reference);
    }

    @GetMapping("/by-application")
    public List<com.helix.limit.entity.LimitNode> byApplication(@RequestParam String applicationRef) {
        return limits.nodesByApplication(applicationRef);
    }

    @GetMapping("/by-facility")
    public com.helix.limit.entity.LimitNode byFacility(@RequestParam String applicationRef,
                                                       @RequestParam String facilityRef) {
        return limits.nodeByFacility(applicationRef, facilityRef);
    }

    /**
     * Re-resolve revolving PROVENANCE for a deal's limit tree against the governed
     * {@code FACILITY_MASTER} as it stands now — the way back from a node whose revolving-ness
     * nobody could determine when the tree was built (config-service unreachable, or the product
     * not yet authored). Only ever adopts a governed answer; never overrules a human's explicit
     * flag, and changes nothing at all when config cannot be read. Idempotent.
     */
    @PostMapping("/by-application/{applicationRef}/revolving/reresolve")
    public RevolvingReresolution reresolveRevolving(
            @PathVariable String applicationRef,
            @RequestHeader(value = "X-Actor", defaultValue = "credit.ops") String actor) {
        return limits.reresolveRevolving(applicationRef, actor);
    }

    /** Re-sync a facility node after an approved post-sanction amendment (absolute targets; retry-safe). */
    @PostMapping("/resync-facility")
    public com.helix.limit.entity.LimitNode resyncFacility(@RequestBody java.util.Map<String, Object> req,
                                                           @RequestHeader("X-Actor") String actor) {
        String applicationRef = String.valueOf(req.get("applicationRef"));
        String facilityRef = String.valueOf(req.get("facilityRef"));
        Double newAmount = req.get("newAmount") == null ? null : ((Number) req.get("newAmount")).doubleValue();
        Integer newTenor = req.get("newTenorMonths") == null ? null : ((Number) req.get("newTenorMonths")).intValue();
        String amendmentRef = req.get("amendmentRef") == null ? null : String.valueOf(req.get("amendmentRef"));
        return limits.resyncFacility(applicationRef, facilityRef, newAmount, newTenor, amendmentRef, actor);
    }

    @GetMapping("/{cif}/exposure")
    public ExposureCheckResult exposure(@PathVariable String cif) {
        return limits.exposureCheck(cif, 0);
    }

    @GetMapping("/{cif}/ledger")
    public List<Utilisation> ledger(@PathVariable String cif) {
        return utilisation.ledgerFor(cif);
    }

    // ---- Validation API ----

    @PostMapping("/validate")
    public ValidationResult validate(@RequestParam String cif, @RequestParam String line,
                                     @RequestParam double amount,
                                     @RequestParam(required = false) String currency,
                                     @RequestParam(required = false) Integer tenorMonths) {
        return utilisation.validate(cif, line, amount, currency, tenorMonths);
    }

    // ---- Utilisation API (UTILISE / RELEASE / RESERVE / REVERSAL; multi-action) ----

    @PostMapping("/utilise")
    public UtilisationResponse utilise(@Valid @RequestBody UtilisationRequest req,
                                       @RequestHeader(value = "X-Actor", defaultValue = "product.processor") String actor) {
        return utilisation.apply(req, actor);
    }

    // ---- maintenance ----

    @PostMapping("/{id}/freeze")
    public LimitNode freeze(@PathVariable Long id, @RequestBody(required = false) FreezeRequest req,
                            @RequestHeader(value = "X-Actor", defaultValue = "credit.ops") String actor) {
        return limits.setStatus(id, "FROZEN", req == null ? null : req.reason(), actor);
    }

    @PostMapping("/{id}/unfreeze")
    public LimitNode unfreeze(@PathVariable Long id,
                              @RequestHeader(value = "X-Actor", defaultValue = "credit.ops") String actor) {
        return limits.setStatus(id, "ACTIVE", null, actor);
    }

    /** Application-scoped freeze: drives every limit node for the deal to FROZEN (idempotent; empty tree = no-op). */
    @PostMapping("/by-application/{applicationRef}/freeze")
    public ApplicationStatusResult freezeApplication(
            @PathVariable String applicationRef,
            @RequestBody(required = false) FreezeRequest req,
            @RequestHeader(value = "X-Actor", defaultValue = "credit.ops") String actor) {
        return limits.setApplicationStatus(applicationRef, "FROZEN", req == null ? null : req.reason(), actor);
    }

    /** Application-scoped release: drives every (non-closed) limit node for the deal back to ACTIVE. */
    @PostMapping("/by-application/{applicationRef}/unfreeze")
    public ApplicationStatusResult unfreezeApplication(
            @PathVariable String applicationRef,
            @RequestBody(required = false) FreezeRequest req,
            @RequestHeader(value = "X-Actor", defaultValue = "credit.ops") String actor) {
        return limits.setApplicationStatus(applicationRef, "ACTIVE", req == null ? null : req.reason(), actor);
    }

    /**
     * P0-1d release: moves every SANCTIONED node of the deal to ACTIVE so it can be utilised. A named
     * human (X-Actor required, no default; a system principal is 403), under the credit decision of
     * record re-read now (409 unless DECIDED APPROVE / CONDITIONAL_APPROVE; 502 when unreadable).
     */
    @PostMapping("/by-application/{applicationRef}/release")
    public ApplicationStatusResult releaseApplication(
            @PathVariable String applicationRef,
            @RequestBody(required = false) FreezeRequest req,
            @RequestHeader(value = "X-Actor", required = false) String actor) {
        return limits.releaseApplication(applicationRef, req == null ? null : req.reason(), actor);
    }

    /**
     * Read-only release posture of a deal's limit tree: nodes awaiting release, by status, released by, the
     * latest {@code releasedAt}, and a per-node row ({@code releaseRequired} / {@code releasedBy} /
     * {@code releasedAt}, NULL where not stored). decision-service's CAD limit release reads it to decide
     * whether there is anything to release.
     */
    @GetMapping("/by-application/{applicationRef}/release-status")
    public java.util.Map<String, Object> releaseStatus(@PathVariable String applicationRef) {
        return limits.releaseStatus(applicationRef);
    }

    @PostMapping("/{id}/extend")
    public LimitNode extend(@PathVariable Long id, @Valid @RequestBody ExtendRequest req,
                            @RequestHeader(value = "X-Actor", defaultValue = "credit.ops") String actor) {
        return limits.extend(id, LocalDate.parse(req.expiryDate()), actor);
    }
}
