package com.helix.decision.filing;

import com.helix.common.filing.ChargeFilingRulePolicy;
import com.helix.common.web.HumanText;
import org.springframework.stereotype.Component;

import java.time.LocalDate;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.TreeMap;

/**
 * U4 lane a: the governed statutory windows, the ACTIVE {@code CHARGE_FILING_RULE} records, read STRICTLY on every use
 * (an unreadable register throws {@link ChargeFilingReads.Unavailable}: never "not governed") and each re-validated.
 * A record that fails its schema, carries a jurisdiction or shares its key with another ACTIVE record decides nothing
 * and is listed as skipped. A deadline is decided only by exactly ONE matching rule: none is
 * {@code DEADLINE_NOT_GOVERNED}, two or more {@code RULE_AMBIGUOUS} naming them — never the shorter. Never a literal.
 */
@Component
public class ChargeFilingRuleReader {

    public static final String BASIS_RULE = "RULE";
    public static final String BASIS_NOT_GOVERNED = "DEADLINE_NOT_GOVERNED";
    public static final String BASIS_AMBIGUOUS = "RULE_AMBIGUOUS";

    /** One usable rule with its pinned version. */
    public record Rule(ChargeFilingRulePolicy policy, int version) {
    }

    /** The deadline a filing's facts resolve to. {@code dueDate} null unless the basis is RULE. */
    public record Deadline(String basis, LocalDate dueDate, String ruleKey, Integer ruleVersion, String reason) {
    }

    /**
     * A record that decides nothing: its key, why, and its raw payload, so that a filing it SAYS it covers is refused
     * rather than read as not governed (round 2, u4a-outbox-3).
     */
    public record Skipped(String key, String reason, Map<String, Object> raw) {
        public String text() {
            return key + " (" + reason + ")";
        }

        /** Lenient: a field that is absent or not readable counts as covering. */
        public boolean mayCover(String registryKind, String jurisdiction, String filingKind, String legalForm,
                                String collateralType) {
            Map<String, Object> p = raw == null ? Map.of() : raw;
            return same(p.get("registryKind"), registryKind) && same(p.get("filingKind"), filingKind)
                    && listHit(p.get("jurisdictions"), jurisdiction, true)
                    && listHit(p.get("chargorLegalForms"), legalForm, true)
                    && listHit(p.get("collateralTypes"), collateralType, true);
        }

        private static boolean same(Object v, String want) {
            return v == null || want == null || String.valueOf(v).strip().equalsIgnoreCase(want);
        }

        private static boolean listHit(Object v, String want, boolean nonListCovers) {
            if (!(v instanceof java.util.Collection<?> c)) return nonListCovers;
            return c.stream().anyMatch(x -> x != null && want != null && String.valueOf(x).strip().equalsIgnoreCase(want));
        }
    }

    private final ChargeFilingReads reads;

    public ChargeFilingRuleReader(ChargeFilingReads reads) {
        this.reads = reads;
    }

    /** Every usable rule, and in {@code skipped} every record that decides nothing with its reason. */
    public List<Rule> readStrict(List<Skipped> skipped) {
        Map<String, List<ChargeFilingReads.MasterRow>> byKey = new TreeMap<>();
        for (ChargeFilingReads.MasterRow r : reads.masters(ChargeFilingRulePolicy.TYPE)) {
            if (r == null || r.recordKey() == null) continue;
            if (r.status() != null && !"ACTIVE".equals(r.status())) continue;
            byKey.computeIfAbsent(r.recordKey(), k -> new ArrayList<>()).add(r);
        }
        List<Rule> out = new ArrayList<>();
        for (Map.Entry<String, List<ChargeFilingReads.MasterRow>> e : byKey.entrySet()) {
            List<ChargeFilingReads.MasterRow> rows = e.getValue();
            if (rows.size() > 1) {
                for (ChargeFilingReads.MasterRow r : rows) {
                    skipped.add(new Skipped(e.getKey(), rows.size() + " ACTIVE records share the key", r.payload()));
                }
                continue;
            }
            ChargeFilingReads.MasterRow r = rows.get(0);
            if (r.jurisdiction() != null && !r.jurisdiction().isBlank()) {
                skipped.add(new Skipped(e.getKey(), "the record is on jurisdiction " + r.jurisdiction()
                        + "; a filing rule is one global record", r.payload()));
                continue;
            }
            Map<String, Object> payload = r.payload() == null ? Map.of() : r.payload();
            List<String> problems = ChargeFilingRulePolicy.problems(e.getKey(), payload);
            if (!problems.isEmpty()) {
                skipped.add(new Skipped(e.getKey(), "fails its schema: " + String.join("; ", problems), payload));
                continue;
            }
            out.add(new Rule(ChargeFilingRulePolicy.of(e.getKey(), payload), r.version() == null ? 0 : r.version()));
        }
        return out;
    }

    /** The deadline of one filing's facts, among {@code rules}. {@code legalForm} null matches no rule. */
    public static Deadline resolve(List<Rule> rules, String registryKind, String jurisdiction, String filingKind,
                                   String legalForm, String collateralType, LocalDate createdOn) {
        if (legalForm == null || legalForm.isBlank()) {
            return new Deadline(BASIS_NOT_GOVERNED, null, null, null, "the chargor's legal form is not stated");
        }
        List<Rule> hit = new ArrayList<>();
        for (Rule r : rules) {
            if (r.policy().covers(registryKind, jurisdiction, filingKind, legalForm, collateralType)) hit.add(r);
        }
        if (hit.isEmpty()) {
            return new Deadline(BASIS_NOT_GOVERNED, null, null, null, "no ACTIVE CHARGE_FILING_RULE covers a "
                    + filingKind + " filing with the " + registryKind + " in " + jurisdiction + " for a "
                    + legalForm + " chargor and a " + collateralType + " collateral");
        }
        if (hit.size() > 1) {
            List<String> keys = new ArrayList<>();
            for (Rule r : hit) keys.add(r.policy().key() + " v" + r.version());
            return new Deadline(BASIS_AMBIGUOUS, null, null, null, hit.size() + " ACTIVE CHARGE_FILING_RULE records "
                    + "cover this filing (" + HumanText.list(keys) + "); none of them decides the deadline");
        }
        Rule r = hit.get(0);
        return new Deadline(BASIS_RULE, r.policy().dueDate(createdOn), r.policy().key(), r.version(),
                r.policy().daysFromCreation() + " calendar days from the charge's creation date ("
                        + r.policy().source() + ")");
    }
}
