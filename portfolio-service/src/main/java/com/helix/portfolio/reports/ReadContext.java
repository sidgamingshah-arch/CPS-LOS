package com.helix.portfolio.reports;

import java.util.function.Supplier;

/**
 * Theme M: the reader a dataset is read for. The scope is resolved lazily and once: a legacy (unscoped) dataset never
 * resolves it, so its behaviour is unchanged.
 */
public final class ReadContext {

    private final String actor;
    private final Supplier<ReportScope> resolver;
    private ReportScope scope;
    private final java.util.List<String> warnings = new java.util.ArrayList<>();

    public ReadContext(String actor, Supplier<ReportScope> resolver) {
        this.actor = actor;
        this.resolver = resolver;
    }

    public String actor() {
        return actor;
    }

    public synchronized ReportScope scope() {
        if (scope == null) scope = resolver.get();
        return scope;
    }

    /** A sentence the reader must see beside the rows (a truncated source, say). */
    public synchronized void warn(String w) {
        if (w != null && !warnings.contains(w)) warnings.add(w);
    }

    public synchronized java.util.List<String> warnings() {
        return java.util.List.copyOf(warnings);
    }

    /** The scope if it was resolved, else null (an unscoped dataset). */
    public synchronized ReportScope resolvedScope() {
        return scope;
    }
}
