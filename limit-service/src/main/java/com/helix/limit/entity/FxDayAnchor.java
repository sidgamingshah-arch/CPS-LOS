package com.helix.limit.entity;

import jakarta.persistence.Column;
import jakarta.persistence.Entity;
import jakarta.persistence.GeneratedValue;
import jakarta.persistence.GenerationType;
import jakarta.persistence.Id;
import jakarta.persistence.Index;
import jakarta.persistence.Table;
import lombok.Getter;
import lombok.Setter;

import java.time.LocalDate;

/** A currency's day anchor: the rate its daily band is measured from (the rate in force at the day's first write). */
@Entity
@Table(name = "fx_day_anchors", indexes = {
        @Index(name = "uk_fx_day_anchors_currency", columnList = "currency", unique = true)
})
@Getter
@Setter
public class FxDayAnchor {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(nullable = false, length = 3)
    private String currency;

    @Column(nullable = false)
    private LocalDate anchorDay;

    @Column(nullable = false)
    private double anchorRate;
}
