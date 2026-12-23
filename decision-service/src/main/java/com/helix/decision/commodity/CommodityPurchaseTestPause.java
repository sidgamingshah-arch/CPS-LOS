package com.helix.decision.commodity;

import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

import java.time.Duration;
import java.util.LinkedHashMap;
import java.util.Map;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicBoolean;

/**
 * TEST-ONLY (Theme T2, review e-correctness-2): holds one commodity purchase of an armed deal after every read
 * {@link CommodityMurabahaService#purchase} makes outside its transaction and before that transaction, so a suite can
 * approve an amendment of the facility in between and prove, on the real path, that the purchase re-reads the amount of
 * record under its lock and refuses a moved one.
 *
 * <p>The bean, and with it its endpoint ({@code /api/commodity-murabaha/_test/purchase-pause}), does not exist unless
 * {@code helix.commodity.purchase-test-pause-enabled} is true (default false; no shipped configuration sets it, and the
 * suite sets it only on its own private boot). One arming holds one purchase, for at most {@link #MAX_HOLD}; nothing
 * is held while no deal is armed. It holds no lock and no transaction. A path segment starting with {@code _} is closed
 * to every API client at the gateway (helix-auth {@code ApiClientScopes}).</p>
 */
@RestController
@RequestMapping("/api/commodity-murabaha/_test/purchase-pause")
@ConditionalOnProperty(name = "helix.commodity.purchase-test-pause-enabled", havingValue = "true")
public class CommodityPurchaseTestPause {

    static final Duration MAX_HOLD = Duration.ofSeconds(60);

    private static final class Hold {
        final AtomicBoolean taken = new AtomicBoolean();
        final CountDownLatch release = new CountDownLatch(1);
        volatile boolean holding;
    }

    private final Map<String, Hold> holds = new ConcurrentHashMap<>();

    /** Arm the deal: its next purchase is held before its transaction until {@link #release}. */
    @PostMapping
    public Map<String, Object> arm(@RequestParam String reference) {
        Hold previous = holds.put(key(reference), new Hold());
        if (previous != null) previous.release.countDown();
        return state(reference);
    }

    /** Whether the deal is armed and whether a purchase is held now. */
    @GetMapping
    public Map<String, Object> state(@RequestParam String reference) {
        Hold h = holds.get(key(reference));
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("applicationReference", reference);
        out.put("armed", h != null);
        out.put("holding", h != null && h.holding);
        out.put("testOnly", true);
        return out;
    }

    /** Let the held purchase (if any) go on to its transaction, and disarm the deal. */
    @PostMapping("/release")
    public Map<String, Object> release(@RequestParam String reference) {
        Hold h = holds.remove(key(reference));
        boolean wasHolding = h != null && h.holding;
        if (h != null) h.release.countDown();
        Map<String, Object> out = state(reference);
        out.put("released", wasHolding);
        return out;
    }

    /** Called by the purchase: holds the armed deal's first purchase until released or {@link #MAX_HOLD}. */
    void holdIfArmed(String reference) {
        Hold h = holds.get(key(reference));
        if (h == null || !h.taken.compareAndSet(false, true)) return;
        h.holding = true;
        try {
            h.release.await(MAX_HOLD.toMillis(), TimeUnit.MILLISECONDS);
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
