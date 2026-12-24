package com.helix.decision.retrieval;

import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;

import java.util.Optional;

/**
 * Week U5 (lane d): the boot's ONE embedding key, {@code helix.retrieval.embedding.provider}
 * ({@code HELIX_RETRIEVAL_EMBEDDING_PROVIDER}). {@code none} (as shipped) builds and loads nothing, and hybrid retrieval
 * is never attempted; {@code bundled} builds the pinned {@link ConceptHashEmbedder}; {@code http} is not built this
 * week and refuses to boot ({@code RETRIEVAL_EMBEDDING_PROVIDER_NOT_BUILT}); anything else refuses to boot
 * ({@code RETRIEVAL_EMBEDDING_PROVIDER_UNKNOWN}).
 */
@Component
public class RetrievalEmbedders {

    public static final String PROPERTY = "helix.retrieval.embedding.provider";

    private final String provider;
    private final RetrievalEmbedder embedder;

    public RetrievalEmbedders(@Value("${helix.retrieval.embedding.provider:none}") String raw) {
        this.provider = resolve(raw);
        this.embedder = "bundled".equals(provider) ? ConceptHashEmbedder.bundled() : null;
    }

    /** The provider value, or the refusal the boot fails with. */
    static String resolve(String raw) {
        String v = raw == null ? "" : raw.strip();
        if ("none".equals(v) || "bundled".equals(v)) return v;
        if ("http".equals(v)) {
            throw new IllegalStateException("RETRIEVAL_EMBEDDING_PROVIDER_NOT_BUILT: " + PROPERTY + " is 'http', but the"
                    + " http embedder is not built in this release; use none or bundled");
        }
        throw new IllegalStateException("RETRIEVAL_EMBEDDING_PROVIDER_UNKNOWN: " + PROPERTY + " is '" + v + "', which is"
                + " not an embedding provider this service knows; use none, bundled or http");
    }

    public String provider() {
        return provider;
    }

    /** The boot embedder; empty under {@code none}. */
    public Optional<RetrievalEmbedder> embedder() {
        return Optional.ofNullable(embedder);
    }
}
