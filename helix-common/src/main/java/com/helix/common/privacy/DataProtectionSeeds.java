package com.helix.common.privacy;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * The shipped data-protection records (G3): processing purposes and retention rules for the categories the services
 * declare. ILLUSTRATIVE — the retention periods and obligations shown are placeholders the bank's legal / compliance
 * function replaces (an owner decision); they are labelled so on every record. Seeded absent-only by config-service.
 */
public final class DataProtectionSeeds {

    /** The data categories the shipped catalogs declare (counterparty-service and origination-service). */
    public static final String COUNTERPARTY_IDENTIFIERS = "COUNTERPARTY_IDENTIFIERS";
    public static final String BENEFICIAL_OWNERS = "BENEFICIAL_OWNERS";
    public static final String DEAL_DOCUMENTS = "DEAL_DOCUMENTS";
    public static final String DOCUMENT_TRANSLATIONS = "DOCUMENT_TRANSLATIONS";
    /** Theme P: the individuals register (counterparty-service) and its ID&V checks. */
    public static final String INDIVIDUALS = "INDIVIDUALS";
    public static final String INDIVIDUAL_IDV_CHECKS = "INDIVIDUAL_IDV_CHECKS";
    /** Theme P: a person's roles on counterparties (the reason a role ended is free text about the person). */
    public static final String INDIVIDUAL_ROLES = "INDIVIDUAL_ROLES";
    /** Theme P (week 4): decisions on absorbing people named elsewhere (the dismiss / reopen reason is free text). */
    public static final String INDIVIDUAL_ABSORPTIONS = "INDIVIDUAL_ABSORPTIONS";
    /** Theme P (week 4): per-person screenings (the masked subject the hub's call log holds). */
    public static final String INDIVIDUAL_SCREENINGS = "INDIVIDUAL_SCREENINGS";
    /** Week U3 (lane d): the Account Aggregator consent register (counterparty-service). */
    public static final String AA_CONSENTS = "AA_CONSENTS";
    /** Week U3 (lane d): Account Aggregator statements landed beside the spread (origination-service). */
    public static final String AA_STATEMENTS = "AA_STATEMENTS";

    private DataProtectionSeeds() {
    }

    public static Map<String, Map<String, Object>> purposes() {
        Map<String, Map<String, Object>> out = new LinkedHashMap<>();
        out.put("CREDIT_APPRAISAL", purpose("Credit appraisal and sanction",
                "Assessing a borrower's request: identity, ownership, financials and documents read to appraise, rate, "
                        + "price and decide the credit", List.of(COUNTERPARTY_IDENTIFIERS, BENEFICIAL_OWNERS,
                        DEAL_DOCUMENTS, DOCUMENT_TRANSLATIONS, AA_CONSENTS, AA_STATEMENTS, INDIVIDUALS, INDIVIDUAL_IDV_CHECKS, INDIVIDUAL_ROLES,
                        INDIVIDUAL_ABSORPTIONS, INDIVIDUAL_SCREENINGS), "CONSENT", true));
        out.put("KYC_AML", purpose("KYC / AML due diligence",
                "Customer due diligence, beneficial-ownership identification and screening the bank is required by law "
                        + "to perform", List.of(COUNTERPARTY_IDENTIFIERS, BENEFICIAL_OWNERS, INDIVIDUALS,
                        INDIVIDUAL_IDV_CHECKS, INDIVIDUAL_ROLES, INDIVIDUAL_ABSORPTIONS, INDIVIDUAL_SCREENINGS), "LEGAL_OBLIGATION", false));
        out.put("LOAN_MONITORING", purpose("Loan monitoring and servicing",
                "Monitoring a sanctioned facility: covenants, conduct, renewals and documents during the relationship",
                List.of(COUNTERPARTY_IDENTIFIERS, DEAL_DOCUMENTS, AA_CONSENTS, AA_STATEMENTS), "CONSENT", true));
        out.put("REGULATORY_REPORTING", purpose("Regulatory reporting",
                "Returns and reports to the regulator and credit information companies the bank is required to file",
                List.of(COUNTERPARTY_IDENTIFIERS), "LEGAL_OBLIGATION", false));
        return out;
    }

    public static Map<String, Map<String, Object>> retentionRules() {
        Map<String, Map<String, Object>> out = new LinkedHashMap<>();
        String kycBasis = "Prevention of Money-laundering Act 2002 s.12 and the RBI KYC Master Direction: identification "
                + "records are kept for at least five years after the business relationship ends (illustrative reading)";
        out.put(COUNTERPARTY_IDENTIFIERS, rule(COUNTERPARTY_IDENTIFIERS, "Counterparty identifiers (PAN, GSTIN, TAN, ...)",
                3650, "the relationship ends (the counterparty is CLOSED, DROPPED or DISCARDED; its last activity date)",
                "ANONYMISE", kycBasis, 1825));
        out.put(BENEFICIAL_OWNERS, rule(BENEFICIAL_OWNERS, "Beneficial owners who are persons",
                3650, "the relationship ends (the counterparty's last activity date)", "ANONYMISE", kycBasis, 1825));
        out.put(DEAL_DOCUMENTS, rule(DEAL_DOCUMENTS, "Deal documents and their extracted text",
                2920, "the document is uploaded, for an application that is DECLINED or WITHDRAWN", "ARCHIVE",
                "The bank's credit-file record-keeping policy (illustrative): credit files are kept for eight years", 2920));
        out.put(DOCUMENT_TRANSLATIONS, rule(DOCUMENT_TRANSLATIONS, "Machine translations of deal documents",
                365, "the translation is made, for an application that is DECLINED or WITHDRAWN", "ANONYMISE", null, null));
        out.put(INDIVIDUALS, rule(INDIVIDUALS, "Individuals: business owners, guarantors and key persons",
                3650, "the person's last linked relationship ends (no linked counterparty is live; the person's last update)",
                "ANONYMISE", kycBasis, 1825));
        out.put(INDIVIDUAL_IDV_CHECKS, rule(INDIVIDUAL_IDV_CHECKS, "Identity verification (ID&V) checks of individuals",
                3650, "the person's last linked relationship ends (no linked counterparty is live; the check's date)",
                "ANONYMISE", kycBasis, 1825));
        out.put(INDIVIDUAL_ROLES, rule(INDIVIDUAL_ROLES, "Roles of individuals on counterparties",
                3650, "the person's last linked relationship ends (no linked counterparty is live; the role's end)",
                "ANONYMISE", kycBasis, 1825));
        out.put(INDIVIDUAL_ABSORPTIONS, rule(INDIVIDUAL_ABSORPTIONS, "Absorption decisions on people named elsewhere",
                3650, "the person's last linked relationship ends, or the counterparty's when no person was linked",
                "ANONYMISE", kycBasis, 1825));
        out.put(INDIVIDUAL_SCREENINGS, rule(INDIVIDUAL_SCREENINGS, "Screenings of individuals",
                3650, "the person's last linked relationship ends (no linked counterparty is live; the screening's date)",
                "ANONYMISE", kycBasis, 1825));
        // Week U3 (lane d): a consent is the evidence of the lawful basis of the statements fetched under it, so it is
        // kept as long as they are; the landed statements follow the credit file's record-keeping policy.
        out.put(AA_CONSENTS, rule(AA_CONSENTS, "Account Aggregator consents",
                2920, "the relationship ends (the counterparty is CLOSED, DROPPED or DISCARDED; its last activity date)",
                "ANONYMISE", "Evidence of the lawful basis of the Account Aggregator statements fetched under it, kept as "
                        + "long as they are (illustrative)", 2920));
        out.put(AA_STATEMENTS, rule(AA_STATEMENTS, "Account Aggregator statements landed beside the spread",
                2920, "the statement is fetched, for an application that is DECLINED or WITHDRAWN", "ANONYMISE",
                "The bank's credit-file record-keeping policy (illustrative): credit files are kept for eight years", 2920));
        return out;
    }

    private static Map<String, Object> purpose(String label, String description, List<String> cats, String basis,
                                               boolean consentRequired) {
        Map<String, Object> p = new LinkedHashMap<>();
        p.put("label", label);
        p.put("description", description);
        p.put("dataCategories", new ArrayList<>(cats));
        p.put("lawfulBasis", basis);
        p.put("consentRequired", consentRequired);
        p.put("illustrative", true);
        p.put("active", true);
        return p;
    }

    private static Map<String, Object> rule(String cat, String label, int days, String clock, String action, String basis,
                                            Integer minDays) {
        Map<String, Object> p = new LinkedHashMap<>();
        p.put("dataCategory", cat);
        p.put("label", label);
        p.put("retainForDays", days);
        p.put("clockStartsAt", clock);
        p.put("action", action);
        if (basis != null) {
            Map<String, Object> ob = new LinkedHashMap<>();
            ob.put("basis", basis);
            ob.put("minimumRetentionDays", minDays);
            p.put("obligation", ob);
        }
        p.put("illustrative", true);
        p.put("active", true);
        return p;
    }
}
