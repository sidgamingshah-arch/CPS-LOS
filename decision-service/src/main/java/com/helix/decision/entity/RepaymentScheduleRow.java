package com.helix.decision.entity;

import jakarta.persistence.Column;
import jakarta.persistence.Entity;
import jakarta.persistence.GeneratedValue;
import jakarta.persistence.GenerationType;
import jakarta.persistence.Id;
import jakarta.persistence.Table;
import lombok.Getter;
import lombok.Setter;

import java.math.BigDecimal;
import java.time.LocalDate;

/** Theme Q: one row of a {@link RepaymentSchedule} version (append-only; never edited). */
@Entity
@Table(name = "repayment_schedule_rows")
@Getter
@Setter
public class RepaymentScheduleRow {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(nullable = false) private Long scheduleId;
    @Column(nullable = false) private int n;
    @Column(nullable = false) private LocalDate dueDate;
    @Column(nullable = false, precision = 22, scale = 4) private BigDecimal opening;
    @Column(nullable = false, precision = 22, scale = 4) private BigDecimal principal;
    @Column(nullable = false, precision = 22, scale = 4) private BigDecimal interest;
    @Column(nullable = false, precision = 22, scale = 4) private BigDecimal payment;
    @Column(nullable = false, precision = 22, scale = 4) private BigDecimal closing;
}
