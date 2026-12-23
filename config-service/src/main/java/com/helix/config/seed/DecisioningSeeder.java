package com.helix.config.seed;

import com.helix.common.policy.ReasonCodes;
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
 * BDB week 1, lane A: the governed reason lists (DECLINE_REASON / RETURN_REASON /
 * AMENDMENT_REASON), the illustrative ELIGIBILITY_POLICY per jurisdiction and the automated-decision
 * service principal. Absent-only, like {@link MasterSeeder}; runs after it so a fresh install's
 * first-install audit posture is the one MasterSeeder decided (a delivery into a populated store is
 * audited). Every seeded list is ILLUSTRATIVE until the bank supplies its own.
 */
@Component
@Order(21)
public class DecisioningSeeder implements CommandLineRunner {

    private static final Logger log = LoggerFactory.getLogger(DecisioningSeeder.class);

    private final MasterDataService masters;
    private boolean rollout;

    public DecisioningSeeder(MasterDataService masters) {
        this.masters = masters;
    }

    @Override
    public void run(String... args) {
        // MasterSeeder (order 20) has already run, so "anything present" is not the signal here:
        // a store that already held a reason list means a release roll-out (audit the delivery).
        rollout = !masters.listActive(ReasonCodes.DECLINE).isEmpty()
                || !masters.listActive(ReasonCodes.RETURN).isEmpty();

        decline("DR_ELIGIBILITY", "Eligibility criteria not met",
                "The application does not meet the eligibility criteria of the product applied for.",
                "لا يستوفي الطلب معايير الأهلية الخاصة بالمنتج المطلوب.");
        decline("DR_GRADE_BELOW_APPETITE", "Rating grade below appetite",
                "The credit assessment does not meet the bank's current risk appetite for this product.",
                "لا يتوافق التقييم الائتماني مع مستوى المخاطر الذي يقبله البنك حاليًا لهذا المنتج.");
        decline("DR_PD_ABOVE_APPETITE", "Probability of default above appetite",
                "The credit assessment does not meet the bank's current risk appetite for this product.",
                "لا يتوافق التقييم الائتماني مع مستوى المخاطر الذي يقبله البنك حاليًا لهذا المنتج.");
        decline("DR_LEVERAGE", "Leverage above policy",
                "The business's level of borrowing relative to its equity is above what the product allows.",
                "مستوى اقتراض المنشأة نسبةً إلى حقوق ملكيتها أعلى مما يسمح به المنتج.");
        decline("DR_DSCR", "Debt service cover below policy",
                "The business's cash flow does not sufficiently cover the proposed repayments.",
                "لا تغطي التدفقات النقدية للمنشأة الأقساط المقترحة بشكل كافٍ.");
        decline("DR_KYC_INCOMPLETE", "Customer due diligence incomplete",
                "The bank could not complete the customer due diligence required for this application.",
                "لم يتمكن البنك من استكمال إجراءات العناية الواجبة المطلوبة لهذا الطلب.");
        decline("DR_ADVERSE_SCREENING", "Adverse screening result",
                "The application could not be approved following the bank's mandatory checks.",
                "تعذّرت الموافقة على الطلب بعد إجراء الفحوصات الإلزامية لدى البنك.");
        decline("DR_CREDIT_POLICY", "Outside credit policy",
                "The application falls outside the bank's credit policy for this product.",
                "يقع الطلب خارج السياسة الائتمانية للبنك لهذا المنتج.");

        reason(ReasonCodes.RETURN, "RR_INCOMPLETE_DOCS", "Documents incomplete");
        reason(ReasonCodes.RETURN, "RR_SPREAD_REWORK", "Financial spread needs rework");
        reason(ReasonCodes.RETURN, "RR_STRUCTURE_CHANGE", "Deal structure to be revised");
        reason(ReasonCodes.RETURN, "RR_CLARIFICATION", "Clarification required");

        reason(ReasonCodes.AMENDMENT, "AR_CUSTOMER_REQUEST", "Customer request");
        reason(ReasonCodes.AMENDMENT, "AR_LIMIT_INCREASE", "Limit increase");
        reason(ReasonCodes.AMENDMENT, "AR_LIMIT_DECREASE", "Limit decrease");
        reason(ReasonCodes.AMENDMENT, "AR_TENOR_CHANGE", "Tenor change");
        reason(ReasonCodes.AMENDMENT, "AR_PRICING_CHANGE", "Pricing change");

        // The automated-decision engine's principal: DECLARED a service, so no person-only gate
        // (decide, sign-off, override) can ever be passed by it. The name rule already reads
        // system.* as a service; the declaration makes the directory say the same.
        seed("ACTOR_ROLE", "system.auto-decision", null, map(
                "displayName", "Automated decisioning engine",
                "roles", List.of(),
                "principalKind", "SERVICE"));

        EligibilitySeeds.seed(this::seed);
    }

    /** {@code customerTextAr}: Theme O, the illustrative Arabic customer text ({@code customerTexts.ar}). */
    private void decline(String code, String label, String customerText, String customerTextAr) {
        seed(ReasonCodes.DECLINE, code, null, map("label", label, "customerText", customerText,
                "customerTexts", map("ar", customerTextAr), "active", true, "illustrative", true));
    }

    private void reason(String type, String code, String label) {
        seed(type, code, null, map("label", label, "active", true, "illustrative", true));
    }

    void seed(String type, String key, String jurisdiction, Map<String, Object> payload) {
        try {
            masters.seedIfAbsent(type, key, jurisdiction, payload, rollout);
        } catch (RuntimeException e) {
            log.error("Could not seed shipped master {}/{} — leaving it absent", type, key, e);
        }
    }

    static Map<String, Object> map(Object... kv) {
        Map<String, Object> m = new LinkedHashMap<>();
        for (int i = 0; i < kv.length; i += 2) m.put((String) kv[i], kv[i + 1]);
        return m;
    }

    /** The seeding callback {@link EligibilitySeeds} writes through. */
    @FunctionalInterface
    interface Sink {
        void seed(String type, String key, String jurisdiction, Map<String, Object> payload);
    }
}
