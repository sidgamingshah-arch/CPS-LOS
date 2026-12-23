package com.helix.risk.service;

import com.helix.common.facility.FacilityTypeResolver;
import com.helix.common.facility.IslamicCapitalSchema;
import com.helix.common.facility.IslamicContract;
import com.helix.common.web.ApiException;
import com.helix.risk.dto.CreditInputsDto;
import com.helix.risk.dto.RulePackDto;
import com.helix.risk.entity.CapitalResult;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.stereotype.Service;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;

/**
 * Theme T5: the Islamic capital treatment, applied to the engine's capital result BEFORE it is saved, and only when
 * the active {@code CAPITAL_SA} pack carries the optional {@code islamic} block ({@link IslamicCapitalSchema}).
 *
 * <ul>
 *   <li>No block, or a deal with no Islamic facility: nothing is read or changed — the result is byte-identical.</li>
 *   <li>Islamic and conventional facilities together: 409 {@code ISLAMIC_DEAL_MIXED}, nothing saved.</li>
 *   <li>A block the engine cannot read, or one naming no treatment for a contract the deal holds: 409
 *       {@code ISLAMIC_CAPITAL_NOT_CONFIGURED}, never a guessed treatment.</li>
 * </ul>
 *
 * <p>Per Islamic facility, from the engine's own exposure (after CCF), recognised collateral and counterparty weight:
 * {@code COUNTERPARTY} keeps the engine's RWA; {@code COUNTERPARTY_WITH_RESIDUAL} weights the residual value share of
 * the exposure at the residual weight with no collateral on it, and the rest at the counterparty weight with the
 * collateral recognised against that rest only; {@code EQUITY} is exposure × weight with no collateral mitigation.
 * RWA and capital are re-summed (capital = RWA × the pack's ratio); {@code trace.islamic} records each facility's
 * treatment, weights and RWA before and after. When every facility keeps the engine's figure the stored figures are
 * untouched (only the trace gains {@code islamic}). A stored capital row moves only when capital is next run.</p>
 */
@Service
public class IslamicCapitalService {

    @Autowired(required = false)
    private FacilityTypeResolver facilityTypes;

    /** One facility's slice of the engine's result. */
    private record Slice(String reference, String facilityType, IslamicContract contract, Map<String, Object> treatment,
                         double exposure, double secured, double counterpartyWeight, double rwaBefore) { }

    public void apply(String reference, CreditInputsDto in, RulePackDto capPack, CapitalResult result) {
        Map<String, Object> payload = capPack == null ? null : capPack.payload();
        if (!IslamicCapitalSchema.declares(payload) || result == null) return;

        List<CreditInputsDto.FacilityInput> facs = in.facilities() == null ? List.of() : in.facilities();
        List<String> types = new ArrayList<>();
        if (!facs.isEmpty()) {
            for (CreditInputsDto.FacilityInput f : facs) if (f.facilityType() != null && !f.facilityType().isBlank()) types.add(f.facilityType());
        } else if (in.facilityType() != null && !in.facilityType().isBlank()) {
            types.add(in.facilityType());
        }
        Map<String, IslamicContract> cls = IslamicContract.classifyStrict(facilityTypes, types);
        int islamic = 0;
        int conventional = 0;
        for (String t : types) {
            if (cls.get(t.trim()) != null) islamic++; else conventional++;
        }
        if (islamic == 0) return;
        if (conventional > 0) {
            throw ApiException.conflict("ISLAMIC_DEAL_MIXED: " + reference + " mixes Islamic and conventional facilities ("
                    + String.join(", ", types) + "). An Islamic deal is capitalised as one contract; nothing was saved");
        }
        String packName = capPack.code() + " v" + capPack.version();
        List<String> problems = IslamicCapitalSchema.problems(payload);
        if (!problems.isEmpty()) {
            throw ApiException.conflict("ISLAMIC_CAPITAL_NOT_CONFIGURED: the CAPITAL_SA pack " + packName + " carries an "
                    + "islamic block the engine cannot read (" + String.join("; ", problems) + "); nothing was saved");
        }
        Set<IslamicContract> contracts = new LinkedHashSet<>();
        for (String t : types) contracts.add(cls.get(t.trim()));
        for (IslamicContract c : contracts) {
            if (IslamicCapitalSchema.treatmentFor(payload, c) == null) {
                throw ApiException.conflict("ISLAMIC_CAPITAL_NOT_CONFIGURED: the CAPITAL_SA pack " + packName
                        + " names no capital treatment for " + c.name() + ". The bank adds it to the pack's islamic "
                        + "block (signed by two people); nothing was saved");
            }
        }

        Map<String, Object> trace = result.getTrace() == null ? new LinkedHashMap<>() : new LinkedHashMap<>(result.getTrace());
        double ratio = result.getCapitalRatio();
        boolean perFacility = trace.get("perFacility") instanceof List<?>;
        List<Map<String, Object>> rows = new ArrayList<>();
        List<Slice> slices = new ArrayList<>();
        if (perFacility) {
            for (Object o : (List<?>) trace.get("perFacility")) {
                @SuppressWarnings("unchecked")
                Map<String, Object> ft = o instanceof Map<?, ?> m ? new LinkedHashMap<>((Map<String, Object>) m) : new LinkedHashMap<>();
                rows.add(ft);
                String type = ft.get("facilityType") == null ? null : String.valueOf(ft.get("facilityType"));
                IslamicContract c = type == null ? null : cls.get(type.trim());
                if (c == null) {
                    throw ApiException.conflict("ISLAMIC_DEAL_MIXED: " + reference + " has a facility the capital engine "
                            + "could not classify as Islamic (" + type + "); nothing was saved");
                }
                slices.add(new Slice(str(ft.get("facilityReference")), type, c, IslamicCapitalSchema.treatmentFor(payload, c),
                        num(ft.get("exposureAfterCcf")), num(ft.get("securedPortion")), num(ft.get("appliedRiskWeight")),
                        num(ft.get("rwa"))));
            }
        } else {
            String type = types.get(0);
            IslamicContract c = cls.get(type.trim());
            slices.add(new Slice(facs.size() == 1 ? facs.get(0).reference() : null, type, c,
                    IslamicCapitalSchema.treatmentFor(payload, c), result.getEad(), result.getSecuredPortion(),
                    result.getAppliedRiskWeight(), result.getRwa()));
        }

        double rwaBefore = result.getRwa();
        double capitalBefore = result.getCapitalRequired();
        double totalRwa = 0;
        double totalSecured = 0;
        boolean changed = false;
        List<Map<String, Object>> islamicRows = new ArrayList<>();
        double[] securedAfter = new double[slices.size()];
        double[] rwaAfter = new double[slices.size()];
        for (int i = 0; i < slices.size(); i++) {
            Slice s = slices.get(i);
            String treatment = String.valueOf(s.treatment().get("treatment"));
            Map<String, Object> row = new LinkedHashMap<>();
            row.put("facilityReference", s.reference());
            row.put("contract", s.contract().name());
            row.put("treatment", treatment);
            row.put("exposureAfterCcf", s.exposure());
            row.put("counterpartyRiskWeight", s.counterpartyWeight());
            double rwa;
            double secured;
            switch (treatment) {
                case IslamicCapitalSchema.COUNTERPARTY_WITH_RESIDUAL -> {
                    double share = num(s.treatment().get("residualValueShare"));
                    double rw = num(s.treatment().get("residualValueRiskWeight"));
                    double residual = s.exposure() * share;
                    double rest = s.exposure() - residual;
                    secured = Math.min(rest, s.secured());
                    rwa = round((rest - secured) * s.counterpartyWeight() + residual * rw);
                    secured = round(secured);
                    row.put("residualValueShare", share);
                    row.put("residualValueRiskWeight", rw);
                    row.put("residualExposure", round(residual));
                    row.put("collateralRecognised", secured);
                    changed = true;
                }
                case IslamicCapitalSchema.EQUITY -> {
                    double rw = num(s.treatment().get("riskWeight"));
                    rwa = round(s.exposure() * rw);
                    secured = 0;
                    row.put("riskWeight", rw);
                    row.put("collateralRecognised", 0.0);
                    changed = true;
                }
                default -> {
                    rwa = s.rwaBefore();
                    secured = s.secured();
                    row.put("collateralRecognised", s.secured());
                }
            }
            row.put("rwaBefore", s.rwaBefore());
            row.put("rwaAfter", rwa);
            islamicRows.add(row);
            securedAfter[i] = secured;
            rwaAfter[i] = rwa;
            totalRwa += rwa;
            totalSecured += secured;
        }

        Map<String, Object> block = new LinkedHashMap<>();
        block.put("packCode", capPack.code());
        block.put("packVersion", capPack.version());
        block.put("contract", String.join(",", contracts.stream().map(Enum::name).toList()));
        Object blockMap = payload.get(IslamicCapitalSchema.KEY);
        if (blockMap instanceof Map<?, ?> bm) {
            if (bm.get("illustrative") != null) block.put("illustrative", bm.get("illustrative"));
            if (bm.get("basis") != null) block.put("basis", bm.get("basis"));
        }
        block.put("method", perFacility ? "PER_FACILITY" : "SINGLE_FACILITY");
        block.put("facilities", islamicRows);

        if (changed) {
            double rwa = round(totalRwa);
            double capital = round(rwa * ratio);
            double secured = round(totalSecured);
            double unsecured = round(result.getEad() - secured);
            result.setRwa(rwa);
            result.setCapitalRequired(capital);
            result.setSecuredPortion(secured);
            result.setUnsecuredPortion(unsecured);
            trace.put("rwa", rwa);
            trace.put("capitalRequired", capital);
            trace.put("securedPortion", secured);
            trace.put("unsecuredPortion", unsecured);
            if (perFacility) {
                for (int i = 0; i < rows.size(); i++) {
                    Map<String, Object> ft = rows.get(i);
                    double sec = securedAfter[i];
                    ft.put("securedPortion", sec);
                    ft.put("unsecuredPortion", round(num(ft.get("exposureAfterCcf")) - sec));
                    ft.put("rwa", rwaAfter[i]);
                    ft.put("capitalRequired", round(rwaAfter[i] * ratio));
                }
                trace.put("perFacility", rows);
            } else if (unsecured > 0) {
                // ONE facility: the result is that facility's, so its applied weight is restated as RWA / unsecured.
                double effective = Math.round((rwa / unsecured) * 1_000_000d) / 1_000_000d;
                block.put("appliedRiskWeightBefore", result.getAppliedRiskWeight());
                result.setAppliedRiskWeight(effective);
                trace.put("appliedRiskWeight", effective);
                block.put("appliedRiskWeightAfter", effective);
            }
        }
        block.put("rwaBefore", rwaBefore);
        block.put("rwaAfter", result.getRwa());
        block.put("capitalBefore", capitalBefore);
        block.put("capitalAfter", result.getCapitalRequired());
        block.put("changed", changed);
        block.put("deterministic", true);
        trace.put("islamic", block);
        result.setTrace(trace);
    }

    private static double num(Object v) {
        return v instanceof Number n ? n.doubleValue() : 0.0;
    }

    private static String str(Object v) {
        return v == null ? null : String.valueOf(v);
    }

    private static double round(double v) {
        return Math.round(v * 100.0) / 100.0;
    }
}
