package com.helix.decision.service;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.helix.common.audit.AuditService;
import com.helix.common.governance.AiCapability;
import com.helix.common.governance.AiGovernanceClient;
import com.helix.common.llm.Abstention;
import com.helix.common.llm.LlmClient;
import com.helix.common.llm.LlmRequest;
import com.helix.common.llm.LlmResult;
import com.helix.common.llm.LlmSafety;
import com.helix.common.llm.PromptFence;
import com.helix.common.rbac.ActorDirectory;
import com.helix.common.rbac.ProtectedAction;
import com.helix.common.web.ApiException;
import com.helix.decision.client.AiCamClient;
import com.helix.decision.client.IntelReadClient;
import com.helix.decision.client.IntelReadClient.Read;
import com.helix.decision.client.IntelReadClient.Upstream;
import com.helix.decision.entity.CompanyIntelNarrative;
import com.helix.decision.entity.DecisionMemoryEntry;
import com.helix.decision.entity.PfMilestone;
import com.helix.decision.repo.CompanyIntelNarrativeRepository;
import com.helix.decision.repo.PfMilestoneRepository;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;

import java.math.BigDecimal;
import java.time.Instant;
import java.time.LocalDate;
import java.time.ZoneOffset;
import java.time.temporal.ChronoUnit;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.TreeMap;

/**
 * Company and industry intelligence (F3): a profile per counterparty and a view per sector, ASSEMBLED from what Helix
 * holds — every figure quoted from its owning read, named in {@code source}, and a section Helix does not hold is
 * {@code NOT_STATED} with the reason (never a 0, never an estimate). Filings, charges and the court-registry litigation search
 * are read from the external data hub's MCA and LITIGATION domains (D3): READ, NO_RECORD, STALE or NOT_STATED with the
 * hub's reason. The narrative is AI-drafted ONLY from the numbered facts
 * (each fenced, every sentence cited, every figure in a cited fact — else it abstains), advisory, and confirmed or
 * rejected by a named person who did not request it. Nothing here moves a figure, a rating or a status.
 */
@Service
public class CompanyIntelService {

    public static final String CAPABILITY = "company-intel";
    static final String READ = "READ";
    static final String NOT_STATED = "NOT_STATED";
    /** A provider's stated absence of a record (a fact, never confused with NOT_STATED). */
    static final String NO_RECORD = "NO_RECORD";
    /** A landed record older than its provider's refresh policy. */
    static final String STALE = "STALE";
    static final String STATEMENT = "Company intelligence: assembled from what Helix holds, every figure quoted from its "
            + "owning read; NOT STATED where Helix holds nothing. Advisory: nothing here moves a figure, a rating or a status.";

    private final IntelReadClient reads;
    private final AiCamClient aicam;
    private final AiCamProperties aicamProps;
    private final PfMilestoneRepository milestones;
    private final DecisionMemoryService memory;
    private final CompanyIntelNarrativeRepository narratives;
    private final ActorDirectory roles;
    private final PersonGate persons;
    private final LlmClient llm;
    private final AiGovernanceClient governance;
    private final AuditService audit;
    private final ObjectMapper json;
    private final TransactionTemplate tx;
    /** U3 lane c: config-service, for the INDUSTRY_OUTLOOK notes (a strict read; the section is NOT_STATED on a 502). */
    private final com.helix.decision.client.UpstreamClient upstream;

    /** G1: the database lock behind the review gate on PostgreSQL (no-op on SQLite). */
    private com.helix.common.db.KeyedLock keyedLock;

    @org.springframework.beans.factory.annotation.Autowired
    void setKeyedLock(com.helix.common.db.KeyedLock keyedLock) {
        this.keyedLock = keyedLock;
    }

    public CompanyIntelService(IntelReadClient reads, AiCamClient aicam, AiCamProperties aicamProps,
                               PfMilestoneRepository milestones, DecisionMemoryService memory,
                               CompanyIntelNarrativeRepository narratives, ActorDirectory roles, PersonGate persons,
                               LlmClient llm, AiGovernanceClient governance, AuditService audit, ObjectMapper json,
                               PlatformTransactionManager txm, com.helix.decision.client.UpstreamClient upstream) {
        this.reads = reads;
        this.aicam = aicam;
        this.aicamProps = aicamProps;
        this.milestones = milestones;
        this.memory = memory;
        this.narratives = narratives;
        this.roles = roles;
        this.persons = persons;
        this.llm = llm;
        this.governance = governance;
        this.audit = audit;
        this.json = json;
        this.tx = new TransactionTemplate(txm);
        this.upstream = upstream;
    }

    private String reader(String actorHeader) {
        if (actorHeader == null || actorHeader.isBlank()) {
            throw ApiException.badRequest("X-Actor is required: company intelligence is read by a named person");
        }
        String actor = actorHeader.strip();
        roles.requireRecognised(actor, ProtectedAction.COMPANY_INTEL);
        return actor;
    }

    private static Map<String, Object> section(String status, String source, String reason) {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("status", status);
        m.put("source", source);
        if (reason != null) m.put("reason", reason);
        return m;
    }

    private static Map<String, Object> notStated(Read r, String what) {
        return section(NOT_STATED, r.source(), r.notFound() ? "Helix holds no " + what : r.reason());
    }

    private Object tree(JsonNode n) {
        return n == null || n.isNull() ? null : json.convertValue(n, Object.class);
    }

    // ------------------------------------------------------------------ the company profile

    public Map<String, Object> profile(String counterpartyRef, String actorHeader) {
        return profile(counterpartyRef, actorHeader, null);
    }

    /**
     * The profile, with the external data hub's freshness judged as of {@code hubAsOf} (default today). The day only
     * moves which landed MCA / litigation record reads STALE; every other section is unchanged.
     */
    public Map<String, Object> profile(String counterpartyRef, String actorHeader, String hubAsOf) {
        String actor = reader(actorHeader);
        if (hubAsOf != null && !hubAsOf.isBlank()) {
            try {
                java.time.LocalDate.parse(hubAsOf.trim());
            } catch (java.time.format.DateTimeParseException e) {
                throw ApiException.badRequest("asOf must be an ISO date (yyyy-MM-dd)");
            }
        }
        Read cpRead = reads.get(Upstream.COUNTERPARTY, "/api/counterparties/by-reference/{r}", counterpartyRef);
        if (!cpRead.ok()) {
            if (cpRead.notFound()) throw ApiException.notFound("No counterparty " + counterpartyRef);
            throw new ApiException(HttpStatus.BAD_GATEWAY, "counterparty-service could not be read for " + counterpartyRef
                    + ": " + cpRead.reason());
        }
        JsonNode cp = cpRead.body();
        long cpId = cp.path("id").asLong();
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("counterpartyRef", MemoryText.text(cp, "reference"));
        out.put("counterpartyId", cpId);
        out.put("legalName", MemoryText.text(cp, "legalName"));
        out.put("sector", MemoryText.text(cp, "sector"));
        out.put("segment", MemoryText.text(cp, "segment"));
        out.put("jurisdiction", MemoryText.text(cp, "jurisdiction"));

        // ---- company master
        Map<String, Object> company = section(READ, cpRead.source(), null);
        Map<String, Object> facts = new LinkedHashMap<>();
        for (String f : List.of("legalName", "reference", "legalForm", "registrationNo", "cin", "lei", "jurisdiction",
                "country", "segment", "sector", "industry", "subIndustry", "recordType", "lifecycleStatus", "kycStatus",
                "cddTier", "rmId", "borrowerType", "listedEntity", "regulatedFi", "pep", "adverseMedia",
                "highRiskJurisdiction", "willfulDefaulter", "crilcReported", "statutoryDuesDefault")) {
            if (cp.has(f) && !cp.get(f).isNull()) facts.put(f, tree(cp.get(f)));
        }
        company.put("facts", facts);
        out.put("company", company);

        // ---- borrower profile (business, management, banking)
        Read prof = reads.get(Upstream.COUNTERPARTY, "/api/counterparties/{id}/profile", cpId);
        JsonNode profile = prof.ok() ? prof.body().path("profile") : null;
        if (prof.ok()) {
            Map<String, Object> s = section(READ, prof.source(), null);
            Map<String, Object> pf = new LinkedHashMap<>();
            for (String f : List.of("incorporationDate", "ownershipType", "listingStatus", "stockExchange", "stockTicker",
                    "marketCap", "employeeCount", "natureOfBusiness", "productsServices", "yearsInBusiness",
                    "installedCapacity", "capacityUtilisationPct", "exportPct", "statutoryAuditorName", "auditorFirm",
                    "lastAuditQualified", "auditQualificationNote", "bankingArrangement", "leadBank", "dealingSince",
                    "bureauName", "bureauScore", "bureauReportDate", "defaulterStatus", "customerRiskCategory")) {
                JsonNode v = profile.get(f);
                if (v != null && !v.isNull() && !(v.isTextual() && v.asText().isBlank())) pf.put(f, tree(v));
            }
            s.put("facts", pf);
            if (pf.isEmpty()) {
                s.put("status", NOT_STATED);
                s.put("reason", "the borrower profile is on file but states none of these fields");
            }
            out.put("profile", s);
        } else {
            out.put("profile", notStated(prof, "borrower profile for this counterparty"));
        }

        // ---- ownership: UBO graph + the profile's shareholding and key persons
        Read ubo = reads.get(Upstream.COUNTERPARTY, "/api/counterparties/{id}/ubo/graph", cpId);
        Map<String, Object> own = ubo.ok() ? section(READ, ubo.source(), null) : notStated(ubo, "UBO graph for this counterparty");
        if (ubo.ok()) {
            List<Map<String, Object>> nodes = new ArrayList<>();
            for (JsonNode n : ubo.body().path("nodes")) {
                if ("ROOT".equals(MemoryText.text(n, "nodeType"))) continue;
                Map<String, Object> m = new LinkedHashMap<>();
                m.put("name", MemoryText.text(n, "name"));
                m.put("nodeType", MemoryText.text(n, "nodeType"));
                m.put("country", MemoryText.text(n, "country"));
                m.put("effectiveOwnership", MemoryText.number(n, "effectiveOwnership"));
                m.put("ubo", n.path("ubo").asBoolean());
                nodes.add(m);
            }
            own.put("nodes", nodes);
            own.put("uboThresholdPct", MemoryText.number(ubo.body(), "uboThresholdPct"));
            own.put("uboThresholdSource", MemoryText.text(ubo.body(), "uboThresholdSource"));
            if (nodes.isEmpty()) {
                own.put("status", NOT_STATED);
                own.put("reason", "no ownership structure has been resolved for this counterparty");
            }
        }
        if (profile != null) {
            own.put("shareholding", tree(profile.path("shareholding")));
            own.put("keyPersons", tree(profile.path("keyPersons")));
        }
        out.put("ownership", own);

        // ---- group
        if (cp.hasNonNull("groupId")) {
            Read g = reads.get(Upstream.COUNTERPARTY, "/api/initiation/groups/{id}", cp.get("groupId").asLong());
            if (g.ok()) {
                Map<String, Object> s = section(READ, g.source(), null);
                s.put("group", tree(g.body()));
                String gref = MemoryText.text(g.body(), "reference");
                if (gref != null) {
                    Read ge = reads.get(Upstream.COUNTERPARTY, "/api/initiation/groups/by-reference/{r}/exposure", gref);
                    s.put("exposure", ge.ok() ? tree(ge.body()) : null);
                    s.put("exposureSource", ge.source());
                    if (!ge.ok()) s.put("exposureReason", ge.reason());
                }
                out.put("group", s);
            } else {
                out.put("group", notStated(g, "group record for group " + cp.get("groupId").asLong()));
            }
        } else {
            out.put("group", section(NOT_STATED, cpRead.source(), "the counterparty is not tagged to a group"));
        }

        // ---- screening and adverse media
        Read scr = reads.get(Upstream.COUNTERPARTY, "/api/counterparties/{id}/screening", cpId);
        Map<String, Object> screening = scr.ok() ? section(READ, scr.source(), null) : notStated(scr, "screening result");
        if (scr.ok()) {
            List<Map<String, Object>> hits = new ArrayList<>();
            for (JsonNode h : scr.body()) {
                Map<String, Object> m = new LinkedHashMap<>();
                for (String f : List.of("id", "listSource", "matchedName", "matchScore", "severity", "disposition",
                        "dispositionedBy", "dispositionedAt")) {
                    if (h.has(f) && !h.get(f).isNull()) m.put(f, tree(h.get(f)));
                }
                hits.add(m);
            }
            screening.put("hits", hits);
            if (hits.isEmpty()) screening.put("note", "screening ran and recorded no hit, or has not been run");
        }
        screening.put("adverseMediaFlag", cp.path("adverseMedia").isBoolean() ? cp.get("adverseMedia").asBoolean() : null);
        Read news = reads.get(Upstream.COUNTERPARTY, "/api/counterparties/{id}/news", cpId);
        if (news.ok() && news.body().isArray()) {
            List<Map<String, Object>> items = new ArrayList<>();
            for (JsonNode s : news.body()) {
                Map<String, Object> m = new LinkedHashMap<>();
                for (String f : List.of("headline", "category", "sentiment", "publisher", "publishedOn", "reviewStatus",
                        "sourceVendor", "simulated", "url")) {
                    if (s.has(f) && !s.get(f).isNull()) m.put(f, tree(s.get(f)));
                }
                items.add(m);
            }
            screening.put("news", items);
            screening.put("newsSource", news.source());
        } else {
            screening.put("news", null);
            screening.put("newsReason", news.notFound() ? "no news signal is held" : news.reason());
        }
        out.put("screening", screening);

        // ---- external ratings
        Read er = reads.get(Upstream.COUNTERPARTY, "/api/external-ratings/{r}", counterpartyRef);
        if (er.ok()) {
            Map<String, Object> s = section(READ, er.source(), null);
            List<Map<String, Object>> rows = new ArrayList<>();
            JsonNode list = er.body().isArray() ? er.body() : er.body().path("ratings");
            for (JsonNode r : list) {
                Map<String, Object> m = new LinkedHashMap<>();
                for (String f : List.of("agencyName", "agencyCode", "agencyScaleValue", "ratingType", "outlook",
                        "ratingAction", "watchStatus", "ratingAsOf", "ratingState", "acceptanceStatus",
                        "internalEquivalentGrade", "equivalenceStatus")) {
                    if (r.has(f) && !r.get(f).isNull()) m.put(f, tree(r.get(f)));
                }
                rows.add(m);
            }
            s.put("ratings", rows);
            if (rows.isEmpty()) {
                s.put("status", NOT_STATED);
                s.put("reason", "no external rating is held for this counterparty");
            }
            out.put("externalRatings", s);
        } else {
            out.put("externalRatings", notStated(er, "external rating for this counterparty"));
        }

        // ---- bureau
        Read bureau = reads.get(Upstream.COUNTERPARTY, "/api/counterparties/{id}/bureau", cpId);
        if (bureau.ok()) {
            Map<String, Object> s = section(READ, bureau.source(), null);
            Map<String, Object> m = new LinkedHashMap<>();
            for (String f : List.of("creditScore", "scoreModel", "inquiriesLast6m", "delinquenciesLast24m", "openTradelines",
                    "totalOutstanding", "sourceVendor", "retrievedAt", "advisory")) {
                if (bureau.body().has(f) && !bureau.body().get(f).isNull()) m.put(f, tree(bureau.body().get(f)));
            }
            s.put("facts", m);
            out.put("bureau", s);
        } else {
            out.put("bureau", notStated(bureau, "credit-bureau record for this counterparty"));
        }

        // ---- filings, charges, litigation: the external data hub's MCA and LITIGATION domains (D3), read from the
        //      counterparty's External data panel. A landed record is READ (quoted verbatim, with the gateway path);
        //      a provider's stated absence is NO_RECORD; a record older than its refresh policy is STALE; anything
        //      else (not fetched, no usable answer, the panel unreadable) is NOT_STATED with the panel's own reason.
        Read hub = reads.get(Upstream.COUNTERPARTY, "/api/external-data/counterparties/{id}" + hubAsOfQuery(hubAsOf), cpId);
        JsonNode mcaEntry = hubDomain(hub, "MCA");
        JsonNode litEntry = hubDomain(hub, "LITIGATION");
        Map<String, Object> filings = hubSection(hub, mcaEntry, "MCA", "company filings");
        if (READ.equals(filings.get("status")) || STALE.equals(filings.get("status"))) {
            JsonNode data = mcaEntry.path("record").path("data");
            if (data.has("company")) filings.put("company", tree(data.get("company")));
        }
        out.put("filings", filings);
        Map<String, Object> charges = hubSection(hub, mcaEntry, "MCA", "company charge register");
        if (READ.equals(charges.get("status")) || STALE.equals(charges.get("status"))) {
            JsonNode rec = mcaEntry.path("record");
            if (rec.path("data").has("charges")) charges.put("charges", tree(rec.path("data").get("charges")));
            Map<String, Object> counts = new LinkedHashMap<>();
            for (String f : List.of("openCharges", "satisfiedCharges", "openChargeAmount")) {
                if (rec.path("summary").has(f) && !rec.path("summary").get(f).isNull()) counts.put(f, tree(rec.path("summary").get(f)));
            }
            charges.put("summary", counts);
        }
        charges.put("note", "A collateral's prior-charge search is on the deal's collateral, not this company charge register.");
        out.put("charges", charges);
        Map<String, Object> registry = hubSection(hub, litEntry, "LITIGATION", "court-registry litigation search");
        if (READ.equals(registry.get("status")) || STALE.equals(registry.get("status"))) {
            JsonNode rec = litEntry.path("record");
            if (rec.path("data").has("cases")) registry.put("cases", tree(rec.path("data").get("cases")));
            Map<String, Object> counts = new LinkedHashMap<>();
            for (String f : List.of("cases", "pending", "pendingAsRespondent", "claimedAgainstPending")) {
                if (rec.path("summary").has(f) && !rec.path("summary").get(f).isNull()) counts.put(f, tree(rec.path("summary").get(f)));
            }
            registry.put("summary", counts);
        }
        Map<String, Object> lit = new LinkedHashMap<>(registry);
        // the registry's own status, kept as a plain field beside what the profile and the news feed state
        lit.put("registry", registry.get("status"));
        if (registry.get("reason") != null) lit.put("registryReason", registry.get("reason"));
        String pending = profile == null ? null : MemoryText.text(profile, "pendingLitigation");
        List<Object> litNews = new ArrayList<>();
        if (screening.get("news") instanceof List<?> l) {
            for (Object o : l) if (o instanceof Map<?, ?> m && "LITIGATION".equals(String.valueOf(m.get("category")))) litNews.add(m);
        }
        if ((pending != null && !pending.isBlank()) || !litNews.isEmpty()) {
            lit.put("statedInProfile", pending);
            lit.put("profileSource", prof.source());
            lit.put("newsSignals", litNews);
            if (!READ.equals(registry.get("status"))) {
                // The section reads what the profile and the news feed state whenever the registry holds no current
                // record of its own (NOT_STATED, NO_RECORD or STALE): a registry answer never hides a profile-stated
                // suit. The registry's own status stays on `registry`, its reason on `registryReason`.
                lit.put("status", READ);
                lit.put("source", prof.source());
                lit.put("reason", "what the borrower profile and news feed state; the court registry "
                        + (NOT_STATED.equals(registry.get("status")) ? "is not stated" : "reads " + registry.get("status"))
                        + ": " + registry.get("reason"));
            }
        }
        out.put("litigation", lit);

        // ---- value chain
        out.put("valueChain", valueChain(counterpartyRef, profile, prof));

        // ---- projects (project finance)
        out.put("projects", projects(counterpartyRef));

        // ---- decision memory for this counterparty, within the reader's scope
        try {
            DecisionMemoryService.Filters f = new DecisionMemoryService.Filters(null, null, null, null, null, null, null,
                    null, counterpartyRef, null, null, null, null, null, 20);
            Map<String, Object> s = memory.search(f, actor);
            Map<String, Object> dm = section(READ, "/decision/api/decision-memory/search?counterpartyRef=" + counterpartyRef, null);
            dm.put("results", s.get("results"));
            dm.put("scope", s.get("scope"));
            out.put("decisionMemory", dm);
        } catch (ApiException e) {
            out.put("decisionMemory", section(NOT_STATED, "/decision/api/decision-memory/search", e.getMessage()));
        }
        out.put("statement", STATEMENT);
        out.put("advisory", true);
        out.put("readAt", Instant.now().toString());
        return out;
    }

    // ------------------------------------------------------------------ the external data hub (D3)

    private static String hubAsOfQuery(String asOf) {
        return asOf == null || asOf.isBlank() ? "" : "?asOf=" + asOf.trim();
    }

    /** The panel's entry for one domain, or null when the panel was not read or does not list the domain. */
    private static JsonNode hubDomain(Read hub, String code) {
        if (!hub.ok() || !hub.body().path("domains").isArray()) return null;
        for (JsonNode d : hub.body().get("domains")) {
            if (code.equals(d.path("domain").asText(null))) return d;
        }
        return null;
    }

    /**
     * One section from one hub domain: READ with the landed record's provenance, NO_RECORD for the provider's stated
     * absence, STALE for a record past its refresh policy, else NOT_STATED with the panel's own reason (an unreadable
     * panel with the read's reason, never a 5xx).
     */
    private Map<String, Object> hubSection(Read hub, JsonNode entry, String code, String what) {
        if (!hub.ok()) return notStated(hub, "external data panel for this counterparty");
        if (entry == null) {
            return section(NOT_STATED, hub.source(), "the external data hub offers no " + code + " domain for this counterparty, "
                    + "so Helix holds no " + what);
        }
        if (!"STATED".equals(entry.path("state").asText(null)) || !entry.path("record").isObject()) {
            String why = entry.path("reason").asText(null);
            Map<String, Object> s = section(NOT_STATED, hub.source(), "the external data hub states no " + what + ": "
                    + (why == null || why.isBlank() ? "no record has landed" : why));
            s.put("domain", code);
            if (entry.has("lastAttempt")) s.put("lastAttempt", tree(entry.get("lastAttempt")));
            return s;
        }
        JsonNode rec = entry.get("record");
        String fresh = rec.path("freshness").path("status").asText(null);
        boolean noRecord = com.helix.common.ingest.ExternalData.NO_RECORD.equals(rec.path("resultStatus").asText(null));
        String provider = rec.path("providerName").asText(rec.path("providerCode").asText("the provider"));
        String status;
        String reason = null;
        if (STALE.equals(fresh)) {
            status = STALE;
            reason = "the landed " + code + " record from " + provider + " was fetched on " + rec.path("fetchedAt").asText("an unstated day")
                    + " and is past its refresh policy (" + rec.path("freshness").path("refreshDays").asText("not stated") + " days)"
                    + (noRecord ? "; it stated no record of this counterparty" : "");
        } else if (noRecord) {
            status = NO_RECORD;
            reason = provider + " states it holds no " + what + " for this counterparty";
        } else {
            status = READ;
        }
        Map<String, Object> s = section(status, hub.source(), reason);
        s.put("domain", code);
        s.put("recordSource", "/counterparty/api/external-data/records/" + rec.path("id").asText());
        s.put("recordId", tree(rec.get("id")));
        for (String f : List.of("providerCode", "providerName", "licenceReference", "resultStatus", "providerReference",
                "asOf", "fetchedAt", "freshness", "warnings")) {
            if (rec.has(f) && !rec.get(f).isNull()) s.put(f, tree(rec.get(f)));
        }
        s.put("advisory", true);
        return s;
    }

    private Map<String, Object> valueChain(String cpRef, JsonNode profile, Read prof) {
        Map<String, Object> out = new LinkedHashMap<>();
        List<String> customers = new ArrayList<>(), suppliers = new ArrayList<>();
        if (profile != null) {
            for (JsonNode n : profile.path("keyCustomers")) if (!n.asText().isBlank()) customers.add(n.asText().strip());
            for (JsonNode n : profile.path("keySuppliers")) if (!n.asText().isBlank()) suppliers.add(n.asText().strip());
        }
        Map<String, Object> named = section(prof.ok() ? (customers.isEmpty() && suppliers.isEmpty() ? NOT_STATED : READ) : NOT_STATED,
                prof.source(), prof.ok() ? (customers.isEmpty() && suppliers.isEmpty()
                        ? "the borrower profile names no key customer or supplier" : null) : prof.reason());
        named.put("keyCustomers", customers);
        named.put("keySuppliers", suppliers);
        named.put("shareOfRevenue", NOT_STATED);
        named.put("shareNote", "The profile names them but states no share; Helix's spread carries no customer or supplier "
                + "concentration line, so a dependency share is NOT STATED.");
        out.put("named", named);

        // supply-chain programmes where this counterparty is the anchor (its suppliers / dealers) or a spoke
        Read progs = reads.get(Upstream.ORIGINATION, "/api/scf/programs");
        Map<String, Object> scf = progs.ok() ? section(READ, progs.source(), null) : notStated(progs, "supply-chain programme");
        List<Map<String, Object>> asAnchor = new ArrayList<>(), asSpoke = new ArrayList<>();
        if (progs.ok() && progs.body().isArray()) {
            for (JsonNode p : progs.body()) {
                String scfRef = MemoryText.text(p, "scfRef");
                boolean anchor = cpRef.equalsIgnoreCase(String.valueOf(MemoryText.text(p, "anchorRef")));
                Read view = reads.get(Upstream.ORIGINATION, "/api/scf/programs/{r}", scfRef);
                if (!view.ok()) continue;
                JsonNode spokes = view.body().path("spokes");
                boolean spoke = false;
                for (JsonNode s : spokes) if (cpRef.equalsIgnoreCase(String.valueOf(MemoryText.text(s, "spokeRef")))) spoke = true;
                if (!anchor && !spoke) continue;
                Map<String, Object> m = new LinkedHashMap<>();
                m.put("scfRef", scfRef);
                m.put("programType", MemoryText.text(p, "programType"));
                m.put("status", MemoryText.text(p, "status"));
                m.put("anchorRef", MemoryText.text(p, "anchorRef"));
                m.put("anchorName", MemoryText.text(p, "anchorName"));
                Double limit = MemoryText.number(p, "programLimit");
                m.put("programLimit", limit);
                m.put("currency", MemoryText.text(p, "currency"));
                m.put("source", view.source());
                if (anchor) {
                    List<Map<String, Object>> rows = new ArrayList<>();
                    for (JsonNode s : spokes) {
                        Map<String, Object> r = new LinkedHashMap<>();
                        r.put("spokeRef", MemoryText.text(s, "spokeRef"));
                        r.put("spokeName", MemoryText.text(s, "spokeName"));
                        Double req = MemoryText.number(s, "requestedAmount");
                        r.put("requestedAmount", req);
                        r.put("approvedCap", MemoryText.number(s, "approvedCap"));
                        r.put("eligibilityResult", MemoryText.text(s, "eligibilityResult"));
                        r.put("shareOfProgramLimitPct", limit == null || limit <= 0 || req == null ? null
                                : Math.round(10000.0 * req / limit) / 100.0);
                        rows.add(r);
                    }
                    rows.sort((a, b) -> Double.compare(n(b.get("requestedAmount")), n(a.get("requestedAmount"))));
                    m.put("relation", "VENDOR".equals(MemoryText.text(p, "programType")) ? "SUPPLIERS" : "DEALERS / CUSTOMERS");
                    m.put("spokes", rows);
                    m.put("concentrationBasis", "Each spoke's requested amount as a share of the programme limit, both in "
                            + "the programme's own currency (origination's programme record).");
                    asAnchor.add(m);
                } else {
                    m.put("relation", "VENDOR".equals(MemoryText.text(p, "programType")) ? "SUPPLIER TO THE ANCHOR"
                            : "DEALER / CUSTOMER OF THE ANCHOR");
                    asSpoke.add(m);
                }
            }
        }
        scf.put("asAnchor", asAnchor);
        scf.put("asSpoke", asSpoke);
        if (progs.ok() && asAnchor.isEmpty() && asSpoke.isEmpty()) {
            scf.put("status", NOT_STATED);
            scf.put("reason", "the counterparty is neither the anchor nor a spoke of a supply-chain programme");
        }
        out.put("supplyChainProgrammes", scf);
        return out;
    }

    private static double n(Object o) {
        return o instanceof Number x ? x.doubleValue() : 0;
    }

    private Map<String, Object> projects(String cpRef) {
        Read apps = reads.get(Upstream.ORIGINATION, "/api/applications/by-counterparty/{r}", cpRef);
        Map<String, Object> out = apps.ok() || apps.notFound() ? section(READ, apps.source(), null) : notStated(apps, "application");
        List<Map<String, Object>> projects = new ArrayList<>();
        if (apps.ok() && apps.body().isArray()) {
            LocalDate today = LocalDate.now(ZoneOffset.UTC);
            for (JsonNode a : apps.body()) {
                String ref = MemoryText.text(a, "reference");
                if (ref == null) continue;
                List<PfMilestone> ms = milestones.findByApplicationReferenceOrderBySequenceAsc(ref);
                if (ms.isEmpty()) continue;
                Map<String, Object> p = new LinkedHashMap<>();
                p.put("applicationReference", ref);
                p.put("source", "/decision/api/pf/" + ref + "/milestones");
                List<Map<String, Object>> rows = new ArrayList<>();
                Map<String, BigDecimal[]> byCcy = new TreeMap<>();   // currency -> [planned, certified]
                int late = 0, overdue = 0;
                for (PfMilestone m : ms) {
                    Map<String, Object> r = new LinkedHashMap<>();
                    r.put("sequence", m.getSequence());
                    r.put("name", m.getName());
                    r.put("facilityRef", m.getFacilityRef());
                    r.put("plannedAmount", m.getPlannedAmount());
                    r.put("currency", m.getCurrency());
                    r.put("plannedDate", m.getPlannedDate() == null ? null : m.getPlannedDate().toString());
                    r.put("status", m.getStatus());
                    r.put("lieCertifiedAt", m.getLieCertifiedAt() == null ? null : m.getLieCertifiedAt().toString());
                    boolean certified = m.getLieCertifiedAt() != null;
                    String ccy = m.getCurrency() == null ? "NOT_STATED" : m.getCurrency();
                    BigDecimal[] t = byCcy.computeIfAbsent(ccy, k -> new BigDecimal[]{BigDecimal.ZERO, BigDecimal.ZERO});
                    BigDecimal amt = m.getPlannedAmount() == null ? BigDecimal.ZERO : m.getPlannedAmount();
                    t[0] = t[0].add(amt);
                    if (certified) t[1] = t[1].add(amt);
                    if (m.getPlannedDate() != null) {
                        if (certified) {
                            LocalDate on = m.getLieCertifiedAt().atZone(ZoneOffset.UTC).toLocalDate();
                            long days = ChronoUnit.DAYS.between(m.getPlannedDate(), on);
                            r.put("certifiedDaysAfterPlan", days);
                            if (days > 0) late++;
                        } else if (today.isAfter(m.getPlannedDate())) {
                            long days = ChronoUnit.DAYS.between(m.getPlannedDate(), today);
                            r.put("overdueDays", days);
                            overdue++;
                        }
                    }
                    rows.add(r);
                }
                p.put("milestones", rows);
                List<Map<String, Object>> fin = new ArrayList<>();
                for (Map.Entry<String, BigDecimal[]> en : byCcy.entrySet()) {
                    Map<String, Object> f = new LinkedHashMap<>();
                    f.put("currency", en.getKey());
                    f.put("plannedTotal", en.getValue()[0]);
                    f.put("certifiedTotal", en.getValue()[1]);
                    f.put("certifiedSharePct", en.getValue()[0].signum() == 0 ? null
                            : en.getValue()[1].multiply(BigDecimal.valueOf(100)).divide(en.getValue()[0], 2, java.math.RoundingMode.HALF_UP));
                    fin.add(f);
                }
                p.put("financialProgress", fin);
                p.put("financialProgressBasis", "The planned amounts of the milestones the lender's independent engineer has "
                        + "certified, as a share of all planned milestone amounts, per currency (decision-service's milestone "
                        + "record). It is NOT the LIE report's own financial progress figure.");
                p.put("milestonesCertifiedLate", late);
                p.put("milestonesOverdue", overdue);
                p.put("timeBasis", "Days between a milestone's planned date and its LIE certification (or today when it is "
                        + "past its planned date and not certified).");
                p.put("physicalProgress", NOT_STATED);
                p.put("costOverrun", NOT_STATED);
                p.put("lieReportNote", "Helix records the LIE's certification of each milestone, not the report's physical "
                        + "progress, cost-to-complete or overrun figures; those are NOT STATED.");
                projects.add(p);
            }
        }
        out.put("projects", projects);
        if (out.get("status").equals(READ) && projects.isEmpty()) {
            out.put("status", NOT_STATED);
            out.put("reason", "no deal of this counterparty carries project-finance milestones");
        }
        return out;
    }

    // ------------------------------------------------------------------ the industry view

    public Map<String, Object> industry(String sector, String jurisdiction, String segment, String actorHeader) {
        String actor = reader(actorHeader);
        if (sector == null || sector.isBlank()) throw ApiException.badRequest("sector is required");
        String sec = sector.strip();
        String jur = jurisdiction == null || jurisdiction.isBlank() ? com.helix.common.deployment.DeploymentDefaults.jurisdiction() : jurisdiction.strip();
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("sector", sec);
        out.put("jurisdiction", jur);
        out.put("segment", segment);

        // ---- Helix's own book: concentration line for the sector
        Read conc = reads.get(Upstream.PORTFOLIO, "/api/portfolio/concentration?jurisdiction={j}", jur);
        if (conc.ok()) {
            Map<String, Object> s = section(READ, conc.source(), null);
            JsonNode line = null;
            for (JsonNode l : conc.body().path("sector")) {
                if (sec.equalsIgnoreCase(MemoryText.text(l, "key")) || sec.equalsIgnoreCase(MemoryText.text(l, "label"))) line = l;
            }
            s.put("line", tree(line));
            for (String f : List.of("totalExposure", "capitalBase", "currency", "currencySource", "basis", "coveredExposureCount",
                    "excludedExposureCount", "warnings")) {
                s.put(f, tree(conc.body().get(f)));
            }
            if (line == null) {
                s.put("status", NOT_STATED);
                s.put("reason", "the book holds no booked exposure in " + sec + " for " + jur);
            }
            out.put("bookConcentration", s);
        } else {
            out.put("bookConcentration", notStated(conc, "concentration view"));
        }

        // ---- exposures and EWS signals in the sector
        Read exps = reads.get(Upstream.PORTFOLIO, "/api/portfolio/exposures");
        Read watch = reads.get(Upstream.PORTFOLIO, "/api/portfolio/ews/watchlist");
        Map<String, Object> ews;
        if (exps.ok() && watch.ok()) {
            ews = section(READ, watch.source() + " + " + exps.source(), null);
            java.util.Set<String> refs = new java.util.HashSet<>();
            Map<String, Map<String, Object>> byCcy = new TreeMap<>();
            int exposures = 0;
            for (JsonNode e : exps.body()) {
                if (!sec.equalsIgnoreCase(String.valueOf(MemoryText.text(e, "sector")))) continue;
                exposures++;
                refs.add(String.valueOf(MemoryText.text(e, "applicationReference")).toUpperCase(Locale.ROOT));
                String ccy = MemoryText.text(e, "currency") == null ? "NOT_STATED" : MemoryText.text(e, "currency");
                Map<String, Object> c = byCcy.computeIfAbsent(ccy, k -> {
                    Map<String, Object> m = new LinkedHashMap<>();
                    m.put("currency", k);
                    m.put("exposures", 0);
                    m.put("ead", 0.0);
                    return m;
                });
                c.put("exposures", (Integer) c.get("exposures") + 1);
                Double ead = MemoryText.number(e, "ead");
                if (ead != null) c.put("ead", (Double) c.get("ead") + ead);
            }
            Map<String, Integer> bySeverity = new TreeMap<>(), byType = new TreeMap<>();
            List<Map<String, Object>> open = new ArrayList<>();
            for (JsonNode w : watch.body()) {
                String ref = String.valueOf(MemoryText.text(w, "applicationReference")).toUpperCase(Locale.ROOT);
                if (!refs.contains(ref)) continue;
                bySeverity.merge(String.valueOf(MemoryText.text(w, "severity")), 1, Integer::sum);
                byType.merge(String.valueOf(MemoryText.text(w, "signalType")), 1, Integer::sum);
                if (open.size() < 10) {
                    Map<String, Object> m = new LinkedHashMap<>();
                    for (String f : List.of("applicationReference", "counterpartyName", "signalType", "severity", "status", "rationale")) {
                        m.put(f, MemoryText.text(w, f));
                    }
                    open.add(m);
                }
            }
            ews.put("bookedExposures", exposures);
            ews.put("exposureByCurrency", new ArrayList<>(byCcy.values()));
            ews.put("exposureBasis", "Booked EAD in the sector per currency (portfolio-service exposures); never added across "
                    + "currencies. The concentration line above states one currency with its basis.");
            ews.put("signalsBySeverity", bySeverity);
            ews.put("signalsByType", byType);
            ews.put("signals", open);
            ews.put("basis", "Counted from portfolio-service's watchlist for the exposures booked in this sector.");
        } else {
            Read bad = exps.ok() ? watch : exps;
            ews = notStated(bad, "exposure or watchlist record");
        }
        out.put("ews", ews);

        // ---- Helix's own peer cohort
        if (segment != null && !segment.isBlank()) {
            Read peers = reads.get(Upstream.PORTFOLIO, "/api/peers?segment={s}&sector={c}", segment.strip(), sec);
            if (peers.ok()) {
                Map<String, Object> s = section(READ, peers.source(), null);
                for (String f : List.of("cohortSize", "gradeMix", "metrics", "eadCurrency", "eadBasis", "note", "warnings", "basis")) {
                    s.put(f, tree(peers.body().get(f)));
                }
                if (peers.body().path("cohortSize").asInt() == 0) {
                    s.put("status", NOT_STATED);
                    s.put("reason", "the book holds no booked peer in " + segment + " · " + sec);
                }
                out.put("bookPeers", s);
            } else {
                out.put("bookPeers", notStated(peers, "peer cohort"));
            }
        } else {
            out.put("bookPeers", section(NOT_STATED, "/portfolio/api/peers", "a segment is needed to form a peer cohort"));
        }

        // ---- AI CAM: the sector-knowledge guide its business admin accepted, and its signed-memo peers
        out.put("aiCamGuide", aiCamGuide(sec, actor));
        out.put("industryOutlook", industryOutlook(sec, jur));
        out.put("aiCamPeers", section(NOT_STATED, null, "AI CAM serves its peer figures from signed memos only to its own "
                + "services (the peer-candidates route is service-only), and CPS reaches AI CAM as a named person, so "
                + "they are not read here. The book's own peer cohort is shown instead."));
        out.put("statement", STATEMENT);
        out.put("advisory", true);
        out.put("readAt", Instant.now().toString());
        return out;
    }

    /**
     * U3 lane c: the bank's INDUSTRY_OUTLOOK notes for the sector, quoted verbatim — the notes in force (not
     * {@code active: false}) whose sector is exactly this one and whose scope is every jurisdiction or this one, newest
     * source date first. A record that fails the grammar on read is listed under {@code held} with its problems, never
     * quoted. None held: NOT_STATED with the reason; config-service unreadable: NOT_STATED with its message (the view
     * stays 200). Nothing is summarised, ranked or scored.
     */
    private Map<String, Object> industryOutlook(String sec, String jur) {
        String source = "/config/api/masters/" + com.helix.common.policy.IndustryOutlookNotes.MASTER_TYPE;
        List<com.helix.decision.client.UpstreamClient.MasterRecordDto> recs;
        try {
            recs = upstream.mastersStrict(com.helix.common.policy.IndustryOutlookNotes.MASTER_TYPE);
        } catch (ApiException e) {
            return section(NOT_STATED, source, e.getMessage());
        }
        LocalDate today = com.helix.common.policy.IndustryOutlookNotes.todayUtc();
        List<com.helix.common.policy.IndustryOutlookNotes.Note> quoted = new ArrayList<>();
        Map<com.helix.common.policy.IndustryOutlookNotes.Note, String> scopeOf = new java.util.IdentityHashMap<>();
        List<Map<String, Object>> held = new ArrayList<>();
        for (var r : recs) {
            String scope = r.jurisdiction() == null || r.jurisdiction().isBlank() ? null : r.jurisdiction().strip();
            if (scope != null && !scope.equalsIgnoreCase(jur)) continue;
            var parsed = com.helix.common.policy.IndustryOutlookNotes.parse(r.recordKey(), r.payload(), today);
            if (parsed.held()) {
                Object rs = r.payload() == null ? null : r.payload().get("sector");
                if (rs != null && sec.equals(String.valueOf(rs).strip())) {
                    Map<String, Object> h = new LinkedHashMap<>();
                    h.put("noteCode", r.recordKey());
                    h.put("scope", scope == null ? "ALL" : scope);
                    h.put("problems", parsed.problems());
                    held.add(h);
                }
                continue;
            }
            var n = parsed.note();
            if (!n.active() || !sec.equals(n.sector())) continue;
            quoted.add(n);
            scopeOf.put(n, scope == null ? "ALL" : scope);
        }
        quoted.sort(java.util.Comparator.comparing(com.helix.common.policy.IndustryOutlookNotes.Note::sourceDate).reversed()
                .thenComparing(com.helix.common.policy.IndustryOutlookNotes.Note::code));
        Map<String, Object> s;
        if (quoted.isEmpty()) {
            s = section(NOT_STATED, source, "Helix holds no INDUSTRY_OUTLOOK note for " + sec + " in " + jur
                    + (held.isEmpty() ? "" : "; " + held.size() + " note(s) held, not quoted (see held)"));
        } else {
            s = section(READ, source, null);
            List<Map<String, Object>> notes = new ArrayList<>();
            for (var n : quoted) {
                Map<String, Object> m = new LinkedHashMap<>();
                m.put("noteCode", n.code());
                m.put("scope", scopeOf.get(n));
                m.put("sector", n.sector());
                m.put("headline", n.headline());
                m.put("text", n.text());
                m.put("source", n.source());
                m.put("sourceDate", n.sourceDate().toString());
                m.put("outlook", n.outlook());
                m.put("reviewBy", n.reviewBy() == null ? null : n.reviewBy().toString());
                m.put("reviewOverdue", n.reviewOverdue(today));
                m.put("illustrative", n.illustrative());
                m.put("modelDrafted", false);
                notes.add(m);
            }
            s.put("notes", notes);
        }
        if (!held.isEmpty()) s.put("held", held);
        return s;
    }

    private Map<String, Object> aiCamGuide(String sector, String actor) {
        String industry = aicamProps.getIndustryMap().get(sector.toUpperCase(Locale.ROOT));
        String src = "AI CAM /api/knowledge/guides";
        if (industry == null) {
            return section(NOT_STATED, null, "sector " + sector + " has no AI CAM industry mapping (helix.aicam.industry-map)");
        }
        String sectorCode = null;
        List<Object> rows;
        try {
            rows = aicam.publishedIndustries(actor);
        } catch (ApiException e) {
            return section(NOT_STATED, src, e.getMessage());
        }
        for (Object o : rows) {
            if (o instanceof Map<?, ?> m && industry.equalsIgnoreCase(String.valueOf(m.get("industry_code")))) {
                sectorCode = String.valueOf(m.get("sector_code"));
            }
        }
        List<Map<String, Object>> guides = new ArrayList<>();
        List<String> tried = new ArrayList<>();
        List<String> ids = new ArrayList<>();
        if (sectorCode != null) ids.add("sector-" + sectorCode);
        ids.add("sub-" + industry);
        for (String id : ids) {
            tried.add(id);
            Map<String, Object> g;
            try {
                g = aicam.knowledgeGuide(id, actor);
            } catch (ApiException e) {
                continue;
            }
            Object v = g.get("version_no");
            int version = v instanceof Number num ? num.intValue() : 0;
            if (version <= 0) continue;
            Map<String, Object> m = new LinkedHashMap<>();
            m.put("guideId", g.get("guide_id"));
            m.put("scope", g.get("scope"));
            m.put("name", g.get("name"));
            m.put("versionNo", version);
            m.put("updatedAt", g.get("updated_at"));
            m.put("updatedBy", g.get("updated_by"));
            List<Map<String, Object>> sections = new ArrayList<>();
            Object content = g.get("content");
            Map<?, ?> secs = content instanceof Map<?, ?> c && c.get("sections") instanceof Map<?, ?> s ? s : Map.of();
            String overview = content instanceof Map<?, ?> c ? String.valueOf(c.get("overview") == null ? "" : c.get("overview")) : "";
            Map<String, String> names = new LinkedHashMap<>();
            if (g.get("sections_meta") instanceof List<?> meta) {
                for (Object x : meta) if (x instanceof Map<?, ?> mm) names.put(String.valueOf(mm.get("code")), String.valueOf(mm.get("name")));
            }
            for (Map.Entry<?, ?> en : secs.entrySet()) {
                String text = en.getValue() == null ? "" : String.valueOf(en.getValue());
                if (text.isBlank()) continue;
                Map<String, Object> sm = new LinkedHashMap<>();
                sm.put("code", String.valueOf(en.getKey()));
                sm.put("name", names.getOrDefault(String.valueOf(en.getKey()), String.valueOf(en.getKey())));
                sm.put("text", MemoryText.cut(text, 4000));
                sections.add(sm);
            }
            m.put("overview", MemoryText.cut(overview, 4000));
            m.put("sections", sections);
            guides.add(m);
        }
        Map<String, Object> out = section(guides.isEmpty() ? NOT_STATED : READ, src, guides.isEmpty()
                ? "AI CAM holds no accepted guide for " + industry + (sectorCode == null ? "" : " or its sector " + sectorCode)
                + " (tried " + String.join(", ", tried) + ")" : null);
        out.put("aiCamIndustry", industry);
        out.put("aiCamSector", sectorCode);
        out.put("guides", guides);
        out.put("note", "Accepted into AI CAM's knowledge base by its business admin (AI CAM's knowledge base carries no "
                + "maker-checker of its own). Guides hold no borrower name.");
        return out;
    }

    // ------------------------------------------------------------------ the narrative

    private record Fact(int marker, String label, String text, String source) {
    }

    public Map<String, Object> narrative(String counterpartyRef, boolean includeIndustry, String actorHeader) {
        String actor = reader(actorHeader);
        persons.requirePerson(actor, "requesting a company narrative");
        Map<String, Object> p = profile(counterpartyRef, actor);
        Map<String, Object> ind = null;
        String sector = p.get("sector") == null ? null : String.valueOf(p.get("sector"));
        if (includeIndustry && sector != null) ind = industry(sector, String.valueOf(p.get("jurisdiction")),
                p.get("segment") == null ? null : String.valueOf(p.get("segment")), actor);
        List<Fact> facts = facts(p, ind);
        String sha = MemoryText.sha256(facts.stream().map(f -> f.label() + "\u0001" + f.text()).reduce("", (a, b) -> a + "\u0002" + b));
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("counterpartyRef", p.get("counterpartyRef"));
        out.put("legalName", p.get("legalName"));
        out.put("sector", sector);
        out.put("includeIndustry", includeIndustry && ind != null);
        out.put("advisory", true);
        out.put("factsSha256", sha);
        List<Map<String, Object>> factViews = new ArrayList<>();
        for (Fact f : facts) {
            Map<String, Object> m = new LinkedHashMap<>();
            m.put("marker", "P" + f.marker());
            m.put("label", f.label());
            m.put("quote", f.text());
            m.put("source", f.source());
            factViews.add(m);
        }
        out.put("statement", "Advisory: drafted only from the numbered facts Helix holds, each quoted from its owning read. "
                + "It moves no figure, rating or status; a named person other than the requester confirms or rejects it.");
        if (facts.isEmpty()) {
            Abstention a = Abstention.missing("Helix holds no fact about this counterparty to narrate", List.of("facts"));
            return save(out, "ABSTAINED", "Not drafted: no fact is held", factViews, null, a, null, false, actor, sha);
        }
        boolean capabilityOn;
        try {
            capabilityOn = governance.isEnabled(AiCapability.COMPANY_INTEL, null);
        } catch (Exception e) {
            capabilityOn = false;
        }
        out.put("aiCapabilityEnabled", capabilityOn);
        out.put("providerConfigured", llm.enabled());
        if (!capabilityOn || !llm.enabled()) {
            String label = !capabilityOn ? "AI suggestions are off for company-intel: the facts with their sources, no drafted narrative"
                    : "No model is configured (provider none): the facts with their sources, no drafted narrative";
            return save(out, "FACTS_ONLY", label, factViews, null, null, null, false, actor, sha);
        }
        String system = "You write a short, neutral company profile for a credit officer (capability=" + CAPABILITY + "). "
                + "Use ONLY the numbered facts supplied; each quotes a record Helix holds. Never use outside knowledge, "
                + "never estimate a figure the facts do not state, never recommend a credit decision. End EVERY sentence "
                + "with the marker of each fact it rests on, for example [P1] or [P2][P3]. State figures exactly as the "
                + "fact states them. If the facts are too thin to narrate, reply: ABSTAIN(MISSING_INFORMATION): why. At most "
                + "six sentences.";
        StringBuilder user = new StringBuilder("Counterparty: ").append(PromptFence.plain(String.valueOf(p.get("legalName")), 200))
                .append("\n\nFacts:\n");
        for (Fact f : facts) {
            user.append("[P").append(f.marker()).append("]\n").append(PromptFence.document("P" + f.marker() + " · " + f.label(),
                    f.text())).append("\n");
        }
        LlmResult r;
        try {
            r = llm.complete(LlmRequest.of(CAPABILITY, system, user.toString(), String.valueOf(p.get("counterpartyRef"))));
            if (r == null) r = LlmResult.notConfigured();
        } catch (Exception e) {
            r = LlmResult.failed(e.getMessage());
        }
        LlmSafety safety = r.configured() || r.error() != null ? r.safetyOrNone() : null;
        if (!r.usable()) {
            String label = safety != null && safety.quarantined()
                    ? "The model's narrative was withheld by the AI-safety screen (" + safety.quarantineReason() + "): the facts are shown"
                    : safety != null && safety.egressRefused() ? "The model call was refused by the egress allow-list: the facts are shown"
                    : "The model did not answer (" + (r.error() == null ? "no answer" : MemoryText.cut(r.error(), 160)) + "): the facts are shown";
            return save(out, "FACTS_ONLY", label, factViews, null, null, safety, safety != null && !safety.egressRefused(), actor, sha);
        }
        Abstention modelAbst = r.safetyOrNone().abstention();
        if (modelAbst != null) {
            return save(out, "ABSTAINED", "The model abstained: " + modelAbst.reason(), factViews, null, modelAbst, safety, true, actor, sha);
        }
        CitedAnswerCheck.Outcome verdict = CitedAnswerCheck.check(r.text(), facts.size(), m -> facts.get(m - 1).text());
        if (!verdict.ok()) {
            Abstention a = Abstention.missing("The drafted narrative is not shown: " + verdict.failure()
                    + ". Every sentence must cite a fact that states it", List.of("drafted narrative"));
            return save(out, "ABSTAINED", "Not drafted: the narrative did not cite what it said; the facts are shown",
                    factViews, null, a, safety, true, actor, sha);
        }
        List<Map<String, Object>> drafted = new ArrayList<>();
        for (CitedAnswerCheck.Sentence s : verdict.sentences()) {
            List<Map<String, Object>> cites = new ArrayList<>();
            for (int m : s.markers()) cites.add(factViews.get(m - 1));
            Map<String, Object> sv = new LinkedHashMap<>();
            sv.put("text", s.text());
            sv.put("citations", cites);
            drafted.add(sv);
        }
        return save(out, "DRAFTED", "Drafted by a model from the cited facts only; every sentence cites its fact", factViews,
                drafted, null, safety, true, actor, sha);
    }

    /** The numbered facts a narrative may rest on — each a quoted figure or statement with its source. */
    private List<Fact> facts(Map<String, Object> p, Map<String, Object> ind) {
        List<Fact> out = new ArrayList<>();
        Map<?, ?> company = (Map<?, ?>) p.get("company");
        Map<?, ?> cf = company.get("facts") instanceof Map<?, ?> m ? m : Map.of();
        add(out, "Company", "The counterparty " + cf.get("legalName") + " (" + cf.get("reference") + ") is a " + str(cf.get("segment"))
                + " counterparty in the " + str(cf.get("sector")) + " sector, jurisdiction " + str(cf.get("jurisdiction"))
                + "; lifecycle " + str(cf.get("lifecycleStatus")) + ", KYC " + str(cf.get("kycStatus")) + ".", (String) company.get("source"));
        Map<?, ?> prof = (Map<?, ?>) p.get("profile");
        if (READ.equals(prof.get("status")) && prof.get("facts") instanceof Map<?, ?> pf && !pf.isEmpty()) {
            List<String> bits = new ArrayList<>();
            for (Map.Entry<?, ?> e : pf.entrySet()) {
                if (bits.size() >= 8) break;
                bits.add(com.helix.common.web.HumanText.label(String.valueOf(e.getKey())) + " " + com.helix.common.web.HumanText.value(e.getValue()));
            }
            add(out, "Borrower profile", "The borrower profile states: " + String.join("; ", bits) + ".", (String) prof.get("source"));
        }
        Map<?, ?> own = (Map<?, ?>) p.get("ownership");
        if (READ.equals(own.get("status")) && own.get("nodes") instanceof List<?> nodes) {
            List<String> ubos = new ArrayList<>();
            for (Object o : nodes) {
                if (o instanceof Map<?, ?> n && Boolean.TRUE.equals(n.get("ubo"))) {
                    ubos.add(n.get("name") + " (" + MemoryText.plain(n(n.get("effectiveOwnership")) * 100) + " percent effective)");
                }
            }
            add(out, "Ownership", ubos.isEmpty() ? "The resolved ownership graph names no beneficial owner above the threshold."
                    : "The resolved ownership graph names as beneficial owners: " + String.join(", ", ubos) + ".", (String) own.get("source"));
        }
        Map<?, ?> grp = (Map<?, ?>) p.get("group");
        if (READ.equals(grp.get("status")) && grp.get("group") instanceof Map<?, ?> g) {
            add(out, "Group", "The counterparty belongs to group " + g.get("name") + " (" + g.get("reference") + ").", (String) grp.get("source"));
        }
        Map<?, ?> scr = (Map<?, ?>) p.get("screening");
        if (READ.equals(scr.get("status")) && scr.get("hits") instanceof List<?> hits) {
            long open = hits.stream().filter(h -> h instanceof Map<?, ?> m && m.get("disposition") == null).count();
            add(out, "Screening", "Screening recorded " + hits.size() + " hit(s), " + open + " without a disposition.", (String) scr.get("source"));
        }
        Map<?, ?> er = (Map<?, ?>) p.get("externalRatings");
        if (READ.equals(er.get("status")) && er.get("ratings") instanceof List<?> rs) {
            List<String> bits = new ArrayList<>();
            for (Object o : rs) {
                if (o instanceof Map<?, ?> m && bits.size() < 4) bits.add(m.get("agencyName") + " " + m.get("agencyScaleValue")
                        + (m.get("outlook") == null ? "" : " outlook " + m.get("outlook")) + " (" + m.get("acceptanceStatus") + ")");
            }
            add(out, "External ratings", "External ratings held: " + String.join("; ", bits) + ".", (String) er.get("source"));
        }
        Map<?, ?> lit = (Map<?, ?>) p.get("litigation");
        if (READ.equals(lit.get("status")) && lit.get("statedInProfile") != null) {
            add(out, "Litigation", "The borrower profile states pending litigation: " + lit.get("statedInProfile"),
                    (String) (lit.get("profileSource") != null ? lit.get("profileSource") : lit.get("source")));
        }
        Map<?, ?> vc = (Map<?, ?>) p.get("valueChain");
        Map<?, ?> named = (Map<?, ?>) vc.get("named");
        if (READ.equals(named.get("status"))) {
            add(out, "Value chain", "The profile names key customers " + listOf(named.get("keyCustomers")) + " and key suppliers "
                    + listOf(named.get("keySuppliers")) + "; it states no share of revenue.", (String) named.get("source"));
        }
        Map<?, ?> proj = (Map<?, ?>) p.get("projects");
        if (READ.equals(proj.get("status")) && proj.get("projects") instanceof List<?> pl) {
            for (Object o : pl) {
                if (!(o instanceof Map<?, ?> pm)) continue;
                List<String> fin = new ArrayList<>();
                if (pm.get("financialProgress") instanceof List<?> fl) {
                    for (Object x : fl) if (x instanceof Map<?, ?> fm) fin.add(fm.get("currency") + " " + plainOf(fm.get("certifiedTotal"))
                            + " of " + plainOf(fm.get("plannedTotal")) + " certified");
                }
                add(out, "Project " + pm.get("applicationReference"), "Project milestones of " + pm.get("applicationReference") + ": "
                        + String.join("; ", fin) + "; " + pm.get("milestonesCertifiedLate") + " certified after plan, "
                        + pm.get("milestonesOverdue") + " overdue.", (String) pm.get("source"));
            }
        }
        if (ind != null) {
            Map<?, ?> conc = (Map<?, ?>) ind.get("bookConcentration");
            if (READ.equals(conc.get("status")) && conc.get("line") instanceof Map<?, ?> line) {
                add(out, "Book concentration", "The bank's book holds " + conc.get("currency") + " " + plainOf(line.get("exposure"))
                        + " in " + ind.get("sector") + ", " + MemoryText.plain(Math.round(n(line.get("share")) * 10000) / 100.0)
                        + " percent of the book, band " + line.get("band") + ".", (String) conc.get("source"));
            }
            Map<?, ?> ews = (Map<?, ?>) ind.get("ews");
            if (READ.equals(ews.get("status"))) {
                add(out, "Sector EWS", "Early-warning signals on the sector's booked exposures by severity: "
                        + (ews.get("signalsBySeverity") instanceof Map<?, ?> m && !m.isEmpty() ? com.helix.common.web.HumanText.pairs(m) : "none")
                        + ".", (String) ews.get("source"));
            }
            Map<?, ?> guide = (Map<?, ?>) ind.get("aiCamGuide");
            if (READ.equals(guide.get("status")) && guide.get("guides") instanceof List<?> gl) {
                for (Object o : gl) {
                    if (!(o instanceof Map<?, ?> gm)) continue;
                    String overview = String.valueOf(gm.get("overview") == null ? "" : gm.get("overview"));
                    if (!overview.isBlank()) add(out, "Sector guide " + gm.get("name") + " v" + gm.get("versionNo"),
                            MemoryText.cut(overview, 1200), (String) guide.get("source"));
                }
            }
            // U3 lane c: each quoted industry outlook note is one fenced, citable fact (with none in force, nothing).
            Map<?, ?> outlook = ind.get("industryOutlook") instanceof Map<?, ?> m ? m : Map.of();
            if (READ.equals(outlook.get("status")) && outlook.get("notes") instanceof List<?> nl) {
                for (Object o : nl) {
                    if (!(o instanceof Map<?, ?> nm)) continue;
                    String text = nm.get("headline") + ". " + MemoryText.cut(String.valueOf(nm.get("text")), 1200)
                            + (nm.get("outlook") == null ? "" : " Outlook: " + nm.get("outlook") + ".")
                            + (Boolean.TRUE.equals(nm.get("reviewOverdue")) ? " Review overdue." : "");
                    add(out, "Industry note " + nm.get("noteCode") + " (" + nm.get("source") + ", " + nm.get("sourceDate") + ")",
                            text, "/config/api/masters/" + com.helix.common.policy.IndustryOutlookNotes.MASTER_TYPE + "/"
                                    + nm.get("noteCode"));
                }
            }
        }
        return out;
    }

    private static void add(List<Fact> out, String label, String text, String source) {
        out.add(new Fact(out.size() + 1, label, text, source));
    }

    private static String str(Object o) {
        return o == null ? "not stated" : String.valueOf(o).replace('_', ' ').toLowerCase(Locale.ROOT);
    }

    private static String listOf(Object o) {
        if (!(o instanceof List<?> l) || l.isEmpty()) return "(none)";
        return com.helix.common.web.HumanText.list(l);
    }

    private static String plainOf(Object o) {
        if (o instanceof Number n) return MemoryText.plain(n.doubleValue());
        return String.valueOf(o);
    }

    private Map<String, Object> save(Map<String, Object> out, String mode, String label, List<Map<String, Object>> facts,
                                     List<Map<String, Object>> drafted, Abstention abstention, LlmSafety safety,
                                     boolean modelCalled, String actor, String sha) {
        out.put("mode", mode);
        out.put("modeLabel", label);
        out.put("narrative", drafted);
        out.put("facts", facts);
        out.put("abstention", abstention == null ? null : abstention.toMap());
        Map<String, Object> ps = LlmSafety.block(safety, abstention == null || Abstention.BY_MODEL.equals(abstention.by())
                ? List.of() : List.of(abstention));
        out.put("promptSafety", ps);
        boolean llmDrafted = "DRAFTED".equals(mode);
        out.put("llmDrafted", llmDrafted);
        out.put("modelCalled", modelCalled);
        return tx.execute(st -> {
            CompanyIntelNarrative n = new CompanyIntelNarrative();
            n.setCounterpartyRef(String.valueOf(out.get("counterpartyRef")));
            n.setSector(out.get("sector") == null ? null : String.valueOf(out.get("sector")));
            n.setRequestedBy(actor);
            n.setMode(mode);
            n.setLlmDrafted(llmDrafted);
            n.setAdvisory(true);
            n.setStatus("DRAFT");
            n.setFactsSha256(sha);
            n.setResult(new LinkedHashMap<>(out));
            CompanyIntelNarrative row = narratives.save(n);
            Map<String, Object> detail = new LinkedHashMap<>();
            detail.put("mode", mode);
            detail.put("advisory", true);
            detail.put("facts", facts.size());
            detail.put("factsSha256", sha);
            if (abstention != null) detail.put("abstention", abstention.toMap());
            if (ps != null) detail.put("promptSafety", ps);
            audit.advisory(llmDrafted, CAPABILITY, "COMPANY_INTEL_NARRATIVE_DRAFTED", "CompanyIntel", "narrative-" + row.getId(),
                    "Company narrative for " + out.get("counterpartyRef") + " (" + mode + ")", detail);
            return view(row);
        });
    }

    Map<String, Object> view(CompanyIntelNarrative n) {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("id", n.getId());
        m.putAll(n.getResult() == null ? Map.of() : n.getResult());
        m.put("status", n.getStatus());
        m.put("requestedBy", n.getRequestedBy());
        m.put("requestedAt", n.getRequestedAt() == null ? null : n.getRequestedAt().toString());
        m.put("reviewedBy", n.getReviewedBy());
        m.put("reviewedAt", n.getReviewedAt() == null ? null : n.getReviewedAt().toString());
        m.put("reviewNote", n.getReviewNote());
        return m;
    }

    public List<Map<String, Object>> narratives(String counterpartyRef, String actorHeader) {
        reader(actorHeader);
        List<Map<String, Object>> out = new ArrayList<>();
        for (CompanyIntelNarrative n : narratives.findByCounterpartyRefOrderByIdDesc(counterpartyRef)) out.add(view(n));
        return out;
    }

    public Map<String, Object> review(Long id, String decision, String note, String actorHeader) {
        String actor = reader(actorHeader);
        persons.requirePerson(actor, "reviewing a company narrative");
        String d = decision == null ? "" : decision.strip().toUpperCase(Locale.ROOT);
        if (!d.equals("CONFIRM") && !d.equals("REJECT")) throw ApiException.badRequest("decision must be CONFIRM or REJECT");
        if (d.equals("REJECT") && (note == null || note.isBlank())) throw ApiException.badRequest("a reason is required to reject");
        return tx.execute(st -> {
            // G1: two reviewers deciding the same DRAFT at once — the second waits, then reads the first's decision (409).
            keyedLock.lock("company-intel-narrative", id);
            CompanyIntelNarrative n = narratives.findById(id).orElseThrow(() -> ApiException.notFound("No company narrative " + id));
            if (!"DRAFT".equals(n.getStatus())) throw ApiException.conflict("Company narrative " + id + " is already " + n.getStatus());
            if (DecisionMemoryScope.same(actor, n.getRequestedBy())) {
                throw ApiException.forbiddenAutonomy("'" + actor + "' requested company narrative " + id
                        + "; a different person reviews it (requester ≠ reviewer)");
            }
            n.setStatus(d.equals("CONFIRM") ? "CONFIRMED" : "REJECTED");
            n.setReviewedBy(actor);
            n.setReviewedAt(Instant.now());
            n.setReviewNote(note == null ? null : MemoryText.cut(note.strip(), 1000));
            CompanyIntelNarrative saved = narratives.save(n);
            audit.human(actor, d.equals("CONFIRM") ? "COMPANY_INTEL_NARRATIVE_CONFIRMED" : "COMPANY_INTEL_NARRATIVE_REJECTED",
                    "CompanyIntel", "narrative-" + id, "Company narrative " + id + " for " + n.getCounterpartyRef() + " "
                            + saved.getStatus().toLowerCase(Locale.ROOT), Map.of("advisory", true,
                            "note", note == null ? "" : note.strip()));
            return view(saved);
        });
    }

    /** Package view for the memory entries a profile shows (kept here so the screen reads one place). */
    static boolean isDecision(DecisionMemoryEntry e) {
        return DecisionMemoryEntry.KIND_DECISION.equals(e.getKind());
    }
}
