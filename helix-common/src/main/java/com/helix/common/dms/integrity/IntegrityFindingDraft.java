package com.helix.common.dms.integrity;

import java.util.Map;

/**
 * One finding as a check produced it, before it is persisted: what was observed and the evidence for it. A finding
 * is an INDICATOR for a person to look at, never a verdict — no check blocks a document by itself, except a matched
 * malware signature (and an unscanned file under the fail-closed setting), which quarantines it until a named person
 * dispositions it.
 *
 * @param category  MALWARE | TAMPER | CERTIFICATE | VALIDITY | CHECK
 * @param code      a stable code (e.g. PDF_INCREMENTAL_UPDATE)
 * @param severity  INFO | WARN | HIGH
 * @param title     one sentence for a person
 * @param evidence  what was found and where (offsets, objects, quoted text, dates); JSON-ready, fixed key order
 * @param blocking  true only for the quarantine findings (INFECTED; NOT_SCANNED when fail-closed)
 */
public record IntegrityFindingDraft(String category, String code, String severity, String title,
                                    Map<String, Object> evidence, boolean blocking) {

    public static IntegrityFindingDraft of(String category, String code, String severity, String title,
                                           Map<String, Object> evidence) {
        return new IntegrityFindingDraft(category, code, severity, title, evidence, false);
    }
}
