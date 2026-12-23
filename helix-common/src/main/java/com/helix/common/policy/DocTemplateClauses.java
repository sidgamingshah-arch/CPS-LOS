package com.helix.common.policy;

import java.util.List;

/**
 * Theme O (BDB week 4): the clause list a {@code DOC_TEMPLATE_MASTER} record renders when it names none. ONE constant,
 * read by decision-service's document generation (a payload or variant with no {@code clauses}) and by config-service's
 * guards over the clauses a template uses (the shipped clause text that cannot be retired, a document language's
 * coverage), so the guards see exactly the clauses a clause-less template renders.
 */
public final class DocTemplateClauses {

    /** The clauses of a template that names none, in render order. */
    public static final List<String> DEFAULT = List.of("definitions", "facility", "interest", "covenants",
            "events_of_default");

    private DocTemplateClauses() {
    }
}
