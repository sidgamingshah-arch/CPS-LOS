package com.helix.common.dms.integrity;

import java.nio.charset.StandardCharsets;
import java.util.LinkedHashMap;
import java.util.Map;

/**
 * The built-in signature check (E1 default; the same check AI CAM keeps always on). It recognises the
 * industry-standard EICAR anti-virus test file and a short list of plainly executable payloads that have no
 * business inside a credit document. It is NOT an antivirus engine and says so: a document that matches nothing
 * is {@link MalwareScanner.Status#NO_KNOWN_SIGNATURE}, never CLEAN.
 */
public class BuiltInSignatureScanner implements MalwareScanner {

    /** The standard EICAR test signature (harmless; every antivirus engine detects it). */
    static final byte[] EICAR = "X5O!P%@AP[4\\PZX54(P^)7CC)7}$EICAR-STANDARD-ANTIVIRUS-TEST-FILE!$H+H*"
            .getBytes(StandardCharsets.US_ASCII);

    public static final String LABEL = "Built-in signature check (EICAR test file and executable headers) — "
            + "not an antivirus engine; a document that matches nothing is NOT certified clean";

    /** Executable headers at the very start of a file: a credit document is never one of these. */
    private static final Map<String, byte[]> HEADERS = new LinkedHashMap<>();

    static {
        HEADERS.put("Executable.Windows.PE (MZ header)", new byte[]{'M', 'Z'});
        HEADERS.put("Executable.Linux.ELF", new byte[]{0x7f, 'E', 'L', 'F'});
        HEADERS.put("Executable.MachO", new byte[]{(byte) 0xcf, (byte) 0xfa, (byte) 0xed, (byte) 0xfe});
    }

    @Override
    public String provider() {
        return "BUILT_IN";
    }

    @Override
    public String label() {
        return LABEL;
    }

    @Override
    public Result scan(byte[] content, String filename) {
        String hit = match(content);
        if (hit != null) {
            return new Result(Status.INFECTED, provider(), label(), hit,
                    "The built-in check matched the " + hit + " signature");
        }
        return new Result(Status.NO_KNOWN_SIGNATURE, provider(), label(), null,
                "No signature the built-in check knows was found; no antivirus engine scanned this document");
    }

    /** The name of the first built-in signature the bytes carry, or null. */
    static String match(byte[] content) {
        if (content == null) return null;
        if (indexOf(content, EICAR) >= 0) {
            return "EICAR-Test-File";
        }
        for (Map.Entry<String, byte[]> h : HEADERS.entrySet()) {
            byte[] sig = h.getValue();
            if (content.length >= sig.length + 64) {
                boolean same = true;
                for (int i = 0; i < sig.length; i++) {
                    if (content[i] != sig[i]) {
                        same = false;
                        break;
                    }
                }
                // "MZ" is two letters: only call it a PE when the DOS header points at a "PE\0\0" signature.
                if (same && h.getKey().contains("MZ") && !looksLikePe(content)) same = false;
                if (same) return h.getKey();
            }
        }
        return null;
    }

    private static boolean looksLikePe(byte[] b) {
        if (b.length < 0x40) return false;
        int off = (b[0x3c] & 0xff) | ((b[0x3d] & 0xff) << 8) | ((b[0x3e] & 0xff) << 16) | ((b[0x3f] & 0xff) << 24);
        return off > 0 && off + 4 <= b.length && b[off] == 'P' && b[off + 1] == 'E' && b[off + 2] == 0 && b[off + 3] == 0;
    }

    static int indexOf(byte[] hay, byte[] needle) {
        outer:
        for (int i = 0; i <= hay.length - needle.length; i++) {
            for (int j = 0; j < needle.length; j++) {
                if (hay[i + j] != needle[j]) continue outer;
            }
            return i;
        }
        return -1;
    }
}
