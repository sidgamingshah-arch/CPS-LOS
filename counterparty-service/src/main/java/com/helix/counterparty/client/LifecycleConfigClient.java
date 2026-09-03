package com.helix.counterparty.client;

import com.fasterxml.jackson.annotation.JsonIgnoreProperties;
import com.helix.counterparty.client.ConfigMasterClient.MasterRecordDto;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.client.SimpleClientHttpRequestFactory;
import org.springframework.stereotype.Component;
import org.springframework.web.client.RestClient;

import java.time.Duration;
import java.util.ArrayList;
import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * Reads the two counterparty-lifecycle governance masters from config-service (R10-F). Every
 * regime-specific value the lifecycle engine branches on lives HERE as data, never as a code
 * branch: which application statuses refuse a reclassification, which raise which flag, which
 * closure reasons forbid relending, and which roles may approve.
 *
 * <p>Each read degrades to a built-in fallback that is byte-identical to the shipped seed
 * ({@code CounterpartyLifecycleSeeder}), so behaviour is deterministic whether or not
 * config-service is reachable.</p>
 */
@Component
public class LifecycleConfigClient {

    public static final String SEGMENT_RECLASS_POLICY = "SEGMENT_RECLASS_POLICY";
    public static final String RELEND_POLICY = "RELEND_POLICY";

    private static final Logger log = LoggerFactory.getLogger(LifecycleConfigClient.class);

    private final ConfigMasterClient masters;
    private final RestClient client;

    public LifecycleConfigClient(ConfigMasterClient masters,
                                 @Value("${helix.config-service.base-url}") String baseUrl) {
        this.masters = masters;
        // A plain RestClient.builder() bypasses Boot's configured builder, leaving the JDK client
        // with NO read timeout: a black-holed config-service would hang the reclassification
        // PROPOSE on the CODE_VALUE/SEGMENT lookup instead of degrading to the documented
        // Enums.Segment fallback. Same numbers as risk-service's PortfolioReadClient.
        SimpleClientHttpRequestFactory factory = new SimpleClientHttpRequestFactory();
        factory.setConnectTimeout(Duration.ofSeconds(2));
        factory.setReadTimeout(Duration.ofSeconds(5));
        this.client = RestClient.builder().baseUrl(baseUrl).requestFactory(factory).build();
    }

    /**
     * Resolve a jurisdiction-scoped policy master: {@code "<JUR>"} then {@code "DEFAULT"}. Same
     * precedence idea as {@code ConfigMasterClient.borrowerProfilePolicy}, minus the segment leg
     * (a policy that governs CHANGING the segment must not itself be selected by the segment).
     */
    private Map<String, Object> resolve(String type, String jurisdiction, Map<String, Object> fallback) {
        List<MasterRecordDto> all = masters.listActive(type);
        if (!all.isEmpty()) {
            String jur = jurisdiction == null ? "" : jurisdiction;
            for (String key : List.of(jur, "DEFAULT")) {
                if (key.isBlank()) continue;
                for (MasterRecordDto r : all) {
                    if (key.equalsIgnoreCase(r.recordKey()) && r.payload() != null && !r.payload().isEmpty()) {
                        return r.payload();
                    }
                }
            }
        }
        return fallback;
    }

    public Map<String, Object> segmentReclassPolicy(String jurisdiction) {
        return resolve(SEGMENT_RECLASS_POLICY, jurisdiction, SEGMENT_RECLASS_FALLBACK);
    }

    public Map<String, Object> relendPolicy(String jurisdiction) {
        return resolve(RELEND_POLICY, jurisdiction, RELEND_FALLBACK);
    }

    /** One value of a CODE_VALUE domain as served by config-service's flat resolver. */
    @JsonIgnoreProperties(ignoreUnknown = true)
    public record CodeValueDto(String code, String label, Integer sortOrder) {
    }

    /** The active CODE_VALUE domain — {@code GET /api/code-values/{domain}}. */
    @JsonIgnoreProperties(ignoreUnknown = true)
    public record CodeValueSetDto(String domain, String label, List<CodeValueDto> values) {
    }

    /**
     * The valid segment codes — the {@code CODE_VALUE} master, domain {@code SEGMENT} (the same
     * list the UI dropdown renders). Empty when config-service is unreachable, in which case the
     * caller must NOT validate against an invented list (see
     * {@code CounterpartyLifecycleService#validateTargetSegment}).
     *
     * <p>Read through config-service's own {@code /api/code-values/{domain}} resolver — the route
     * {@code RiskMasterClient.codeValueScores} already uses — rather than by scanning every active
     * CODE_VALUE record for the first whose key is {@code SEGMENT}. The scan fetched the whole
     * master (all ~30 domains) to use one of them, and picked ARBITRARILY when a jurisdiction-scoped
     * SEGMENT record coexisted with the default; the resolver applies config-service's documented
     * precedence (null-jurisdiction default first) and returns one domain.</p>
     */
    public List<String> segmentCodes() {
        try {
            CodeValueSetDto set = client.get().uri("/api/code-values/{d}", "SEGMENT")
                    .retrieve().body(CodeValueSetDto.class);
            if (set == null || set.values() == null) {
                return List.of();
            }
            List<String> codes = new ArrayList<>();
            for (CodeValueDto cv : set.values()) {
                if (cv.code() != null && !cv.code().isBlank()) {
                    codes.add(cv.code());
                }
            }
            return codes;
        } catch (Exception e) {
            // Empty, NOT a guessed list: the caller falls back to the canonical Enums.Segment and
            // says so in its 400, so a config outage never narrows or widens the accepted codes
            // silently.
            log.warn("config-service CODE_VALUE/SEGMENT unavailable ({}) — the segment validator "
                    + "falls back to the canonical Enums.Segment set", e.getMessage());
            return List.of();
        }
    }

    // ---------------------------------------------------------------- built-in fallbacks

    /**
     * Built-in SEGMENT_RECLASS_POLICY — byte-identical to the shipped seed.
     *
     * <p>The documented rule, as data:</p>
     * <ul>
     *   <li>{@code blockingApplicationStatuses} — a deal sitting at the human approval gate.
     *       Reclassification is REFUSED (409): the approver is at that moment weighing a rating and
     *       a spread derived from the current segment, and pulling the segment out from under them
     *       would invalidate the paper in front of them with no signal. Decide (or withdraw) the
     *       deal first.</li>
     *   <li>{@code reviewApplicationStatuses} — a deal already DECIDED. The approved rating of
     *       record stands untouched; a REVIEW flag is raised for the next credit review instead of
     *       refusing the reclassification, because the decision is history and the new segment
     *       applies going forward.</li>
     *   <li>{@code rerateApplicationStatuses} — a pre-decision, in-flight deal. RE_RATE +
     *       RE_SPREAD flags are raised; a human re-runs the scorecard and the spread.</li>
     *   <li>{@code ignoredApplicationStatuses} — terminal deals; nothing to re-rate.</li>
     * </ul>
     * A status in none of the four lists is treated as {@code rerate} (conservative: flag it).
     */
    static final Map<String, Object> SEGMENT_RECLASS_FALLBACK = ordered(
            "label", "Segment reclassification governance (built-in default)",
            "reclassifiableLifecycleStatuses", List.of("ACTIVE"),
            "reclassifiableRecordTypes", List.of("OBLIGOR"),
            "blockingApplicationStatuses", List.of("PENDING_APPROVAL"),
            "reviewApplicationStatuses", List.of("APPROVED", "CONDITIONALLY_APPROVED", "DISBURSED"),
            "rerateApplicationStatuses",
            List.of("DRAFT", "INTAKE", "SPREADING", "RATING", "CAPITAL", "PRICING"),
            "ignoredApplicationStatuses", List.of("DECLINED", "WITHDRAWN"),
            "rerateFlagTypes", List.of("RE_RATE", "RE_SPREAD"),
            "reviewFlagTypes", List.of("REVIEW"),
            "approverRoles",
            List.of("CREDIT_OFFICER", "CREDIT_HEAD", "RISK_OFFICER", "CRO", "CREDIT_COMMITTEE"),
            // Who may CLEAR a raised flag — wider than approverRoles because the analyst who
            // actually re-runs the scorecard and the spread is the natural clearer, and narrower
            // than "anyone" because clearing is the only way the staleness signal disappears.
            "flagClearRoles",
            List.of("ANALYST", "CREDIT_ANALYST", "CREDIT_OPS", "CREDIT_OFFICER", "CREDIT_HEAD",
                    "RISK_OFFICER", "CRO", "CREDIT_COMMITTEE"),
            "requireDealBookVisibility", true);

    /**
     * Built-in RELEND_POLICY — byte-identical to the shipped seed.
     *
     * <p>{@code closureCategoryKeywords} classifies the free-text close reason recorded on the
     * {@code COUNTERPARTY_CLOSED} audit event into a category; a category listed in
     * {@code forbiddenClosureCategories} refuses the reopen. Both lists are DATA, so "a fraud
     * closure may never be relent to" is a config statement, not an {@code if} in Java.</p>
     */
    static final Map<String, Object> RELEND_FALLBACK = ordered(
            "label", "Relending to a closed obligor (built-in default)",
            "reopenableLifecycleStatuses", List.of("CLOSED"),
            "forbiddenClosureCategories",
            List.of("FRAUD", "NEGATIVE_LIST", "SANCTIONS", "WILFUL_DEFAULT", "REGULATORY_DIRECTIVE"),
            "closureCategoryKeywords", ordered(
                    "FRAUD", List.of("fraud", "fraudulent", "forgery", "misrepresentation", "falsified"),
                    "NEGATIVE_LIST", List.of("negative list", "negative-list", "blacklist", "debarred"),
                    // Substring stems chosen to be safe: "sanctions"/"sanctioned" do NOT fire on
                    // "no sanction issues found", and the bare "sdn" is deliberately absent (it
                    // collides with the Malaysian company suffix "Sdn Bhd").
                    "SANCTIONS", List.of("sanctions", "sanctioned", "ofac", "sdn list",
                            "specially designated national", "embargo"),
                    "WILFUL_DEFAULT", List.of("wilful default", "willful default", "wilful defaulter",
                            "willful defaulter"),
                    "REGULATORY_DIRECTIVE", List.of("regulatory directive", "regulator direction",
                            "supervisory direction", "cease and desist"),
                    "COMMERCIAL_EXIT", List.of("relationship exit", "commercial exit", "voluntary exit",
                            "dormant", "low profitability", "de-marketed"),
                    "REPAID_IN_FULL", List.of("repaid in full", "closed on maturity", "facility matured",
                            "fully repaid")),
            "uncategorisedClosureReopenable", false,
            "requireKycVerified", true,
            "requireReKycCurrent", true,
            "requireProfileComplete", true,
            "requireCloserDistinctFromReopener", true,
            "approverRoles",
            List.of("CREDIT_OFFICER", "CREDIT_HEAD", "RISK_OFFICER", "CRO", "CREDIT_COMMITTEE", "RM_HEAD"),
            "overrideAuthorityRoles", List.of("CRO", "CREDIT_COMMITTEE"));

    /** Insertion-ordered, immutable map literal (Map.of has no order and caps at 10 pairs). */
    private static Map<String, Object> ordered(Object... kv) {
        Map<String, Object> m = new LinkedHashMap<>();
        for (int i = 0; i + 1 < kv.length; i += 2) {
            m.put(String.valueOf(kv[i]), kv[i + 1]);
        }
        return Collections.unmodifiableMap(m);
    }
}
