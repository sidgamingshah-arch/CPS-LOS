package com.helix.common.autodecision;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;

/**
 * BDB H.5 — which automated decisions are sampled for QA. Deterministic and reproducible: never a random draw at
 * runtime. The decision's id is hashed ({@code SHA-256("helix.auto-decision.qa|" + id)}); its first 52 bits, read as
 * a fraction of 2^52, give a score in [0, 1) that is the same on every instance and every re-run. A decision is
 * sampled when its score is BELOW the pack's {@code qaSampleRate}: rate 0 samples nothing, rate 1 samples everything,
 * and over many ids the sampled share converges on the rate.
 */
public final class AutoDecisionQaSampler {

    public static final String SALT = "helix.auto-decision.qa|";

    private AutoDecisionQaSampler() {
    }

    /** The decision's sampling score in [0, 1). */
    public static double score(long decisionId) {
        try {
            byte[] h = MessageDigest.getInstance("SHA-256")
                    .digest((SALT + decisionId).getBytes(StandardCharsets.UTF_8));
            long bits = 0;
            for (int i = 0; i < 7; i++) bits = (bits << 8) | (h[i] & 0xFFL);
            bits >>>= 4;   // 56 -> 52 bits: exactly representable as a double fraction
            return bits / (double) (1L << 52);
        } catch (NoSuchAlgorithmException e) {
            throw new IllegalStateException(e);
        }
    }

    /** Whether the decision is sampled at {@code rate} (a ratio in [0, 1]). */
    public static boolean sampled(long decisionId, double rate) {
        if (!(rate > 0)) return false;
        if (rate >= 1) return true;
        return score(decisionId) < rate;
    }
}
