package com.helix.risk.api;

import com.helix.risk.dto.RarocCaseDtos.AttachRarocCaseRequest;
import com.helix.risk.dto.RarocCaseDtos.OpenRarocCaseRequest;
import com.helix.risk.dto.RarocCaseDtos.UpdateRarocInputsRequest;
import com.helix.risk.dto.RarocCaseDtos.WithdrawRarocCaseRequest;
import com.helix.risk.entity.RarocCase;
import com.helix.risk.service.RarocCaseService;
import jakarta.validation.Valid;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.PutMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

import java.util.List;

/**
 * Standalone RAROC workflow API ({@code /api/raroc-cases}; {@code /risk/api/raroc-cases} through
 * the gateway). Prices a prospective transaction that has no deal yet — initiated from scratch or
 * seeded from an existing application ("from CP").
 *
 * <p>Deliberately a SEPARATE resource from {@code /api/risk/{reference}/…}: those paths are keyed
 * by a real application reference, and a standalone case has none. The acting identity is always
 * the {@code X-Actor} header. Opening / re-quoting / attaching / withdrawing are named-human
 * transitions; pricing is deterministic and writes only the case row — never an application's
 * pricing or capital of record.
 */
@RestController
@RequestMapping("/api/raroc-cases")
public class RarocCaseController {

    private final RarocCaseService service;

    public RarocCaseController(RarocCaseService service) {
        this.service = service;
    }

    /** Open a case. Body may carry {@code seedFromApplicationReference} for the from-CP path. */
    @PostMapping
    public RarocCase open(@RequestBody(required = false) OpenRarocCaseRequest req,
                          @RequestHeader(value = "X-Actor", defaultValue = "") String actor) {
        return service.open(req, actor);
    }

    /** Re-capture inputs on an open (DRAFT / PRICED) case. */
    @PutMapping("/{caseRef}/inputs")
    public RarocCase updateInputs(@PathVariable String caseRef,
                                  @RequestBody(required = false) UpdateRarocInputsRequest req,
                                  @RequestHeader(value = "X-Actor", defaultValue = "") String actor) {
        return service.updateInputs(caseRef, req, actor);
    }

    /** Price the case deterministically through the shared engines. */
    @PostMapping("/{caseRef}/price")
    public RarocCase price(@PathVariable String caseRef,
                           @RequestHeader(value = "X-Actor", defaultValue = "") String actor) {
        return service.price(caseRef, actor);
    }

    /** Attach / convert the case to a real deal — the human transition. */
    @PostMapping("/{caseRef}/attach")
    public RarocCase attach(@PathVariable String caseRef,
                            @Valid @RequestBody AttachRarocCaseRequest req,
                            @RequestHeader(value = "X-Actor", defaultValue = "") String actor) {
        return service.attach(caseRef, req, actor);
    }

    /** Withdraw the case (quote lost / abandoned); the row and its trail are kept. */
    @PostMapping("/{caseRef}/withdraw")
    public RarocCase withdraw(@PathVariable String caseRef,
                              @RequestBody(required = false) WithdrawRarocCaseRequest req,
                              @RequestHeader(value = "X-Actor", defaultValue = "") String actor) {
        return service.withdraw(caseRef, req, actor);
    }

    @GetMapping("/{caseRef}")
    public RarocCase get(@PathVariable String caseRef) {
        return service.get(caseRef);
    }

    /**
     * @param applicationReference only cases a human ATTACHED to that deal
     * @param seededFrom           only cases whose inputs were seeded from that deal (provenance)
     */
    @GetMapping
    public List<RarocCase> list(@RequestParam(required = false) String applicationReference,
                                @RequestParam(required = false) String seededFrom) {
        return service.list(applicationReference, seededFrom);
    }
}
