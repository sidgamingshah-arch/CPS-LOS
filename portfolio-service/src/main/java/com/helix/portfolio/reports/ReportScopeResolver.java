package com.helix.portfolio.reports;

import com.helix.common.org.UnitScope;
import com.helix.common.rbac.ActorDirectory;
import com.helix.common.rbac.ProtectedAction;
import com.helix.common.web.ApiException;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Component;

import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;

/**
 * Theme M: resolves a reader's {@link ReportScope} from RBAC — never from a name rule. A holder of
 * {@link ProtectedAction#REPORT_DATASET_BANKWIDE} is BANKWIDE; a holder of {@link ProtectedAction#REPORT_DATASET_OWN_BOOK}
 * is OWN_BOOK over the counterparties whose RM of record ({@code rmId}) they are, read LIVE; anyone else is 403. No
 * directory, or an unreadable one, is refused (fail closed): a scoped dataset is never served unscoped. The scope's
 * action is a step-up-listable act: {@code ActorDirectory.requireStepUp} runs for the scope chosen (Theme R).
 *
 * <p>Week U3, lane b: between the two, a holder of {@link ProtectedAction#REPORT_DATASET_OWN_UNIT} (shipped with no
 * role) is OWN_UNIT: the deals booked in their ACTOR_ROLE {@code orgUnit} or below it (each application's
 * {@code branchCode}), the counterparties homed there, plus their own book when they hold it too. Precedence BANKWIDE &gt;
 * OWN_UNIT &gt; OWN_BOOK. Every read it needs is strict ({@code UNIT_SCOPE_UNAVAILABLE}, 502). A holder of both
 * own-unit and own-book whose ACTOR_ROLE names no ACTIVE unit falls back to OWN_BOOK with a note.</p>
 */
@Component
public class ReportScopeResolver {

    private final ActorDirectory directory;
    private final ReportSourceClient sources;

    public ReportScopeResolver(@Autowired(required = false) ActorDirectory directory, ReportSourceClient sources) {
        this.directory = directory;
        this.sources = sources;
    }

    public ReportScope resolve(String actor) {
        if (actor == null || actor.isBlank()) {
            throw ApiException.badRequest("X-Actor is required to read a report dataset");
        }
        if (directory == null) {
            throw ApiException.forbiddenAutonomy("Report datasets are refused: portfolio-service has no role directory");
        }
        Set<String> roles = directory.rolesFor(actor);   // fail-closed outage: 403 here
        if (roles == null) {
            throw ApiException.forbiddenAutonomy("Report datasets are refused: the role directory could not be read");
        }
        if (intersects(roles, directory.allowedRolesFor(ProtectedAction.REPORT_DATASET_BANKWIDE))) {
            // Theme R: a LOGIN_POLICY step-up on the scope's action applies to the read it admits (persons only).
            directory.requireStepUp(actor, ProtectedAction.REPORT_DATASET_BANKWIDE);
            return new ReportScope(ReportScope.BANKWIDE, actor, Set.of(), Set.of(), null, null, null, null);
        }
        boolean unitHeld = intersects(roles, directory.allowedRolesFor(ProtectedAction.REPORT_DATASET_OWN_UNIT));
        boolean bookHeld = intersects(roles, directory.allowedRolesFor(ProtectedAction.REPORT_DATASET_OWN_BOOK));
        if (!unitHeld && !bookHeld) {
            throw ApiException.forbiddenAutonomy(actor + " may not read report datasets: it needs "
                    + ProtectedAction.REPORT_DATASET_BANKWIDE.key() + " (every row), "
                    + ProtectedAction.REPORT_DATASET_OWN_UNIT.key() + " (their org unit) or "
                    + ProtectedAction.REPORT_DATASET_OWN_BOOK.key() + " (their own book)");
        }
        String note = null;
        if (unitHeld) {
            try {
                return ownUnit(actor, bookHeld);
            } catch (ApiException e) {
                if (!bookHeld || !UnitScope.fallsBack(e)) throw e;
                note = UnitScope.fallbackNote(actor, ProtectedAction.REPORT_DATASET_OWN_UNIT, e);
            }
        }
        directory.requireStepUp(actor, ProtectedAction.REPORT_DATASET_OWN_BOOK);
        List<Map<String, Object>> counterparties = sources.list("Own-book scope", "counterparty", "/api/counterparties");
        List<Map<String, Object>> applications = sources.list("Own-book scope", "origination", "/api/applications");
        Set<String> cps = bookCounterparties(actor, counterparties);
        Set<String> apps = bookApplications(cps, applications);
        return new ReportScope(ReportScope.OWN_BOOK, actor, Set.copyOf(cps), Set.copyOf(apps), null, null, null, note);
    }

    /** U3b: the OWN_UNIT scope, every read strict; a refusal of the unit read is thrown for the caller to judge. */
    private ReportScope ownUnit(String actor, boolean bookHeld) {
        UnitScope unit = UnitScope.resolveReader(directory, actor, ProtectedAction.REPORT_DATASET_OWN_UNIT,
                () -> strict(() -> sources.orgSnapshot("Own-unit scope")));
        List<Map<String, Object>> counterparties =
                strict(() -> sources.list("Own-unit scope", "counterparty", "/api/counterparties"));
        List<Map<String, Object>> applications =
                strict(() -> sources.list("Own-unit scope", "origination", "/api/applications"));
        Set<String> unitApps = new LinkedHashSet<>();
        for (Map<String, Object> a : applications) {
            Object ref = a.get("reference");
            if (ref != null && unit.admitsBranch(a.get("branchCode") instanceof String b ? b : null)) {
                unitApps.add(String.valueOf(ref));
            }
        }
        Set<String> unitCps = new LinkedHashSet<>();
        for (Map<String, Object> c : counterparties) {
            Object ref = c.get("reference");
            if (ref != null && unit.admitsBranch(c.get("homeBranchCode") instanceof String b ? b : null)) {
                unitCps.add(String.valueOf(ref));
            }
        }
        Set<String> cps = Set.of();
        Set<String> apps = Set.of();
        if (bookHeld) {
            // D3: the reader's own book joins the unit (the same two lists; no second read).
            directory.requireStepUp(actor, ProtectedAction.REPORT_DATASET_OWN_BOOK);
            cps = bookCounterparties(actor, counterparties);
            apps = bookApplications(cps, applications);
        }
        return new ReportScope(ReportScope.OWN_UNIT, actor, Set.copyOf(cps), Set.copyOf(apps), unit.view(),
                Set.copyOf(unitApps), Set.copyOf(unitCps), null);
    }

    private static Set<String> bookCounterparties(String actor, List<Map<String, Object>> counterparties) {
        Set<String> cps = new LinkedHashSet<>();
        for (Map<String, Object> c : counterparties) {
            Object rm = c.get("rmId");
            Object ref = c.get("reference");
            if (rm != null && ref != null && actor.equalsIgnoreCase(String.valueOf(rm))) cps.add(String.valueOf(ref));
        }
        return cps;
    }

    private static Set<String> bookApplications(Set<String> cps, List<Map<String, Object>> applications) {
        Set<String> apps = new LinkedHashSet<>();
        for (Map<String, Object> a : applications) {
            Object cp = a.get("counterpartyRef");
            Object ref = a.get("reference");
            if (cp != null && ref != null && cps.contains(String.valueOf(cp))) apps.add(String.valueOf(ref));
        }
        return apps;
    }

    /** A strict read whose 502 carries {@code UNIT_SCOPE_UNAVAILABLE} in front of the source's own sentence. */
    private static <T> T strict(java.util.function.Supplier<T> read) {
        try {
            return read.get();
        } catch (ApiException e) {
            if (e.getStatus() != HttpStatus.BAD_GATEWAY) throw e;
            throw new ApiException(HttpStatus.BAD_GATEWAY, UnitScope.UNAVAILABLE + ": " + e.getMessage());
        }
    }

    private static boolean intersects(Set<String> a, Set<String> b) {
        if (a == null || b == null) return false;
        for (String x : a) if (b.contains(x)) return true;
        return false;
    }
}
