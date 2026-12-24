package com.helix.decision.retrieval;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.helix.decision.service.PolicyRetrieval;

import java.io.IOException;
import java.io.InputStream;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.util.ArrayList;
import java.util.Collections;
import java.util.HexFormat;
import java.util.List;
import java.util.Map;
import java.util.TreeMap;
import java.util.TreeSet;
import java.util.function.Function;

/**
 * Week U5 (lane d): the bundled, DETERMINISTIC embedder {@code helix-concept-hash/1} (normative text:
 * {@code docs/HYBRID-RETRIEVAL.md} §2). A hashed bag of each token and the concept groups a pinned lexicon lists for it;
 * no model and no trained weights, so it finds only the synonyms its lexicon lists.
 *
 * <ul>
 *   <li>Tokens come from the FEATURE's tokenizer. Per token {@code t}: feature {@code t:<t>} (weight 1.0) and, for each
 *       concept id {@code c} the lexicon lists for {@code t}, feature {@code c:<c>} (weight {@code conceptWeight}).</li>
 *   <li>Each feature is counted, then weighted {@code w × (1 + ln count)} with {@link StrictMath#log}.</li>
 *   <li>64-bit FNV-1a of the feature's UTF-8 bytes; index {@code Long.remainderUnsigned(h, d)}; sign − when bit 63 is
 *       set. Features are accumulated into a {@code double[]} in sorted (String) order, L2-normalised, and each
 *       component stored as a float32.</li>
 *   <li>Similarity: the dot product of the float32 components widened to double, in index order.</li>
 * </ul>
 *
 * The lexicon is the classpath resource {@link #RESOURCE}; its sha256 is pinned in {@link #LEXICON_SHA256} and checked
 * when the embedder is built (a mismatch refuses to boot). Every surface term must tokenise to exactly one token under
 * both tokenizers the features use. The loaded lexicon is held in sorted, unmodifiable structures.
 */
public final class ConceptHashEmbedder implements RetrievalEmbedder {

    public static final String ALGORITHM = "helix-concept-hash/1";
    public static final String RESOURCE = "retrieval/concept-lexicon-v1.json";
    /** The sha256 of {@link #RESOURCE}'s bytes. Change the lexicon and this together, with a new label. */
    public static final String LEXICON_SHA256 = "582eb61fdcb06fa97fd48681440248889a4930398e57dd5279add75bb7511032";

    private static final long FNV_OFFSET = 0xcbf29ce484222325L;
    private static final long FNV_PRIME = 0x100000001b3L;

    private final String label;
    private final int dimensions;
    private final double conceptWeight;
    private final Map<String, List<String>> conceptsByToken;

    private ConceptHashEmbedder(String label, int dimensions, double conceptWeight, Map<String, List<String>> byToken) {
        this.label = label;
        this.dimensions = dimensions;
        this.conceptWeight = conceptWeight;
        this.conceptsByToken = byToken;
    }

    /** The bundled lexicon, checked against {@link #LEXICON_SHA256}. */
    public static ConceptHashEmbedder bundled() {
        byte[] bytes;
        try (InputStream in = ConceptHashEmbedder.class.getClassLoader().getResourceAsStream(RESOURCE)) {
            if (in == null) {
                throw new IllegalStateException("RETRIEVAL_EMBEDDER_RESOURCE_MISSING: the bundled embedder's lexicon "
                        + RESOURCE + " is not on the classpath, so the service refuses to boot with"
                        + " helix.retrieval.embedding.provider=bundled");
            }
            bytes = in.readAllBytes();
        } catch (IOException e) {
            throw new IllegalStateException("RETRIEVAL_EMBEDDER_RESOURCE_MISSING: " + RESOURCE + " could not be read ("
                    + e.getMessage() + ")", e);
        }
        return of(bytes, LEXICON_SHA256);
    }

    /** Builds from the lexicon's bytes, refusing any whose sha256 is not {@code pinned}. */
    static ConceptHashEmbedder of(byte[] bytes, String pinned) {
        String sha = sha256(bytes);
        if (!sha.equals(pinned)) {
            throw new IllegalStateException("RETRIEVAL_EMBEDDER_RESOURCE_MISMATCH: the bundled lexicon " + RESOURCE
                    + " has sha256 " + sha + ", but the embedder is pinned to " + pinned + "; the service refuses to boot"
                    + " with helix.retrieval.embedding.provider=bundled");
        }
        JsonNode doc;
        try {
            doc = new ObjectMapper().readTree(new String(bytes, StandardCharsets.UTF_8));
        } catch (IOException e) {
            throw invalid("it is not JSON (" + e.getMessage() + ")");
        }
        if (!ALGORITHM.equals(doc.path("algorithm").asText(null))) throw invalid("algorithm is not " + ALGORITHM);
        String label = doc.path("label").asText(null);
        if (label == null || !com.helix.common.retrieval.HybridRetrievalPolicy.LABEL.matcher(label).matches()) {
            throw invalid("label is missing or malformed");
        }
        JsonNode dimsNode = doc.path("dimensions");
        if (!dimsNode.isInt() || dimsNode.asInt() < com.helix.common.retrieval.HybridRetrievalPolicy.MIN_DIMENSIONS
                || dimsNode.asInt() > com.helix.common.retrieval.HybridRetrievalPolicy.MAX_DIMENSIONS) {
            throw invalid("dimensions is not an integer in 8-4096");
        }
        JsonNode cw = doc.path("conceptWeight");
        if (!cw.isNumber() || !(cw.asDouble() > 0)) throw invalid("conceptWeight is not a positive number");
        TreeMap<String, TreeSet<String>> byToken = new TreeMap<>();
        TreeSet<String> ids = new TreeSet<>();
        for (JsonNode c : doc.path("concepts")) {
            String id = c.path("id").asText(null);
            if (id == null || id.isBlank() || !ids.add(id)) throw invalid("a concept id is missing or repeated (" + id + ")");
            for (JsonNode t : c.path("terms")) {
                String term = t.asText("");
                List<String> latin = PolicyRetrieval.terms(term);
                List<String> unicode = PolicyRetrieval.unicodeTerms(term);
                if (latin.size() != 1 || !latin.equals(unicode)) {
                    throw invalid("the term '" + term + "' of concept " + id + " does not tokenise to exactly one token"
                            + " (single terms only)");
                }
                byToken.computeIfAbsent(latin.get(0), k -> new TreeSet<>()).add(id);
            }
        }
        if (ids.isEmpty()) throw invalid("it lists no concept");
        TreeMap<String, List<String>> frozen = new TreeMap<>();
        byToken.forEach((k, v) -> frozen.put(k, List.copyOf(v)));
        return new ConceptHashEmbedder(label, dimsNode.asInt(), cw.asDouble(), Collections.unmodifiableSortedMap(frozen));
    }

    private static IllegalStateException invalid(String why) {
        return new IllegalStateException("RETRIEVAL_EMBEDDER_RESOURCE_INVALID: the bundled lexicon " + RESOURCE + " is"
                + " not usable: " + why + "; the service refuses to boot with helix.retrieval.embedding.provider=bundled");
    }

    static String sha256(byte[] bytes) {
        try {
            return HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(bytes));
        } catch (NoSuchAlgorithmException e) {
            throw new IllegalStateException(e);
        }
    }

    @Override
    public String kind() {
        return "DETERMINISTIC";
    }

    @Override
    public String label() {
        return label;
    }

    @Override
    public int dimensions() {
        return dimensions;
    }

    @Override
    public String governedKind() {
        return "BUNDLED";
    }

    @Override
    public boolean cacheable() {
        return false;
    }

    @Override
    public List<float[]> embed(List<String> texts, Function<String, List<String>> tokenizer) {
        List<float[]> out = new ArrayList<>(texts.size());
        for (String t : texts) out.add(embedOne(t, tokenizer));
        return out;
    }

    private float[] embedOne(String text, Function<String, List<String>> tokenizer) {
        TreeMap<String, Integer> counts = new TreeMap<>();
        TreeMap<String, Double> weight = new TreeMap<>();
        for (String tok : tokenizer.apply(text == null ? "" : text)) {
            String tf = "t:" + tok;
            counts.merge(tf, 1, Integer::sum);
            weight.put(tf, 1.0);
            for (String c : conceptsByToken.getOrDefault(tok, List.of())) {
                String cf = "c:" + c;
                counts.merge(cf, 1, Integer::sum);
                weight.put(cf, conceptWeight);
            }
        }
        double[] v = new double[dimensions];
        for (Map.Entry<String, Integer> e : counts.entrySet()) {
            double w = weight.get(e.getKey()) * (1.0 + StrictMath.log(e.getValue()));
            long h = fnv1a(e.getKey());
            int idx = (int) Long.remainderUnsigned(h, dimensions);
            v[idx] += h < 0 ? -w : w;
        }
        double norm2 = 0;
        for (double x : v) norm2 += x * x;
        float[] f = new float[dimensions];
        if (norm2 == 0.0) return f;
        double norm = Math.sqrt(norm2);
        for (int i = 0; i < dimensions; i++) f[i] = (float) (v[i] / norm);
        return f;
    }

    static long fnv1a(String s) {
        long h = FNV_OFFSET;
        for (byte b : s.getBytes(StandardCharsets.UTF_8)) {
            h ^= (b & 0xff);
            h *= FNV_PRIME;
        }
        return h;
    }

    /** The dot product, accumulated in a double over the float32 components, in index order. */
    public static double similarity(float[] a, float[] b) {
        double s = 0;
        int n = Math.min(a.length, b.length);
        for (int i = 0; i < n; i++) s += (double) a[i] * (double) b[i];
        return s;
    }
}
