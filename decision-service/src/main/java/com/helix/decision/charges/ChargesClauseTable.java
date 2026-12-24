package com.helix.decision.charges;

import java.util.List;
import java.util.Map;
import java.util.function.Function;

/**
 * U2 lane e: the {@code {{chargesTable}}} placeholder of the optional {@code charges_schedule} clause. It quotes each
 * woven charge line's own stated amounts beside its currency, and the read's per-currency totals as stated; it never
 * sums, converts or rounds anything itself. An EXEMPT line's tax reads "(exempt)" beside its 0. Every value goes through
 * the document's own escaper {@code h} (the clause is trusted HTML in a print page that runs in the app's origin).
 * English headers: the clause is English only.
 */
public final class ChargesClauseTable {

    private ChargesClauseTable() {
    }

    @SuppressWarnings("unchecked")
    public static String render(Map<String, Object> vars, Function<Object, String> h) {
        Object raw = vars.get("charges");
        if (!(raw instanceof List<?> lines) || lines.isEmpty()) return "";
        StringBuilder sb = new StringBuilder("<table class=\"charges\"><thead><tr>")
                .append("<th>Facility</th><th>Charge</th><th>Gross</th><th>Waived</th><th>Net</th><th>Tax</th>")
                .append("<th>Total</th></tr></thead><tbody>");
        for (Object o : lines) {
            if (!(o instanceof Map<?, ?> m)) continue;
            Map<String, Object> l = (Map<String, Object>) m;
            Object ccy = l.get("currency");
            Map<String, Object> w = l.get("waiver") instanceof Map<?, ?> wm ? (Map<String, Object>) wm : null;
            Object waived = w != null && "APPLIED".equals(w.get("state")) ? w.get("amount") : null;
            sb.append("<tr><td>").append(h.apply(l.get("facilityRef")))
                    .append("</td><td>").append(h.apply(l.get("label")))
                    .append("</td><td>").append(money(h, ccy, l.get("gross")))
                    .append("</td><td>").append(waived == null ? "—" : money(h, ccy, waived))
                    .append("</td><td>").append(money(h, ccy, l.get("net")))
                    .append("</td><td>").append(money(h, ccy, l.get("tax")))
                    .append(exempt(l) ? " (exempt)" : "")
                    .append("</td><td>").append(money(h, ccy, l.get("total")))
                    .append("</td></tr>");
        }
        sb.append("</tbody>");
        if (vars.get("chargesTotals") instanceof List<?> totals && !totals.isEmpty()) {
            sb.append("<tfoot>");
            for (Object o : totals) {
                if (!(o instanceof Map<?, ?> m)) continue;
                Map<String, Object> t = (Map<String, Object>) m;
                sb.append("<tr><th colspan=\"6\">Total in ").append(h.apply(t.get("currency")))
                        .append("</th><td>").append(money(h, t.get("currency"), t.get("total"))).append("</td></tr>");
            }
            sb.append("</tfoot>");
        }
        sb.append("</table>");
        return sb.toString();
    }

    /** The line's tax is 0 because its schedule's taxCode is EXEMPT (not a 0 rate, not an absent one). */
    static boolean exempt(Map<String, Object> l) {
        return "EXEMPT".equals(l.get("taxBasis")) && l.get("tax") != null;
    }

    private static String money(Function<Object, String> h, Object currency, Object amount) {
        if (amount == null) return "Not stated";
        String a = amount instanceof java.math.BigDecimal b ? b.toPlainString() : String.valueOf(amount);
        return h.apply(currency) + " " + h.apply(a);
    }
}
