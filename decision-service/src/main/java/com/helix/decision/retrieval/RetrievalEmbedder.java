package com.helix.decision.retrieval;

import java.util.List;
import java.util.function.Function;

/**
 * Week U5 (lane d): a LOCAL embedder for hybrid retrieval. This week only the bundled, deterministic
 * {@link ConceptHashEmbedder} exists; an http embedder is not built (the boot refuses {@code http}).
 */
public interface RetrievalEmbedder {

    /** DETERMINISTIC (no model) or MODEL. */
    String kind();

    /** The governed label (never a provider's model identifier). */
    String label();

    int dimensions();

    /** The master's {@code embedder.kind} this embedder answers to (BUNDLED). */
    String governedKind();

    /** One unit vector (or the zero vector) per text, in order, tokenised with the feature's own tokenizer. */
    List<float[]> embed(List<String> texts, Function<String, List<String>> tokenizer);

    /** Whether its vectors may be stored (false: the bundled embedder is cheaper to recompute than to store). */
    boolean cacheable();
}
