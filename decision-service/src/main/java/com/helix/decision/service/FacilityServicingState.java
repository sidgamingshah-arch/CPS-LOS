package com.helix.decision.service;

import com.helix.common.db.KeyedLock;
import com.helix.common.web.ApiException;
import com.helix.decision.entity.FacilityClosure;
import com.helix.decision.repo.FacilityClosureRepository;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.stereotype.Component;

/**
 * Theme Q: the one lock behind every servicing check-then-act on a facility — {@code KeyedLock("facility-servicing",
 * "<application>/<facility>")}, taken as the FIRST statement of the act's transaction (a no-op on SQLite, whose single
 * writer already serialises it). Lock order, wherever two are held: {@code collections-case} → {@code facility-servicing}.
 */
@Component
public class FacilityServicingState {

    public static final String NAMESPACE = KeyedLock.register("facility-servicing");

    @Autowired(required = false)
    private KeyedLock keyedLock;

    public static String key(String applicationReference, String facilityRef) {
        return applicationReference + "/" + facilityRef;
    }

    @Autowired(required = false)
    private FacilityClosureRepository closures;

    /**
     * Theme Q A2: 409 {@code FACILITY_CLOSED} once the facility's closure is APPROVED, 409
     * {@code FACILITY_CLOSURE_PENDING} while one is REQUESTED; {@code act} names what was refused.
     */
    public void requireOpen(String applicationReference, String facilityRef, String act) {
        if (closures == null || applicationReference == null || facilityRef == null) return;
        // Inside the act's transaction, the facility's servicing lock first: a closure request and this act serialise
        // on PostgreSQL as they do on SQLite's single writer (exactly one of them sees the other).
        if (org.springframework.transaction.support.TransactionSynchronizationManager.isActualTransactionActive()) {
            lock(applicationReference, facilityRef);
        }
        FacilityClosure c = closures.openOf(applicationReference, facilityRef).orElse(null);
        if (c == null) return;
        if ("APPROVED".equals(c.getStatus())) {
            throw ApiException.conflict("FACILITY_CLOSED: facility " + facilityRef + " on " + applicationReference
                    + " was closed (" + c.getReason() + ") under " + c.getClosureRef() + " — " + act + " is refused");
        }
        throw ApiException.conflict("FACILITY_CLOSURE_PENDING: facility " + facilityRef + " on " + applicationReference
                + " has closure " + c.getClosureRef() + " awaiting a decision — " + act + " is refused until it is decided");
    }

    /** Takes the facility's servicing lock (inside a transaction). */
    public void lock(String applicationReference, String facilityRef) {
        if (keyedLock != null) keyedLock.lock(NAMESPACE, key(applicationReference, facilityRef));
    }
}
