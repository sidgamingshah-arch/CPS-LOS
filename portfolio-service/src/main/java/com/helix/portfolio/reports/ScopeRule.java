package com.helix.portfolio.reports;

import java.util.List;
import java.util.Map;

/**
 * Theme M: how a scoped dataset's row is matched to an {@link ReportScope#OWN_BOOK} reader — by a deal reference, a
 * counterparty reference, or a field naming the reader themself. A BANKWIDE reader sees every row; an own-book reader
 * sees a row when ANY listed field matches.
 */
public record ScopeRule(List<String> applicationRefFields, List<String> counterpartyRefFields,
                        List<String> actorFields) {

    public boolean admits(Map<String, Object> row, ReportScope scope) {
        if (scope.bankwide()) return true;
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
