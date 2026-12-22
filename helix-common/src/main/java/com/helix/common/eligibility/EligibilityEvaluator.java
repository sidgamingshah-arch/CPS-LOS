package com.helix.common.eligibility;

import com.helix.common.policy.DealSelector;
import com.helix.common.policy.PolicyCondition;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.HexFormat;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.TreeMap;

/**
 * Pure, deterministic evaluation of an application's facts against the ELIGIBILITY_POLICY records
 * (BDB H.1). No I/O, no clock, no model: the same records and facts give the same assessment.
 *
 * <p>Policy selection: the records are tried by {@code priority} (absent = 1000) then record key;
 * the FIRST whose {@code scope} matches the deal is the one evaluated. None matching is
 * {@link Outcome#NO_POLICY} — eligibility then says nothing and blocks nothing.</p>
 *
 * <p>Outcome: any HARD rule FAILED → {@link Outcome#NOT_ELIGIBLE}; else any HARD rule NOT_EVALUATED
 * (its fact not stated) → {@link Outcome#INCOMPLETE}; else any SOFT rule not passed →
 * {@link Outcome#ELIGIBLE_WITH_EXCEPTIONS}; else {@link Outcome#ELIGIBLE}.</p>
 */
public final class EligibilityEvaluator {

    public enum Outcome { ELIGIBLE, ELIGIBLE_WITH_EXCEPTIONS, INCOMPLETE, NOT_ELIGIBLE, NO_POLICY }

    /** One policy record as read from the master: key, version and payload. */
    public record PolicyRecord(String recordKey, Integer version, Map<String, Object> payload) {
    }

    /**
     * One rule's result. {@code subject} is set only on a PERSON rule's result: {@code {individualRef, role}} — the
     * person by reference, never a name, number or date of birth (null for a rule about the deal; a person rule's
     * shortfall row, which is about the role rather than one person, carries {@code {individualRef: null, role}}).
     */
    public record RuleResult(String id, String label, String severity, String fact, String status,
                             Object actual, String detail, String reasonCode, Map<String, Object> subject) {

        public RuleResult(String id, String label, String severity, String fact, String status,
                          Object actual, String detail, String reasonCode) {
            this(id, label, severity, fact, status, actual, detail, reasonCode, null);
        }

        public Map<String, Object> toMap() {
            Map<String, Object> m = new LinkedHashMap<>();
            m.put("id", id);
            m.put("label", label);
            m.put("severity", severity);
            m.put("fact", fact);
            m.put("status", status);
            m.put("actual", actual);
            m.put("detail", detail);
            if (reasonCode != null) m.put("reasonCode", reasonCode);
            if (subject != null) m.put("subject", new LinkedHashMap<>(subject));
            return m;
        }
    }

    /** The assessment: which policy (or none), the outcome, every rule's result and the inputs' fingerprint. */
    public record Assessment(String policyKey, Integer policyVersion, Outcome outcome, List<RuleResult> results,
                             Map<String, Object> inputs, String fingerprint, List<String> skipped) {

        /** DECLINE_REASON codes of the HARD rules that failed (in rule order, de-duplicated). */
        public List<String> declineCodes() {
            List<String> out = new ArrayList<>();
            for (RuleResult r : results) {
                if ("HARD".equals(r.severity()) && "FAIL".equals(r.status()) && r.reasonCode() != null
                        && !out.contains(r.reasonCode())) {
                    out.add(r.reasonCode());
                }
            }
            return out;
        }

        /**
         * The SOFT rules that did not pass — what an override has to address (in rule order, de-duplicated: a person
         * rule failed by several people is ONE exception, its per-person results stay in {@link #results}).
         */
        public List<String> softExceptions() {
            List<String> out = new ArrayList<>();
            for (RuleResult r : results) {
                if ("SOFT".equals(r.severity()) && !"PASS".equals(r.status()) && !out.contains(r.id())) out.add(r.id());
            }
            return out;
        }
    }

    private EligibilityEvaluator() {
    }

    /**
     * Theme P: one person linked to the deal's counterparty, as counterparty-service derives them — the reference, the
     * active roles (UBO / GUARANTOR / KEY_PERSON) and the DERIVED facts ({@link EligibilityPolicySchema#PERSON_FACTS};
     * an unstated fact is absent, never 0 or false).
     */
    public record Person(String individualRef, List<String> roles, Map<String, Object> facts) {
    }

    /**
     * The deal-only evaluation (H.1, unchanged): a PERSON rule is NOT_EVALUATED ("persons not supplied"), never
     * passed — so a HARD person rule reads INCOMPLETE on this path.
     */
    public static Assessment evaluate(List<PolicyRecord> records, DealSelector.Facts deal, Map<String, Object> facts) {
        return evaluate(records, deal, facts, null);
    }

    /**
     * As {@link #evaluate(List, DealSelector.Facts, Map)}, with the deal's linked people (Theme P). Each person in a
     * person rule's role is one result carrying {@code subject}; fewer people than the rule's {@code minPersons}
     * (absent = 1) adds a NOT_EVALUATED result naming the shortfall. The inputs gain {@code person.<ref>.<fact>} keys
     * only for the facts the SELECTED policy's person rules read, so a policy with no person rule has the same
     * results, inputs, fingerprint and outcome whatever people are supplied.
     */
    public static Assessment evaluate(List<PolicyRecord> records, DealSelector.Facts deal, Map<String, Object> facts,
                                      List<Person> persons) {
        Map<String, Object> inputs = new TreeMap<>();
        if (facts != null) facts.forEach((k, v) -> { if (v != null) inputs.put(k, v); });
        List<PolicyRecord> ordered = new ArrayList<>(records == null ? List.of() : records);
        ordered.sort(Comparator.comparingDouble(EligibilityEvaluator::priority)
                .thenComparing(r -> r.recordKey() == null ? "" : r.recordKey()));
        List<String> skipped = new ArrayList<>();
        for (PolicyRecord rec : ordered) {
            Map<String, Object> p = rec.payload();
            if (p == null || Boolean.FALSE.equals(p.get("active"))) continue;
            if (!EligibilityPolicySchema.problems(p, null).isEmpty()) {
                skipped.add(rec.recordKey() + ": invalid payload");
                continue;
            }
            @SuppressWarnings("unchecked")
            Map<String, Object> scope = p.get("scope") instanceof Map<?, ?> s ? (Map<String, Object>) s : Map.of();
            String why = DealSelector.mismatch(scope, deal);
            if (why != null) {
                skipped.add(rec.recordKey() + ": " + why);
                continue;
            }
            List<RuleResult> results = new ArrayList<>();
            Map<String, Object> personInputs = new TreeMap<>();
            for (Object o : (List<?>) p.get("rules")) {
                Map<?, ?> r = (Map<?, ?>) o;
                String rc = r.get("reasonCode") == null || String.valueOf(r.get("reasonCode")).isBlank()
                        ? null : String.valueOf(r.get("reasonCode")).trim().toUpperCase(Locale.ROOT);
                String id = String.valueOf(r.get("id"));
                String label = String.valueOf(r.get("label"));
                String sev = String.valueOf(r.get("severity")).trim().toUpperCase(Locale.ROOT);
                String fact = String.valueOf(r.get("fact")).trim();
                if (EligibilityPolicySchema.isPersonRule(r)) {
                    personResults(r, id, label, sev, fact, rc, persons, results, personInputs);
                    continue;
                }
                PolicyCondition.Outcome oc = PolicyCondition.evaluate(r, inputs);
                results.add(new RuleResult(id, label, sev, fact, oc.status().name(), oc.actual(), oc.detail(), rc));
            }
            inputs.putAll(personInputs);
            Outcome outcome = outcomeOf(results);
            return new Assessment(rec.recordKey(), rec.version(), outcome, results, inputs,
                    fingerprint(rec, inputs), skipped);
        }
        return new Assessment(null, null, Outcome.NO_POLICY, List.of(), inputs, fingerprint(null, inputs), skipped);
    }

    /** A person rule's results: one per person in its role (by reference order), plus any shortfall. */
    private static void personResults(Map<?, ?> r, String id, String label, String sev, String fact, String rc,
                                      List<Person> persons, List<RuleResult> results, Map<String, Object> personInputs) {
        String applies = EligibilityPolicySchema.appliesOf(r);
        if (persons == null) {
            results.add(new RuleResult(id, label, sev, fact, PolicyCondition.Status.NOT_EVALUATED.name(), null,
                    "persons not supplied", rc));
            return;
        }
        Map<String, Person> inRole = new TreeMap<>();
        for (Person person : persons) {
            if (person == null || person.individualRef() == null) continue;
            boolean holds = "ANY_PERSON".equals(applies)
                    || (person.roles() != null && person.roles().contains(applies));
            if (holds) inRole.putIfAbsent(person.individualRef(), person);
        }
        int min = EligibilityPolicySchema.minPersonsOf(r);
        String who = "ANY_PERSON".equals(applies) ? "linked person" : applies;
        // WHO holds the role is an input too: linking or ending a person whose fact is absent changes the results, so it
        // must change the fingerprint, or an override recorded against another set of people would stay current
        // (review F2). Only a policy with person rules gains the key.
        personInputs.put("persons." + applies, String.join(",", inRole.keySet()));
        Map<String, Object> roleOnly = new LinkedHashMap<>();
        roleOnly.put("individualRef", null);
        roleOnly.put("role", applies);
        for (Person person : inRole.values()) {
            Map<String, Object> pf = person.facts() == null ? Map.of() : person.facts();
            PolicyCondition.Outcome oc = PolicyCondition.evaluate(r, pf);
            Object v = pf.get(fact);
            if (v != null) personInputs.put("person." + person.individualRef() + "." + fact, v);
            Map<String, Object> subject = new LinkedHashMap<>();
            subject.put("individualRef", person.individualRef());
            subject.put("role", applies);
            results.add(new RuleResult(id, label, sev, fact, oc.status().name(), oc.actual(), oc.detail(), rc, subject));
        }
        if (inRole.size() < min) {
            String detail = inRole.isEmpty() ? "no " + who + " is linked"
                    : inRole.size() + " " + who + "(s) linked; the rule needs at least " + min;
            results.add(new RuleResult(id, label, sev, fact, PolicyCondition.Status.NOT_EVALUATED.name(), null, detail, rc,
                    roleOnly));
        } else if (inRole.isEmpty()) {
            results.add(new RuleResult(id, label, sev, fact, PolicyCondition.Status.PASS.name(), null,
                    "no " + who + " is linked, and the rule requires none (minPersons 0)", rc, roleOnly));
        }
    }

    static Outcome outcomeOf(List<RuleResult> results) {
        boolean hardFail = false, hardMissing = false, softIssue = false;
        for (RuleResult r : results) {
            boolean hard = "HARD".equals(r.severity());
            if (hard && "FAIL".equals(r.status())) hardFail = true;
            else if (hard && "NOT_EVALUATED".equals(r.status())) hardMissing = true;
            else if (!hard && !"PASS".equals(r.status())) softIssue = true;
        }
        if (hardFail) return Outcome.NOT_ELIGIBLE;
        if (hardMissing) return Outcome.INCOMPLETE;
        if (softIssue) return Outcome.ELIGIBLE_WITH_EXCEPTIONS;
        return Outcome.ELIGIBLE;
    }

    private static double priority(PolicyRecord r) {
        Object p = r.payload() == null ? null : r.payload().get("priority");
        return p instanceof Number n ? n.doubleValue() : 1000d;
    }

    /** SHA-256 over the policy identity and the sorted inputs — the key an override is carried by. */
    public static String fingerprint(PolicyRecord rec, Map<String, Object> sortedInputs) {
        StringBuilder sb = new StringBuilder();
        sb.append(rec == null ? "-" : rec.recordKey()).append('@').append(rec == null ? "-" : rec.version()).append('|');
        for (Map.Entry<String, Object> e : new TreeMap<>(sortedInputs).entrySet()) {
            sb.append(e.getKey()).append('=').append(canonical(e.getValue())).append(';');
        }
        try {
            MessageDigest md = MessageDigest.getInstance("SHA-256");
            return HexFormat.of().formatHex(md.digest(sb.toString().getBytes(StandardCharsets.UTF_8)));
        } catch (java.security.NoSuchAlgorithmException e) {
            throw new IllegalStateException(e);
        }
    }

    private static String canonical(Object v) {
        if (v instanceof Number n) {
            double d = n.doubleValue();
            return d == Math.rint(d) && Math.abs(d) < 1e15 ? String.valueOf((long) d) : String.valueOf(d);
        }
        return String.valueOf(v);
    }
}
