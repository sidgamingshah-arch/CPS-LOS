package com.helix.portfolio.service;

import com.helix.common.ingest.Canonical;
import com.helix.common.ingest.Ingestion.Connector;
import com.helix.common.ingest.Ingestion.Provenance;
import com.helix.common.ingest.SourceSystem;
import com.helix.common.web.ApiException;
import com.helix.common.web.HumanText;
import com.helix.portfolio.dto.IngestDtos.RawAccountConductFeed;
import org.springframework.stereotype.Component;

import java.time.LocalDate;
import java.time.format.DateTimeParseException;
import java.time.temporal.ChronoUnit;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.TreeSet;

/**
 * Maps a raw core-banking account-conduct feed onto {@link Canonical.AccountConduct} (roadmap D2), against the
 * governed {@code ACCOUNT_CONDUCT_METRIC} definitions — the extension of the core-banking adapter
 * ({@link CoreBankingConnector}) from the facility position to the account's conduct.
 *
 * <p>A metric code with no ACTIVE definition is REFUSED (400 naming it) — a value is never stored ungoverned; so is a
 * value that cannot be read in its metric's unit (a number for PERCENT / DAYS / COUNT / AMOUNT, non-negative; an
 * allowed value for CODE). Softer findings are warnings: a utilisation above 100 (an overdrawn account, legitimate but
 * worth a reader's eye), a period whose length does not fit the metric's period basis, an AMOUNT metric with no
 * account currency.</p>
 */
@Component
public class AccountConductConnector {

    public Connector<RawAccountConductFeed, Canonical.AccountConduct> forMetrics(Map<String, Map<String, Object>> defs) {
        return new Connector<>() {
            @Override
            public SourceSystem source() {
                return SourceSystem.CORE_BANKING;
            }

            @Override
            public List<String> validate(RawAccountConductFeed raw) {
                if (raw == null) throw ApiException.badRequest("the conduct feed's payload is empty");
                if (blank(raw.counterpartyRef())) throw ApiException.badRequest("counterpartyRef is required");
                if (blank(raw.accountRef())) throw ApiException.badRequest("accountRef is required");
                LocalDate start = date(raw.periodStart(), "periodStart");
                LocalDate end = date(raw.periodEnd(), "periodEnd");
                if (end.isBefore(start)) {
                    throw ApiException.badRequest("periodEnd " + end + " is before periodStart " + start);
                }
                if (raw.metrics() == null || raw.metrics().isEmpty()) {
                    throw ApiException.badRequest("the feed carries no metrics");
                }
                TreeSet<String> ungoverned = new TreeSet<>();
                for (String code : raw.metrics().keySet()) {
                    if (!defs.containsKey(code)) ungoverned.add(code);
                }
                if (!ungoverned.isEmpty()) {
                    throw ApiException.badRequest("CONDUCT_METRIC_UNGOVERNED: " + HumanText.list(ungoverned)
                            + (ungoverned.size() == 1 ? " has" : " have") + " no ACTIVE ACCOUNT_CONDUCT_METRIC"
                            + " definition; nothing in this delivery was stored");
                }
                List<String> w = new ArrayList<>();
                long days = ChronoUnit.DAYS.between(start, end) + 1;
                for (Map.Entry<String, Object> e : raw.metrics().entrySet()) {
                    Map<String, Object> def = defs.get(e.getKey());
                    String unit = String.valueOf(def.get("unit"));
                    Object v = e.getValue();
                    if (v == null) {
                        throw ApiException.badRequest(e.getKey() + " has no value; leave a metric out rather than send"
                                + " it empty");
                    }
                    if ("CODE".equals(unit)) {
                        List<?> allowed = def.get("allowedValues") instanceof List<?> l ? l : List.of();
                        if (allowed.stream().noneMatch(a -> String.valueOf(a).equals(String.valueOf(v)))) {
                            throw ApiException.badRequest(e.getKey() + " value '" + v + "' is not one of "
                                    + HumanText.list(allowed));
                        }
                    } else {
                        Double d = number(v);
                        if (d == null) {
                            throw ApiException.badRequest(e.getKey() + " value '" + v + "' is not a number (unit "
                                    + unit + ")");
                        }
                        if (d < 0) throw ApiException.badRequest(e.getKey() + " value " + d + " is negative");
                        if (("DAYS".equals(unit) || "COUNT".equals(unit)) && d != Math.rint(d)) {
                            throw ApiException.badRequest(e.getKey() + " value " + d + " is not a whole " + unit
                                    .toLowerCase());
                        }
                        if ("PERCENT".equals(unit) && d > 100) {
                            w.add(e.getKey() + " is " + d + "% — above 100 means the account ran over its limit");
                        }
                        if ("DAYS".equals(unit) && d > days && !"MAX".equals(String.valueOf(def.get("aggregation")))) {
                            w.add(e.getKey() + " is " + d.intValue() + " days in a " + days + "-day period");
                        }
                        if ("AMOUNT".equals(unit) && blank(raw.currency())) {
                            w.add(e.getKey() + " is an amount but the feed states no account currency");
                        }
                    }
                    String basis = String.valueOf(def.get("periodBasis"));
                    if ("MONTHLY".equals(basis) && (days < 28 || days > 31)) {
                        w.add(e.getKey() + " is defined MONTHLY but the period is " + days + " days");
                    } else if ("QUARTERLY".equals(basis) && (days < 89 || days > 92)) {
                        w.add(e.getKey() + " is defined QUARTERLY but the period is " + days + " days");
                    }
                }
                return w;
            }

            @Override
            public Canonical.AccountConduct map(RawAccountConductFeed raw, Provenance provenance) {
                List<Canonical.AccountConduct.Metric> metrics = new ArrayList<>();
                for (Map.Entry<String, Object> e : raw.metrics().entrySet()) {
                    String unit = String.valueOf(defs.get(e.getKey()).get("unit"));
                    metrics.add("CODE".equals(unit)
                            ? new Canonical.AccountConduct.Metric(e.getKey(), null, String.valueOf(e.getValue()), unit)
                            : new Canonical.AccountConduct.Metric(e.getKey(), number(e.getValue()), null, unit));
                }
                return new Canonical.AccountConduct(raw.counterpartyRef().trim(), raw.accountRef().trim(),
                        blank(raw.facilityRef()) ? null : raw.facilityRef().trim(),
                        blank(raw.currency()) ? null : raw.currency().trim().toUpperCase(),
                        LocalDate.parse(raw.periodStart().trim()), LocalDate.parse(raw.periodEnd().trim()),
                        blank(raw.periodLabel()) ? null : raw.periodLabel().trim(), metrics, provenance);
            }
        };
    }

    private static LocalDate date(String s, String field) {
        if (blank(s)) throw ApiException.badRequest(field + " is required (yyyy-MM-dd)");
        try {
            return LocalDate.parse(s.trim());
        } catch (DateTimeParseException e) {
            throw ApiException.badRequest(field + " '" + s + "' is not a date (yyyy-MM-dd)");
        }
    }

    static Double number(Object v) {
        if (v instanceof Number n) return n.doubleValue();
        if (v instanceof String s) {
            try {
                return Double.valueOf(s.trim());
            } catch (NumberFormatException e) {
                return null;
            }
        }
        return null;
    }

    private static boolean blank(String s) {
        return s == null || s.isBlank();
    }
}
