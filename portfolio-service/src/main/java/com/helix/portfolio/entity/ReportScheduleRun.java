package com.helix.portfolio.entity;

import jakarta.persistence.Column;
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

/**
 * Theme M: one SENT scheduled report send — a {@code REPORT_SCHEDULE} for one period (a day, an ISO week, a month).
 * Unique on (schedule key, period): the idempotency of a schedule within its period.
 */
@Entity
@Table(name = "report_schedule_runs",
        uniqueConstraints = @UniqueConstraint(name = "uq_report_schedule_period", columnNames = {"scheduleKey", "period"}),
        indexes = @Index(name = "idx_report_schedule_runs_key", columnList = "scheduleKey"))
@Getter
@Setter
public class ReportScheduleRun {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(nullable = false, length = 80)
    private String scheduleKey;

    private Integer scheduleVersion;

    @Column(nullable = false, length = 120)
    private String reportKey;

    @Column(length = 60)
    private String dataset;

    @Column(nullable = false, length = 20)
    private String cadence;

    @Column(nullable = false, length = 20)
    private String period;

    @Column(nullable = false, length = 20)
    private String status;

    private Integer rowCount;

    @Column(length = 1000)
    private String recipientRoles;

    private Long noticeId;

    @Column(nullable = false, length = 120)
    private String ranBy;

    @Column(nullable = false)
    private Instant createdAt;
}
