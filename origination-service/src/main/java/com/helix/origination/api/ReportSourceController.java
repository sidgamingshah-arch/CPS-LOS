package com.helix.origination.api;

import com.helix.common.rbac.ActorDirectory;
import com.helix.common.report.ReportSourceGate;
import com.helix.origination.entity.Collateral;
import com.helix.origination.entity.LoanApplication;
import com.helix.origination.repo.CollateralRepository;
import com.helix.origination.repo.LoanApplicationRepository;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.data.domain.Sort;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

import java.util.ArrayList;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * Theme M: the book-wide, READ-ONLY collateral rows (valuation, perfection and insurance dates as held) the report
 * builder's COLLATERAL_VALIDITY dataset is built from. A verbatim projection with the deal reference resolved from
 * the application id; nothing is derived or written. Gated by {@link ReportSourceGate} (REPORT_DATASET_BANKWIDE).
 */
@RestController
@RequestMapping("/api/report-sources")
public class ReportSourceController {

    private final CollateralRepository collaterals;
    private final LoanApplicationRepository applications;
    private final ActorDirectory directory;

    public ReportSourceController(CollateralRepository collaterals, LoanApplicationRepository applications,
                                  @Autowired(required = false) ActorDirectory directory) {
        this.collaterals = collaterals;
        this.applications = applications;
        this.directory = directory;
    }

    @GetMapping("/collaterals")
    @Transactional(readOnly = true)
    public List<Map<String, Object>> collaterals(@RequestHeader(value = "X-Actor", required = false) String actor) {
        ReportSourceGate.require(directory, actor);
        Map<Long, String> refs = new HashMap<>();
        for (LoanApplication a : applications.findAll()) refs.put(a.getId(), a.getReference());
        List<Map<String, Object>> out = new ArrayList<>();
        for (Collateral c : collaterals.findAll(Sort.by("id"))) {
            Map<String, Object> m = new LinkedHashMap<>();
            m.put("id", c.getId());
            m.put("applicationReference", c.getApplicationId() == null ? null : refs.get(c.getApplicationId()));
            m.put("counterpartyRef", c.getCounterpartyRef());
            m.put("counterpartyName", c.getCounterpartyName());
            m.put("collateralType", c.getCollateralType());
            m.put("currency", c.getCurrency());
            m.put("marketValue", c.getMarketValue());
            m.put("valuationDate", c.getValuationDate() == null ? null : c.getValuationDate().toString());
            m.put("perfectionStatus", c.getPerfectionStatus());
            m.put("insurancePolicyRef", c.getInsurancePolicyRef());
            m.put("insurerName", c.getInsurerName());
            m.put("insuranceExpiry", c.getInsuranceExpiry() == null ? null : c.getInsuranceExpiry().toString());
            out.add(m);
        }
        return out;
    }
}
