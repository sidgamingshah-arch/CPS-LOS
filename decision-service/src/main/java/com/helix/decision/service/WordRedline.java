package com.helix.decision.service;

import java.util.ArrayList;
import java.util.List;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * Theme A3: the word-level redline of an AI draft against the text a narrative holds now, with every word
 * attributed to whoever wrote it. Deterministic and pure: tokens are words and the whitespace / punctuation
 * runs between them, the diff is a longest-common-subsequence over tokens, and authorship is carried version
 * by version (a token kept from the previous version keeps its author; an inserted token belongs to the author
 * of the version that inserted it). Nothing here judges the text.
 */
public final class WordRedline {

    private WordRedline() {
    }

    /** One run of the redline: EQUAL (kept from the AI draft), INSERT (a person's text) or DELETE (draft text removed). */
    public record Segment(String op, String text, String author) {
    }

    /** One version as the redline reads it. */
    public record Version(String author, String content) {
    }

    private static final Pattern TOKEN = Pattern.compile("\\s+|[\\p{L}\\p{N}][\\p{L}\\p{N}'’.,%\\-]*[\\p{L}\\p{N}%]|[\\p{L}\\p{N}]|[^\\s\\p{L}\\p{N}]");

    static List<String> tokens(String s) {
        List<String> out = new ArrayList<>();
        if (s == null) return out;
        Matcher m = TOKEN.matcher(s);
        while (m.find()) out.add(m.group());
        return out;
    }

    private record Op(char kind, int a, int b) {
    }

    /** LCS edit script of b against a: '=' (a[i] == b[j]), '-' (a[i] removed), '+' (b[j] inserted). */
    private static List<Op> script(List<String> a, List<String> b) {
        int n = a.size();
        int m = b.size();
        // Trim the common prefix and suffix first: a person's edit is usually local, so the quadratic core stays small.
        int pre = 0;
        while (pre < n && pre < m && a.get(pre).equals(b.get(pre))) pre++;
        int suf = 0;
        while (suf < n - pre && suf < m - pre && a.get(n - 1 - suf).equals(b.get(m - 1 - suf))) suf++;
        int an = n - pre - suf;
        int bn = m - pre - suf;
        List<Op> out = new ArrayList<>();
        for (int i = 0; i < pre; i++) out.add(new Op('=', i, i));
        if ((long) an * bn > 4_000_000L) {
            // too large to align word by word: the changed middle is reported as removed then inserted, whole
            for (int i = 0; i < an; i++) out.add(new Op('-', pre + i, -1));
            for (int j = 0; j < bn; j++) out.add(new Op('+', -1, pre + j));
        } else {
            int[][] l = new int[an + 1][bn + 1];
            for (int i = an - 1; i >= 0; i--) {
                for (int j = bn - 1; j >= 0; j--) {
                    l[i][j] = a.get(pre + i).equals(b.get(pre + j)) ? l[i + 1][j + 1] + 1
                            : Math.max(l[i + 1][j], l[i][j + 1]);
                }
            }
            int i = 0;
            int j = 0;
            while (i < an && j < bn) {
                if (a.get(pre + i).equals(b.get(pre + j))) {
                    out.add(new Op('=', pre + i, pre + j));
                    i++;
                    j++;
                } else if (l[i + 1][j] >= l[i][j + 1]) {
                    out.add(new Op('-', pre + i, -1));
                    i++;
                } else {
                    out.add(new Op('+', -1, pre + j));
                    j++;
                }
            }
            for (; i < an; i++) out.add(new Op('-', pre + i, -1));
            for (; j < bn; j++) out.add(new Op('+', -1, pre + j));
        }
        for (int k = 0; k < suf; k++) out.add(new Op('=', n - suf + k, m - suf + k));
        return out;
    }

    /**
     * The redline of {@code versions.get(0)} (the AI draft) against the last version, with each token of the
     * current text attributed to the version author who wrote it. Adjacent runs of one kind and author merge.
     */
    public static List<Segment> redline(List<Version> versions) {
        if (versions == null || versions.isEmpty()) return List.of();
        Version first = versions.get(0);
        List<String> cur = tokens(first.content());
        List<String> authors = new ArrayList<>();
        for (int i = 0; i < cur.size(); i++) authors.add(first.author());
        for (int v = 1; v < versions.size(); v++) {
            List<String> next = tokens(versions.get(v).content());
            List<String> nextAuthors = new ArrayList<>();
            for (int i = 0; i < next.size(); i++) nextAuthors.add(versions.get(v).author());
            for (Op op : script(cur, next)) {
                if (op.kind() == '=') nextAuthors.set(op.b(), authors.get(op.a()));
            }
            cur = next;
            authors = nextAuthors;
        }
        List<String> draft = tokens(first.content());
        List<Segment> raw = new ArrayList<>();
        for (Op op : script(draft, cur)) {
            switch (op.kind()) {
                case '=' -> raw.add(new Segment("EQUAL", cur.get(op.b()), authors.get(op.b())));
                case '-' -> raw.add(new Segment("DELETE", draft.get(op.a()), null));
                default -> raw.add(new Segment("INSERT", cur.get(op.b()), authors.get(op.b())));
            }
        }
        // A kept token whose author is not the draft's was re-typed identically by a person: still EQUAL text.
        List<Segment> out = new ArrayList<>();
        for (Segment s : raw) {
            if (!out.isEmpty()) {
                Segment last = out.get(out.size() - 1);
                if (last.op().equals(s.op()) && java.util.Objects.equals(last.author(), s.author())) {
                    out.set(out.size() - 1, new Segment(s.op(), last.text() + s.text(), s.author()));
                    continue;
                }
            }
            out.add(s);
        }
        return out;
    }

    /** Words (not whitespace or punctuation) in the current text, per op and author kind: for the summary line. */
    public static int words(String text) {
        int n = 0;
        for (String t : tokens(text)) if (!t.isBlank() && Character.isLetterOrDigit(t.codePointAt(0))) n++;
        return n;
    }
}
