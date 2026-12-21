package com.helix.copilot.client;

import com.helix.common.http.HelixRestClients;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;
import org.springframework.web.client.RestClient;

import java.util.List;
import java.util.Map;

/**
 * Read-only retrieval the copilot grounds its answers in. Every answer cites the
 * service + endpoint that supplied a fact; nothing is fabricated. All reads are
 * GETs — the copilot cannot mutate state (PRD §6.6).
 */
@Component
public class CopilotUpstreamClient {

    private static final Logger log = LoggerFactory.getLogger(CopilotUpstreamClient.class);

    private final RestClient counterparty;
    private final RestClient origination;
    private final RestClient risk;
    private final RestClient decision;
    private final RestClient portfolio;
    private final RestClient limit;
    private final RestClient workflow;
    private final RestClient config;

    public CopilotUpstreamClient(
            @Value("${helix.counterparty-service.base-url}") String counterpartyUrl,
            @Value("${helix.origination-service.base-url}") String originationUrl,
            @Value("${helix.risk-service.base-url}") String riskUrl,
            @Value("${helix.decision-service.base-url}") String decisionUrl,
            @Value("${helix.portfolio-service.base-url}") String portfolioUrl,
            @Value("${helix.limit-service.base-url}") String limitUrl,
            @Value("${helix.workflow-service.base-url}") String workflowUrl,
            @Value("${helix.config-service.base-url}") String configUrl) {
        this.counterparty = HelixRestClients.build("copilot.counterparty", counterpartyUrl);
        this.origination = HelixRestClients.build("copilot.origination", originationUrl);
        this.risk = HelixRestClients.build("copilot.risk", riskUrl);
        this.decision = HelixRestClients.build("copilot.decision", decisionUrl);
        this.portfolio = HelixRestClients.build("copilot.portfolio", portfolioUrl);
        this.limit = HelixRestClients.build("copilot.limit", limitUrl);
        this.workflow = HelixRestClients.build("copilot.workflow", workflowUrl);
        this.config = HelixRestClients.build("copilot.config", configUrl);
    }

    @SuppressWarnings("unchecked")
    private Map<String, Object> obj(RestClient c, String uri, Object... vars) {
        try {
            return c.get().uri(uri, vars).retrieve().body(Map.class);
        } catch (Exception e) {
            log.debug("copilot read failed {}: {}", uri, e.getMessage());
            return null;
        }
    }

    @SuppressWarnings("unchecked")
    private List<Map<String, Object>> arr(RestClient c, String uri, Object... vars) {
        try {
            List<?> raw = c.get().uri(uri, vars).retrieve().body(List.class);
            return raw == null ? List.of() : (List<Map<String, Object>>) raw;
        } catch (Exception e) {
            log.debug("copilot read failed {}: {}", uri, e.getMessage());
            return List.of();
        }
    }

    /**
     * Failure-distinguishing list read: returns {@code null} when the upstream fetch FAILS (so the
     * caller can answer grounded=false rather than falsely claim "none across the book"), and a
     * possibly-empty list on success (an empty result is a genuine, grounded fact). Book-wide
     * list handlers use this; {@link #arr} stays for callers that treat a down service as empty.
     */
    @SuppressWarnings("unchecked")
    private List<Map<String, Object>> arrOrNull(RestClient c, String uri, Object... vars) {
        try {
            List<?> raw = c.get().uri(uri, vars).retrieve().body(List.class);
            return raw == null ? List.of() : (List<Map<String, Object>>) raw;
        } catch (Exception e) {
            log.debug("copilot read failed {}: {}", uri, e.getMessage());
            return null;
        }
    }

    public Map<String, Object> creditInputs(String ref) { return obj(origination, "/api/applications/{r}/credit-inputs", ref); }
    public Map<String, Object> analysis(String ref) { return obj(origination, "/api/applications/{r}/analysis", ref); }
    public Map<String, Object> riskSummary(String ref) { return obj(risk, "/api/risk/{r}", ref); }
    public Map<String, Object> capitalExplain(String ref) { return obj(risk, "/api/risk/{r}/capital/explain", ref); }
    public Map<String, Object> decisionLatest(String ref) { return obj(decision, "/api/decisions/{r}", ref); }
    public List<Map<String, Object>> covenants(String ref) { return arr(decision, "/api/decisions/{r}/covenants", ref); }
    public Map<String, Object> ecl(String ref) { return obj(portfolio, "/api/portfolio/exposures/{r}/ecl/latest", ref); }
    public Map<String, Object> portfolioSummary() { return obj(portfolio, "/api/portfolio/summary"); }
    public Map<String, Object> concentration(String j) { return obj(portfolio, "/api/portfolio/concentration?jurisdiction={j}", j); }
    public List<Map<String, Object>> signals(String ref) { return arr(portfolio, "/api/portfolio/exposures/{r}/ews", ref); }
    public Map<String, Object> counterparty(long id) { return obj(counterparty, "/api/counterparties/{id}", id); }
    public List<Map<String, Object>> screening(long id) { return arr(counterparty, "/api/counterparties/{id}/screening", id); }
    public List<Map<String, Object>> ubo(long id) { return arr(counterparty, "/api/counterparties/{id}/ubo", id); }

    // ---- book-wide aggregates (portfolio-service) ----
    public Map<String, Object> concentrationMulti(String jurisdiction, boolean global) {
        return obj(portfolio, "/api/portfolio/concentration/multi?jurisdiction={j}&global={g}", jurisdiction, global);
    }
    public List<Map<String, Object>> ewsWatchlist() { return arrOrNull(portfolio, "/api/portfolio/ews/watchlist"); }
    public Map<String, Object> rarocVarianceBook() { return obj(portfolio, "/api/portfolio/raroc/variance"); }
    public Map<String, Object> misComposition() { return obj(portfolio, "/api/mis/composition"); }
    public Map<String, Object> misRarocVariance() { return obj(portfolio, "/api/mis/raroc-variance"); }
    public Map<String, Object> misPipelineAgeing() { return obj(portfolio, "/api/mis/pipeline-ageing"); }
    public Map<String, Object> misEclByStage() { return obj(portfolio, "/api/mis/ecl-by-stage"); }
    public Map<String, Object> misWatchlist() { return obj(portfolio, "/api/mis/watchlist"); }
    public Map<String, Object> misPortfolio360(String rm) {
        return rm == null || rm.isBlank() ? obj(portfolio, "/api/mis/portfolio360")
                : obj(portfolio, "/api/mis/portfolio360?rm={rm}", rm);
    }
    public List<Map<String, Object>> capInbox() { return arrOrNull(portfolio, "/api/cap/inbox"); }
    public Map<String, Object> peersBooked(String ref) { return obj(portfolio, "/api/peers/{r}", ref); }
    public List<Map<String, Object>> exportBatches() { return arrOrNull(portfolio, "/api/exports/batches"); }
    public List<Map<String, Object>> reportsDatasets() { return arr(portfolio, "/api/reports/datasets"); }

    // ---- book-wide aggregates (risk-service) ----
    public List<Map<String, Object>> pricingExceptionsPending() { return arrOrNull(risk, "/api/risk/pricing/exception/pending"); }
    public Map<String, Object> overrideStats(String segment) { return obj(risk, "/api/risk/override-stats?segment={s}", segment); }
    public List<Map<String, Object>> belowHurdle() { return arrOrNull(risk, "/api/risk/pricing/below-hurdle"); }

    // ---- book-wide aggregates (decision-service) ----
    public List<Map<String, Object>> covenantsUpcoming(int days) { return arr(decision, "/api/covenants/tracking/upcoming?days={d}", days); }
    public List<Map<String, Object>> covenantBreaches() { return arrOrNull(decision, "/api/covenants/tracking/breaches"); }
    public List<Map<String, Object>> merInbox() { return arrOrNull(decision, "/api/mer/inbox"); }
    public Map<String, Object> merSummary() { return obj(decision, "/api/mer/summary"); }
    public List<Map<String, Object>> cadCases() { return arrOrNull(decision, "/api/cad/cases"); }
    public List<Map<String, Object>> decisionsPending() { return arrOrNull(decision, "/api/decisions/pending"); }

    // ---- book-wide aggregates (limit-service) ----
    public List<Map<String, Object>> countries() { return arrOrNull(limit, "/api/limits/countries"); }
    public List<Map<String, Object>> fiPending() { return arrOrNull(limit, "/api/limits/fi/transactions/pending"); }
    public List<Map<String, Object>> limitOverrides() { return arrOrNull(limit, "/api/limits/overrides"); }
    /** A deal's limit nodes (each with its own {@code currency}); null when limit-service cannot be read. */
    public List<Map<String, Object>> limitNodes(String ref) {
        return arrOrNull(limit, "/api/limits/by-application?applicationRef={r}", ref);
    }
    /** An obligor's limit tree view — names the ledger's {@code baseCurrency} beside the balances it holds in it. */
    public Map<String, Object> limitView(String cif) { return obj(limit, "/api/limits/view?cif={c}", cif); }

    // ---- case-management MIS (workflow-service) ----
    public Map<String, Object> tasksMis() { return obj(workflow, "/api/tasks/mis"); }
    public List<Map<String, Object>> taskQueue(String key) { return arr(workflow, "/api/tasks/queue/{k}", key); }

    // ---- master data (config-service) ----
    public List<Map<String, Object>> masters(String type) { return arr(config, "/api/masters/{t}", type); }
}
