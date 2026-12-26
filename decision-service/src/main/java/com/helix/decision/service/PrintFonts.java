package com.helix.decision.service;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.helix.common.lang.PrintFaces;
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
import java.util.concurrent.ConcurrentHashMap;
import java.util.regex.Pattern;

/**
 * Theme O (week 4, lane c): the face a bilingual document's print page embeds under its nonce CSP
 * ({@code font-src data:}). The files are the frontend's ONE vendored copy, put on the classpath under
 * {@code print-fonts/} by the decision-service pom with {@code fonts-manifest.json}; each is loaded once, its sha256
 * checked against the manifest, and its base64 cached. A missing or mismatched file makes a bilingual print 503
 * {@code PRINT_FONT_UNAVAILABLE}; an English print never loads them.
 *
 * <p>U3 lane f: the face is the one helix-common {@code PrintFaces} bundles for the document's pinned script (Arabic or
 * Devanagari), set on the {@code [lang="<code>"]} column; {@code faceCss("ar", "ARABIC")} is the week-4 rules byte for
 * byte. No family, file or range is held here.
 */
@Component
public class PrintFonts {

    private static final Logger log = LoggerFactory.getLogger(PrintFonts.class);

    static final String DIR = "print-fonts/";
    private static final Pattern LANG = Pattern.compile("^[a-z]{2}$");

    /** Per {@code lang|script}; a failure is never cached. */
    private final Map<String, String> css = new ConcurrentHashMap<>();

    /**
     * The {@code @font-face} rules (400 and 700, data: URLs) of {@code script}'s bundled face plus the
     * {@code [lang="<lang>"]} family rule, for the print page's {@code <style>}. 503 when the script has no bundled
     * face, the language code is not two lower-case letters, or a face is missing or does not match its manifest sha256.
     */
    public String faceCss(String lang, String script) {
        PrintFaces.Face face = PrintFaces.forScript(script).orElseThrow(() -> unavailable(String.valueOf(script),
                "no print face is bundled for the " + script + " script"));
        if (lang == null || !LANG.matcher(lang).matches()) {
            throw unavailable(face.label(), "the document language is not a two-letter code");
        }
        return css.computeIfAbsent(lang + "|" + face.script(), k -> load(lang, face));
    }

    private String load(String lang, PrintFaces.Face face) {
        Map<String, String> sha = manifest(face.label());
        StringBuilder sb = new StringBuilder();
        for (Map.Entry<Integer, String> e : face.files().entrySet()) {
            int weight = e.getKey();
            String file = e.getValue();
            byte[] bytes = read(DIR + file, face.label());
            String want = sha.get(file);
            String got = HexFormat.of().formatHex(digest(bytes));
            if (want == null || !want.equalsIgnoreCase(got)) {
                throw unavailable(face.label(), file + (want == null ? " is not in the fonts manifest"
                        : " does not match its manifest sha256"));
            }
            sb.append("@font-face{font-family:'").append(face.family()).append("';font-weight:").append(weight)
                    .append(";font-style:normal;src:url(data:font/woff2;base64,")
                    .append(java.util.Base64.getEncoder().encodeToString(bytes))
                    .append(") format('woff2');unicode-range:").append(face.unicodeRange()).append("}");
        }
        sb.append("[lang=\"").append(lang).append("\"]{font-family:'").append(face.family())
                .append("',-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Helvetica,Arial,sans-serif}");
        return sb.toString();
    }

    @SuppressWarnings("unchecked")
    private Map<String, String> manifest(String label) {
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
            throw unavailable(label, "the fonts manifest could not be read (" + e.getMessage() + ")");
        }
    }

    private static byte[] read(String path, String label) {
        try (InputStream in = new ClassPathResource(path).getInputStream()) {
            return in.readAllBytes();
        } catch (Exception e) {
            throw unavailable(label, path.substring(DIR.length()) + " is not on the classpath");
        }
    }

    private static byte[] digest(byte[] b) {
        try {
            return MessageDigest.getInstance("SHA-256").digest(b);
        } catch (Exception e) {
            throw new IllegalStateException(e);
        }
    }

    /** The 503 for the face named {@code label} ("Arabic" gives the week-4 text byte for byte). */
    static ApiException unavailable(String label, String why) {
        log.error("PRINT_FONT_UNAVAILABLE: {}", why);
        return new ApiException(HttpStatus.SERVICE_UNAVAILABLE, "PRINT_FONT_UNAVAILABLE: the " + label + " print face could"
                + " not be loaded (" + why + "), so a bilingual document cannot be printed; an English document prints"
                + " as usual");
    }
}
