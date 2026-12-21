package com.helix.common.notify;

import java.util.Map;

/**
 * Theme J: a service's book-wide scheduled sweep (MER ageing, rating review, collateral monitoring). The service's
 * {@code @Scheduled} method calls {@link ScheduledSweepRunner#run} with {@link #runOnce}; {@code POST
 * /api/sweeps/{name}/run-now} runs the same body through the same lock, so a run-now and a timer tick never overlap.
 */
public interface ScheduledSweep {

    /** Stable name; the cluster lock is {@code <app>.<name>}. */
    String name();

    /** One full pass. Runs OUTSIDE any transaction; each owner method opens its own. Never throws for one item. */
    Map<String, Object> runOnce(String actor);
}
