package com.helix.counterparty.service;

import com.helix.common.web.ApiException;

import java.time.LocalDate;
import java.util.Locale;

/**
 * Shared, side-effect-free value helpers for the inbound source-system feeds: lenient parsing of
 * vendor-rendered strings and strict coercion of an accepted value onto a typed profile column.
 *
 * <p>The asymmetry is deliberate. On INGEST a malformed vendor value is dropped and surfaced as a
 * warning (never a silent failure and never a 500) because the ingest is advisory. On ACCEPT — the
 * named human's authoritative profile write — a malformed value is a hard {@code 400}: an
 * unparseable figure must not be coerced into a profile column by guesswork.</p>
 */
final class SourceValues {

    private SourceValues() {
    }

    static boolean blank(String s) {
        return s == null || s.isBlank();
    }

    /** Trimmed text, or null when blank. */
    static String text(String s) {
        return blank(s) ? null : s.trim();
    }

    /** Trimmed + upper-cased text (locale-independent), or null when blank. */
    static String upper(String s) {
        return blank(s) ? null : s.trim().toUpperCase(Locale.ROOT);
    }

    /** Truncate for a bounded column / audit summary; null-safe. */
    static String clip(String s, int max) {
        if (s == null) return null;
        return s.length() <= max ? s : s.substring(0, max);
    }

    /** Lenient ISO-date parse for an INGEST path: an unusable value becomes null, never an error. */
    static LocalDate date(String v) {
        if (blank(v)) return null;
        try {
            return LocalDate.parse(v.trim());
        } catch (Exception ignore) {
            return null;
        }
    }

    // ---- strict coercion, used only on the human ACCEPT path ----

    static LocalDate requireDate(String fieldKey, String v) {
        LocalDate d = date(v);
        if (d == null) {
            throw ApiException.badRequest(
                    "Sourced value for '%s' is not an ISO date (yyyy-MM-dd): %s".formatted(fieldKey, v));
        }
        return d;
    }

    static Integer requireInt(String fieldKey, String v) {
        try {
            return Integer.valueOf(v.trim());
        } catch (Exception e) {
            throw ApiException.badRequest(
                    "Sourced value for '%s' is not a whole number: %s".formatted(fieldKey, v));
        }
    }

    static Double requireDouble(String fieldKey, String v) {
        try {
            double d = Double.parseDouble(v.trim());
            if (!Double.isFinite(d)) {
                throw new NumberFormatException(v);
            }
            return d;
        } catch (Exception e) {
            throw ApiException.badRequest(
                    "Sourced value for '%s' is not a number: %s".formatted(fieldKey, v));
        }
    }
}
