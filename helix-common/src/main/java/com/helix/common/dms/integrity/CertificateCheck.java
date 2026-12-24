package com.helix.common.dms.integrity;

import com.helix.common.audit.AuditService;
import com.helix.common.llm.LlmEgressPolicy;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;

import java.time.Year;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * CA-certificate verification (E1): finds the UDIN a chartered accountant's certificate carries, and asks the
 * configured {@link CertificateVerifier} about it.
 *
 * <ul>
 *   <li>A UDIN is read only beside its label ("UDIN"), never from any 18-character run in the text — a loan account
 *       or a GSTIN must not be mistaken for one.</li>
 *   <li>The year it encodes must not be in the future, and the membership number it encodes is reported.</li>
 *   <li>A document that reads as a CA certificate ("chartered accountant(s)" with "certif…" and a membership number,
 *       or "ICAI") but carries no UDIN is a finding: certificates issued without one are not accepted by lenders.</li>
 *   <li>With no provider every UDIN is NOT VERIFIED — said so, never implied verified.</li>
 *   <li>U2c: {@code helix.dms.udin.provider=http} asks an internal verification relay
 *       ({@link HttpCertificateVerifier}) whose host must be on the SCAN egress channel, checked ONCE per document
 *       before its first lookup (one {@code UDIN_EGRESS_REFUSED} per document; every UDIN NOT VERIFIED with no call on
 *       a refusal). Its lookups for one document share ONE time budget (the resolved read timeout), taken when the
 *       check starts, so the egress check's own time is spent from it: the check runs inside the store's transaction,
 *       so a slow relay can hold it for at most that long; a UDIN left when the budget is spent is NOT VERIFIED with no
 *       call.</li>
 * </ul>
 * <p>Provider order: a bank's own {@link CertificateVerifier} bean, then {@code http}, then {@code stub}, then none.</p>
 */
@Component
public class CertificateCheck {

    /** A UDIN beside its label: UDIN[ : # - No.] then 18 characters (YY + 6-digit membership + 10 alphanumerics). */
    static final Pattern UDIN = Pattern.compile("(?i)\\bUDIN\\b(?:\\s*(?:no\\.?|number|:|#|-)\\s*){0,3}([0-9]{8}[A-Z0-9]{10})(?![A-Za-z0-9])");
    private static final Pattern CA_HINT = Pattern.compile("(?i)chartered\\s+accountants?|\\bICAI\\b|\\bF\\.?C\\.?A\\.?\\b|\\bA\\.?C\\.?A\\.?\\b");
    private static final Pattern CERTIFY = Pattern.compile("(?i)\\bcertif(?:y|ied|icate)\\b");
    private static final Pattern MEMBERSHIP = Pattern.compile("(?i)membership\\s*(?:no\\.?|number)?\\s*[:#-]?\\s*([0-9]{5,6})");

    private final CertificateVerifier verifier;

    @Autowired
    public CertificateCheck(@Value("${helix.dms.udin.provider:${HELIX_DMS_UDIN_PROVIDER:none}}") String provider,
                            @Value("${helix.dms.udin.stub-known:${HELIX_DMS_UDIN_STUB_KNOWN:}}") String stubKnown,
                            @Value("${helix.dms.udin.http-url:${HELIX_DMS_UDIN_HTTP_URL:}}") String httpUrl,
                            @Value("${helix.dms.udin.timeout-ms:${HELIX_DMS_UDIN_TIMEOUT_MS:5000}}") long timeoutMs,
                            ObjectProvider<CertificateVerifier> bank,
                            ObjectProvider<LlmEgressPolicy> egress,
                            ObjectProvider<AuditService> audit) {
        CertificateVerifier own = bank == null ? null : bank.getIfAvailable();
        String p = provider == null ? "none" : provider.trim().toLowerCase(Locale.ROOT);
        if (own != null) {
            this.verifier = own;
        } else if ("http".equals(p)) {
            LlmEgressPolicy policy = egress == null ? LlmEgressPolicy.bootOnly() : egress.getIfAvailable(LlmEgressPolicy::bootOnly);
            this.verifier = new HttpCertificateVerifier(httpUrl, timeoutMs, policy, d -> {
                AuditService a = audit == null ? null : audit.getIfAvailable();
                if (a == null) return;
                Map<String, Object> detail = new LinkedHashMap<>();
                detail.put("channel", "SCAN");
                detail.put("host", d.host());
                detail.put("bytesSent", 0);
                a.engine("UDIN_EGRESS_REFUSED", "AiSafety", d.host() == null ? "udin" : d.host(),
                        "Refused a UDIN verification call: " + d.reason(), detail);
            });
        } else {
            this.verifier = "stub".equals(p) ? new ContractStub(stubKnown) : new NoProvider();
        }
    }

    /** The pre-U2c shape (tools compiled against it): no {@code http} provider. */
    public CertificateCheck(String provider, String stubKnown, ObjectProvider<CertificateVerifier> bank) {
        CertificateVerifier own = bank == null ? null : bank.getIfAvailable();
        String p = provider == null ? "none" : provider.trim().toLowerCase(Locale.ROOT);
        this.verifier = own != null ? own : "stub".equals(p) ? new ContractStub(stubKnown) : new NoProvider();
    }

    /** The effective provider, for a read-only view. */
    public Map<String, Object> describe() {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("provider", verifier.provider());
        m.put("label", verifier.label());
        if (verifier instanceof HttpCertificateVerifier h) m.put("host", h.host());
        return m;
    }

    /** The findings for one document's text (empty when the text names no UDIN and is not a CA certificate). */
    public List<IntegrityFindingDraft> check(String text) {
        List<IntegrityFindingDraft> out = new ArrayList<>();
        if (text == null || text.isBlank()) return out;
        Set<String> udins = new LinkedHashSet<>();
        Map<String, String> context = new LinkedHashMap<>();
        Matcher m = UDIN.matcher(text);
        while (m.find() && udins.size() < 5) {
            String u = m.group(1).toUpperCase(Locale.ROOT);
            if (udins.add(u)) context.put(u, line(text, m.start()));
        }
        boolean looksCa = CA_HINT.matcher(text).find() && CERTIFY.matcher(text).find();
        if (udins.isEmpty()) {
            Matcher mm = MEMBERSHIP.matcher(text);
            if (looksCa && mm.find()) {
                Map<String, Object> ev = new LinkedHashMap<>();
                ev.put("membershipNumberStated", mm.group(1));
                ev.put("quote", line(text, mm.start()));
                out.add(IntegrityFindingDraft.of("CERTIFICATE", "CA_CERTIFICATE_WITHOUT_UDIN", "WARN",
                        "The document reads as a chartered accountant's certificate but carries no UDIN", ev));
            }
            return out;
        }
        int thisYear = Year.now().getValue() % 100;
        // U2c: one time budget for every relay lookup of this document (decision 6), taken when the check starts; the
        // relay's gate (the SCAN egress check) is opened once, at the first UDIN the relay is asked about, and its time
        // is spent from that budget (review fixes U2C-3 / U2C-9).
        HttpCertificateVerifier relay = verifier instanceof HttpCertificateVerifier h ? h : null;
        long deadlineNanos = relay == null ? 0L : System.nanoTime() + relay.budget().toNanos();
        HttpCertificateVerifier.Gate gate = null;
        for (String u : udins) {
            String yy = u.substring(0, 2);
            String member = u.substring(2, 8);
            Map<String, Object> ev = new LinkedHashMap<>();
            ev.put("udin", u);
            ev.put("year", "20" + yy);
            ev.put("membershipNumber", member);
            ev.put("quote", context.get(u));
            Matcher mm = MEMBERSHIP.matcher(text);
            if (mm.find()) {
                String stated = mm.group(1);
                ev.put("membershipNumberStated", stated);
                String padded = ("000000" + stated).substring(stated.length());
                if (!padded.equals(member)) {
                    ev.put("verifier", verifier.label());
                    out.add(IntegrityFindingDraft.of("CERTIFICATE", "UDIN_MEMBERSHIP_MISMATCH", "WARN",
                            "UDIN " + u + " encodes membership number " + member + ", but the certificate states " + stated, ev));
                    continue;
                }
            }
            if (Integer.parseInt(yy) > thisYear) {
                ev.put("verifier", verifier.label());
                out.add(IntegrityFindingDraft.of("CERTIFICATE", "UDIN_IMPLAUSIBLE_YEAR", "WARN",
                        "UDIN " + u + " encodes the year 20" + yy + ", which is in the future", ev));
                continue;
            }
            CertificateVerifier.Verification v;
            try {
                if (relay != null && gate == null) gate = relay.open();
                v = relay == null ? verifier.verify(u, member) : relay.verify(u, member, gate, deadlineNanos);
            } catch (Exception e) {
                v = new CertificateVerifier.Verification(CertificateVerifier.Outcome.NOT_VERIFIED, verifier.provider(),
                        verifier.label(), "The verification provider failed: " + e.getMessage());
            }
            ev.put("verifier", v.label());
            ev.put("verifierProvider", v.provider());
            if (relay != null) ev.put("verifierHost", relay.host());
            if (v.detail() != null) ev.put("verifierDetail", v.detail());
            switch (v.outcome()) {
                case VERIFIED -> out.add(IntegrityFindingDraft.of("CERTIFICATE", "UDIN_VERIFIED", "INFO",
                        "UDIN " + u + " was verified by " + v.label(), ev));
                case NOT_FOUND -> out.add(IntegrityFindingDraft.of("CERTIFICATE", "UDIN_NOT_FOUND", "WARN",
                        "UDIN " + u + " is not held by " + v.label() + " — the certificate may not be genuine", ev));
                default -> out.add(IntegrityFindingDraft.of("CERTIFICATE", "UDIN_NOT_VERIFIED", "INFO",
                        "UDIN " + u + " found; NOT verified — " + (v.detail() == null ? "no verification provider is configured" : v.detail()), ev));
            }
        }
        return out;
    }

    private static String line(String text, int at) {
        int a = text.lastIndexOf('\n', Math.max(0, at - 1));
        int b = text.indexOf('\n', at);
        String s = text.substring(a < 0 ? 0 : a + 1, b < 0 ? text.length() : b).strip();
        return s.length() > 200 ? s.substring(0, 200) : s;
    }

    /** No provider: every UDIN is NOT_VERIFIED, and says why. */
    static final class NoProvider implements CertificateVerifier {
        @Override
        public String provider() {
            return "NONE";
        }

        @Override
        public String label() {
            return "no verification provider";
        }

        @Override
        public Verification verify(String udin, String membershipNumber) {
            return new Verification(Outcome.NOT_VERIFIED, provider(), label(),
                    "no UDIN verification provider is configured (helix.dms.udin.provider)");
        }
    }

    /**
     * The CONTRACT STUB ({@code helix.dms.udin.provider=stub}): a stand-in that answers exactly as a verification
     * provider's contract does — VERIFIED for a UDIN on its configured list ({@code helix.dms.udin.stub-known}, comma
     * separated), NOT_FOUND for any other — so the flow can be proven end to end. It is not the ICAI service and its
     * label says so on every result.
     */
    static final class ContractStub implements CertificateVerifier {
        private final Set<String> known = new LinkedHashSet<>();

        ContractStub(String csv) {
            if (csv != null) {
                for (String s : csv.split(",")) if (!s.isBlank()) known.add(s.trim().toUpperCase(Locale.ROOT));
            }
        }

        @Override
        public String provider() {
            return "STUB";
        }

        @Override
        public String label() {
            return "the UDIN contract stub (a test stand-in, not the ICAI service)";
        }

        @Override
        public Verification verify(String udin, String membershipNumber) {
            return known.contains(udin == null ? "" : udin.toUpperCase(Locale.ROOT))
                    ? new Verification(Outcome.VERIFIED, provider(), label(), null)
                    : new Verification(Outcome.NOT_FOUND, provider(), label(), null);
        }
    }
}
