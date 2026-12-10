package com.helix.origination.dto;

import java.util.List;

/** Vendor-shaped (raw) payloads accepted by origination connectors. */
public final class IngestDtos {

    private IngestDtos() {
    }

    /**
     * Raw market-data observation (pre-canonical vendor field names), mapped onto
     * {@code Canonical.MarketDataPoint} by {@code MarketDataConnector}.
     *
     * @param symbol    vendor instrument identifier (ISIN / ticker / commodity code)
     * @param quoteDate observation as-of date, ISO {@code yyyy-MM-dd} (blank -> today)
     * @param price     quoted value; PER-UNIT when the bound holding carries a quantity,
     *                  otherwise read as the TOTAL market value of the holding
     * @param unit      quote unit / currency label carried through to provenance
     * @param source    vendor-side feed name (informational; provenance vendor wins)
     */
    public record RawMarketDataFeed(String symbol, String quoteDate, double price, String unit, String source) {
    }

    /**
     * Raw inbound e-mail from a monitored mailbox, mapped onto {@code Canonical.InboundMail} by
     * {@code InboundMailConnector}.
     *
     * <p>Every field here is UNAUTHENTICATED, UNSOLICITED input: the sender chose all of it. It is
     * stored and shown to a human, and nothing in it is ever interpreted as an instruction.
     *
     * @param messageId   the sender's Message-ID / the mailbox's own id (blank -> rejected, because
     *                    there would be no idempotency anchor for a redelivery)
     * @param from        sender address, verbatim (never authenticated)
     * @param to          the monitored mailbox the message was addressed to
     * @param subject     subject line, verbatim; also the primary place a deal reference is matched
     * @param body        body text, verbatim
     * @param receivedAt  ISO-8601 instant the mailbox received it (blank/unparseable -> now, warned)
     * @param attachments carried attachments; may be empty (a body-only mail is still a mail)
     */
    public record RawInboundMail(String messageId, String from, String to, String subject,
                                 String body, String receivedAt, List<RawMailAttachment> attachments) {
    }

    /**
     * One raw mail attachment. {@code contentBase64} is the file's bytes; they are held in
     * quarantine on the mail row and reach the governed DMS only when a named human promotes them.
     */
    public record RawMailAttachment(String filename, String contentType, String contentBase64) {
    }

    /**
     * Raw COLLATERAL_REGISTRY charge-search response for ONE asset, mapped onto
     * {@code Canonical.CollateralChargeSearch} by {@code CollateralRegistryConnector}.
     *
     * @param registry     the registry office that answered
     * @param jurisdiction regime the registry belongs to
     * @param assetClass   the registry's asset class (PROPERTY / VEHICLE / …)
     * @param assetId      registry-side asset identifier — the match key against
     *                     {@code Collateral.registryAssetId}
     * @param owner        registered owner as the registry has it
     * @param status       the registry's OWN answer: SEARCHED | NO_RECORD | ASSET_NOT_FOUND |
     *                     REGISTRY_UNAVAILABLE. Only the first two are completed searches; any
     *                     OTHER spelling is carried through verbatim, warned about, and counted as
     *                     an ATTEMPT rather than admitted as a clean search. Blank is derived —
     *                     SEARCHED when charges came back (the registry demonstrably looked),
     *                     NO_STATUS_REPORTED when nothing came back either
     * @param searchDate   as-of date of the search, ISO {@code yyyy-MM-dd}
     * @param charges      charges registered against the asset; EMPTY is a clean answer when the
     *                     registry SAID it searched, and a missing one when it said nothing
     */
    public record RawRegistrySearch(String registry, String jurisdiction, String assetClass,
                                    String assetId, String owner, String status, String searchDate,
                                    List<RawRegistryCharge> charges) {
    }

    /**
     * One charge as the registry reports it. {@code ranking} is the registry's own ordinal where it
     * publishes one (1 = first charge) and {@code null} where it does not — in which case the
     * registration dates decide priority and the finding says so.
     */
    public record RawRegistryCharge(String chargeId, String holder, String chargeType, double amount,
                                    String currency, String chargeDate, Integer ranking, String status) {
    }
}
