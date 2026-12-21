package com.helix.decision.service;

import com.helix.common.notify.LifecycleNotice;
import com.helix.common.notify.LifecycleNoticeEnricher;
import com.helix.common.web.ApiException;
import com.helix.decision.client.UpstreamClient;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Component;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * States, at DELIVERY time (after the act committed, outside every transaction), the two facts a decision-service
 * lifecycle notice needs and the act's row does not hold (Theme J): the applicant's counterparty — origination's
 * application of record — and the counterparty's RM of record ({@code rmId}, counterparty-service), who is told of
 * every lifecycle event on their deal.
 *
 * <p>A 404 (no such application / counterparty) is stated as NOT_STATED with the reason, and the notice goes to the
 * people it can name. An outage (502) is THROWN, so the notice stays PENDING and the sweep retries it: a notice is not
 * delivered to fewer people than it is owed to because an owner was briefly down.</p>
 */
@Component
public class DecisionNoticeEnricher implements LifecycleNoticeEnricher {

    private final UpstreamClient upstream;

    public DecisionNoticeEnricher(UpstreamClient upstream) {
        this.upstream = upstream;
    }

    @Override
    public boolean supports(LifecycleNotice notice) {
        return notice != null && "Application".equals(notice.getSubjectType()) && notice.getSubjectRef() != null;
    }

    @Override
    public Enrichment enrich(LifecycleNotice notice) {
        Map<String, String> notStated = new LinkedHashMap<>();
        Map<String, Object> vars = new LinkedHashMap<>();
        List<String> recipients = new ArrayList<>();
        String cpRef = notice.getCounterpartyRef();
        if (cpRef == null) {
            try {
                UpstreamClient.LoanApplicationRefDto app = upstream.applicationStrict(notice.getSubjectRef());
                cpRef = app.counterpartyRef();
                if (app.counterpartyName() != null) vars.put("counterpartyName", app.counterpartyName());
                if (cpRef == null) notStated.put("counterpartyRef", "the application names no counterparty");
            } catch (ApiException e) {
                if (e.getStatus() != HttpStatus.NOT_FOUND) throw e;   // an outage: retried
                notStated.put("counterpartyRef", "origination-service holds no application " + notice.getSubjectRef());
            }
        }
        if (cpRef != null) {
            try {
                UpstreamClient.CounterpartyDto cp = upstream.counterpartyByReference(cpRef);
                if (cp != null && cp.rmId() != null && !cp.rmId().isBlank()) {
                    recipients.add(cp.rmId().strip());
                    vars.put("rmOfRecord", cp.rmId().strip());
                } else {
                    notStated.put("rmOfRecord", "counterparty " + cpRef + " has no RM of record");
                }
            } catch (ApiException e) {
                if (e.getStatus() != HttpStatus.NOT_FOUND) throw e;
                notStated.put("rmOfRecord", "counterparty-service holds no counterparty " + cpRef);
            }
        }
        return new Enrichment(cpRef, recipients, vars, notStated);
    }
}
