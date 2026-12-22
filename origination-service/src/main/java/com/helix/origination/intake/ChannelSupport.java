package com.helix.origination.intake;

import com.helix.common.model.Enums.ApplicationStatus;
import com.helix.common.notify.LifecycleNoticeService;
import com.helix.common.web.ApiException;
import com.helix.origination.client.OriginationMasterClient;
import com.helix.origination.entity.LoanApplication;
import com.helix.origination.repo.LoanApplicationRepository;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.stereotype.Component;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Objects;
import java.util.Set;

/**
 * Theme I: the source channel's checks and the cross-channel duplicate, shared by a person's create and the intake.
 *
 * <p>A <b>cross-channel duplicate</b> is another OPEN application (not DECLINED, WITHDRAWN or DISBURSED) of the same
 * counterparty whose channel differs from this one's, where at least one of the two channels is STATED (two applications
 * that both state no channel are the pre-Theme-I normal and are not a duplicate — conservative: a person's second deal
 * for the same borrower raises nothing new). Bank users read it; the channel is never told.</p>
 */
@Component
public class ChannelSupport {

    public static final String DUPLICATE_EVENT = "CHANNEL_DUPLICATE";
    static final Set<String> CLOSED = Set.of(ApplicationStatus.DECLINED.name(), ApplicationStatus.WITHDRAWN.name(),
            ApplicationStatus.DISBURSED.name());

    private final OriginationMasterClient masters;
    private final LoanApplicationRepository applications;
    private final ObjectProvider<LifecycleNoticeService> notices;

    public ChannelSupport(OriginationMasterClient masters, LoanApplicationRepository applications,
                          ObjectProvider<LifecycleNoticeService> notices) {
        this.masters = masters;
        this.applications = applications;
        this.notices = notices;
    }

    /** The code, upper-cased, when it is an ACTIVE {@code CODE_VALUE/CHANNEL} code; 400 otherwise, 502 on an outage. */
    public String requireActiveChannel(String code) {
        String c = code == null ? "" : code.strip().toUpperCase(Locale.ROOT);
        List<String> active = masters.codeValueCodesStrict("CHANNEL");
        if (c.isEmpty() || active.stream().noneMatch(a -> a.equalsIgnoreCase(c))) {
            throw ApiException.badRequest("sourceChannel '" + (code == null ? "" : code.strip())
                    + "' is not an active channel (CODE_VALUE CHANNEL: " + String.join(", ", active) + ")");
        }
        return c;
    }

    /** The other open applications of the same counterparty under another (or an unstated) channel (a pure read). */
    public List<LoanApplication> crossChannelDuplicates(LoanApplication app) {
        if (app == null || app.getCounterpartyRef() == null) return List.of();
        List<LoanApplication> out = new ArrayList<>();
        for (LoanApplication other : applications.findByCounterpartyRef(app.getCounterpartyRef())) {
            if (Objects.equals(other.getId(), app.getId()) || Objects.equals(other.getReference(), app.getReference())) {
                continue;
            }
            if (CLOSED.contains(other.getStatus())) continue;
            String a = app.getSourceChannel();
            String b = other.getSourceChannel();
            if (a == null && b == null) continue;              // both unstated: the pre-Theme-I normal
            if (a != null && a.equalsIgnoreCase(b == null ? "" : b)) continue;
            out.add(other);
        }
        out.sort((x, y) -> String.valueOf(x.getReference()).compareTo(String.valueOf(y.getReference())));
        return out;
    }

    /**
     * Records one internal {@code CHANNEL_DUPLICATE} notice per duplicate pair (dedupe {@code dup:<ref>:<otherRef>}), in
     * the caller's transaction; origination's {@link ChannelNoticeEnricher} addresses the RM of record at delivery.
     * Returns the other applications' refs.
     */
    public List<String> noticeCrossChannelDuplicates(LoanApplication app) {
        List<LoanApplication> dups = crossChannelDuplicates(app);
        LifecycleNoticeService s = notices.getIfAvailable();
        List<String> refs = new ArrayList<>();
        for (LoanApplication other : dups) {
            refs.add(other.getReference());
            if (s == null) continue;
            Map<String, Object> v = new LinkedHashMap<>();
            v.put("reference", app.getReference());
            v.put("otherRef", other.getReference());
            v.put("counterpartyRef", app.getCounterpartyRef());
            v.put("channel", app.getSourceChannel() == null ? "NOT_STATED" : app.getSourceChannel());
            v.put("otherChannel", other.getSourceChannel() == null ? "NOT_STATED" : other.getSourceChannel());
            v.put("channelText", channelText(app.getSourceChannel()));
            v.put("otherChannelText", channelText(other.getSourceChannel()));
            s.record(new LifecycleNoticeService.Notice(DUPLICATE_EVENT, "Application", app.getReference(),
                    "dup:" + app.getReference() + ":" + other.getReference(), app.getJurisdiction(),
                    app.getCounterpartyRef(), List.of(), v, "system.origination-service"));
        }
        return refs;
    }

    static String channelText(String code) {
        return code == null ? "channel not stated" : "channel " + code;
    }
}
