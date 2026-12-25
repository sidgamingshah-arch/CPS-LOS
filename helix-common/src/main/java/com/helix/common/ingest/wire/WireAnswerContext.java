package com.helix.common.ingest.wire;

/** What a {@link WireMapping} checks an answer against: the request it is for, the provider and the domain. */
public record WireAnswerContext(String requestId, String providerCode, String domain) {
}
