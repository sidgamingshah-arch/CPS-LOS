package com.helix.config.entity;

import com.helix.common.util.JsonAttributeConverters;
import jakarta.persistence.Column;
import jakarta.persistence.Convert;
import jakarta.persistence.Entity;
import jakarta.persistence.GeneratedValue;
import jakarta.persistence.GenerationType;
import jakarta.persistence.Id;
import jakarta.persistence.Lob;
import jakarta.persistence.Table;
import lombok.Getter;
import lombok.Setter;

import java.time.Instant;
import java.util.Map;

/**
 * U4 lane d: one proposed change to a person's access (V2.550) — a JOINER, a MOVER or a LEAVER (a REVOCATION from an
 * access review, Tier 2). It pins the person's ACTOR_ROLE and USER_HIERARCHY versions at proposal; PENDING until a
 * DIFFERENT person holding ACCESS_ADMIN approves it (APPLIED: every record moves in one transaction) or rejects it
 * (REJECTED), or its proposer withdraws it (WITHDRAWN). At most one PENDING change per person (the partial unique index
 * {@code ux_user_admin_change_pending}, both lines). It never holds a credential.
 */
@Entity
@Table(name = "user_admin_changes")
@Getter
@Setter
public class UserChange {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    /** The numeric id as text, set right after the insert (no letter prefix). */
    @Column(name = "change_ref", length = 24)
    private String changeRef;

    @Column(nullable = false, length = 16)
    private String kind;

    /** The person's key in its canonical lower-case form (the lock key and the one-PENDING index column). */
    @Column(name = "actor_key", nullable = false, length = 80)
    private String actorKey;

    @Column(length = 80)
    private String username;

    /** The proposed end state: displayName, roles, orgUnit, hierarchy, login (and, for a MOVER, which keys it sets). */
    @Lob
    @Convert(converter = JsonAttributeConverters.MapConverter.class)
    @Column(nullable = false, length = 8000)
    private Map<String, Object> proposed;

    @Column(name = "pinned_role_version")
    private Integer pinnedRoleVersion;

    @Column(name = "pinned_hierarchy_version")
    private Integer pinnedHierarchyVersion;

    @Column(nullable = false, length = 500)
    private String reason;

    @Column(nullable = false, length = 16)
    private String status;

    @Column(name = "proposed_by", nullable = false, length = 120)
    private String proposedBy;

    @Column(name = "proposed_at", nullable = false)
    private Instant proposedAt;

    @Column(name = "decided_by", length = 120)
    private String decidedBy;

    @Column(name = "decided_at")
    private Instant decidedAt;

    @Column(name = "decision_comment", length = 500)
    private String decisionComment;

    /** The leaver readiness the approval was decided on (or the last refusal's), as read. */
    @Lob
    @Convert(converter = JsonAttributeConverters.MapConverter.class)
    @Column(length = 16000)
    private Map<String, Object> blockers;

    /** Tier 2: the access-review item a REVOCATION came from. */
    @Column(name = "source_item_id")
    private Long sourceItemId;
}
