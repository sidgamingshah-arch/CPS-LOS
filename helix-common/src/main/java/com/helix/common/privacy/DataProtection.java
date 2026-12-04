package com.helix.common.privacy;

import java.time.Instant;
import java.time.LocalDate;
import java.time.LocalDateTime;
import java.time.OffsetDateTime;
import java.time.ZoneOffset;
import java.util.Collection;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;

/**
 * The data-protection vocabulary (G3, the Digital Personal Data Protection Act 2023): four governed masters in
 * config-service, maker-checker like every master, with ONE payload rule each ({@link #validate}) that config-service's
 * gate runs at submit and again at approval.
 *
 * <ul>
 *   <li>{@value #PURPOSE} (record key = purpose code): {@code {label, description, dataCategories[], lawfulBasis
 *       (CONSENT | LEGITIMATE_USE | LEGAL_OBLIGATION), consentRequired, active}} — why personal data is processed, per
 *       data category (purpose limitation). Named {@code PROCESSING_PURPOSE} because {@code CODE_VALUE/PURPOSE} is
 *       already the facility-purpose code list.</li>
 *   <li>{@value #CONSENT} (record key = consent id): {@code {subjectRef, subjectName, subjectType, counterpartyRef?,
 *       purpose, dataCategories[], givenAt, withdrawnAt?, evidence {kind, reference}, noticeVersion?}} — who gave
 *       consent, for which purpose, when, when withdrawn, and the evidence. A withdrawal is a new version of the
 *       record (maker-checker), never an edit in place.</li>
 *   <li>{@value #RETENTION} (record key = data category): {@code {dataCategory, label, retainForDays, clockStartsAt,
 *       action (ARCHIVE | ANONYMISE | DELETE), obligation {basis, minimumRetentionDays}?, illustrative, active}} — how
 *       long a category is kept once its clock starts, what happens then, and the legal / regulatory retention
 *       obligation that makes an erasure inside it a refusal.</li>
 *   <li>{@value #LEGAL_HOLD} (record key = hold id): {@code {scope (CATEGORY | SUBJECT), dataCategory?, subjectRef?,
 *       matter, reason, placedOn, releasedOn?, active}} — overrides every retention action and every erasure it
 *       covers until released.</li>
 * </ul>
 * <p>Nothing here changes a figure of record, and the audit trail is never in scope: it is append-only.</p>
 */
public final class DataProtection {

    public static final String PURPOSE = "PROCESSING_PURPOSE";
    public static final String CONSENT = "CONSENT_RECORD";
    public static final String RETENTION = "RETENTION_RULE";
    public static final String LEGAL_HOLD = "LEGAL_HOLD";
    public static final List<String> MASTER_TYPES = List.of(PURPOSE, CONSENT, RETENTION, LEGAL_HOLD);

    public static final Set<String> ACTIONS = Set.of("ARCHIVE", "ANONYMISE", "DELETE");
    public static final Set<String> LAWFUL_BASES = Set.of("CONSENT", "LEGITIMATE_USE", "LEGAL_OBLIGATION");
    public static final Set<String> EVIDENCE_KINDS = Set.of("SIGNED_FORM", "ELECTRONIC", "RECORDED_CALL", "EMAIL",
            "PORTAL_CHECKBOX");
    public static final Set<String> SUBJECT_TYPES = Set.of("INDIVIDUAL", "PROPRIETOR", "DIRECTOR", "PROMOTER",
            "GUARANTOR", "BENEFICIAL_OWNER", "AUTHORISED_SIGNATORY");
    /** Tables no retention action or erasure ever touches: the append-only trails. */
    public static final Set<String> NEVER_IN_SCOPE = Set.of("audit_events", "dp_actions", "llm_usage",
            "document_integrity_report", "document_integrity_finding");
    static final int MAX_DAYS = 36_500;

    private DataProtection() {
    }

    public static boolean governs(String masterType) {
        return masterType != null && MASTER_TYPES.contains(masterType.toUpperCase(java.util.Locale.ROOT));
    }

    // ------------------------------------------------------------------ the payload gate

    /** {@code null} when valid, else the reason. {@code purposes} = the ACTIVE PROCESSING_PURPOSE record keys. */
    public static String validate(String masterType, String recordKey, Map<String, Object> payload, Set<String> purposes) {
        if (!governs(masterType)) return null;
        Map<String, Object> p = payload == null ? Map.of() : payload;
        String type = masterType.toUpperCase(java.util.Locale.ROOT);
        if (Boolean.FALSE.equals(p.get("active")) && !CONSENT.equals(type)) return null;
        return switch (type) {
            case PURPOSE -> purpose(recordKey, p);
            case CONSENT -> consent(p, purposes);
            case RETENTION -> retention(recordKey, p);
            case LEGAL_HOLD -> hold(p);
            default -> null;
        };
    }

    private static String purpose(String key, Map<String, Object> p) {
        if (!code(key)) return "the record key is the purpose code (A-Z, 0-9, _)";
        if (blank(p.get("label"))) return "label is required";
        if (!codes(p.get("dataCategories"))) return "dataCategories must list at least one data-category code";
        String basis = str(p.get("lawfulBasis"));
        if (!LAWFUL_BASES.contains(basis)) return "lawfulBasis must be one of " + sorted(LAWFUL_BASES);
        if (p.get("consentRequired") != null && !(p.get("consentRequired") instanceof Boolean)) {
            return "consentRequired is true or false";
        }
        return null;
    }

    private static String consent(Map<String, Object> p, Set<String> purposes) {
        if (blank(p.get("subjectRef"))) return "subjectRef is required (who gave the consent)";
        if (blank(p.get("subjectName"))) return "subjectName is required";
        String st = str(p.get("subjectType"));
        if (!st.isEmpty() && !SUBJECT_TYPES.contains(st)) return "subjectType must be one of " + sorted(SUBJECT_TYPES);
        String purpose = str(p.get("purpose"));
        if (purpose.isEmpty()) return "purpose is required (a PROCESSING_PURPOSE code)";
        if (purposes != null && !purposes.contains(purpose)) {
            return "purpose '" + purpose + "' is not an ACTIVE " + PURPOSE + " record";
        }
        if (p.get("dataCategories") != null && !codes(p.get("dataCategories"))) {
            return "dataCategories, when given, lists data-category codes";
        }
        Instant given = instant(p.get("givenAt"));
        if (given == null) return "givenAt is required (ISO date or date-time)";
        if (given.isAfter(Instant.now().plusSeconds(86_400))) return "givenAt is in the future";
        if (p.get("withdrawnAt") != null && !blank(p.get("withdrawnAt"))) {
            Instant w = instant(p.get("withdrawnAt"));
            if (w == null) return "withdrawnAt is not a date or date-time";
            if (w.isBefore(given)) return "withdrawnAt is before givenAt";
        }
        if (!(p.get("evidence") instanceof Map<?, ?> ev)) return "evidence {kind, reference} is required";
        if (!EVIDENCE_KINDS.contains(str(ev.get("kind")))) return "evidence.kind must be one of " + sorted(EVIDENCE_KINDS);
        if (blank(ev.get("reference"))) return "evidence.reference is required (the document or record that shows it)";
        return null;
    }

    private static String retention(String key, Map<String, Object> p) {
        String cat = str(p.get("dataCategory"));
        if (!code(cat)) return "dataCategory is required (A-Z, 0-9, _)";
        if (key != null && !cat.equals(key)) return "the record key must equal dataCategory '" + cat + "'";
        Integer days = retainDays(p.get("retainForDays"));
        if (days == null) return "retainForDays must be a whole number of days between 0 (act as soon as the row is eligible) and " + MAX_DAYS;
        String action = str(p.get("action"));
        if (!ACTIONS.contains(action)) return "action must be one of " + sorted(ACTIONS);
        if (p.get("obligation") != null) {
            if (!(p.get("obligation") instanceof Map<?, ?> ob)) return "obligation is {basis, minimumRetentionDays}";
            if (blank(ob.get("basis"))) return "obligation.basis names the law or regulation that requires the retention";
            Integer min = days(ob.get("minimumRetentionDays"));
            if (min == null) return "obligation.minimumRetentionDays must be a whole number of days";
            if (min > days) {
                return "retainForDays (" + days + ") is shorter than the obligation's minimumRetentionDays (" + min
                        + "): the rule would act before the retention obligation ends";
            }
        }
        if (blank(p.get("clockStartsAt"))) return "clockStartsAt states when the retention period starts";
        return null;
    }

    private static String hold(Map<String, Object> p) {
        String scope = str(p.get("scope"));
        if (!"CATEGORY".equals(scope) && !"SUBJECT".equals(scope)) return "scope must be CATEGORY or SUBJECT";
        if ("CATEGORY".equals(scope) && !code(str(p.get("dataCategory")))) return "a CATEGORY hold names dataCategory";
        if ("SUBJECT".equals(scope) && blank(p.get("subjectRef"))) return "a SUBJECT hold names subjectRef";
        if (blank(p.get("matter"))) return "matter is required (the case, inquiry or litigation the hold is for)";
        if (blank(p.get("reason"))) return "reason is required";
        if (instant(p.get("placedOn")) == null) return "placedOn is required (ISO date)";
        if (p.get("releasedOn") != null && !blank(p.get("releasedOn")) && instant(p.get("releasedOn")) == null) {
            return "releasedOn is not a date";
        }
        return null;
    }

    // ------------------------------------------------------------------ reading the masters

    /** A retention rule as read: category, days, action, obligation. */
    public record Rule(String dataCategory, String label, int retainForDays, String action, String obligationBasis,
                       Integer minimumRetentionDays, String clockStartsAt, Integer version) {
        public Map<String, Object> toMap() {
            Map<String, Object> m = new LinkedHashMap<>();
            m.put("dataCategory", dataCategory);
            m.put("label", label);
            m.put("retainForDays", retainForDays);
            m.put("action", action);
            m.put("clockStartsAt", clockStartsAt);
            m.put("obligationBasis", obligationBasis);
            m.put("minimumRetentionDays", minimumRetentionDays);
            m.put("version", version);
            return m;
        }
    }

    /** A legal hold in force. */
    public record Hold(String id, String scope, String dataCategory, String subjectRef, String matter, String reason) {
        public boolean covers(String category, String rowSubjectRef) {
            if ("CATEGORY".equals(scope)) return dataCategory != null && dataCategory.equals(category);
            return subjectRef != null && rowSubjectRef != null && subjectRef.equalsIgnoreCase(rowSubjectRef);
        }

        public Map<String, Object> toMap() {
            Map<String, Object> m = new LinkedHashMap<>();
            m.put("id", id);
            m.put("scope", scope);
            m.put("dataCategory", dataCategory);
            m.put("subjectRef", subjectRef);
            m.put("matter", matter);
            m.put("reason", reason);
            return m;
        }
    }

    @SuppressWarnings("unchecked")
    public static Rule rule(String recordKey, Map<String, Object> p, Integer version) {
        if (p == null || Boolean.FALSE.equals(p.get("active"))) return null;
        Integer days = retainDays(p.get("retainForDays"));
        String action = str(p.get("action"));
        if (days == null || !ACTIONS.contains(action)) return null;
        String basis = null;
        Integer min = null;
        if (p.get("obligation") instanceof Map<?, ?> ob) {
            basis = blank(ob.get("basis")) ? null : str(ob.get("basis"));
            min = days(ob.get("minimumRetentionDays"));
        }
        String cat = str(p.get("dataCategory"));
        return new Rule(cat.isEmpty() ? recordKey : cat, str(p.get("label")), days, action, basis, min,
                str(p.get("clockStartsAt")), version);
    }

    public static Hold hold(String recordKey, Map<String, Object> p, LocalDate today) {
        if (p == null || Boolean.FALSE.equals(p.get("active"))) return null;
        Instant released = instant(p.get("releasedOn"));
        if (released != null && !released.isAfter(today.atStartOfDay().toInstant(ZoneOffset.UTC))) return null;
        String scope = str(p.get("scope"));
        if (!"CATEGORY".equals(scope) && !"SUBJECT".equals(scope)) return null;
        return new Hold(recordKey, scope, blank(p.get("dataCategory")) ? null : str(p.get("dataCategory")),
                blank(p.get("subjectRef")) ? null : str(p.get("subjectRef")), str(p.get("matter")), str(p.get("reason")));
    }

    /** CONSENT_RECORD status as of now: WITHDRAWN once withdrawnAt has passed, else GIVEN. */
    public static String consentStatus(Map<String, Object> p) {
        Instant w = p == null ? null : instant(p.get("withdrawnAt"));
        return w != null && !w.isAfter(Instant.now()) ? "WITHDRAWN" : "GIVEN";
    }

    // ------------------------------------------------------------------ helpers

    /** An ISO date, date-time or instant (or epoch millis) as an Instant; {@code null} when it is none of them. */
    public static Instant instant(Object o) {
        if (o == null) return null;
        if (o instanceof Instant i) return i;
        if (o instanceof java.sql.Timestamp t) return t.toInstant();
        if (o instanceof java.util.Date d) return d.toInstant();
        if (o instanceof OffsetDateTime odt) return odt.toInstant();
        if (o instanceof LocalDateTime ldt) return ldt.toInstant(ZoneOffset.UTC);
        if (o instanceof LocalDate ld) return ld.atStartOfDay().toInstant(ZoneOffset.UTC);
        if (o instanceof Number n) {
            long v = n.longValue();
            return Instant.ofEpochMilli(v > 100_000_000_000L ? v : v * 1000);
        }
        String s = String.valueOf(o).strip();
        if (s.isEmpty()) return null;
        try {
            return Instant.parse(s);
        } catch (Exception ignored) {
            // next shape
        }
        try {
            return OffsetDateTime.parse(s).toInstant();
        } catch (Exception ignored) {
            // next shape
        }
        try {
            return LocalDateTime.parse(s.replace(' ', 'T')).toInstant(ZoneOffset.UTC);
        } catch (Exception ignored) {
            // next shape
        }
        try {
            return LocalDate.parse(s.length() >= 10 ? s.substring(0, 10) : s).atStartOfDay().toInstant(ZoneOffset.UTC);
        } catch (Exception ignored) {
            // next shape
        }
        if (s.matches("\\d{9,15}")) {
            long v = Long.parseLong(s);
            return Instant.ofEpochMilli(v > 100_000_000_000L ? v : v * 1000);
        }
        return null;
    }

    /** retainForDays: 0 (act as soon as the row is eligible) .. {@value #MAX_DAYS}. */
    static Integer retainDays(Object v) {
        if (v == null) return null;
        int n;
        try {
            n = v instanceof Number num ? num.intValue() : Integer.parseInt(String.valueOf(v).strip());
        } catch (NumberFormatException e) {
            return null;
        }
        return n >= 0 && n <= MAX_DAYS ? n : null;
    }

    static Integer days(Object v) {
        if (v == null) return null;
        int n;
        try {
            n = v instanceof Number num ? num.intValue() : Integer.parseInt(String.valueOf(v).strip());
        } catch (NumberFormatException e) {
            return null;
        }
        return n >= 1 && n <= MAX_DAYS ? n : null;
    }

    static boolean code(String s) {
        return s != null && s.matches("[A-Z][A-Z0-9_]{1,59}");
    }

    static boolean codes(Object o) {
        return o instanceof Collection<?> c && !c.isEmpty() && c.stream().allMatch(x -> code(str(x)));
    }

    static boolean blank(Object o) {
        return o == null || String.valueOf(o).isBlank();
    }

    static String str(Object o) {
        return o == null ? "" : String.valueOf(o).strip();
    }

    private static String sorted(Set<String> s) {
        return String.join(", ", new java.util.TreeSet<>(s));
    }
}
