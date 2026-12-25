package com.helix.portfolio.reports;

import com.helix.common.http.HelixRestClients;
import com.helix.common.report.ReportSourceGate;
import com.helix.common.web.ApiException;
import com.helix.common.web.UpstreamErrors;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Component;
import org.springframework.web.client.RestClient;

import java.util.List;
import java.util.Map;

/**
 * Theme M: the STRICT reads the report-builder datasets are built from — each owner's existing API (the application
 * and counterparty lists, the audit trail) or its read-only {@code /api/report-sources/**} rows, called as the declared
 * reader {@value ReportSourceGate#READER}. A failed read is a 502 naming the source and the reason in words; it is
 * never an empty table indistinguishable from "no rows".
 */
@Component
public class ReportSourceClient {

    private static final Logger log = LoggerFactory.getLogger(ReportSourceClient.class);

    private final RestClient origination;
    private final RestClient counterparty;
    private final RestClient decision;
    private final RestClient workflow;
    private final RestClient risk;

    public ReportSourceClient(@Value("${helix.origination-service.base-url}") String originationUrl,
                              @Value("${helix.counterparty-service.base-url}") String counterpartyUrl,
                              @Value("${helix.decision-service.base-url}") String decisionUrl,
                              @Value("${helix.workflow-service.base-url:http://localhost:8089}") String workflowUrl,
                              @Value("${helix.risk-service.base-url}") String riskUrl) {
        this.origination = HelixRestClients.build("portfolio.reports.origination", originationUrl);
        this.counterparty = HelixRestClients.build("portfolio.reports.counterparty", counterpartyUrl);
        this.decision = HelixRestClients.build("portfolio.reports.decision", decisionUrl);
        this.workflow = HelixRestClients.build("portfolio.reports.workflow", workflowUrl);
        this.risk = HelixRestClients.build("portfolio.reports.risk", riskUrl);
    }

    private RestClient client(String svc) {
        return switch (svc) {
            case "origination" -> origination;
            case "counterparty" -> counterparty;
            case "decision" -> decision;
            case "workflow" -> workflow;
            case "risk" -> risk;
            default -> throw new IllegalArgumentException("unknown report source service: " + svc);
        };
    }

    /** U2a: the org masters' reader (helix-common {@code OrgUnits}); present wherever config-service's URL is set. */
    @org.springframework.beans.factory.annotation.Autowired(required = false)
    private org.springframework.beans.factory.ObjectProvider<com.helix.common.org.OrgUnits> orgUnits;

    /**
     * U2a: one strict read of the org masters for {@code dataset} (ORG_STRUCTURE/DEFAULT and the ACTIVE ORG_UNIT records),
     * or a 502 naming the dataset, config-service and why — never an empty tree.
     */
    public com.helix.common.org.OrgUnits.Snapshot orgSnapshot(String dataset) {
        com.helix.common.org.OrgUnits reader = orgUnits == null ? null : orgUnits.getIfAvailable();
        if (reader == null) {
            throw new ApiException(HttpStatus.BAD_GATEWAY, dataset + " is unavailable: no org-master reader is "
                    + "configured (config-service's URL is not set). Refusing to report zero rows.");
        }
        try {
            return reader.snapshotStrict();
        } catch (Exception e) {
            String reason = com.helix.common.org.OrgUnits.reasonOf(e);
            log.warn("report source config for {} unavailable ({})", dataset, reason);
            throw new ApiException(HttpStatus.BAD_GATEWAY, dataset + " is unavailable: " + reason
                    + ". Refusing to report zero rows.");
        }
    }

    /** A list read, strict: the rows, or a 502 naming {@code dataset}, the service and why. */
    @SuppressWarnings("unchecked")
    public List<Map<String, Object>> list(String dataset, String svc, String uri, Object... vars) {
        try {
            List<?> raw = client(svc).get().uri(uri, vars).header("X-Actor", ReportSourceGate.READER)
                    .retrieve().body(List.class);
            return raw == null ? List.of() : (List<Map<String, Object>>) raw;
        } catch (Exception e) {
            throw unavailable(dataset, svc, e);
        }
    }

    /** An object read, strict. */
    @SuppressWarnings("unchecked")
    public Map<String, Object> object(String dataset, String svc, String uri, Object... vars) {
        try {
            Map<String, Object> raw = client(svc).get().uri(uri, vars).header("X-Actor", ReportSourceGate.READER)
                    .retrieve().body(Map.class);
            if (raw == null) throw new IllegalStateException("empty body");
            return raw;
        } catch (Exception e) {
            throw unavailable(dataset, svc, e);
        }
    }

    private static ApiException unavailable(String dataset, String svc, Exception e) {
        String reason = UpstreamErrors.reason(svc + "-service", e);
        log.warn("report source {} for {} unavailable ({})", svc, dataset, reason);
        return new ApiException(HttpStatus.BAD_GATEWAY, dataset + " is unavailable: " + svc
                + "-service could not be read (" + reason + "). Refusing to report zero rows.");
    }
}
