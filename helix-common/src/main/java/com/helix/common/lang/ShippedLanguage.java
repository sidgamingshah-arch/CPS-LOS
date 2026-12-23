package com.helix.common.lang;

import java.util.Locale;

/**
 * Theme O (BDB week 4): the SHIPPED language, the one the code's own text is written in. It is not the same thing as
 * the DEFAULT language:
 * <ul>
 *   <li><b>shipped</b> ({@value #CODE}) is the text compiled into the screens, the notices' templates without a
 *       language suffix and the clause text seeded as {@code en:}. It is never looked up, never a
 *       {@code UI_TRANSLATION} / {@code customerTexts} / {@code _APPLICANT_<LANG>} target, and never retired;</li>
 *   <li><b>default</b> is governed ({@code LANGUAGE.payload.default}): what a person with no preference, or a
 *       counterparty whose preference names no language, gets. It moves only through the default-language switch.</li>
 * </ul>
 * With the shipped default ({@code en}) the two coincide and every output is what it was before the split.
 */
public final class ShippedLanguage {

    /** The shipped language's ISO 639-1 code. */
    public static final String CODE = "en";

    private ShippedLanguage() {
    }

    /** Whether {@code code} names the shipped language (case-insensitive, trimmed); false for null / blank. */
    public static boolean is(String code) {
        return code != null && CODE.equals(code.strip().toLowerCase(Locale.ROOT));
    }
}
