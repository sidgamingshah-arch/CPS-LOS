package com.helix.common.privacy;

import java.util.List;
import java.util.Map;

/**
 * The personal-data categories ONE service holds (G3), declared in that service's own code — never from a master or a
 * request, so every SQL fragment here is the owning service's, not user input. A service that holds no borrower-side
 * personal data declares none, and its {@code /api/data-protection/inventory} says so.
 *
 * <p>helix-common's {@link DataProtectionService} reads, previews and (when an approved sweep or erasure asks) acts on
 * exactly these categories and no other table; an append-only trail ({@link DataProtection#NEVER_IN_SCOPE}) can never
 * be declared.</p>
 */
public interface PersonalDataCatalog {

    /** The categories, in display order. */
    List<Category> categories();

    /**
     * One category of personal data in one table.
     *
     * @param code             the data-category code a RETENTION_RULE / LEGAL_HOLD / PROCESSING_PURPOSE names
     * @param label            for people
     * @param table            the table
     * @param idColumn         its primary key
     * @param baseWhere        a condition every read applies (e.g. only PERSON nodes); null for none
     * @param exportColumns    what a data-subject export shows
     * @param anonymise        column → replacement literal written by ANONYMISE (a JSON column gets valid JSON)
     * @param clockSql         SQL expression for when the retention period starts for a row (null: never assessable)
     * @param eligibleWhere    SQL condition under which a row may be acted on at all (e.g. the relationship has ended)
     * @param subjectRefSql    SQL expression giving the counterparty reference the row belongs to (holds, erasure)
     * @param subjectMatch     identifier kind (COUNTERPARTY_REF, PAN, NAME, ...) → SQL condition with ONE {@code ?}
     * @param deletable        DELETE may remove the row (false: a DELETE rule anonymises instead and says why)
     * @param note             what the category holds and why the platform keeps it
     * @param relatedRefsSql   null, or a SELECT of {@code (dp_id, dp_ref)} pairs: further subject references a row is
     *                         held under besides its own ({@code subjectRefSql}) — a SUBJECT legal hold naming any of them
     *                         covers the row too (Theme P: a person's rows are held by a hold on any counterparty the
     *                         person is or was linked to, since that relationship decides their retention)
     */
    record Category(String code, String label, String table, String idColumn, String baseWhere,
                    List<String> exportColumns, Map<String, String> anonymise, String clockSql, String eligibleWhere,
                    String subjectRefSql, Map<String, String> subjectMatch, boolean deletable, String note,
                    String relatedRefsSql) {

        /** A category whose rows are held under their own subject reference only. */
        public Category(String code, String label, String table, String idColumn, String baseWhere,
                        List<String> exportColumns, Map<String, String> anonymise, String clockSql, String eligibleWhere,
                        String subjectRefSql, Map<String, String> subjectMatch, boolean deletable, String note) {
            this(code, label, table, idColumn, baseWhere, exportColumns, anonymise, clockSql, eligibleWhere, subjectRefSql,
                    subjectMatch, deletable, note, null);
        }
    }
}
