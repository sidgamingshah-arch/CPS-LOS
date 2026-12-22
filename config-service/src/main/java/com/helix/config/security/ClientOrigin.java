package com.helix.config.security;

import jakarta.servlet.http.HttpServletRequest;

/**
 * Where a sign-in came from (Theme R): the caller's address as the gateway saw it, the socket peer and the user
 * agent, each cleaned (control characters removed) and bounded so it fits its column. Never a credential.
 *
 * <p>{@code X-Helix-Client-Address} / {@code X-Helix-Client-Agent} are set by the gateway alone: on EVERY request it
 * routes (the login and the step-up included) and on its own calls to config-service (logout, client token). The
 * address is the peer of the connection the gateway ACCEPTED, read from its socket, never from a header, and the
 * gateway drops any copy a caller sent. When it is present the request is {@link #gatewayReported()} and its agent is
 * the gateway's report only (the forwarded {@code User-Agent} may be the gateway's own HTTP client's).</p>
 *
 * <p>Without it (config-service reached directly, inside the trust boundary) the source is the LAST
 * {@code X-Forwarded-For} entry (what a proxy in front appended; a caller can put anything to the LEFT of it), else
 * the socket peer, and the request is not gateway-reported. Behind the gateway that peer is only the gateway's hop
 * (review e-security #0, 2026-12-22), which is why the per-address throttle exempts loopback only when the gateway
 * reports it ({@link LoginSecurityService#attempt}).</p>
 */
public record ClientOrigin(String sourceAddress, String peerAddress, String userAgent, boolean gatewayReported) {

    public static final ClientOrigin UNKNOWN = new ClientOrigin(null, null, null, false);

    public static ClientOrigin of(HttpServletRequest req) {
        if (req == null) return UNKNOWN;
        String peer = req.getRemoteAddr();
        String reported = clean(req.getHeader("X-Helix-Client-Address"), 64);
        if (reported != null) {
            return new ClientOrigin(reported, clean(peer, 64), clean(req.getHeader("X-Helix-Client-Agent"), 256), true);
        }
        String src = null;
        String xff = req.getHeader("X-Forwarded-For");
        if (xff != null && !xff.isBlank()) {
            String[] parts = xff.split(",");
            src = parts[parts.length - 1].strip();
        }
        if (src == null || src.isBlank()) src = peer;
        String ua = req.getHeader("X-Helix-Client-Agent");
        if (ua == null || ua.isBlank()) ua = req.getHeader("User-Agent");
        return new ClientOrigin(clean(src, 64), clean(peer, 64), clean(ua, 256), false);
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
