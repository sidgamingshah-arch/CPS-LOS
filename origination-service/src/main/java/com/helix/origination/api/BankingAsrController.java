package com.helix.origination.api;

import com.fasterxml.jackson.core.type.TypeReference;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.helix.origination.dto.BankingAsrDtos.ConfirmRequest;
import com.helix.origination.dto.BankingAsrDtos.CreateAsrRequest;
import com.helix.origination.entity.BankingAsr;
import com.helix.origination.service.BankingAsrService;
import jakarta.validation.Valid;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * Banking Account Statement Review (ASR) — account-conduct analysis captured during
 * origination. Metrics are computed deterministically from the posted monthly lines; an
 * optional advisory narrative is drafted at the AI boundary and never mutates a metric.
 * Every write takes X-Actor and is audited; the ASR never mutates an authoritative figure.
 *
 * <p>Every response is the record exactly as before plus {@code summaryLlmDrafted}: whether a model
 * drafted the persisted advisory summary ({@link BankingAsrService#summaryLlmDrafted}), so the screen
 * badges the summary from the API's own flag. {@code null} when there is no summary yet.</p>
 */
@RestController
@RequestMapping("/api/banking-asr")
public class BankingAsrController {

    private static final TypeReference<LinkedHashMap<String, Object>> AS_MAP = new TypeReference<>() { };

    private final BankingAsrService asr;
    private final ObjectMapper mapper;

    public BankingAsrController(BankingAsrService asr, ObjectMapper mapper) {
        this.asr = asr;
        this.mapper = mapper;
    }

    /** The record as Jackson renders it (same mapper, same shape) plus its summary's own provenance flag. */
    private Map<String, Object> view(BankingAsr a) {
        Map<String, Object> m = mapper.convertValue(a, AS_MAP);
        m.put("summaryLlmDrafted", asr.summaryLlmDrafted(a));
        return m;
    }

    @PostMapping
    public Map<String, Object> create(@Valid @RequestBody CreateAsrRequest req,
                                      @RequestHeader(value = "X-Actor", defaultValue = "analyst.user") String actor) {
        return view(asr.create(req, actor));
    }

    @GetMapping
    public List<Map<String, Object>> list(@RequestParam(required = false) String applicationRef) {
        return asr.list(applicationRef).stream().map(this::view).toList();
    }

    @GetMapping("/{asrRef}")
    public Map<String, Object> get(@PathVariable String asrRef) {
        return view(asr.get(asrRef));
    }

    @PostMapping("/{asrRef}/summary")
    public Map<String, Object> summary(@PathVariable String asrRef,
                                       @RequestHeader(value = "X-Actor", defaultValue = "analyst.user") String actor) {
        return view(asr.summary(asrRef, actor));
    }

    @PostMapping("/{asrRef}/confirm")
    public Map<String, Object> confirm(@PathVariable String asrRef,
                                       @RequestBody(required = false) ConfirmRequest req,
                                       @RequestHeader(value = "X-Actor", defaultValue = "credit.officer") String actor) {
        return view(asr.confirm(asrRef, req == null ? null : req.note(), actor));
    }
}
