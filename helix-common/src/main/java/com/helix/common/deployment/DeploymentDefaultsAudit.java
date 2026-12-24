package com.helix.common.deployment;

import com.helix.common.audit.AuditService;
import com.helix.common.web.HumanText;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.boot.CommandLineRunner;
import org.springframework.core.Ordered;
import org.springframework.core.annotation.Order;
import org.springframework.stereotype.Component;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * Puts a deployment's SET defaults on the trail (U2 lane b, round 2, owner decision b-gov-1). When any
 * {@code helix.deployment.*} key is SET (its source is not the shipped default), each boot of each service stamps ONE
 * {@code audit.engine("DEPLOYMENT_DEFAULTS_BOUND", "Deployment", "defaults", …)} naming every SET key with its value.
 * With nothing set nothing is written, so the shipped stack's trail is byte-identical.
 *
 * <p>A command-line runner after helix-common's {@code StartupSerialiser} (so under the startup lock) with no
 * transaction of its own: {@link AuditService#engine} opens one. A write that fails refuses the boot, as any startup
 * runner does: a SET deployment default never runs unrecorded.</p>
 */
@Component
@Order(Ordered.LOWEST_PRECEDENCE)
public class DeploymentDefaultsAudit implements CommandLineRunner {

    public static final String EVENT = "DEPLOYMENT_DEFAULTS_BOUND";
    public static final String SUBJECT_TYPE = "Deployment";
    public static final String SUBJECT_ID = "defaults";

    private static final Logger log = LoggerFactory.getLogger(DeploymentDefaultsAudit.class);

    private final ObjectProvider<AuditService> audit;

    public DeploymentDefaultsAudit(ObjectProvider<AuditService> audit) {
        this.audit = audit;
    }

    /** Every SET key with its effective value, in the holder's key order; empty when nothing is set. */
    static Map<String, Object> setValues() {
        Map<String, Object> out = new LinkedHashMap<>();
        for (DeploymentDefaults.Entry e : DeploymentDefaults.statement()) {
            if (e.source() == DeploymentDefaults.Source.SET) out.put(e.key(), e.value());
        }
        return out;
    }

    @Override
    public void run(String... args) {
        Map<String, Object> set = setValues();
        if (set.isEmpty()) return;
        AuditService a = audit.getIfAvailable();
        if (a == null) {
            log.warn("{}: {} deployment default(s) set but this service holds no audit trail to record them", EVENT,
                    set.size());
            return;
        }
        List<String> parts = new ArrayList<>();
        set.forEach((k, v) -> parts.add(k + "=" + v));
        a.engine(EVENT, SUBJECT_TYPE, SUBJECT_ID,
                "Deployment defaults bound at startup with " + set.size() + " key(s) set: " + HumanText.list(parts)
                        + "; every other key is its shipped value", set);
    }
}
