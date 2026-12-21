package com.helix.limit.service;

import com.helix.common.audit.AuditService;
import com.helix.common.money.Money;
import com.helix.common.web.ApiException;
import com.helix.limit.dto.Dtos.UtilisationAction;
import com.helix.limit.dto.Dtos.UtilisationRequest;
import com.helix.limit.dto.Dtos.UtilisationResponse;
import com.helix.limit.entity.CountryLimit;
import com.helix.limit.entity.DepartmentLimit;
import com.helix.limit.entity.FiTransaction;
import com.helix.limit.entity.LimitNode;
import com.helix.limit.repo.CountryLimitRepository;
import com.helix.limit.repo.DepartmentLimitRepository;
import com.helix.limit.repo.FiTransactionRepository;
import com.helix.limit.repo.LimitNodeRepository;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.time.Instant;
import java.util.List;
import java.util.Map;
import java.util.UUID;

/**
 * Country & department limits + FI transaction workflow (PRD Country/Department
 * limit framework and FI transaction processing).
 */
@Service
public class CountryAndFiService {

    /** G1 / ENG-04: the partitioned ledger locks on PostgreSQL (no-op on SQLite) — key map in {@link LimitLedgerLocks}. */
    private LimitLedgerLocks locks;

    @org.springframework.beans.factory.annotation.Autowired
    void setLocks(LimitLedgerLocks locks) {
        this.locks = locks;
    }

    /**
     * The spelling a country's rows are STORED under (ENG-04 review): the normalised key, unless only a row written
     * before the normaliser exists under the request's own spelling ({@code "in"}, {@code " IN"}, {@code "IN-RBI"}) —
     * then that row is the cap, so an upgrade neither hides it nor writes a second row beside it. The lock key is
     * always the normalised one. No stored row is rewritten.
     */
    private String storedCountry(String raw, String normalised) {
        if (countries.findByCountry(normalised).isPresent() || raw == null) return normalised;
        for (String legacy : new String[]{raw, raw.trim()}) {
            if (!legacy.equals(normalised) && countries.findByCountry(legacy).isPresent()) return legacy;
        }
        return normalised;
    }

    /** The department row under {@code storedCountry}: the normalised code first, then the legacy spellings. */
    private java.util.Optional<DepartmentLimit> findDepartment(String storedCountry, String rawCountry,
                                                                String rawDepartment, String department) {
        java.util.Optional<DepartmentLimit> d = departments.findByCountryAndDepartment(storedCountry, department);
        if (d.isPresent() || rawDepartment == null) return d;
        for (String c : new String[]{storedCountry, rawCountry, rawCountry == null ? null : rawCountry.trim()}) {
            if (c == null) continue;
            for (String dep : new String[]{rawDepartment, rawDepartment.trim()}) {
                d = departments.findByCountryAndDepartment(c, dep);
                if (d.isPresent()) return d;
            }
        }
        return java.util.Optional.empty();
    }

    /** The country key of a request, through the ONE normaliser ({@link CountryKeys}); blank is a 400. */
    private static String requireCountry(String raw) {
        String c = CountryKeys.normalise(raw);
        if (c == null) throw ApiException.badRequest("A country code is required");
        return c;
    }

    private final CountryLimitRepository countries;
    private final DepartmentLimitRepository departments;
    private final FiTransactionRepository fiTx;
    private final LimitNodeRepository nodes;
    private final FxService fx;
    private final UtilisationService utilisations;
    private final AuditService audit;

    public CountryAndFiService(CountryLimitRepository countries, DepartmentLimitRepository departments,
                               FiTransactionRepository fiTx, LimitNodeRepository nodes,
                               FxService fx, UtilisationService utilisations, AuditService audit) {
        this.countries = countries;
        this.departments = departments;
        this.fiTx = fiTx;
        this.nodes = nodes;
        this.fx = fx;
        this.utilisations = utilisations;
        this.audit = audit;
    }

    // -------------------------------------------------------- country / department

    @Transactional
    public CountryLimit upsertCountry(String rawCountry, double limit, String currency, String externalRating, String actor) {
        String country = requireCountry(rawCountry);
        locks.lock(LimitLedgerLocks.country(country));   // ENG-04: the country cap (one row per country)
        String stored = storedCountry(rawCountry, country);
        CountryLimit c = countries.findByCountry(stored).orElseGet(CountryLimit::new);
        c.setCountry(stored);
        c.setOverallLimit(limit);
        c.setCurrency(currency);
        c.setExternalRating(externalRating);
        CountryLimit saved = countries.save(c);
        audit.human(actor, "COUNTRY_LIMIT_UPSERTED", "CountryLimit", country,
                "Country limit %.0f %s, rating %s".formatted(limit, currency, externalRating),
                Map.of("limit", limit, "currency", currency));
        return saved;
    }

    @Transactional
    public DepartmentLimit upsertDepartment(String rawCountry, String rawDepartment, double limit, String currency,
                                            double cashCollateral, String actor) {
        String country = requireCountry(rawCountry);
        String department = CountryKeys.department(rawDepartment);
        if (department == null) throw ApiException.badRequest("A department code is required");
        // ENG-04: the country cap covers its departments (the department sum is checked against it)
        locks.lock(LimitLedgerLocks.country(country));
        String stored = storedCountry(rawCountry, country);
        countries.findByCountry(stored).orElseThrow(() -> ApiException.notFound("No country limit: " + country));
        double sumDept = departments.findByCountryOrderByDepartmentAsc(stored).stream()
                .filter(d -> !department.equals(CountryKeys.department(d.getDepartment())))
                .mapToDouble(DepartmentLimit::getLimit).sum();
        double countryCap = countries.findByCountry(stored).get().getOverallLimit();
        if (sumDept + limit > countryCap + 1e-6) {
            throw ApiException.badRequest("Department total %.0f + new %.0f exceeds country cap %.0f"
                    .formatted(sumDept, limit, countryCap));
        }
        DepartmentLimit d = findDepartment(stored, rawCountry, rawDepartment, department).orElse(null);
        if (d == null) {
            d = new DepartmentLimit();
            d.setCountry(stored);
            d.setDepartment(department);
        }
        d.setLimit(limit);
        d.setCurrency(currency);
        d.setCashCollateral(cashCollateral);
        DepartmentLimit saved = departments.save(d);
        audit.human(actor, "DEPARTMENT_LIMIT_UPSERTED", "DepartmentLimit", country + ":" + department,
                "Department limit %.0f %s".formatted(limit, currency),
                Map.of("limit", limit, "currency", currency));
        return saved;
    }

    @Transactional(readOnly = true)
    public Map<String, Object> countryView(String rawCountry) {
        String country = requireCountry(rawCountry);
        String stored = storedCountry(rawCountry, country);
        CountryLimit c = countries.findByCountry(stored)
                .orElseThrow(() -> ApiException.notFound("No country limit: " + country));
        List<DepartmentLimit> ds = departments.findByCountryOrderByDepartmentAsc(stored);
        double dSum = ds.stream().mapToDouble(DepartmentLimit::getLimit).sum();
        double dOsuc = ds.stream().mapToDouble(DepartmentLimit::getGrossOsuc).sum();
        return Map.of(
                "country", country, "overallLimit", c.getOverallLimit(),
                "currency", c.getCurrency(), "externalRating", c.getExternalRating(),
                "outstanding", c.getOutstanding(), "status", c.getStatus(),
                "departmentsAllocated", dSum,
                "departmentsGrossOsuc", dOsuc,
                "available", Math.max(0, c.getOverallLimit() - c.getOutstanding()),
                "departments", ds);
    }

    @Transactional(readOnly = true)
    public List<CountryLimit> listCountries() {
        return countries.findAll();
    }

    // --------------------------------------------------- FI transaction workflow

    @Transactional
    public FiTransaction submitFi(String cif, String rawCountry, String rawDepartment, String lineId, String facilityType,
                                  double amount, String currency, String productProcessor, String bookingUnit,
                                  String transactionRef, double cashMargin, String actor) {
        String country = requireCountry(rawCountry);
        String department = CountryKeys.department(rawDepartment);
        if (department == null) throw ApiException.badRequest("A department code is required");
        // ENG-04: the breach flag reads the department's gross OSUC under the country cap
        locks.lock(LimitLedgerLocks.country(country));
        // The line must belong to the CIF; capture line for base-currency norms.
        LimitNode n = nodes.findByReference(lineId)
                .orElseThrow(() -> ApiException.notFound("Unknown line: " + lineId));
        if (!cif.equalsIgnoreCase(n.getCif())) {
            throw ApiException.badRequest("Line does not belong to CIF " + cif);
        }
        DepartmentLimit dept = findDepartment(storedCountry(rawCountry, country), rawCountry, rawDepartment, department)
                .orElse(null);
        double amtBase = fx.toBase(amount, currency);
        boolean breaches = dept != null && (dept.getGrossOsuc() + amtBase > dept.getLimit() + 1e-6);

        FiTransaction tx = new FiTransaction();
        tx.setFid("FID-" + UUID.randomUUID().toString().substring(0, 8).toUpperCase());
        tx.setCif(cif);
        tx.setCountry(country);
        tx.setDepartment(department);
        tx.setLineId(lineId);
        tx.setFacilityType(facilityType);
        tx.setAmount(amount);
        tx.setCurrency(currency);
        tx.setBaseAmount(amtBase);
        tx.setProductProcessor(productProcessor);
        tx.setBookingUnit(bookingUnit);
        tx.setTransactionRef(transactionRef);
        tx.setCashMargin(cashMargin);
        tx.setBreachesLimit(breaches);
        tx.setStatus("PENDING_APPROVAL");
        tx.setSubmittedBy(actor);
        FiTransaction saved = fiTx.save(tx);
        audit.human(actor, "FI_TX_SUBMITTED", "FiTransaction", saved.getFid(),
                "FI tx %.0f %s on %s%s".formatted(amount, currency, lineId,
                        breaches ? " (BREACHES DEPT LIMIT — exception approval required)" : ""),
                Map.of("fid", saved.getFid(), "breaches", breaches));
        return saved;
    }

    @Transactional
    public FiTransaction decideFi(Long id, boolean approve, Double approvedRate, String comment, String actor) {
        // ENG-04: the FI record (decided once), the utilisation it books and the department cap it rolls, all in one
        // ordered acquisition before the record is read; the nested utilisation re-takes its subset (re-entrant).
        locks.lockAll(locks.fiDecisionKeys(id));
        FiTransaction tx = fiTx.findById(id).orElseThrow(() -> ApiException.notFound("No FI tx: " + id));
        locks.requireCountry(tx.getCountry());
        if (!"PENDING_APPROVAL".equals(tx.getStatus())) {
            throw ApiException.conflict("FI tx already decided");
        }
        if (tx.getSubmittedBy() != null && tx.getSubmittedBy().equalsIgnoreCase(actor)) {
            throw ApiException.forbiddenAutonomy(
                    "Segregation of duties: FI transaction approver must differ from the submitter (" + tx.getSubmittedBy() + ")");
        }
        tx.setDecidedAt(Instant.now());
        tx.setApprovedBy(actor);
        if (!approve) {
            tx.setStatus("REJECTED");
            tx.setRejectedReason(comment);
            audit.human(actor, "FI_TX_REJECTED", "FiTransaction", tx.getFid(),
                    "Rejected: " + comment, Map.of());
            return fiTx.save(tx);
        }
        tx.setStatus(tx.isBreachesLimit() ? "EXCEPTION_APPROVED" : "APPROVED");
        tx.setApprovedRate(approvedRate);
        // Apply the utilisation against the obligor's limit line (force-override when exception-approved).
        UtilisationResponse u = utilisations.apply(new UtilisationRequest(
                tx.getCif(),
                List.of(new UtilisationAction(tx.getLineId(), "UTILISE", tx.getAmount(), tx.getCurrency(), tx.getFid())),
                tx.getProductProcessor() == null ? "FI-WORKFLOW" : tx.getProductProcessor(),
                tx.isBreachesLimit()), actor);
        // Roll dept gross OSUC if a department limit exists.
        // A transaction submitted before the normaliser carries its raw spelling: find its department row either way.
        String txCountry = CountryKeys.normalise(tx.getCountry());
        String txDept = CountryKeys.department(tx.getDepartment());
        (txCountry == null || txDept == null ? java.util.Optional.<DepartmentLimit>empty()
                : findDepartment(storedCountry(tx.getCountry(), txCountry), tx.getCountry(), tx.getDepartment(), txDept))
                .ifPresent(d -> {
            d.setGrossOsuc(d.getGrossOsuc() + tx.getBaseAmount());
            departments.save(d);
        });
        audit.human(actor, "FI_TX_APPROVED", "FiTransaction", tx.getFid(),
                "Approved %s; utilisation %s".formatted(tx.getStatus(), u.success() ? "OK" : "FAILED"),
                Map.of("status", tx.getStatus(), "utilisationOk", u.success()));
        return fiTx.save(tx);
    }

    @Transactional(readOnly = true)
    public List<FiTransaction> pendingFi() {
        return fiTx.findByStatusOrderBySubmittedAtAsc("PENDING_APPROVAL");
    }

    @Transactional(readOnly = true)
    public FiTransaction fi(String fid) {
        return fiTx.findByFid(fid).orElseThrow(() -> ApiException.notFound("No FI tx: " + fid));
    }
}
