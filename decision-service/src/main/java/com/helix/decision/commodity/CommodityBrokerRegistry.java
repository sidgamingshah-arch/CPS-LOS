package com.helix.decision.commodity;

import com.helix.decision.client.UpstreamClient;
import org.springframework.stereotype.Component;

import java.util.ArrayList;
import java.util.Collection;
import java.util.List;
import java.util.Locale;
import java.util.Map;

/**
 * Theme T2: the governed {@code COMMODITY_BROKER} records (config-service, maker-checker; validated by config's
 * {@code IslamicFacilityMasterValidator} at submit and approval). Read STRICTLY: an unreadable registry is 502, never
 * "no broker". Nothing is seeded, so as shipped no broker can be called.
 */
@Component
public class CommodityBrokerRegistry {

    public static final String MASTER_TYPE = "COMMODITY_BROKER";
    public static final String CONTRACT = "helix.commodity-broker/1";

    private final UpstreamClient upstream;

    public CommodityBrokerRegistry(UpstreamClient upstream) {
        this.upstream = upstream;
    }

    /** One broker record as the adapter reads it. {@code approved} is false for an inactive or unapproved record. */
    public record Broker(String code, String name, boolean approved, String baseUrl, String host, String buyerId,
                         List<String> jurisdictions, List<String> commodities, List<String> currencies,
                         String contract, boolean illustrative) {

        /** Why this broker may not take an order for (jurisdiction, commodity, currency), or null. */
        public String outOfScope(String jurisdiction, String commodity, String currency) {
            List<String> why = new ArrayList<>();
            if (jurisdiction == null || !jurisdictions.contains(jurisdiction.toUpperCase(Locale.ROOT))) {
                why.add("jurisdiction " + (jurisdiction == null ? "(none)" : jurisdiction) + " is not one of "
                        + com.helix.common.web.HumanText.list(jurisdictions));
            }
            if (commodity == null || !commodities.contains(commodity.toUpperCase(Locale.ROOT))) {
                why.add("commodity " + (commodity == null ? "(none)" : commodity) + " is not one of "
                        + com.helix.common.web.HumanText.list(commodities));
            }
            if (currency == null || !currencies.contains(currency.toUpperCase(Locale.ROOT))) {
                why.add("currency " + (currency == null ? "(none)" : currency) + " is not one of "
                        + com.helix.common.web.HumanText.list(currencies));
            }
            return why.isEmpty() ? null : String.join("; ", why);
        }
    }

    /** Every ACTIVE record, strictly (502 when config-service cannot be read). */
    public List<Broker> all() {
        List<Broker> out = new ArrayList<>();
        for (UpstreamClient.MasterRecordDto r : upstream.mastersStrict(MASTER_TYPE)) {
            if (r == null || r.recordKey() == null) continue;
            out.add(of(r.recordKey(), r.payload() == null ? Map.of() : r.payload()));
        }
        return out;
    }

    /** The record of one broker code, strictly; null when there is none. */
    public Broker find(String code) {
        if (code == null || code.isBlank()) return null;
        for (Broker b : all()) {
            if (b.code().equalsIgnoreCase(code.strip())) return b;
        }
        return null;
    }

    static Broker of(String code, Map<String, Object> p) {
        boolean approved = Boolean.TRUE.equals(p.get("approved")) && !Boolean.FALSE.equals(p.get("active"))
                && CONTRACT.equals(str(p.get("contract")));
        return new Broker(code, str(p.get("name")), approved, str(p.get("baseUrl")), str(p.get("host")),
                str(p.get("buyerId")), upper(p.get("jurisdictions")), upper(p.get("commodities")),
                upper(p.get("currencies")), str(p.get("contract")), Boolean.TRUE.equals(p.get("illustrative")));
    }

    private static String str(Object o) {
        return o == null ? null : String.valueOf(o).strip();
    }

    private static List<String> upper(Object o) {
        List<String> out = new ArrayList<>();
        if (o instanceof Collection<?> c) {
            for (Object x : c) if (x != null && !String.valueOf(x).isBlank()) out.add(String.valueOf(x).strip().toUpperCase(Locale.ROOT));
        }
        return out;
    }
}
