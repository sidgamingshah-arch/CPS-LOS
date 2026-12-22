package com.helix.config.service;

import com.helix.common.web.ApiException;
import org.springframework.stereotype.Component;

import java.util.ArrayList;
import java.util.List;
import java.util.Locale;
import java.util.Map;

/**
 * The payload gate for the two Theme J masters (refused 400, naming the record, at maker submit and again at
 * approval; a no-op for every other master type):
 *
 * <ul>
 *   <li>{@code APPLICANT_CHANNEL_PREFERENCE} (record key = the counterparty reference): {@code channels} a non-empty
 *       list of {@code EMAIL} / {@code SMS}, no repeats; an {@code email} that looks like one when EMAIL is chosen; a
 *       {@code phone} that looks like one when SMS is chosen. An inactive record ({@code active: false}) needs no
 *       body. An optional {@code language} (Theme O) must be an ACTIVE {@code LANGUAGE}; absent = the default
 *       language.</li>
 *   <li>{@code SLA_NOTICE_POLICY}: {@code aboutToBreachShare} a ratio strictly between 0 and 1;
 *       {@code reminderEveryHours} 1–720; {@code maxReminders} 0–10.</li>
 * </ul>
 */
@Component
public class NotificationGovernanceValidator {

    public static final String CHANNEL_PREFERENCE = "APPLICANT_CHANNEL_PREFERENCE";
    public static final String SLA_POLICY = "SLA_NOTICE_POLICY";

    /** Theme O: the in-process LANGUAGE read an applicant preference's optional {@code language} is checked against. */
    private final LanguageMasterValidator languages;

    public NotificationGovernanceValidator(MasterDataService masters) {
        this.languages = new LanguageMasterValidator(masters);
    }

    public void validate(String masterType, String recordKey, Map<String, Object> payload) {
        if (masterType == null) return;
        Map<String, Object> p = payload == null ? Map.of() : payload;
        if (CHANNEL_PREFERENCE.equalsIgnoreCase(masterType)) {
            channelPreference(recordKey, p);
            preferenceLanguage(recordKey, p);
        }
        else if (SLA_POLICY.equalsIgnoreCase(masterType)) slaPolicy(recordKey, p);
    }

    private static void channelPreference(String key, Map<String, Object> p) {
        if (Boolean.FALSE.equals(p.get("active"))) return;
        if (!(p.get("channels") instanceof List<?> l) || l.isEmpty()) {
            throw bad(CHANNEL_PREFERENCE, key, "channels is required: a list of EMAIL and / or SMS");
        }
        List<String> seen = new ArrayList<>();
        for (Object o : l) {
            String c = o == null ? "" : String.valueOf(o).trim().toUpperCase(Locale.ROOT);
            if (!c.equals("EMAIL") && !c.equals("SMS")) {
                throw bad(CHANNEL_PREFERENCE, key, "channel '" + o + "' is not EMAIL or SMS");
            }
            if (seen.contains(c)) throw bad(CHANNEL_PREFERENCE, key, "channel " + c + " is listed twice");
            seen.add(c);
        }
        String email = p.get("email") == null ? "" : String.valueOf(p.get("email")).trim();
        String phone = p.get("phone") == null ? "" : String.valueOf(p.get("phone")).trim();
        if (seen.contains("EMAIL") && !email.matches("[^@\\s]+@[^@\\s]+\\.[^@\\s]+")) {
            throw bad(CHANNEL_PREFERENCE, key, "EMAIL is chosen, so email must be an e-mail address");
        }
        if (seen.contains("SMS") && !phone.matches("\\+?[0-9][0-9\\- ]{5,}")) {
            throw bad(CHANNEL_PREFERENCE, key, "SMS is chosen, so phone must be a phone number");
        }
    }

    /** Theme O: an optional {@code language} — an ACTIVE LANGUAGE code; absent means the default language. */
    private void preferenceLanguage(String key, Map<String, Object> p) {
        if (Boolean.FALSE.equals(p.get("active")) || p.get("language") == null) return;
        String lang = String.valueOf(p.get("language")).trim();
        if (lang.isEmpty()) return;
        languages.requireActive(CHANNEL_PREFERENCE, key, "language", lang);
    }

    private static void slaPolicy(String key, Map<String, Object> p) {
        Double share = number(p.get("aboutToBreachShare"), SLA_POLICY, key, "aboutToBreachShare");
        if (share == null || !(share > 0 && share < 1)) {
            throw bad(SLA_POLICY, key, "aboutToBreachShare must be a ratio strictly between 0 and 1 (e.g. 0.8)");
        }
        Double every = number(p.get("reminderEveryHours"), SLA_POLICY, key, "reminderEveryHours");
        if (every != null && (every < 1 || every > 720 || every != Math.floor(every))) {
            throw bad(SLA_POLICY, key, "reminderEveryHours must be a whole number of hours from 1 to 720");
        }
        Double max = number(p.get("maxReminders"), SLA_POLICY, key, "maxReminders");
        if (max != null && (max < 0 || max > 10 || max != Math.floor(max))) {
            throw bad(SLA_POLICY, key, "maxReminders must be a whole number from 0 to 10");
        }
    }

    private static Double number(Object v, String type, String key, String field) {
        if (v == null) return null;
        if (v instanceof Number n) return n.doubleValue();
        try {
            return Double.valueOf(String.valueOf(v).trim());
        } catch (NumberFormatException e) {
            throw bad(type, key, field + " must be a number");
        }
    }

    private static ApiException bad(String type, String key, String why) {
        return ApiException.badRequest(type + " '" + key + "': " + why);
    }
}
