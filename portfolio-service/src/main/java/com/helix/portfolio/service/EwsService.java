package com.helix.portfolio.service;

import com.helix.common.audit.AuditService;
import com.helix.common.llm.LlmClient;
import com.helix.common.llm.LlmRequest;
import com.helix.common.llm.LlmResult;
import com.helix.common.model.Enums.SignalSeverity;
import com.helix.common.notify.NotificationService;
import com.helix.common.web.ApiException;
import com.helix.portfolio.client.PortfolioUpstreamClient;
import com.helix.portfolio.client.PortfolioUpstreamClient.CovenantDto;
import com.helix.portfolio.client.PortfolioUpstreamClient.CreditInputsDto;
import com.helix.portfolio.entity.EwsSignal;
import com.helix.portfolio.entity.ExposureRecord;
import com.helix.portfolio.repo.EwsSignalRepository;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.time.Instant;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * Agentic early-warning (PRD §11/§6.5). Scans internal + external signals and
 * ranks watch candidates autonomously [A], but only flags and proposes — it
 * cannot reclassify, re-stage or change limits. Humans decide.
 */
@Service
public class EwsService {

    private final EwsSignalRepository signals;
    private final PortfolioUpstreamClient upstream;
    private final AuditService audit;
    private final NotificationService notifications;
    private final LlmClient llm;

    public EwsService(EwsSignalRepository signals, PortfolioUpstreamClient upstream, AuditService audit,
                      NotificationService notifications, LlmClient llm) {
        this.signals = signals;
        this.upstream = upstream;
        this.audit = audit;
        this.notifications = notifications;
        this.llm = llm;
    }

    @Transactional
    public List<EwsSignal> scan(ExposureRecord exp) {
        return scanRun(exp).signals();
    }

    /**
     * One scan, with what it could not evaluate: the signals (as {@link #scan} returns them) and, per ratio rule, whether
     * it was EVALUATED, NOT_EVALUATED (the ratio absent from the deal's latest credit inputs, with the reason) or
     * RULE_DISABLED.
     */
    @Transactional
    public ScanRun scanRun(ExposureRecord exp) {
        // Replace prior signals for this exposure to avoid duplicates on re-scan.
        signals.deleteAll(signals.findByApplicationReferenceOrderByScoreDesc(exp.getApplicationReference()));

        CreditInputsDto inputs = upstream.creditInputs(exp.getApplicationReference());
        List<CovenantDto> covenants = upstream.covenants(exp.getApplicationReference());
        Map<String, Double> ratios = inputs.ratios() == null ? Map.of() : inputs.ratios();
        Map<String, PortfolioUpstreamClient.EwsTriggerDto> triggers = upstream.ewsTriggers();

        List<EwsSignal> raised = new ArrayList<>();

        // 1) Covenant breaches (internal).
        for (CovenantDto cov : covenants) {
            if (!cov.active()) {
                continue;
            }
            // A metric missing from the latest ratios is NOT TESTABLE: reading it as 0.0 made every '<='
            // covenant look COMPLIANT and every '>=' covenant look BREACHED. Skip it rather than invent a
            // figure (the decision-service tracking sweep records the same case as NOT_TESTABLE).
            Double observedOrNull = ratios.get(cov.metric());
            if (observedOrNull == null) {
                continue;
            }
            double observed = observedOrNull;
            if (!satisfies(observed, cov.operator(), cov.threshold())) {
                raised.add(build(exp, "COVENANT_BREACH", mapSeverity(cov.breachSeverity()), "INTERNAL", 0.85,
                        "Covenant %s %s %.2f breached — observed %.2f (source: management accounts)"
                                .formatted(cov.metric(), cov.operator(), cov.threshold(), observed),
                        "Raise to watchlist and trigger review (human-decided)"));
            }
        }

        // 2) Leverage / coverage stress (internal) — thresholds from the EWS_TRIGGER master,
        //    built-in constants as fallback (early-warning must not go silent if config is down).
        //    U1e: a ratio that is not a figure — ABSENT from the deal's latest credit inputs, computed over no financial
        //    period, or (NET_LEVERAGE) over a zero or negative EBITDA, where StandardRatios publishes a fallback — is
        //    NOT_EVALUATED with its reason, never read as a pass. The firing rules below are the old ones exactly (an
        //    absent leverage never fires, an absent DSCR never fires), so no signal moves; where a fallback value DOES
        //    fire (no financials: DSCR's coverage convention reads 0.0, the worst band) the signal stands and the check
        //    says it was evaluated on that value. The optional EWS_TRIGGER/RATIO_DATA_GAP (shipped disabled) raises one
        //    RATIO_DATA_GAP flag for the NOT_EVALUATED ratios.
        Map<String, Double> financials = inputs.latestFinancials() == null ? Map.of() : inputs.latestFinancials();
        java.util.Set<String> undefined = com.helix.common.taxonomy.StandardRatios.undefinedKeys(financials);
        List<RatioCheck> checks = new ArrayList<>();
        var levT = triggers.get("NET_LEVERAGE");
        double levThreshold = levT != null ? levT.amberThreshold(4.0) : 4.0;
        Double netLeverage = ratios.get("NET_LEVERAGE");
        boolean levOn = levT == null || levT.enabled();
        boolean levFires = levOn && netLeverage != null && netLeverage > levThreshold;
        checks.add(RatioCheck.of("NET_LEVERAGE", levOn, netLeverage, ">", levThreshold, levFires,
                notAFigure(netLeverage, inputs.ratios() == null, financials, undefined.contains("NET_LEVERAGE"),
                        "its denominator EBITDA is zero or negative, so the published value is a fallback, not a figure")));
        if (levFires) {
            raised.add(build(exp, "LEVERAGE_SPIKE", SignalSeverity.MEDIUM, "INTERNAL",
                    Math.min(0.5 + (netLeverage - levThreshold) / 10.0, 0.9),
                    "Net leverage %.1fx above %.1fx watch level".formatted(netLeverage, levThreshold),
                    "Refresh financials; assess for watchlist"));
        }
        var dscrT = triggers.get("DSCR");
        double dscrThreshold = dscrT != null ? dscrT.amberThreshold(1.1) : 1.1;
        Double dscr = ratios.get("DSCR");
        boolean dscrOn = dscrT == null || dscrT.enabled();
        boolean dscrFires = dscrOn && dscr != null && dscr < dscrThreshold;
        // DSCR's ~0-denominator value is a documented coverage CONVENTION (StandardRatios.coverage), not a fallback,
        // so only an absent ratio or no financial period makes it not a figure.
        checks.add(RatioCheck.of("DSCR", dscrOn, dscr, "<", dscrThreshold, dscrFires,
                notAFigure(dscr, inputs.ratios() == null, financials, false, null)));
        if (dscrFires) {
            raised.add(build(exp, "DSCR_PRESSURE", SignalSeverity.HIGH, "INTERNAL", 0.8,
                    "DSCR %.2f below %.2fx — debt-service pressure".formatted(dscr, dscrThreshold),
                    "Engage RM; consider review trigger"));
        }
        List<RatioCheck> gaps = checks.stream().filter(c -> NOT_EVALUATED.equals(c.state())).toList();
        var gapT = triggers.get(RATIO_DATA_GAP);
        if (gapT != null && gapT.enabled() && !gaps.isEmpty()) {
            raised.add(build(exp, RATIO_DATA_GAP, SignalSeverity.MEDIUM, "INTERNAL", 0.5,
                    "Early-warning ratio(s) not evaluated: %s (EWS_TRIGGER %s)".formatted(
                            com.helix.common.web.HumanText.list(gaps.stream().map(c -> c.ratio() + " — " + c.reason()).toList()),
                            RATIO_DATA_GAP),
                    "Obtain the missing financials so the early-warning ratios can be evaluated"));
        }

        // 3) Delinquency (internal/conduct) — watch/severe DPD cutpoints from the EWS_TRIGGER master.
        var dpdT = triggers.get("DPD");
        int dpdWatch = dpdT != null ? (int) dpdT.amberThreshold(30) : 30;
        int dpdSevere = dpdT != null ? (int) dpdT.redThreshold(90) : 90;
        int dpd = exp.getDaysPastDue();
        if ((dpdT == null || dpdT.enabled()) && dpd >= dpdWatch) {
            boolean severe = dpd >= dpdSevere;
            SignalSeverity sev = severe ? SignalSeverity.SEVERE : SignalSeverity.HIGH;
            raised.add(build(exp, "DAYS_PAST_DUE", sev, "INTERNAL", severe ? 0.95 : 0.7,
                    "%d days past due".formatted(dpd),
                    "Candidate for stage migration — staging is human-decided, not auto-applied"));
        }

        // 4) Weak grade (external/rating drift proxy).
        if (List.of("CCC", "CC", "C", "D").contains(exp.getFinalGrade())) {
            raised.add(build(exp, "SUB_INVESTMENT_GRADE", SignalSeverity.HIGH, "EXTERNAL", 0.72,
                    "Current grade %s is deep sub-investment grade".formatted(exp.getFinalGrade()),
                    "Watchlist candidate; review remediation options"));
        }

        // 5) Account conduct (internal / core-banking, roadmap D2): every EWS_TRIGGER record that names a governed
        //    ACCOUNT_CONDUCT_METRIC is evaluated on each of the obligor's accounts' LATEST delivered period; the worst
        //    account per trigger raises one signal (red HIGH, amber MEDIUM). No delivered value: no signal — a
        //    missing metric is never read as a clean (or a breaching) zero. Flags only, like every rule above.
        if (conduct != null && exp.getCounterpartyRef() != null) {
            raised.addAll(conductSignals(exp));
        }

        // Optional advisory LLM narrative: when a bank has configured an external model, it redrafts each
        // signal's rationale as a richer context summary grounded in the SAME deterministic facts (type,
        // severity, source, score, deterministic rationale, proposed action). It only rewrites the advisory
        // rationale TEXT — the deterministic trigger, severity, score and proposed action are untouched, and
        // staging / reclassification stay human-decided. Provider 'none' (default) → no external call, the
        // deterministic rationale is byte-identical to today.
        boolean llmDrafted = false;
        String llmModel = null;
        for (EwsSignal s : raised) {
            LlmNarrative d = llmEwsNarrative(exp, s);
            if (d != null) {
                s.setRationale(d.text());
                llmDrafted = true;
                llmModel = d.model();
            }
        }

        List<EwsSignal> saved = signals.saveAll(raised);
        Map<String, Object> detail;
        if (llmDrafted) {
            detail = new LinkedHashMap<>();
            detail.put("signalCount", saved.size());
            detail.put("llmDrafted", true);
            detail.put("llmModel", llmModel);
        } else {
            detail = Map.of("signalCount", saved.size());
        }
        if (!gaps.isEmpty()) {
            // U1e: the ratios this scan could not evaluate, on the scan's own trail event. Added only when there is one,
            // so a scan with every ratio present is stamped exactly as before.
            detail = new LinkedHashMap<>(detail);
            List<Map<String, Object>> ne = new ArrayList<>();
            for (RatioCheck c : gaps) ne.add(Map.of("ratio", c.ratio(), "state", c.state(), "reason", c.reason()));
            detail.put("ratiosNotEvaluated", ne);
        }
        // ATTRIBUTION: two-branch. Which signals fire, their type, severity, score and proposed
        // action are all decided by the deterministic rules above against the EWS_TRIGGER master;
        // a configured model only REWRITES each signal's rationale prose. `llmDrafted` is this
        // run's own observation (set true only when llmEwsNarrative returned a narrative for at
        // least one signal), so a scan on the shipped `provider: none` default — which is every
        // scan in the regression and the demo — is stamped SYSTEM/engine, not AI.
        audit.advisory(llmDrafted, "ews-agent", "EWS_SCAN", "Application", exp.getApplicationReference(),
                "Scan raised %d signal(s); flags only — no autonomous reclassification".formatted(saved.size()),
                detail);
        // A SEVERE/HIGH signal is worth notifying the desk about — deterministic, SYSTEM-actor
        // (the notification is not an AI decision; the advisory EWS flag it reports is unchanged).
        for (EwsSignal s : saved) {
            if (!"SEVERE".equals(s.getSeverity()) && !"HIGH".equals(s.getSeverity())) continue;
            try {
                notifications.enqueue(new NotificationService.Enqueue("EWS_BREACH", "EWS_BREACH",
                        "Application", exp.getApplicationReference(),
                        "ews:" + exp.getApplicationReference() + ":" + s.getSignalType(), exp.getJurisdiction(),
                        Map.of("borrower", exp.getCounterpartyName() == null ? exp.getApplicationReference()
                                : exp.getCounterpartyName(), "reference", exp.getApplicationReference(),
                                "signalType", s.getSignalType(), "severity", s.getSeverity(),
                                "rationale", s.getRationale() == null ? "" : s.getRationale()), null), "ews.agent");
            } catch (Exception e) {
                // notification failures never break the scan
            }
        }
        return new ScanRun(exp.getApplicationReference(), exp.getCounterpartyRef(), saved, checks);
    }

    static final String RATIO_DATA_GAP = "RATIO_DATA_GAP";
    static final String EVALUATED = "EVALUATED";
    static final String NOT_EVALUATED = "NOT_EVALUATED";
    static final String RULE_DISABLED = "RULE_DISABLED";

    /** One scan's result: its signals and the state of every ratio rule. */
    public record ScanRun(String applicationReference, String counterpartyRef, List<EwsSignal> signals,
                          List<RatioCheck> ratioChecks) {
    }

    /**
     * A ratio rule's state on one scan: EVALUATED (compared against its threshold), NOT_EVALUATED (the ratio is not a
     * figure — absent, over no financial period, or a fallback — and the rule did not fire on it: never a pass), or
     * RULE_DISABLED (its EWS_TRIGGER is disabled). {@code observed} is the value the credit inputs carry (null when
     * absent); {@code reason} says why it is not a figure.
     */
    public record RatioCheck(String ratio, String state, Double observed, String operator, double threshold,
                             String reason) {
        static RatioCheck of(String ratio, boolean ruleOn, Double observed, String op, double threshold, boolean fired,
                             String notAFigure) {
            if (!ruleOn) {
                return new RatioCheck(ratio, RULE_DISABLED, observed, op, threshold,
                        "the EWS_TRIGGER " + ratio + " rule is disabled");
            }
            if (notAFigure == null) return new RatioCheck(ratio, EVALUATED, observed, op, threshold, null);
            if (fired) {
                // the old rule fired on the value the inputs carry: the signal stands, and the check says what it read
                return new RatioCheck(ratio, EVALUATED, observed, op, threshold,
                        "evaluated on the value the credit inputs carry, although " + notAFigure);
            }
            return new RatioCheck(ratio, NOT_EVALUATED, observed, op, threshold, notAFigure);
        }
    }

    /** Why a ratio is not a figure on this scan, or null when it is one. */
    private static String notAFigure(Double observed, boolean noRatios, Map<String, Double> financials,
                                     boolean fallback, String fallbackReason) {
        if (noRatios) return "the deal's latest credit inputs state no ratios";
        if (observed == null) return "it is not in the deal's latest credit inputs";
        if (financials.isEmpty()) return "the deal holds no financial period, so the ratio is computed over nothing";
        if (fallback) return fallbackReason;
        return null;
    }

    @Transactional(readOnly = true)
    public List<EwsSignal> watchlist() {
        return signals.findByStatusOrderByScoreDesc("OPEN");
    }

    @Transactional(readOnly = true)
    public List<EwsSignal> forApplication(String reference) {
        return signals.findByApplicationReferenceOrderByScoreDesc(reference);
    }

    @Transactional
    public EwsSignal disposition(Long id, String status, String actor) {
        EwsSignal s = signals.findById(id).orElseThrow(() -> ApiException.notFound("No signal: " + id));
        String target = status.toUpperCase();
        if (!List.of("REVIEWED", "DISMISSED", "OPEN").contains(target)) {
            throw ApiException.badRequest("status must be REVIEWED, DISMISSED or OPEN");
        }
        s.setStatus(target);
        s.setReviewedBy(actor);
        s.setReviewedAt(Instant.now());
        audit.human(actor, "EWS_SIGNAL_DISPOSITIONED", "Application", s.getApplicationReference(),
                "Signal %s (%s) marked %s".formatted(s.getSignalType(), s.getSeverity(), target),
                Map.of("signalType", s.getSignalType(), "status", target));
        return signals.save(s);
    }

    /** The core-banking account-conduct feed (roadmap D2); absent in a slice without it (no conduct rule runs). */
    @org.springframework.beans.factory.annotation.Autowired(required = false)
    private AccountConductService conduct;

    private List<EwsSignal> conductSignals(ExposureRecord exp) {
        List<EwsSignal> out = new ArrayList<>();
        List<PortfolioUpstreamClient.ConductTriggerDto> triggers = upstream.conductTriggers();
        if (triggers.isEmpty()) return out;
        Map<String, Map<String, com.helix.portfolio.entity.AccountConductValue>> latest =
                conduct.latestFor(exp.getCounterpartyRef());
        if (latest.isEmpty()) return out;
        for (PortfolioUpstreamClient.ConductTriggerDto t : triggers) {
            if (!t.enabled()) continue;
            com.helix.portfolio.entity.AccountConductValue worst = null;
            int worstBand = 0;   // 0 none, 1 amber, 2 red
            for (Map<String, com.helix.portfolio.entity.AccountConductValue> byMetric : latest.values()) {
                com.helix.portfolio.entity.AccountConductValue v = byMetric.get(t.metric());
                if (v == null) continue;
                int band = band(t, v);
                if (band > worstBand || (band == worstBand && band > 0 && worse(v, worst))) {
                    worstBand = band;
                    worst = v;
                }
            }
            if (worst == null || worstBand == 0) continue;
            boolean red = worstBand == 2;
            String shown = worst.getCodeValue() != null ? worst.getCodeValue()
                    : stripZero(worst.getNumericValue()) + unitSuffix(worst);
            String bounds = !t.amberCodes().isEmpty() || !t.redCodes().isEmpty()
                    ? "amber " + com.helix.common.web.HumanText.list(t.amberCodes()) + ", red "
                            + com.helix.common.web.HumanText.list(t.redCodes())
                    : "amber " + (t.amber() == null ? "not set" : t.amberOp() + stripZero(t.amber()))
                            + ", red " + (t.red() == null ? "not set" : t.redOp() + stripZero(t.red()));
            out.add(build(exp, "CONDUCT_" + t.metric(), red ? SignalSeverity.HIGH : SignalSeverity.MEDIUM,
                    "CORE_BANKING", red ? 0.8 : 0.6,
                    "Account conduct %s = %s on account %s for %s..%s (EWS_TRIGGER %s: %s; core-banking delivery %s)"
                            .formatted(t.metric(), shown, worst.getAccountRef(), worst.getPeriodStart(),
                                    worst.getPeriodEnd(), t.key(), bounds, worst.getIngestionKey()),
                    "Review the account's conduct with the RM; any watchlist or review decision is human-decided"));
        }
        return out;
    }

    private static int band(PortfolioUpstreamClient.ConductTriggerDto t, com.helix.portfolio.entity.AccountConductValue v) {
        if (v.getCodeValue() != null) {
            if (t.redCodes().contains(v.getCodeValue())) return 2;
            if (t.amberCodes().contains(v.getCodeValue())) return 1;
            return 0;
        }
        Double x = v.getNumericValue();
        if (x == null) return 0;
        if (t.red() != null && conductSatisfies(x, t.redOp(), t.red())) return 2;
        if (t.amber() != null && conductSatisfies(x, t.amberOp(), t.amber())) return 1;
        return 0;
    }

    private static boolean worse(com.helix.portfolio.entity.AccountConductValue v,
                                 com.helix.portfolio.entity.AccountConductValue than) {
        if (than == null) return true;
        if (v.getNumericValue() != null && than.getNumericValue() != null) {
            return v.getNumericValue() > than.getNumericValue();
        }
        return false;
    }

    private static boolean conductSatisfies(double observed, String op, double bound) {
        return switch (op == null ? ">=" : op) {
            case ">" -> observed > bound;
            case "<" -> observed < bound;
            case "<=" -> observed <= bound;
            default -> observed >= bound;
        };
    }

    private static String stripZero(Double d) {
        if (d == null) return "not stated";
        return d == Math.rint(d) ? String.valueOf(d.longValue()) : String.valueOf(d);
    }

    private static String unitSuffix(com.helix.portfolio.entity.AccountConductValue v) {
        return switch (v.getUnit()) {
            case "PERCENT" -> "%";
            case "DAYS" -> " day(s)";
            case "AMOUNT" -> v.getCurrency() == null ? "" : " " + v.getCurrency();
            default -> "";
        };
    }

    private EwsSignal build(ExposureRecord exp, String type, SignalSeverity severity, String source,
                            double score, String rationale, String proposedAction) {
        EwsSignal s = new EwsSignal();
        s.setApplicationReference(exp.getApplicationReference());
        s.setCounterpartyRef(exp.getCounterpartyRef());
        s.setCounterpartyName(exp.getCounterpartyName());
        s.setSignalType(type);
        s.setSeverity(severity.name());
        s.setSource(source);
        s.setScore(Math.round(score * 1000.0) / 1000.0);
        s.setRationale(rationale);
        s.setProposedAction(proposedAction);
        return s;
    }

    private SignalSeverity mapSeverity(String breachSeverity) {
        return switch (breachSeverity == null ? "" : breachSeverity.toUpperCase()) {
            case "CRITICAL" -> SignalSeverity.SEVERE;
            case "MAJOR" -> SignalSeverity.HIGH;
            default -> SignalSeverity.MEDIUM;
        };
    }

    private boolean satisfies(double observed, String operator, double threshold) {
        return switch (operator) {
            case ">=" -> observed >= threshold;
            case ">" -> observed > threshold;
            case "<=" -> observed <= threshold;
            case "<" -> observed < threshold;
            case "==" -> Math.abs(observed - threshold) < 1e-9;
            default -> true;
        };
    }

    // --------------------------------------------------- advisory LLM narrative (fail-soft)

    /**
     * Advisory early-warning narrative grounded in the deterministic signal facts. Prose only — reuses the
     * supplied type / severity / score / threshold figures verbatim and never changes them; these remain
     * flags only, with staging and remediation human-decided. Returns {@code null} when not configured /
     * failed / empty so the caller keeps the deterministic rationale.
     */
    private LlmNarrative llmEwsNarrative(ExposureRecord exp, EwsSignal s) {
        String borrower = exp.getCounterpartyName() == null ? exp.getApplicationReference() : exp.getCounterpartyName();
        String system = "You are drafting an ADVISORY, non-binding early-warning signal narrative for a "
                + "wholesale-credit exposure. capability=ews-narrative. Write a short context summary of the signal "
                + "using ONLY the facts provided — the signal type, severity, source, score, the deterministic "
                + "rationale and the proposed action. Reuse every figure and threshold verbatim; never invent or "
                + "change any value. These are flags only: staging, reclassification and limit changes are "
                + "human-decided. Reply with 1-3 sentences of plain prose.";
        String user = "Borrower: " + borrower + "\nDeal: " + s.getApplicationReference()
                + "\nSignal type: " + s.getSignalType() + "\nSeverity: " + s.getSeverity()
                + "\nSource: " + s.getSource() + "\nScore (0-1): " + s.getScore()
                + "\nDeterministic rationale (source of truth): " + s.getRationale()
                + "\nProposed action: " + s.getProposedAction();
        LlmResult r = safeComplete(LlmRequest.of("ews-narrative", system, user, s.getApplicationReference()));
        return r.usable() ? new LlmNarrative(r.text().strip(), r.model()) : null;
    }

    private LlmResult safeComplete(LlmRequest req) {
        try {
            LlmResult r = llm.complete(req);
            return r == null ? LlmResult.notConfigured() : r;
        } catch (Exception e) {
            return LlmResult.failed(e.getMessage());
        }
    }

    /** An advisory LLM-drafted narrative plus the model that produced it. */
    private record LlmNarrative(String text, String model) {
    }
}
