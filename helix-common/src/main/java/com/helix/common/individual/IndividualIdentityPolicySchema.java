package com.helix.common.individual;

import java.util.ArrayList;
import java.util.Collection;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.regex.Pattern;
import java.util.regex.PatternSyntaxException;

/**
 * The {@code INDIVIDUAL_IDENTITY_POLICY} master (Theme P): ONE record, key {@code DEFAULT}, maker-checker like every
 * master. It says which identity documents the individuals register accepts, how each number is normalised, checked
 * and masked, which documents a manual ID&amp;V check may rest on, how long a verification stays valid, and which ID
 * types have an online check through the external-data hub. One schema, run by config-service at submit and approval
 * (400) and by counterparty-service on every read (an invalid record is not governed: nothing is registered on it).
 *
 * <pre>{
 *   "label": "Individuals: identity documents and ID&amp;V",
 *   "idTypes": [ { "code": "CPR", "label": "Bahrain CPR", "pattern": "^[0-9]{9}$", "normalisation": "UPPER_ALNUM",
 *                  "keepLast": 3, "issuingCountry": "BH" } ],
 *   "documentKinds": [ { "code": "ID_CARD", "label": "Identity card (front and back)" } ],
 *   "validForDays": 365,
 *   "onlineChecks": [ { "idType": "CPR", "domain": "BH_EKYC", "identifierKey": "cpr", "matchFact": "matchResult",
 *                       "matchValues": ["MATCH"], "expiryFact": "cardExpiresOn" } ],
 *   "onlineMatchNeedsReview": true,
 *   "illustrative": true
 * }</pre>
 *
 * <p>{@code onlineMatchNeedsReview} must be {@code true}: a registry match is recorded PENDING_REVIEW and a second
 * person verifies it. Letting a match verify on its own is an owner decision this release does not take.</p>
 */
public final class IndividualIdentityPolicySchema {

    public static final String TYPE = "INDIVIDUAL_IDENTITY_POLICY";
    public static final String RECORD_KEY = "DEFAULT";

    /** How a number is normalised before it is checked, indexed and masked (closed). */
    public static final Set<String> NORMALISATIONS = Set.of("UPPER_ALNUM", "UPPER_TRIM");

    private static final Pattern CODE = Pattern.compile("[A-Z][A-Z0-9_]{1,40}");
    private static final Pattern COUNTRY = Pattern.compile("[A-Z]{2}");
    private static final Pattern KEY = Pattern.compile("[A-Za-z][A-Za-z0-9_]{0,60}");

    private IndividualIdentityPolicySchema() {
    }

    /** One accepted identity document type. {@code issuingCountry} null = any ISO 3166 alpha-2 country. */
    public record IdType(String code, String label, Pattern pattern, String normalisation, int keepLast,
                         String issuingCountry) {

        /** The number as it is checked, indexed and masked: any spacing or case gives the same value. */
        public String normalise(String raw) {
            if (raw == null) return null;
            String s = raw.strip().toUpperCase(Locale.ROOT);
            return "UPPER_ALNUM".equals(normalisation) ? s.replaceAll("[^A-Z0-9]", "") : s.replaceAll("\\s+", "");
        }

        /** True when the normalised number has this type's shape. */
        public boolean wellFormed(String normalised) {
            return normalised != null && !normalised.isEmpty() && pattern.matcher(normalised).matches();
        }

        /** The normalised number with all but its last {@code keepLast} characters masked (a short one masked whole). */
        public String mask(String normalised) {
            if (normalised == null) return null;
            int n = normalised.length();
            int keep = n - keepLast >= 4 ? keepLast : 0;
            return "*".repeat(n - keep) + normalised.substring(n - keep);
        }
    }

    /** An online check of one ID type through a governed FACTS domain of the external-data hub. */
    public record OnlineCheck(String idType, String domain, String identifierKey, String matchFact,
                              List<String> matchValues, String expiryFact) {
    }

    /** A document a manual ID&amp;V check may rest on. */
    public record DocumentKind(String code, String label) {
    }

    /**
     * One entry of the optional {@code kycSignOffGate} list (Theme P, week 4): in the jurisdictions it names, a
     * counterparty's CDD / KYC sign-off waits until every person holding one of {@code roles} on it reads VERIFIED and,
     * with {@code requireUboCoverage}, every PERSON UBO node is linked to a person. {@code appliesTo}
     * {@code NEW_COUNTERPARTIES} covers counterparties created on or after {@code effectiveFrom}; {@code ALL} covers
     * every counterparty from that date. A jurisdiction is named by one entry only.
     */
    public record GateEntry(List<String> jurisdictions, String appliesTo, java.time.LocalDate effectiveFrom,
                            List<String> roles, boolean requireUboCoverage, boolean requireScreening) {
    }

    /**
     * The optional {@code screening} block (Theme P week 4): which governed SCREENING domain a person is screened
     * through, the identifier keys the person's name (and optionally nationality) are sent as, and how long a screening
     * counts. Absent = per-person screening is not configured (409). The date of birth is never sent: the hub keeps a
     * masked value's last three characters on its call log, which would hold the day of birth.
     */
    public record Screening(String domain, String nameKey, String nationalityKey, int validForDays) {
    }

    /** One {@code consumerBureau.checks} entry: the ID type a person's bureau report is asked on, through which domain. */
    public record BureauCheck(String idType, String domain, String identifierKey) {
    }

    /**
     * The optional {@code consumerBureau} block (U4 lane e): which governed {@code personFacts} domain a person's bureau
     * report is asked through, per ID type (at most one check per type), the PROCESSING_PURPOSE their consent must be
     * given for, and how long a report counts. Absent = no bureau report is configured (409).
     */
    public record ConsumerBureau(List<BureauCheck> checks, String consentPurpose, int validForDays) {

        public BureauCheck checkFor(String idType) {
            if (idType == null) return null;
            for (BureauCheck c : checks) if (c.idType().equalsIgnoreCase(idType.strip())) return c;
            return null;
        }
    }

    /** A parsed, valid policy. {@code kycSignOffGate} is empty when the record carries none (the gate is OFF). */
    public record Policy(Integer version, Map<String, IdType> idTypes, Map<String, DocumentKind> documentKinds,
                         int validForDays, Map<String, OnlineCheck> onlineChecks, boolean onlineMatchNeedsReview,
                         List<GateEntry> kycSignOffGate, Screening screening, Integer idExpiryDaysBefore,
                         ConsumerBureau consumerBureau) {

        public OnlineCheck onlineCheckFor(String idType) {
            return idType == null ? null : onlineChecks.get(idType.toUpperCase(Locale.ROOT));
        }

        /** The gate entry naming this jurisdiction, or null. */
        public GateEntry gateFor(String jurisdiction) {
            if (jurisdiction == null) return null;
            for (GateEntry g : kycSignOffGate) if (g.jurisdictions().contains(jurisdiction.strip())) return g;
            return null;
        }
    }

    /** The {@code appliesTo} values of a gate entry (closed). */
    public static final List<String> GATE_APPLIES_TO = List.of("NEW_COUNTERPARTIES", "ALL");

    /** The roles a gate entry may name (closed; the individuals register's roles). */
    public static final List<String> GATE_ROLES = List.of("UBO", "GUARANTOR", "KEY_PERSON");

    /** The keys a gate entry may carry (closed: a key nothing enforces is refused, never silently accepted). */
    static final Set<String> GATE_KEYS = Set.of("jurisdictions", "appliesTo", "effectiveFrom", "roles",
            "requireUboCoverage", "requireScreening");

    /** The keys of the {@code screening} block (closed). */
    static final Set<String> SCREENING_KEYS = Set.of("domain", "nameKey", "nationalityKey", "validForDays");

    /** The keys of the {@code consumerBureau} block and of one of its checks (closed). */
    static final Set<String> BUREAU_KEYS = Set.of("checks", "consentPurpose", "validForDays");
    static final Set<String> BUREAU_CHECK_KEYS = Set.of("idType", "domain", "identifierKey");

    /** The keys of the {@code idExpiryReminders} block (closed). */
    static final Set<String> REMINDER_KEYS = Set.of("daysBefore");

    private static final Pattern JURISDICTION = Pattern.compile("[A-Z0-9][A-Z0-9_-]{1,30}");

    /** Problems of one payload (empty = valid). */
    public static List<String> problems(String recordKey, Map<String, Object> payload) {
        List<String> out = new ArrayList<>();
        if (recordKey != null && !RECORD_KEY.equals(recordKey)) out.add("the record key is " + RECORD_KEY);
        if (payload == null) {
            out.add("payload is required");
            return out;
        }
        if (str(payload.get("label")).isEmpty()) out.add("label is required");
        Set<String> types = new HashSet<>();
        if (!(payload.get("idTypes") instanceof List<?> ids) || ids.isEmpty()) {
            out.add("idTypes must be a non-empty list");
        } else {
            for (int i = 0; i < ids.size(); i++) {
                String path = "idTypes[" + i + "]";
                if (!(ids.get(i) instanceof Map<?, ?> t)) {
                    out.add(path + " must be an object");
                    continue;
                }
                String code = str(t.get("code"));
                if (!CODE.matcher(code).matches()) out.add(path + ".code is an upper-case code");
                else if (!types.add(code)) out.add(path + ".code '" + code + "' is listed twice");
                if (str(t.get("label")).isEmpty()) out.add(path + ".label is required");
                String pat = str(t.get("pattern"));
                if (pat.isEmpty()) out.add(path + ".pattern is required (the shape a number must have)");
                else {
                    try {
                        Pattern.compile(pat);
                    } catch (PatternSyntaxException e) {
                        out.add(path + ".pattern does not compile");
                    }
                }
                if (!NORMALISATIONS.contains(str(t.get("normalisation")))) {
                    out.add(path + ".normalisation must be one of " + String.join(", ", new java.util.TreeSet<>(NORMALISATIONS)));
                }
                Object kl = t.get("keepLast");
                if (!(kl instanceof Number n) || n.doubleValue() != Math.rint(n.doubleValue()) || n.intValue() < 0 || n.intValue() > 6) {
                    out.add(path + ".keepLast is a whole number from 0 to 6");
                }
                Object ic = t.get("issuingCountry");
                if (ic != null && !str(ic).isEmpty() && !COUNTRY.matcher(str(ic)).matches()) {
                    out.add(path + ".issuingCountry is an ISO 3166 alpha-2 code (two capital letters) or absent");
                }
            }
        }
        if (!(payload.get("documentKinds") instanceof List<?> kinds) || kinds.isEmpty()) {
            out.add("documentKinds must be a non-empty list");
        } else {
            Set<String> seen = new HashSet<>();
            for (int i = 0; i < kinds.size(); i++) {
                String path = "documentKinds[" + i + "]";
                if (!(kinds.get(i) instanceof Map<?, ?> k)) {
                    out.add(path + " must be an object");
                    continue;
                }
                String code = str(k.get("code"));
                if (!CODE.matcher(code).matches()) out.add(path + ".code is an upper-case code");
                else if (!seen.add(code)) out.add(path + ".code '" + code + "' is listed twice");
                if (str(k.get("label")).isEmpty()) out.add(path + ".label is required");
            }
        }
        Object vfd = payload.get("validForDays");
        if (!(vfd instanceof Number n) || n.doubleValue() != Math.rint(n.doubleValue()) || n.intValue() < 1 || n.intValue() > 3650) {
            out.add("validForDays is a whole number of days from 1 to 3650");
        }
        Object checks = payload.get("onlineChecks");
        if (checks != null) {
            if (!(checks instanceof List<?> cl)) out.add("onlineChecks must be a list");
            else {
                Set<String> mapped = new HashSet<>();
                for (int i = 0; i < cl.size(); i++) {
                    String path = "onlineChecks[" + i + "]";
                    if (!(cl.get(i) instanceof Map<?, ?> c)) {
                        out.add(path + " must be an object");
                        continue;
                    }
                    String t = str(c.get("idType"));
                    if (!types.contains(t)) out.add(path + ".idType '" + t + "' is not one of the idTypes");
                    else if (!mapped.add(t)) out.add(path + ".idType '" + t + "' has two online checks");
                    if (!CODE.matcher(str(c.get("domain"))).matches()) out.add(path + ".domain is an EXTERNAL_DATA_DOMAIN code");
                    if (!KEY.matcher(str(c.get("identifierKey"))).matches()) out.add(path + ".identifierKey is the domain's identifier key");
                    if (!KEY.matcher(str(c.get("matchFact"))).matches()) out.add(path + ".matchFact is a fact key of the domain");
                    if (!(c.get("matchValues") instanceof Collection<?> mv) || mv.isEmpty()
                            || mv.stream().anyMatch(v -> str(v).isEmpty())) {
                        out.add(path + ".matchValues must list the fact values that mean a match");
                    }
                    Object ef = c.get("expiryFact");
                    if (ef != null && !str(ef).isEmpty() && !KEY.matcher(str(ef)).matches()) {
                        out.add(path + ".expiryFact is a fact key of the domain or absent");
                    }
                }
            }
        }
        gateProblems(payload.get("kycSignOffGate"), out);
        screeningProblems(payload.get("screening"), out);
        reminderProblems(payload.get("idExpiryReminders"), out);
        bureauProblems(payload.get("consumerBureau"), types, out);
        if (payload.get("kycSignOffGate") instanceof List<?> gl && payload.get("screening") == null) {
            for (int i = 0; i < gl.size(); i++) {
                if (gl.get(i) instanceof Map<?, ?> g && Boolean.TRUE.equals(g.get("requireScreening"))) {
                    out.add("kycSignOffGate[" + i + "].requireScreening needs the policy's screening block (which domain a "
                            + "person is screened through)");
                }
            }
        }
        if (!Boolean.TRUE.equals(payload.get("onlineMatchNeedsReview"))) {
            out.add("onlineMatchNeedsReview must be true: a registry match is recorded for a second person's review "
                    + "(a match verifying on its own is an owner decision not taken in this release)");
        }
        return out;
    }

    /** The {@code kycSignOffGate} list's problems (absent = no gate, valid). */
    private static void gateProblems(Object raw, List<String> out) {
        if (raw == null) return;
        if (!(raw instanceof List<?> entries)) {
            out.add("kycSignOffGate must be a list of entries");
            return;
        }
        Set<String> named = new HashSet<>();
        for (int i = 0; i < entries.size(); i++) {
            String path = "kycSignOffGate[" + i + "]";
            if (!(entries.get(i) instanceof Map<?, ?> g)) {
                out.add(path + " must be an object");
                continue;
            }
            for (Object k : g.keySet()) {
                if (!GATE_KEYS.contains(String.valueOf(k))) {
                    out.add(path + "." + k + " is not a key of a gate entry (" + String.join(", ", new java.util.TreeSet<>(GATE_KEYS)) + ")");
                }
            }
            if (!(g.get("jurisdictions") instanceof List<?> js) || js.isEmpty()) {
                out.add(path + ".jurisdictions is required: a non-empty list of jurisdiction codes");
            } else {
                for (Object j : js) {
                    String code = str(j);
                    if (!JURISDICTION.matcher(code).matches()) out.add(path + ".jurisdictions holds '" + code + "', not a jurisdiction code");
                    else if (!named.add(code)) out.add(path + ".jurisdictions names " + code + ", which another entry (or this one) already names");
                }
            }
            if (g.get("appliesTo") == null) out.add(path + ".appliesTo is required (" + String.join(" or ", GATE_APPLIES_TO) + ")");
            else if (!GATE_APPLIES_TO.contains(str(g.get("appliesTo")))) {
                out.add(path + ".appliesTo must be " + String.join(" or ", GATE_APPLIES_TO));
            }
            if (g.get("effectiveFrom") == null) out.add(path + ".effectiveFrom is required (an ISO date, YYYY-MM-DD)");
            else {
                try {
                    java.time.LocalDate.parse(str(g.get("effectiveFrom")));
                } catch (java.time.format.DateTimeParseException e) {
                    out.add(path + ".effectiveFrom must be an ISO date (YYYY-MM-DD)");
                }
            }
            if (!(g.get("roles") instanceof List<?> rs) || rs.isEmpty()) {
                out.add(path + ".roles is required: a non-empty list from " + String.join(", ", GATE_ROLES));
            } else {
                Set<String> seen = new HashSet<>();
                for (Object r : rs) {
                    String role = str(r);
                    if (!GATE_ROLES.contains(role)) out.add(path + ".roles holds '" + role + "', not one of " + String.join(", ", GATE_ROLES));
                    else if (!seen.add(role)) out.add(path + ".roles lists " + role + " twice");
                }
            }
            if (!(g.get("requireUboCoverage") instanceof Boolean)) {
                out.add(path + ".requireUboCoverage is required (true or false)");
            }
            if (g.containsKey("requireScreening") && !(g.get("requireScreening") instanceof Boolean)) {
                out.add(path + ".requireScreening must be true or false (absent = false)");
            }
        }
    }

    /** The {@code screening} block's problems (absent = not configured, valid). */
    private static void screeningProblems(Object raw, List<String> out) {
        if (raw == null) return;
        if (!(raw instanceof Map<?, ?> m)) {
            out.add("screening must be an object {domain, nameKey, nationalityKey?, validForDays}");
            return;
        }
        for (Object k : m.keySet()) {
            if (!SCREENING_KEYS.contains(String.valueOf(k))) {
                out.add("screening." + k + " is not a key of the screening block (" + String.join(", ", new java.util.TreeSet<>(SCREENING_KEYS)) + ")");
            }
        }
        if (!CODE.matcher(str(m.get("domain"))).matches()) out.add("screening.domain is required: an EXTERNAL_DATA_DOMAIN code");
        if (!KEY.matcher(str(m.get("nameKey"))).matches()) out.add("screening.nameKey is required: the identifier key the name is sent as");
        if (m.get("nationalityKey") != null && !KEY.matcher(str(m.get("nationalityKey"))).matches()) {
            out.add("screening.nationalityKey must be an identifier key");
        }
        if (m.get("nationalityKey") != null && str(m.get("nationalityKey")).equals(str(m.get("nameKey")))) {
            out.add("screening.nationalityKey must differ from screening.nameKey");
        }
        if (!(m.get("validForDays") instanceof Number n) || n.doubleValue() != Math.floor(n.doubleValue())
                || n.intValue() < 1 || n.intValue() > 3650) {
            out.add("screening.validForDays is required: a whole number of days from 1 to 3650");
        }
    }

    /** The {@code consumerBureau} block's problems (absent = not configured, valid); {@code types} the declared ID types. */
    private static void bureauProblems(Object raw, Set<String> types, List<String> out) {
        if (raw == null) return;
        if (!(raw instanceof Map<?, ?> m)) {
            out.add("consumerBureau must be an object {checks, consentPurpose, validForDays}");
            return;
        }
        for (Object k : m.keySet()) {
            if (!BUREAU_KEYS.contains(String.valueOf(k))) {
                out.add("consumerBureau." + k + " is not a key of the consumerBureau block ("
                        + String.join(", ", new java.util.TreeSet<>(BUREAU_KEYS)) + ")");
            }
        }
        if (!(m.get("checks") instanceof List<?> cl) || cl.isEmpty()) {
            out.add("consumerBureau.checks must be a non-empty list of {idType, domain, identifierKey}");
        } else {
            Set<String> seen = new HashSet<>();
            for (int i = 0; i < cl.size(); i++) {
                String path = "consumerBureau.checks[" + i + "]";
                if (!(cl.get(i) instanceof Map<?, ?> c)) {
                    out.add(path + " must be an object {idType, domain, identifierKey}");
                    continue;
                }
                for (Object k : c.keySet()) {
                    if (!BUREAU_CHECK_KEYS.contains(String.valueOf(k))) {
                        out.add(path + "." + k + " is not a key of a bureau check ("
                                + String.join(", ", new java.util.TreeSet<>(BUREAU_CHECK_KEYS)) + ")");
                    }
                }
                String t = str(c.get("idType"));
                if (!types.contains(t)) out.add(path + ".idType must be one of the policy's idTypes");
                else if (!seen.add(t)) out.add(path + ".idType " + t + " has a check already (at most one per ID type)");
                if (!CODE.matcher(str(c.get("domain"))).matches()) out.add(path + ".domain is required: an EXTERNAL_DATA_DOMAIN code");
                String ik = str(c.get("identifierKey"));
                if (!KEY.matcher(ik).matches()) out.add(path + ".identifierKey is required: the identifier key the ID is sent as");
                else if (ik.equalsIgnoreCase("dob") || ik.toLowerCase(Locale.ROOT).contains("birth")) {
                    out.add(path + ".identifierKey cannot be a date of birth: it is never sent");
                }
            }
        }
        if (!CODE.matcher(str(m.get("consentPurpose"))).matches()) {
            out.add("consumerBureau.consentPurpose is required: the PROCESSING_PURPOSE the person's consent is given for");
        }
        if (!(m.get("validForDays") instanceof Number n) || n.doubleValue() != Math.floor(n.doubleValue())
                || n.intValue() < 1 || n.intValue() > 3650) {
            out.add("consumerBureau.validForDays is required: a whole number of days from 1 to 3650");
        }
    }

    /** The consumerBureau block of a payload {@link #problems} found valid, or null. */
    static ConsumerBureau consumerBureau(Object raw) {
        if (!(raw instanceof Map<?, ?> m)) return null;
        List<BureauCheck> checks = new ArrayList<>();
        for (Object o : (List<?>) m.get("checks")) {
            Map<?, ?> c = (Map<?, ?>) o;
            checks.add(new BureauCheck(str(c.get("idType")), str(c.get("domain")), str(c.get("identifierKey"))));
        }
        return new ConsumerBureau(List.copyOf(checks), str(m.get("consentPurpose")), ((Number) m.get("validForDays")).intValue());
    }

    /** The bureau checks of a payload as parsed records (for the domain cross-check); empty when absent or invalid. */
    public static List<BureauCheck> bureauChecks(Map<String, Object> payload) {
        List<BureauCheck> out = new ArrayList<>();
        if (payload == null || !(payload.get("consumerBureau") instanceof Map<?, ?> m) || !(m.get("checks") instanceof List<?> cl)) {
            return out;
        }
        for (Object o : cl) {
            if (o instanceof Map<?, ?> c) out.add(new BureauCheck(str(c.get("idType")), str(c.get("domain")), str(c.get("identifierKey"))));
        }
        return out;
    }

    /** The {@code idExpiryReminders} block's problems (absent = no reminders, valid). */
    private static void reminderProblems(Object raw, List<String> out) {
        if (raw == null) return;
        if (!(raw instanceof Map<?, ?> m)) {
            out.add("idExpiryReminders must be an object {daysBefore}");
            return;
        }
        for (Object k : m.keySet()) {
            if (!REMINDER_KEYS.contains(String.valueOf(k))) out.add("idExpiryReminders." + k + " is not a key (daysBefore)");
        }
        if (!(m.get("daysBefore") instanceof Number n) || n.doubleValue() != Math.floor(n.doubleValue())
                || n.intValue() < 1 || n.intValue() > 365) {
            out.add("idExpiryReminders.daysBefore is required: a whole number of days from 1 to 365");
        }
    }

    /** The screening block of a payload {@link #problems} found valid, or null. */
    static Screening screening(Object raw) {
        if (!(raw instanceof Map<?, ?> m)) return null;
        String nat = str(m.get("nationalityKey"));
        return new Screening(str(m.get("domain")), str(m.get("nameKey")), nat.isEmpty() ? null : nat,
                ((Number) m.get("validForDays")).intValue());
    }

    /** The gate entries of a payload {@link #problems} found valid (empty when absent). */
    static List<GateEntry> gateEntries(Object raw) {
        List<GateEntry> out = new ArrayList<>();
        if (!(raw instanceof List<?> entries)) return out;
        for (Object o : entries) {
            Map<?, ?> g = (Map<?, ?>) o;
            List<String> js = new ArrayList<>();
            for (Object j : (List<?>) g.get("jurisdictions")) js.add(str(j));
            List<String> rs = new ArrayList<>();
            for (Object r : (List<?>) g.get("roles")) rs.add(str(r));
            out.add(new GateEntry(List.copyOf(js), str(g.get("appliesTo")), java.time.LocalDate.parse(str(g.get("effectiveFrom"))),
                    List.copyOf(rs), Boolean.TRUE.equals(g.get("requireUboCoverage")),
                    Boolean.TRUE.equals(g.get("requireScreening"))));
        }
        return List.copyOf(out);
    }

    /** The online mappings of a payload as parsed records (for the domain cross-check); empty when absent. */
    public static List<OnlineCheck> onlineChecks(Map<String, Object> payload) {
        List<OnlineCheck> out = new ArrayList<>();
        if (payload == null || !(payload.get("onlineChecks") instanceof List<?> cl)) return out;
        for (Object o : cl) {
            if (!(o instanceof Map<?, ?> c)) continue;
            List<String> mv = new ArrayList<>();
            if (c.get("matchValues") instanceof Collection<?> vs) for (Object v : vs) mv.add(str(v));
            String ef = str(c.get("expiryFact"));
            out.add(new OnlineCheck(str(c.get("idType")), str(c.get("domain")), str(c.get("identifierKey")),
                    str(c.get("matchFact")), List.copyOf(mv), ef.isEmpty() ? null : ef));
        }
        return out;
    }

    /** Parses a payload {@link #problems} found valid. */
    public static Policy parse(Integer version, Map<String, Object> payload) {
        Map<String, IdType> ids = new LinkedHashMap<>();
        for (Object o : (List<?>) payload.get("idTypes")) {
            Map<?, ?> t = (Map<?, ?>) o;
            String ic = str(t.get("issuingCountry"));
            ids.put(str(t.get("code")), new IdType(str(t.get("code")), str(t.get("label")), Pattern.compile(str(t.get("pattern"))),
                    str(t.get("normalisation")), ((Number) t.get("keepLast")).intValue(), ic.isEmpty() ? null : ic));
        }
        Map<String, DocumentKind> kinds = new LinkedHashMap<>();
        for (Object o : (List<?>) payload.get("documentKinds")) {
            Map<?, ?> k = (Map<?, ?>) o;
            kinds.put(str(k.get("code")), new DocumentKind(str(k.get("code")), str(k.get("label"))));
        }
        Map<String, OnlineCheck> checks = new LinkedHashMap<>();
        for (OnlineCheck c : onlineChecks(payload)) checks.put(c.idType(), c);
        return new Policy(version, ids, kinds, ((Number) payload.get("validForDays")).intValue(), checks,
                Boolean.TRUE.equals(payload.get("onlineMatchNeedsReview")), gateEntries(payload.get("kycSignOffGate")),
                screening(payload.get("screening")),
                payload.get("idExpiryReminders") instanceof Map<?, ?> rm && rm.get("daysBefore") instanceof Number d
                        ? d.intValue() : null,
                consumerBureau(payload.get("consumerBureau")));
    }

    /** The shipped ILLUSTRATIVE policy (config-service's IndividualsSeeder). */
    public static Map<String, Object> seed() {
        Map<String, Object> p = new LinkedHashMap<>();
        p.put("label", "Individuals: identity documents and ID&V (illustrative)");
        List<Object> ids = new ArrayList<>();
        // U1a: a neutral order — PASSPORT first, then the national IDs by issuing country (AE, BH, IN).
        ids.add(idType("PASSPORT", "Passport", "^[A-Z0-9]{6,9}$", 3, null));
        ids.add(idType("EMIRATES_ID", "Emirates ID", "^784[0-9]{12}$", 4, "AE"));
        ids.add(idType("CPR", "Bahrain CPR (personal number)", "^[0-9]{9}$", 3, "BH"));
        ids.add(idType("PAN", "Permanent Account Number (India)", "^[A-Z]{5}[0-9]{4}[A-Z]$", 4, "IN"));
        p.put("idTypes", ids);
        List<Object> kinds = new ArrayList<>();
        kinds.add(map("code", "ID_CARD", "label", "Identity card (front and back)"));
        kinds.add(map("code", "PASSPORT_BIO_PAGE", "label", "Passport biographic page"));
        kinds.add(map("code", "TAX_ID_CARD", "label", "Tax identity card"));
        p.put("documentKinds", kinds);
        p.put("validForDays", 365);
        List<Object> checks = new ArrayList<>();
        checks.add(map("idType", "CPR", "domain", "BH_EKYC", "identifierKey", "cpr", "matchFact", "matchResult",
                "matchValues", new ArrayList<>(List.of("MATCH")), "expiryFact", "cardExpiresOn"));
        p.put("onlineChecks", checks);
        p.put("onlineMatchNeedsReview", true);
        p.put("illustrative", true);
        p.put("note", "Shipped ILLUSTRATIVE (Theme P). The bank supplies its accepted ID types, their patterns and its "
                + "eKYC provider; AADHAAR is not listed (the law limits storing it, an owner question).");
        return p;
    }

    private static Map<String, Object> idType(String code, String label, String pattern, int keepLast, String country) {
        Map<String, Object> m = map("code", code, "label", label, "pattern", pattern, "normalisation", "UPPER_ALNUM",
                "keepLast", keepLast);
        if (country != null) m.put("issuingCountry", country);
        return m;
    }

    private static Map<String, Object> map(Object... kv) {
        Map<String, Object> m = new LinkedHashMap<>();
        for (int i = 0; i < kv.length; i += 2) m.put((String) kv[i], kv[i + 1]);
        return m;
    }

    private static String str(Object o) {
        return o == null ? "" : String.valueOf(o).trim();
    }
}
