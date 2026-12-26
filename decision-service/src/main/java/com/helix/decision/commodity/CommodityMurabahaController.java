package com.helix.decision.commodity;

import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

import java.util.Map;

/**
 * Theme T2: a Murabaha's commodity trade. {@code GET /{ref}} is the read the deal workspace renders (the facilities,
 * their trades and steps, the next step and its preconditions); every POST is a named person's act (X-Actor required,
 * 400). Nothing here moves a figure or a decision of record.
 */
@RestController
@RequestMapping("/api/commodity-murabaha")
public class CommodityMurabahaController {

    private final CommodityMurabahaService service;

    public CommodityMurabahaController(CommodityMurabahaService service) {
        this.service = service;
    }

    public record PurchaseRequest(String brokerCode, String commodity, String note) {
    }

    public record SaleRequest(Long acceptanceDocumentId, String note) {
    }

    public record CancelRequest(String reason) {
    }

    @GetMapping("/{reference}")
    public Map<String, Object> view(@PathVariable String reference) {
        return service.view(reference);
    }

    @GetMapping("/trades/{id}")
    public Map<String, Object> trade(@PathVariable Long id) {
        return service.tradeRead(id);
    }

    @PostMapping("/{reference}/facilities/{facilityRef}/purchase")
    public Map<String, Object> purchase(@PathVariable String reference, @PathVariable String facilityRef,
                                        @RequestBody(required = false) PurchaseRequest req,
                                        @RequestHeader(value = "X-Actor", required = false) String actor) {
        return service.purchase(reference, facilityRef, req == null ? null : req.brokerCode(),
                req == null ? null : req.commodity(), req == null ? null : req.note(), actor);
    }

    @PostMapping("/trades/{id}/resend")
    public Map<String, Object> resend(@PathVariable Long id,
                                      @RequestHeader(value = "X-Actor", required = false) String actor) {
        return service.resend(id, actor);
    }

    @PostMapping("/trades/{id}/confirmations/fetch")
    public Map<String, Object> fetch(@PathVariable Long id,
                                     @RequestHeader(value = "X-Actor", required = false) String actor) {
        return service.fetchConfirmations(id, actor);
    }

    @PostMapping("/trades/{id}/sale")
    public Map<String, Object> sale(@PathVariable Long id, @RequestBody(required = false) SaleRequest req,
                                    @RequestHeader(value = "X-Actor", required = false) String actor) {
        return service.sale(id, req == null ? null : req.acceptanceDocumentId(), req == null ? null : req.note(), actor);
    }

    @PostMapping("/trades/{id}/cancel")
    public Map<String, Object> cancel(@PathVariable Long id, @RequestBody(required = false) CancelRequest req,
                                      @RequestHeader(value = "X-Actor", required = false) String actor) {
        return service.cancel(id, req == null ? null : req.reason(), actor);
    }
}
