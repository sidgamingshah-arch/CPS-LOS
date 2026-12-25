package com.helix.decision.service;

import com.fasterxml.jackson.databind.JsonNode;
import com.helix.common.org.OrgUnits;
import com.helix.common.org.UnitScope;
import com.helix.common.rbac.ActorDirectory;
import com.helix.common.rbac.ProtectedAction;
import com.helix.common.web.ApiException;
import com.helix.common.web.HumanText;
import com.helix.decision.client.IntelReadClient;
import com.helix.decision.entity.DecisionMemoryEntry;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.stereotype.Component;

import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.TreeSet;

/**
 * Who may read which decisions in the decision memory (F2). The existing RBAC decides it — the ACTOR_ROLE directory
 * and two ProtectedActions an ACTION_ROLE override may re-map as data:
 * <ul>
 *   <li>{@code decision-memory-bankwide} (credit, risk, policy and book-oversight roles): every entry;</li>
 *   <li>{@code decision-memory-own-book} (RM): the entries of counterparties the reader is the RM of record for —
 *       counterparty-service's {@code rmId}, read at search time, so an accepted reassignment moves the scope at once —
 *       and the decisions the reader routed, decided or voted on;</li>
 *   <li>neither: refused (403), naming the two actions. A reader is never shown a count of what the scope withholds.</li>
 * </ul>
 * When the RM book cannot be read the scope narrows (never widens) to the decisions the reader acted on, and says so.
 *
 * <p>Week U3, lane b: {@code decision-memory-own-unit} (shipped with NO role) reads by the reader's org unit — the
 * decisions of the deals booked in their ACTOR_ROLE {@code orgUnit} or below it (each application's {@code branchCode},
 * never the counterparty's home branch), the closures of counterparties homed there, plus their own book when they hold
 * it, and what they routed, decided or voted on. Precedence BANK_WIDE &gt; OWN_UNIT &gt; OWN_BOOK. Unlike the own book,
 * every read it needs is STRICT: an unreadable org master, application list or counterparty list is 502
 * {@code UNIT_SCOPE_UNAVAILABLE} and nothing is searched or counted. A holder of both whose ACTOR_ROLE names no ACTIVE
 * unit reads OWN_BOOK as before, with a {@code unitNote}.</p>
 */
@Component
public class DecisionMemoryScope {

    public static final String BANK_WIDE = "BANK_WIDE";
    public static final String OWN_BOOK = "OWN_BOOK";
    public static final String OWN_UNIT = UnitScope.LEVEL;

    private final ActorDirectory roles;
    private final IntelReadClient reads;
    private final ObjectProvider<OrgUnits> orgUnits;

    public DecisionMemoryScope(ActorDirectory roles, IntelReadClient reads, ObjectProvider<OrgUnits> orgUnits) {
        this.roles = roles;
        this.reads = reads;
        this.orgUnits = orgUnits;
    }

    /**
     * The reader's scope, resolved once per request. For OWN_UNIT, {@code unit} is the {@code UnitScope.view()},
     * {@code unitApplications} the in-unit deals, {@code unitHomeCounterparties} the counterparties homed in the unit and
     * {@code unitDealCounterparties} those an in-unit deal names (all upper-cased); {@code bookRefs} is the own book only
     * when the reader holds it too. {@code unitNote} is the sentence a reader who fell back to OWN_BOOK is told.
     */
    public record Scope(String level, String actor, Set<String> roles, Set<String> bookRefs, boolean bookRead,
                        String bookReason, String statement, Map<String, Object> unit, Set<String> unitApplications,
                        Set<String> unitHomeCounterparties, Set<String> unitDealCounterparties, String unitNote) {

        public Scope {
            unitApplications = unitApplications == null ? Set.of() : unitApplications;
            unitHomeCounterparties = unitHomeCounterparties == null ? Set.of() : unitHomeCounterparties;
            unitDealCounterparties = unitDealCounterparties == null ? Set.of() : unitDealCounterparties;
        }

        public boolean bankWide() {
            return BANK_WIDE.equals(level);
        }

        public boolean ownUnit() {
            return OWN_UNIT.equals(level);
        }

        public boolean admits(DecisionMemoryEntry e) {
            if (bankWide()) return true;
            if (ownUnit()) {
                // A deal's entry is judged by its deal's unit, never by its counterparty's home branch; a closure (no
                // deal) by the counterparty's home branch. The own book (when held) and the reader's acts follow.
                String app = e.getApplicationReference();
                if (app != null && !app.isBlank()) {
                    if (unitApplications.contains(app.strip().toUpperCase(Locale.ROOT))) return true;
                } else if (e.getCounterpartyRef() != null
                        && unitHomeCounterparties.contains(e.getCounterpartyRef().toUpperCase(Locale.ROOT))) {
                    return true;
                }
            }
            if (e.getCounterpartyRef() != null && bookRefs.contains(e.getCounterpartyRef().toUpperCase(Locale.ROOT))) {
                return true;
            }
            return same(actor, e.getRoutedBy()) || same(actor, e.getDecidedBy())
                    || (e.getVoters() != null && e.getVoters().stream().anyMatch(v -> same(actor, v)));
        }

        /** True when the counterparty is in the reader's book (bank-wide readers hold every counterparty). */
        public boolean holdsCounterparty(String counterpartyRef) {
            if (bankWide()) return true;
            if (counterpartyRef == null) return false;
            String up = counterpartyRef.toUpperCase(Locale.ROOT);
            return bookRefs.contains(up) || unitHomeCounterparties.contains(up) || unitDealCounterparties.contains(up);
        }

        public Map<String, Object> view() {
            Map<String, Object> m = new LinkedHashMap<>();
            m.put("level", level);
            m.put("actor", actor);
            m.put("roles", List.copyOf(roles));
            m.put("statement", statement);
            if (ownUnit()) {
                m.put("unit", unit);
                m.put("unitDeals", unitApplications.size());
                if (bookRead) m.put("bookCounterparties", bookRefs.size());
            } else if (!bankWide()) {
                m.put("bookCounterparties", bookRefs.size());
                m.put("bookRead", bookRead);
                if (bookReason != null) m.put("bookReason", bookReason);
                if (unitNote != null) m.put("unitNote", unitNote);
            }
            return m;
        }
    }

    static boolean same(String a, String b) {
        return a != null && b != null && a.strip().equalsIgnoreCase(b.strip());
    }

    public Scope resolve(String actorHeader) {
        return resolve(actorHeader, true);
    }

    /**
     * The scope of a read that only a bank-wide reader may make (the auto-decision impact preview): the same answer as
     * {@link #resolve(String)} for a bank-wide or own-book reader, but a holder of the own-unit action is never resolved
     * to their unit (no org, application or counterparty read is made for a read that refuses them anyway): one who
     * holds own-book reads as OWN_BOOK, one who does not is refused 403 here.
     */
    public Scope resolveForBankWideRead(String actorHeader) {
        return resolve(actorHeader, false);
    }

    private Scope resolve(String actorHeader, boolean unitScope) {
        if (actorHeader == null || actorHeader.isBlank()) {
            throw ApiException.badRequest("X-Actor is required: the decision memory answers a named reader within the "
                    + "scope their role may read");
        }
        String actor = actorHeader.strip();
        Set<String> held = roles.rolesFor(actor);
        Set<String> have = held == null ? Set.of() : new TreeSet<>(held);
        Set<String> wide = roles.allowedRolesFor(ProtectedAction.DECISION_MEMORY_BANKWIDE);
        Set<String> own = roles.allowedRolesFor(ProtectedAction.DECISION_MEMORY_OWN_BOOK);
        if (held != null && have.stream().anyMatch(wide::contains)) {
            // Theme R: a LOGIN_POLICY step-up on the scope's action applies to the read it admits (persons only).
            roles.requireStepUp(actor, ProtectedAction.DECISION_MEMORY_BANKWIDE);
            Set<String> via = new TreeSet<>(have);
            via.retainAll(wide);
            return new Scope(BANK_WIDE, actor, have, Set.of(), true, null,
                    "Bank-wide: your role (" + HumanText.sorted(via) + ") may read every decision, amendment and closure "
                            + "in the memory (" + ProtectedAction.DECISION_MEMORY_BANKWIDE.key() + ")."
                    , null, null, null, null, null);
        }
        Set<String> unitRoles = roles.allowedRolesFor(ProtectedAction.DECISION_MEMORY_OWN_UNIT);
        boolean unitHeld = held != null && have.stream().anyMatch(unitRoles::contains);
        boolean bookHeld = held != null && have.stream().anyMatch(own::contains);
        if (held != null && !unitHeld && !bookHeld) {
            throw ApiException.forbiddenAutonomy("Actor '" + actor + "' holds no role that may read the decision memory "
                    + "(bank-wide: " + HumanText.sorted(wide) + "; own unit: " + HumanText.sorted(unitRoles)
                    + "; own book: " + HumanText.sorted(own) + "; has "
                    + HumanText.sorted(have) + ") — see the ACTOR_ROLE and ACTION_ROLE masters ("
                    + ProtectedAction.DECISION_MEMORY_BANKWIDE.key() + ", " + ProtectedAction.DECISION_MEMORY_OWN_UNIT.key()
                    + ", " + ProtectedAction.DECISION_MEMORY_OWN_BOOK.key() + ")");
        }
        if (!unitScope && unitHeld && !bookHeld) {
            throw ApiException.forbiddenAutonomy("Actor '" + actor + "' may read the decision memory only within their "
                    + "unit (" + ProtectedAction.DECISION_MEMORY_OWN_UNIT.key() + "); this read needs "
                    + ProtectedAction.DECISION_MEMORY_BANKWIDE.key() + ". Nothing was read");
        }
        String unitNote = null;
        if (unitHeld && unitScope) {
            try {
                return ownUnit(actor, have, bookHeld);
            } catch (ApiException e) {
                if (!bookHeld || !UnitScope.fallsBack(e)) throw e;
                unitNote = UnitScope.fallbackNote(actor, ProtectedAction.DECISION_MEMORY_OWN_UNIT, e);
            }
        }
        // OWN_BOOK (or a directory outage under the governed fail-open posture: the narrowest scope applies).
        roles.requireStepUp(actor, ProtectedAction.DECISION_MEMORY_OWN_BOOK);
        Set<String> book = new TreeSet<>();
        IntelReadClient.Read r = reads.get(IntelReadClient.Upstream.COUNTERPARTY, "/api/counterparties");
        boolean bookRead = r.ok() && r.body().isArray();
        String bookReason = null;
        if (bookRead) {
            for (JsonNode c : r.body()) {
                if (same(actor, text(c, "rmId")) && text(c, "reference") != null) {
                    book.add(text(c, "reference").toUpperCase(Locale.ROOT));
                }
            }
        } else {
            bookReason = "your RM book could not be read (" + (r.reason() == null ? "no answer" : r.reason())
                    + "); only decisions you routed, decided or voted on are searched";
        }
        String statement = "Your book only: decisions of the " + book.size() + " counterpart"
                + (book.size() == 1 ? "y" : "ies") + " you are the RM of record for, and decisions you routed, decided or "
                + "voted on (" + ProtectedAction.DECISION_MEMORY_OWN_BOOK.key() + "). Other decisions are not searched, "
                + "not counted and not shown."
                + (held == null ? " The actor directory could not be read, so the narrowest scope applies." : "")
                + (bookReason == null ? "" : " Note: " + bookReason + ".");
        return new Scope(OWN_BOOK, actor, have, book, bookRead, bookReason, statement, null, null, null, null, unitNote);
    }

    /** U3b: the OWN_UNIT scope; every read STRICT (502 {@code UNIT_SCOPE_UNAVAILABLE}); a unit refusal is thrown. */
    private Scope ownUnit(String actor, Set<String> have, boolean bookHeld) {
        UnitScope unit = UnitScope.resolveReader(roles, actor, ProtectedAction.DECISION_MEMORY_OWN_UNIT, this::snapshot);
        JsonNode apps = strictList(IntelReadClient.Upstream.ORIGINATION, "/api/applications", "the application list");
        JsonNode cps = strictList(IntelReadClient.Upstream.COUNTERPARTY, "/api/counterparties", "the counterparty list");
        Set<String> unitApps = new TreeSet<>();
        Set<String> unitDealCps = new TreeSet<>();
        for (JsonNode a : apps) {
            String ref = text(a, "reference");
            if (ref != null && unit.admitsBranch(text(a, "branchCode"))) {
                unitApps.add(ref.strip().toUpperCase(Locale.ROOT));
                String cp = text(a, "counterpartyRef");
                if (cp != null) unitDealCps.add(cp.strip().toUpperCase(Locale.ROOT));
            }
        }
        Set<String> unitHome = new TreeSet<>();
        Set<String> book = new TreeSet<>();
        for (JsonNode c : cps) {
            String ref = text(c, "reference");
            if (ref == null) continue;
            if (unit.admitsBranch(text(c, "homeBranchCode"))) unitHome.add(ref.strip().toUpperCase(Locale.ROOT));
            if (bookHeld && same(actor, text(c, "rmId"))) book.add(ref.toUpperCase(Locale.ROOT));
        }
        // D3: the reader's own book joins the unit when they hold it (the same list; no second read).
        if (bookHeld) roles.requireStepUp(actor, ProtectedAction.DECISION_MEMORY_OWN_BOOK);
        String statement = "Your unit only: decisions of the deals booked at " + unitLabel(unit)
                + " and the units under it, relationship closures of counterparties whose home branch is there, "
                + (bookHeld ? "decisions of the " + book.size() + " counterpart" + (book.size() == 1 ? "y" : "ies")
                        + " you are the RM of record for (" + ProtectedAction.DECISION_MEMORY_OWN_BOOK.key() + "), " : "")
                + "and decisions you routed, decided or voted on (" + ProtectedAction.DECISION_MEMORY_OWN_UNIT.key()
                + "). Other decisions are not searched, not counted and not shown.";
        return new Scope(OWN_UNIT, actor, have, book, bookHeld, null, statement, unit.view(), unitApps, unitHome,
                unitDealCps, null);
    }

    private static String unitLabel(UnitScope unit) {
        String name = unit.reader().unitName();
        return name == null ? unit.unit() : name + " (" + unit.unit() + ")";
    }

    private OrgUnits.Snapshot snapshot() {
        OrgUnits units = orgUnits.getIfAvailable();
        if (units == null) throw UnitScope.unavailable("the org masters", "no org-master reader is configured in decision-service");
        try {
            return units.snapshotStrict();
        } catch (RuntimeException e) {
            throw UnitScope.unavailable("the org masters", OrgUnits.reasonOf(e));
        }
    }

    private JsonNode strictList(IntelReadClient.Upstream upstream, String path, String what) {
        IntelReadClient.Read r = reads.get(upstream, path);
        if (!r.ok() || r.body() == null || !r.body().isArray()) {
            String why = r.reason() != null ? r.reason()
                    : IntelReadClient.serviceName(upstream) + " answered no list";
            throw UnitScope.unavailable(what + " from " + IntelReadClient.serviceName(upstream), why);
        }
        return r.body();
    }

    static String text(JsonNode n, String f) {
        if (n == null) return null;
        JsonNode v = n.get(f);
        return v == null || v.isNull() ? null : v.asText();
    }
}
