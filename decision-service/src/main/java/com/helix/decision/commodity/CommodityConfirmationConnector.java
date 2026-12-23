package com.helix.decision.commodity;

import com.helix.common.ingest.Ingestion;
import com.helix.common.ingest.SourceSystem;
import com.helix.decision.entity.CommodityTradeStep;
import org.springframework.stereotype.Component;

import java.math.BigDecimal;
import java.math.RoundingMode;
import java.time.Instant;
import java.time.temporal.ChronoUnit;
import java.util.ArrayList;
import java.util.List;
import java.util.Locale;
import java.util.Map;

/**
 * Theme T2: maps one confirmation of a commodity broker's order ({@code helix.commodity-broker/1}) onto the canonical
 * {@link Confirmation}. Field mapping and validation only: idempotency (the {@code IngestionGuard} on
 * {@code COMMODITY/<broker>/<brokerOrderRef>/<type>}) and persistence are {@link CommodityMurabahaService}'s, per the
 * platform connector contract. A confirmation missing a required field is not landed — never filled with a default.
 */
@Component
public class CommodityConfirmationConnector implements Ingestion.Connector<Map<String, Object>,
        CommodityConfirmationConnector.Confirmation> {

    /** A broker's confirmation as Helix records it. {@code at} is the broker's stated time, never the time of record. */
    public record Confirmation(String type, Instant at, String commodity, BigDecimal quantity, String unit,
                               BigDecimal price, String currency, String certificateRef, String owner,
                               Ingestion.Provenance provenance) {

        /** A fingerprint of the stated content: an identical re-delivery is a replay, a different one differs. */
        public String fingerprint() {
            return CommodityMurabahaService.sha256(String.join("|", type, String.valueOf(stored(at)), commodity,
                    CommodityMurabahaService.plain(stored(quantity)), unit, CommodityMurabahaService.plain(stored(price)),
                    currency,
                    String.valueOf(certificateRef), String.valueOf(owner)));
        }
    }

    /** The same fingerprint over a landed step. */
    static String fingerprintOf(CommodityTradeStep s) {
        return CommodityMurabahaService.sha256(String.join("|", s.getStep(), String.valueOf(stored(s.getBrokerStatedAt())),
                s.getCommodity(), CommodityMurabahaService.plain(stored(s.getQuantity())), s.getUnit(),
                CommodityMurabahaService.plain(stored(s.getPrice())), s.getCurrency(), String.valueOf(s.getCertificateRef()),
                String.valueOf(s.getOwner())));
    }

    /**
     * The precision a landed step keeps (time to the millisecond, quantity and price to six decimals — the step's
     * columns on both migration lines). The mapping and both fingerprints use it, so an identical re-delivery of a
     * finer-grained confirmation is a replay, never a difference made by storage.
     */
    static Instant stored(Instant at) {
        return at == null ? null : at.truncatedTo(ChronoUnit.MILLIS);
    }

    static BigDecimal stored(BigDecimal v) {
        return v == null || v.scale() <= 6 ? v : v.setScale(6, RoundingMode.HALF_UP);
    }

    @Override
    public SourceSystem source() {
        return SourceSystem.COMMODITY_BROKER;
    }

    @Override
    public List<String> validate(Map<String, Object> raw) {
        List<String> missing = new ArrayList<>();
        if (CommodityMurabahaService.instant(raw.get("at")) == null) missing.add("no readable time (at)");
        if (blank(raw.get("commodity"))) missing.add("no commodity");
        BigDecimal q = CommodityMurabahaService.number(raw.get("quantity"));
        if (q == null || q.signum() <= 0) missing.add("no positive quantity");
        if (blank(raw.get("unit"))) missing.add("no unit");
        BigDecimal p = CommodityMurabahaService.number(raw.get("price"));
        if (p == null || p.signum() <= 0) missing.add("no positive price");
        if (blank(raw.get("currency"))) missing.add("no currency");
        if ("OWNERSHIP_TRANSFERRED".equals(CommodityMurabahaService.str(raw.get("type"))) && blank(raw.get("owner"))) {
            missing.add("no owner");
        }
        return missing;
    }

    @Override
    public Confirmation map(Map<String, Object> raw, Ingestion.Provenance provenance) {
        return new Confirmation(CommodityMurabahaService.str(raw.get("type")),
                stored(CommodityMurabahaService.instant(raw.get("at"))),
                CommodityMurabahaService.str(raw.get("commodity")).toUpperCase(Locale.ROOT),
                stored(CommodityMurabahaService.number(raw.get("quantity"))),
                CommodityMurabahaService.str(raw.get("unit")),
                stored(CommodityMurabahaService.number(raw.get("price"))),
                CommodityMurabahaService.str(raw.get("currency")).toUpperCase(Locale.ROOT),
                blank(raw.get("certificateRef")) ? null : cut(CommodityMurabahaService.str(raw.get("certificateRef")), 120),
                blank(raw.get("owner")) ? null : cut(CommodityMurabahaService.str(raw.get("owner")), 200),
                provenance);
    }

    private static boolean blank(Object o) {
        return o == null || String.valueOf(o).isBlank();
    }

    private static String cut(String s, int n) {
        return s.length() <= n ? s : s.substring(0, n);
    }
}
