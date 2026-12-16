package com.helix.decision.service;

import java.util.ArrayList;
import java.util.List;
import java.util.function.IntFunction;

/**
 * The citation rule a model-drafted answer must pass before it is shown — one rule for every cited-answer feature
 * (F1 policy library, F2 decision memory and its analytics narrative, F3 company intelligence), on
 * {@link PolicyRetrieval}'s sentence / marker / figure machinery:
 * <ul>
 *   <li>every sentence ends with at least one {@code [P<n>]} marker;</li>
 *   <li>every marker names a passage that was actually retrieved and sent ({@code 1..passageCount});</li>
 *   <li>every figure the sentence states appears in a passage it cites.</li>
 * </ul>
 * Otherwise the draft is refused with the reason, and the caller abstains (MISSING_INFORMATION) without showing it.
 * Deterministic: same draft, same passages, same verdict.
 */
public final class CitedAnswerCheck {

    private CitedAnswerCheck() {
    }

    /** One accepted sentence: its text without markers, the passages it cites, and the sentence as drafted. */
    public record Sentence(String text, List<Integer> markers, String drafted) {
    }

    /** The verdict: the sentences when every one passed, else the first failure. */
    public record Outcome(List<Sentence> sentences, String failure) {
        public boolean ok() {
            return failure == null;
        }
    }

    public static Outcome check(String draft, int passageCount, IntFunction<String> passageText) {
        List<String> sentences = PolicyRetrieval.sentences(draft);
        List<Sentence> accepted = new ArrayList<>();
        String failure = sentences.isEmpty() ? "the model returned no sentence" : null;
        for (String s : sentences) {
            if (failure != null) break;
            List<Integer> marks = PolicyRetrieval.markers(s);
            String plainText = PolicyRetrieval.withoutMarkers(s);
            if (plainText.isBlank()) continue;
            if (marks.isEmpty()) {
                failure = "a sentence carries no citation (\"" + cut(plainText, 120) + "\")";
                break;
            }
            StringBuilder citedText = new StringBuilder();
            for (int m : marks) {
                if (m < 1 || m > passageCount) {
                    failure = "a sentence cites [P" + m + "], which is not a retrieved passage (\"" + cut(plainText, 120) + "\")";
                    break;
                }
                citedText.append(passageText.apply(m)).append('\n');
            }
            if (failure != null) break;
            for (String fig : PolicyRetrieval.figures(s)) {
                if (!PolicyRetrieval.statesFigure(citedText.toString(), fig)) {
                    failure = "the figure " + fig + " is not in the passage the sentence cites (\"" + cut(plainText, 120) + "\")";
                    break;
                }
            }
            if (failure != null) break;
            accepted.add(new Sentence(plainText, marks, s));
        }
        if (failure == null && accepted.isEmpty()) failure = "the model returned no citable sentence";
        return new Outcome(failure == null ? accepted : List.of(), failure);
    }

    private static String cut(String s, int n) {
        return s == null ? null : s.length() > n ? s.substring(0, n) : s;
    }
}
