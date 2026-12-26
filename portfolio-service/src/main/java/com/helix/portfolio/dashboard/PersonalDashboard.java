package com.helix.portfolio.dashboard;

import com.helix.common.util.JsonAttributeConverters;
import jakarta.persistence.Column;
import jakarta.persistence.Convert;
import jakarta.persistence.Entity;
import jakarta.persistence.GeneratedValue;
import jakarta.persistence.GenerationType;
import jakarta.persistence.Id;
import jakarta.persistence.Index;
import jakarta.persistence.Table;
import jakarta.persistence.UniqueConstraint;
import lombok.Getter;
import lombok.Setter;

import java.time.Instant;
import java.util.Map;

/**
 * Week U5 (lane e): a personal dashboard — the owner's alone (read, edited and deleted only by the person whose
 * {@code ActorIdentity.same} name it was saved under). {@code ownerKey} is the canonical, lower-cased owner name the
 * lookup and the unique index use; every owner check also compares {@code owner} with {@code ActorIdentity.same}.
 * Staff definitions only: no borrower data is held here.
 */
@Entity
@Table(name = "personal_dashboards",
        uniqueConstraints = @UniqueConstraint(name = "uq_personal_dashboard_owner_key",
                columnNames = {"ownerKey", "dashboardKey"}),
        indexes = @Index(name = "idx_personal_dashboards_owner", columnList = "ownerKey"))
@Getter
@Setter
public class PersonalDashboard {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(nullable = false, length = 200)
    private String owner;

    @Column(nullable = false, length = 200)
    private String ownerKey;

    @Column(nullable = false, length = 60)
    private String dashboardKey;

    @Column(nullable = false, length = 120)
    private String title;

    @Convert(converter = JsonAttributeConverters.MapConverter.class)
    @Column(nullable = false, length = 16000)
    private Map<String, Object> definition;

    @Column(nullable = false, length = 64)
    private String definitionSha256;

    @Column(nullable = false)
    private int version;

    @Column(nullable = false)
    private Instant createdAt;

    @Column(nullable = false)
    private Instant updatedAt;
}
