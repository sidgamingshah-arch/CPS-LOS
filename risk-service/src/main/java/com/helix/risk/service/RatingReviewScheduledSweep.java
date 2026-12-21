package com.helix.risk.service;

import com.helix.common.notify.ScheduledSweep;
import com.helix.common.notify.ScheduledSweepRunner;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.scheduling.annotation.EnableScheduling;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;

import java.util.Map;

/**
 * Theme J: the rating-validity review sweep on a schedule — the existing idempotent
 * {@link RatingReviewService#sweep} (raise / refresh / age review items on the governed
 * {@code RATING_VALIDITY_POLICY}; unconfigured = SKIPPED, nothing defaulted) as of today, under the default policy
 * line. Through {@link ScheduledSweepRunner} (ClusterLock.runIfFree): one instance per tick. No rating, PD or grade
 * is touched.
 */
@Component
@EnableScheduling
public class RatingReviewScheduledSweep implements ScheduledSweep {

    static final String NAME = "rating-review-sweep";
    static final String PRINCIPAL = "system.rating-review-sweep";

    private final RatingReviewService reviews;
    private final ScheduledSweepRunner runner;
    private final boolean enabled;

    public RatingReviewScheduledSweep(RatingReviewService reviews, ScheduledSweepRunner runner,
                                      @Value("${helix.risk.rating-review.scheduled-sweep.enabled:true}") boolean enabled) {
        this.reviews = reviews;
        this.runner = runner;
        this.enabled = enabled;
    }

    @Override
    public String name() {
        return NAME;
    }

    /** Daily by default (02:41 server time). */
    @Scheduled(cron = "${helix.risk.rating-review.scheduled-sweep.cron:0 41 2 * * *}")
    public void tick() {
        if (enabled) runner.run(NAME, "SCHEDULE", 0, () -> runOnce(PRINCIPAL));
    }

    @Override
    public Map<String, Object> runOnce(String actor) {
        return reviews.sweep(null, null, null, PRINCIPAL);
    }
}
