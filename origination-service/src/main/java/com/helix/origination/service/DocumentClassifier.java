package com.helix.origination.service;

import com.helix.common.model.Enums.DocumentType;
import org.springframework.stereotype.Component;

import java.util.Locale;

/**
 * Document-intelligence classification (PRD §6.1). Simulates an extraction model
 * that types a document with a confidence; the caller routes low-confidence
 * results to human review rather than silently accepting them.
 */
@Component
public class DocumentClassifier {

    public static final double AUTO_ROUTE_THRESHOLD = 0.85;

    public record Classification(DocumentType type, double confidence) {
    }

    public Classification classify(String fileName, String declaredType) {
        String name = fileName == null ? "" : fileName.toLowerCase(Locale.ROOT);

        if (declaredType != null && !declaredType.isBlank()) {
            try {
                // A declared type is treated as high-confidence ground truth.
                return new Classification(DocumentType.valueOf(declaredType.toUpperCase(Locale.ROOT)), 0.99);
            } catch (IllegalArgumentException ignored) {
                // fall through to content-based classification
            }
        }
        return classifyByName(name);
    }

    /**
     * Content-aware classification: the filename/declared-type logic first (unchanged), then — when
     * that is unsure (OTHER or below the auto-route threshold) — a keyword match over the document's
     * REAL extracted text. Returns whichever result carries the higher confidence, so a well-named
     * file keeps its label while a mis-/un-named file gets typed from what it actually contains.
     * Additive: the old 2-arg {@link #classify(String, String)} is unchanged for text-less callers.
     */
    public Classification classify(String fileName, String declaredType, String extractedText) {
        Classification byName = classify(fileName, declaredType);
        // A declared type is authoritative ground truth — never second-guess it from the text.
        if (declaredType != null && !declaredType.isBlank() && byName.confidence() >= 0.99) {
            return byName;
        }
        if (byName.type() != DocumentType.OTHER && byName.confidence() >= AUTO_ROUTE_THRESHOLD) {
            return byName;
        }
        Classification byText = classifyByText(extractedText);
        return byText.confidence() > byName.confidence() ? byText : byName;
    }

    private Classification classifyByName(String name) {
        if (contains(name, "balance", "p&l", "pnl", "financ", "annual", "audited")) {
            return new Classification(DocumentType.FINANCIAL_STATEMENT, 0.96);
        }
        if (contains(name, "moa", "aoa", "incorp", "memorandum", "articles")) {
            return new Classification(DocumentType.MOA_AOA, 0.93);
        }
        if (contains(name, "bureau", "cibil", "experian", "credit-report")) {
            return new Classification(DocumentType.BUREAU_REPORT, 0.94);
        }
        if (contains(name, "bank", "statement")) {
            return new Classification(DocumentType.BANK_STATEMENT, 0.9);
        }
        if (contains(name, "gst", "tax", "itr")) {
            return new Classification(DocumentType.TAX_GST, 0.9);
        }
        if (contains(name, "facility", "sanction", "loan-agreement")) {
            return new Classification(DocumentType.FACILITY_DOC, 0.88);
        }
        // Collateral-document kinds (route into CollateralIntelligenceService). Checked before the
        // broad SECURITY_DOC keywords so a specifically-named collateral file gets its precise kind.
        if (contains(name, "valuation", "valuer", "appraisal")) {
            return new Classification(DocumentType.VALUATION_REPORT, 0.9);
        }
        if (contains(name, "title-deed", "title_deed", "sale-deed", "sale_deed", "khata", "conveyance")) {
            return new Classification(DocumentType.TITLE_DEED, 0.89);
        }
        if (contains(name, "insurance", "policy-schedule", "policy_schedule")) {
            return new Classification(DocumentType.INSURANCE_POLICY, 0.89);
        }
        if (contains(name, "vehicle-rc", "vehicle_rc", "rc-book", "rc_book", "registration-certificate")) {
            return new Classification(DocumentType.VEHICLE_RC, 0.89);
        }
        if (contains(name, "bond-cert", "bond_cert", "debenture", "isin")) {
            return new Classification(DocumentType.BOND_CERT, 0.88);
        }
        if (contains(name, "pg-deed", "pg_deed", "personal-guarantee", "personal_guarantee", "guarantor")) {
            return new Classification(DocumentType.PG_DEED, 0.88);
        }
        if (contains(name, "security", "charge", "mortgage", "pledge")) {
            return new Classification(DocumentType.SECURITY_DOC, 0.87);
        }
        if (contains(name, "ubo", "beneficial-owner", "beneficial_owner", "shareholding")) {
            return new Classification(DocumentType.UBO, 0.86);
        }
        if (contains(name, "constitution")) {
            return new Classification(DocumentType.CONSTITUTION, 0.86);
        }
        if (contains(name, "pan", "passport", "id", "kyc", "aadhaar")) {
            return new Classification(DocumentType.KYC_ID, 0.86);
        }
        // Unrecognised — low confidence, must be reviewed.
        return new Classification(DocumentType.OTHER, 0.55);
    }

    /**
     * Keyword classification over the document's REAL extracted text. Because the text is the
     * actual content (not a filename guess) a strong phrase match earns high confidence. Ordered
     * most-specific-first; returns OTHER at low confidence when nothing recognisable is present.
     */
    private Classification classifyByText(String extractedText) {
        if (extractedText == null || extractedText.isBlank()) {
            return new Classification(DocumentType.OTHER, 0.0);
        }
        String t = extractedText.toLowerCase(Locale.ROOT);
        if (contains(t, "balance sheet", "profit and loss", "profit & loss", "statement of profit",
                "cash flow statement", "ebitda", "auditor's report", "audited financial",
                "total revenue", "revenue from operations")) {
            return new Classification(DocumentType.FINANCIAL_STATEMENT, 0.95);
        }
        if (contains(t, "goods and services tax", "gstin", "gst return", "gstr-", "input tax credit")) {
            return new Classification(DocumentType.TAX_GST, 0.94);
        }
        if (contains(t, "facility agreement", "sanction letter", "loan agreement", "letter of sanction",
                "facility letter", "terms and conditions of the facility")) {
            return new Classification(DocumentType.FACILITY_DOC, 0.92);
        }
        // Collateral-document kinds — matched before the broad SECURITY_DOC / MOA phrases so a
        // valuation / title / insurance / vehicle / bond / personal-guarantee document routes to
        // its precise kind (which CollateralIntelligenceService understands).
        if (contains(t, "valuation report", "market value of the property", "distressed sale value",
                "registered valuer", "fair market value")) {
            return new Classification(DocumentType.VALUATION_REPORT, 0.92);
        }
        if (contains(t, "title deed", "sale deed", "conveyance deed", "registered owner", "khata")) {
            return new Classification(DocumentType.TITLE_DEED, 0.9);
        }
        if (contains(t, "insurance policy", "sum insured", "policy holder", "policy schedule",
                "insurer")) {
            return new Classification(DocumentType.INSURANCE_POLICY, 0.9);
        }
        if (contains(t, "certificate of registration", "chassis number", "engine number",
                "registration mark", "vehicle class")) {
            return new Classification(DocumentType.VEHICLE_RC, 0.9);
        }
        if (contains(t, "isin", "face value", "coupon rate", "debenture", "date of maturity")) {
            return new Classification(DocumentType.BOND_CERT, 0.9);
        }
        if (contains(t, "personal guarantee", "deed of personal guarantee", "personal guarantor",
                "guarantor hereby")) {
            return new Classification(DocumentType.PG_DEED, 0.9);
        }
        if (contains(t, "deed of hypothecation", "mortgage deed", "charge over", "pledge agreement",
                "security interest", "deed of guarantee")) {
            return new Classification(DocumentType.SECURITY_DOC, 0.9);
        }
        if (contains(t, "ultimate beneficial owner", "beneficial ownership", "shareholding pattern",
                "significant beneficial owner")) {
            return new Classification(DocumentType.UBO, 0.9);
        }
        if (contains(t, "memorandum of association", "articles of association",
                "certificate of incorporation")) {
            return new Classification(DocumentType.MOA_AOA, 0.92);
        }
        if (contains(t, "partnership deed", "deed of partnership", "constitution of the",
                "trust deed of")) {
            return new Classification(DocumentType.CONSTITUTION, 0.88);
        }
        if (contains(t, "credit information report", "cibil", "experian", "credit score",
                "bureau report")) {
            return new Classification(DocumentType.BUREAU_REPORT, 0.92);
        }
        if (contains(t, "account statement", "statement of account", "opening balance",
                "closing balance", "narration")) {
            return new Classification(DocumentType.BANK_STATEMENT, 0.88);
        }
        if (contains(t, "permanent account number", "passport no", "aadhaar", "know your customer",
                "identity proof")) {
            return new Classification(DocumentType.KYC_ID, 0.86);
        }
        return new Classification(DocumentType.OTHER, 0.0);
    }

    private boolean contains(String haystack, String... needles) {
        for (String n : needles) {
            if (haystack.contains(n)) {
                return true;
            }
        }
        return false;
    }
}
