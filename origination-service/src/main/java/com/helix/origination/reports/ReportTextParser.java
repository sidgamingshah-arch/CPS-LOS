package com.helix.origination.reports;

import java.time.LocalDate;
import java.time.Month;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * The DETERMINISTIC reader of third-party reports (E2) — the path that runs when no model is configured, and the base
 * a model's grounded findings are added to. It reads labelled lines ("Fair market value: INR 45 crore") and listed
 * sections ("Title chain:", "Encumbrances:", "Observations:", "Milestones:", "Facilities:") page by page, and every
 * finding keeps its page and the verbatim line it was read from. It never infers a figure that is not written.
 */
public final class ReportTextParser {

    private ReportTextParser() {
    }

    public static final List<String> KINDS = List.of("VALUATION", "LEGAL_TITLE", "STOCK_AUDIT", "INSPECTION", "LIE",
            "OTHER_LENDER_SANCTION");

    /** One finding as read (before it is persisted). {@code page} is 1-based. */
    public record Draft(String category, String fieldKey, String label, String valueText, Double valueNumber,
                        String currency, String unit, Map<String, Object> detail, int page, String quote, String source) {
    }

    /** A single-valued labelled field of a kind. */
    record Spec(String fieldKey, String label, String category, String unit, List<String> labels) {
    }

    private static Spec s(String key, String label, String category, String unit, String... labels) {
        return new Spec(key, label, category, unit, List.of(labels));
    }

    static final Map<String, List<Spec>> FIELDS = new LinkedHashMap<>();
    /** Section header words → item key, per kind. */
    static final Map<String, Map<String, String>> SECTIONS = new LinkedHashMap<>();

    static {
        FIELDS.put("VALUATION", List.of(
                s("valuerName", "Valuer", "IDENTITY", "TEXT", "name of the valuer", "name of valuer", "approved valuer", "valued by", "valuer"),
                s("valuationDate", "Date of valuation", "IDENTITY", "DATE", "date of valuation", "valuation date"),
                s("marketValue", "Fair market value", "VALUATION", "MONEY", "fair market value", "market value", "fmv"),
                s("realisableValue", "Realisable value", "VALUATION", "MONEY", "realisable value", "realizable value", "realisable sale value"),
                s("distressValue", "Distress value", "VALUATION", "MONEY", "distress sale value", "distress value", "forced sale value"),
                s("ownerName", "Owner", "TITLE", "TEXT", "name of the owner", "registered owner", "owned by", "owner"),
                s("propertyAddress", "Property", "IDENTITY", "TEXT", "address of the property", "property address", "property")));
        FIELDS.put("LEGAL_TITLE", List.of(
                s("advocate", "Advocate", "IDENTITY", "TEXT", "panel advocate", "advocate", "prepared by", "legal counsel"),
                s("reportDate", "Report date", "IDENTITY", "DATE", "date of report", "report date", "date"),
                s("propertyAddress", "Property", "IDENTITY", "TEXT", "schedule property", "property address", "property"),
                s("currentOwner", "Current owner", "TITLE", "TEXT", "current owner", "present owner", "title holder",
                        "title vests with", "owner")));
        FIELDS.put("STOCK_AUDIT", List.of(
                s("auditor", "Stock auditor", "IDENTITY", "TEXT", "stock auditor", "audit firm", "audited by", "auditor"),
                s("auditDate", "Date of audit", "IDENTITY", "DATE", "date of stock audit", "date of audit", "audit date"),
                s("stockAsPerBooks", "Stock as per books", "STOCK", "MONEY", "stock as per books", "stock as per stock statement",
                        "stock as per statement", "book stock"),
                s("stockAsPerAudit", "Stock as per audit", "STOCK", "MONEY", "stock as per audit", "stock as per physical verification",
                        "physical stock", "stock verified"),
                s("drawingPower", "Drawing power", "STOCK", "MONEY", "eligible drawing power", "drawing power")));
        FIELDS.put("INSPECTION", List.of(
                s("inspector", "Inspected by", "IDENTITY", "TEXT", "inspected by", "inspecting official", "inspector"),
                s("inspectionDate", "Date of inspection", "IDENTITY", "DATE", "date of inspection", "inspection date",
                        "date of visit", "visit date")));
        FIELDS.put("LIE", List.of(
                s("engineer", "Engineer", "IDENTITY", "TEXT", "lender's independent engineer", "lenders independent engineer",
                        "independent engineer", "engineer", "prepared by"),
                s("reportDate", "Report date", "IDENTITY", "DATE", "date of report", "report date", "as on", "as at"),
                s("originalProjectCost", "Original project cost", "PROJECT", "MONEY", "original project cost",
                        "sanctioned project cost", "original cost"),
                s("revisedProjectCost", "Revised project cost", "PROJECT", "MONEY", "revised project cost",
                        "estimated cost at completion", "estimated project cost", "revised cost"),
                s("costIncurred", "Cost incurred", "PROJECT", "MONEY", "cost incurred till date", "cost incurred",
                        "expenditure incurred", "amount spent"),
                s("physicalProgressPct", "Physical progress", "PROJECT", "PERCENT", "overall physical progress", "physical progress"),
                s("financialProgressPct", "Financial progress", "PROJECT", "PERCENT", "financial progress"),
                s("costOverrun", "Cost overrun", "PROJECT", "MONEY", "cost overrun"),
                s("timeOverrunMonths", "Time overrun", "PROJECT", "MONTHS", "time overrun", "delay"),
                s("scheduledCod", "Scheduled COD", "PROJECT", "DATE", "scheduled cod", "original cod", "scheduled commercial operation date"),
                s("revisedCod", "Revised COD", "PROJECT", "DATE", "revised cod", "expected cod", "anticipated cod")));
        FIELDS.put("OTHER_LENDER_SANCTION", List.of(
                s("lender", "Lender", "IDENTITY", "TEXT", "name of the bank", "sanctioning bank", "lender", "bank", "issued by"),
                s("sanctionDate", "Sanction date", "IDENTITY", "DATE", "date of sanction", "sanction date", "date"),
                s("borrowerName", "Borrower", "IDENTITY", "TEXT", "name of borrower", "sanctioned to", "borrower"),
                s("security", "Security", "OTHER_LENDER", "TEXT", "primary security", "security offered", "security", "collateral")));
        SECTIONS.put("LEGAL_TITLE", Map.of("title chain", "titleLink", "chain of title", "titleLink", "flow of title", "titleLink",
                "encumbrances", "encumbrance", "encumbrance", "encumbrance", "charges", "encumbrance"));
        SECTIONS.put("STOCK_AUDIT", Map.of("observations", "observation", "audit observations", "observation",
                "discrepancies", "observation", "findings", "observation"));
        SECTIONS.put("INSPECTION", Map.of("observations", "observation", "findings", "observation", "remarks", "observation"));
        SECTIONS.put("LIE", Map.of("milestones", "milestone", "milestone status", "milestone"));
        SECTIONS.put("OTHER_LENDER_SANCTION", Map.of("facilities", "facility", "facility details", "facility",
                "limits sanctioned", "facility", "facility", "facility"));
        SECTIONS.put("VALUATION", Map.of());
    }

    /** The allowed field keys of a kind (single fields + section item keys) — a model finding outside these is dropped. */
    public static List<String> fieldKeys(String kind) {
        List<String> out = new ArrayList<>();
        for (Spec sp : FIELDS.getOrDefault(kind, List.of())) out.add(sp.fieldKey());
        for (String k : SECTIONS.getOrDefault(kind, Map.of()).values()) if (!out.contains(k)) out.add(k);
        if ("LEGAL_TITLE".equals(kind)) out.add("noEncumbrance");
        return out;
    }

    /**
     * A single-valued field read from a quote a MODEL pointed at, when the quote is not a labelled line the parser
     * reads by itself ("the fair market value is assessed at INR 44 crore"). The value still comes from the quote:
     * a money / percent / months field is the figure the parser reads in it, a date the date in it, a text field the
     * model's value only when the quote contains it verbatim. Null when the quote does not state it.
     */
    public static Draft fromQuote(String kind, String key, String quote, String claimed, int page) {
        Spec sp = null;
        for (Spec s : FIELDS.getOrDefault(kind, List.of())) if (s.fieldKey().equals(key)) sp = s;
        if (sp == null || quote == null || quote.isBlank()) return null;
        Map<String, Object> detail = new LinkedHashMap<>();
        Double num = null;
        String ccy = null;
        String valueText;
        switch (sp.unit()) {
            case "MONEY" -> {
                Money m = money(quote);
                if (m == null) return null;
                num = m.amount();
                ccy = m.currency();
                valueText = claimed == null || claimed.isBlank() ? quote : claimed;
            }
            case "PERCENT" -> {
                num = percent(quote);
                if (num == null) return null;
                valueText = num + "%";
            }
            case "MONTHS" -> {
                num = months(quote);
                if (num == null) return null;
                valueText = num + " months";
            }
            case "DATE" -> {
                LocalDate d = date(quote);
                if (d == null) return null;
                detail.put("date", d.toString());
                valueText = d.toString();
            }
            default -> {
                if (claimed == null || claimed.isBlank()
                        || !quote.toLowerCase(Locale.ROOT).contains(claimed.strip().toLowerCase(Locale.ROOT))) {
                    return null;
                }
                valueText = claimed.strip();
            }
        }
        return new Draft(sp.category(), sp.fieldKey(), sp.label(), cut(valueText, 1000), num, ccy, sp.unit(), detail, page,
                cut(quote, 1000), "MODEL");
    }

    // ---------------------------------------------------------------- kind inference

    public static String inferKind(String fileName, String text) {
        String t = ((fileName == null ? "" : fileName) + "\n" + (text == null ? "" : text)).toLowerCase(Locale.ROOT);
        if (t.contains("independent engineer") || t.contains("project monitoring") || t.contains("lie report")) return "LIE";
        if (t.contains("stock audit")) return "STOCK_AUDIT";
        if (t.contains("title search") || t.contains("legal opinion") || t.contains("chain of title") || t.contains("title chain")) {
            return "LEGAL_TITLE";
        }
        if (t.contains("sanction letter") || t.contains("we are pleased to sanction")) return "OTHER_LENDER_SANCTION";
        if (t.contains("inspection report") || t.contains("site visit") || t.contains("date of inspection")) return "INSPECTION";
        if (t.contains("valuation report") || t.contains("fair market value") || t.contains("valuer")) return "VALUATION";
        return null;
    }

    // ---------------------------------------------------------------- the parse

    private static final Pattern ITEM = Pattern.compile("^\\s*(?:\\(?\\d{1,2}[.)]|\\(?[a-z][.)]|[-•*–])\\s+(.*)$");

    public static List<Draft> parse(String kind, List<String> pages) {
        List<Draft> out = new ArrayList<>();
        List<Spec> specs = FIELDS.getOrDefault(kind, List.of());
        Map<String, String> sections = SECTIONS.getOrDefault(kind, Map.of());
        java.util.Set<String> seen = new java.util.HashSet<>();
        for (int pi = 0; pi < pages.size(); pi++) {
            int page = pi + 1;
            String section = null;
            int itemsInSection = 0;
            for (String rawLine : pages.get(pi).split("\\r?\\n")) {
                String line = rawLine.strip();
                if (line.isEmpty()) continue;
                String header = sectionHeader(line, sections);
                if (header != null) {
                    section = sections.get(header);
                    itemsInSection = 0;
                    String rest = afterColon(line);
                    if (rest != null && !rest.isBlank()) {
                        item(kind, section, rest, page, line, out);
                        itemsInSection++;
                    }
                    continue;
                }
                Matcher im = ITEM.matcher(line);
                if (section != null && (im.matches() || itemsInSection == 0) && labelledSpec(line, specs) == null) {
                    item(kind, section, im.matches() ? im.group(1) : line, page, line, out);
                    itemsInSection++;
                    continue;
                }
                section = null;
                Spec sp = labelledSpec(line, specs);
                if (sp != null) {
                    String value = afterLabel(line, sp);
                    if (value == null || value.isBlank()) continue;
                    if (!seen.add(sp.fieldKey())) continue;           // a single field keeps its first statement
                    out.add(field(sp, value, page, line));
                } else if ("OTHER_LENDER_SANCTION".equals(kind) && line.toLowerCase(Locale.ROOT).startsWith("facility")) {
                    String rest = afterColon(line);
                    if (rest != null) item(kind, "facility", rest, page, line, out);
                }
            }
        }
        return out;
    }

    private static String sectionHeader(String line, Map<String, String> sections) {
        String l = line.toLowerCase(Locale.ROOT).replaceAll("^[#*\\s]+", "");
        String head = l.contains(":") ? l.substring(0, l.indexOf(':')).trim() : l.trim();
        head = head.replaceAll("[.:]+$", "").trim();
        String best = null;
        for (String h : sections.keySet()) {
            if (head.equals(h) && (best == null || h.length() > best.length())) best = h;
        }
        return best;
    }

    private static String afterColon(String line) {
        int i = line.indexOf(':');
        return i < 0 ? null : line.substring(i + 1).strip();
    }

    /** The spec whose label begins this line followed by ':' / '-' (longest label first). */
    private static Spec labelledSpec(String line, List<Spec> specs) {
        String l = line.toLowerCase(Locale.ROOT).replaceAll("^\\s*(?:\\d{1,2}[.)]\\s*)", "");
        Spec best = null;
        int bestLen = -1;
        for (Spec sp : specs) {
            for (String lab : sp.labels()) {
                if (l.startsWith(lab) && lab.length() > bestLen) {
                    String rest = l.substring(lab.length()).replaceFirst("^\\s*\\([^)]*\\)", "").stripLeading();
                    if (rest.startsWith(":") || rest.startsWith("-") || rest.startsWith("–") || rest.startsWith("=")) {
                        best = sp;
                        bestLen = lab.length();
                    }
                }
            }
        }
        return best;
    }

    private static String afterLabel(String line, Spec sp) {
        String l = line.replaceAll("^\\s*(?:\\d{1,2}[.)]\\s*)", "");
        String lower = l.toLowerCase(Locale.ROOT);
        for (String lab : sp.labels().stream().sorted((a, b) -> b.length() - a.length()).toList()) {
            if (lower.startsWith(lab)) {
                String rest = l.substring(lab.length()).replaceFirst("^\\s*\\([^)]*\\)", "").stripLeading();
                if (!rest.isEmpty() && ":-–=".indexOf(rest.charAt(0)) >= 0) return rest.substring(1).strip();
            }
        }
        return null;
    }

    private static Draft field(Spec sp, String value, int page, String quote) {
        Double num = null;
        String ccy = null;
        Map<String, Object> detail = new LinkedHashMap<>();
        switch (sp.unit()) {
            case "MONEY" -> {
                Money m = money(value);
                if (m != null) {
                    num = m.amount();
                    ccy = m.currency();
                }
            }
            case "PERCENT" -> num = percent(value);
            case "MONTHS" -> num = months(value);
            case "DATE" -> {
                LocalDate d = date(value);
                if (d != null) detail.put("date", d.toString());
            }
            default -> { }
        }
        return new Draft(sp.category(), sp.fieldKey(), sp.label(), cut(value, 1000), num, ccy, sp.unit(), detail, page,
                cut(quote, 1000), "PARSER");
    }

    private static void item(String kind, String key, String text, int page, String quote, List<Draft> out) {
        String t = text.strip();
        if (t.isEmpty()) return;
        switch (key) {
            case "titleLink" -> out.add(titleLink(t, page, quote));
            case "encumbrance" -> out.add(encumbrance(t, page, quote));
            case "observation" -> out.add(new Draft("OBSERVATION", "observation", "Observation", cut(t, 1000), null, null,
                    "TEXT", new LinkedHashMap<>(Map.of("severity", severity(t))), page, cut(quote, 1000), "PARSER"));
            case "milestone" -> out.add(milestone(t, page, quote));
            case "facility" -> {
                Money m = money(t);
                Map<String, Object> d = new LinkedHashMap<>();
                String type = t.replaceAll("(?i)(?:of\\s+)?(?:INR|Rs\\.?|₹|USD|US\\$|AED|EUR|GBP)?\\s*[0-9][0-9,.]*\\s*(?:crores?|cr\\.?|lakhs?|lacs?|million|mn|billion|bn)?.*$", "")
                        .replaceAll("[:\\-–,]+$", "").strip();
                d.put("facilityType", type.isEmpty() ? t : type);
                if (m != null) {
                    d.put("amount", m.amount());
                    d.put("currency", m.currency());
                }
                out.add(new Draft("OTHER_LENDER", "facility", "Facility sanctioned", cut(t, 1000),
                        m == null ? null : m.amount(), m == null ? null : m.currency(), "MONEY", d, page, cut(quote, 1000), "PARSER"));
            }
            default -> { }
        }
    }

    private static final Pattern LINK = Pattern.compile("(?i)^(.*?)\\s+(?:to|->|→|in favour of|transferred to|conveyed to)\\s+(.+?)\\.?$");
    private static final Pattern DEED = Pattern.compile("(?i)(sale deed|gift deed|conveyance deed|conveyance|partition deed|"
            + "release deed|settlement deed|will|allotment letter|allotment|lease deed|exchange deed)");
    private static final Pattern DOC_NO = Pattern.compile("(?i)(?:doc(?:ument)?\\.?\\s*no\\.?|no\\.)\\s*([A-Za-z0-9/-]+)");

    private static Draft titleLink(String t, int page, String quote) {
        Map<String, Object> d = new LinkedHashMap<>();
        String meta = t;
        String parties = t;
        int c = t.lastIndexOf(':');
        if (c > 0) {
            meta = t.substring(0, c);
            parties = t.substring(c + 1).strip();
        }
        Matcher lm = LINK.matcher(parties);
        if (lm.matches()) {
            String from = lm.group(1).replaceAll("(?i)^(from|by)\\s+", "").strip();
            d.put("from", from);
            d.put("to", lm.group(2).strip());
        }
        Matcher dm = DEED.matcher(meta);
        if (dm.find()) d.put("deedType", dm.group(1).toLowerCase(Locale.ROOT));
        Matcher nm = DOC_NO.matcher(meta);
        if (nm.find()) d.put("documentNo", nm.group(1));
        LocalDate dt = date(meta);
        if (dt != null) d.put("deedDate", dt.toString());
        d.put("parsed", d.containsKey("to"));
        String value = d.containsKey("to") ? d.get("from") + " → " + d.get("to") : t;
        return new Draft("TITLE", "titleLink", "Title chain link", cut(value, 1000), null, null, "TEXT", d, page,
                cut(quote, 1000), "PARSER");
    }

    private static final Pattern NIL = Pattern.compile("(?i)^(nil|none|no encumbrances?|no charge|free from all encumbrances.*|"
            + "free of encumbrances.*|not encumbered.*)\\.?$");
    private static final Pattern ENC_TYPE = Pattern.compile("(?i)(equitable mortgage|registered mortgage|mortgage|hypothecation|"
            + "charge|lien|attachment|lis pendens|lease|easement)");
    private static final Pattern HOLDER = Pattern.compile("(?i)(?:in favour of|favouring|in favor of|held by|with)\\s+"
            + "(.+?)(?=\\s+for\\s|\\s+to the extent|\\s+securing|,|;|\\(|\\.$|$)");

    private static Draft encumbrance(String t, int page, String quote) {
        if (NIL.matcher(t.strip()).matches()) {
            return new Draft("ENCUMBRANCE", "noEncumbrance", "No encumbrance stated", cut(t, 1000), null, null, "TEXT",
                    new LinkedHashMap<>(), page, cut(quote, 1000), "PARSER");
        }
        Map<String, Object> d = new LinkedHashMap<>();
        Matcher tm = ENC_TYPE.matcher(t);
        if (tm.find()) d.put("type", tm.group(1).toLowerCase(Locale.ROOT));
        Matcher hm = HOLDER.matcher(t);
        if (hm.find()) d.put("holder", hm.group(1).strip().replaceAll("\\.$", ""));
        Money m = money(t);
        if (m != null) {
            d.put("amount", m.amount());
            d.put("currency", m.currency());
        }
        Matcher nm = DOC_NO.matcher(t);
        if (nm.find()) d.put("documentNo", nm.group(1));
        LocalDate dt = date(t);
        if (dt != null) d.put("registeredOn", dt.toString());
        return new Draft("ENCUMBRANCE", "encumbrance", "Encumbrance", cut(t, 1000), m == null ? null : m.amount(),
                m == null ? null : m.currency(), m == null ? "TEXT" : "MONEY", d, page, cut(quote, 1000), "PARSER");
    }

    private static final Pattern MS_STATUS = Pattern.compile("(?i)\\b(completed|on track|delayed|not started|in progress|at risk)\\b");
    private static final Pattern PLANNED = Pattern.compile("(?i)(?:planned|scheduled|original)\\s*(?:date)?\\s*[:\\-]?\\s*([0-9]{1,4}[-/.][0-9]{1,2}[-/.][0-9]{1,4})");
    private static final Pattern REVISED = Pattern.compile("(?i)(?:revised|expected|actual|completed on)\\s*(?:date)?\\s*[:\\-]?\\s*([0-9]{1,4}[-/.][0-9]{1,2}[-/.][0-9]{1,4})");

    private static Draft milestone(String t, int page, String quote) {
        Map<String, Object> d = new LinkedHashMap<>();
        String name = t.split("\\s+[—|–]\\s+|\\s+-\\s+|;|\\|")[0].replaceAll("(?i)^milestone\\s*[:\\-]?\\s*", "").strip();
        d.put("name", name);
        Matcher pm = PLANNED.matcher(t);
        if (pm.find()) {
            LocalDate x = date(pm.group(1));
            if (x != null) d.put("plannedDate", x.toString());
        }
        Matcher rm = REVISED.matcher(t);
        if (rm.find()) {
            LocalDate x = date(rm.group(1));
            if (x != null) d.put("revisedDate", x.toString());
        }
        Matcher sm = MS_STATUS.matcher(t);
        if (sm.find()) d.put("status", sm.group(1).toUpperCase(Locale.ROOT).replace(' ', '_'));
        return new Draft("MILESTONE", "milestone", "Milestone", cut(t, 1000), null, null, "TEXT", d, page, cut(quote, 1000),
                "PARSER");
    }

    // ---------------------------------------------------------------- readers

    private static final Pattern HIGH = Pattern.compile("(?i)\\b(critical|major|serious|significant|shortage|shortfall|deficit|"
            + "not insured|uninsured|expired|diversion|unauthori[sz]ed|no stock|obsolete|damaged|missing|encroach\\w*|"
            + "not available|discrepanc\\w*)\\b");
    private static final Pattern LOW = Pattern.compile("(?i)\\b(minor|cosmetic|clerical|housekeeping)\\b");

    static String severity(String t) {
        if (HIGH.matcher(t).find()) return "HIGH";
        if (LOW.matcher(t).find()) return "LOW";
        return "MEDIUM";
    }

    public record Money(double amount, String currency) {
    }

    private static final Pattern MONEY = Pattern.compile("(?i)(?:\\b(INR|Rs\\.?|USD|AED|EUR|GBP)|(₹|US\\$|\\$))?\\s*"
            + "(?<![0-9.,])([0-9][0-9,]*(?:\\.[0-9]+)?)\\s*(crores?\\b|cr\\b\\.?|lakhs?\\b|lacs?\\b|million\\b|mn\\b|billion\\b|bn\\b)?");

    /** The first amount in {@code s} with its currency (INR for Rs / ₹) and scale (crore 1e7, lakh 1e5, million, billion). */
    public static Money money(String s) {
        if (s == null) return null;
        Matcher m = MONEY.matcher(s);
        while (m.find()) {
            String digits = m.group(3);
            if (digits == null || digits.replace(",", "").replace(".", "").isEmpty()) continue;
            String cur = m.group(1) != null ? m.group(1) : m.group(2);
            String scale = m.group(4);
            // a bare year or a date fragment is not an amount
            if (cur == null && scale == null && !digits.contains(",") && digits.replace(".", "").length() <= 4) continue;
            if (cur == null && scale == null) {
                int end = m.end();
                if (end < s.length() && "-/".indexOf(s.charAt(end)) >= 0) continue;
            }
            double v;
            try {
                v = Double.parseDouble(digits.replace(",", ""));
            } catch (NumberFormatException e) {
                continue;
            }
            if (scale != null) {
                String sc = scale.toLowerCase(Locale.ROOT);
                if (sc.startsWith("cr")) v *= 1e7;
                else if (sc.startsWith("la")) v *= 1e5;
                else if (sc.startsWith("mi") || sc.startsWith("mn")) v *= 1e6;
                else if (sc.startsWith("bi") || sc.startsWith("bn")) v *= 1e9;
            }
            String ccy = null;
            if (cur != null) {
                String c = cur.toUpperCase(Locale.ROOT);
                if (c.startsWith("RS") || c.equals("₹") || c.equals("INR")) ccy = "INR";
                else if (c.contains("$") || c.equals("USD")) ccy = "USD";
                else ccy = c;
            } else {
                Matcher cm = Pattern.compile("(?i)\\b(INR|Rs\\.?|₹|USD|AED|EUR|GBP)").matcher(s);
                if (cm.find()) {
                    String c = cm.group(1).toUpperCase(Locale.ROOT);
                    ccy = c.startsWith("RS") || c.equals("₹") ? "INR" : c;
                }
            }
            return new Money(Math.round(v * 100.0) / 100.0, ccy);
        }
        return null;
    }

    private static final Pattern PCT = Pattern.compile("([0-9]+(?:\\.[0-9]+)?)\\s*%");
    private static final Pattern MONTHS = Pattern.compile("(?i)([0-9]+(?:\\.[0-9]+)?)\\s*months?");

    public static Double percent(String s) {
        Matcher m = PCT.matcher(s == null ? "" : s);
        return m.find() ? Double.parseDouble(m.group(1)) : null;
    }

    public static Double months(String s) {
        Matcher m = MONTHS.matcher(s == null ? "" : s);
        return m.find() ? Double.parseDouble(m.group(1)) : null;
    }

    private static final Pattern ISO = Pattern.compile("\\b(\\d{4})-(\\d{1,2})-(\\d{1,2})\\b");
    private static final Pattern DMY = Pattern.compile("\\b(\\d{1,2})[-/.](\\d{1,2})[-/.](\\d{4})\\b");
    private static final Pattern DMONY = Pattern.compile("(?i)\\b(\\d{1,2})(?:st|nd|rd|th)?\\s+(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\\.?,?\\s+(\\d{4})\\b");
    private static final Pattern MONDY = Pattern.compile("(?i)\\b(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\\.?\\s+(\\d{1,2})(?:st|nd|rd|th)?,?\\s+(\\d{4})\\b");

    public static LocalDate date(String s) {
        if (s == null) return null;
        try {
            Matcher m = ISO.matcher(s);
            if (m.find()) return LocalDate.of(Integer.parseInt(m.group(1)), Integer.parseInt(m.group(2)), Integer.parseInt(m.group(3)));
            m = DMY.matcher(s);
            if (m.find()) return LocalDate.of(Integer.parseInt(m.group(3)), Integer.parseInt(m.group(2)), Integer.parseInt(m.group(1)));
            m = DMONY.matcher(s);
            if (m.find()) return LocalDate.of(Integer.parseInt(m.group(3)), month(m.group(2)), Integer.parseInt(m.group(1)));
            m = MONDY.matcher(s);
            if (m.find()) return LocalDate.of(Integer.parseInt(m.group(3)), month(m.group(1)), Integer.parseInt(m.group(2)));
        } catch (Exception e) {
            return null;
        }
        return null;
    }

    private static int month(String abbr) {
        for (Month mo : Month.values()) {
            if (mo.name().toLowerCase(Locale.ROOT).startsWith(abbr.toLowerCase(Locale.ROOT).substring(0, 3))) return mo.getValue();
        }
        throw new IllegalArgumentException(abbr);
    }

    /** A name compared across reports: lower case, punctuation and honorifics dropped, Pvt / Ltd spelled one way. */
    public static String normName(String s) {
        if (s == null) return "";
        return s.toLowerCase(Locale.ROOT)
                .replaceAll("\\b(mr|mrs|ms|m/s|shri|smt|dr)\\.?\\s+", "")
                .replace("private", "pvt").replace("limited", "ltd")
                .replaceAll("[^a-z0-9]", "");
    }

    static String cut(String s, int n) {
        return s == null ? null : (s.length() > n ? s.substring(0, n) : s);
    }
}
