package com.helix.common.ingest.wire;

import com.helix.common.ingest.ExternalDataDomains;

import java.math.BigDecimal;
import java.util.List;
import java.util.Map;

/**
 * {@code SYNTH_CONSUMER_BUREAU_WIRE_1}: a SYNTHETIC consumer credit-bureau wire shape for the configured, person-only
 * {@code IN_CONSUMER_BUREAU} domain (U4 lane e). Invented field names — no licensed schema. Envelope:
 * {@link SyntheticWire}. Sends and requires {@code panNumber} only: never a name, never a date of birth.
 *
 * <pre>
 * body.rpt {fs (file status code, required), sc {v (score), min?, max?}, enq12, odAcc, odAmt, ccy}
 * fs: S SCORED · N NO_HISTORY   (a NO_HISTORY file stating a score is unusable; a score outside stated bounds too)
 * </pre>
 * The canonical {@code data} is {@code {report {fileStatus, score?, enquiriesLast12m?, overdueAccounts?, overdueAmount?,
 * overdueCurrency?}}}: the six paths {@link #emits()} names. Nothing else in the wire body (a name, an address, a lender
 * list) is copied: it reaches only the evidence bytes. The score bounds are checked, never landed.
 */
final class SyntheticConsumerBureauWire extends SyntheticWire {

    static final Map<String, String> FILE_STATUS = Map.of("S", "SCORED", "N", "NO_HISTORY");

    @Override
    public String code() {
        return "SYNTH_CONSUMER_BUREAU_WIRE_1";
    }

    @Override
    public String domain() {
        return "IN_CONSUMER_BUREAU";
    }

    @Override
    public String connector() {
        return ExternalDataDomains.FACTS;
    }

    @Override
    public List<String> emits() {
        return keys("report.fileStatus", "report.score", "report.enquiriesLast12m", "report.overdueAccounts",
                "report.overdueAmount", "report.overdueCurrency");
    }

    @Override
    public List<String> sends() {
        return keys("panNumber");
    }

    @Override
    public List<String> requiresOneOf() {
        return keys("panNumber");
    }

    @Override
    Map<String, Object> data(Map<String, Object> body) {
        Map<String, Object> rpt = f.obj(body, "body", "rpt", true);
        String fs = f.code(rpt, "body.rpt", "fs", FILE_STATUS, true);
        Map<String, Object> sc = f.obj(rpt, "body.rpt", "sc", false);
        BigDecimal score = f.amount(sc, "body.rpt.sc", "v", false);
        if ("NO_HISTORY".equals(fs) && score != null) {
            throw f.bad("body.rpt.sc.v", "is stated on a NO_HISTORY file; a file with no history has no score");
        }
        if ("SCORED".equals(fs) && score == null) throw f.bad("body.rpt.sc.v", "is required on a SCORED file");
        if (score != null) {
            BigDecimal min = f.amount(sc, "body.rpt.sc", "min", false);
            BigDecimal max = f.amount(sc, "body.rpt.sc", "max", false);
            if ((min != null && score.compareTo(min) < 0) || (max != null && score.compareTo(max) > 0)) {
                throw f.bad("body.rpt.sc.v", "lies outside the score bounds the answer states");
            }
        }
        BigDecimal od = f.amount(rpt, "body.rpt", "odAmt", false);
        String ccy = f.currency(rpt, "body.rpt", "ccy", false);
        if (od != null && ccy == null) throw f.bad("body.rpt.ccy", "is required with an overdue amount");
        Map<String, Object> report = compact("fileStatus", fs, "score", score,
                "enquiriesLast12m", f.whole(rpt, "body.rpt", "enq12", false),
                "overdueAccounts", f.whole(rpt, "body.rpt", "odAcc", false), "overdueAmount", od,
                "overdueCurrency", od == null ? null : ccy);
        return compact("report", report);
    }
}
