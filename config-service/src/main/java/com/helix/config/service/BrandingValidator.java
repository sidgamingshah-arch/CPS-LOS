package com.helix.config.service;

import com.helix.common.web.ApiException;
import org.springframework.stereotype.Component;

import javax.imageio.ImageIO;
import javax.imageio.ImageReader;
import javax.imageio.stream.ImageInputStream;
import java.io.ByteArrayInputStream;
import java.util.ArrayList;
import java.util.Base64;
import java.util.Iterator;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.regex.Pattern;

/**
 * Theme N — the payload gate for {@code BRANDING}: the bank's product name, logo and palette, applied to the Studio skin
 * (frontend {@code branding.ts}). Refused 400, naming the field, at maker submit and again at approval; the generic
 * master engine supplies maker-checker (maker ≠ checker). One record, key {@code DEFAULT}; with none ACTIVE (or
 * {@code active: false}) the UI is the shipped look, byte for byte.
 *
 * <ul>
 *   <li>{@code productName} 1–40 characters, {@code tagline} up to 60, {@code logo.alt} up to 80 — plain text: no
 *       {@code <} / {@code >} and no control characters;</li>
 *   <li>{@code palette}: only the Studio tokens in {@link #TOKENS}, each {@code #rrggbb}. The provenance lanes
 *       ({@code ai}, {@code human}, {@code det} and their {@code -soft} tints) are NOT brandable: they mean something;</li>
 *   <li>every text pair in {@link #PAIRS}, with the record's colours over the shipped ones, meets WCAG 2.1 AA
 *       (4.5 : 1) — the refusal names the pair and its ratio;</li>
 *   <li>{@code logo.dataUri}: a {@code data:image/png;base64,} or {@code data:image/jpeg;base64,} image that decodes as
 *       its declared type, at most {@value #LOGO_MAX_BYTES} bytes, 16–256 px each side. SVG is refused (it can carry
 *       script). The logo is STORED in the record, never hot-linked;</li>
 *   <li>no remote reference anywhere: a value holding a scheme ({@code ://}, {@code javascript:}, {@code data:} outside
 *       the logo), {@code url(}, {@code @import}, a backslash or a leading {@code //} is refused, and so is any key this
 *       list does not name.</li>
 * </ul>
 * A no-op for every other master type.
 */
@Component
public class BrandingValidator {

    public static final String TYPE = "BRANDING";
    public static final String KEY = "DEFAULT";
    static final int LOGO_MAX_BYTES = 8192;
    static final double AA = 4.5;

    /** The brandable Studio tokens and their shipped values (frontend/src/studio.css :root[data-skin="studio"]). */
    public static final Map<String, String> TOKENS = new LinkedHashMap<>();
    static {
        TOKENS.put("page", "#f5f7fa");
        TOKENS.put("canvas", "#ffffff");
        TOKENS.put("ink", "#243445");
        TOKENS.put("body", "#4c5f6f");
        TOKENS.put("ocean-8", "#256c5e");
        TOKENS.put("ocean-7", "#1b564b");
        TOKENS.put("accent-ink", "#236357");
        TOKENS.put("accent-quiet", "#eaf3f0");
        TOKENS.put("brand-deep", "#193e3b");
        TOKENS.put("brand-deep-line", "#224a45");
        TOKENS.put("hero-ink", "#afc8bf");
    }
    static final Set<String> LANES = Set.of("ai", "ai-soft", "human", "human-soft", "det", "det-soft");
    /** Text (first) over background (second). {@code #ffffff} is the fixed white the skin writes on its dark fills. */
    static final List<String[]> PAIRS = List.of(
            new String[]{"ink", "page"}, new String[]{"ink", "canvas"},
            new String[]{"body", "page"}, new String[]{"body", "canvas"},
            new String[]{"accent-ink", "accent-quiet"}, new String[]{"accent-ink", "canvas"},
            new String[]{"ocean-8", "canvas"}, new String[]{"ocean-8", "page"},
            new String[]{"#ffffff", "ocean-8"}, new String[]{"#ffffff", "ocean-7"},
            new String[]{"#ffffff", "brand-deep"}, new String[]{"hero-ink", "brand-deep"});
    private static final Set<String> TOP = Set.of("productName", "tagline", "palette", "logo", "active");
    private static final Pattern HEX = Pattern.compile("#[0-9a-fA-F]{6}");
    private static final Pattern REMOTE = Pattern.compile("(?i)(://|^\\s*//|url\\s*\\(|@import|javascript:|data:\\s*[a-z]+/|\\\\)");
    private static final Pattern DATA_URI = Pattern.compile("data:(image/png|image/jpeg);base64,([A-Za-z0-9+/=\\s]+)");

    public void validate(String masterType, String recordKey, Map<String, Object> payload) {
        if (masterType == null || !TYPE.equalsIgnoreCase(masterType)) return;
        if (!KEY.equals(recordKey)) {
            throw bad("the record key must be " + KEY + " — the platform has one branding");
        }
        Map<String, Object> p = payload == null ? Map.of() : payload;
        for (String k : p.keySet()) {
            if (!TOP.contains(k)) throw bad("'" + k + "' is not a branding field (allowed: " + String.join(", ", TOP) + ")");
        }
        if (p.containsKey("active") && !(p.get("active") instanceof Boolean)) throw bad("active must be true or false");
        text(p.get("productName"), "productName", 40, true);
        text(p.get("tagline"), "tagline", 60, false);
        Map<String, String> effective = new LinkedHashMap<>(TOKENS);
        Object pal = p.get("palette");
        if (pal != null) {
            if (!(pal instanceof Map<?, ?> m)) throw bad("palette must be a map of token to #rrggbb");
            for (Map.Entry<?, ?> e : m.entrySet()) {
                String token = String.valueOf(e.getKey()).replaceFirst("^--", "");
                if (LANES.contains(token.toLowerCase(Locale.ROOT))) {
                    throw bad("palette token '" + token + "' is a provenance lane (AI / human / deterministic) and is not"
                            + " brandable");
                }
                if (!TOKENS.containsKey(token)) {
                    throw bad("palette token '" + token + "' is not brandable (allowed: " + String.join(", ", TOKENS.keySet())
                            + ")");
                }
                String v = e.getValue() == null ? "" : String.valueOf(e.getValue()).trim();
                if (!HEX.matcher(v).matches()) {
                    throw bad("palette token '" + token + "' must be a #rrggbb colour (got '" + clip(v) + "')");
                }
                effective.put(token, v.toLowerCase(Locale.ROOT));
            }
        }
        List<String> failing = new ArrayList<>();
        for (String[] pair : PAIRS) {
            String fg = colour(pair[0], effective), bg = colour(pair[1], effective);
            double ratio = contrast(fg, bg);
            if (ratio + 1e-9 < AA) {
                failing.add(label(pair[0]) + " on " + label(pair[1]) + " is " + String.format(Locale.ROOT, "%.2f", ratio)
                        + " : 1");
            }
        }
        if (!failing.isEmpty()) {
            throw bad("text contrast below WCAG AA " + AA + " : 1 — " + String.join("; ", failing));
        }
        Object logo = p.get("logo");
        if (logo != null) logo(logo);
    }

    private void logo(Object logo) {
        if (!(logo instanceof Map<?, ?> m)) throw bad("logo must be {dataUri, alt}");
        for (Object k : m.keySet()) {
            String key = String.valueOf(k);
            if (!"dataUri".equals(key) && !"alt".equals(key)) throw bad("'logo." + key + "' is not a logo field (dataUri, alt)");
        }
        text(m.get("alt"), "logo.alt", 80, true);
        Object raw = m.get("dataUri");
        String uri = raw instanceof String s ? s.trim() : "";
        if (uri.regionMatches(true, 0, "data:image/svg", 0, 14)) {
            throw bad("logo.dataUri: SVG is not accepted (it can carry script) — use PNG or JPEG");
        }
        var mm = DATA_URI.matcher(uri);
        if (!mm.matches()) {
            throw bad("logo.dataUri must be a stored data:image/png;base64,… or data:image/jpeg;base64,… image — a logo"
                    + " is never linked from another address");
        }
        byte[] bytes;
        try {
            bytes = Base64.getMimeDecoder().decode(mm.group(2));
        } catch (IllegalArgumentException e) {
            throw bad("logo.dataUri is not valid base64");
        }
        if (bytes.length == 0) throw bad("logo.dataUri is empty");
        if (bytes.length > LOGO_MAX_BYTES) {
            throw bad("logo is " + bytes.length + " bytes; the limit is " + LOGO_MAX_BYTES);
        }
        String declared = mm.group(1).equals("image/png") ? "png" : "jpeg";
        String actual;
        int w, h;
        try (ImageInputStream in = ImageIO.createImageInputStream(new ByteArrayInputStream(bytes))) {
            Iterator<ImageReader> readers = ImageIO.getImageReaders(in);
            if (!readers.hasNext()) throw bad("logo is not a readable PNG or JPEG image");
            ImageReader r = readers.next();
            try {
                r.setInput(in, true, true);
                actual = r.getFormatName().toLowerCase(Locale.ROOT);
                w = r.getWidth(0);
                h = r.getHeight(0);
            } finally {
                r.dispose();
            }
        } catch (ApiException e) {
            throw e;
        } catch (Exception e) {
            throw bad("logo is not a readable PNG or JPEG image");
        }
        if (actual.equals("jpg")) actual = "jpeg";
        if (!actual.equals(declared)) {
            throw bad("logo is declared image/" + declared + " but its bytes are " + actual);
        }
        if (w < 16 || h < 16 || w > 256 || h > 256) {
            throw bad("logo is " + w + " × " + h + " px; each side must be 16–256 px");
        }
    }

    private static String text(Object v, String field, int max, boolean required) {
        if (v == null || (v instanceof String s && s.isBlank())) {
            if (required) throw bad(field + " is required");
            return null;
        }
        if (!(v instanceof String s)) throw bad(field + " must be text");
        String t = s.trim();
        if (t.length() > max) throw bad(field + " is longer than " + max + " characters");
        if (t.indexOf('<') >= 0 || t.indexOf('>') >= 0) throw bad(field + " may not contain < or > — it is text, never markup");
        for (int i = 0; i < t.length(); i++) {
            if (Character.isISOControl(t.charAt(i))) throw bad(field + " may not contain control characters");
            if (Character.getType(t.charAt(i)) == Character.FORMAT)
                throw bad(field + " may not contain invisible formatting characters (direction overrides, zero-width marks)");
        }
        if (REMOTE.matcher(t).find()) {
            throw bad(field + " may not hold an address or a style reference — branding is stored, never linked");
        }
        return t;
    }

    private static String colour(String ref, Map<String, String> effective) {
        return ref.startsWith("#") ? ref : effective.get(ref);
    }

    private static String label(String ref) {
        return ref.startsWith("#") ? "white" : ref;
    }

    static double contrast(String a, String b) {
        double la = luminance(a), lb = luminance(b);
        return (Math.max(la, lb) + 0.05) / (Math.min(la, lb) + 0.05);
    }

    static double luminance(String hex) {
        String h = hex.substring(1);
        double[] c = new double[3];
        for (int i = 0; i < 3; i++) {
            double v = Integer.parseInt(h.substring(i * 2, i * 2 + 2), 16) / 255.0;
            c[i] = v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4);
        }
        return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2];
    }

    private static String clip(String s) {
        return s.length() > 24 ? s.substring(0, 24) + "…" : s;
    }

    private static ApiException bad(String why) {
        return ApiException.badRequest("BRANDING: " + why);
    }
}
