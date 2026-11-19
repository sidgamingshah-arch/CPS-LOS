package com.helix.common.actor;

import java.text.Normalizer;

/**
 * Canonical form for an actor name, so that two spellings of one identity cannot be treated as
 * two different people by a segregation-of-duties check.
 *
 * <h2>The defect this closes</h2>
 * <p>Every maker-checker gate in the platform is ultimately one comparison —
 * {@code actor.equalsIgnoreCase(storedName)} — and every one of them was fed the
 * {@code X-Actor} header verbatim. A name with a trailing <b>U+00A0 NO-BREAK SPACE</b> is
 * therefore <em>named enough</em> to pass the "actor must not be blank" guard and
 * <em>different enough</em> to miss the equality check, which is the whole of a maker-checker
 * pair. The character is 0xA0 in ISO-8859-1, exactly how a servlet container decodes header
 * bytes, so any HTTP client can send it.</p>
 *
 * <p>Neither {@link String#trim()} nor {@link String#strip()} removes it — {@code trim()} cuts at
 * U+0020 and {@code strip()} uses {@link Character#isWhitespace}, which answers {@code false} for
 * a <em>non-breaking</em> space by definition. That is why the hole existed in code that already
 * looked defensive, and why "just call strip()" is not the fix.</p>
 *
 * <h2>The rule</h2>
 * <ol>
 *   <li><b>NFKC</b> compatibility normalisation — folds U+00A0 and the other compatibility
 *       spaces (U+2000-U+200A, U+202F, U+205F, U+3000) onto U+0020, and collapses the
 *       full-width and other compatibility letterforms so {@code ANALYST} cannot arrive as
 *       {@code ＡＮＡＬＹＳＴ} and read as a second person.</li>
 *   <li><b>Invisible characters removed outright</b> — the Unicode <i>format</i> class (Cf:
 *       zero-width space/joiner/non-joiner, BOM, the bidi overrides) and all control characters.
 *       These survive NFKC and are invisible in every UI, so a name carrying one renders exactly
 *       like the real name while comparing unequal to it. They are never part of a person's
 *       identifier, so they are dropped rather than folded.</li>
 *   <li><b>Outer whitespace stripped</b>, after step 1 has turned the exotic spaces into
 *       ordinary ones.</li>
 *   <li><b>Inner whitespace runs collapsed</b> to a single space, so {@code "jane  doe"} and
 *       {@code "jane doe"} are one person.</li>
 * </ol>
 *
 * <p>Case is deliberately <b>not</b> folded here: the platform compares actors with
 * {@code equalsIgnoreCase} and displays the name as entered, and lower-casing every actor would
 * change what the audit trail renders for every existing caller. Canonicalisation is about
 * characters that are invisible or equivalent, not about how someone capitalises their own
 * name.</p>
 *
 * <h2>Where it is applied</h2>
 * <p>At <b>ingress</b>, by {@link ActorHeaderCanonicalisationFilter}, for every request to every
 * service — not at the comparison sites. There are ~70 actor comparisons across nine services and
 * a fix applied at each one is a fix that the next comparison someone writes will not have. The
 * controller receives the canonical string, so the value that is compared and the value that is
 * <em>persisted and stamped on the audit trail</em> are the same canonical string, which also
 * stops a successful bypass from writing a record that renders identically to the real name.</p>
 */
public final class ActorIdentity {

    private ActorIdentity() { }

    /**
     * The canonical form of an actor name, or null for null.
     *
     * <p>Returns the EMPTY STRING for a name that is nothing but invisible characters. That is
     * deliberate: such a value must read as absent to the {@code isBlank()} guards that every
     * write path already has, rather than passing them as a "named" human. Canonicalising is not
     * authorising — a caller that sends only a zero-width space has named nobody.</p>
     */
    public static String canonicalise(String actor) {
        if (actor == null) return null;
        // STEP 1, on the ORIGINAL string and BEFORE normalisation: drop every character that is
        // invisible or an exotic space.
        //
        // The order matters, and getting it wrong is itself a bypass. NFKC folds U+00A0 onto an
        // ordinary U+0020, so normalising first and cleaning afterwards cannot tell a space that
        // was always a space from one that was a NO-BREAK SPACE a moment ago. An INTERIOR U+00A0
        // then becomes a real word break: "alpha.<NBSP>maker" canonicalises to "alpha. maker",
        // which a maker-checker comparison correctly reads as a DIFFERENT name — and so the gate
        // opens for a string that renders indistinguishably from the real one. Removing these
        // characters outright, before anything folds them, is what closes that: an invisible
        // character in an identifier is an intruder, never a separator somebody typed.
        //
        // An ordinary ASCII space is deliberately PRESERVED (step 3 only trims and collapses it),
        // because it genuinely separates words in a display name and removing it would merge two
        // real people — "jane doe" is not "janedoe".
        StringBuilder sb = new StringBuilder(actor.length());
        for (int i = 0; i < actor.length(); ) {
            int cp = actor.codePointAt(i);
            i += Character.charCount(cp);
            if (isInvisible(cp) || isExoticSpace(cp)) continue;
            sb.appendCodePoint(cp);
        }
        // STEP 2: NFKC, which now has no exotic spaces left to fold and does the job it is here
        // for — collapsing compatibility LETTERFORMS, so a full-width "\uff41lpha.maker" cannot
        // stand in for "alpha.maker" as a second person.
        String n = Normalizer.normalize(sb.toString(), Normalizer.Form.NFKC);
        // STEP 3: trim the ends and collapse interior runs of ordinary space.
        return n.strip().replaceAll(" {2,}", " ");
    }

    /** Characters with no glyph: format controls (ZWSP/ZWJ/BOM/bidi), control codes, junk. */
    private static boolean isInvisible(int cp) {
        int type = Character.getType(cp);
        return type == Character.FORMAT || type == Character.CONTROL
                || type == Character.SURROGATE || type == Character.PRIVATE_USE
                || type == Character.UNASSIGNED;
    }

    /** Any space separator that is not the ordinary U+0020 — U+00A0, U+2000-A, U+202F, U+3000. */
    private static boolean isExoticSpace(int cp) {
        if (cp == ' ') return false;
        int type = Character.getType(cp);
        return type == Character.SPACE_SEPARATOR || type == Character.LINE_SEPARATOR
                || type == Character.PARAGRAPH_SEPARATOR;
    }

    /**
     * True when {@code actor} names nobody — null, empty, or only invisible/whitespace
     * characters. The guard every write path wants in place of {@link String#isBlank()}, which
     * answers {@code false} for a lone U+00A0.
     */
    public static boolean isAbsent(String actor) {
        String c = canonicalise(actor);
        return c == null || c.isEmpty();
    }

    /**
     * True for a NON-HUMAN service principal: an absent name, {@code system} / {@code engine}, or a
     * dotted child of either ({@code system.*} / {@code engine.*}), compared case-insensitively on
     * the canonical form. This is the platform's existing name rule (workflow-service's
     * {@code ActorTypeResolver.isSystemPrincipal}), lifted here so a second copy cannot drift; that
     * resolver should delegate to this method when it next changes (open item, P0-3c). It is a NAME
     * rule only: a full principal kind (HUMAN / SERVICE / AI_AGENT) does not exist yet.
     */
    public static boolean isSystemPrincipal(String actor) {
        if (isAbsent(actor)) return true;
        String a = canonicalise(actor).toLowerCase(java.util.Locale.ROOT);
        return a.equals("system") || a.equals("engine")
                || a.startsWith("system.") || a.startsWith("engine.");
    }

    /**
     * True when two actor names denote the same person once canonicalised. Null-safe; two absent
     * actors are NOT the same person, because an absent actor is not a person at all — returning
     * true there would let a maker-checker gate pass itself on a pair of empty names.
     */
    public static boolean same(String a, String b) {
        if (isAbsent(a) || isAbsent(b)) return false;
        return canonicalise(a).equalsIgnoreCase(canonicalise(b));
    }
}
