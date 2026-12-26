package com.helix.common.facility;

import java.math.BigDecimal;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.TreeSet;
import java.util.regex.Pattern;

/**
 * U4 lane c: the ONE schema of an LGD_MAP pack's optional {@code guarantee_cover} block, run by config-service at
 * draft (400) and sign-off (409) and again by risk-service's rating before it reads any cover (409
 * {@code LGD_COVER_INVALID}). An absent block is no problem: the pack moves no LGD for a guarantee, and the rating makes
 * no read.
 * <pre>
 * "guarantee_cover": {
 *   "method": "COVERED_SHARE_SUBSTITUTION",
 *   "schemes": {"SCHEME_CODE": {"coveredLgd": 0.10}},   (non-empty; each coveredLgd in [0, 1], at most four decimals)
 *   "maxCoverShare": 1                                  (optional, in (0, 1], default 1)
 * }
 * </pre>
 * The method is a closed set of one: the covered share of EAD takes the scheme's covered LGD (never above the base),
 * the rest the base LGD. Another method is a new value here, never a code branch elsewhere.
 */
public final class GuaranteeCoverLgdSchema {

    public static final String BLOCK = "guarantee_cover";
    public static final String METHOD_SUBSTITUTION = "COVERED_SHARE_SUBSTITUTION";
    public static final Set<String> METHODS = Set.of(METHOD_SUBSTITUTION);

    private static final Set<String> KEYS = Set.of("method", "schemes", "maxCoverShare");
    private static final Set<String> SCHEME_KEYS = Set.of("coveredLgd");
    private static final Pattern SCHEME = Pattern.compile("[A-Z][A-Z0-9_]{2,39}");

    private GuaranteeCoverLgdSchema() {
    }

    /** The problems with the LGD_MAP payload's {@code guarantee_cover} block (empty when absent or well-formed). */
    public static List<String> problems(Map<String, Object> lgdPayload) {
        List<String> out = new ArrayList<>();
        if (lgdPayload == null || !lgdPayload.containsKey(BLOCK)) return out;
        Object raw = lgdPayload.get(BLOCK);
        if (!(raw instanceof Map<?, ?> block)) {
            out.add(BLOCK + " must be an object {method, schemes, maxCoverShare?}");
            return out;
        }
        for (String k : new TreeSet<>(block.keySet().stream().map(String::valueOf).toList())) {
            if (!KEYS.contains(k)) out.add(BLOCK + "." + k + " is not a field (allowed: " + sorted(KEYS) + ")");
        }
        Object m = block.get("method");
        if (m == null) {
            out.add(BLOCK + ".method is required (" + sorted(METHODS) + ")");
        } else if (!METHODS.contains(String.valueOf(m))) {
            out.add(BLOCK + ".method '" + m + "' is not one of " + sorted(METHODS));
        }
        Object s = block.get("schemes");
        if (!(s instanceof Map<?, ?> schemes) || schemes.isEmpty()) {
            out.add(BLOCK + ".schemes is required: a non-empty map of scheme code to {coveredLgd}");
        } else {
            for (Object codeRaw : new TreeSet<>(schemes.keySet().stream().map(String::valueOf).toList())) {
                String code = String.valueOf(codeRaw);
                String at = BLOCK + ".schemes." + code;
                if (!SCHEME.matcher(code).matches()) out.add(at + ": the key is not a GUARANTEE_SCHEME code");
                Object e = schemes.get(code);
                if (!(e instanceof Map<?, ?> entry)) {
                    out.add(at + " must be an object {coveredLgd}");
                    continue;
                }
                for (String k : new TreeSet<>(entry.keySet().stream().map(String::valueOf).toList())) {
                    if (!SCHEME_KEYS.contains(k)) out.add(at + "." + k + " is not a field (allowed: coveredLgd)");
                }
                BigDecimal l = decimal(entry.get("coveredLgd"));
                if (l == null) {
                    out.add(at + ".coveredLgd is required, as a number in [0, 1]");
                } else {
                    if (l.signum() < 0 || l.compareTo(BigDecimal.ONE) > 0) {
                        out.add(at + ".coveredLgd must be in [0, 1] (was " + l.toPlainString() + ")");
                    }
                    if (l.stripTrailingZeros().scale() > 4) {
                        out.add(at + ".coveredLgd (" + l.toPlainString() + ") is stated to more than four decimals");
                    }
                }
            }
        }
        if (block.containsKey("maxCoverShare")) {
            BigDecimal mx = decimal(block.get("maxCoverShare"));
            if (mx == null || mx.signum() <= 0 || mx.compareTo(BigDecimal.ONE) > 0) {
                out.add(BLOCK + ".maxCoverShare must be a number above 0 and at most 1");
            }
        }
        return out;
    }

    private static BigDecimal decimal(Object v) {
        if (!(v instanceof Number n)) return null;
        try {
            return new BigDecimal(String.valueOf(n));
        } catch (NumberFormatException e) {
            return null;
        }
    }

    private static String sorted(Set<String> s) {
        return String.join(", ", new TreeSet<>(s));
    }
}
