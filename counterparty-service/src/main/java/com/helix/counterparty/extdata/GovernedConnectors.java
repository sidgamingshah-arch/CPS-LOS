package com.helix.counterparty.extdata;

import com.helix.common.ingest.ExternalData;
import com.helix.common.ingest.ExternalData.Fields;
import com.helix.common.ingest.ExternalData.InvalidResponse;
import com.helix.common.ingest.ExternalData.Landing;
import com.helix.common.ingest.ExternalDataDomains;
import com.helix.common.ingest.Ingestion.Provenance;

import java.time.LocalDate;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;

/**
 * The landing connector of a governed domain (Theme U). A D3 domain lands through its own built-in connector
 * ({@link CounterpartyDomainConnectors}), unchanged. A domain added as configuration lands through one of two
 * governed connectors, never through code written for it:
 *
 * <ul>
 *   <li>{@code FACTS} — the domain record's {@code facts} list names each value, the dotted path it is read from in the
 *       provider's {@code data}, its type and whether it is required. A required fact absent (or of the wrong type)
 *       makes the answer unusable (the next provider in the governed order is tried); an optional one absent is a
 *       warning and is NOT written as 0. Values are kept verbatim: nothing is converted, rounded or derived.</li>
 *   <li>{@code SCREENING} — a real-time sanctions screening answer: {@code data.screenedName} and {@code data.matches}
 *       (a list, empty = screened and no match). Its hits land through the EXISTING screening connector
 *       ({@code ScreeningIngestionService}) as OPEN hits a named person disposes; NO_RECORD is not a screening answer
 *       (a provider must state its matches), so it is unusable — never read as a clean result.</li>
 * </ul>
 *
 * Both check the same envelope the D3 connectors check: the response contract, the domain, FOUND / NO_RECORD, a FOUND
 * answer's data object and an ISO asOf.
 */
final class GovernedConnectors {

    private GovernedConnectors() {
    }

    /** Maps one provider answer onto a landing (an unusable answer throws {@link InvalidResponse}). */
    interface LandingConnector {
        Landing map(Map<String, Object> raw, Provenance provenance);
    }

    /** The connector a counterparty-owned governed domain lands through, or null when it lands elsewhere. */
    static LandingConnector forSpec(ExternalDataDomains.Spec spec) {
        if (spec.owner() != ExternalData.Owner.COUNTERPARTY) return null;
        if (ExternalDataDomains.FACTS.equals(spec.connector())) return new FactsConnector(spec);
        if (ExternalDataDomains.SCREENING.equals(spec.connector())) return new ScreeningAnswerConnector(spec);
        ExternalData.DomainConnector builtIn = CounterpartyDomainConnectors.forDomain(spec.builtIn());
        return builtIn == null ? null : builtIn::map;
    }

    /** The envelope rules every connector applies (the D3 Base rules, for a domain code). */
    static List<String> envelope(Map<String, Object> raw, String code) {
        if (raw == null) throw new InvalidResponse("the provider answered an empty body");
        List<String> w = new ArrayList<>();
        String contract = Fields.str(raw, "contract");
        if (contract == null) {
            w.add("the answer names no contract; read as " + ExternalData.RESPONSE_CONTRACT);
        } else if (!ExternalData.RESPONSE_CONTRACT.equals(contract)) {
            throw new InvalidResponse("the answer speaks contract '" + contract + "', not " + ExternalData.RESPONSE_CONTRACT);
        }
        String d = Fields.str(raw, "domain");
        if (d != null && !d.trim().toUpperCase(Locale.ROOT).equals(code)) {
            throw new InvalidResponse("the answer is for domain " + d + ", not " + code);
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

    /** Reads a dotted path in a provider's data; null when any step is absent. */
    static Object at(Map<String, Object> data, String path) {
        Object cur = data;
        for (String step : path.split("\\.")) {
            if (!(cur instanceof Map<?, ?> m)) return null;
            cur = m.get(step);
        }
        return cur;
    }

    // ---------------------------------------------------------------- FACTS

    static final class FactsConnector implements LandingConnector {
        private final ExternalDataDomains.Spec spec;

        FactsConnector(ExternalDataDomains.Spec spec) {
            this.spec = spec;
        }

        @Override
        public Landing map(Map<String, Object> raw, Provenance provenance) {
            List<String> warnings = new ArrayList<>(envelope(raw, spec.code()));
            String status = Fields.str(raw, "status");
            String ref = Fields.str(raw, "providerReference");
            LocalDate asOf = Fields.date(raw, "asOf", "answer");
            if (ExternalData.NO_RECORD.equals(status)) {
                Map<String, Object> summary = new LinkedHashMap<>();
                summary.put("stated", "the provider states it holds no record for this subject");
                return new Landing(null, status, ref, asOf, Map.of(), summary, warnings);
            }
            Map<String, Object> data = Fields.obj(raw, "data");
            Map<String, Object> facts = new LinkedHashMap<>();
            for (ExternalDataDomains.Fact f : spec.facts()) {
                Object v = at(data, f.path());
                String where = "data." + f.path();
                if (v == null || (v instanceof String s && s.isBlank())) {
                    if (f.required()) throw new InvalidResponse(where + " (" + f.key() + ") is required by the "
                            + spec.code() + " domain's governed facts");
                    warnings.add(where + " (" + f.key() + ") was not stated; it is absent, never 0");
                    continue;
                }
                facts.put(f.key(), typed(f, v, where));
            }
            return new Landing(null, status, ref, asOf, facts, new LinkedHashMap<>(facts), warnings);
        }

        private static Object typed(ExternalDataDomains.Fact f, Object v, String where) {
            switch (f.type()) {
                case "NUMBER" -> {
                    if (v instanceof Number n) {
                        double d = n.doubleValue();
                        if (Double.isNaN(d) || Double.isInfinite(d)) throw new InvalidResponse(where + " must be a finite number");
                        return n;
                    }
                    try {
                        return Double.parseDouble(String.valueOf(v).trim());
                    } catch (NumberFormatException e) {
                        throw new InvalidResponse(where + " (" + f.key() + ") must be a number, not '" + v + "'");
                    }
                }
                case "BOOLEAN" -> {
                    if (v instanceof Boolean b) return b;
                    String s = String.valueOf(v).trim().toLowerCase(Locale.ROOT);
                    if (s.equals("true") || s.equals("false")) return Boolean.parseBoolean(s);
                    throw new InvalidResponse(where + " (" + f.key() + ") must be true or false, not '" + v + "'");
                }
                case "DATE" -> {
                    String s = String.valueOf(v).trim();
                    try {
                        return LocalDate.parse(s.length() > 10 ? s.substring(0, 10) : s).toString();
                    } catch (Exception e) {
                        throw new InvalidResponse(where + " (" + f.key() + ") must be an ISO date (yyyy-MM-dd), not '" + s + "'");
                    }
                }
                default -> {
                    if (v instanceof Map<?, ?> || v instanceof List<?>) {
                        throw new InvalidResponse(where + " (" + f.key() + ") must be text, not a structure");
                    }
                    String s = String.valueOf(v);
                    return s.length() > 500 ? s.substring(0, 500) : s;
                }
            }
        }
    }

    // ---------------------------------------------------------------- SCREENING (real time)

    static final class ScreeningAnswerConnector implements LandingConnector {
        private final ExternalDataDomains.Spec spec;

        ScreeningAnswerConnector(ExternalDataDomains.Spec spec) {
            this.spec = spec;
        }

        @Override
        public Landing map(Map<String, Object> raw, Provenance provenance) {
            List<String> warnings = new ArrayList<>(envelope(raw, spec.code()));
            String status = Fields.str(raw, "status");
            if (!ExternalData.FOUND.equals(status)) {
                throw new InvalidResponse("a screening answer must be FOUND and state its matches (an empty list when "
                        + "nothing matched); NO_RECORD is not a screening result");
            }
            String ref = Fields.requireStr(raw, "providerReference", "answer");
            LocalDate asOf = Fields.date(raw, "asOf", "answer");
            Map<String, Object> data = Fields.obj(raw, "data");
            String screenedName = Fields.requireStr(data, "screenedName", "data");
            if (!(data.get("matches") instanceof List<?>)) {
                throw new InvalidResponse("data.matches must be stated as a list (empty when nothing matched)");
            }
            List<Map<String, Object>> matches = Fields.list(data, "matches", "data");
            List<Map<String, Object>> hits = new ArrayList<>();
            int i = 0;
            for (Map<String, Object> m : matches) {
                String where = "data.matches[" + i++ + "]";
                String list = Fields.requireStr(m, "list", where);
                String name = Fields.requireStr(m, "name", where);
                Double score = Fields.num(m, "score", where);
                if (score == null) throw new InvalidResponse(where + ".score is required");
                String risk = Fields.str(m, "risk");
                List<String> fields = new ArrayList<>();
                if (m.get("fields") instanceof List<?> fl) for (Object o : fl) if (o != null) fields.add(String.valueOf(o));
                Map<String, Object> h = new LinkedHashMap<>();
                h.put("list", list);
                h.put("name", name);
                h.put("score", score);
                h.put("risk", risk);
                h.put("fields", fields);
                hits.add(h);
            }
            Map<String, Object> canon = new LinkedHashMap<>();
            canon.put("screenedName", screenedName);
            canon.put("matches", hits);
            Map<String, Object> summary = new LinkedHashMap<>();
            summary.put("screenedName", screenedName);
            summary.put("matches", hits.size());
            summary.put("result", hits.isEmpty() ? "NO_MATCH" : "POTENTIAL_MATCH");
            return new Landing(null, status, ref, asOf, canon, summary, warnings);
        }
    }
}
