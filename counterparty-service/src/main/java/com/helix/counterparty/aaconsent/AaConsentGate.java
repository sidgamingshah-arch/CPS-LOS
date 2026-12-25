package com.helix.counterparty.aaconsent;

import com.fasterxml.jackson.core.type.TypeReference;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.helix.common.audit.AuditService;
import com.helix.common.db.KeyedLock;
import com.helix.common.ingest.AaConsentPolicy;
import com.helix.common.ingest.AaConsentTerms;
import com.helix.common.ingest.ExternalData;
import com.helix.common.privacy.ConfigMasters;
import com.helix.common.privacy.DataProtection;
import com.helix.common.privacy.DataProtectionSeeds;
import com.helix.common.web.ApiException;
import com.helix.common.web.HumanText;
import com.helix.counterparty.entity.Counterparty;
import com.helix.counterparty.extdata.ExternalDataCall;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Component;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;

import java.time.Instant;
import java.time.LocalDate;
import java.time.format.DateTimeParseException;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;

/**
 * Week U3 (lane d): the hub's Account Aggregator consent gate. An AA fetch happens ONLY inside a registered live
 * consent of THIS counterparty that covers the requested FI types and date range, whose {@code CONSENT_RECORD} is still
 * GIVEN, within its frequency; the request carries the REGISTERED consent handle (never a typed one), goes only to the
 * AA that issued it with the subject minimised, and the answer is handed over only if it is within the consent. Every
 * refusal happens before any byte leaves. The gate is always on: the policy's {@code active: false} turns the whole AA
 * lane off, never the gate.
 *
 * <p>{@code ExternalDataHub} holds only the call sites: {@link #admit} in {@code retrieve}, the ticket on the attempt,
 * {@link #reserveRefusal} in {@code reserve}, {@link #withFiRequest} around the request bytes, the answer check and the
 * handover's {@code aaConsent} block.</p>
 */
@Component
public class AaConsentGate {

    /** The hub's quota namespace, registered statically: {@code lockAll} refuses an unregistered namespace. */
    public static final String QUOTA_NS = KeyedLock.register("external-data-quota");
    public static final String LOCK = AaConsentService.LOCK;

    private static final ObjectMapper JSON = new ObjectMapper();

    /**
     * What the gate admitted: the consent, its registered handle and provider, the REQUESTED FI types and range (each
     * within the consent), its frequency, the pinned policy's version and its {@code accountTypes} map.
     */
    public record Ticket(String consentRef, String consentHandle, String providerCode, List<String> fiTypes,
                         LocalDate dataFrom, LocalDate dataTo, String fetchType, String frequencyUnit,
                         Integer frequencyValue, Integer policyVersion, Map<String, String> accountTypes) {

        public AaConsentTerms.Terms terms() {
            return new AaConsentTerms.Terms(consentHandle, fiTypes, dataFrom, dataTo, accountTypes);
        }

        /** The block handed to origination with a RETRIEVED answer, so it re-runs the same rule. */
        public Map<String, Object> handover() {
            Map<String, Object> m = new LinkedHashMap<>();
            m.put("reference", consentRef);
            m.putAll(terms().block());
            m.put("policyVersion", policyVersion);
            return m;
        }

        /** The minimised subject an AA receives: no legal name, PAN, CIN, GSTIN or registration number. */
        public Map<String, Object> subject(Counterparty cp) {
            Map<String, Object> s = new LinkedHashMap<>();
            s.put("cpsReference", cp.getReference());
            s.put("consentHandle", consentHandle);
            s.put("country", cp.getCountry() == null || cp.getCountry().isBlank() ? null : cp.getCountry());
            return s;
        }
    }

    private final AaConsentRepository consents;
    private final AaConsentService service;
    private final AaConsentConfig config;
    private final AuditService audit;
    private final TransactionTemplate tx;

    public AaConsentGate(AaConsentRepository consents, AaConsentService service, AaConsentConfig config,
                         AuditService audit, PlatformTransactionManager txm) {
        this.consents = consents;
        this.service = service;
        this.config = config;
        this.audit = audit;
        this.tx = new TransactionTemplate(txm);
    }

    /** True for the built-in Account Aggregator domain (the only domain whose request carries a consent handle). */
    public static boolean isAa(ExternalData.Domain builtIn) {
        return builtIn == ExternalData.Domain.AA;
    }

    // ============================================================================================ admit (retrieve)

    /**
     * The checks of {@code retrieve} for the AA domain, in their fixed order, each refusal audited
     * {@code AA_FETCH_REFUSED} (HUMAN) and thrown before any byte leaves. Returns the ticket the request is made on.
     */
    public Ticket admit(Counterparty cp, String consentRef, String consentHandle, String providerCode,
                        List<String> fiTypes, String dataFrom, String dataTo, String who) {
        String[] identified = {null};
        try {
            return check(cp, consentRef, consentHandle, providerCode, fiTypes, dataFrom, dataTo, identified);
        } catch (ApiException e) {
            String msg = e.getMessage() == null ? "" : e.getMessage();
            int colon = msg.indexOf(':');
            String code = colon > 0 ? msg.substring(0, colon) : "AA_FETCH_REFUSED";
            tx.executeWithoutResult(s -> audit.human(who, "AA_FETCH_REFUSED", "Counterparty", cp.getReference(),
                    "Account Aggregator fetch refused before anything was sent (" + code + ")",
                    ExternalData.Fields.compact("code", code, "consentRef", identified[0], "status", e.getStatus().value())));
            throw e;
        }
    }

    private Ticket check(Counterparty cp, String consentRef, String consentHandle, String providerCode,
                         List<String> fiTypes, String dataFrom, String dataTo, String[] identified) {
        String ref = blank(consentRef) ? null : consentRef.strip();
        String handle = blank(consentHandle) ? null : consentHandle.strip();
        String provider = blank(providerCode) ? null : providerCode.strip();
        // ---- consent identification
        if (ref == null && handle == null) {
            throw ApiException.conflict("AA_CONSENT_REQUIRED: an Account Aggregator fetch is made only inside a registered "
                    + "live consent of " + cp.getReference() + "; name it by consentRef (or its registered consent "
                    + "handle); nothing was sent");
        }
        AaConsent c;
        if (ref != null) {
            c = consents.findByReference(ref).orElseThrow(() -> ApiException.conflict("AA_CONSENT_NOT_REGISTERED: no "
                    + "Account Aggregator consent " + AaConsentService.cut(ref, 40) + " is registered; nothing was sent"));
            if (handle != null && !handle.equals(c.getConsentHandle())) {
                throw ApiException.badRequest("AA_CONSENT_AMBIGUOUS: the consentRef and the consent handle given name "
                        + "different consents; name one; nothing was sent");
            }
        } else {
            List<AaConsent> held = provider != null
                    ? consents.findByAaProviderCodeAndConsentHandle(provider, handle).map(List::of).orElse(List.of())
                    : consents.findByConsentHandle(handle);
            if (held.isEmpty()) {
                throw ApiException.conflict("AA_CONSENT_NOT_REGISTERED: that consent handle is not registered for any "
                        + "Account Aggregator consent; a person holding aa-consent-manage registers the consent first; "
                        + "nothing was sent");
            }
            if (held.size() > 1) {
                throw ApiException.badRequest("AA_CONSENT_AMBIGUOUS: that consent handle is registered with more than one "
                        + "Account Aggregator; name the consent by consentRef or the provider by providerCode; nothing was sent");
            }
            c = held.get(0);
        }
        if (!c.getCounterpartyRef().equals(cp.getReference())) {
            throw ApiException.conflict("AA_CONSENT_OTHER_COUNTERPARTY: that consent is not a consent of "
                    + cp.getReference() + "; nothing was sent");
        }
        identified[0] = c.getReference();
        // ---- the counterparty
        AaConsentService.requireLive(cp);
        // ---- policy and G3 (strict reads, outside any transaction)
        AaConsentPolicy.Policy policy = config.policyInForce();
        List<ConfigMasters.Rec> recs = config.consentRecords(c.getConsentRecordKey());
        if (recs.size() == 1 && "WITHDRAWN".equals(DataProtection.consentStatus(recs.get(0).payload()))) {
            service.recordSystem(c.getReference(), AaConsentState.REVOKED, "CONSENT_RECORD_WITHDRAWN",
                    DataProtection.CONSENT + " " + c.getConsentRecordKey() + " was withdrawn");
            throw ApiException.conflict("AA_CONSENT_RECORD_WITHDRAWN: " + DataProtection.CONSENT + " "
                    + c.getConsentRecordKey() + " was withdrawn, so " + c.getReference() + " is revoked; nothing was sent");
        }
        String mismatch = mismatch(recs, c);
        if (mismatch != null) {
            throw ApiException.conflict("AA_CONSENT_RECORD_MISMATCH: " + mismatch + "; a person decides what follows; "
                    + "nothing was sent");
        }
        String purpose = String.valueOf(recs.get(0).payload().get("purpose")).strip();
        if (!config.activePurposes().contains(purpose)) {
            throw ApiException.conflict("AA_PURPOSE_NOT_ACTIVE: " + DataProtection.PURPOSE + " " + purpose
                    + " is no longer ACTIVE; nothing was sent");
        }
        // ---- liveness (a derived EXPIRED records itself)
        if (service.recordDerivedExpiry(c.getReference())) {
            c = consents.findByReference(c.getReference()).orElseThrow();
        }
        AaConsentState.Effective eff = AaConsentState.effective(c, AaConsentState.today());
        if (!eff.live()) {
            throw ApiException.conflict("AA_CONSENT_NOT_LIVE: " + c.getReference() + " is "
                    + (eff.notBefore() != null ? "not yet in force (it starts on " + eff.notBefore() + ")" : eff.status())
                    + "; nothing was sent");
        }
        // ---- the provider: the consent's own, never the routing order
        if (provider != null && !provider.equals(c.getAaProviderCode())) {
            throw ApiException.conflict("AA_CONSENT_PROVIDER_MISMATCH: " + c.getReference() + " was issued by "
                    + c.getAaProviderCode() + "; its handle is never sent to another provider; nothing was sent");
        }
        // ---- the cover: FI types
        List<String> requested;
        if (fiTypes == null || fiTypes.isEmpty()) {
            requested = new ArrayList<>();
            for (String f : c.getFiTypes()) if (policy.landable(f)) requested.add(f);
            if (requested.isEmpty()) {
                throw ApiException.badRequest("AA_FI_TYPE_NOT_LANDABLE: none of " + c.getReference() + "'s FI types ("
                        + HumanText.list(c.getFiTypes()) + ") is one the policy marks landable; nothing was sent");
            }
        } else {
            requested = new ArrayList<>(new LinkedHashSet<>(fiTypes.stream().map(s -> s == null ? "" : s.strip()).toList()));
            for (String f : requested) {
                if (!c.getFiTypes().contains(f)) {
                    throw ApiException.conflict("AA_CONSENT_FI_TYPE_NOT_COVERED: " + c.getReference() + " covers "
                            + HumanText.list(c.getFiTypes()) + ", not '" + AaConsentService.cut(f, 40) + "'; nothing was sent");
                }
            }
            for (String f : requested) {
                if (!policy.landable(f)) {
                    throw ApiException.badRequest("AA_FI_TYPE_NOT_LANDABLE: " + f + " is not an FI type the policy marks "
                            + "landable (the shipped connector lands a deposit-account statement only); nothing was sent");
                }
            }
        }
        // ---- the cover: the date range
        LocalDate today = AaConsentState.today();
        LocalDate from = date(dataFrom, "dataFrom", c.getDataFrom());
        LocalDate to = date(dataTo, "dataTo", c.getDataTo().isBefore(today) ? c.getDataTo() : today);
        if (from.isAfter(to)) {
            throw ApiException.badRequest("AA_CONSENT_RANGE_NOT_COVERED: the requested range starts (" + from
                    + ") after it ends (" + to + "); nothing was sent");
        }
        if (from.isBefore(c.getDataFrom()) || to.isAfter(c.getDataTo())) {
            throw ApiException.conflict("AA_CONSENT_RANGE_NOT_COVERED: " + c.getReference() + " covers " + c.getDataFrom()
                    + " to " + c.getDataTo() + ", not " + from + " to " + to + "; nothing was sent");
        }
        return new Ticket(c.getReference(), c.getConsentHandle(), c.getAaProviderCode(), List.copyOf(requested), from, to,
                c.getFetchType(), c.getFrequencyUnit(), c.getFrequencyValue(), policy.version(), policy.accountTypes());
    }

    /** Why the CONSENT_RECORD no longer supports the consent (missing, ambiguous, subject / purpose / scope moved). */
    static String mismatch(List<ConfigMasters.Rec> recs, AaConsent c) {
        if (recs.isEmpty()) return "no ACTIVE " + DataProtection.CONSENT + " " + c.getConsentRecordKey() + " is held";
        if (recs.size() > 1) return recs.size() + " ACTIVE " + DataProtection.CONSENT + " lines are held under "
                + c.getConsentRecordKey();
        Map<String, Object> p = recs.get(0).payload();
        if (!AaConsentConfig.names(p, c.getCounterpartyRef())) {
            return DataProtection.CONSENT + " " + c.getConsentRecordKey() + " no longer names " + c.getCounterpartyRef();
        }
        String purpose = p.get("purpose") == null ? null : String.valueOf(p.get("purpose")).strip();
        if (!c.getProcessingPurpose().equals(purpose)) {
            return DataProtection.CONSENT + " " + c.getConsentRecordKey() + " is now for purpose " + purpose + ", not "
                    + c.getProcessingPurpose();
        }
        if (p.get("dataCategories") instanceof List<?> cats && !cats.isEmpty()
                && cats.stream().noneMatch(x -> DataProtectionSeeds.AA_STATEMENTS.equals(String.valueOf(x)))) {
            return DataProtection.CONSENT + " " + c.getConsentRecordKey() + " now states data categories without "
                    + DataProtectionSeeds.AA_STATEMENTS;
        }
        return null;
    }

    // ============================================================================================ reserve

    /**
     * Inside the hub's reservation transaction, after the {@code aa-consent} and quota keys: the consent re-read (a
     * revoke committed first wins) and its frequency counted on the call log. Returns the refusal outcome + message
     * ({@code AA_CONSENT_NOT_LIVE} / {@code AA_CONSENT_FREQUENCY_EXHAUSTED}), or null to admit.
     */
    public String[] reserveRefusal(Ticket aa) {
        AaConsent c = consents.findByReference(aa.consentRef()).orElse(null);
        if (c == null) return new String[]{"AA_CONSENT_NOT_LIVE", "consent " + aa.consentRef() + " is no longer held"};
        AaConsentState.Effective eff = AaConsentState.effective(c, AaConsentState.today());
        if (!eff.live()) {
            // Round 2 (u3d-expiry-1): a consent that expired between admit and reserve records its EXPIRED here, the
            // first write path to meet it (it joins the reservation's transaction; its key is the one already held)
            if (eff.derivedExpiry(c)) service.recordDerivedExpiry(c.getReference());
            return new String[]{"AA_CONSENT_NOT_LIVE", aa.consentRef() + " is " + eff.status() + " (it moved before the "
                    + "request was sent)"};
        }
        AaConsentService.Window w = service.window(c, Instant.now());
        if (w.exhausted()) {
            String when = "PERIODIC".equals(c.getFetchType())
                    ? " in any " + c.getFrequencyUnit().toLowerCase(java.util.Locale.ROOT) + " (rolling); the next is allowed "
                    + (w.nextAllowedAt() == null ? "once an earlier request leaves the window" : "from " + w.nextAllowedAt())
                    : " over its whole life (ONETIME); no further request is allowed";
            return new String[]{"AA_CONSENT_FREQUENCY_EXHAUSTED", aa.consentRef() + " has used " + w.used() + " of its "
                    + w.allowed() + " request(s)" + when};
        }
        return null;
    }

    /** The code a reservation refusal is thrown with: the AA outcome itself, else the hub's quota code. */
    public static String refusalCode(ExternalDataCall row) {
        String o = row.getOutcome();
        return "AA_CONSENT_NOT_LIVE".equals(o) || "AA_CONSENT_FREQUENCY_EXHAUSTED".equals(o) ? o
                : "EXTERNAL_DATA_QUOTA_EXHAUSTED";
    }

    // ============================================================================================ the request bytes

    /**
     * For an AA ticket, the canonical request gains {@code fiRequest} {consentHandle, fiTypes, dataRange {from, to}}
     * directly after {@code subject}; with no ticket the bytes are returned unchanged. Refuses (500, nothing sent) a
     * request that is not the canonical contract.
     */
    public static byte[] withFiRequest(ObjectMapper json, byte[] canonical, Ticket aa) {
        if (aa == null) return canonical;
        try {
            Map<String, Object> body = (json == null ? JSON : json).readValue(canonical,
                    new TypeReference<LinkedHashMap<String, Object>>() { });
            if (!ExternalData.REQUEST_CONTRACT.equals(body.get("contract"))) {
                throw new ApiException(HttpStatus.INTERNAL_SERVER_ERROR, "an Account Aggregator request must be the "
                        + "canonical " + ExternalData.REQUEST_CONTRACT + " contract; nothing was sent");
            }
            Map<String, Object> fi = new LinkedHashMap<>();
            fi.put("consentHandle", aa.consentHandle());
            fi.put("fiTypes", aa.fiTypes());
            Map<String, Object> range = new LinkedHashMap<>();
            range.put("from", aa.dataFrom().toString());
            range.put("to", aa.dataTo().toString());
            fi.put("dataRange", range);
            Map<String, Object> out = new LinkedHashMap<>();
            for (Map.Entry<String, Object> e : body.entrySet()) {
                if ("fiRequest".equals(e.getKey())) continue;
                out.put(e.getKey(), e.getValue());
                if ("subject".equals(e.getKey())) out.put("fiRequest", fi);
            }
            if (!out.containsKey("fiRequest")) out.put("fiRequest", fi);
            return (json == null ? JSON : json).writeValueAsBytes(out);
        } catch (ApiException e) {
            throw e;
        } catch (Exception e) {
            throw new ApiException(HttpStatus.INTERNAL_SERVER_ERROR, "could not build the Account Aggregator request; "
                    + "nothing was sent");
        }
    }

    // ============================================================================================ the answer

    /** Why the raw AA answer is outside the ticket's terms, or null when it is within them (or no ticket). */
    public static String outside(Ticket aa, ExternalData.Landing landing, Map<String, Object> raw) {
        if (aa == null) return null;
        Object d = raw == null ? null : raw.get("data");
        @SuppressWarnings("unchecked")
        Map<String, Object> data = d instanceof Map<?, ?> m ? (Map<String, Object>) m : null;
        return AaConsentTerms.outside(landing, data, aa.terms());
    }

    /** The SYSTEM audit of an answer outside its consent: the reason only, no figures. */
    public void auditOutside(Ticket aa, String reason) {
        audit.system(AaConsentService.SYSTEM, "AA_ANSWER_OUTSIDE_CONSENT", "AaConsent", aa.consentRef(),
                "The Account Aggregator's answer is outside consent " + aa.consentRef() + " and was not handed over: "
                        + reason, ExternalData.Fields.compact("consentRef", aa.consentRef(), "reason", reason));
    }

    // ============================================================================================ helpers

    private static LocalDate date(String v, String field, LocalDate dflt) {
        if (blank(v)) return dflt;
        try {
            return LocalDate.parse(v.strip());
        } catch (DateTimeParseException e) {
            throw ApiException.badRequest("AA_CONSENT_RANGE_NOT_COVERED: " + field + " is not a date (YYYY-MM-DD); "
                    + "nothing was sent");
        }
    }

    private static boolean blank(String s) {
        return s == null || s.isBlank();
    }
}
