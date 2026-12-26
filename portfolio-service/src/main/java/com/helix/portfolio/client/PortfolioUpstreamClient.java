package com.helix.portfolio.client;

import com.helix.common.http.HelixRestClients;
import com.helix.common.web.UpstreamErrors;
import com.fasterxml.jackson.annotation.JsonIgnoreProperties;
import com.helix.common.web.ApiException;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Component;
import org.springframework.web.client.RestClient;

import java.util.List;
import java.util.Map;

/** Pulls deal facts, rule packs and covenants from upstream services for portfolio analytics. */
@Component
public class PortfolioUpstreamClient {

    private static final Logger log = LoggerFactory.getLogger(PortfolioUpstreamClient.class);

    private final RestClient config;
    private final RestClient counterparty;
    private final RestClient origination;
    private final RestClient risk;
    private final RestClient decision;
    private final RestClient limit;

    public PortfolioUpstreamClient(@Value("${helix.config-service.base-url}") String configUrl,
                                   @Value("${helix.counterparty-service.base-url}") String counterpartyUrl,
                                   @Value("${helix.origination-service.base-url}") String originationUrl,
                                   @Value("${helix.risk-service.base-url}") String riskUrl,
                                   @Value("${helix.decision-service.base-url}") String decisionUrl,
                                   @Value("${helix.limit-service.base-url}") String limitUrl) {
        this.config = HelixRestClients.build("portfolio.config", configUrl);
        this.counterparty = HelixRestClients.build("portfolio.counterparty", counterpartyUrl);
        this.origination = HelixRestClients.build("portfolio.origination", originationUrl);
        this.risk = HelixRestClients.build("portfolio.risk", riskUrl);
        this.decision = HelixRestClients.build("portfolio.decision", decisionUrl);
        this.limit = HelixRestClients.build("portfolio.limit", limitUrl);
    }

    private RestClient client(String svc) {
        return switch (svc) {
            case "origination" -> origination;
            case "risk" -> risk;
            case "decision" -> decision;
            case "config" -> config;
            case "counterparty" -> counterparty;
            case "limit" -> limit;
            default -> null;
        };
    }

    /**
     * Strict list GET used by the exception rollup: on success returns the rows, on any
     * failure it PROPAGATES the exception so the caller can degrade that one source to a
     * warning (rather than the fail-soft {@link #getList} which silently returns empty and
     * cannot be distinguished from a genuinely empty source). The warning is still logged.
     *
     * @throws UpstreamUnavailable naming the service and the reason in words (never its body)
     */
    @SuppressWarnings("unchecked")
    public List<Map<String, Object>> getListOrThrow(String svc, String uri, Object... vars) {
        RestClient c = client(svc);
        if (c == null) {
            throw new IllegalArgumentException("unknown service: " + svc);
        }
        try {
            List<?> raw = c.get().uri(uri, vars).retrieve().body(List.class);
            return raw == null ? List.of() : (List<Map<String, Object>>) raw;
        } catch (Exception e) {
            log.warn("upstream {} {} unavailable ({})", svc, uri, e.getMessage());
            throw new UpstreamUnavailable(svc + "-service", UpstreamErrors.reason(svc + "-service", e), e);
        }
    }

    /**
     * A strict read that failed: the service that could not be read ({@code decision-service}) and why, in
     * words ({@code 400 Bad Request}, {@code not reachable (Connection refused)}) — never the upstream body.
     */
    public static final class UpstreamUnavailable extends IllegalStateException {
        private final String service;
        private final String reason;

        public UpstreamUnavailable(String service, String reason, Throwable cause) {
            super(service + " could not be read: " + reason, cause);
            this.service = service;
            this.reason = reason;
        }

        public String service() {
            return service;
        }

        public String reason() {
            return reason;
        }
    }

    /**
     * Best-effort counterparty-group key for the concentration group dimension.
     * Returns {@code GRP-<id>} when the obligor is tagged to a group, else the
     * obligor's own reference (ungrouped obligors are their own group of one).
     */
    @SuppressWarnings("unchecked")
    public String groupRefFor(String counterpartyRef) {
        if (counterpartyRef == null) return null;
        try {
            Map<String, Object> cp = counterparty.get()
                    .uri("/api/counterparties/by-reference/{ref}", counterpartyRef)
                    .retrieve().body(Map.class);
            if (cp != null && cp.get("groupId") != null) {
                return "GRP-" + cp.get("groupId");
            }
        } catch (Exception e) {
            log.debug("group lookup failed for {} ({})", counterpartyRef, e.getMessage());
        }
        return counterpartyRef;
    }

    /**
     * Escalates a monitoring signal into a SYSTEM-opened collections case on
     * decision-service. Idempotent on its side (one active case per facility);
     * best-effort here — a sweep never fails because the escalation call hiccuped,
     * but a real failure is logged at WARN so it's discoverable. Returns the case id
     * when known, else null.
     */
    @SuppressWarnings("unchecked")
    public Long openCollectionsCase(String applicationReference, int dpd, double overdueAmount, String trigger) {
        try {
            Map<String, Object> body = Map.of("daysPastDue", dpd, "overdueAmount", overdueAmount,
                    "trigger", trigger == null ? "" : trigger);
            Map<String, Object> res = decision.post()
                    .uri("/api/collections/{ref}/monitoring/open", applicationReference)
                    .header("X-Actor", "SYSTEM:monitoring")
                    .body(body)
                    .retrieve().body(Map.class);
            Object id = res == null ? null : res.get("id");
            return id instanceof Number n ? n.longValue() : null;
        } catch (Exception e) {
            log.warn("collections auto-open failed for {} ({})", applicationReference, e.getMessage());
            return null;
        }
    }

    @JsonIgnoreProperties(ignoreUnknown = true)
    public record RulePackDto(String code, int version, Map<String, Object> payload) {
        public double number(String key, double fallback) {
            Object v = payload == null ? null : payload.get(key);
            return v instanceof Number n ? n.doubleValue() : fallback;
        }

        @SuppressWarnings("unchecked")
        public Map<String, Object> map(String key) {
            Object v = payload == null ? null : payload.get(key);
            return v instanceof Map<?, ?> m ? (Map<String, Object>) m : Map.of();
        }
    }

    @JsonIgnoreProperties(ignoreUnknown = true)
    public record CreditInputsDto(String applicationReference, String counterpartyRef, String counterpartyName,
                                  String jurisdiction, String segment, String sector, String facilityType,
                                  double requestedAmount, String currency, int tenorMonths, double collateralValue,
                                  boolean secured, Map<String, Double> ratios, Map<String, Double> latestFinancials) {
    }

    /** Restructure state pulled from decision-service for the RBI classification floor. */
    public record RestructureContextDto(boolean restructured, java.time.Instant restructuredAt) {
    }

    @JsonIgnoreProperties(ignoreUnknown = true)
    public record RatingDto(String finalGrade, double pd, double lgd, double ead) {
    }

    @JsonIgnoreProperties(ignoreUnknown = true)
    public record CapitalDto(double rwa, double capitalRequired, String exposureClass) {
    }

    @JsonIgnoreProperties(ignoreUnknown = true)
    public record PricingDto(double recommendedRate, double raroc, double hurdleRaroc, double expectedLoss,
                             double capitalCharge, double costOfFundsAmount, double opexAmount, double ead,
                             boolean belowHurdle) {
    }

    @JsonIgnoreProperties(ignoreUnknown = true)
    public record RiskSummaryDto(RatingDto rating, CapitalDto capital, PricingDto pricing) {
    }

    @JsonIgnoreProperties(ignoreUnknown = true)
    public record CovenantDto(Long id, String metric, String operator, double threshold, String breachSeverity,
                              List<String> onBreach, boolean active) {
    }

    public RulePackDto pack(String jurisdiction, String type, RulePackDto fallback) {
        try {
            RulePackDto p = config.get().uri(uri -> uri.path("/api/rulepacks")
                            .queryParam("jurisdiction", jurisdiction).queryParam("type", type).build())
                    .retrieve().body(RulePackDto.class);
            return p != null ? p : fallback;
        } catch (Exception e) {
            log.warn("config-service unreachable for {}/{}; using fallback ({})", type, jurisdiction, e.getMessage());
            return fallback;
        }
    }

    /**
     * Theme Q (Q3): how config answered for a jurisdiction's NPA_STAGING pack. Unlike {@link #pack}, the three cases
     * are told apart: {@code NONE} (a 404: no pack in force), {@code FOUND} (the pack, still to be checked against the
     * schema by the caller) and {@code UNREADABLE} (any other failure, with its reason).
     */
    public record StagingPackRead(String outcome, RulePackDto pack, String reason) {
    }

    public StagingPackRead stagingPack(String jurisdiction) {
        try {
            RulePackDto p = config.get().uri(uri -> uri.path("/api/rulepacks")
                            .queryParam("jurisdiction", jurisdiction).queryParam("type", "NPA_STAGING").build())
                    .retrieve().body(RulePackDto.class);
            if (p == null) return new StagingPackRead("UNREADABLE", null, "config-service answered with no body");
            return new StagingPackRead("FOUND", p, null);
        } catch (org.springframework.web.client.HttpClientErrorException.NotFound nf) {
            return new StagingPackRead("NONE", null, null);
        } catch (Exception e) {
            log.warn("config-service unreachable for NPA_STAGING/{}; staging on the PROVISIONING keys ({})",
                    jurisdiction, UpstreamErrors.reason(e));
            return new StagingPackRead("UNREADABLE", null, UpstreamErrors.reason(e));
        }
    }

    /** Theme Q (Q5): a pack version by code + version, active or not (config's lookup), read STRICTLY. */
    @JsonIgnoreProperties(ignoreUnknown = true)
    public record PackVersionDto(Long id, String code, String type, String jurisdiction, int version, boolean active,
                                 Map<String, Object> payload) {
    }

    public PackVersionDto lookupPackStrict(String code, int version) {
        try {
            PackVersionDto p = config.get().uri(uri -> uri.path("/api/rulepacks/lookup")
                            .queryParam("code", code).queryParam("version", version).build())
                    .retrieve().body(PackVersionDto.class);
            if (p == null) throw new ApiException(HttpStatus.BAD_GATEWAY, "config-service answered no pack");
            return p;
        } catch (org.springframework.web.client.HttpClientErrorException.NotFound nf) {
            throw ApiException.notFound("config-service holds no pack " + code + " v" + version);
        } catch (ApiException e) {
            throw e;
        } catch (Exception e) {
            throw new ApiException(HttpStatus.BAD_GATEWAY, "config-service unavailable for pack " + code + " v"
                    + version + ": " + UpstreamErrors.reason(e));
        }
    }

    public CreditInputsDto creditInputs(String reference) {
        try {
            return origination.get().uri("/api/applications/{ref}/credit-inputs", reference)
                    .retrieve().body(CreditInputsDto.class);
        } catch (Exception e) {
            throw new ApiException(HttpStatus.BAD_GATEWAY, "origination-service unavailable: " + UpstreamErrors.reason(e));
        }
    }

    public RiskSummaryDto riskSummary(String reference) {
        try {
            return risk.get().uri("/api/risk/{ref}", reference).retrieve().body(RiskSummaryDto.class);
        } catch (Exception e) {
            throw new ApiException(HttpStatus.BAD_GATEWAY, "risk-service unavailable: " + UpstreamErrors.reason(e));
        }
    }

    public List<CovenantDto> covenants(String reference) {
        try {
            CovenantDto[] arr = decision.get().uri("/api/decisions/{ref}/covenants", reference)
                    .retrieve().body(CovenantDto[].class);
            return arr == null ? List.of() : List.of(arr);
        } catch (Exception e) {
            log.warn("decision-service unreachable for covenants/{} ({})", reference, e.getMessage());
            return List.of();
        }
    }

    /**
     * Pulls the restructure state for a deal from decision-service's collections register:
     * the latest RESTRUCTURED case with a restructure timestamp. Resilient — any failure
     * (or no such case) returns not-restructured, so the ECL floor is simply not applied.
     */
    public RestructureContextDto restructureContext(String reference) {
        try {
            return restructureFrom(getList("decision", "/api/collections?reference={r}", reference));
        } catch (Exception e) {
            log.warn("decision-service restructure context unavailable for {} ({})", reference, e.getMessage());
            return new RestructureContextDto(false, null);
        }
    }

    /**
     * Theme Q (Q5): the same restructure read, STRICT — an outage throws {@link UpstreamUnavailable} instead of
     * reading as "not restructured", so a caller that must state its completeness (the Staging Impact Preview) can.
     */
    public RestructureContextDto restructureContextStrict(String reference) {
        return restructureFrom(getListOrThrow("decision", "/api/collections?reference={r}", reference));
    }

    private static RestructureContextDto restructureFrom(List<Map<String, Object>> cases) {
        {
            java.time.Instant latest = null;
            for (Map<String, Object> c : cases) {
                if (!"RESTRUCTURED".equals(String.valueOf(c.get("status")))) continue;
                Object ts = c.get("restructuredAt");
                if (ts == null) continue;
                try {
                    java.time.Instant when = java.time.Instant.parse(String.valueOf(ts));
                    if (latest == null || when.isAfter(latest)) latest = when;
                } catch (Exception ignored) {
                    // non-parseable timestamp — treat the case as restructured-now-unknown
                    if (latest == null) latest = java.time.Instant.now();
                }
            }
            return new RestructureContextDto(latest != null, latest);
        }
    }

    /** Generic GET wrapper so portfolio aggregations can pull from any upstream by URL. */
    @SuppressWarnings("unchecked")
    public Map<String, Object> getMap(String svc, String uri, Object... vars) {
        RestClient c = client(svc);
        if (c == null) return Map.of();
        try {
            return c.get().uri(uri, vars).retrieve().body(Map.class);
        } catch (Exception e) {
            log.warn("upstream {} {} unavailable ({})", svc, uri, e.getMessage());
            return Map.of();
        }
    }

    /**
     * Group membership + per-member exposure from counterparty-service, keyed by the group
     * reference. A missing group surfaces as 404 and an outage as 502 (not swallowed) so the
     * global cash-flow consolidation can tell "no such group" from "counterparty unreachable".
     */
    @SuppressWarnings("unchecked")
    public Map<String, Object> groupExposure(String groupReference) {
        try {
            Map<String, Object> m = counterparty.get()
                    .uri("/api/initiation/groups/by-reference/{r}/exposure", groupReference)
                    .retrieve().body(Map.class);
            return m == null ? Map.of() : m;
        } catch (org.springframework.web.client.HttpClientErrorException.NotFound nf) {
            throw ApiException.notFound("No group: " + groupReference);
        } catch (Exception e) {
            throw new ApiException(HttpStatus.BAD_GATEWAY,
                    "counterparty-service group exposure unavailable: " + UpstreamErrors.reason(e));
        }
    }

    /**
     * Origination applications for a counterparty (by its reference). Best-effort / fail-soft:
     * a 404 or an outage returns an empty list so a single unreadable member never fails the
     * whole group consolidation — the caller warns + skips that member.
     */
    @SuppressWarnings("unchecked")
    public List<Map<String, Object>> applicationsForCounterparty(String counterpartyRef) {
        try {
            List<?> raw = origination.get()
                    .uri("/api/applications/by-counterparty/{r}", counterpartyRef)
                    .retrieve().body(List.class);
            return raw == null ? List.of() : (List<Map<String, Object>>) raw;
        } catch (Exception e) {
            log.warn("origination applications-by-counterparty unavailable for {} ({})",
                    counterpartyRef, e.getMessage());
            return List.of();
        }
    }

    @JsonIgnoreProperties(ignoreUnknown = true)
    public record EwsTriggerDto(boolean enabled, Double amber, Double red) {
        public double amberThreshold(double fallback) { return amber != null ? amber : fallback; }
        public double redThreshold(double fallback) { return red != null ? red : fallback; }
        @SuppressWarnings("unchecked")
        static EwsTriggerDto from(Map<String, Object> payload) {
            boolean enabled = !Boolean.FALSE.equals(payload.get("enabled"));
            Map<String, Object> th = payload.get("thresholds") instanceof Map<?, ?> m
                    ? (Map<String, Object>) m : Map.of();
            return new EwsTriggerDto(enabled, numberIn(th.get("amber")), numberIn(th.get("red")));
        }
        private static Double numberIn(Object v) {   // ">60" / "<=30" / bare number -> bound; operator ignored
            if (v == null) return null;
            if (v instanceof Number n) return n.doubleValue();
            String s = String.valueOf(v).trim().replaceAll("^[<>=]+", "").trim();
            try { return s.isEmpty() ? null : Double.valueOf(s); }
            catch (NumberFormatException e) { return null; }
        }
    }

    /**
     * An EWS_TRIGGER record that names an account-conduct metric (roadmap D2): a numeric metric fires on an amber /
     * red threshold read WITH its operator ({@code ">=7"}), a CODE metric on an amber / red code list.
     */
    public record ConductTriggerDto(String key, boolean enabled, String metric, String amberOp, Double amber,
                                    String redOp, Double red, List<String> amberCodes, List<String> redCodes,
                                    String criticality) {
        static final java.util.regex.Pattern T =
                java.util.regex.Pattern.compile("^\\s*(>=|<=|>|<)?\\s*(-?\\d+(?:\\.\\d+)?)\\s*$");

        static String op(Object v) {
            if (v == null) return null;
            java.util.regex.Matcher m = T.matcher(String.valueOf(v));
            return m.matches() ? (m.group(1) == null ? ">=" : m.group(1)) : null;
        }

        static Double bound(Object v) {
            if (v == null) return null;
            if (v instanceof Number n) return n.doubleValue();
            java.util.regex.Matcher m = T.matcher(String.valueOf(v));
            return m.matches() ? Double.valueOf(m.group(2)) : null;
        }

        static List<String> codes(Object v) {
            List<String> out = new java.util.ArrayList<>();
            if (v instanceof List<?> l) for (Object o : l) out.add(String.valueOf(o));
            return out;
        }
    }

    /** EWS_TRIGGER records naming a {@code conductMetric}; empty on failure (no conduct signal is invented). */
    @SuppressWarnings("unchecked")
    public List<ConductTriggerDto> conductTriggers() {
        List<ConductTriggerDto> out = new java.util.ArrayList<>();
        for (Map<String, Object> r : getList("config", "/api/masters/{t}", "EWS_TRIGGER")) {
            Object key = r.get("recordKey");
            if (key == null || !(r.get("payload") instanceof Map<?, ?> raw)) continue;
            Map<String, Object> p = (Map<String, Object>) raw;
            Object metric = p.get("conductMetric");
            if (metric == null || String.valueOf(metric).isBlank()) continue;
            Map<String, Object> th = p.get("thresholds") instanceof Map<?, ?> m ? (Map<String, Object>) m : Map.of();
            Map<String, Object> codes = p.get("codes") instanceof Map<?, ?> m ? (Map<String, Object>) m : Map.of();
            out.add(new ConductTriggerDto(String.valueOf(key), !Boolean.FALSE.equals(p.get("enabled")),
                    String.valueOf(metric), ConductTriggerDto.op(th.get("amber")), ConductTriggerDto.bound(th.get("amber")),
                    ConductTriggerDto.op(th.get("red")), ConductTriggerDto.bound(th.get("red")),
                    ConductTriggerDto.codes(codes.get("amber")), ConductTriggerDto.codes(codes.get("red")),
                    p.get("criticality") == null ? null : String.valueOf(p.get("criticality"))));
        }
        return out;
    }

    /** EWS_TRIGGER master keyed by triggerType; empty on failure so EwsService falls back to built-in thresholds. */
    @SuppressWarnings("unchecked")
    public Map<String, EwsTriggerDto> ewsTriggers() {
        Map<String, EwsTriggerDto> out = new java.util.LinkedHashMap<>();
        for (Map<String, Object> r : getList("config", "/api/masters/{t}", "EWS_TRIGGER")) {
            Object key = r.get("recordKey");
            if (key != null && r.get("payload") instanceof Map<?, ?> p) {
                out.put(String.valueOf(key), EwsTriggerDto.from((Map<String, Object>) p));
            }
        }
        return out;
    }

    /**
     * U3 lane c: the EXTERNAL early-warning triggers, read STRICTLY (unlike {@link #ewsTriggers()}, which answers an empty
     * map on an outage: from that, "no external trigger is enabled" cannot be told from "config could not be read").
     * A record is external only when its payload names {@code externalDomain}; it is parsed with the helix-common
     * {@link com.helix.common.policy.ExternalEwsTrigger} grammar, and one that fails it is HELD with its problems (never
     * evaluated). A record scoped to a jurisdiction applies to that jurisdiction's exposures only and wins there over a
     * global record of the same key; a record of another jurisdiction is not read. A record stating
     * {@code enabled: false} is not read at all.
     */
    @SuppressWarnings("unchecked")
    public ExternalTriggers externalTriggers(String jurisdiction) {
        List<Map<String, Object>> rows;
        try {
            rows = getListOrThrow("config", "/api/masters/{t}", "EWS_TRIGGER");
        } catch (UpstreamUnavailable e) {
            return ExternalTriggers.unreadable(e.reason());
        }
        Map<String, Map<String, Object>> chosen = new java.util.TreeMap<>();
        for (Map<String, Object> r : rows) {
            Object key = r.get("recordKey");
            if (key == null || !(r.get("payload") instanceof Map<?, ?> raw)) continue;
            Map<String, Object> p = (Map<String, Object>) raw;
            if (!com.helix.common.policy.ExternalEwsTrigger.namesDomain(p)) continue;
            Object rj = r.get("jurisdiction");
            String jur = rj == null || String.valueOf(rj).isBlank() ? null : String.valueOf(rj).trim();
            if (jur != null && !jur.equalsIgnoreCase(jurisdiction == null ? "" : jurisdiction.trim())) continue;
            String k = String.valueOf(key);
            if (jur == null && chosen.containsKey(k)) continue;   // a jurisdiction's own record wins over the global one
            chosen.put(k, r);
        }
        List<com.helix.common.policy.ExternalEwsTrigger.Trigger> enabled = new java.util.ArrayList<>();
        List<HeldTrigger> held = new java.util.ArrayList<>();
        for (Map.Entry<String, Map<String, Object>> e : chosen.entrySet()) {
            Map<String, Object> p = (Map<String, Object>) e.getValue().get("payload");
            if (Boolean.FALSE.equals(p.get("enabled"))) continue;   // a disabled trigger is not read
            var parsed = com.helix.common.policy.ExternalEwsTrigger.parse(e.getKey(), p);
            if (parsed.held()) {
                Object d = p.get("externalDomain");
                held.add(new HeldTrigger(e.getKey(), d == null ? null : String.valueOf(d), parsed.problems()));
            } else if (parsed.trigger().enabled()) {
                enabled.add(parsed.trigger());
            }
        }
        return new ExternalTriggers(null, enabled, held);
    }

    /** A record naming {@code externalDomain} that fails the grammar on read: listed NOT_EVALUATED, never evaluated. */
    public record HeldTrigger(String key, String domain, List<String> problems) {
    }

    /**
     * The external triggers of one scan: the ENABLED ones that parse, the held ones, or {@code unreadableReason} when the
     * EWS_TRIGGER master could not be read (then nothing else is known).
     */
    public record ExternalTriggers(String unreadableReason,
                                   List<com.helix.common.policy.ExternalEwsTrigger.Trigger> enabled,
                                   List<HeldTrigger> held) {
        public static ExternalTriggers unreadable(String reason) {
            return new ExternalTriggers(reason == null ? "config-service could not be read" : reason, List.of(), List.of());
        }

        public boolean readable() {
            return unreadableReason == null;
        }
    }

    /**
     * U3 lane c: the CURRENT landed record of an external data domain for a counterparty, from the hub's facts read
     * ({@code GET /api/external-data/facts}), unchanged. A 400 (the domain record is not served: unknown, retired, or
     * skipped on read) or a 404 (no such counterparty) is {@code state: REFUSED} with the upstream's reason — a refusal
     * is not the hub's "nothing has landed", so the scan carries a prior external signal across it; any other failure
     * is {@link UpstreamUnavailable} — an outage is never read as "nothing landed".
     */
    @SuppressWarnings("unchecked")
    public Map<String, Object> externalFacts(String counterpartyRef, String domain) {
        try {
            Map<String, Object> out = counterparty.get().uri(b -> b.path("/api/external-data/facts")
                            .queryParam("counterpartyRef", counterpartyRef).queryParam("domain", domain).build())
                    .retrieve().body(Map.class);
            if (out == null) throw new UpstreamUnavailable("counterparty-service", "it answered nothing", null);
            return out;
        } catch (org.springframework.web.client.HttpClientErrorException e) {
            int st = e.getStatusCode().value();
            if (st == 400 || st == 404) {
                Map<String, Object> refused = new java.util.LinkedHashMap<>();
                refused.put("state", "REFUSED");
                refused.put("reason", UpstreamErrors.reason("counterparty-service", e));
                return refused;
            }
            throw new UpstreamUnavailable("counterparty-service", UpstreamErrors.reason("counterparty-service", e), e);
        } catch (UpstreamUnavailable e) {
            throw e;
        } catch (Exception e) {
            log.warn("counterparty-service facts {} {} unavailable ({})", counterpartyRef, domain, e.getMessage());
            throw new UpstreamUnavailable("counterparty-service", UpstreamErrors.reason("counterparty-service", e), e);
        }
    }

    /**
     * FACILITY_MASTER classification keyed by facility type (TERM_LOAN → FUND_BASED,
     * LETTER_OF_CREDIT → NON_FUND_BASED, …). Empty on failure so callers degrade to
     * "unknown" rather than asserting a wrong fund/non-fund framing.
     *
     * <p>{@code jurisdiction} restricts the map to records for that jurisdiction plus the
     * jurisdiction-agnostic defaults, so a jurisdiction-scoped override cannot leak across
     * regimes (records are keyed by facility TYPE, so a flat map would let one regime's
     * override silently reclassify every other regime's deals). A jurisdiction-specific
     * record wins over the shared default for the same type.</p>
     */
    public Map<String, String> facilityClassifications(String jurisdiction) {
        Map<String, String> out = new java.util.LinkedHashMap<>();
        for (Map<String, Object> r : getList("config", "/api/masters/{t}", "FACILITY_MASTER")) {
            Object key = r.get("recordKey");
            if (key == null || !(r.get("payload") instanceof Map<?, ?> p)) continue;
            Object cls = p.get("classification");
            if (cls == null) continue;
            Object recJur = r.get("jurisdiction");
            String jur = recJur == null ? null : String.valueOf(recJur);
            boolean shared = jur == null || jur.isBlank();
            boolean mine = jurisdiction != null && jurisdiction.equalsIgnoreCase(jur);
            if (!shared && !mine) continue;
            // A jurisdiction-specific record overrides the shared default for the same type.
            if (shared && out.containsKey(String.valueOf(key))) continue;
            out.put(String.valueOf(key), String.valueOf(cls));
        }
        return out;
    }

    /**
     * The facility-level {@code facilityType} for one facility of a deal, or null when the deal
     * has no such facility (or origination is unreachable). Needed because
     * {@code ExposureRecord.facilityType} is the APPLICATION-level headline type: on a
     * multi-facility deal (a working-capital line plus an LC) it does not describe the facility
     * a drawing-power assessment actually names.
     */
    public String facilityTypeFor(String applicationReference, String facilityRef) {
        if (facilityRef == null || facilityRef.isBlank()) return null;
        for (Map<String, Object> f : getList("origination", "/api/applications/{r}/facilities",
                applicationReference)) {
            if (facilityRef.equalsIgnoreCase(String.valueOf(f.get("reference")))) {
                Object t = f.get("facilityType");
                return t == null ? null : String.valueOf(t);
            }
        }
        return null;
    }

    @SuppressWarnings("unchecked")
    public List<Map<String, Object>> getList(String svc, String uri, Object... vars) {
        RestClient c = client(svc);
        if (c == null) return List.of();
        try {
            List<?> raw = c.get().uri(uri, vars).retrieve().body(List.class);
            return raw == null ? List.of() : (List<Map<String, Object>>) raw;
        } catch (Exception e) {
            log.warn("upstream {} {} unavailable ({})", svc, uri, e.getMessage());
            return List.of();
        }
    }
}
