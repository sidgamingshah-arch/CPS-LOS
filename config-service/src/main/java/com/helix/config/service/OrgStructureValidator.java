package com.helix.config.service;

import com.helix.common.org.OrgStructurePolicy;
import com.helix.common.org.OrgStructurePolicy.Level;
import com.helix.common.web.ApiException;
import com.helix.common.web.HumanText;
import com.helix.config.entity.MasterRecord;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.stereotype.Component;

import java.util.ArrayList;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.TreeSet;

/**
 * Org hierarchy I (week U1, lane f): the org-master rules that read OTHER records, run by the master gate at submit, bulk
 * and approval after helix-common {@link OrgStructurePolicy} has checked the payload itself. A no-op for every other type.
 *
 * <ul>
 *   <li>{@code ORG_UNIT}: its {@code level} is a level of the ACTIVE {@code ORG_STRUCTURE/DEFAULT}; exactly one ACTIVE
 *       root, at the first level, with no parent; every other active unit names an ACTIVE parent exactly one level up;
 *       following the parents never comes back to the unit (no cycle); a unit with ACTIVE children can be neither retired
 *       ({@code active: false}) nor moved to a level its children are not exactly one below.</li>
 *   <li>{@code ORG_STRUCTURE}: a level some ACTIVE unit is at keeps its code and its position (a level may be added
 *       below the ones in use, or relabelled; renaming a level for the screens is NOMENCLATURE's).</li>
 *   <li>{@code ACTOR_ROLE}: the optional {@code orgUnit} names an ACTIVE unit (switched on). Absent, it is not read.</li>
 * </ul>
 * The records are read in-process from the master store; a refusal is 400 naming the record and the reason.
 */
@Component
public class OrgStructureValidator {

    private final ObjectProvider<MasterDataService> masters;

    public OrgStructureValidator(ObjectProvider<MasterDataService> masters) {
        this.masters = masters;
    }

    public void validate(String masterType, String recordKey, Map<String, Object> payload) {
        if (masterType == null) return;
        if (OrgStructurePolicy.UNIT_TYPE.equalsIgnoreCase(masterType)) {
            unit(recordKey, payload == null ? Map.of() : payload);
        } else if (OrgStructurePolicy.STRUCTURE_TYPE.equalsIgnoreCase(masterType)) {
            structure(payload == null ? Map.of() : payload);
        } else if ("ACTOR_ROLE".equalsIgnoreCase(masterType)) {
            actorRole(recordKey, payload == null ? Map.of() : payload);
        }
    }

    // ------------------------------------------------------------------ ORG_UNIT

    private void unit(String key, Map<String, Object> p) {
        String type = OrgStructurePolicy.UNIT_TYPE + " '" + key + "': ";
        List<Level> levels = activeLevels();
        if (levels.isEmpty()) {
            throw ApiException.badRequest(type + "no ORG_STRUCTURE/" + OrgStructurePolicy.STRUCTURE_KEY
                    + " is ACTIVE, so the unit's level cannot be placed; approve the org structure first.");
        }
        String level = String.valueOf(p.get("level"));
        int at = OrgStructurePolicy.indexOf(levels, level);
        if (at < 0) {
            throw ApiException.badRequest(type + "level " + level + " is not a level of ORG_STRUCTURE/"
                    + OrgStructurePolicy.STRUCTURE_KEY + " (" + HumanText.list(codes(levels)) + ").");
        }
        Map<String, Map<String, Object>> units = activeUnits();
        units.put(key, p);   // the unit as it would stand, for the walks below
        boolean active = OrgStructurePolicy.unitActive(p);
        String parent = p.get("parent") instanceof String s ? s : null;

        if (active) {
            if (at == 0) {
                if (parent != null) {
                    throw ApiException.badRequest(type + "a unit at the first level (" + level + ") is the head office "
                            + "and has no parent.");
                }
                for (Map.Entry<String, Map<String, Object>> e : units.entrySet()) {
                    if (e.getKey().equals(key)) continue;
                    if (OrgStructurePolicy.unitActive(e.getValue()) && level.equals(e.getValue().get("level"))) {
                        throw ApiException.badRequest(type + "there is one root, and " + e.getKey()
                                + " is already the ACTIVE unit at the first level (" + level + ").");
                    }
                }
            } else {
                if (parent == null) {
                    throw ApiException.badRequest(type + "a unit at level " + level + " needs a parent at level "
                            + levels.get(at - 1).code() + "; only the head office has none.");
                }
                Map<String, Object> pp = units.get(parent);
                if (pp == null || !OrgStructurePolicy.unitActive(pp)) {
                    throw ApiException.badRequest(type + "parent '" + parent + "' is not an ACTIVE org unit.");
                }
                if (!levels.get(at - 1).code().equals(pp.get("level"))) {
                    throw ApiException.badRequest(type + "parent '" + parent + "' is at level " + pp.get("level")
                            + "; a " + level + " unit's parent must be exactly one level up, at "
                            + levels.get(at - 1).code() + ".");
                }
                Set<String> seen = new HashSet<>();
                String cur = parent;
                while (cur != null) {
                    if (cur.equals(key)) {
                        throw ApiException.badRequest(type + "its parents lead back to itself (a cycle through "
                                + parent + ").");
                    }
                    if (!seen.add(cur)) break;   // a pre-existing loop elsewhere: not this record's to report
                    Map<String, Object> up = units.get(cur);
                    cur = up != null && up.get("parent") instanceof String s ? s : null;
                }
            }
        }
        // Children: ACTIVE units naming this one as their parent.
        List<String> children = new ArrayList<>();
        for (Map.Entry<String, Map<String, Object>> e : units.entrySet()) {
            if (e.getKey().equals(key)) continue;
            Map<String, Object> c = e.getValue();
            if (OrgStructurePolicy.unitActive(c) && key.equals(c.get("parent"))) children.add(e.getKey());
        }
        // A person's ACTOR_ROLE orgUnit must keep naming an ACTIVE unit (ActorDirectory.orgUnit relies on it).
        if (!active) {
            List<String> people = new ArrayList<>();
            for (MasterRecord r : store().listActive("ACTOR_ROLE")) {
                if (r.getPayload() != null && key.equals(r.getPayload().get("orgUnit"))) people.add(r.getRecordKey());
            }
            if (!people.isEmpty()) {
                throw ApiException.badRequest(type + "ACTIVE ACTOR_ROLE records name it as their orgUnit ("
                        + HumanText.sorted(people) + "), so it cannot be retired; move those people first.");
            }
        }
        if (!children.isEmpty()) {
            if (!active) {
                throw ApiException.badRequest(type + "it has ACTIVE child units (" + HumanText.sorted(children)
                        + "), so it cannot be retired; move or retire them first.");
            }
            for (String c : children) {
                int childAt = OrgStructurePolicy.indexOf(levels, String.valueOf(units.get(c).get("level")));
                if (childAt != at + 1) {
                    throw ApiException.badRequest(type + "its ACTIVE child " + c + " is at level "
                            + units.get(c).get("level") + ", which would no longer be exactly one level below "
                            + level + "; move the child first.");
                }
            }
        }
    }

    // ------------------------------------------------------------------ ORG_STRUCTURE

    private void structure(Map<String, Object> p) {
        List<Level> next = OrgStructurePolicy.levels(p);
        List<Level> current = activeLevels();
        if (current.isEmpty()) return;
        Set<String> used = new TreeSet<>();
        for (Map<String, Object> u : activeUnits().values()) {
            if (OrgStructurePolicy.unitActive(u) && u.get("level") instanceof String l) used.add(l);
        }
        for (String l : used) {
            int was = OrgStructurePolicy.indexOf(current, l);
            int now = OrgStructurePolicy.indexOf(next, l);
            if (was >= 0 && now != was) {
                throw ApiException.badRequest(OrgStructurePolicy.STRUCTURE_TYPE + " '" + OrgStructurePolicy.STRUCTURE_KEY
                        + "': level " + l + " is in use by ACTIVE org units, so it must stay at position " + (was + 1)
                        + (now < 0 ? " (this version removes it)" : " (this version moves it to " + (now + 1) + ")")
                        + "; add new levels below the ones in use, or retire the units first.");
            }
        }
    }

    // ------------------------------------------------------------------ ACTOR_ROLE

    private void actorRole(String key, Map<String, Object> p) {
        if (!p.containsKey("orgUnit") || p.get("orgUnit") == null) return;
        Object raw = p.get("orgUnit");
        if (!(raw instanceof String s) || !OrgStructurePolicy.UNIT_CODE.matcher(s).matches()) {
            throw ApiException.badRequest("ACTOR_ROLE '" + key + "': orgUnit must be an org unit code (1-32 capitals, "
                    + "digits, '_' or '-').");
        }
        Map<String, Object> u = activeUnits().get(s);
        if (u == null || !OrgStructurePolicy.unitActive(u)) {
            throw ApiException.badRequest("ACTOR_ROLE '" + key + "': orgUnit '" + s + "' is not an ACTIVE org unit.");
        }
    }

    // ------------------------------------------------------------------ reads

    private MasterDataService store() {
        MasterDataService m = masters.getIfAvailable();
        if (m == null) {
            throw new ApiException(org.springframework.http.HttpStatus.SERVICE_UNAVAILABLE,
                    "the master data service is not available, so the org masters cannot be checked; nothing changed");
        }
        return m;
    }

    /** U2a: the ordered levels of the ACTIVE {@code ORG_STRUCTURE/DEFAULT} (empty when none is ACTIVE); a public read. */
    public List<Level> activeLevels() {
        return store().findActive(OrgStructurePolicy.STRUCTURE_TYPE, OrgStructurePolicy.STRUCTURE_KEY)
                .map(r -> OrgStructurePolicy.levels(r.getPayload())).orElse(List.of());
    }

    /**
     * ACTIVE units by code; the default (no-jurisdiction) line wins when a key has more than one. A retired unit (its
     * payload's {@code active} not true) is included: a reader applies {@link OrgStructurePolicy#unitActive} itself. A
     * public read since U2a (a fresh, mutable map on every call).
     */
    public Map<String, Map<String, Object>> activeUnits() {
        Map<String, Map<String, Object>> out = new LinkedHashMap<>();
        for (MasterRecord r : store().listActive(OrgStructurePolicy.UNIT_TYPE)) {
            Map<String, Object> pl = r.getPayload() == null ? Map.of() : r.getPayload();
            if (r.getJurisdiction() == null || !out.containsKey(r.getRecordKey())) out.put(r.getRecordKey(), pl);
        }
        return out;
    }

    private static List<String> codes(List<Level> levels) {
        return levels.stream().map(Level::code).toList();
    }
}
