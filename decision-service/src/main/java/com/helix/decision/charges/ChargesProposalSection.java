package com.helix.decision.charges;

import com.helix.common.web.ApiException;
import com.helix.common.web.UpstreamErrors;
import org.springframework.stereotype.Component;

import java.util.ArrayList;
import java.util.List;
import java.util.Map;

/**
 * U2 lane e: the neutral view the credit proposal's {@code charges} section renders. It quotes the charges read
 * ({@link ChargesService#read}) verbatim and is fail-soft: an outage, or any refusal of the read, is NOT_STATED with
 * the reason, and the proposal is never refused for it. It derives nothing: every amount is the engine's, beside its
 * own currency; a null amount reads "Not stated"; totals are the read's own, never summed here.
 */
@Component
public class ChargesProposalSection {

    public static final String NOT_STATED = "Not stated";

    private final ChargesService charges;

    public ChargesProposalSection(ChargesService charges) {
        this.charges = charges;
    }

    /** The rendered rows; {@code reason} is non-null when the charges could not be read. */
    public record View(String reason, List<String[]> rows, List<String> totals, String dealTotal, String source) {
        public boolean stated() {
            return reason == null;
        }
    }

    public static final String[] COLUMNS = {"Facility", "Charge", "Basis", "Gross", "Waived", "Net", "Tax", "Total",
            "Status"};

    @SuppressWarnings("unchecked")
    public View view(String reference) {
        String source = ChargesService.SOURCE.replace("{ref}", reference);
        Map<String, Object> read;
        try {
            read = charges.read(reference);
        } catch (ApiException e) {
            return new View("NOT_STATED: " + e.getMessage(), List.of(), List.of(), null, source);
        } catch (RuntimeException e) {
            return new View("NOT_STATED: " + UpstreamErrors.reason("decision-service charges", e), List.of(),
                    List.of(), null, source);
        }
        List<String[]> rows = new ArrayList<>();
        for (Map<String, Object> l : (List<Map<String, Object>>) read.getOrDefault("lines", List.of())) {
            String ccy = l.get("currency") == null ? null : String.valueOf(l.get("currency"));
            Map<String, Object> w = l.get("waiver") instanceof Map<?, ?> m ? (Map<String, Object>) m : null;
            String waived = w == null ? "None"
                    : "APPLIED".equals(w.get("state")) ? money(ccy, w.get("amount"))
                    : "Not applied (" + w.get("state") + ")";
            String status = "STATED".equals(l.get("status")) ? "Stated"
                    : "Not stated — " + firstToken(l.get("reason"));
            rows.add(new String[]{String.valueOf(l.get("facilityRef")),
                    l.get("label") + " (" + l.get("chargeCode") + ")", String.valueOf(l.get("basis")),
                    money(ccy, l.get("gross")), waived, money(ccy, l.get("net")),
                    money(ccy, l.get("tax")) + (ChargesClauseTable.exempt(l) ? " (exempt)" : ""),
                    money(ccy, l.get("total")), status});
        }
        List<String> totals = new ArrayList<>();
        for (Map<String, Object> t : (List<Map<String, Object>>) read.getOrDefault("totals", List.of())) {
            totals.add(t.get("currency") + ": " + money(String.valueOf(t.get("currency")), t.get("total")));
        }
        String dealTotal = null;
        if (read.get("total") instanceof Map<?, ?> d) {
            Object amount = d.get("amount");
            String basis = String.valueOf(d.get("basis"));
            dealTotal = amount == null ? NOT_STATED + " (" + basis + ")"
                    : money(String.valueOf(d.get("currency")), amount) + " (" + basis + ")";
        }
        return new View(null, rows, totals, dealTotal, source);
    }

    /** An amount beside its own currency code, as the engine stated it; null reads "Not stated". */
    public static String money(String currency, Object amount) {
        if (amount == null) return NOT_STATED;
        String a = amount instanceof java.math.BigDecimal b ? b.toPlainString() : String.valueOf(amount);
        return (currency == null ? "" : currency + " ") + a;
    }

    private static String firstToken(Object reason) {
        if (reason == null) return "no reason given";
        String s = String.valueOf(reason);
        int i = s.indexOf(':');
        return i > 0 ? s.substring(0, i) : s;
    }
}
