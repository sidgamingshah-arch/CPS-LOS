package com.helix.portfolio.cbs;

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

/**
 * Theme Q: the CBS delivery outbox's reads and its one human act. Every call needs an X-Actor holding
 * {@code cbs-delivery-operate}; the requeue is person-only with a reason. Nothing here writes a figure of record.
 */
@RestController
@RequestMapping("/api/cbs")
public class CbsDeliveryController {

    private final CbsDeliveryService service;

    public CbsDeliveryController(CbsDeliveryService service) {
        this.service = service;
    }

    @GetMapping("/coverage")
    public Map<String, Object> coverage(@RequestParam(required = false) String asOf,
                                        @RequestHeader(value = "X-Actor", required = false) String actor) {
        return service.coverage(actor, asOf);
    }

    @GetMapping("/deliveries")
    public List<Map<String, Object>> deliveries(@RequestParam(required = false) String status,
                                                @RequestParam(required = false) String endpoint,
                                                @RequestHeader(value = "X-Actor", required = false) String actor) {
        return service.list(actor, status, endpoint);
    }

    @GetMapping("/deliveries/{id}")
    public Map<String, Object> delivery(@PathVariable long id,
                                        @RequestHeader(value = "X-Actor", required = false) String actor) {
        return service.get(id, actor);
    }

    /**
     * Q4: the CBS's asynchronous acknowledgement (a canonical CORE_BANKING envelope, payload {@code helix.cbs.ack/1}).
     * The body is read raw, so the evidence stored is the bytes the CBS sent.
     */
    @PostMapping(value = "/acknowledgements/ingest/core-banking", consumes = "application/json")
    public com.helix.common.ingest.Ingestion.Result acknowledge(@RequestBody byte[] body,
                                                               @RequestHeader(value = "X-Actor", required = false) String actor) {
        return service.ingestAck(body, actor);
    }

    @PostMapping("/deliveries/{id}/requeue")
    public Map<String, Object> requeue(@PathVariable long id, @RequestBody(required = false) Map<String, Object> body,
                                       @RequestHeader(value = "X-Actor", required = false) String actor) {
        Object reason = body == null ? null : body.get("reason");
        return service.requeue(id, actor, reason == null ? null : String.valueOf(reason));
    }
}
