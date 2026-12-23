package com.helix.workflow.service;

import com.helix.common.actor.PrincipalKind;
import com.helix.common.rbac.ActorDirectory;
import com.helix.common.rbac.ProtectedAction;
import com.helix.workflow.client.SpreadMakerClient;

import java.util.EnumMap;
import java.util.Map;
import java.util.Optional;
import java.util.Set;
import java.util.function.Supplier;

/**
 * The ACTOR_ROLE directory's answers about ONE request's principal, read BEFORE the engine opens its write
 * transaction and replayed inside it (#302). The directory is an HTTP read of config-service with a TTL cache:
 * when the TTL lapsed, or when {@code WorkflowEngine.requireRole} re-read it for a principal the snapshot did not
 * hold, that read used to run while the single SQLite connection was held, so a hung config-service froze every
 * other deal's read for as long as it hung. Now the engine takes a pin first ({@link #take}), outside any
 * transaction, and every directory question the transaction asks about that principal is answered from it.
 *
 * <p>An answer is stored as it came: a value, or the exception the directory threw (the fail-closed posture's
 * 403 above all). Replaying the exception at the point the transaction asks keeps every refusal where, and as,
 * it was: a pin is never a reason to refuse earlier, or to refuse something the transaction would not have
 * asked about. A principal the name rule makes a system principal is not pinned (no directory read answers it),
 * and a question about any OTHER principal falls through to the live directory, unchanged.</p>
 *
 * <p>The one re-read {@code requireRole} makes for a principal the cached snapshot holds no record for is made
 * here too, outside the transaction: a HUMAN with an empty role set is re-read once (the directory invalidated
 * first), and the pin holds the re-read answer, exactly what the in-transaction re-read would have seen.</p>
 */
public final class DirectoryPin {

    /** A directory answer as it came: its value, or the exception it threw (replayed by {@link #get}). */
    record Answer<T>(T value, RuntimeException error) {
        T get() {
            if (error != null) throw error;
            return value;
        }

        static <T> Answer<T> of(Supplier<T> read) {
            try {
                return new Answer<>(read.get(), null);
            } catch (RuntimeException e) {
                return new Answer<>(null, e);
            }
        }
    }

    /**
     * @param kind          the resolver's reading of the principal ({@link ActorTypeResolver#kindOf}), never null
     * @param principalKind the directory's own {@link ActorDirectory#principalKind} answer (null: not pinned)
     * @param roles         {@link ActorDirectory#rolesFor} after at most one re-read (null: not pinned)
     * @param allowed       {@link ActorDirectory#allowedRolesFor} for the actions the engine gates on
     * @param makersRef     the deal whose spread makers were read ahead (null: none)
     * @param makers        {@link SpreadMakerClient#makersOf} for {@code makersRef}
     * @param stepUp        {@link ActorDirectory#requireStepUp} for the actions the engine gates on, as it answered
     *                      (Theme R; empty for a principal that is not a person)
     */
    record Pin(String actor, PrincipalKind kind, Answer<PrincipalKind> principalKind, Answer<Set<String>> roles,
               Map<ProtectedAction, Set<String>> allowed, String makersRef,
               Answer<Optional<SpreadMakerClient.SpreadMakers>> makers,
               Map<ProtectedAction, Answer<Boolean>> stepUp) {

        Pin withMakers(String ref, Answer<Optional<SpreadMakerClient.SpreadMakers>> m) {
            return new Pin(actor, kind, principalKind, roles, allowed, ref, m, stepUp);
        }

        /**
         * Replays the step-up answer read before the transaction for {@code action} (a 403 {@code STEP_UP_REQUIRED}
         * is thrown again here); false when none was pinned for it, so the caller asks the live directory.
         */
        boolean replayStepUp(ProtectedAction action) {
            Answer<Boolean> a = stepUp == null ? null : stepUp.get(action);
            if (a == null) return false;
            a.get();
            return true;
        }

        /** Whether WORKFLOW_ADVANCE would refuse this principal on the pinned answers (its routed-owner door). */
        boolean mayNeedRoutedOwnerDoor() {
            if (kind != PrincipalKind.HUMAN || roles == null || roles.error() != null || roles.value() == null) {
                return false;
            }
            Set<String> permitted = allowed.get(ProtectedAction.WORKFLOW_ADVANCE);
            return permitted == null || roles.value().stream().noneMatch(permitted::contains);
        }
    }

    /** The actions the engine's {@code requireRole} gates on. */
    static final ProtectedAction[] GATED = {ProtectedAction.WORKFLOW_ADVANCE, ProtectedAction.COMMITTEE_VOTE,
            ProtectedAction.SHARIA_BOARD_VOTE};

    private static final ThreadLocal<Pin> CURRENT = new ThreadLocal<>();

    private DirectoryPin() {
    }

    /** Read the directory's answers about {@code actor} now. Call it OUTSIDE any transaction. */
    static Pin take(ActorDirectory directory, ActorTypeResolver actorTypes, String actor) {
        Pin outer = forActor(actor);
        if (outer != null) return outer;                       // a nested write: the scope's pin stands
        PrincipalKind kind = actorTypes.kindOf(actor);
        if (directory == null || actor == null || actor.isBlank() || PrincipalKind.byName(actor) != null) {
            return new Pin(actor, kind, null, null, Map.of(), null, null, Map.of());
        }
        Answer<PrincipalKind> raw = Answer.of(() -> directory.principalKind(actor));
        Answer<Set<String>> roles = Answer.of(() -> directory.rolesFor(actor));
        if (kind == PrincipalKind.HUMAN && roles.error() == null && roles.value() != null && roles.value().isEmpty()) {
            // requireRole's one re-read for a principal the snapshot holds no record for, made here. It EXPIRES the
            // snapshot rather than dropping it, so during an outage an unknown name cannot take the directory away
            // from every other actor.
            directory.refreshForUnknownActor();
            roles = Answer.of(() -> directory.rolesFor(actor));
        }
        Map<ProtectedAction, Set<String>> allowed = new EnumMap<>(ProtectedAction.class);
        for (ProtectedAction a : GATED) {
            Answer<Set<String>> perm = Answer.of(() -> directory.allowedRolesFor(a));
            if (perm.error() == null && perm.value() != null) allowed.put(a, perm.value());
        }
        // Theme R: the LOGIN_POLICY step-up for each gated action, asked now (the policy is an HTTP read with a TTL
        // cache) and replayed by requireRole inside the transaction. Only a person is asked.
        Map<ProtectedAction, Answer<Boolean>> stepUp = new EnumMap<>(ProtectedAction.class);
        if (kind == PrincipalKind.HUMAN) {
            for (ProtectedAction a : GATED) {
                stepUp.put(a, Answer.of(() -> {
                    directory.requireStepUp(actor, a);
                    return Boolean.TRUE;
                }));
            }
        }
        return new Pin(actor, kind, raw, roles, allowed, null, null, stepUp);
    }

    /**
     * Read the directory's answers about {@code actor} now and run {@code work} with them pinned: the task
     * surface's form of the engine's {@code writeTx} pin. Call it OUTSIDE any transaction. With no directory
     * wired it just runs {@code work}.
     */
    public static <T> T around(ActorDirectory directory, ActorTypeResolver actorTypes, String actor,
                               Supplier<T> work) {
        if (directory == null) return work.get();
        return pinned(take(directory, actorTypes, actor), work);
    }

    /** Run {@code work} with {@code pin} answering the directory for its principal. */
    static <T> T pinned(Pin pin, Supplier<T> work) {
        Pin prev = CURRENT.get();
        CURRENT.set(pin);
        try {
            return work.get();
        } finally {
            if (prev == null) CURRENT.remove();
            else CURRENT.set(prev);
        }
    }

    /** The pin in force for {@code actor}, or null (no pin, or one for another principal). */
    static Pin forActor(String actor) {
        Pin p = CURRENT.get();
        return p != null && p.actor() != null && p.actor().equals(actor) ? p : null;
    }

    /** The pin in force, whoever it is for, or null. */
    static Pin current() {
        return CURRENT.get();
    }
}
