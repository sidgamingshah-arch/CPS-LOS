package com.helix.origination.config;

import jakarta.annotation.PostConstruct;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;

import java.util.Locale;

/**
 * The status PATCH's mode, and its STARTUP FENCE (LIFECYCLE-PLAN §2.4, §3.6).
 *
 * <ul>
 *   <li>{@code WITHDRAW_ONLY} (default): the PATCH accepts only WITHDRAWN, by a named human holding
 *       {@code application-withdraw}; every other value is 409 {@code STATUS_IS_DERIVED}.</li>
 *   <li>{@code ADMIN}: the test stack's typed fixture for the statuses the lifecycle does not own. It cannot
 *       relabel a LIFECYCLE status, and it REFUSES TO START unless {@code helix.security.mode} is {@code none}:
 *       a typed status is never available on a stack with real authentication.</li>
 * </ul>
 *
 * The mode comes from the EXPLICIT placeholder in {@code application.yml}
 * ({@code ${HELIX_ORIGINATION_STATUS_PATCH_MODE:WITHDRAW_ONLY}}); relaxed binding alone would map that env name
 * to the wrong key.
 */
@Component
public class StatusPatchModeGuard {

    private static final Logger log = LoggerFactory.getLogger(StatusPatchModeGuard.class);

    public static final String WITHDRAW_ONLY = "WITHDRAW_ONLY";
    public static final String ADMIN = "ADMIN";

    private final String mode;
    private final String securityMode;

    public StatusPatchModeGuard(@Value("${helix.origination.status-patch.mode:WITHDRAW_ONLY}") String mode,
                                @Value("${helix.security.mode:none}") String securityMode) {
        this.mode = mode == null ? WITHDRAW_ONLY : mode.strip().toUpperCase(Locale.ROOT);
        this.securityMode = securityMode == null ? "none" : securityMode.strip().toLowerCase(Locale.ROOT);
    }

    @PostConstruct
    void fence() {
        if (!WITHDRAW_ONLY.equals(mode) && !ADMIN.equals(mode)) {
            throw new IllegalStateException("helix.origination.status-patch.mode is '" + mode
                    + "'; it must be WITHDRAW_ONLY or ADMIN");
        }
        if (ADMIN.equals(mode) && !"none".equals(securityMode)) {
            throw new IllegalStateException("STATUS_PATCH_FENCE: the ADMIN status PATCH is a test-stack fixture "
                    + "and cannot run with real authentication (helix.security.mode=" + securityMode
                    + "); unset HELIX_ORIGINATION_STATUS_PATCH_MODE or set it to WITHDRAW_ONLY");
        }
        if (ADMIN.equals(mode)) {
            log.warn("The status PATCH runs in ADMIN mode (test-stack fixture): statuses the lifecycle does not "
                    + "own may be typed; a LIFECYCLE status can still only be re-sent or WITHDRAWN");
        }
    }

    public String mode() {
        return mode;
    }

    public boolean admin() {
        return ADMIN.equals(mode);
    }
}
