package com.helix.config.security;

import jakarta.servlet.http.HttpServletRequest;

/**
 * Where a sign-in came from (Theme R): the caller's address as the gateway saw it, the socket peer and the user
 * agent, each cleaned (control characters removed) and bounded so it fits its column. Never a credential.
 *
 * <p>The gateway appends the address of the connection it accepted to {@code X-Forwarded-For}; a caller can put
 * anything to the LEFT of it, so the LAST entry is the one used. {@code X-Helix-Client-Address} /
 * {@code X-Helix-Client-Agent} are set only by the gateway's own calls (logout, client token), which reach
 * config-service directly and are SERVICE-only.</p>
 */
public record ClientOrigin(String sourceAddress, String peerAddress, String userAgent) {

    public static final ClientOrigin UNKNOWN = new ClientOrigin(null, null, null);

    public static ClientOrigin of(HttpServletRequest req) {
        if (req == null) return UNKNOWN;
        String peer = req.getRemoteAddr();
        String src = req.getHeader("X-Helix-Client-Address");
        if (src == null || src.isBlank()) {
            String xff = req.getHeader("X-Forwarded-For");
            if (xff != null && !xff.isBlank()) {
                String[] parts = xff.split(",");
                src = parts[parts.length - 1].strip();
            }
        }
        if (src == null || src.isBlank()) src = peer;
        String ua = req.getHeader("X-Helix-Client-Agent");
        if (ua == null || ua.isBlank()) ua = req.getHeader("User-Agent");
        return new ClientOrigin(clean(src, 64), clean(peer, 64), clean(ua, 256));
    }

    /** Trimmed, control / invisible characters removed, at most {@code max} characters; null when nothing is left. */
    public static String clean(String s, int max) {
        if (s == null) return null;
        StringBuilder b = new StringBuilder();
        s.codePoints().filter(c -> !Character.isISOControl(c) && Character.getType(c) != Character.FORMAT)
                .forEach(b::appendCodePoint);
        String out = b.toString().strip();
        if (out.isEmpty()) return null;
        return out.length() > max ? out.substring(0, max) : out;
    }
}
