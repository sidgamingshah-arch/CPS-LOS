package com.helix.portfolio.reports;

import com.helix.common.rbac.ActorDirectory;
import com.helix.common.rbac.ProtectedAction;
import com.helix.common.web.ApiException;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.stereotype.Component;

import java.util.LinkedHashSet;
import java.util.Map;
import java.util.Set;

/**
 * Theme M: resolves a reader's {@link ReportScope} from RBAC — never from a name rule. A holder of
 * {@link ProtectedAction#REPORT_DATASET_BANKWIDE} is BANKWIDE; a holder of {@link ProtectedAction#REPORT_DATASET_OWN_BOOK}
 * is OWN_BOOK over the counterparties whose RM of record ({@code rmId}) they are, read LIVE; anyone else is 403. No
 * directory, or an unreadable one, is refused (fail closed): a scoped dataset is never served unscoped. The scope's
 * action is a step-up-listable act: {@code ActorDirectory.requireStepUp} runs for the scope chosen (Theme R).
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
            return new ReportScope(ReportScope.BANKWIDE, actor, Set.of(), Set.of());
        }
        if (!intersects(roles, directory.allowedRolesFor(ProtectedAction.REPORT_DATASET_OWN_BOOK))) {
            throw ApiException.forbiddenAutonomy(actor + " may not read report datasets: it needs "
                    + ProtectedAction.REPORT_DATASET_BANKWIDE.key() + " (every row) or "
                    + ProtectedAction.REPORT_DATASET_OWN_BOOK.key() + " (their own book)");
        }
        directory.requireStepUp(actor, ProtectedAction.REPORT_DATASET_OWN_BOOK);
        Set<String> cps = new LinkedHashSet<>();
        for (Map<String, Object> c : sources.list("Own-book scope", "counterparty", "/api/counterparties")) {
            Object rm = c.get("rmId");
            Object ref = c.get("reference");
            if (rm != null && ref != null && actor.equalsIgnoreCase(String.valueOf(rm))) cps.add(String.valueOf(ref));
        }
        Set<String> apps = new LinkedHashSet<>();
        for (Map<String, Object> a : sources.list("Own-book scope", "origination", "/api/applications")) {
            Object cp = a.get("counterpartyRef");
            Object ref = a.get("reference");
            if (cp != null && ref != null && cps.contains(String.valueOf(cp))) apps.add(String.valueOf(ref));
        }
        return new ReportScope(ReportScope.OWN_BOOK, actor, Set.copyOf(cps), Set.copyOf(apps));
    }

    private static boolean intersects(Set<String> a, Set<String> b) {
        if (a == null || b == null) return false;
        for (String x : a) if (b.contains(x)) return true;
        return false;
    }
}
