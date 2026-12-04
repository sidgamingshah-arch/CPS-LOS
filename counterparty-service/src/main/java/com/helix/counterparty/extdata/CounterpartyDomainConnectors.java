package com.helix.counterparty.extdata;

import com.helix.common.ingest.ExternalData;
import com.helix.common.ingest.ExternalData.Domain;
import com.helix.common.ingest.ExternalData.Fields;
import com.helix.common.ingest.ExternalData.InvalidResponse;
import com.helix.common.ingest.ExternalData.Landing;
import com.helix.common.ingest.Ingestion.Provenance;

import java.time.LocalDate;
import java.util.ArrayList;
import java.util.EnumMap;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;

/**
 * One connector per domain counterparty-service keeps (D3): MCA, CIBIL, CRILC, LITIGATION, RATING, NEWS. Each maps a
 * provider's {@code helix.external-data.response/1} answer onto the domain's canonical shape (values verbatim, money
 * with its currency, never summed across currencies) and states its warnings — never drops them. An answer the
 * connector cannot use throws {@link InvalidResponse}, naming the field; nothing of it lands.
 *
 * <p>Text a provider returns (a headline, a case summary, a director's name) is DATA, never an instruction: it is
 * stored and shown as plain text, and nothing here acts on it.</p>
 */
public final class CounterpartyDomainConnectors {

    private CounterpartyDomainConnectors() {
    }

    private static final Map<Domain, ExternalData.DomainConnector> BY_DOMAIN = new EnumMap<>(Domain.class);

    static {
        for (ExternalData.DomainConnector c : List.of(new Mca(), new Cibil(), new Crilc(), new Litigation(),
                new Rating(), new News())) {
            BY_DOMAIN.put(c.domain(), c);
        }
    }

    /** The connector for a counterparty-owned domain, or null. */
    public static ExternalData.DomainConnector forDomain(Domain d) {
        return BY_DOMAIN.get(d);
    }

    /** The shared envelope rules: the contract, the domain, FOUND / NO_RECORD. */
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
                Map<String, Object> summary = new LinkedHashMap<>(noRecordSummary());
                summary.put("stated", "the provider states it holds no record for this subject");
                return new Landing(domain(), status, ref, asOf, Map.of(), summary, warnings);
            }
            Map<String, Object> data = Fields.obj(raw, "data");
            Map<String, Object> canon = new LinkedHashMap<>();
            Map<String, Object> summary = new LinkedHashMap<>();
            mapData(data, canon, summary, warnings, asOf == null ? LocalDate.now() : asOf);
            return new Landing(domain(), status, ref, asOf, canon, summary, warnings);
        }

        /** What a NO_RECORD summary states (e.g. "cases: 0"). */
        Map<String, Object> noRecordSummary() {
            return Map.of();
        }

        abstract void mapData(Map<String, Object> data, Map<String, Object> canon, Map<String, Object> summary,
                              List<String> warnings, LocalDate asOf);
    }

    // ---------------------------------------------------------------- MCA company master + charges

    static final class Mca extends Base {
        @Override
        public Domain domain() {
            return Domain.MCA;
        }

        @Override
        void mapData(Map<String, Object> d, Map<String, Object> canon, Map<String, Object> summary,
                     List<String> warnings, LocalDate asOf) {
            Map<String, Object> co = Fields.obj(d, "company");
            if (co == null) throw new InvalidResponse("data.company is required");
            String cin = Fields.requireStr(co, "cin", "data.company");
            String name = Fields.requireStr(co, "legalName", "data.company");
            String status = Fields.requireStr(co, "status", "data.company").toUpperCase(Locale.ROOT);
            String cur = Fields.currency(co, "currency", "data.company");
            LocalDate lastBs = Fields.date(co, "lastBalanceSheetDate", "data.company");
            List<Map<String, Object>> directors = new ArrayList<>();
            int activeDirectors = 0;
            for (Map<String, Object> x : Fields.list(co, "directors", "data.company")) {
                LocalDate ceased = Fields.date(x, "ceasedOn", "data.company.directors");
                if (ceased == null) activeDirectors++;
                directors.add(Fields.compact("din", Fields.str(x, "din"), "name", Fields.requireStr(x, "name", "data.company.directors"),
                        "designation", Fields.str(x, "designation"), "appointedOn", Fields.date(x, "appointedOn", "data.company.directors"),
                        "ceasedOn", ceased));
            }
            canon.put("company", Fields.compact("cin", cin, "legalName", name, "status", status,
                    "dateOfIncorporation", Fields.date(co, "dateOfIncorporation", "data.company"),
                    "registeredAddress", Fields.str(co, "registeredAddress"),
                    "authorisedCapital", Fields.nonNegative(co, "authorisedCapital", "data.company"),
                    "paidUpCapital", Fields.nonNegative(co, "paidUpCapital", "data.company"), "currency", cur,
                    "lastAgmDate", Fields.date(co, "lastAgmDate", "data.company"), "lastBalanceSheetDate", lastBs,
                    "directors", directors));
            List<Map<String, Object>> charges = new ArrayList<>();
            Map<String, Double> open = Fields.sortedMoney();
            int openCount = 0;
            int satisfied = 0;
            for (Map<String, Object> c : Fields.list(d, "charges", "data")) {
                String st = Fields.requireStr(c, "status", "data.charges").toUpperCase(Locale.ROOT);
                Double amt = Fields.nonNegative(c, "amount", "data.charges");
                String ccy = Fields.currency(c, "currency", "data.charges");
                if (amt != null && ccy == null) throw new InvalidResponse("data.charges.currency is required with an amount");
                if ("SATISFIED".equals(st)) {
                    satisfied++;
                } else {
                    openCount++;
                    Fields.addMoney(open, ccy, amt);
                    if (amt == null) warnings.add("open charge " + Fields.str(c, "chargeId") + " states no amount");
                }
                charges.add(Fields.compact("chargeId", Fields.requireStr(c, "chargeId", "data.charges"),
                        "holder", Fields.requireStr(c, "holder", "data.charges"), "amount", amt, "currency", ccy,
                        "status", st, "createdOn", Fields.date(c, "createdOn", "data.charges"),
                        "modifiedOn", Fields.date(c, "modifiedOn", "data.charges"),
                        "satisfiedOn", Fields.date(c, "satisfiedOn", "data.charges"), "assets", Fields.str(c, "assets")));
            }
            canon.put("charges", charges);
            summary.put("cin", cin);
            summary.put("legalName", name);
            summary.put("companyStatus", status);
            summary.put("activeDirectors", activeDirectors);
            summary.put("openCharges", openCount);
            summary.put("satisfiedCharges", satisfied);
            summary.put("openChargeAmount", open);
            if (lastBs != null) summary.put("lastBalanceSheetDate", lastBs.toString());
            if (!"ACTIVE".equals(status)) warnings.add("MCA states the company's status as " + status);
            if (lastBs != null && lastBs.isBefore(asOf.minusDays(548))) {
                warnings.add("no balance sheet filed with MCA since " + lastBs);
            }
        }
    }

    // ---------------------------------------------------------------- CIBIL commercial report

    static final class Cibil extends Base {
        @Override
        public Domain domain() {
            return Domain.CIBIL;
        }

        @Override
        void mapData(Map<String, Object> d, Map<String, Object> canon, Map<String, Object> summary,
                     List<String> warnings, LocalDate asOf) {
            List<Map<String, Object>> facilities = new ArrayList<>();
            Map<String, Double> sanctioned = Fields.sortedMoney();
            Map<String, Double> outstanding = Fields.sortedMoney();
            Map<String, Double> overdue = Fields.sortedMoney();
            Set<String> lenders = new LinkedHashSet<>();
            int worstDpd = 0;
            int nonStandard = 0;
            for (Map<String, Object> f : Fields.list(d, "facilities", "data")) {
                String lender = Fields.requireStr(f, "lender", "data.facilities");
                String ccy = Fields.currency(f, "currency", "data.facilities");
                Double s = Fields.nonNegative(f, "sanctioned", "data.facilities");
                Double o = Fields.nonNegative(f, "outstanding", "data.facilities");
                Double od = Fields.nonNegative(f, "overdue", "data.facilities");
                if ((s != null || o != null || od != null) && ccy == null) {
                    throw new InvalidResponse("data.facilities.currency is required with an amount");
                }
                Integer dpd = Fields.whole(f, "dpd", "data.facilities");
                String cls = Fields.str(f, "assetClassification");
                lenders.add(lender);
                Fields.addMoney(sanctioned, ccy, s);
                Fields.addMoney(outstanding, ccy, o);
                Fields.addMoney(overdue, ccy, od);
                if (dpd != null) worstDpd = Math.max(worstDpd, dpd);
                if (cls != null && !"STANDARD".equalsIgnoreCase(cls)) nonStandard++;
                facilities.add(Fields.compact("lender", lender, "facilityType", Fields.str(f, "facilityType"),
                        "sanctioned", s, "outstanding", o, "overdue", od, "currency", ccy, "dpd", dpd,
                        "assetClassification", cls));
            }
            Boolean wilful = Fields.bool(d, "wilfulDefaulter");
            Boolean suit = Fields.bool(d, "suitFiled");
            canon.putAll(Fields.compact("rank", Fields.str(d, "rank"), "score", Fields.num(d, "score", "data"),
                    "scoreModel", Fields.str(d, "scoreModel"),
                    "enquiriesLast12m", Fields.whole(d, "enquiriesLast12m", "data"),
                    "wilfulDefaulter", wilful, "suitFiled", suit));
            canon.put("facilities", facilities);
            summary.putAll(Fields.compact("rank", Fields.str(d, "rank"), "score", Fields.num(d, "score", "data"),
                    "facilities", facilities.size(), "lenders", lenders.size(), "sanctioned", sanctioned,
                    "outstanding", outstanding, "overdue", overdue, "worstDpd", worstDpd,
                    "wilfulDefaulter", wilful, "suitFiled", suit));
            if (Boolean.TRUE.equals(wilful)) warnings.add("the bureau reports the subject as a wilful defaulter");
            if (Boolean.TRUE.equals(suit)) warnings.add("the bureau reports a suit filed against the subject");
            if (worstDpd > 0) warnings.add("the bureau reports " + worstDpd + " days past due on a facility");
            if (nonStandard > 0) warnings.add(nonStandard + " facility(ies) not classified STANDARD by a lender");
        }
    }

    // ---------------------------------------------------------------- CRILC

    private static final List<String> SMA_ORDER = List.of("STANDARD", "SMA-0", "SMA-1", "SMA-2", "NPA");

    static final class Crilc extends Base {
        @Override
        public Domain domain() {
            return Domain.CRILC;
        }

        @Override
        void mapData(Map<String, Object> d, Map<String, Object> canon, Map<String, Object> summary,
                     List<String> warnings, LocalDate asOf) {
            List<Map<String, Object>> exposures = new ArrayList<>();
            Map<String, Double> fund = Fields.sortedMoney();
            Map<String, Double> nonFund = Fields.sortedMoney();
            Set<String> lenders = new LinkedHashSet<>();
            int worst = 0;
            for (Map<String, Object> e : Fields.list(d, "exposures", "data")) {
                String lender = Fields.requireStr(e, "lender", "data.exposures");
                String ccy = Fields.currency(e, "currency", "data.exposures");
                Double fb = Fields.nonNegative(e, "fundBased", "data.exposures");
                Double nfb = Fields.nonNegative(e, "nonFundBased", "data.exposures");
                if ((fb != null || nfb != null) && ccy == null) {
                    throw new InvalidResponse("data.exposures.currency is required with an amount");
                }
                String sma = Fields.str(e, "smaStatus");
                String smaU = sma == null ? null : sma.toUpperCase(Locale.ROOT);
                if (smaU != null && !SMA_ORDER.contains(smaU)) {
                    throw new InvalidResponse("data.exposures.smaStatus must be one of " + SMA_ORDER + ", not '" + sma + "'");
                }
                if (smaU != null) worst = Math.max(worst, SMA_ORDER.indexOf(smaU));
                lenders.add(lender);
                Fields.addMoney(fund, ccy, fb);
                Fields.addMoney(nonFund, ccy, nfb);
                exposures.add(Fields.compact("lender", lender, "fundBased", fb, "nonFundBased", nfb, "currency", ccy,
                        "smaStatus", smaU, "assetClassification", Fields.str(e, "assetClassification"),
                        "reportedOn", Fields.date(e, "reportedOn", "data.exposures")));
            }
            Boolean wilful = Fields.bool(d, "wilfulDefaulter");
            Boolean nonCoop = Fields.bool(d, "nonCooperative");
            canon.put("exposures", exposures);
            canon.putAll(Fields.compact("wilfulDefaulter", wilful, "nonCooperative", nonCoop));
            summary.putAll(Fields.compact("reportingLenders", lenders.size(), "fundBased", fund, "nonFundBased", nonFund,
                    "worstSmaStatus", exposures.isEmpty() ? null : SMA_ORDER.get(worst),
                    "wilfulDefaulter", wilful, "nonCooperative", nonCoop));
            if (worst > 0) warnings.add("CRILC reports " + SMA_ORDER.get(worst) + " with a lender");
            if (Boolean.TRUE.equals(wilful)) warnings.add("CRILC reports the subject as a wilful defaulter");
            if (Boolean.TRUE.equals(nonCoop)) warnings.add("CRILC reports the subject as a non-cooperative borrower");
        }
    }

    // ---------------------------------------------------------------- litigation

    static final class Litigation extends Base {
        @Override
        public Domain domain() {
            return Domain.LITIGATION;
        }

        @Override
        Map<String, Object> noRecordSummary() {
            return Map.of("cases", 0, "pending", 0);
        }

        @Override
        void mapData(Map<String, Object> d, Map<String, Object> canon, Map<String, Object> summary,
                     List<String> warnings, LocalDate asOf) {
            List<Map<String, Object>> cases = new ArrayList<>();
            int pending = 0;
            int pendingRespondent = 0;
            Map<String, Double> claimed = Fields.sortedMoney();
            for (Map<String, Object> c : Fields.list(d, "cases", "data")) {
                String status = Fields.requireStr(c, "status", "data.cases").toUpperCase(Locale.ROOT);
                String role = Fields.str(c, "role") == null ? null : Fields.str(c, "role").toUpperCase(Locale.ROOT);
                Double amt = Fields.nonNegative(c, "amountClaimed", "data.cases");
                String ccy = Fields.currency(c, "currency", "data.cases");
                if (amt != null && ccy == null) throw new InvalidResponse("data.cases.currency is required with an amount");
                if (!"DISPOSED".equals(status)) {
                    pending++;
                    if ("RESPONDENT".equals(role)) {
                        pendingRespondent++;
                        Fields.addMoney(claimed, ccy, amt);
                    }
                }
                cases.add(Fields.compact("caseNumber", Fields.requireStr(c, "caseNumber", "data.cases"),
                        "court", Fields.requireStr(c, "court", "data.cases"), "filedOn", Fields.date(c, "filedOn", "data.cases"),
                        "role", role, "caseType", Fields.str(c, "caseType"), "status", status, "amountClaimed", amt,
                        "currency", ccy, "nextHearing", Fields.date(c, "nextHearing", "data.cases"),
                        "summary", plain(Fields.str(c, "summary"), 400)));
            }
            canon.put("cases", cases);
            summary.put("cases", cases.size());
            summary.put("pending", pending);
            summary.put("pendingAsRespondent", pendingRespondent);
            summary.put("claimedAgainstPending", claimed);
            if (pendingRespondent > 0) warnings.add(pendingRespondent + " pending case(s) with the subject as respondent");
        }
    }

    // ---------------------------------------------------------------- external ratings

    static final class Rating extends Base {
        @Override
        public Domain domain() {
            return Domain.RATING;
        }

        @Override
        Map<String, Object> noRecordSummary() {
            return Map.of("ratings", 0);
        }

        @Override
        void mapData(Map<String, Object> d, Map<String, Object> canon, Map<String, Object> summary,
                     List<String> warnings, LocalDate asOf) {
            List<Map<String, Object>> ratings = new ArrayList<>();
            Map<String, Map<String, Object>> latest = new LinkedHashMap<>();
            for (Map<String, Object> r : Fields.list(d, "ratings", "data")) {
                String agency = Fields.requireStr(r, "agency", "data.ratings");
                String grade = Fields.requireStr(r, "rating", "data.ratings");
                LocalDate on = Fields.date(r, "ratedOn", "data.ratings");
                if (on == null) throw new InvalidResponse("data.ratings.ratedOn is required");
                String action = Fields.str(r, "action") == null ? null : Fields.str(r, "action").toUpperCase(Locale.ROOT);
                String outlook = Fields.str(r, "outlook") == null ? null : Fields.str(r, "outlook").toUpperCase(Locale.ROOT);
                Map<String, Object> row = Fields.compact("agency", agency, "instrument", Fields.str(r, "instrument"),
                        "rating", grade, "outlook", outlook, "action", action, "ratedOn", on,
                        "amount", Fields.nonNegative(r, "amount", "data.ratings"),
                        "currency", Fields.currency(r, "currency", "data.ratings"));
                ratings.add(row);
                Map<String, Object> prev = latest.get(agency);
                if (prev == null || String.valueOf(prev.get("ratedOn")).compareTo(on.toString()) < 0) latest.put(agency, row);
                if ("DOWNGRADE".equals(action)) warnings.add(agency + " downgraded the subject to " + grade + " on " + on);
                if ("NEGATIVE".equals(outlook)) warnings.add(agency + " states a NEGATIVE outlook (" + grade + ")");
                if (on.isBefore(asOf.minusMonths(15))) warnings.add(agency + "'s rating dated " + on + " is over 15 months old");
            }
            canon.put("ratings", ratings);
            summary.put("ratings", ratings.size());
            summary.put("latestByAgency", new ArrayList<>(latest.values()));
        }
    }

    // ---------------------------------------------------------------- news

    static final class News extends Base {
        @Override
        public Domain domain() {
            return Domain.NEWS;
        }

        @Override
        Map<String, Object> noRecordSummary() {
            return Map.of("items", 0, "adverse", 0);
        }

        @Override
        void mapData(Map<String, Object> d, Map<String, Object> canon, Map<String, Object> summary,
                     List<String> warnings, LocalDate asOf) {
            List<Map<String, Object>> items = new ArrayList<>();
            int adverse = 0;
            String latest = null;
            for (Map<String, Object> n : Fields.list(d, "items", "data")) {
                String headline = plain(Fields.requireStr(n, "headline", "data.items"), 300);
                Double sentiment = Fields.num(n, "sentiment", "data.items");
                if (sentiment != null && (sentiment < -1 || sentiment > 1)) {
                    throw new InvalidResponse("data.items.sentiment must be between -1 and 1");
                }
                String category = Fields.str(n, "category") == null ? null : Fields.str(n, "category").toUpperCase(Locale.ROOT);
                LocalDate on = Fields.date(n, "publishedOn", "data.items");
                boolean isAdverse = (sentiment != null && sentiment <= -0.3) || "ADVERSE".equals(category);
                if (isAdverse) adverse++;
                if (on != null && (latest == null || latest.compareTo(on.toString()) < 0)) latest = on.toString();
                items.add(Fields.compact("headline", headline, "publisher", plain(Fields.str(n, "publisher"), 120),
                        "publishedOn", on, "url", Fields.str(n, "url"), "sentiment", sentiment, "category", category,
                        "adverse", isAdverse));
            }
            canon.put("items", items);
            summary.put("items", items.size());
            summary.put("adverse", adverse);
            if (latest != null) summary.put("latestPublishedOn", latest);
            if (adverse > 0) warnings.add(adverse + " adverse news item(s) — advisory, for a person to review");
        }
    }

    /** One plain line: control characters dropped, whitespace collapsed, capped. */
    static String plain(String s, int limit) {
        if (s == null) return null;
        String one = s.replaceAll("[\\p{Cntrl}&&[^\n\t]]", "").replaceAll("\\s+", " ").trim();
        return one.length() > limit ? one.substring(0, limit) : one;
    }
}
