package com.helix.decision.service;

import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.stereotype.Component;

import java.time.Duration;
import java.util.LinkedHashMap;
import java.util.Map;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicBoolean;

/**
 * TEST-ONLY (Theme T): holds one Sharia opinion of an armed deal after every check of
 * {@link ShariaReviewService#opinion} and before its engine write, so a suite can re-enter the SHARIA_REVIEW stage in
 * between (a send-back) and prove, on the real path, where the workflow records the vote and how the verdict counts it.
 *
 * <p>The bean, and with it its endpoint ({@code /api/sharia/_test/opinion-pause}), does not exist unless
 * {@code helix.sharia.opinion-test-pause-enabled} is true (default false; no shipped configuration sets it, and the
 * suite sets it only on its own private boot). One arming holds one opinion, for at most {@link #MAX_HOLD}; nothing is
 * held while no deal is armed. It holds no lock and no transaction.</p>
 */
@Component
@ConditionalOnProperty(name = "helix.sharia.opinion-test-pause-enabled", havingValue = "true")
public class ShariaOpinionTestPause {

    static final Duration MAX_HOLD = Duration.ofSeconds(60);

    private static final class Hold {
        final AtomicBoolean taken = new AtomicBoolean();
        final CountDownLatch release = new CountDownLatch(1);
        volatile boolean holding;
        volatile boolean timedOut;
    }

    private final Map<String, Hold> holds = new ConcurrentHashMap<>();

    /** Arm the deal: its next opinion is held before the engine write until {@link #release}. */
    public Map<String, Object> arm(String reference) {
        Hold previous = holds.put(key(reference), new Hold());
        if (previous != null) previous.release.countDown();
        return state(reference);
    }

    /** Whether the deal is armed and whether an opinion is held now. */
    public Map<String, Object> state(String reference) {
        Hold h = holds.get(key(reference));
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("applicationReference", reference);
        out.put("armed", h != null);
        out.put("holding", h != null && h.holding);
        out.put("testOnly", true);
        return out;
    }

    /** Let the held opinion (if any) go on to the engine write, and disarm the deal. */
    public Map<String, Object> release(String reference) {
        Hold h = holds.remove(key(reference));
        boolean wasHolding = h != null && h.holding;
        if (h != null) h.release.countDown();
        Map<String, Object> out = state(reference);
        out.put("released", wasHolding);
        return out;
    }

    /** Called by the opinion path: holds the armed deal's first opinion until released or {@link #MAX_HOLD}. */
    void holdIfArmed(String reference) {
        Hold h = holds.get(key(reference));
        if (h == null || !h.taken.compareAndSet(false, true)) return;
        h.holding = true;
        try {
            if (!h.release.await(MAX_HOLD.toMillis(), TimeUnit.MILLISECONDS)) h.timedOut = true;
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
        } finally {
            h.holding = false;
            holds.remove(key(reference), h);
        }
    }

    private static String key(String reference) {
        return reference == null ? "" : reference.strip();
    }
}
