package com.helix.origination.api;

import com.helix.common.org.OrgUnits;
import com.helix.common.org.UnitScope;
import com.helix.common.rbac.ActorDirectory;
import com.helix.common.rbac.ProtectedAction;
import com.helix.common.web.ApiException;
import com.helix.common.web.HumanText;
import com.helix.origination.entity.LoanApplication;
import com.helix.origination.service.OriginationService;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.http.HttpStatus;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;

/**
 * Week U3, lane b: the applications booked in the reader's org UNIT — an additive, read-only list beside
 * {@code GET /api/applications}, which stays exactly as it is (unscoped). A holder of {@code deal-list-own-unit}
 * (shipped with NO role; a bank grants it through ACTION_ROLE) reads the subsequence of the full list, in its order,
 * whose {@code branchCode} is placed in their ACTOR_ROLE {@code orgUnit} or a unit under it. A deal with no branch, or a
 * branch that is not active, is in no unit. Nothing is written, audited or locked.
 */
@RestController
@RequestMapping("/api/applications")
public class ApplicationUnitListController {

    private final OriginationService origination;
    private final ActorDirectory directory;
    private final ObjectProvider<OrgUnits> orgUnits;

    public ApplicationUnitListController(OriginationService origination,
                                         @Autowired(required = false) ActorDirectory directory,
                                         ObjectProvider<OrgUnits> orgUnits) {
        this.origination = origination;
        this.directory = directory;
        this.orgUnits = orgUnits;
    }

    @GetMapping("/in-unit")
    public Map<String, Object> inUnit(@RequestHeader(value = "X-Actor", required = false) String actorHeader) {
        if (actorHeader == null || actorHeader.isBlank()) {
            throw ApiException.badRequest("X-Actor is required: the deal list in your unit is read for a named person");
        }
        String actor = actorHeader.strip();
        if (directory == null) {
            throw ApiException.forbiddenAutonomy("The deal list in a unit is refused: origination-service has no role directory");
        }
        Set<String> roles = directory.rolesFor(actor);   // fail-closed outage: 403 here
        if (roles == null) {
            throw new ApiException(HttpStatus.SERVICE_UNAVAILABLE, UnitScope.DIRECTORY_UNREADABLE + ": the role "
                    + "directory could not be read, so " + actor + "'s roles are unknown; nothing was shown or counted");
        }
        Set<String> allowed = directory.allowedRolesFor(ProtectedAction.DEAL_LIST_OWN_UNIT);
        if (roles.stream().noneMatch(allowed::contains)) {
            throw ApiException.forbiddenAutonomy(actor + " may not list the deals of a unit: it needs "
                    + ProtectedAction.DEAL_LIST_OWN_UNIT.key() + ", which a bank grants through the ACTION_ROLE master"
                    + (allowed.isEmpty() ? " (no role holds it as shipped)" : " (held by " + HumanText.sorted(allowed) + ")"));
        }
        UnitScope unit = UnitScope.resolveReader(directory, actor, ProtectedAction.DEAL_LIST_OWN_UNIT, this::snapshot);
        List<LoanApplication> in = new ArrayList<>();
        for (LoanApplication a : origination.list()) {
            if (unit.admitsBranch(a.getBranchCode())) in.add(a);
        }
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("scope", unit.view());
        out.put("count", in.size());
        out.put("applications", in);
        return out;
    }

    private OrgUnits.Snapshot snapshot() {
        OrgUnits units = orgUnits.getIfAvailable();
        if (units == null) {
            throw UnitScope.unavailable("the org masters", "no org-master reader is configured in origination-service");
        }
        try {
            return units.snapshotStrict();
        } catch (RuntimeException e) {
            throw UnitScope.unavailable("the org masters", OrgUnits.reasonOf(e));
        }
    }
}
