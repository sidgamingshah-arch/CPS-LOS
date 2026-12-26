package com.helix.common.ingest.wire;

import java.util.List;
import java.util.Map;

/**
 * One provider wire format (U3 lane e, docs/INTEGRATIONS.md §2d-W): the code that turns the hub's canonical request
 * into a provider's own wire request, and that provider's wire answer back into the canonical
 * {@code helix.external-data.response/1} map the existing domain connectors already read.
 *
 * <p>A wire format is CODE, kept in the closed catalogue {@link ExternalDataWires}; the governed
 * {@code EXTERNAL_DATA_PROVIDER} record only SELECTS one ({@code payload.wireMapping}) and never defines one. A mapping
 * reads answers of exactly one domain, sends only the subject keys it declares ({@link #sends()}), and turns an answer it
 * cannot read into {@link com.helix.common.ingest.ExternalData.InvalidResponse} naming a field path and its own code —
 * never a value and never the body.</p>
 */
public interface WireMapping {

    /** The catalogue code ({@code [A-Z][A-Z0-9_]{2,47}}), the value a provider record names. */
    String code();

    /** The domain code (one of the D3 domains) whose answers this mapping reads. */
    String domain();

    /** The adapter's own version: stamped on every call row as {@code <code>@<adapterVersion>}. */
    int adapterVersion();

    /** True for a shape invented for the reference mappings (no licensed schema); every mapping on base is. */
    boolean synthetic();

    /** The version string the wire's own header must state; any other is an unusable answer. */
    String wireVersion();

    /** The subject keys this mapping may send (a subset of the domain's identifiers), in send order. */
    List<String> sends();

    /** A non-empty subset of {@link #sends()}: at least one of them must have a value, or nothing is sent. */
    List<String> requiresOneOf();

    /** The exact request bytes: the subject is ALREADY filtered to {@link #sends()} (non-null values only). */
    byte[] request(WireRequest r);

    /**
     * The canonical {@code helix.external-data.response/1} map for one parsed wire answer. Throws only
     * {@link com.helix.common.ingest.ExternalData.InvalidResponse}.
     */
    Map<String, Object> toCanonical(Map<String, Object> wire, WireAnswerContext c);

    /**
     * U4 lane e: the landing connector this mapping's canonical answer is read by. For a built-in (D3) domain it is the
     * domain's own connector, of the same name. A mapping on a CONFIGURED domain (an {@code EXTERNAL_DATA_DOMAIN} record
     * landing through {@code SCREENING} or {@code FACTS}) MUST override it with that kind; the catalogue refuses to load
     * otherwise, and the domain's ACTIVE record must say the same ({@link ExternalDataWires#problem(String,
     * com.helix.common.ingest.ExternalDataDomains.Spec)}).
     */
    default String connector() {
        return domain();
    }

    /**
     * U4 lane e: the canonical {@code data} paths a {@code FACTS} mapping states (dotted, as a FACTS domain's facts name
     * them). Every REQUIRED governed fact of the domain must be among them; an optional one left out is absent, never 0.
     * Empty for every other kind.
     */
    default List<String> emits() {
        return List.of();
    }
}
