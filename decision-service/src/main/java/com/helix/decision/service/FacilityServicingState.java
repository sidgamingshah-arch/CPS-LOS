package com.helix.decision.service;

import com.helix.common.db.KeyedLock;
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

    /** Takes the facility's servicing lock (inside a transaction). */
    public void lock(String applicationReference, String facilityRef) {
        if (keyedLock != null) keyedLock.lock(NAMESPACE, key(applicationReference, facilityRef));
    }
}
