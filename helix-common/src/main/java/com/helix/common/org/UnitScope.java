package com.helix.common.org;

import com.helix.common.actor.PrincipalKind;
import com.helix.common.rbac.ActorDirectory;
import com.helix.common.rbac.ProtectedAction;
import com.helix.common.web.ApiException;
import org.springframework.http.HttpStatus;

import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.function.Supplier;

/**
 * Week U3, lane b: the OWN-UNIT read scope — the rows of the deals booked in the reader's org unit or any unit under it.
 * Beside {@code -bankwide} (every row) and {@code -own-book} (the reader's RM book), a holder of a surface's
 * {@code -own-unit} action reads by unit. Every such action ships with NO role: a bank grants one through ACTION_ROLE
 * (maker-checker), so as shipped nobody reads by unit and every read answers as before.
 *
 * <p><b>The reader's unit</b> is their ACTOR_ROLE {@code orgUnit}, read STRICTLY by {@link #resolveReader}: the
 * directory's fail-open null is told apart from "names no unit" through {@link ActorDirectory#recordKeysNaming}, and the
 * unit must be an ACTIVE unit of the org snapshot. <b>A deal's unit</b> is its APPLICATION's {@code branchCode} placed
 * through {@link OrgPlacement#placementOf} (never the counterparty's home branch); an unplaced deal is in no unit's
 * scope, so even the root unit's scope is not bank-wide. A counterparty-level row is judged by the counterparty's
 * {@code homeBranchCode}, placed the same way. Both are read live on every request: nothing here is cached beyond the
 * one instance, which a caller builds per request.</p>
 *
 * <p>A pure value apart from {@link #resolveReader}: {@link #admitsBranch} makes no read and has no clock.</p>
 */
public final class UnitScope {

    /** The scope level every own-unit answer states. */
    public static final String LEVEL = "OWN_UNIT";

    /** 502: the org masters, the application list or the counterparty list could not be read. */
    public static final String UNAVAILABLE = "UNIT_SCOPE_UNAVAILABLE";
    /** 503: the role directory could not be read under the fail-open posture, so the reader's unit is unknown. */
    public static final String DIRECTORY_UNREADABLE = "UNIT_SCOPE_DIRECTORY_UNREADABLE";
    /** 403: the reader's ACTOR_ROLE names no {@code orgUnit}. */
    public static final String NOT_STATED = "UNIT_NOT_STATED";
    /** 403: the unit the reader's ACTOR_ROLE names is not an ACTIVE unit. */
    public static final String NOT_ACTIVE = "UNIT_NOT_ACTIVE";
    /** 403: a unit scope is a person's; a SERVICE or AI principal never reads one. */
    public static final String PERSON_ONLY = "UNIT_SCOPE_PERSON_ONLY";

    /** The reader whose unit the scope reads: their name, the unit's code, its level and its name (both may be null). */
    public record Reader(String actor, String unit, String unitLevel, String unitName) { }

    private final Reader reader;
    private final OrgUnits.Snapshot snapshot;
    private final Map<String, Boolean> memo = new HashMap<>();

    private UnitScope(Reader reader, OrgUnits.Snapshot snapshot) {
        this.reader = reader;
        this.snapshot = snapshot;
    }

    /** The scope of {@code reader} over ONE snapshot of the org masters. Build one per request. */
    public static UnitScope of(Reader reader, OrgUnits.Snapshot snapshot) {
        if (reader == null || reader.unit() == null) throw new IllegalArgumentException("a unit scope needs a unit");
        return new UnitScope(reader, snapshot);
    }

    public Reader reader() {
        return reader;
    }

    public String unit() {
        return reader.unit();
    }

    /**
     * True only when {@code branchCode} is PLACED ({@link OrgPlacement#placementOf}) and its chain contains the reader's
     * unit. Memoised per branch code within this instance (one request), never across requests.
     */
    public synchronized boolean admitsBranch(String branchCode) {
        String code = OrgStructurePolicy.normaliseCode(branchCode);
        if (code == null) return false;
        Boolean known = memo.get(code);
        if (known != null) return known;
        OrgPlacement p = OrgPlacement.placementOf(code, snapshot);
        boolean in = false;
        if (p.placed()) {
            for (OrgPlacement.Unit u : p.chain()) {
                if (u.code().equals(reader.unit())) {
                    in = true;
                    break;
                }
            }
        }
        memo.put(code, in);
        return in;
    }

    /** {@code {level: OWN_UNIT, unit, unitLevel, unitName, statement}}, for an answer to state its scope. */
    public Map<String, Object> view() {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("level", LEVEL);
        m.put("unit", reader.unit());
        m.put("unitLevel", reader.unitLevel());
        m.put("unitName", reader.unitName());
        m.put("statement", statement());
        return m;
    }

    /** One sentence for people: whose deals the scope reads. */
    public String statement() {
        String name = reader.unitName() == null ? reader.unit() : reader.unitName() + " (" + reader.unit() + ")";
        return "Your unit: the deals booked at a branch in " + name + " or a unit under it; a deal with no branch, or "
                + "whose branch is not active, is in no unit.";
    }

    /**
     * The reader's unit, read STRICTLY. Called only after the caller has read {@code rolesFor(actor)} non-null and found
     * that the roles reach {@code action}. Refusals, each message beginning with its code:
     * <ul>
     *   <li>the principal kind is not HUMAN: 403 {@value #PERSON_ONLY}; a null kind (the fail-open outage) is 503
     *       {@value #DIRECTORY_UNREADABLE};</li>
     *   <li>the ACTOR_ROLE names no {@code orgUnit}: 403 {@value #NOT_STATED} — unless the directory could not be read
     *       (fail-open), which is 503 {@value #DIRECTORY_UNREADABLE};</li>
     *   <li>the unit is not an ACTIVE unit of the snapshot: 403 {@value #NOT_ACTIVE}.</li>
     * </ul>
     * The snapshot is read only once a unit is stated, so a reader naming none meets no org read. Then
     * {@link ActorDirectory#requireStepUp} for {@code action}, as the other scopes do.
     */
    public static UnitScope resolveReader(ActorDirectory d, String actor, ProtectedAction action,
                                          Supplier<OrgUnits.Snapshot> snapshot) {
        PrincipalKind kind = d.principalKind(actor);
        if (kind == null) throw unreadable(actor, action);
        if (kind != PrincipalKind.HUMAN) {
            throw ApiException.forbiddenAutonomy(PERSON_ONLY + ": " + actor + " is a " + kind + " principal, and a unit "
                    + "scope (" + action.key() + ") is a person's read; nothing was shown or counted");
        }
        String raw = d.orgUnit(actor);
        String unit = OrgStructurePolicy.normaliseCode(raw);
        if (unit == null) {
            List<String> keys = d.recordKeysNaming(actor);
            if (keys == null) throw unreadable(actor, action);
            throw ApiException.forbiddenAutonomy(NOT_STATED + ": " + actor + " holds " + action.key() + ", but their "
                    + "ACTOR_ROLE record names no org unit (set its orgUnit in Master Data, ACTOR_ROLE); nothing was "
                    + "shown or counted");
        }
        OrgUnits.Snapshot s = snapshot.get();
        Map<String, Object> u = s == null ? null : s.units().get(unit);
        if (u == null || !OrgStructurePolicy.unitActive(u)) {
            throw ApiException.forbiddenAutonomy(NOT_ACTIVE + ": " + actor + "'s ACTOR_ROLE names org unit " + unit
                    + ", which is not an active unit; nothing was shown or counted");
        }
        d.requireStepUp(actor, action);
        String level = u.get("level") instanceof String l ? l : null;
        String name = u.get("name") instanceof String n && !n.isBlank() ? n.strip() : null;
        return of(new Reader(actor, unit, level, name), s);
    }

    /**
     * True when {@code e} is a refusal a holder of the surface's own-book action falls back from (Decision D4): the
     * reader names no unit, or a unit that is not active. Never the outage or the person-only refusal.
     */
    public static boolean fallsBack(Throwable e) {
        if (!(e instanceof ApiException a) || a.getStatus() != HttpStatus.FORBIDDEN || a.getMessage() == null) return false;
        return a.getMessage().startsWith(NOT_STATED + ":") || a.getMessage().startsWith(NOT_ACTIVE + ":");
    }

    /**
     * The one-sentence note an answer carries when a holder of {@code unitAction} falls back to their own book because
     * of {@code e} (a {@link #fallsBack} refusal).
     */
    public static String fallbackNote(String actor, ProtectedAction unitAction, Throwable e) {
        boolean notStated = e != null && e.getMessage() != null && e.getMessage().startsWith(NOT_STATED + ":");
        return "You hold " + unitAction.key() + ", but your ACTOR_ROLE "
                + (notStated ? "names no org unit" : "names an org unit that is not active")
                + ", so your own book is shown.";
    }

    /** 502 {@value #UNAVAILABLE}: {@code what} could not be read; {@code why} is the upstream's own reason. */
    public static ApiException unavailable(String what, String why) {
        return new ApiException(HttpStatus.BAD_GATEWAY, UNAVAILABLE + ": the unit scope needs " + what + ", which could "
                + "not be read (" + why + "); nothing was shown or counted");
    }

    private static ApiException unreadable(String actor, ProtectedAction action) {
        return new ApiException(HttpStatus.SERVICE_UNAVAILABLE, DIRECTORY_UNREADABLE + ": the role directory could not "
                + "be read, so " + actor + "'s org unit for " + action.key() + " is unknown; nothing was shown or counted");
    }
}
