package com.helix.decision.service;

import com.helix.common.org.OrgPlacement;
import com.helix.common.org.OrgUnits;
import com.helix.common.policy.DealSelector;
import com.helix.common.web.ApiException;
import com.helix.common.web.UpstreamErrors;
import com.helix.decision.client.UpstreamClient;
import com.helix.decision.client.UpstreamClient.RulePackDto;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Component;

import java.util.Map;

/**
 * Week U2, lane a: the deal's org placement for a DOA_MATRIX that declares a level scoped by org unit. Read ONLY when
 * the pack declares one ({@link DoaRouter#hasOrgScopedLevels}): a pack with none reads nothing, adds no basis key and
 * meets no new outage, so its routing is byte-identical. When it reads, it reads STRICTLY, before anything is written:
 * the application's {@code branchCode} (origination, the bounded strict read) and the org masters
 * ({@link OrgUnits#snapshotStrict}); either unreadable is 502 {@value #UNAVAILABLE} and nothing is routed.
 *
 * <p>The deal's unit is the APPLICATION's branch — never the counterparty's home branch, with no fallback. A deal with no
 * branch, a branch that is not ACTIVE or a broken chain is {@code NOT_STATED} and matches no org key, so an org-scoped
 * level is not considered for it and it routes the ladder (a scoped level only ever raises the authority).</p>
 */
@Component
public class DoaOrgPlacement {

    public static final String UNAVAILABLE = "ORG_PLACEMENT_UNAVAILABLE";

    private final UpstreamClient upstream;
    private final ObjectProvider<OrgUnits> orgUnits;

    public DoaOrgPlacement(UpstreamClient upstream, ObjectProvider<OrgUnits> orgUnits) {
        this.upstream = upstream;
        this.orgUnits = orgUnits;
    }

    /**
     * {@code facts} with the deal's placement when {@code doaPack} declares an org-scoped level, recording it as
     * {@code orgPlacement} in {@code basis}; {@code facts} unchanged (and {@code basis} untouched) otherwise.
     */
    public DealSelector.Facts place(DealSelector.Facts facts, String reference, RulePackDto doaPack,
                                    Map<String, Object> basis) {
        if (facts == null || !DoaRouter.hasOrgScopedLevels(doaPack)) return facts;
        OrgPlacement placement = placementStrict(reference);
        if (basis != null) basis.put("orgPlacement", placement.toMap());
        return facts.withOrg(placement);
    }

    /** The placement record for an amendment's evidence, or null when the pack declares no org-scoped level. */
    public OrgPlacement placementIfDeclared(String reference, RulePackDto doaPack) {
        return DoaRouter.hasOrgScopedLevels(doaPack) ? placementStrict(reference) : null;
    }

    /** The deal's placement, read strictly: 502 {@value #UNAVAILABLE} on any outage. */
    public OrgPlacement placementStrict(String reference) {
        String branch;
        try {
            UpstreamClient.LoanApplicationRefDto app = upstream.applicationStrict(reference);
            branch = app == null ? null : app.branchCode();
        } catch (ApiException e) {
            if (e.getStatus() == HttpStatus.NOT_FOUND) throw e;
            throw unavailable(reference, "the application could not be read from origination-service ("
                    + UpstreamErrors.reason("origination-service", e) + ")");
        } catch (RuntimeException e) {
            throw unavailable(reference, "the application could not be read from origination-service ("
                    + UpstreamErrors.reason("origination-service", e) + ")");
        }
        OrgUnits units = orgUnits.getIfAvailable();
        if (units == null) throw unavailable(reference, "no org-master reader is configured in decision-service");
        try {
            return OrgPlacement.placementOf(branch, units.snapshotStrict());
        } catch (RuntimeException e) {
            throw unavailable(reference, UpstreamErrors.reason("config-service", e));
        }
    }

    private static ApiException unavailable(String reference, String why) {
        return new ApiException(HttpStatus.BAD_GATEWAY, UNAVAILABLE + ": the DOA matrix scopes a level by org unit, so "
                + reference + "'s placement must be read, and " + why + "; nothing was routed or recorded");
    }
}
