package com.helix.common.ingest;

import java.time.LocalDate;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * Week U3 (lane d): the ONE rule deciding whether an Account Aggregator answer is within the consent it was asked under
 * — run by the hub (counterparty-service) before the answer is handed over, and again by origination-service before it
 * lands (checked twice). It reads the provider's RAW {@code data} object, because the shared {@code Aa} connector's
 * canonical data drops {@code fiType}. The terms are the REQUESTED ones: the consent's handle, the FI types and the
 * date range the request asked for (each within the consent), and the pinned policy's {@code accountTypes} map.
 *
 * <p>A {@code NO_RECORD} answer carries no data: it is not outside the consent. Nothing here reads or moves a figure.</p>
 */
public final class AaConsentTerms {

    private AaConsentTerms() {
    }

    /** The requested terms an answer must lie within. */
    public record Terms(String consentHandle, List<String> fiTypes, LocalDate dataFrom, LocalDate dataTo,
                        Map<String, String> accountTypes) {

        /**
         * The terms as the hub hands them over ({@code aaConsent}: consentHandle, fiTypes, dataFrom, dataTo,
         * accountTypes); null when the block is absent or unreadable (the answer did not come through the gate).
         */
        public static Terms of(Object block) {
            if (!(block instanceof Map<?, ?> m)) return null;
            String handle = m.get("consentHandle") == null ? null : String.valueOf(m.get("consentHandle"));
            LocalDate from = date(m.get("dataFrom"));
            LocalDate to = date(m.get("dataTo"));
            if (handle == null || handle.isBlank() || from == null || to == null) return null;
            List<String> fis = new ArrayList<>();
            if (m.get("fiTypes") instanceof List<?> l) for (Object o : l) fis.add(String.valueOf(o));
            if (fis.isEmpty()) return null;
            Map<String, String> acc = new LinkedHashMap<>();
            if (m.get("accountTypes") instanceof Map<?, ?> am) am.forEach((k, v) -> acc.put(String.valueOf(k), String.valueOf(v)));
            return new Terms(handle, List.copyOf(fis), from, to, acc);
        }

        /** The block the hub hands over (the same keys {@link #of} reads). */
        public Map<String, Object> block() {
            Map<String, Object> m = new LinkedHashMap<>();
            m.put("consentHandle", consentHandle);
            m.put("fiTypes", fiTypes);
            m.put("dataFrom", dataFrom.toString());
            m.put("dataTo", dataTo.toString());
            m.put("accountTypes", accountTypes);
            return m;
        }
    }

    /**
     * Why the answer is OUTSIDE the terms, or null when it is within them. {@code landing} is the shared connector's
     * mapping of the answer (its status decides NO_RECORD); {@code data} is the raw answer's {@code data} object.
     * Null terms are always outside (the answer did not come through the consent gate).
     */
    public static String outside(ExternalData.Landing landing, Map<String, Object> data, Terms terms) {
        if (terms == null) return "the answer carries no consent terms: it did not come through the consent gate";
        if (landing != null && ExternalData.NO_RECORD.equals(landing.status())) return null;
        if (data == null) return "the answer carries no data to check against the consent";
        Object h = data.get("consentHandle");
        if (h == null || !terms.consentHandle().equals(String.valueOf(h).strip())) {
            return "the answer names a different consent handle than the consent it was asked under";
        }
        LocalDate from = date(data.get("periodFrom"));
        LocalDate to = date(data.get("periodTo"));
        if (from == null || to == null) return "the answer states no statement period (periodFrom / periodTo)";
        if (from.isBefore(terms.dataFrom()) || to.isAfter(terms.dataTo())) {
            return "the statement period " + from + " to " + to + " is outside the requested range " + terms.dataFrom()
                    + " to " + terms.dataTo();
        }
        String fi = data.get("fiType") == null ? null : String.valueOf(data.get("fiType")).strip();
        if (fi == null || fi.isEmpty()) {
            Object at = data.get("accountType");
            fi = at == null || terms.accountTypes() == null ? null : terms.accountTypes().get(String.valueOf(at).strip());
        }
        if (fi == null) {
            return "FI_TYPE_NOT_STATED: the answer states no FI type, and its account type is not one the policy maps "
                    + "to an FI type";
        }
        if (!terms.fiTypes().contains(fi)) {
            return "the answer is a " + fi + " statement, which the request did not ask for";
        }
        return null;
    }

    private static LocalDate date(Object o) {
        if (o == null) return null;
        if (o instanceof LocalDate d) return d;
        try {
            String s = String.valueOf(o).strip();
            return LocalDate.parse(s.length() > 10 ? s.substring(0, 10) : s);
        } catch (Exception e) {
            return null;
        }
    }
}
