package com.helix.config.seed;

import com.helix.config.service.MasterDataService;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.boot.CommandLineRunner;
import org.springframework.core.annotation.Order;
import org.springframework.stereotype.Component;

import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * Ships the masters of Theme J — notifications wired to the lifecycle and the SLAs:
 *
 * <ul>
 *   <li>{@code EMAIL_TEMPLATE} + {@code NOTIFICATION_ROUTE} for every lifecycle event a domain act emits (routed,
 *       returned, approved, conditionally approved, declined, withdrawn, disbursed, closed, written off, settled), and
 *       a {@code <EVENT>_APPLICANT} template for the events the route addresses to the applicant
 *       ({@code payload.applicant: true}). The decline notice to the applicant carries {@code {{customerReasonText}}},
 *       filled only from the governed {@code DECLINE_REASON} list (else the platform's "[reason text not stated]").
 *       {@code {{decisionMode}}} is stated on every decided notice (a person's or an automated decision).</li>
 *   <li>The SLA notices: {@code SLA_ABOUT_TO_BREACH}, {@code SLA_BREACHED}, {@code SLA_BREACH_REMINDER}, and the
 *       {@code SLA_NOTICE_POLICY} record {@code DEFAULT} (about-to-breach at 0.8 of slaHours; a breach reminder every
 *       24 h, at most 3, each one a level further up USER_HIERARCHY).</li>
 *   <li>The MER renewal work-item template {@code MER_RENEWAL_TASK}.</li>
 * </ul>
 *
 * <p>Seeding is ABSENT-ONLY via {@link MasterDataService#seedIfAbsent} (a bank's approved edit is never clobbered)
 * and runs on every startup, so a record added here reaches a running deployment on its next restart. A separate
 * seeder from {@code MasterSeeder} so this release's records sit in one place. No applicant channel preference is
 * seeded: an applicant's choice of e-mail / SMS is the bank's record, entered through maker-checker.</p>
 */
@Component
@Order(27)
public class LifecycleNotificationSeeder implements CommandLineRunner {

    private static final Logger log = LoggerFactory.getLogger(LifecycleNotificationSeeder.class);

    private final MasterDataService masters;

    public LifecycleNotificationSeeder(MasterDataService masters) {
        this.masters = masters;
    }

    @Override
    public void run(String... args) {
        boolean rollout = masters.hasAny();   // captured BEFORE any seeding — audit-stamp decision only

        // ---- lifecycle events: internal notice + route ----
        template(rollout, "LIFECYCLE_ROUTED", "Credit decision routed — {{reference}}",
                "{{reference}} ({{counterpartyName}}, {{amount}} {{currency}}) has been routed to {{requiredAuthority}}"
                        + " for a credit decision by {{routedBy}} ({{decisionModeText}}). Decision #{{decisionId}}.");
        route(rollout, "LIFECYCLE_ROUTED", List.of("CREDIT_OFFICER", "RM"), false);

        template(rollout, "LIFECYCLE_RETURNED", "Returned for rework — {{reference}}",
                "{{reference}} ({{counterpartyName}}) was returned (REFER) by {{decidedBy}} ({{decisionModeText}})."
                        + " Rationale: {{rationale}}. Rework and re-route it.");
        route(rollout, "LIFECYCLE_RETURNED", List.of("RM"), false);

        template(rollout, "LIFECYCLE_APPROVED", "Credit approved — {{reference}}",
                "{{reference}} ({{counterpartyName}}, {{amount}} {{currency}}) was APPROVED by {{decidedBy}}"
                        + " ({{decisionModeText}}). Decision #{{decisionId}}.");
        route(rollout, "LIFECYCLE_APPROVED", List.of("RM", "CAD_OPS"), true);

        template(rollout, "LIFECYCLE_CONDITIONALLY_APPROVED", "Credit approved with conditions — {{reference}}",
                "{{reference}} ({{counterpartyName}}, {{amount}} {{currency}}) was CONDITIONALLY APPROVED by"
                        + " {{decidedBy}} ({{decisionModeText}}). Conditions: {{conditionsText}}. Decision #{{decisionId}}.");
        route(rollout, "LIFECYCLE_CONDITIONALLY_APPROVED", List.of("RM", "CAD_OPS"), true);

        template(rollout, "LIFECYCLE_DECLINED", "Credit declined — {{reference}}",
                "{{reference}} ({{counterpartyName}}, {{amount}} {{currency}}) was DECLINED by {{decidedBy}}"
                        + " ({{decisionModeText}}). Reason codes: {{reasonCodesText}}. Rationale: {{rationale}}."
                        + " Decision #{{decisionId}}.");
        // BDB H.4: the applicant's notice of an AUTOMATED decline is held until a named person releases it (decision-
        // service POST /api/decisions/{ref}/auto/release-notice). Stated on the route so the bank may govern it; an
        // absent key reads true for an automated decline.
        routeWith(rollout, "LIFECYCLE_DECLINED", List.of("RM", "CREDIT_OFFICER"), true,
                Map.of("holdApplicantWhenAutomated", true));

        template(rollout, "LIFECYCLE_WITHDRAWN", "Application withdrawn — {{reference}}",
                "{{reference}} was WITHDRAWN by {{withdrawnBy}}. Reason: {{reason}}.");
        route(rollout, "LIFECYCLE_WITHDRAWN", List.of("RM", "CREDIT_OFFICER"), true);

        template(rollout, "LIFECYCLE_DISBURSED", "Disbursement released — {{reference}}",
                "Disbursement #{{disbursementId}} of {{amount}} {{currency}} on {{facilityRef}} ({{reference}}) was"
                        + " released by {{releasedBy}}.");
        route(rollout, "LIFECYCLE_DISBURSED", List.of("RM", "LOAN_OPS"), true);

        template(rollout, "LIFECYCLE_CLOSED", "Relationship closed — {{counterpartyName}}",
                "The relationship with {{counterpartyName}} ({{counterpartyRef}}) was CLOSED by {{closedBy}}."
                        + " Reason: {{reason}}.");
        route(rollout, "LIFECYCLE_CLOSED", List.of("RM", "COMPLIANCE"), true);

        template(rollout, "LIFECYCLE_WRITTEN_OFF", "Write-off approved — {{reference}}",
                "A write-off of {{amount}} on {{reference}} (collections case {{caseId}}) was approved by {{decidedBy}}"
                        + " under {{authority}} authority.");
        route(rollout, "LIFECYCLE_WRITTEN_OFF", List.of("RM", "CREDIT_OFFICER", "COLLECTIONS"), false);

        template(rollout, "LIFECYCLE_SETTLED", "Account settled — {{reference}}",
                "{{reference}} was SETTLED ({{settlementText}}).");
        route(rollout, "LIFECYCLE_SETTLED", List.of("RM", "LOAN_OPS"), true);

        // ---- the applicant's own wording (customer-facing; no internal names, no internal figures) ----
        template(rollout, "LIFECYCLE_APPROVED_APPLICANT", "Your credit application {{reference}} is approved",
                "We are pleased to confirm that your credit application {{reference}} has been approved. Your"
                        + " relationship manager will contact you about the next steps.");
        template(rollout, "LIFECYCLE_CONDITIONALLY_APPROVED_APPLICANT",
                "Your credit application {{reference}} is approved with conditions",
                "Your credit application {{reference}} has been approved subject to conditions. Your relationship"
                        + " manager will take you through them.");
        template(rollout, "LIFECYCLE_DECLINED_APPLICANT", "Your credit application {{reference}}",
                "We regret that we are unable to approve your credit application {{reference}}. Reason:"
                        + " {{customerReasonText}}. You may contact your relationship manager to discuss it.");
        template(rollout, "LIFECYCLE_WITHDRAWN_APPLICANT", "Your credit application {{reference}} is withdrawn",
                "Your credit application {{reference}} has been withdrawn.");
        template(rollout, "LIFECYCLE_DISBURSED_APPLICANT", "Disbursement on {{reference}}",
                "A disbursement of {{amount}} {{currency}} on your facility {{facilityRef}} has been released.");
        template(rollout, "LIFECYCLE_CLOSED_APPLICANT", "Your relationship with us is closed",
                "Your relationship {{counterpartyRef}} with the bank has been closed.");
        template(rollout, "LIFECYCLE_SETTLED_APPLICANT", "Your account {{reference}} is settled",
                "Your account {{reference}} has been settled.");

        // ---- SLA notices ----
        template(rollout, "SLA_ABOUT_TO_BREACH", "About to breach SLA — {{taskType}} on {{subjectRef}}",
                "{{taskType}} {{taskRef}} on {{subjectRef}} ({{queueKey}}) is due at {{dueAt}}: {{elapsedPct}}% of its"
                        + " {{slaHours}}-hour SLA has elapsed (about-to-breach at {{aboutToBreachPct}}%). Assignee:"
                        + " {{assigneeText}}.");
        route(rollout, "SLA_ABOUT_TO_BREACH", List.of(), false);
        template(rollout, "SLA_BREACHED", "SLA breached — {{taskType}} on {{subjectRef}}",
                "{{taskType}} {{taskRef}} on {{subjectRef}} ({{queueKey}}) breached its {{slaHours}}-hour SLA at"
                        + " {{dueAt}}. Assignee: {{assigneeText}}. Escalated to: {{escalatedToText}}.");
        route(rollout, "SLA_BREACHED", List.of(), false);
        template(rollout, "SLA_BREACH_REMINDER", "SLA breach reminder {{reminderNumber}} — {{taskType}} on {{subjectRef}}",
                "{{taskType}} {{taskRef}} on {{subjectRef}} ({{queueKey}}) is still open {{hoursOverdue}} hour(s) past"
                        + " its SLA (due {{dueAt}}). Reminder {{reminderNumber}}, escalated to: {{escalatedToText}}.");
        route(rollout, "SLA_BREACH_REMINDER", List.of(), false);
        seed(rollout, "SLA_NOTICE_POLICY", "DEFAULT", slaPolicy());

        // ---- MER renewal work item ----
        template(rollout, "MER_RENEWAL_TASK", "Renewal due for {{borrower}}",
                "Renewal / review '{{description}}' on {{borrower}} is due on {{dueDate}}. A work item has been"
                        + " opened for {{owner}}.");
        route(rollout, "MER_RENEWAL_TASK", List.of(), false);
    }

    /** SLA_NOTICE_POLICY.DEFAULT: the share of slaHours at which a clock is about to breach, and the reminders. */
    static Map<String, Object> slaPolicy() {
        Map<String, Object> p = new LinkedHashMap<>();
        p.put("aboutToBreachShare", 0.8);
        p.put("reminderEveryHours", 24);
        p.put("maxReminders", 3);
        p.put("escalateUpHierarchy", true);
        p.put("description", "About-to-breach at 80% of a task's slaHours; once breached, a reminder every 24 hours,"
                + " at most 3, each addressed one USER_HIERARCHY level further up.");
        return p;
    }

    private void template(boolean rollout, String key, String subject, String body) {
        Map<String, Object> p = new LinkedHashMap<>();
        p.put("subject", subject);
        p.put("body", body);
        seed(rollout, "EMAIL_TEMPLATE", key, p);
    }

    private void route(boolean rollout, String key, List<String> roles, boolean applicant) {
        Map<String, Object> p = new LinkedHashMap<>();
        p.put("roles", roles);
        if (applicant) p.put("applicant", true);
        seed(rollout, "NOTIFICATION_ROUTE", key, p);
    }

    private void routeWith(boolean rollout, String key, List<String> roles, boolean applicant, Map<String, Object> extra) {
        Map<String, Object> p = new LinkedHashMap<>();
        p.put("roles", roles);
        if (applicant) p.put("applicant", true);
        p.putAll(extra);
        seed(rollout, "NOTIFICATION_ROUTE", key, p);
    }

    private void seed(boolean rollout, String type, String key, Map<String, Object> payload) {
        try {
            masters.seedIfAbsent(type, key, null, payload, rollout);
        } catch (RuntimeException e) {
            log.error("Could not seed shipped master {}/{} — leaving it absent (consumers fall back to their"
                    + " built-in defaults)", type, key, e);
        }
    }
}
