package com.helix.decision.service;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.helix.common.web.ApiException;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.core.io.ClassPathResource;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Component;

import java.io.InputStream;
import java.security.MessageDigest;
import java.util.HexFormat;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * Theme O (BDB week 4, lane c): the Arabic face a bilingual document's print page embeds under its nonce CSP
 * ({@code font-src data:}). The files are the frontend's ONE vendored copy, put on the classpath under
 * {@code print-fonts/} by the decision-service pom with {@code fonts-manifest.json}; each is loaded once, its sha256
 * checked against the manifest, and its base64 cached. A missing or mismatched file makes a bilingual print 503
 * {@code PRINT_FONT_UNAVAILABLE}; an English print never loads them.
 */
@Component
public class PrintFonts {

    private static final Logger log = LoggerFactory.getLogger(PrintFonts.class);

    static final String DIR = "print-fonts/";
    static final String FAMILY = "IBM Plex Sans Arabic";
    /** The faces embedded: weight → file (400 for text, 700 for headings and bold). */
    static final Map<Integer, String> FACES = Map.of(
            400, "ibm-plex-sans-arabic-arabic-400-normal.woff2",
            700, "ibm-plex-sans-arabic-arabic-700-normal.woff2");
    /** studio.css's unicode-range for the face: the Arabic script only, so Latin text keeps the page's own face. */
    static final String UNICODE_RANGE = "U+0600-06FF, U+0750-077F, U+0870-088E, U+0890-0891, U+0897-08E1, U+08E3-08FF,"
            + " U+FB50-FDFF, U+FE70-FE74, U+FE76-FEFC";

    private volatile String css;

    /**
     * The {@code @font-face} rules (400 and 700, data: URLs) plus the {@code [lang="ar"]} family rule, for the print
     * page's {@code <style>}. 503 when a face is missing or does not match its manifest sha256.
     */
    public String faceCss() {
        String c = css;
        if (c != null) return c;
        synchronized (this) {
            if (css == null) css = load();
            return css;
        }
    }

    private String load() {
        Map<String, String> sha = manifest();
        StringBuilder sb = new StringBuilder();
        for (int weight : List.of(400, 700)) {
            String file = FACES.get(weight);
            byte[] bytes = read(DIR + file);
            String want = sha.get(file);
            String got = HexFormat.of().formatHex(digest(bytes));
            if (want == null || !want.equalsIgnoreCase(got)) {
                throw unavailable(file + (want == null ? " is not in the fonts manifest"
                        : " does not match its manifest sha256"));
            }
            sb.append("@font-face{font-family:'").append(FAMILY).append("';font-weight:").append(weight)
                    .append(";font-style:normal;src:url(data:font/woff2;base64,")
                    .append(java.util.Base64.getEncoder().encodeToString(bytes))
                    .append(") format('woff2');unicode-range:").append(UNICODE_RANGE).append("}");
        }
        sb.append("[lang=\"ar\"]{font-family:'").append(FAMILY)
                .append("',-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Helvetica,Arial,sans-serif}");
        return sb.toString();
    }

    @SuppressWarnings("unchecked")
    private Map<String, String> manifest() {
        Map<String, String> out = new LinkedHashMap<>();
        try (InputStream in = new ClassPathResource(DIR + "fonts-manifest.json").getInputStream()) {
            Map<String, Object> root = new ObjectMapper().readValue(in, Map.class);
            if (root.get("files") instanceof List<?> files) {
                for (Object o : files) {
                    if (o instanceof Map<?, ?> f && f.get("file") != null && f.get("sha256") != null) {
                        out.put(String.valueOf(f.get("file")), String.valueOf(f.get("sha256")));
                    }
                }
            }
            return out;
        } catch (Exception e) {
            throw unavailable("the fonts manifest could not be read (" + e.getMessage() + ")");
        }
    }

    private static byte[] read(String path) {
        try (InputStream in = new ClassPathResource(path).getInputStream()) {
            return in.readAllBytes();
        } catch (Exception e) {
            throw unavailable(path.substring(DIR.length()) + " is not on the classpath");
        }
    }

    private static byte[] digest(byte[] b) {
        try {
            return MessageDigest.getInstance("SHA-256").digest(b);
        } catch (Exception e) {
            throw new IllegalStateException(e);
        }
    }

    private static ApiException unavailable(String why) {
        log.error("PRINT_FONT_UNAVAILABLE: {}", why);
        return new ApiException(HttpStatus.SERVICE_UNAVAILABLE, "PRINT_FONT_UNAVAILABLE: the Arabic print face could"
                + " not be loaded (" + why + "), so a bilingual document cannot be printed; an English document prints"
                + " as usual");
    }
}
