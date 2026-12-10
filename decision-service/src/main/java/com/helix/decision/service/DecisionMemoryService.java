package com.helix.decision.service;

import com.fasterxml.jackson.databind.JsonNode;
import com.helix.common.web.ApiException;
import com.helix.decision.client.IntelReadClient;
import com.helix.decision.client.IntelReadClient.Read;
import com.helix.decision.client.IntelReadClient.Upstream;
import com.helix.decision.dto.RationaleDtos.Precedent;
import com.helix.decision.dto.RationaleDtos.PrecedentSet;
import com.helix.decision.entity.DecisionMemoryEntry;
import com.helix.decision.entity.DecisionMemoryPassage;
import com.helix.decision.repo.DecisionMemoryEntryRepository;
import com.helix.decision.repo.DecisionMemoryPassageRepository;
import org.springframework.stereotype.Service;

import java.time.Duration;
import java.time.Instant;
import java.time.LocalDate;
import java.time.ZoneOffset;
import java.time.ZonedDateTime;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.TreeMap;
import java.util.stream.Collectors;

/**
 * The decision memory (F2): search with filters and lexical ranking, entry detail, related-entity discovery,
 * precedents for a live case, and deterministic analytics — every result limited to the reader's scope
 * ({@link DecisionMemoryScope}) and stating it. READ-ONLY over the rows of record: nothing here moves a decision, a
 * figure or a status (the index it reads is derived, {@link DecisionMemoryIndexer}). Not {@code @Transactional}: the
 * owners' reads happen with no transaction open.
 */
@Service
public class DecisionMemoryService {

    static final String STATEMENT = "Decision memory: read-only over past decisions, amendments and closures, within "
            + "your scope. It moves no decision, figure or status; the decision and proposal version it cites are the "
            + "record.";
    static final Set<String> SANCTIONED = Set.of("APPROVE", "CONDITIONAL_APPROVE", "APPROVED");

    private final DecisionMemoryIndexer indexer;
    private final DecisionMemoryScope scopes;
    private final DecisionMemoryEntryRepository entries;
    private final DecisionMemoryPassageRepository passages;
    private final PrecedentRetrievalService precedents;
    private final IntelReadClient reads;

    public DecisionMemoryService(DecisionMemoryIndexer indexer, DecisionMemoryScope scopes,
                                 DecisionMemoryEntryRepository entries, DecisionMemoryPassageRepository passages,
                                 PrecedentRetrievalService precedents, IntelReadClient reads) {
        this.indexer = indexer;
        this.scopes = scopes;
        this.entries = entries;
        this.passages = passages;
        this.precedents = precedents;
        this.reads = reads;
    }

    /** The filters every read takes. */
    public record Filters(String q, String kind, String outcome, String segment, String sector, String grade,
                          String authority, String requestType, String counterpartyRef, LocalDate from, LocalDate to,
                          Double minAmount, Double maxAmount, String currency, Integer limit) {

        public static Filters none() {
            return new Filters(null, null, null, null, null, null, null, null, null, null, null, null, null, null, null);
        }

        Map<String, Object> view() {
            Map<String, Object> m = new LinkedHashMap<>();
            put(m, "q", q);
            put(m, "kind", kind);
            put(m, "outcome", outcome);
            put(m, "segment", segment);
            put(m, "sector", sector);
            put(m, "grade", grade);
            put(m, "authority", authority);
            put(m, "requestType", requestType);
            put(m, "counterpartyRef", counterpartyRef);
            put(m, "from", from == null ? null : from.toString());
            put(m, "to", to == null ? null : to.toString());
            put(m, "minAmount", minAmount);
            put(m, "maxAmount", maxAmount);
            put(m, "currency", currency);
            return m;
        }

        private static void put(Map<String, Object> m, String k, Object v) {
            if (v != null && !(v instanceof String s && s.isBlank())) m.put(k, v);
        }
    }

    // ------------------------------------------------------------------ scope + the scoped pool

    /** The scoped pool after the facet filters (not the text query), and how many the amount band left out. */
    record Pool(DecisionMemoryScope.Scope scope, List<DecisionMemoryEntry> rows, int otherCurrency) {
    }

    Pool pool(Filters f, String actor) {
        DecisionMemoryScope.Scope scope = scopes.resolve(actor);
        if ((f.minAmount() != null || f.maxAmount() != null) && (f.currency() == null || f.currency().isBlank())) {
            throw ApiException.badRequest("An amount band is stated in one currency: give currency with minAmount / maxAmount");
        }
        if (f.from() != null && f.to() != null && f.to().isBefore(f.from())) {
            throw ApiException.badRequest("to (" + f.to() + ") is before from (" + f.from() + ")");
        }
        indexer.refresh(false);
        List<DecisionMemoryEntry> out = new ArrayList<>();
        int otherCcy = 0;
        for (DecisionMemoryEntry e : entries.findAll()) {
            if (!scope.admits(e)) continue;
            if (!eq(f.kind(), e.getKind()) || !outcomeMatches(f.outcome(), e.getOutcome()) || !eq(f.segment(), e.getSegment())
                    || !eq(f.sector(), e.getSector()) || !eq(f.grade(), e.getFinalGrade()) || !eq(f.authority(), e.getAuthority())
                    || !eq(f.requestType(), e.getRequestType()) || !eq(f.counterpartyRef(), e.getCounterpartyRef())) {
                continue;
            }
            LocalDate day = e.getDecidedAt() == null ? null : e.getDecidedAt().atZone(ZoneOffset.UTC).toLocalDate();
            if (f.from() != null && (day == null || day.isBefore(f.from()))) continue;
            if (f.to() != null && (day == null || day.isAfter(f.to()))) continue;
            if (f.minAmount() != null || f.maxAmount() != null) {
                if (e.getCurrency() == null || !e.getCurrency().equalsIgnoreCase(f.currency().strip())) {
                    otherCcy++;
                    continue;
                }
                if (e.getAmount() == null) continue;
                if (f.minAmount() != null && e.getAmount() < f.minAmount()) continue;
                if (f.maxAmount() != null && e.getAmount() > f.maxAmount()) continue;
            }
            out.add(e);
        }
        return new Pool(scope, out, otherCcy);
    }

    private static boolean eq(String want, String have) {
        return want == null || want.isBlank() || (have != null && have.equalsIgnoreCase(want.strip()));
    }

    /** {@code SANCTIONED} groups APPROVE / CONDITIONAL_APPROVE (and an APPROVED amendment); otherwise literal. */
    private static boolean outcomeMatches(String want, String have) {
        if (want == null || want.isBlank()) return true;
        if ("SANCTIONED".equalsIgnoreCase(want.strip())) return have != null && SANCTIONED.contains(have.toUpperCase(Locale.ROOT));
        return have != null && have.equalsIgnoreCase(want.strip());
    }

    // ------------------------------------------------------------------ status

    public Map<String, Object> status(String actor) {
        DecisionMemoryScope.Scope scope = scopes.resolve(actor);
        Map<String, Object> run = indexer.refresh(false);
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("scope", scope.view());
        m.put("index", run);
        int n = 0;
        Map<String, Integer> byKind = new TreeMap<>();
        Set<String> segments = new java.util.TreeSet<>(), sectors = new java.util.TreeSet<>(), grades = new java.util.TreeSet<>(),
                authorities = new java.util.TreeSet<>(), outcomes = new java.util.TreeSet<>(), currencies = new java.util.TreeSet<>();
        for (DecisionMemoryEntry e : entries.findAll()) {
            if (!scope.admits(e)) continue;
            n++;
            byKind.merge(e.getKind(), 1, Integer::sum);
            addIf(segments, e.getSegment());
            addIf(sectors, e.getSector());
            addIf(grades, e.getFinalGrade());
            addIf(authorities, e.getAuthority());
            addIf(outcomes, e.getOutcome());
            addIf(currencies, e.getCurrency());
        }
        m.put("entriesInScope", n);
        m.put("byKind", byKind);
        Map<String, Object> facets = new LinkedHashMap<>();
        facets.put("segments", segments);
        facets.put("sectors", sectors);
        facets.put("grades", grades);
        facets.put("authorities", authorities);
        facets.put("outcomes", outcomes);
        facets.put("currencies", currencies);
        facets.put("kinds", List.of(DecisionMemoryEntry.KIND_DECISION, DecisionMemoryEntry.KIND_AMENDMENT, DecisionMemoryEntry.KIND_CLOSURE));
        facets.put("requestTypes", List.of("NEW", "RENEWAL", "AMENDMENT", "CLOSURE", "NOT_STATED"));
        m.put("facets", facets);
        m.put("statement", STATEMENT);
        return m;
    }

    private static void addIf(Set<String> s, String v) {
        if (v != null && !v.isBlank()) s.add(v);
    }

    /** Rebuild the index now (every entry when {@code full}); the scope check first, so an unscoped caller learns nothing. */
    public Map<String, Object> reindex(boolean full, String actor) {
        scopes.resolve(actor);
        return indexer.refresh(full);
    }

    // ------------------------------------------------------------------ search

    public Map<String, Object> search(Filters f, String actor) {
        Pool pool = pool(f, actor);
        int limit = f.limit() == null ? 50 : Math.max(1, Math.min(f.limit(), 200));
        Map<Long, List<DecisionMemoryPassage>> ps = passagesOf(pool.rows());
        List<Map<String, Object>> results = new ArrayList<>();
        String ranking;
        if (f.q() != null && !f.q().isBlank()) {
            String q = f.q().strip();
            if (q.length() > 500) throw ApiException.badRequest("q is longer than 500 characters");
            Map<Long, DecisionMemoryEntry> byId = pool.rows().stream().collect(Collectors.toMap(DecisionMemoryEntry::getId, e -> e));
            List<PolicyRetrieval.Doc> docs = new ArrayList<>();
            for (DecisionMemoryEntry e : pool.rows()) docs.add(new PolicyRetrieval.Doc(e.getId(), document(e, ps.get(e.getId()))));
            List<PolicyRetrieval.Hit> hits = PolicyRetrieval.rank(q, docs, limit);
            for (PolicyRetrieval.Hit h : hits) {
                DecisionMemoryEntry e = byId.get(h.id());
                Map<String, Object> v = entryView(e, false);
                v.put("score", h.score());
                v.put("coverage", h.coverage());
                v.put("matchedTerms", h.matched());
                DecisionMemoryPassage best = bestPassage(ps.getOrDefault(e.getId(), List.of()), h.matched());
                if (best != null) v.put("bestPassage", passageView(e, best, PolicyRetrieval.bestQuote(best.getText(), q)));
                results.add(v);
            }
            ranking = "BM25 (k1 " + PolicyRetrieval.K1 + ", b " + PolicyRetrieval.B + ") over each entry's passages and facts, "
                    + "with a coverage gate: an entry must hold at least " + Math.round(PolicyRetrieval.MIN_COVERAGE * 100)
                    + "% of the query's terms (" + String.join(", ", PolicyRetrieval.queryTerms(q)) + ")";
        } else {
            List<DecisionMemoryEntry> sorted = new ArrayList<>(pool.rows());
            sorted.sort(Comparator.comparing(DecisionMemoryEntry::getDecidedAt, Comparator.nullsFirst(Comparator.<Instant>naturalOrder()))
                    .thenComparing(DecisionMemoryEntry::getId).reversed());
            for (DecisionMemoryEntry e : sorted.subList(0, Math.min(limit, sorted.size()))) results.add(entryView(e, false));
            ranking = "No query: the most recently decided first (a sort, not a relevance rank)";
        }
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("scope", pool.scope().view());
        out.put("filters", f.view());
        out.put("ranking", ranking);
        out.put("matched", f.q() == null || f.q().isBlank() ? pool.rows().size() : results.size());
        out.put("shown", results.size());
        if (f.minAmount() != null || f.maxAmount() != null) {
            Map<String, Object> band = new LinkedHashMap<>();
            band.put("currency", f.currency().toUpperCase(Locale.ROOT));
            band.put("min", f.minAmount());
            band.put("max", f.maxAmount());
            band.put("basis", "Compared in each entry's own currency (the routed exposure in the DoA currency, else the "
                    + "recorded amount). An entry in another currency is not compared and not converted.");
            band.put("otherCurrencyNotCompared", pool.otherCurrency());
            out.put("amountBand", band);
        }
        out.put("results", results);
        out.put("statement", STATEMENT);
        return out;
    }

    /** The text an entry is ranked on: its header facts and every passage. */
    static String document(DecisionMemoryEntry e, List<DecisionMemoryPassage> ps) {
        StringBuilder sb = new StringBuilder();
        for (String s : new String[]{e.getCounterpartyName(), e.getApplicationReference(), e.getCounterpartyRef(), e.getSector(),
                e.getSegment(), e.getFacilityType(), e.getOutcome(), e.getAuthority(), e.getRequestType(), e.getGroupName(), e.getKind()}) {
            if (s != null) sb.append(s.replace('_', ' ')).append(' ');
        }
        if (ps != null) for (DecisionMemoryPassage p : ps) sb.append(p.getText()).append('\n');
        return sb.toString();
    }

    private static DecisionMemoryPassage bestPassage(List<DecisionMemoryPassage> ps, List<String> terms) {
        DecisionMemoryPassage best = null;
        int bestHits = 0;
        Set<String> want = new LinkedHashSet<>(terms);
        for (DecisionMemoryPassage p : ps) {
            int hits = 0;
            for (String t : new LinkedHashSet<>(PolicyRetrieval.terms(p.getText()))) if (want.contains(t)) hits++;
            if (hits > bestHits) {
                bestHits = hits;
                best = p;
            }
        }
        return best;
    }

    Map<Long, List<DecisionMemoryPassage>> passagesOf(List<DecisionMemoryEntry> rows) {
        Map<Long, List<DecisionMemoryPassage>> out = new HashMap<>();
        if (rows.isEmpty()) return out;
        List<Long> ids = rows.stream().map(DecisionMemoryEntry::getId).toList();
        for (int i = 0; i < ids.size(); i += 500) {
            for (DecisionMemoryPassage p : passages.findByEntryIdIn(ids.subList(i, Math.min(ids.size(), i + 500)))) {
                out.computeIfAbsent(p.getEntryId(), k -> new ArrayList<>()).add(p);
            }
        }
        out.values().forEach(l -> l.sort(Comparator.comparing(DecisionMemoryPassage::getOrdinal)));
        return out;
    }

    // ------------------------------------------------------------------ one entry

    public Map<String, Object> entry(String entryKey, String actor) {
        DecisionMemoryScope.Scope scope = scopes.resolve(actor);
        indexer.refresh(false);
        DecisionMemoryEntry e = entries.findByEntryKey(entryKey).orElse(null);
        if (e == null || !scope.admits(e)) {
            throw ApiException.notFound("No decision-memory entry " + entryKey + " within your scope");
        }
        Map<String, Object> v = entryView(e, true);
        List<Map<String, Object>> ps = new ArrayList<>();
        for (DecisionMemoryPassage p : passages.findByEntryIdOrderByOrdinalAsc(e.getId())) ps.add(passageView(e, p, null));
        v.put("passages", ps);
        v.put("scope", scope.view());
        v.put("statement", STATEMENT);
        return v;
    }

    static Map<String, Object> entryView(DecisionMemoryEntry e, boolean full) {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("entryKey", e.getEntryKey());
        m.put("kind", e.getKind());
        m.put("outcome", e.getOutcome());
        m.put("applicationReference", e.getApplicationReference());
        m.put("decisionId", e.getDecisionId());
        m.put("amendmentId", e.getAmendmentId());
        m.put("counterpartyRef", e.getCounterpartyRef());
        m.put("counterpartyName", e.getCounterpartyName());
        m.put("groupRef", e.getGroupRef());
        m.put("groupName", e.getGroupName());
        m.put("jurisdiction", e.getJurisdiction());
        m.put("segment", e.getSegment());
        m.put("sector", e.getSector());
        m.put("facilityType", e.getFacilityType());
        m.put("grade", e.getFinalGrade());
        m.put("authority", e.getAuthority());
        m.put("decisionMode", e.getDecisionMode());
        m.put("requestType", e.getRequestType());
        m.put("requestTypeBasis", e.getRequestTypeBasis());
        m.put("amount", e.getAmount());
        m.put("currency", e.getCurrency());
        m.put("amountBasis", e.getAmountBasis());
        m.put("routedBy", e.getRoutedBy());
        m.put("routedAt", e.getRoutedAt() == null ? null : e.getRoutedAt().toString());
        m.put("decidedBy", e.getDecidedBy());
        m.put("decidedAt", e.getDecidedAt() == null ? null : e.getDecidedAt().toString());
        m.put("voters", e.getVoters());
        Map<String, Object> facets = e.getFacets() == null ? Map.of() : e.getFacets();
        if (e.getProposalId() != null) {
            Map<String, Object> p = new LinkedHashMap<>();
            p.put("id", e.getProposalId());
            p.put("version", e.getProposalVersion());
            p.put("generatedAt", e.getProposalGeneratedAt() == null ? null : e.getProposalGeneratedAt().toString());
            p.put("signedOffBy", e.getProposalSignedOffBy());
            p.put("basis", facets.get("proposalOfRecordBasis"));
            p.put("citationPath", "/decision/api/decisions/" + e.getApplicationReference() + "/credit-proposal/versions");
            m.put("proposalOfRecord", p);
        } else {
            m.put("proposalOfRecord", null);
            if (DecisionMemoryEntry.KIND_DECISION.equals(e.getKind())) m.put("proposalNote", facets.get("proposalOfRecordBasis"));
        }
        m.put("conditionCount", e.getConditionCount());
        m.put("deviationCount", e.getDeviationCount());
        m.put("covenantCount", e.getCovenantCount());
        m.put("narrativeCount", e.getNarrativeCount());
        m.put("conditions", facets.getOrDefault("conditions", List.of()));
        m.put("deviations", facets.getOrDefault("deviations", List.of()));
        m.put("cadDeviations", facets.getOrDefault("cadDeviations", List.of()));
        m.put("covenants", facets.getOrDefault("covenants", List.of()));
        m.put("rationale", facets.get("rationale"));
        m.put("citationPath", citationPath(e));
        if (full) {
            m.put("relatedKeys", e.getRelatedKeys());
            m.put("enrichment", e.getEnrichment());
            m.put("ruleApplied", facets.get("ruleApplied"));
            m.put("committeeLabel", facets.get("committeeLabel"));
        }
        m.put("enrichmentComplete", e.isEnrichmentComplete());
        m.put("indexedAt", e.getIndexedAt() == null ? null : e.getIndexedAt().toString());
        return m;
    }

    static String citationPath(DecisionMemoryEntry e) {
        return switch (e.getKind()) {
            case DecisionMemoryEntry.KIND_DECISION -> "/decision/api/decisions/" + e.getApplicationReference() + "/history";
            case DecisionMemoryEntry.KIND_AMENDMENT -> "/decision/api/amendments/" + e.getApplicationReference();
            default -> e.getCounterpartyId() == null ? null : "/counterparty/api/counterparties/" + e.getCounterpartyId() + "/lifecycle";
        };
    }

    static Map<String, Object> passageView(DecisionMemoryEntry e, DecisionMemoryPassage p, String quote) {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("passageId", p.getId());
        m.put("entryKey", e.getEntryKey());
        m.put("sourceType", p.getSourceType());
        m.put("sourceId", p.getSourceId());
        m.put("label", p.getLabel());
        m.put("citationPath", p.getCitationPath());
        m.put("proposalVersion", p.getProposalVersion());
        m.put("applicationReference", e.getApplicationReference());
        m.put("decisionId", e.getDecisionId());
        m.put("counterpartyName", e.getCounterpartyName());
        m.put("quote", quote != null ? quote : PolicyRetrieval.excerpt(p.getText(), 700));
        return m;
    }

    // ------------------------------------------------------------------ related-entity discovery

    public Map<String, Object> related(String counterpartyRef, String applicationReference, String actor) {
        DecisionMemoryScope.Scope scope = scopes.resolve(actor);
        String cpRef = counterpartyRef == null ? null : counterpartyRef.strip();
        if ((cpRef == null || cpRef.isBlank()) && applicationReference != null && !applicationReference.isBlank()) {
            Read app = reads.get(Upstream.ORIGINATION, "/api/applications/{r}", applicationReference.strip());
            if (!app.ok()) {
                throw app.notFound() ? ApiException.notFound("No application " + applicationReference)
                        : new ApiException(org.springframework.http.HttpStatus.BAD_GATEWAY, "origination-service could not "
                        + "be read for " + applicationReference + ": " + app.reason());
            }
            cpRef = MemoryText.text(app.body(), "counterpartyRef");
        }
        if (cpRef == null || cpRef.isBlank()) throw ApiException.badRequest("counterpartyRef or applicationReference is required");
        if (!scope.holdsCounterparty(cpRef)) {
            throw ApiException.forbiddenAutonomy("Counterparty " + cpRef + " is not in your book (" + scope.level()
                    + "): related-entity discovery starts from a counterparty your scope may read");
        }
        Read cp = reads.get(Upstream.COUNTERPARTY, "/api/counterparties/by-reference/{r}", cpRef);
        if (!cp.ok()) {
            throw cp.notFound() ? ApiException.notFound("No counterparty " + cpRef)
                    : new ApiException(org.springframework.http.HttpStatus.BAD_GATEWAY, "counterparty-service could not be read for "
                    + cpRef + ": " + cp.reason());
        }
        Long cpId = cp.body().hasNonNull("id") ? cp.body().get("id").asLong() : null;
        Long groupId = cp.body().hasNonNull("groupId") ? cp.body().get("groupId").asLong() : null;
        List<String> apps = new ArrayList<>();
        Map<String, Object> enrichment = new LinkedHashMap<>();
        Read list = reads.get(Upstream.ORIGINATION, "/api/applications/by-counterparty/{r}", cpRef);
        if (list.ok() && list.body().isArray()) {
            for (JsonNode a : list.body()) if (MemoryText.text(a, "reference") != null) apps.add(MemoryText.text(a, "reference"));
            enrichment.put("applications", "READ");
        } else if (list.notFound()) {
            enrichment.put("applications", "READ");
        } else {
            enrichment.put("applications", "NOT_STATED: " + list.reason());
        }
        Map<String, Object> subjectKeys = indexer.subjectKeys(cpId, groupId, null, apps, enrichment);
        Map<String, String> want = new LinkedHashMap<>();   // key -> relation
        Map<String, String> wantLabel = new LinkedHashMap<>();
        collect(subjectKeys, "group", "SAME_GROUP", want, wantLabel);
        collect(subjectKeys, "persons", "SHARED_PROMOTER_OR_UBO", want, wantLabel);
        collect(subjectKeys, "guarantors", "SAME_GUARANTOR", want, wantLabel);
        collect(subjectKeys, "collateral", "SHARED_COLLATERAL", want, wantLabel);

        indexer.refresh(false);
        List<Map<String, Object>> found = new ArrayList<>();
        for (DecisionMemoryEntry e : entries.findAll()) {
            if (!scope.admits(e)) continue;
            if (e.getCounterpartyRef() != null && e.getCounterpartyRef().equalsIgnoreCase(cpRef)) continue;
            List<Map<String, Object>> links = new ArrayList<>();
            Map<String, Object> rk = e.getRelatedKeys() == null ? Map.of() : e.getRelatedKeys();
            for (String kind : List.of("group", "persons", "guarantors", "collateral")) {
                if (!(rk.get(kind) instanceof List<?> l)) continue;
                for (Object o : l) {
                    if (!(o instanceof Map<?, ?> km)) continue;
                    String k = String.valueOf(km.get("key"));
                    if (!want.containsKey(k)) continue;
                    Map<String, Object> link = new LinkedHashMap<>();
                    link.put("relation", want.get(k));
                    link.put("key", k);
                    link.put("subjectLabel", wantLabel.get(k));
                    link.put("entryLabel", km.get("label"));
                    link.put("entrySource", km.get("source"));
                    links.add(link);
                }
            }
            if (links.isEmpty()) continue;
            Map<String, Object> v = entryView(e, false);
            v.put("links", links);
            found.add(v);
        }
        found.sort(Comparator.comparing((Map<String, Object> v) -> ((List<?>) v.get("links")).size()).reversed()
                .thenComparing(v -> String.valueOf(v.get("decidedAt")), Comparator.reverseOrder()));
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("counterpartyRef", cpRef);
        out.put("counterpartyName", MemoryText.text(cp.body(), "legalName"));
        out.put("subjectKeys", subjectKeys);
        out.put("subjectReads", enrichment);
        out.put("scope", scope.view());
        out.put("basis", "Related when an entry of ANOTHER counterparty shares a key with this one: the same "
                + "counterparty-service group; a promoter / UBO / key person / shareholder of the same name (the UBO "
                + "graph and the borrower profile, names compared without case, punctuation or corporate suffixes); the "
                + "same guarantor (a deal-structure guarantor by reference or name, or a guarantee collateral's owner); "
                + "the same collateral (registry asset id, else instrument reference, else type, description and location "
                + "as recorded — both stated). Deterministic matching, no similarity score.");
        out.put("matched", found.size());
        out.put("related", found);
        out.put("statement", STATEMENT);
        return out;
    }

    private static void collect(Map<String, Object> keys, String kind, String relation, Map<String, String> want,
                                Map<String, String> label) {
        if (!(keys.get(kind) instanceof List<?> l)) return;
        for (Object o : l) {
            if (!(o instanceof Map<?, ?> m) || m.get("key") == null) continue;
            String k = String.valueOf(m.get("key"));
            want.putIfAbsent(k, relation);
            label.putIfAbsent(k, String.valueOf(m.get("label")));
        }
    }

    // ------------------------------------------------------------------ precedents for a live case

    public Map<String, Object> precedents(String reference, String actor) {
        DecisionMemoryScope.Scope scope = scopes.resolve(actor);
        PrecedentSet set = precedents.retrieve(reference);
        indexer.refresh(false);
        Map<String, DecisionMemoryEntry> byKey = new HashMap<>();
        List<String> keys = set.precedents().stream().map(p -> "decision:" + p.decisionId()).toList();
        if (!keys.isEmpty()) for (DecisionMemoryEntry e : entries.findByEntryKeyIn(keys)) byKey.put(e.getEntryKey(), e);
        List<Map<String, Object>> approved = new ArrayList<>(), declined = new ArrayList<>(), referred = new ArrayList<>();
        for (Precedent p : set.precedents()) {
            DecisionMemoryEntry e = byKey.get("decision:" + p.decisionId());
            if (e == null || !scope.admits(e)) continue;
            Map<String, Object> v = new LinkedHashMap<>();
            v.put("precedent", p);
            v.put("memory", entryView(e, false));
            String o = p.outcome() == null ? "" : p.outcome().toUpperCase(Locale.ROOT);
            if (SANCTIONED.contains(o)) approved.add(v);
            else if ("DECLINE".equals(o)) declined.add(v);
            else referred.add(v);
        }
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("applicationReference", reference);
        out.put("subject", set.subject());
        out.put("selectionMethod", set.selectionMethod());
        out.put("selectionBasis", set.selectionBasis());
        out.put("selectionRule", set.selectionRule());
        out.put("ordering", set.ordering());
        out.put("governanceNote", set.governanceNote());
        out.put("criteriaRelaxed", set.criteriaRelaxed());
        out.put("approved", approved);
        out.put("declined", declined);
        out.put("referred", referred);
        out.put("shownInScope", approved.size() + declined.size() + referred.size());
        out.put("reasonsBasis", "Each precedent is selected by the precedent retrieval's deterministic attribute match "
                + "(unchanged) and carries the reasons its decision recorded: the rationale quoted with its citation, the "
                + "conditions, the deviations (routing and CAD), the covenants and the credit-proposal version of record.");
        out.put("scope", scope.view());
        out.put("statement", STATEMENT);
        return out;
    }

    // ------------------------------------------------------------------ analytics

    public Map<String, Object> analytics(LocalDate from, LocalDate to, String period, String segment, String authority,
                                         String actor) {
        String per = period == null || period.isBlank() ? "MONTH" : period.strip().toUpperCase(Locale.ROOT);
        if (!Set.of("MONTH", "QUARTER", "YEAR").contains(per)) throw ApiException.badRequest("period must be MONTH, QUARTER or YEAR");
        Filters f = new Filters(null, null, null, segment, null, null, authority, null, null, from, to, null, null, null, null);
        Pool pool = pool(f, actor);
        List<DecisionMemoryEntry> decided = pool.rows().stream()
                .filter(e -> DecisionMemoryEntry.KIND_DECISION.equals(e.getKind())).toList();

        // ---- outcomes
        Map<String, Integer> outcomes = new TreeMap<>();
        Map<String, Map<String, Integer>> byAuthority = new TreeMap<>();
        Map<String, Map<String, Integer>> bySegment = new TreeMap<>();
        Map<String, Map<String, Integer>> byPeriod = new TreeMap<>();
        for (DecisionMemoryEntry e : decided) {
            String o = nz(e.getOutcome());
            outcomes.merge(o, 1, Integer::sum);
            byAuthority.computeIfAbsent(nz(e.getAuthority()), k -> new TreeMap<>()).merge(o, 1, Integer::sum);
            bySegment.computeIfAbsent(nz(e.getSegment()), k -> new TreeMap<>()).merge(o, 1, Integer::sum);
            byPeriod.computeIfAbsent(periodOf(e.getDecidedAt(), per), k -> new TreeMap<>()).merge(o, 1, Integer::sum);
        }

        // ---- recurring conditions / deviations
        List<Map<String, Object>> conditions = recurring(decided, "conditions", per, false);
        List<Map<String, Object>> deviationsRec = recurring(decided, "deviations", per, true);

        // ---- proposal -> decision
        int withProposal = 0, signedBefore = 0;
        Map<String, Integer> outcomeWith = new TreeMap<>(), outcomeWithout = new TreeMap<>();
        for (DecisionMemoryEntry e : decided) {
            if (e.getProposalId() != null) {
                withProposal++;
                outcomeWith.merge(nz(e.getOutcome()), 1, Integer::sum);
                if (e.getProposalSignedOffBy() != null) signedBefore++;
            } else {
                outcomeWithout.merge(nz(e.getOutcome()), 1, Integer::sum);
            }
        }
        Map<String, Object> p2d = new LinkedHashMap<>();
        p2d.put("decisions", decided.size());
        p2d.put("withProposalOfRecord", withProposal);
        p2d.put("withoutProposalOfRecord", decided.size() - withProposal);
        p2d.put("proposalSignedOffByDecisionTime", signedBefore);
        p2d.put("outcomesWithProposal", outcomeWith);
        p2d.put("outcomesWithoutProposal", outcomeWithout);
        long sanctioned = decided.stream().filter(e -> SANCTIONED.contains(nz(e.getOutcome()))).count();
        p2d.put("sanctioned", sanctioned);
        p2d.put("sanctionedSharePct", decided.isEmpty() ? null : round1(100.0 * sanctioned / decided.size()));

        // ---- turnaround
        Map<String, Object> tat = new LinkedHashMap<>();
        tat.put("routeToDecisionHours", stats(decided, e -> hours(e.getRoutedAt(), e.getDecidedAt())));
        tat.put("firstProposalToDecisionHours", stats(decided, e -> hours(e.getFirstProposalAt(), e.getDecidedAt())));
        Map<String, Object> tatByAuthority = new TreeMap<>();
        Map<String, List<DecisionMemoryEntry>> perAuth = decided.stream().collect(Collectors.groupingBy(e -> nz(e.getAuthority())));
        for (Map.Entry<String, List<DecisionMemoryEntry>> en : perAuth.entrySet()) {
            tatByAuthority.put(en.getKey(), stats(en.getValue(), e -> hours(e.getRoutedAt(), e.getDecidedAt())));
        }
        tat.put("routeToDecisionByAuthority", tatByAuthority);
        tat.put("basis", "Hours from the decision's routing (its record's creation) and from the first credit-proposal "
                + "version to the decision time; median and 90th percentile by nearest rank, over decisions that state both "
                + "times.");

        Map<String, Object> out = new LinkedHashMap<>();
        out.put("scope", pool.scope().view());
        out.put("filters", f.view());
        out.put("period", per);
        out.put("decisions", decided.size());
        out.put("amendments", pool.rows().stream().filter(e -> DecisionMemoryEntry.KIND_AMENDMENT.equals(e.getKind())).count());
        out.put("closures", pool.rows().stream().filter(e -> DecisionMemoryEntry.KIND_CLOSURE.equals(e.getKind())).count());
        out.put("outcomes", outcomes);
        out.put("outcomesByAuthority", byAuthority);
        out.put("outcomesBySegment", bySegment);
        out.put("outcomesByPeriod", byPeriod);
        out.put("recurringConditions", conditions);
        out.put("recurringDeviations", deviationsRec);
        out.put("proposalToDecision", p2d);
        out.put("turnaround", tat);
        out.put("basis", "Deterministic counts over the decisions in your scope. A condition or deviation recurs when its "
                + "recorded text matches once case, spacing, trailing punctuation and figures are set aside (the figures "
                + "stay on each decision). Any narrative over these counts is advisory and cites them.");
        out.put("deterministic", true);
        out.put("statement", STATEMENT);
        return out;
    }

    private static List<Map<String, Object>> recurring(List<DecisionMemoryEntry> rows, String facet, String per, boolean withCad) {
        Map<String, Map<String, Object>> by = new LinkedHashMap<>();
        for (DecisionMemoryEntry e : rows) {
            Map<String, Object> facets = e.getFacets() == null ? Map.of() : e.getFacets();
            List<String> texts = new ArrayList<>();
            if (facets.get(facet) instanceof List<?> l) for (Object o : l) if (o != null) texts.add(String.valueOf(o));
            if (withCad && facets.get("cadDeviations") instanceof List<?> l) {
                for (Object o : l) {
                    if (o instanceof Map<?, ?> m && m.get("reason") != null) {
                        texts.add("CAD " + String.valueOf(m.get("type")).toLowerCase(Locale.ROOT) + ": " + m.get("reason"));
                    }
                }
            }
            Set<String> seenHere = new LinkedHashSet<>();
            for (String t : texts) {
                String k = MemoryText.recurringKey(t);
                if (k == null || !seenHere.add(k)) continue;
                Map<String, Object> row = by.computeIfAbsent(k, x -> {
                    Map<String, Object> m = new LinkedHashMap<>();
                    m.put("key", x);
                    m.put("text", t.strip());
                    m.put("decisions", 0);
                    m.put("byAuthority", new TreeMap<String, Integer>());
                    m.put("bySegment", new TreeMap<String, Integer>());
                    m.put("byPeriod", new TreeMap<String, Integer>());
                    m.put("examples", new ArrayList<String>());
                    return m;
                });
                row.put("decisions", (Integer) row.get("decisions") + 1);
                inc(row, "byAuthority", nz(e.getAuthority()));
                inc(row, "bySegment", nz(e.getSegment()));
                inc(row, "byPeriod", periodOf(e.getDecidedAt(), per));
                @SuppressWarnings("unchecked") List<String> ex = (List<String>) row.get("examples");
                if (ex.size() < 5) ex.add(e.getEntryKey() + " · " + e.getApplicationReference());
            }
        }
        List<Map<String, Object>> out = new ArrayList<>(by.values());
        out.sort(Comparator.comparing((Map<String, Object> m) -> (Integer) m.get("decisions")).reversed()
                .thenComparing(m -> String.valueOf(m.get("key"))));
        return out.size() > 25 ? new ArrayList<>(out.subList(0, 25)) : out;
    }

    @SuppressWarnings("unchecked")
    private static void inc(Map<String, Object> row, String k, String v) {
        ((Map<String, Integer>) row.get(k)).merge(v, 1, Integer::sum);
    }

    private static Map<String, Object> stats(List<DecisionMemoryEntry> rows, java.util.function.Function<DecisionMemoryEntry, Double> f) {
        List<Double> vals = new ArrayList<>();
        for (DecisionMemoryEntry e : rows) {
            Double v = f.apply(e);
            if (v != null && v >= 0) vals.add(v);
        }
        vals.sort(Comparator.naturalOrder());
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("count", vals.size());
        m.put("medianHours", vals.isEmpty() ? null : round1(rank(vals, 0.5)));
        m.put("p90Hours", vals.isEmpty() ? null : round1(rank(vals, 0.9)));
        m.put("meanHours", vals.isEmpty() ? null : round1(vals.stream().mapToDouble(Double::doubleValue).average().orElse(0)));
        return m;
    }

    private static double rank(List<Double> sorted, double p) {
        int idx = (int) Math.ceil(p * sorted.size()) - 1;
        return sorted.get(Math.max(0, Math.min(sorted.size() - 1, idx)));
    }

    private static Double hours(Instant a, Instant b) {
        return a == null || b == null ? null : Duration.between(a, b).toMinutes() / 60.0;
    }

    static double round1(double v) {
        return Math.round(v * 10.0) / 10.0;
    }

    static String periodOf(Instant at, String per) {
        if (at == null) return "NOT_STATED";
        ZonedDateTime z = at.atZone(ZoneOffset.UTC);
        return switch (per) {
            case "YEAR" -> String.valueOf(z.getYear());
            case "QUARTER" -> z.getYear() + "-Q" + ((z.getMonthValue() - 1) / 3 + 1);
            default -> String.format("%d-%02d", z.getYear(), z.getMonthValue());
        };
    }

    private static String nz(String s) {
        return s == null || s.isBlank() ? "NOT_STATED" : s;
    }
}
