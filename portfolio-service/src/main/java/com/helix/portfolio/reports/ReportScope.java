package com.helix.portfolio.reports;

import java.util.Set;

/**
 * Theme M: whose rows a reader may see in a scoped dataset. {@code BANKWIDE} (REPORT_DATASET_BANKWIDE) sees every row;
 * {@code OWN_BOOK} (REPORT_DATASET_OWN_BOOK, an RM) sees the rows of the counterparties whose RM of record they are —
 * read LIVE from counterparty-service, so an accepted reassignment moves them — and the rows that name them (a task
 * assigned to them, an MER item they own).
 */
public record ReportScope(String kind, String actor, Set<String> counterpartyRefs, Set<String> applicationRefs) {

    public static final String BANKWIDE = "BANKWIDE";
    public static final String OWN_BOOK = "OWN_BOOK";

    public boolean bankwide() {
        return BANKWIDE.equals(kind);
    }
}
