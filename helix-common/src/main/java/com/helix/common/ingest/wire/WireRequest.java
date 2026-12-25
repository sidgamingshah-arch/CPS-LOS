package com.helix.common.ingest.wire;

import java.time.Instant;
import java.util.Map;

/**
 * What a {@link WireMapping} builds its request from: the hub's request id, the domain and provider, the provider's
 * licence reference, the request time, and the subject ALREADY filtered to the mapping's {@link WireMapping#sends()}
 * (non-null values only). A mapping sends the licence reference only if it declares it; none of the shipped ones does.
 */
public record WireRequest(String requestId, String domain, String providerCode, String licenceReference,
                          Instant requestedAt, Map<String, Object> subject) {
}
