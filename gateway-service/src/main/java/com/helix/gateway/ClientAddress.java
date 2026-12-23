package com.helix.gateway;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.server.reactive.ServerHttpRequest;
import org.springframework.stereotype.Component;

import java.net.InetAddress;
import java.net.InetSocketAddress;
import java.util.ArrayList;
import java.util.List;
import java.util.regex.Pattern;

/**
 * The caller's address (Theme S, F3). By default it is the socket peer: no forwarded header is trusted, byte-identical
 * to before. Behind the bank's load balancer every socket peer is a load-balancer node, so one throttle bucket would
 * cover every sign-in and the sign-in log would record the load balancer: {@code helix.gateway.trusted-proxies}
 * ({@code HELIX_GATEWAY_TRUSTED_PROXIES}, comma-separated CIDRs, default empty) names the load balancer's subnets.
 *
 * <p>When the socket peer is inside a listed CIDR, the client address is the LAST {@code X-Forwarded-For} entry (the
 * one that proxy appended), and only when it is an IPv4 / IPv6 address literal — never a name, never a DNS lookup.
 * Otherwise it is the socket peer. Exactly one trusted hop: a caller's own entries to the left are ignored. A
 * {@code /0} (every address) or a malformed CIDR refuses to boot with {@code GATEWAY_TRUSTED_PROXIES_INVALID}.</p>
 *
 * <p>{@link GatewayTokenController#address} and {@link RateLimitFilter#addressPrincipal} are static and called
 * statically (by {@code AuthGlobalFilter} too), so the parsed list is a static field set once by this component at
 * boot; with it unset the answer is the socket peer. That one answer feeds {@code X-Helix-Client-Address} (the
 * sign-in log and config's per-address throttle), the logout record and the address-keyed rate bucket.</p>
 */
@Component
public class ClientAddress {

    private static final Logger log = LoggerFactory.getLogger(ClientAddress.class);
    private static final Pattern IPV4 = Pattern.compile("(25[0-5]|2[0-4]\\d|1\\d\\d|[1-9]?\\d)(\\.(25[0-5]|2[0-4]\\d|1\\d\\d|[1-9]?\\d)){3}");
    private static final Pattern IPV6 = Pattern.compile("[0-9A-Fa-f:.]*:[0-9A-Fa-f:.]*");

    private static volatile List<Cidr> trusted = List.of();

    public ClientAddress(@Value("${helix.gateway.trusted-proxies:}") String csv) {
        trusted = parse(csv);
        if (trusted.isEmpty()) {
            log.info("Client address: the socket peer (no forwarded header is trusted; helix.gateway.trusted-proxies is empty)");
        } else {
            log.info("Client address: the last X-Forwarded-For entry when the socket peer is in {} (one trusted hop)",
                    trusted.stream().map(Cidr::text).toList());
        }
    }

    /** The caller's address for the sign-in log, the per-address throttle, the logout record and the rate bucket. */
    public static String of(ServerHttpRequest req) {
        InetSocketAddress remote = req.getRemoteAddress();
        if (remote == null) return "unknown";
        String peer = remote.getAddress() != null ? remote.getAddress().getHostAddress() : remote.getHostString();
        List<Cidr> list = trusted;
        if (list.isEmpty() || remote.getAddress() == null) return peer;
        InetAddress peerAddr = remote.getAddress();
        boolean fromProxy = false;
        for (Cidr c : list) {
            if (c.contains(peerAddr)) { fromProxy = true; break; }
        }
        if (!fromProxy) return peer;
        List<String> xff = req.getHeaders().get("X-Forwarded-For");
        if (xff == null || xff.isEmpty()) return peer;
        String last = null;
        for (String header : xff) {
            if (header == null) continue;
            for (String part : header.split(",")) {
                if (!part.isBlank()) last = part.strip();
            }
        }
        String literal = literal(last);
        return literal == null ? peer : literal;
    }

    /** An address literal, normalised, or null for anything else (a name is never resolved). */
    static String literal(String s) {
        if (s == null || s.isEmpty() || s.length() > 64) return null;
        String v = s.startsWith("[") && s.endsWith("]") ? s.substring(1, s.length() - 1) : s;
        if (IPV4.matcher(v).matches()) return v;
        if (IPV6.matcher(v).matches()) {
            try {
                return InetAddress.getByName(v).getHostAddress();   // a literal with ':' is parsed, never looked up
            } catch (Exception e) {
                return null;
            }
        }
        return null;
    }

    static List<Cidr> parse(String csv) {
        List<Cidr> out = new ArrayList<>();
        if (csv == null || csv.isBlank()) return List.of();
        for (String raw : csv.split(",")) {
            String t = raw.strip();
            if (t.isEmpty()) continue;
            out.add(Cidr.of(t));
        }
        return List.copyOf(out);
    }

    record Cidr(String text, byte[] network, int prefix) {
        static Cidr of(String t) {
            int slash = t.indexOf('/');
            if (slash <= 0 || slash != t.lastIndexOf('/')) throw invalid(t, "a CIDR is <address>/<prefix length>");
            String addr = t.substring(0, slash);
            String bits = t.substring(slash + 1);
            if (literal(addr) == null || !bits.matches("\\d{1,3}")) throw invalid(t, "not an address literal and a prefix length");
            byte[] net;
            try {
                net = InetAddress.getByName(addr).getAddress();
            } catch (Exception e) {
                throw invalid(t, "not an address literal");
            }
            int p = Integer.parseInt(bits);
            if (p > net.length * 8) throw invalid(t, "the prefix length is longer than the address");
            if (p == 0) throw invalid(t, "a /0 trusts every address on the internet");
            return new Cidr(t, net, p);
        }

        boolean contains(InetAddress a) {
            byte[] b = a.getAddress();
            if (b.length != network.length) return false;
            int full = prefix / 8, rest = prefix % 8;
            for (int i = 0; i < full; i++) if (b[i] != network[i]) return false;
            if (rest == 0) return true;
            int mask = (0xff << (8 - rest)) & 0xff;
            return (b[full] & mask) == (network[full] & mask);
        }

        private static IllegalStateException invalid(String t, String why) {
            return new IllegalStateException("GATEWAY_TRUSTED_PROXIES_INVALID: helix.gateway.trusted-proxies entry '" + t
                    + "' is refused: " + why + ". List only the load balancer's own subnets.");
        }
    }
}
