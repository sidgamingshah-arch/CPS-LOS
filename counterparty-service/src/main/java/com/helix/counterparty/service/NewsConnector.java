package com.helix.counterparty.service;

import com.helix.common.ingest.Canonical;
import com.helix.common.ingest.Ingestion.Connector;
import com.helix.common.ingest.Ingestion.Provenance;
import com.helix.common.ingest.SourceSystem;
import com.helix.common.web.ApiException;
import com.helix.counterparty.dto.AutoPopulateDtos.RawNewsPayload;
import org.springframework.stereotype.Component;

import java.util.ArrayList;
import java.util.Arrays;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.regex.Pattern;

/**
 * Maps a raw news / adverse-media aggregator payload onto the canonical
 * {@link Canonical.NewsFeed} (PRD §8), wiring up {@link SourceSystem#NEWS_MEDIA}.
 *
 * <p><b>Governance.</b> A news item is an ADVISORY SIGNAL. The category and sentiment are the
 * aggregator's own labels, normalised onto a closed vocabulary here so the UI is stable; when the
 * vendor supplies neither, the fallback is the deterministic keyword classifier below — a fixed
 * word list, not a model. Nothing in this path becomes, clears or reopens a screening hit, and
 * nothing here is a credit figure: {@code relevance} orders the review queue and nothing else.</p>
 */
@Component
public class NewsConnector implements Connector<RawNewsPayload, Canonical.NewsFeed> {

    /** Closed category vocabulary the UI and the review queue rely on. */
    static final Set<String> CATEGORIES =
            Set.of("ADVERSE_MEDIA", "LITIGATION", "REGULATORY", "CREDIT_EVENT", "GENERAL");

    /** Closed sentiment vocabulary. */
    static final Set<String> SENTIMENTS = Set.of("NEGATIVE", "NEUTRAL", "POSITIVE");

    /**
     * Deterministic keyword → category rules, applied in order. No model in this path.
     *
     * <p>Each keyword is a WORD-START stem matched with a {@code \b} boundary (see
     * {@link #classify}), so "raid" cannot fire inside "afraid" and "court" cannot fire inside
     * "courtesy". The subject's own name is stripped from the haystack first, so an obligor called
     * "Fine Foods Ltd" or "Raid Logistics" does not category-flag every story about itself.</p>
     */
    private static final List<String[]> KEYWORD_RULES = List.of(
            new String[]{"CREDIT_EVENT", "default", "insolvency", "bankrupt", "npa", "restructur", "downgrade"},
            new String[]{"LITIGATION", "lawsuit", "litigation", "court hearing", "tribunal", "arbitration",
                         "winding-up petition"},
            new String[]{"REGULATORY", "regulator", "penalty", "penalis", "penaliz", "sanctions", "investigation",
                         "probe", "search and seizure"},
            new String[]{"ADVERSE_MEDIA", "fraud", "scandal", "misappropriat", "money launder", "corruption"});

    /** Compiled once — word-start matching for every rule keyword, in rule order. */
    private static final List<Map.Entry<String, List<Pattern>>> COMPILED_RULES = KEYWORD_RULES.stream()
            .map(rule -> Map.entry(rule[0],
                    Arrays.stream(rule, 1, rule.length)
                            .map(kw -> Pattern.compile("\\b" + Pattern.quote(kw)))
                            .toList()))
            .toList();

    @Override
    public SourceSystem source() {
        return SourceSystem.NEWS_MEDIA;
    }

    @Override
    public List<String> validate(RawNewsPayload raw) {
        if (raw == null) {
            return List.of("payload is empty");
        }
        List<String> warnings = new ArrayList<>();
        if (SourceValues.blank(raw.entityName())) {
            warnings.add("payload missing entityName");
        }
        List<RawNewsPayload.RawStory> stories = raw.stories() == null ? List.of() : raw.stories();
        if (stories.isEmpty()) {
            warnings.add("payload carries no stories");
        }
        for (int i = 0; i < stories.size(); i++) {
            RawNewsPayload.RawStory s = stories.get(i);
            if (s == null || SourceValues.blank(s.headline())) {
                warnings.add("story[%d] has no headline — dropped".formatted(i));
                continue;
            }
            if (SourceValues.blank(s.link())) {
                warnings.add("story[%d] has no link (unverifiable source)".formatted(i));
            }
            if (SourceValues.blank(s.publishedOn())) {
                warnings.add("story[%d] has no publishedOn date".formatted(i));
            } else if (SourceValues.date(s.publishedOn()) == null) {
                warnings.add("story[%d] publishedOn '%s' is not an ISO date — dropped"
                        .formatted(i, s.publishedOn()));
            }
            if (s.score() != null && (s.score() < 0 || s.score() > 1)) {
                warnings.add("story[%d] score %.2f outside [0,1] — clamped".formatted(i, s.score()));
            }
        }
        return warnings;
    }

    @Override
    public Canonical.NewsFeed map(RawNewsPayload raw, Provenance provenance) {
        if (raw == null) {
            throw ApiException.badRequest("payload is required for a news / adverse-media ingest");
        }
        List<Canonical.NewsFeed.Item> items = new ArrayList<>();
        List<RawNewsPayload.RawStory> stories = raw.stories() == null ? List.of() : raw.stories();
        for (RawNewsPayload.RawStory s : stories) {
            if (s == null || SourceValues.blank(s.headline())) continue;
            String category = normalise(s.topic(), CATEGORIES,
                    classify(raw.entityName(), s.headline(), s.body()));
            items.add(new Canonical.NewsFeed.Item(
                    SourceValues.clip(SourceValues.text(s.headline()), 1000),
                    SourceValues.clip(SourceValues.text(s.body()), 3000),
                    SourceValues.clip(SourceValues.text(s.link()), 500),
                    SourceValues.clip(SourceValues.text(s.publisher()), 200),
                    SourceValues.date(s.publishedOn()),
                    category,
                    normalise(s.tone(), SENTIMENTS, "GENERAL".equals(category) ? "NEUTRAL" : "NEGATIVE"),
                    clamp01(s.score())));
        }
        return new Canonical.NewsFeed(SourceValues.text(raw.entityName()), items, provenance);
    }

    /** Vendor label onto the closed vocabulary; anything unrecognised falls back to {@code fallback}. */
    private static String normalise(String vendorLabel, Set<String> vocabulary, String fallback) {
        String v = SourceValues.upper(vendorLabel);
        if (v == null) return fallback;
        v = v.replace(' ', '_').replace('-', '_');
        return vocabulary.contains(v) ? v : fallback;
    }

    /**
     * Fixed keyword rules — a deterministic classifier, deliberately not a model. The subject's own
     * name is removed from the haystack before matching (an obligor named "Fine Foods" must not
     * match the penalty-family keywords on every story about itself), and each keyword is anchored
     * at a word start so it cannot fire inside an unrelated longer word.
     */
    private static String classify(String subjectName, String headline, String body) {
        String hay = ((headline == null ? "" : headline) + " " + (body == null ? "" : body))
                .toLowerCase(Locale.ROOT);
        String subject = SourceValues.blank(subjectName) ? null : subjectName.trim().toLowerCase(Locale.ROOT);
        if (subject != null) {
            hay = hay.replace(subject, " ");
        }
        for (Map.Entry<String, List<Pattern>> rule : COMPILED_RULES) {
            for (Pattern kw : rule.getValue()) {
                if (kw.matcher(hay).find()) {
                    return rule.getKey();
                }
            }
        }
        return "GENERAL";
    }

    /** Missing score defaults to 0.5 (mid); an out-of-range score is clamped, with a warning above. */
    private static double clamp01(Double score) {
        if (score == null) return 0.5;
        return Math.max(0.0, Math.min(1.0, score));
    }
}
