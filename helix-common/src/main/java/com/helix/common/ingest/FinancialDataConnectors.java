package com.helix.common.ingest;

import com.helix.common.ingest.ExternalData.Domain;
import com.helix.common.ingest.ExternalData.Fields;
import com.helix.common.ingest.ExternalData.InvalidResponse;
import com.helix.common.ingest.ExternalData.Landing;
import com.helix.common.ingest.Ingestion.Provenance;

import java.time.LocalDate;
import java.time.YearMonth;
import java.time.format.DateTimeParseException;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;

/**
 * The connectors of the two external data domains origination-service keeps beside the spread (D3): GSTN returns and
 * Account Aggregator bank statements. Shared because the hub (counterparty-service) runs them to decide whether a
 * provider's 200 is usable — an unusable one falls back to the next provider in the governed order — and
 * origination-service runs them again to land the answer. Values verbatim, money with its currency.
 */
public final class FinancialDataConnectors {

    private FinancialDataConnectors() {
    }

    public static ExternalData.DomainConnector forDomain(Domain d) {
        return switch (d) {
            case GSTN -> new Gstn();
            case AA -> new Aa();
            default -> null;
        };
    }

    abstract static class Base implements ExternalData.DomainConnector {
        @Override
        public List<String> validate(Map<String, Object> raw) {
            if (raw == null) throw new InvalidResponse("the provider answered an empty body");
            List<String> w = new ArrayList<>();
            String contract = Fields.str(raw, "contract");
            if (contract == null) {
                w.add("the answer names no contract; read as " + ExternalData.RESPONSE_CONTRACT);
            } else if (!ExternalData.RESPONSE_CONTRACT.equals(contract)) {
                throw new InvalidResponse("the answer speaks contract '" + contract + "', not " + ExternalData.RESPONSE_CONTRACT);
            }
            String d = Fields.str(raw, "domain");
            if (d != null && Domain.parse(d) != domain()) {
                throw new InvalidResponse("the answer is for domain " + d + ", not " + domain());
            }
            String status = Fields.str(raw, "status");
            if (!ExternalData.FOUND.equals(status) && !ExternalData.NO_RECORD.equals(status)) {
                throw new InvalidResponse("status must be FOUND or NO_RECORD, not '" + status + "'");
            }
            if (ExternalData.FOUND.equals(status) && Fields.obj(raw, "data") == null) {
                throw new InvalidResponse("a FOUND answer must carry its data object");
            }
            Fields.date(raw, "asOf", "answer");
            return w;
        }

        @Override
        public Landing map(Map<String, Object> raw, Provenance provenance) {
            List<String> warnings = new ArrayList<>(validate(raw));
            String status = Fields.str(raw, "status");
            String ref = Fields.str(raw, "providerReference");
            LocalDate asOf = Fields.date(raw, "asOf", "answer");
            if (ExternalData.NO_RECORD.equals(status)) {
                return new Landing(domain(), status, ref, asOf, Map.of(),
                        Map.of("stated", "the provider states it holds no record for this subject"), warnings);
            }
            Map<String, Object> canon = new LinkedHashMap<>();
            Map<String, Object> summary = new LinkedHashMap<>();
            mapData(Fields.obj(raw, "data"), canon, summary, warnings);
            return new Landing(domain(), status, ref, asOf, canon, summary, warnings);
        }

        abstract void mapData(Map<String, Object> d, Map<String, Object> canon, Map<String, Object> summary,
                              List<String> warnings);
    }

    // ---------------------------------------------------------------- GSTN returns

    static final class Gstn extends Base {
        @Override
        public Domain domain() {
            return Domain.GSTN;
        }

        @Override
        void mapData(Map<String, Object> d, Map<String, Object> canon, Map<String, Object> summary, List<String> warnings) {
            String gstin = Fields.requireStr(d, "gstin", "data").toUpperCase(Locale.ROOT);
            String status = Fields.requireStr(d, "status", "data").toUpperCase(Locale.ROOT);
            List<Map<String, Object>> returns = new ArrayList<>();
            int late = 0;
            int notFiled = 0;
            for (Map<String, Object> r : Fields.list(d, "returns", "data")) {
                String period = Fields.requireStr(r, "period", "data.returns");
                try {
                    YearMonth.parse(period);
                } catch (DateTimeParseException e) {
                    throw new InvalidResponse("data.returns.period must be yyyy-MM, not '" + period + "'");
                }
                String type = Fields.requireStr(r, "returnType", "data.returns").toUpperCase(Locale.ROOT);
                LocalDate filed = Fields.date(r, "filedOn", "data.returns");
                LocalDate due = Fields.date(r, "dueOn", "data.returns");
                Double turnover = Fields.nonNegative(r, "taxableTurnover", "data.returns");
                String ccy = Fields.currency(r, "currency", "data.returns");
                if (turnover != null && ccy == null) throw new InvalidResponse("data.returns.currency is required with a turnover");
                if (filed == null) notFiled++;
                else if (due != null && filed.isAfter(due)) late++;
                returns.add(Fields.compact("period", period, "returnType", type, "filedOn", filed, "dueOn", due,
                        "taxableTurnover", turnover, "taxPaid", Fields.nonNegative(r, "taxPaid", "data.returns"),
                        "currency", ccy, "late", filed != null && due != null && filed.isAfter(due)));
            }
            canon.put("gstin", gstin);
            canon.put("legalName", Fields.str(d, "legalName"));
            canon.put("status", status);
            canon.put("returns", returns);
            // U3 lane c: the optional trading-party list (the borrower's GST customers and suppliers). Absent: the canon
            // and the summary are exactly as before. Present, every entry is checked; one malformed entry makes the whole
            // answer unusable, as a malformed return does.
            List<Map<String, Object>> parties = d.get("counterparties") != null ? tradingParties(d) : null;   // null = absent
            if (parties != null) canon.put("counterparties", parties);
            // Turnover over the latest twelve GSTR-3B periods, per currency (never summed across currencies).
            List<Map<String, Object>> threeB = new ArrayList<>(returns.stream()
                    .filter(r -> "GSTR-3B".equals(r.get("returnType")) && r.get("taxableTurnover") != null).toList());
            threeB.sort(Comparator.comparing((Map<String, Object> r) -> String.valueOf(r.get("period"))).reversed());
            Map<String, Double> turnover12 = Fields.sortedMoney();
            List<String> periods = new ArrayList<>();
            for (Map<String, Object> r : threeB.subList(0, Math.min(12, threeB.size()))) {
                Fields.addMoney(turnover12, (String) r.get("currency"), ((Number) r.get("taxableTurnover")).doubleValue());
                periods.add(String.valueOf(r.get("period")));
            }
            summary.put("gstin", gstin);
            summary.put("status", status);
            summary.put("returns", returns.size());
            summary.put("lateFilings", late);
            summary.put("notFiled", notFiled);
            summary.put("turnoverLatest12Periods", turnover12);
            summary.put("turnoverPeriods", periods.size());
            if (!periods.isEmpty()) {
                summary.put("turnoverFrom", periods.get(periods.size() - 1));
                summary.put("turnoverTo", periods.get(0));
            }
            if (parties != null) {
                Map<String, Integer> listed = new java.util.TreeMap<>();
                Map<String, Map<String, Double>> valueBy = new java.util.TreeMap<>();
                for (Map<String, Object> cp : parties) {
                    String rel = String.valueOf(cp.get("relation"));
                    listed.merge(rel, 1, Integer::sum);
                    Fields.addMoney(valueBy.computeIfAbsent(rel, k -> Fields.sortedMoney()), (String) cp.get("currency"),
                            ((Number) cp.get("taxableValue")).doubleValue());
                }
                summary.put("counterpartiesListed", listed);
                summary.put("counterpartyValueBy", valueBy);   // per relation, per currency: never summed across currencies
            }
            if (!"ACTIVE".equals(status)) warnings.add("GSTN states the registration's status as " + status);
            if (late > 0) warnings.add(late + " return(s) filed after the due date");
            if (notFiled > 0) warnings.add(notFiled + " return(s) not filed");
            if (periods.size() < 12) {
                warnings.add("turnover covers " + periods.size() + " GSTR-3B period(s), not twelve — not an annual figure");
            }
        }
    }

    /** The relations a GST trading party may hold to the borrower. */
    public static final List<String> PARTY_RELATIONS = List.of("CUSTOMER", "SUPPLIER");

    /**
     * {@code data.counterparties}: each {@code {gstin, legalName, relation CUSTOMER | SUPPLIER, taxableValue, currency,
     * periodFrom yyyy-MM, periodTo yyyy-MM}}, every field required — a GSTIN off the shape or failing its check digit, an
     * unknown relation, a negative value, a value with no currency, or a period running backwards is
     * {@link InvalidResponse}. Sorted by relation, then GSTIN; codes upper-cased, the name verbatim.
     */
    static List<Map<String, Object>> tradingParties(Map<String, Object> d) {
        if (!(d.get("counterparties") instanceof List<?>)) throw new InvalidResponse("data.counterparties must be a list");
        String where = "data.counterparties";
        List<Map<String, Object>> out = new ArrayList<>();
        for (Map<String, Object> c : Fields.list(d, "counterparties", "data")) {
            String gstin = Fields.requireStr(c, "gstin", where).toUpperCase(Locale.ROOT);
            if (!com.helix.common.validate.ConfigValidator.gstinValid(gstin)) {
                throw new InvalidResponse(where + ".gstin is not a valid GSTIN (shape or check digit)");
            }
            String name = Fields.requireStr(c, "legalName", where);
            String rel = Fields.requireStr(c, "relation", where).toUpperCase(Locale.ROOT);
            if (!PARTY_RELATIONS.contains(rel)) throw new InvalidResponse(where + ".relation must be CUSTOMER or SUPPLIER");
            Double value = Fields.nonNegative(c, "taxableValue", where);
            if (value == null) throw new InvalidResponse(where + ".taxableValue is required");
            String ccy = Fields.currency(c, "currency", where);
            if (ccy == null) throw new InvalidResponse(where + ".currency is required with a taxable value");
            YearMonth from = yearMonth(Fields.requireStr(c, "periodFrom", where), where + ".periodFrom");
            YearMonth to = yearMonth(Fields.requireStr(c, "periodTo", where), where + ".periodTo");
            if (from.isAfter(to)) throw new InvalidResponse(where + ".periodFrom is after periodTo");
            out.add(Fields.compact("gstin", gstin, "legalName", name, "relation", rel, "taxableValue", value,
                    "currency", ccy, "periodFrom", from.toString(), "periodTo", to.toString()));
        }
        out.sort(Comparator.comparing((Map<String, Object> m) -> String.valueOf(m.get("relation")))
                .thenComparing(m -> String.valueOf(m.get("gstin"))));
        return out;
    }

    private static YearMonth yearMonth(String s, String where) {
        try {
            return YearMonth.parse(s.trim());
        } catch (DateTimeParseException e) {
            throw new InvalidResponse(where + " must be yyyy-MM, not '" + s + "'");
        }
    }

    // ---------------------------------------------------------------- Account Aggregator statement

    static final class Aa extends Base {
        @Override
        public Domain domain() {
            return Domain.AA;
        }

        @Override
        void mapData(Map<String, Object> d, Map<String, Object> canon, Map<String, Object> summary, List<String> warnings) {
            String consent = Fields.requireStr(d, "consentHandle", "data");
            String fip = Fields.requireStr(d, "fipName", "data");
            String account = Fields.requireStr(d, "accountRef", "data");
            String ccy = Fields.currency(d, "currency", "data");
            if (ccy == null) throw new InvalidResponse("data.currency is required");
            LocalDate from = Fields.date(d, "periodFrom", "data");
            LocalDate to = Fields.date(d, "periodTo", "data");
            if (from == null || to == null) throw new InvalidResponse("data.periodFrom and data.periodTo are required");
            if (to.isBefore(from)) throw new InvalidResponse("data.periodTo precedes data.periodFrom");
            Map<String, Object> s = Fields.obj(d, "summary");
            if (s == null) throw new InvalidResponse("data.summary is required");
            Double credits = Fields.nonNegative(s, "totalCredits", "data.summary");
            Double debits = Fields.nonNegative(s, "totalDebits", "data.summary");
            Integer inward = Fields.whole(s, "inwardBounces", "data.summary");
            Integer outward = Fields.whole(s, "outwardBounces", "data.summary");
            List<Map<String, Object>> monthly = new ArrayList<>();
            for (Map<String, Object> m : Fields.list(d, "monthly", "data")) {
                monthly.add(Fields.compact("month", Fields.requireStr(m, "month", "data.monthly"),
                        "credits", Fields.nonNegative(m, "credits", "data.monthly"),
                        "debits", Fields.nonNegative(m, "debits", "data.monthly"),
                        "closingBalance", Fields.num(m, "closingBalance", "data.monthly")));
            }
            long months = Math.max(1, java.time.temporal.ChronoUnit.MONTHS.between(from.withDayOfMonth(1),
                    to.withDayOfMonth(1)) + 1);
            canon.putAll(Fields.compact("consentHandle", consent, "fipName", fip, "accountRef", account,
                    "accountType", Fields.str(d, "accountType"), "currency", ccy, "periodFrom", from, "periodTo", to));
            canon.put("summary", Fields.compact("openingBalance", Fields.num(s, "openingBalance", "data.summary"),
                    "closingBalance", Fields.num(s, "closingBalance", "data.summary"), "totalCredits", credits,
                    "totalDebits", debits, "creditCount", Fields.whole(s, "creditCount", "data.summary"),
                    "debitCount", Fields.whole(s, "debitCount", "data.summary"), "inwardBounces", inward,
                    "outwardBounces", outward, "averageBalance", Fields.num(s, "averageBalance", "data.summary")));
            canon.put("monthly", monthly);
            summary.putAll(Fields.compact("fipName", fip, "accountRef", account, "currency", ccy,
                    "periodFrom", from, "periodTo", to, "months", months, "totalCredits", credits, "totalDebits", debits,
                    "inwardBounces", inward, "outwardBounces", outward,
                    "averageBalance", Fields.num(s, "averageBalance", "data.summary")));
            if (credits != null && months > 0) summary.put("annualisedCredits", Math.round(credits / months * 12.0 * 100.0) / 100.0);
            if (inward != null && inward > 0) warnings.add(inward + " inward cheque / ECS bounce(s) in the statement period");
            if (outward != null && outward > 0) warnings.add(outward + " outward bounce(s) in the statement period");
            if (months < 6) warnings.add("the statement covers " + months + " month(s), fewer than six");
        }
    }
}
