package com.helix.counterparty.service;

import com.helix.common.audit.AuditService;
import com.helix.common.web.ApiException;
import com.helix.counterparty.client.ConfigMasterClient;
import com.helix.counterparty.dto.Dtos.BorrowerProfileData;
import com.helix.counterparty.dto.Dtos.BorrowerProfileView;
import com.helix.counterparty.dto.Dtos.ProfileCompleteness;
import com.helix.counterparty.dto.Dtos.TabCompleteness;
import com.helix.counterparty.entity.Counterparty;
import com.helix.counterparty.repo.CounterpartyRepository;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.util.ArrayList;
import java.util.Collection;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * Extended borrower profile (R4-D): the seven config-governed profile tabs. This service reads and
 * writes the profile fields on {@link Counterparty} and computes per-tab COMPLETENESS against the
 * BORROWER_PROFILE_POLICY master (which tabs are mandatory + which fields count, per jurisdiction+
 * segment). Whether an incomplete MANDATORY tab blocks CDD sign-off is surfaced here and enforced by
 * {@code CounterpartyService.verifyKyc}. Nothing here is a credit figure — it is descriptive obligor
 * master data captured under maker governance; the completeness gate is a data-quality precondition.
 */
@Service
public class BorrowerProfileService {

    private final CounterpartyRepository repository;
    private final ConfigMasterClient config;
    private final AuditService audit;

    public BorrowerProfileService(CounterpartyRepository repository, ConfigMasterClient config, AuditService audit) {
        this.repository = repository;
        this.config = config;
        this.audit = audit;
    }

    @Transactional(readOnly = true)
    public BorrowerProfileView getProfile(Long id) {
        Counterparty cp = cp(id);
        Map<String, Object> policy = config.borrowerProfilePolicy(cp.getJurisdiction(), cp.getSegment());
        return new BorrowerProfileView(cp.getId(), cp.getReference(), toData(cp), completeness(cp, policy), policy);
    }

    @Transactional
    public BorrowerProfileView updateProfile(Long id, BorrowerProfileData d, String actor) {
        Counterparty cp = cp(id);
        applyData(cp, d);
        Counterparty saved = repository.save(cp);
        Map<String, Object> policy = config.borrowerProfilePolicy(saved.getJurisdiction(), saved.getSegment());
        ProfileCompleteness pc = completeness(saved, policy);
        audit.human(actor, "BORROWER_PROFILE_UPDATED", "Counterparty", saved.getReference(),
                "Updated extended borrower profile (%.0f%% complete%s)".formatted(
                        pc.overallPct(), pc.signOffBlocked() ? ", mandatory tabs outstanding" : ""),
                Map.of("overallPct", pc.overallPct(), "signOffBlocked", pc.signOffBlocked(),
                        "blockingTabs", pc.blockingTabs()));
        return new BorrowerProfileView(saved.getId(), saved.getReference(), toData(saved), pc, policy);
    }

    private Counterparty cp(Long id) {
        return repository.findById(id).orElseThrow(() -> ApiException.notFound("No counterparty: " + id));
    }

    // ---------------------------------------------------------------- completeness

    /** Fetch the resolved policy and compute completeness (used by the verifyKyc gate). */
    public ProfileCompleteness completenessFor(Counterparty cp) {
        return completeness(cp, config.borrowerProfilePolicy(cp.getJurisdiction(), cp.getSegment()));
    }

    /**
     * FIELD-LEVEL completeness against the resolved BORROWER_PROFILE_POLICY. Each tab lists field
     * overrides {@code fields:[{key, mandatory, hidden}]}; a field counts as REQUIRED when it is
     * {@code mandatory:true} and not {@code hidden:true} (a hidden field is never gated — the user
     * can't fill what they can't see). A tab is COMPLETE when all its required fields are filled; an
     * incomplete tab that has ≥1 required field blocks CDD sign-off. Overall % is field-level across
     * all required fields (no mandatory field anywhere ⇒ advisory ⇒ 100%, nothing blocks).
     */
    public ProfileCompleteness completeness(Counterparty cp, Map<String, Object> policy) {
        String basis = String.valueOf(policy.getOrDefault("label", "profile policy"));
        Map<String, Object> flat = flat(cp);

        List<TabCompleteness> tabs = new ArrayList<>();
        List<String> blocking = new ArrayList<>();
        int totalRequired = 0, totalFilled = 0;

        // Tolerate a malformed master payload (admin-editable via the master UI): skip null /
        // non-map tab and field entries rather than 500-ing GET/PUT /profile and CDD sign-off.
        Object rawTabs = policy.get("tabs");
        List<?> tabDefs = rawTabs instanceof List<?> l ? l : List.of();
        for (Object rawTab : tabDefs) {
            if (!(rawTab instanceof Map<?, ?> tm)) continue;
            @SuppressWarnings("unchecked")
            Map<String, Object> t = (Map<String, Object>) tm;
            String key = String.valueOf(t.getOrDefault("key", ""));
            String label = String.valueOf(t.getOrDefault("label", key));
            List<String> mandatoryKeys = mandatoryFieldKeys(t);
            List<String> missing = new ArrayList<>();
            int filled = 0;
            for (String f : mandatoryKeys) {
                if (filled(flat.get(f))) {
                    filled++;
                } else {
                    missing.add(f);
                }
            }
            boolean tabMandatory = !mandatoryKeys.isEmpty();
            boolean complete = missing.isEmpty();
            totalRequired += mandatoryKeys.size();
            totalFilled += filled;
            tabs.add(new TabCompleteness(key, label, tabMandatory, complete, filled, mandatoryKeys.size(), missing));
            if (tabMandatory && !complete) {
                blocking.add(label);
            }
        }

        double overallPct = totalRequired == 0 ? 100.0 : Math.round((double) totalFilled / totalRequired * 1000.0) / 10.0;
        return new ProfileCompleteness(overallPct, !blocking.isEmpty(), blocking, basis, tabs);
    }

    /**
     * Boolean profile fields are backed by primitive {@code boolean} columns — they are never null,
     * so "mandatory" on them can never be UNsatisfied (false is a valid answer). Gating on them would
     * be a silent no-op that misleads the admin, so they are NOT gate-eligible: a policy that marks
     * one mandatory is ignored here (and the policy editor doesn't offer the toggle for them).
     */
    private static final java.util.Set<String> NON_GATEABLE_BOOLEAN_KEYS = java.util.Set.of(
            "lastAuditQualified", "willfulDefaulter", "crilcReported", "statutoryDuesDefault",
            "prioritySector", "relatedPartyLending");

    /** The field keys that gate this tab: {@code fields[]} entries with mandatory:true, not hidden, gate-eligible. */
    private static List<String> mandatoryFieldKeys(Map<String, Object> tab) {
        List<String> keys = new ArrayList<>();
        Object rawFields = tab.get("fields");
        if (rawFields instanceof List<?> fl) {
            for (Object rf : fl) {
                if (!(rf instanceof Map<?, ?> fm)) continue;
                boolean mand = Boolean.TRUE.equals(fm.get("mandatory"));
                boolean hidden = Boolean.TRUE.equals(fm.get("hidden"));
                Object fk = fm.get("key");
                if (mand && !hidden && fk != null && !NON_GATEABLE_BOOLEAN_KEYS.contains(String.valueOf(fk))) {
                    keys.add(String.valueOf(fk));
                }
            }
        }
        return keys;
    }

    private static boolean filled(Object v) {
        if (v == null) return false;
        if (v instanceof String s) return !s.isBlank();
        if (v instanceof Collection<?> c) return !c.isEmpty();
        if (v instanceof Map<?, ?> m) return !m.isEmpty();
        return true;   // present number / date / boolean
    }

    // ---------------------------------------------------------------- mapping

    /** Flat field-key → value map (keys match BorrowerProfileData field names / policy requiredFields). */
    private Map<String, Object> flat(Counterparty cp) {
        Map<String, Object> m = new LinkedHashMap<>();
        // constitution
        m.put("incorporationDate", cp.getIncorporationDate());
        m.put("commencementDate", cp.getCommencementDate());
        m.put("registrationAuthority", cp.getRegistrationAuthority());
        m.put("placeOfIncorporation", cp.getPlaceOfIncorporation());
        m.put("ownershipType", cp.getOwnershipType());
        m.put("listingStatus", cp.getListingStatus());
        m.put("stockExchange", cp.getStockExchange());
        m.put("stockTicker", cp.getStockTicker());
        m.put("marketCap", cp.getMarketCap());
        m.put("employeeCount", cp.getEmployeeCount());
        m.put("tan", cp.getTan());
        m.put("iec", cp.getIec());
        m.put("udyamRegistration", cp.getUdyamRegistration());
        m.put("dunsNumber", cp.getDunsNumber());
        m.put("epfNumber", cp.getEpfNumber());
        m.put("esicNumber", cp.getEsicNumber());
        m.put("swiftBic", cp.getSwiftBic());
        m.put("regulatoryLicenceNo", cp.getRegulatoryLicenceNo());
        // addresses & contact
        m.put("phone", cp.getPhone());
        m.put("email", cp.getEmail());
        m.put("website", cp.getWebsite());
        m.put("addresses", cp.getAddresses());
        // business
        m.put("industryCodeType", cp.getIndustryCodeType());
        m.put("industryCode", cp.getIndustryCode());
        m.put("natureOfBusiness", cp.getNatureOfBusiness());
        m.put("productsServices", cp.getProductsServices());
        m.put("yearsInBusiness", cp.getYearsInBusiness());
        m.put("installedCapacity", cp.getInstalledCapacity());
        m.put("capacityUtilisationPct", cp.getCapacityUtilisationPct());
        m.put("exportPct", cp.getExportPct());
        m.put("keyCustomers", cp.getKeyCustomers());
        m.put("keySuppliers", cp.getKeySuppliers());
        // management
        m.put("keyPersons", cp.getKeyPersons());
        m.put("statutoryAuditorName", cp.getStatutoryAuditorName());
        m.put("auditorFirm", cp.getAuditorFirm());
        m.put("auditorSince", cp.getAuditorSince());
        m.put("lastAuditQualified", cp.isLastAuditQualified());
        m.put("auditQualificationNote", cp.getAuditQualificationNote());
        // ownership
        m.put("shareholding", cp.getShareholding());
        m.put("associates", cp.getAssociates());
        // banking
        m.put("bankingArrangement", cp.getBankingArrangement());
        m.put("leadBank", cp.getLeadBank());
        m.put("dealingSince", cp.getDealingSince());
        m.put("accountConductSummary", cp.getAccountConductSummary());
        m.put("existingFacilities", cp.getExistingFacilities());
        m.put("bureauName", cp.getBureauName());
        m.put("bureauScore", cp.getBureauScore());
        m.put("bureauReportDate", cp.getBureauReportDate());
        m.put("externalRatings", cp.getExternalRatings());
        m.put("defaulterStatus", cp.getDefaulterStatus());
        m.put("willfulDefaulter", cp.isWillfulDefaulter());
        m.put("crilcReported", cp.isCrilcReported());
        m.put("statutoryDuesDefault", cp.isStatutoryDuesDefault());
        m.put("pendingLitigation", cp.getPendingLitigation());
        // compliance
        m.put("fatcaStatus", cp.getFatcaStatus());
        m.put("crsStatus", cp.getCrsStatus());
        m.put("taxResidencyCountry", cp.getTaxResidencyCountry());
        m.put("msmeCategory", cp.getMsmeCategory());
        m.put("prioritySector", cp.isPrioritySector());
        m.put("prioritySectorCategory", cp.getPrioritySectorCategory());
        m.put("relatedPartyLending", cp.isRelatedPartyLending());
        m.put("customerRiskCategory", cp.getCustomerRiskCategory());
        return m;
    }

    private BorrowerProfileData toData(Counterparty cp) {
        return new BorrowerProfileData(
                cp.getIncorporationDate(), cp.getCommencementDate(), cp.getRegistrationAuthority(),
                cp.getPlaceOfIncorporation(), cp.getOwnershipType(), cp.getListingStatus(), cp.getStockExchange(),
                cp.getStockTicker(), cp.getMarketCap(), cp.getEmployeeCount(), cp.getTan(), cp.getIec(),
                cp.getUdyamRegistration(), cp.getDunsNumber(), cp.getEpfNumber(), cp.getEsicNumber(),
                cp.getSwiftBic(), cp.getRegulatoryLicenceNo(),
                cp.getPhone(), cp.getEmail(), cp.getWebsite(), cp.getAddresses(),
                cp.getIndustryCodeType(), cp.getIndustryCode(), cp.getNatureOfBusiness(), cp.getProductsServices(),
                cp.getYearsInBusiness(), cp.getInstalledCapacity(), cp.getCapacityUtilisationPct(), cp.getExportPct(),
                cp.getKeyCustomers(), cp.getKeySuppliers(),
                cp.getKeyPersons(), cp.getStatutoryAuditorName(), cp.getAuditorFirm(),
                cp.getAuditorSince(), cp.isLastAuditQualified(), cp.getAuditQualificationNote(),
                cp.getShareholding(), cp.getAssociates(),
                cp.getBankingArrangement(), cp.getLeadBank(), cp.getDealingSince(), cp.getAccountConductSummary(),
                cp.getExistingFacilities(), cp.getBureauName(), cp.getBureauScore(),
                cp.getBureauReportDate(), cp.getExternalRatings(), cp.getDefaulterStatus(),
                cp.isWillfulDefaulter(), cp.isCrilcReported(), cp.getPendingLitigation(), cp.isStatutoryDuesDefault(),
                cp.getFatcaStatus(), cp.getCrsStatus(), cp.getTaxResidencyCountry(), cp.getMsmeCategory(),
                cp.isPrioritySector(), cp.getPrioritySectorCategory(), cp.isRelatedPartyLending(),
                cp.getCustomerRiskCategory());
    }

    /** Full-object apply: the frontend sends the loaded+edited profile, so every field is overwritten. */
    private void applyData(Counterparty cp, BorrowerProfileData d) {
        cp.setIncorporationDate(d.incorporationDate());
        cp.setCommencementDate(d.commencementDate());
        cp.setRegistrationAuthority(d.registrationAuthority());
        cp.setPlaceOfIncorporation(d.placeOfIncorporation());
        cp.setOwnershipType(d.ownershipType());
        cp.setListingStatus(d.listingStatus());
        cp.setStockExchange(d.stockExchange());
        cp.setStockTicker(d.stockTicker());
        cp.setMarketCap(d.marketCap());
        cp.setEmployeeCount(d.employeeCount());
        cp.setTan(d.tan());
        cp.setIec(d.iec());
        cp.setUdyamRegistration(d.udyamRegistration());
        cp.setDunsNumber(d.dunsNumber());
        cp.setEpfNumber(d.epfNumber());
        cp.setEsicNumber(d.esicNumber());
        cp.setSwiftBic(d.swiftBic());
        cp.setRegulatoryLicenceNo(d.regulatoryLicenceNo());
        cp.setPhone(d.phone());
        cp.setEmail(d.email());
        cp.setWebsite(d.website());
        cp.setAddresses(nn(d.addresses()));
        cp.setIndustryCodeType(d.industryCodeType());
        cp.setIndustryCode(d.industryCode());
        cp.setNatureOfBusiness(d.natureOfBusiness());
        cp.setProductsServices(d.productsServices());
        cp.setYearsInBusiness(d.yearsInBusiness());
        cp.setInstalledCapacity(d.installedCapacity());
        cp.setCapacityUtilisationPct(d.capacityUtilisationPct());
        cp.setExportPct(d.exportPct());
        cp.setKeyCustomers(nnS(d.keyCustomers()));
        cp.setKeySuppliers(nnS(d.keySuppliers()));
        cp.setKeyPersons(nn(d.keyPersons()));
        cp.setStatutoryAuditorName(d.statutoryAuditorName());
        cp.setAuditorFirm(d.auditorFirm());
        cp.setAuditorSince(d.auditorSince());
        cp.setLastAuditQualified(d.lastAuditQualified());
        cp.setAuditQualificationNote(d.auditQualificationNote());
        cp.setShareholding(nn(d.shareholding()));
        cp.setAssociates(nn(d.associates()));
        cp.setBankingArrangement(d.bankingArrangement());
        cp.setLeadBank(d.leadBank());
        cp.setDealingSince(d.dealingSince());
        cp.setAccountConductSummary(d.accountConductSummary());
        cp.setExistingFacilities(nn(d.existingFacilities()));
        cp.setBureauName(d.bureauName());
        cp.setBureauScore(d.bureauScore());
        cp.setBureauReportDate(d.bureauReportDate());
        cp.setExternalRatings(nn(d.externalRatings()));
        cp.setDefaulterStatus(d.defaulterStatus());
        cp.setWillfulDefaulter(d.willfulDefaulter());
        cp.setCrilcReported(d.crilcReported());
        cp.setPendingLitigation(d.pendingLitigation());
        cp.setStatutoryDuesDefault(d.statutoryDuesDefault());
        cp.setFatcaStatus(d.fatcaStatus());
        cp.setCrsStatus(d.crsStatus());
        cp.setTaxResidencyCountry(d.taxResidencyCountry());
        cp.setMsmeCategory(d.msmeCategory());
        cp.setPrioritySector(d.prioritySector());
        cp.setPrioritySectorCategory(d.prioritySectorCategory());
        cp.setRelatedPartyLending(d.relatedPartyLending());
        cp.setCustomerRiskCategory(d.customerRiskCategory());
    }

    private static List<Map<String, Object>> nn(List<Map<String, Object>> l) {
        return l == null ? new ArrayList<>() : l;
    }

    private static List<String> nnS(List<String> l) {
        return l == null ? new ArrayList<>() : l;
    }
}
