package com.helix.portfolio.reports;

import java.util.Map;
import java.util.Set;

/**
 * Theme M: whose rows a reader may see in a scoped dataset. {@code BANKWIDE} (REPORT_DATASET_BANKWIDE) sees every row;
 * {@code OWN_BOOK} (REPORT_DATASET_OWN_BOOK, an RM) sees the rows of the counterparties whose RM of record they are —
 * read LIVE from counterparty-service, so an accepted reassignment moves them — and the rows that name them (a task
 * assigned to them, an MER item they own).
 *
 * <p>Week U3, lane b: {@code OWN_UNIT} (REPORT_DATASET_OWN_UNIT, shipped with no role) sees the rows of the deals booked
 * in the reader's org unit or below it ({@code unitApplicationRefs}, by each application's {@code branchCode}), the
 * counterparty-level rows of counterparties homed there ({@code unitCounterpartyRefs}), the reader's own book when they
 * also hold it ({@code counterpartyRefs} / {@code applicationRefs}) and the rows that name them. {@code unit} is the
 * scope's {@code UnitScope.view()} (null for the other kinds); {@code note} is the sentence a reader who fell back from
 * the unit scope to their own book is told (null otherwise).</p>
 */
public record ReportScope(String kind, String actor, Set<String> counterpartyRefs, Set<String> applicationRefs,
                          Map<String, Object> unit, Set<String> unitApplicationRefs, Set<String> unitCounterpartyRefs,
                          String note) {

    public static final String BANKWIDE = "BANKWIDE";
    public static final String OWN_BOOK = "OWN_BOOK";
    public static final String OWN_UNIT = "OWN_UNIT";

    public ReportScope {
        counterpartyRefs = counterpartyRefs == null ? Set.of() : counterpartyRefs;
        applicationRefs = applicationRefs == null ? Set.of() : applicationRefs;
        unitApplicationRefs = unitApplicationRefs == null ? Set.of() : unitApplicationRefs;
        unitCounterpartyRefs = unitCounterpartyRefs == null ? Set.of() : unitCounterpartyRefs;
    }

    public boolean bankwide() {
        return BANKWIDE.equals(kind);
    }

    public boolean ownUnit() {
        return OWN_UNIT.equals(kind);
    }

    /** The unit's code for an OWN_UNIT scope, else null. */
    public String unitCode() {
        return unit == null || !(unit.get("unit") instanceof String s) ? null : s;
    }
}
