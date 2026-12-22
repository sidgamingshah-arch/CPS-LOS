package com.helix.portfolio.reports;

import java.util.List;

/**
 * One field in a dataset's whitelist. Type drives which operators and
 * aggregations are valid (a `STRING` cannot be summed; an `INT` can be summed,
 * averaged, or compared with GT/LT; an `ENUM` is selected via IN/EQ).
 *
 * <p>Theme M: a MONEY measure names its row's {@code currencyField}. The engine never adds two currencies: a
 * SUM / AVG / MIN / MAX cell whose rows hold more than one currency is null (Not stated) with a warning, and the
 * result states each money column's currency.</p>
 */
public record FieldSpec(
        String name,
        Type type,
        boolean dimension,    // can appear in groupBy
        boolean measure,      // can appear as a measure (SUM/AVG/etc.)
        List<String> enumValues,  // for ENUM type only — display-only hint, not a hard restrict
        String currencyField      // a money measure: the row field holding its currency; else null
) {
    public enum Type { STRING, NUMBER, INT, ENUM }

    public static FieldSpec dim(String name, Type type) {
        return new FieldSpec(name, type, true, false, List.of(), null);
    }

    public static FieldSpec enumDim(String name, List<String> values) {
        return new FieldSpec(name, Type.ENUM, true, false, values, null);
    }

    public static FieldSpec metric(String name, Type type) {
        return new FieldSpec(name, type, false, true, List.of(), null);
    }

    public static FieldSpec dimAndMetric(String name, Type type) {
        return new FieldSpec(name, type, true, true, List.of(), null);
    }

    /** A money measure in the currency its row states in {@code currencyField}. */
    public static FieldSpec money(String name, String currencyField) {
        return new FieldSpec(name, Type.NUMBER, false, true, List.of(), currencyField);
    }
}
