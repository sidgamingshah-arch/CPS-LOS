package com.helix.portfolio.reports;

import java.util.List;
import java.util.Map;

/**
 * Theme M: how a scoped dataset's row is matched to an {@link ReportScope#OWN_BOOK} reader — by a deal reference, a
 * counterparty reference, or a field naming the reader themself. A BANKWIDE reader sees every row; an own-book reader
 * sees a row when ANY listed field matches. An {@link ReportScope#OWN_UNIT} reader sees a deal-level row when its deal is
 * in the unit, a row naming no deal when its counterparty is homed in the unit, and then the own-book rule over their own
 * book (empty unless they hold it) and the rows naming them (week U3, lane b).
 */
public record ScopeRule(List<String> applicationRefFields, List<String> counterpartyRefFields,
                        List<String> actorFields) {

    public boolean admits(Map<String, Object> row, ReportScope scope) {
        if (scope.bankwide()) return true;
        if (scope.ownUnit()) {
            // U3b: a deal-level row (one carrying any application value) is judged by its DEAL's unit only; a row naming
            // no deal by its counterparty's home branch. The own book (when held) and the reader's own rows follow below.
            boolean namesDeal = false;
            for (String f : applicationRefFields) {
                Object v = row.get(f);
                // A dataset states an absent deal as ThemeMDatasets.UNSPECIFIED: that row names no deal either.
                if (v == null || String.valueOf(v).isBlank() || ThemeMDatasets.UNSPECIFIED.equals(String.valueOf(v))) {
                    continue;
                }
                namesDeal = true;
                if (scope.unitApplicationRefs().contains(String.valueOf(v))) return true;
            }
            if (!namesDeal) {
                for (String f : counterpartyRefFields) {
                    Object v = row.get(f);
                    if (v != null && scope.unitCounterpartyRefs().contains(String.valueOf(v))) return true;
                }
            }
        }
        for (String f : applicationRefFields) {
            Object v = row.get(f);
            if (v != null && scope.applicationRefs().contains(String.valueOf(v))) return true;
        }
        for (String f : counterpartyRefFields) {
            Object v = row.get(f);
            if (v != null && scope.counterpartyRefs().contains(String.valueOf(v))) return true;
        }
        for (String f : actorFields) {
            Object v = row.get(f);
            if (v != null && String.valueOf(v).equalsIgnoreCase(scope.actor())) return true;
        }
        return false;
    }
}
