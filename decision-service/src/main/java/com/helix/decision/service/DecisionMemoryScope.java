package com.helix.decision.service;

import com.fasterxml.jackson.databind.JsonNode;
import com.helix.common.rbac.ActorDirectory;
import com.helix.common.rbac.ProtectedAction;
import com.helix.common.web.ApiException;
import com.helix.common.web.HumanText;
import com.helix.decision.client.IntelReadClient;
import com.helix.decision.entity.DecisionMemoryEntry;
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
 */
@Component
public class DecisionMemoryScope {

    public static final String BANK_WIDE = "BANK_WIDE";
    public static final String OWN_BOOK = "OWN_BOOK";

    private final ActorDirectory roles;
    private final IntelReadClient reads;

    public DecisionMemoryScope(ActorDirectory roles, IntelReadClient reads) {
        this.roles = roles;
        this.reads = reads;
    }

    /** The reader's scope, resolved once per request. */
    public record Scope(String level, String actor, Set<String> roles, Set<String> bookRefs, boolean bookRead,
                        String bookReason, String statement) {

        public boolean bankWide() {
            return BANK_WIDE.equals(level);
        }

        public boolean admits(DecisionMemoryEntry e) {
            if (bankWide()) return true;
            if (e.getCounterpartyRef() != null && bookRefs.contains(e.getCounterpartyRef().toUpperCase(Locale.ROOT))) {
                return true;
            }
            return same(actor, e.getRoutedBy()) || same(actor, e.getDecidedBy())
                    || (e.getVoters() != null && e.getVoters().stream().anyMatch(v -> same(actor, v)));
        }

        /** True when the counterparty is in the reader's book (bank-wide readers hold every counterparty). */
        public boolean holdsCounterparty(String counterpartyRef) {
            return bankWide() || (counterpartyRef != null && bookRefs.contains(counterpartyRef.toUpperCase(Locale.ROOT)));
        }

        public Map<String, Object> view() {
            Map<String, Object> m = new LinkedHashMap<>();
            m.put("level", level);
            m.put("actor", actor);
            m.put("roles", List.copyOf(roles));
            m.put("statement", statement);
            if (!bankWide()) {
                m.put("bookCounterparties", bookRefs.size());
                m.put("bookRead", bookRead);
                if (bookReason != null) m.put("bookReason", bookReason);
            }
            return m;
        }
    }

    static boolean same(String a, String b) {
        return a != null && b != null && a.strip().equalsIgnoreCase(b.strip());
    }

    public Scope resolve(String actorHeader) {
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
                            + "in the memory (" + ProtectedAction.DECISION_MEMORY_BANKWIDE.key() + ").");
        }
        if (held != null && have.stream().noneMatch(own::contains)) {
            throw ApiException.forbiddenAutonomy("Actor '" + actor + "' holds no role that may read the decision memory "
                    + "(bank-wide: " + HumanText.sorted(wide) + "; own book: " + HumanText.sorted(own) + "; has "
                    + HumanText.sorted(have) + ") — see the ACTOR_ROLE and ACTION_ROLE masters ("
                    + ProtectedAction.DECISION_MEMORY_BANKWIDE.key() + ", " + ProtectedAction.DECISION_MEMORY_OWN_BOOK.key() + ")");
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
        return new Scope(OWN_BOOK, actor, have, book, bookRead, bookReason, statement);
    }

    static String text(JsonNode n, String f) {
        if (n == null) return null;
        JsonNode v = n.get(f);
        return v == null || v.isNull() ? null : v.asText();
    }
}
