package com.helix.common.org;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * Week U2, lane a: where a deal sits in the org hierarchy, decided from its application's {@code branchCode} and ONE
 * {@link OrgUnits.Snapshot} of the org masters. A pure value: {@link #placementOf} makes no read and has no clock.
 *
 * <p>{@code PLACED} carries the chain from the branch up to the root ({@code [{code, level}]}, the branch first). Any
 * other answer is {@code NOT_STATED} with its reason, and an unstated placement matches no org selector key: nothing
 * defaults a deal to a unit, and nothing is inferred from a code's spelling (an ancestor is a parent link, never a
 * prefix).</p>
 *
 * @param status  {@link #PLACED} or {@link #NOT_STATED}
 * @param reason  null when placed; otherwise {@link #NO_BRANCH}, {@link #BRANCH_NOT_ACTIVE}, {@link #NOT_A_BRANCH} or
 *                {@link #CHAIN_BROKEN}
 * @param branchCode the branch the application states (null when it states none)
 * @param chain   the units from the branch up to the root when placed; empty otherwise
 */
public record OrgPlacement(String status, String reason, String branchCode, List<Unit> chain) {

    public static final String PLACED = "PLACED";
    public static final String NOT_STATED = "NOT_STATED";
    public static final String NO_BRANCH = "NO_BRANCH";
    public static final String BRANCH_NOT_ACTIVE = "BRANCH_NOT_ACTIVE";
    public static final String NOT_A_BRANCH = "NOT_A_BRANCH";
    public static final String CHAIN_BROKEN = "CHAIN_BROKEN";

    /** One unit of the chain. */
    public record Unit(String code, String level) { }

    public OrgPlacement {
        chain = chain == null ? List.of() : List.copyOf(chain);
    }

    public boolean placed() {
        return PLACED.equals(status);
    }

    /**
     * The deal's placement: {@code PLACED} when {@code branchCode} is an ACTIVE unit at {@link OrgStructurePolicy#BRANCH_LEVEL}
     * whose parents are each ACTIVE and lead to the root at the first level within the structure's levels (at most
     * {@link OrgStructurePolicy#MAX_LEVELS}); {@code NOT_STATED} with the reason otherwise.
     */
    public static OrgPlacement placementOf(String branchCode, OrgUnits.Snapshot snapshot) {
        String code = OrgStructurePolicy.normaliseCode(branchCode);
        if (code == null) return new OrgPlacement(NOT_STATED, NO_BRANCH, null, List.of());
        Map<String, Map<String, Object>> units = snapshot == null ? Map.of() : snapshot.units();
        List<OrgStructurePolicy.Level> levels = snapshot == null ? List.of() : snapshot.levels();
        Map<String, Object> branch = units.get(code);
        if (branch == null || !OrgStructurePolicy.unitActive(branch)) {
            return new OrgPlacement(NOT_STATED, BRANCH_NOT_ACTIVE, code, List.of());
        }
        if (!OrgStructurePolicy.BRANCH_LEVEL.equals(branch.get("level"))) {
            return new OrgPlacement(NOT_STATED, NOT_A_BRANCH, code, List.of());
        }
        int limit = Math.min(Math.max(levels.size(), 0), OrgStructurePolicy.MAX_LEVELS);
        List<Unit> chain = new ArrayList<>();
        String cur = code;
        while (cur != null) {
            Map<String, Object> u = units.get(cur);
            if (u == null || !OrgStructurePolicy.unitActive(u) || chain.size() >= limit) {
                return new OrgPlacement(NOT_STATED, CHAIN_BROKEN, code, List.of());
            }
            String level = u.get("level") instanceof String s ? s : null;
            int at = level == null ? -1 : OrgStructurePolicy.indexOf(levels, level);
            // Each unit is exactly one level below the next one up: the position in the chain fixes the level.
            if (at < 0 || (!chain.isEmpty() && at != OrgStructurePolicy.indexOf(levels, chain.get(chain.size() - 1).level()) - 1)) {
                return new OrgPlacement(NOT_STATED, CHAIN_BROKEN, code, List.of());
            }
            for (Unit seen : chain) {
                if (seen.code().equals(cur)) return new OrgPlacement(NOT_STATED, CHAIN_BROKEN, code, List.of());
            }
            chain.add(new Unit(cur, level));
            Object parent = u.get("parent");
            cur = parent instanceof String p && !p.isBlank() ? p : null;
            if (cur == null && at != 0) return new OrgPlacement(NOT_STATED, CHAIN_BROKEN, code, List.of());
        }
        return new OrgPlacement(PLACED, null, code, chain);
    }

    /** The placement as recorded on a routing basis: {@code {status, reason?, branchCode?, chain}}. */
    public Map<String, Object> toMap() {
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("status", status);
        if (reason != null) out.put("reason", reason);
        if (branchCode != null) out.put("branchCode", branchCode);
        List<Map<String, Object>> c = new ArrayList<>();
        for (Unit u : chain) {
            Map<String, Object> m = new LinkedHashMap<>();
            m.put("code", u.code());
            m.put("level", u.level());
            c.add(m);
        }
        out.put("chain", c);
        return out;
    }
}
