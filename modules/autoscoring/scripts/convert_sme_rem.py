"""Convert the SME Manufacturing REM into a model config this engine can rate.

WHY A SCRIPT AND NOT A HAND-EDITED FILE. The source is a methodology document
turned into JSON by someone else's generator, and the conversion involves
choices -- which grade band is exclusive, what a multiplier multiplies, how a
project rating combines with a company rating. A script makes every one of those
choices reviewable in one place and re-runnable when the REM moves. Anything
this script INVENTS is listed in `_assumptions`, in the file it writes.

WHAT IT DOES NOT DO. The REM's financial parameters are defined over adjusted
figures -- Operating PBITDA, Adjusted Capital Employed, Cash Accruals -- from
Annexure 1, which is not in hand, and over 3-year 3:2:1 weighted averages the
ratio layer does not compute. Those parameters are therefore ANALYST-scored
here: the analyst reads the spread and picks the band. Inventing definitions for
"Adjusted Tangible Net Worth" would be inventing methodology.
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# The intents a parameter may declare are the ones with query templates. Read
# from the source of truth rather than restated here, so a template renamed in
# research/queries.py fails this script instead of writing a config the loader
# will reject.
from research.queries import INDUSTRY_INTENTS, TEMPLATES as SEARCH_TEMPLATES

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "config", "models", "sme_manufacturing_v1.json")

# Every sub-parameter set in the REM carries these four weights, in this order.
# Asserted rather than assumed: if a future REM breaks the pattern the assert
# fires instead of the weights silently drifting from the document.
SUB_WEIGHTS = (0.3, 0.25, 0.25, 0.2)


def subs(*triples):
    """(code, name, measurement) x4 -> the REM's four weighted dimensions."""
    assert len(triples) == 4, "the REM states four dimensions per parameter"
    return [{"code": c, "name": n, "weight": w, "measurement": m}
            for (c, n, m), w in zip(triples, SUB_WEIGHTS)]


def options(*pairs):
    """(score, statement) -> answer options.

    OPTION CODES ARE MINTED HERE. The REM keys its options by score alone, and
    nothing downstream can reference a score: every analyst decision, every eval
    label and every shadow-run comparison is keyed on an option code.

    Codes run O1..On BEST FIRST, and the list is sorted to make that true. The
    REM writes some parameters best-first and others worst-first, so preserving
    document order would make O1 the best option on one parameter and the worst
    on the next -- and `escalate_if_option_in: ["O5", "O6"]` would then mean
    two different things depending on which parameter it was written for.
    """
    ordered = sorted(pairs, key=lambda pair: -float(pair[0]))
    return [{"code": "O%d" % (i + 1), "score": float(score),
             "description": statement}
            for i, (score, statement) in enumerate(ordered)]


def bands(*pairs):
    """(max_exclusive, option_code) in ascending order, last one open."""
    return [{"max_exclusive": top, "option_code": code} for top, code in pairs]


# ── tier-3 rating guidance, authored ─────────────────────────────────────────
# WHY THIS EXISTS. The REM supplied NO rating guidance: 51 of the 69 live
# parameters had an empty field and the prompt rendered "Rating guidance:
# (not supplied)". The model was therefore given a one-line definition and a
# terse list of the REM's own value statements and asked to pick one. That is
# enough to get AN answer and not enough to get a credit-appropriate one --
# the hard part of every parameter here is discriminating BETWEEN ADJACENT
# BANDS, and nothing in the prompt said how.
#
# Each entry is written to do four things:
#   1. Say what the parameter is actually asking, and what it is NOT -- the
#      commonest failure on this scorecard is answering the paired parameter
#      (IR_COMPETITION vs BR_COMP_ADV, IR_ENVIRONMENT vs BR_ENV_RISK,
#      IR_OPERATING_CYCLE vs FR_WC_TREND_MULT, MR_EXPERIENCE vs
#      MR_CONSTITUTION).
#   2. Name the evidence that discriminates, specifically enough to look for.
#   3. Walk the bands where their ORDER is not monotonic -- and on this
#      scorecard it often is not: BR_TECHNOLOGY ranks "advanced but unproven"
#      below "acceptable", IR_LIFECYCLE ranks mature-with-differentiation
#      above high growth, BR_SUPPLIER_POWER runs opposite to a concentration
#      measure, PN_ECON ranks an improving loss-maker above a deteriorating
#      profit-maker, and three ratios put NEGATIVE values in the WORST band
#      alongside the largest positive ones.
#   4. State when to DECLINE. Declining is a first-class answer here, and
#      guidance that only explains how to score teaches the model to reach.
#
# ASSUMPTION. This is authored credit practice, not quoted methodology -- the
# REM supplied none. It is recorded as an assumption needing the methodology
# owner's sign-off, and it is tier-3 text, so it is editable from the
# Parameters workbook without a code change.

GUIDANCE_1 = {
# ── industry risk: about the SECTOR, never this borrower ────────────────────
"IR_GOV_POLICY":
 "Judge the POLICY REGIME FOR THE INDUSTRY, not this borrower's handling of "
 "it. Read for: duty structure and recent changes, GST rate and input-credit "
 "treatment, PLI or export incentives, subsidy withdrawal, licensing or "
 "capacity restrictions, MSME-specific reservations, and any pending "
 "legislation with a stated effective date. Discriminate on DIRECTION and "
 "CERTAINTY together: O1/O2 need a favourable measure already notified and "
 "expected to hold, O3 is the correct answer for a regime that is stable and "
 "unremarkable, and O4-O6 escalate with the size of the margin at risk and "
 "how near-term the change is. A favourable announcement with no notified "
 "date is not O1 -- it is O3 with the announcement noted. Do not read a "
 "government tender win, a subsidy the borrower received, or an official's "
 "speech as the policy regime. Decline when the only evidence is older than "
 "the lookback window or describes a different sub-sector.",

"IR_TECH_CHANGE":
 "The question is how exposed the INDUSTRY's production process and product "
 "are to being displaced, not whether this borrower's plant is modern -- that "
 "is BR_TECHNOLOGY. Read for: a substitute process at materially lower cost, "
 "a regulatory mandate that obsoletes existing equipment (emission norms, "
 "efficiency standards), import of cheaper technology, and the typical "
 "reinvestment cycle. Discriminate on how soon incumbent assets lose "
 "economic value: O1/O2 where the process has been stable for a decade and "
 "no credible substitute is visible, O3 where change is continuous but "
 "incremental and affordable, O4-O6 where a named substitute or mandate "
 "would strand current assets, scaling with proximity and with the capex "
 "needed to respond. High capex intensity plus a live substitute is the worst "
 "case. Do not treat ordinary product refresh or digitisation of "
 "back-office as technology risk.",

"IR_OPERATING_CYCLE":
 "The REM bands the INDUSTRY's typical cycle, not this borrower's working "
 "capital -- a borrower whose own cycle differs is captured through the "
 "financial parameters and FR_WC_TREND_MULT, not here. Use the industry "
 "norm for raw-material holding plus work-in-process plus finished goods "
 "plus receivable days, net of ordinary creditor terms, from an industry "
 "report or the appraisal note's sector section. Band the months figure "
 "directly; the bands are arithmetic, so the judgement is which figure is "
 "the industry's, not which band it falls in. State the figure you banded in "
 "the rationale. Decline if no source gives an industry cycle -- do not "
 "substitute the borrower's own.",

"IR_DEMAND_SUPPLY":
 "Assess the gap between INDUSTRY demand and installed plus announced "
 "capacity over the next two to three years. Read for: capacity additions "
 "already commissioned or under construction, import penetration, export "
 "demand, and any structural demand shift. Discriminate on the SIGN and the "
 "DURABILITY of the gap: O1/O2 need demand running ahead of capacity with no "
 "large additions landing, O3 is the honest answer for balance or slight "
 "oversupply, O4-O6 escalate as announced capacity exceeds credible demand "
 "growth, ending at a product in structural decline. Announced capacity "
 "counts even before commissioning -- the price effect arrives with the "
 "announcement. Current high utilisation across the industry is evidence of "
 "a tight gap; one borrower's full order book is not.",

"IR_COMPETITION":
 "Market STRUCTURE and BARRIERS TO ENTRY for the industry. Read for: number "
 "of players and concentration, minimum economic scale, capital cost of "
 "entry, licences or approvals, distribution or brand lock-in, and switching "
 "costs. Discriminate on how easily a new entrant could take share: O1/O2 "
 "need a real barrier -- capital intensity, a licence, a technology or a "
 "distribution moat; O3 is fragmented with moderate barriers, which is where "
 "most manufacturing SMEs' industries sit; O4-O6 escalate as processes are "
 "replicable and capital needs fall, ending where price is the only "
 "competitive variable. This is the INDUSTRY's structure. The borrower's own "
 "standing within it is BR_COMP_ADV, and answering both from the same "
 "sentence is the commonest error on this pair.",

"IR_ENVIRONMENT":
 "How exposed the INDUSTRY is to environmental regulation and action -- the "
 "regime, not this borrower's compliance, which is BR_ENV_RISK. Read for: "
 "the sector's pollution category (red/orange/green), consent-to-operate "
 "requirements, effluent and emission norms and recent tightening, "
 "cluster-level closure orders, and water dependence in a stressed basin. "
 "Discriminate on the likelihood and cost of forced change: O1/O2 for "
 "categories with little regulatory attention, O3 for routine consents, "
 "O4-O6 as the sector attracts closure orders or capex-heavy mandates. A "
 "red-category sector is at best O4 on the regime alone, whatever the "
 "individual borrower has installed.",

"IR_LIFECYCLE":
 "Where the INDUSTRY sits on its life cycle, judged on sector volume and "
 "price trend over three to five years plus the forward view. Read for: "
 "sector growth rate against nominal GDP, whether growth comes from new "
 "users or from share shifts, channel and geography expansion, and any "
 "substitute taking volume. Note the band order is not monotonic in growth: "
 "O1 is MATURE WITH DIFFERENTIATION and ranks above pure high growth, "
 "because a mature differentiated industry has defensible margins while "
 "early growth carries execution and funding risk. So a fast-growing but "
 "undifferentiated commodity sector is O2/O3, not O1. O5 is introductory and "
 "O6 is declining. Do not read the borrower's own growth as the sector's.",

# ── business risk: about THIS borrower ──────────────────────────────────────
"BR_COMP_ADV":
 "THIS borrower's position and how durable it is -- not the industry's "
 "structure, which is IR_COMPETITION. Read for: named rank or share, "
 "certifications or approvals that gatekeep supply (OEM approval, BIS, "
 "pharmacopoeia, aerospace/automotive quality standards), patents or "
 "proprietary process, switching cost for its customers, and evidence of "
 "price premium or cost pass-through. The four dimensions supplied -- market "
 "position, differentiation, substitutes, pricing power -- are how to reason, "
 "not a sum to compute. Discriminate on REPLICABILITY: O1 needs a genuine "
 "monopoly or a differentiated premium offering; O2 market leadership with "
 "limited alternatives; O3 a defensible niche a competitor would find hard "
 "to replicate; O4-O6 as the offering becomes a commodity and price "
 "competition sets the margin. Long tenure with one customer is not an "
 "advantage by itself -- it is concentration unless something makes the "
 "borrower hard to replace. Self-described leadership in the borrower's own "
 "material is a claim; look for third-party corroboration before O1/O2.",

"BR_CUSTOMER_CONC":
 "Dependency risk from the customer base. The scale is DEPENDENCY, so it "
 "runs from diversified to single-customer. Read for: revenue share of the "
 "top one, five and ten customers, contract tenure and whether contracts are "
 "firm or rate-only, customer tenure with the borrower, and receivable "
 "concentration, which often reveals dependency the revenue split hides. "
 "Discriminate on what the loss of the largest customer would do: O1 needs "
 "minimal dependency AND longstanding reputed customers; O2/O3 a broad base "
 "with contracts of real tenure; O4 a small base held by a few "
 "relationships; O5 is the explicit test of top five at or above 70 per cent; "
 "O6 single-customer dependence with no medium-term contract. A captive "
 "relationship with a strong parent-group customer is still concentration; "
 "any offsetting comfort belongs in the parent-support parameters. Where the "
 "customer split is not disclosed, decline rather than infer it from the "
 "receivable ageing alone.",

"BR_CUSTOMER_QUALITY":
 "The CREDIT QUALITY of the buyers, which is what determines whether "
 "receivables convert -- distinct from how concentrated they are. The bands "
 "are explicit about the share of major buyers that are large and reputed, "
 "so identify the buyers, establish size and standing (listed, rated, "
 "multinational, PSU, or a known mid-market name), and compute the share of "
 "revenue they represent. Match the band to the share and the standing "
 "together: O1 is 80 per cent of major buyers large and reputed, O2 the same "
 "at 50 per cent, O3 80 per cent midsized, O4 at least 20 per cent reputed, "
 "O5 none renowned. Government and PSU buyers are usually strong credits but "
 "slow payers -- that is a working-capital point for the financial "
 "parameters, not a downgrade here. Decline when the buyers are not named "
 "anywhere in the evidence; 'reputed clients' without names is not evidence.",
}

GUIDANCE_2 = {
"BR_REVENUE_STABILITY":
 "Banded from net sales across three years, and BOTH the trend and the "
 "consistency matter. Compute the year-on-year change for each year and the "
 "CAGR. The bands require the growth to hold in EACH year, not on average: a "
 "10 per cent CAGR carried by one exceptional year with a collapse in another "
 "is O5 high fluctuation, not O1. O4 is genuine stability within plus or "
 "minus 2 per cent, which for a manufacturer is a real answer and not a "
 "failure to grow. Strip one-off items before judging: a large trading sale, "
 "scrap, insurance receipt or an excise/GST presentation change can "
 "manufacture growth that is not there. Where the three years are not on a "
 "consistent basis -- a merger, a demerger, a change in revenue recognition "
 "-- say so and band on the comparable series if one exists, otherwise "
 "decline. State the three figures and the CAGR you used.",

"BR_KEY_FACTOR":
 "The ONE input this borrower's process cannot run without -- identify it "
 "before answering, and name it in the rationale. For most manufacturing it "
 "is a specific raw material, power, water, or a skilled trade. Read for: "
 "source concentration and whether it is domestic or imported, substitutability, "
 "any allocation or quota regime, current and expected availability, and "
 "evidence of past disruption. Discriminate on CONTINUITY OF SUPPLY, not "
 "price -- price is BR_RM_VOLATILITY: O1 surplus with no forward "
 "uncertainty, O2 good availability with little uncertainty, O3 adequate now "
 "but the forward view is uncertain, O4 a live constraint or cost "
 "disadvantage, O5 poor and worsening, O6 where shutdowns actually happen. "
 "A single import source in one country is at best O3 however available the "
 "material is today.",

"BR_OTHER_FACTORS":
 "The supporting factors beyond the key one -- power, water, labour, "
 "logistics, land -- and the bands are explicit that the answer turns on the "
 "WEAKEST of them. Identify which two matter most for this process, judge "
 "each, then map: O1 both excellent; O2 one good with the lesser factor "
 "average; O3 both average; O4 one average with the lesser poor; O5 the "
 "IMPORTANT factor poor; O6 both a major challenge. Note O5 is worse than O4 "
 "because the important factor is the one failing, so establishing which "
 "factor is important is the substance of this answer. Read for: grid "
 "reliability and captive backup, groundwater or municipal dependence in a "
 "stressed area, availability of the specific trades employed and attrition, "
 "and distance to port or market. Do not restate the key factor here.",

"BR_RM_VOLATILITY":
 "Input PRICE volatility and, critically, the borrower's ability to PASS IT "
 "THROUGH -- the bands pair the two and the pass-through is what separates "
 "adjacent bands. Read for: the price series of the main input over two to "
 "three years, the contractual basis of sales (cost-plus, indexed, "
 "fixed-price, spot), the lag between an input move and a realisation "
 "change, and gross-margin stability through a known input spike, which is "
 "the best single piece of evidence. Discriminate: O1 needs genuinely stable "
 "input prices under 2 per cent year on year; O2 slight volatility that is "
 "FULLY passed through; O3 moderate and manageable; O4 volatile with the "
 "majority passed through; O5 high volatility with only partial "
 "pass-through; O6 a large increase with no pass-through. A borrower in a "
 "volatile input with a firm indexed contract is O2, not O5 -- volatility "
 "without exposure is not risk. Conversely a stable input with fixed-price "
 "sales and no inventory hedge is not automatically O1.",

"BR_ENV_RISK":
 "THIS borrower's environmental compliance and exposure -- the regime is "
 "IR_ENVIRONMENT. Read for: a current consent to operate and its expiry, "
 "effluent treatment and emission control actually installed and operating, "
 "pollution control board notices, show-cause notices, closure orders or "
 "penalties, cluster-level action affecting its location, and hazardous-waste "
 "authorisation. Discriminate on whether operations could be STOPPED: O1 "
 "non-polluting or fully compliant against stringent norms; O2 adequate "
 "measures; O3 the key measures present; O4 identified problems with only "
 "partial measures; O5 the entity or its cluster actually facing "
 "environmental problems; O6 no measures with agitation or closure threats. "
 "A lapsed or expiring consent is at best O4 whatever equipment is "
 "installed. An unresolved board notice is O5. Do not accept the borrower's "
 "own compliance statement as clearing O1/O2 -- look for the consent or a "
 "third-party inspection.",

"BR_CAPACITY_UTIL":
 "Utilisation as a percentage of INSTALLED capacity, judged against what is "
 "practically achievable IN THIS INDUSTRY. 70 per cent may be the effective "
 "ceiling in one process and poor in another, so establish the industry's "
 "practical maximum before banding. Read for: installed capacity and actual "
 "production for the same period and the same unit, the utilisation trend, "
 "shift pattern, and the stated reason for any shortfall. Discriminate: O1 "
 "close to the industry maximum; O2 generally close; O3 above average with "
 "identified bottlenecks preventing full use; O4 moderate and unlikely to "
 "change; O5 low because of input shortages, technology or line imbalance; "
 "O6 largely unutilised. Low utilisation because demand is absent is worse "
 "than low utilisation during a commissioning ramp -- say which it is. State "
 "the numerator, the denominator and the industry benchmark you used. Check "
 "the units match; a tonnes-against-pieces comparison is the commonest error.",

"BR_TECHNOLOGY":
 "The technology THIS borrower runs, on two axes the bands combine: how "
 "ADVANCED it is and whether it is PROVEN. That combination is why O4 -- "
 "advanced but unproven -- ranks BELOW O3, acceptable though bettered. An "
 "unproven process carries commissioning and yield risk a merely dated one "
 "does not. Read for: plant and machinery vintage, the process route against "
 "the industry's current standard, specific energy and material consumption "
 "against benchmarks, technology licensor and whether the route is running "
 "elsewhere at scale, yield and rejection rates, and maintenance capex. "
 "Discriminate: O1 the most advanced proven and cost-effective; O2 very good, "
 "proven and reliable; O3 acceptable though better exists; O4 advanced but "
 "unproven; O5 outdated with a measurable cost disadvantage; O6 completely "
 "outdated. Quantify the cost disadvantage where the evidence allows. This is "
 "applicable only where the technology question is live for the borrower; "
 "answer not applicable where it is not, with the reason.",

"BR_SUPPLIER_POWER":
 "The share of the SUPPLIER's output that this borrower buys -- so the scale "
 "runs OPPOSITE to a concentration measure: a HIGH share is GOOD, because "
 "buying more than 90 per cent of a supplier's output makes the borrower the "
 "party with leverage. Do not invert this; reading it as supplier "
 "concentration reverses the answer. Read for: purchase value from the main "
 "supplier against that supplier's turnover, credit period obtained and "
 "whether it has lengthened, discounts or rebates, and whether supply is "
 "contracted or spot. Where the supplier's own turnover is not available the "
 "share cannot be computed -- say so and decline rather than substituting "
 "the borrower's supplier concentration, which is a different and "
 "oppositely-signed fact. State both figures you used.",
}

# The twelve ratios share one discipline, so they share a preamble and differ
# in what each ratio is sensitive to. Written out per parameter rather than
# templated, because the sensitivity is the whole value of the guidance.
_ADJ = ("Computed on REM Annexure 1 ADJUSTED figures, which are not "
        "implemented in this engine -- so this is keyed by the analyst and the "
        "option must not be read back as a derived value. State the numerator, "
        "the denominator, the period and the source page. ")

GUIDANCE_3 = {
"FR_PAST_OP_MARGIN": _ADJ +
 "Operating PBITDA over net sales, on the latest audited year unless the "
 "basis says otherwise. Sensitivities: other income must be OUT of operating "
 "profit; a one-off -- insurance claim, scrap, forex gain, subsidy -- must be "
 "stripped and named; job-work or trading revenue at a structurally different "
 "margin should be disclosed if it moves the ratio across a band. The bands "
 "are narrow in the middle (7.4 to 16 per cent spans O3 alone), so a 1 "
 "percentage point classification error changes the notch. Where the "
 "adjustment is uncertain enough to straddle a boundary, decline rather than "
 "choosing the better side.",

"FR_PAST_INT_COVER": _ADJ +
 "Operating PBITDA over interest and finance charges. Sensitivities: "
 "capitalised interest belongs in the denominator, and excluding it flatters "
 "coverage on any borrower mid-project; interest on promoter unsecured loans "
 "counts if it is actually charged; a part-year of a new facility understates "
 "the run-rate, so note it. Below 1.5 (O4 and worse) the borrower is not "
 "covering its interest from operations, which is a materially different "
 "credit story from a thin margin -- flag it in the rationale even though the "
 "band carries the score.",

"FR_PAST_ROCE": _ADJ +
 "Return on capital employed on the REM's definition. Sensitivities: capital "
 "employed is a balance-sheet figure, so say whether it is year-end or "
 "average and be consistent across years; revaluation reserves inflate the "
 "denominator and depress the ratio; capital work-in-progress that is not yet "
 "earning should be identified, since including it understates the return on "
 "operating assets. A low ROCE with a high operating margin points to an "
 "asset-heavy or under-utilised base -- consistent with BR_CAPACITY_UTIL, and "
 "worth saying so.",

"FR_PAST_TD_TNW": _ADJ +
 "Adjusted total debt over adjusted tangible net worth. Sensitivities: "
 "tangible net worth excludes intangibles, deferred tax assets, revaluation "
 "reserves and any receivable from a group entity; quasi-equity promoter "
 "unsecured loans are treated per the REM, so state the treatment you "
 "applied because it can move the ratio across several bands; total debt "
 "includes short-term borrowing, current maturities and acceptances or "
 "buyer's credit, which are commonly omitted. NOTE O6 CATCHES BOTH ENDS: at "
 "or above 7.75 AND BELOW ZERO -- a negative net worth is the worst band, not "
 "the best. A near-zero or negative tangible net worth makes the ratio "
 "meaningless as a number; band it O6 and say so plainly.",

"FR_PAST_NCA_TD": _ADJ +
 "Net cash accruals over adjusted total debt -- the repayment-capacity "
 "ratio. Sensitivities: NCA is profit after tax plus depreciation and other "
 "non-cash charges, and should exclude one-off gains; use the same debt "
 "figure as FR_PAST_TD_TNW so the two ratios are consistent. O6 is at or "
 "below zero, which means accruals are negative -- the borrower is consuming "
 "cash, and no amount of balance-sheet strength changes that. Where this "
 "ratio and interest cover disagree sharply, the cause is usually a large "
 "depreciation charge or a bullet repayment profile; identify which.",

"FR_PAST_TNW": _ADJ +
 "Adjusted tangible net worth as an ABSOLUTE amount in lakhs -- a scale "
 "measure, not a ratio, so it does not normalise and a small borrower will "
 "band low however well run it is. That is intended: absolute loss absorption "
 "is the question. Sensitivities: the same exclusions as FR_PAST_TD_TNW -- "
 "intangibles, DTA, revaluation reserves, group receivables; check the unit, "
 "since statements in crores or in rupees against bands in lakhs is the "
 "commonest error on this parameter and misstates it by a factor of a "
 "hundred. State the figure in lakhs explicitly.",

"FR_FUT_OP_MARGIN": _ADJ +
 "The PROJECTED operating margin on the REM's forward basis -- read the "
 "period basis, which for most forward ratios is the simple average of "
 "years +1 and +2, using +1 alone if +2 is unavailable. Band the projection "
 "as submitted; do NOT second-guess it here. Whether the projection is "
 "credible is FR_PROJECTION_EFFECT, and whether the borrower has met past "
 "projections is FR_MEET_PROJ. Answering this one pessimistically because "
 "the projection looks rosy double-counts the same concern and corrupts both "
 "parameters. Say which years you averaged.",

"FR_FUT_INT_COVER": _ADJ +
 "Projected interest coverage on the REM's forward basis. Band as submitted; "
 "credibility is FR_PROJECTION_EFFECT. Sensitivity specific to this one: the "
 "projected interest must include the facility under appraisal and any "
 "sanctioned-but-undrawn debt, at a realistic rate. A projection that "
 "improves coverage while adding debt usually omits the new interest or "
 "assumes a rate below the sanctioned one -- check it and state the interest "
 "figure you used, since this is where forward coverage is most often "
 "overstated.",

"FR_FUT_ROCE": _ADJ +
 "Projected ROCE on the REM's forward basis. Band as submitted. Sensitivity: "
 "capital employed must include the project or capex being funded, on the "
 "same year-end or average basis used for the past ratio. A projected ROCE "
 "that rises while a large capex is being added generally means the new "
 "capital is excluded from the denominator or full utilisation is assumed "
 "from year one -- note which, and keep the observation for "
 "FR_PROJECTION_EFFECT rather than depressing this band.",

"FR_FUT_TD_TNW": _ADJ +
 "Projected adjusted total debt over adjusted tangible net worth. Band as "
 "submitted, with the SAME adjustment treatment as the past ratio -- a "
 "different promoter-loan treatment across the two makes the past-to-future "
 "comparison meaningless. Debt must include the proposed facility and equity "
 "must include only infusion that is committed, not merely intended. O6 "
 "again catches both at or above 7.75 and below zero.",

"FR_FUT_NCA_TD": _ADJ +
 "Projected net cash accruals over projected adjusted total debt. Band as "
 "submitted, on the same debt basis as FR_FUT_TD_TNW. Sensitivity: this is "
 "the ratio most sensitive to the projected topline, so a small revenue "
 "overstatement moves it several bands. Note the repayment profile: adequate "
 "average accrual cover with a bullet or heavily front-loaded schedule is a "
 "liquidity point belonging to FR_LIQUIDITY_MULT, and should be said there "
 "as well as noted here.",

"FR_FUT_TNW": _ADJ +
 "Projected adjusted tangible net worth in LAKHS -- absolute, not a ratio. "
 "Band as submitted. Include only committed equity infusion; an intended "
 "infusion is not net worth, and the promoter's capacity and willingness to "
 "make it is FF_MGMT_RAISE. Check the unit against the bands as with the "
 "past figure.",

"FR_PROJECTION_EFFECT":
 "Whether the PROJECTIONS THEMSELVES are believable. Only three bands, so "
 "each is wide and the reasoning must be explicit. Test the projection "
 "against: the borrower's own three-year actuals, the industry growth rate "
 "from IR_DEMAND_SUPPLY and IR_LIFECYCLE, installed capacity -- a projected "
 "volume above what the plant can produce is not optimistic but impossible "
 "-- assumed realisation against current prices, assumed margin against "
 "achieved margin, and whether working capital and interest scale with the "
 "revenue growth. Discriminate: O1 where growth and margin are in line with "
 "history and the sector and the capacity supports the volume; O2 where one "
 "or two assumptions are stretched but the shape is defensible; O3 where a "
 "step-change is assumed with no stated basis, or the volume exceeds "
 "capacity, or margin expands while the industry's compresses. Name the "
 "specific assumption you are relying on. Do not answer O1 merely because "
 "the projection is internally arithmetically consistent -- a consistent "
 "spreadsheet built on an unsupported growth rate is O3.",

"FR_MEET_PROJ":
 "A BACKWARD-LOOKING test of forecasting discipline: did the actuals meet "
 "what was previously projected? Two bands only, and the test is explicit -- "
 "O2 applies when actuals came in below 90 per cent of the projected topline "
 "OR of projected PBT. Either one failing is enough; it is not an average of "
 "the two. Read for a prior-year projection in an earlier appraisal note "
 "alongside the audited actual for that year. Compute both ratios and state "
 "them. This is evidence about the MANAGEMENT's realism, so a miss caused by "
 "a sector-wide shock should be said in the rationale even though the band is "
 "mechanical. Where no prior projection is on record the comparison cannot be "
 "made -- decline rather than assuming compliance, because assuming O1 "
 "credits a discipline that has not been demonstrated.",
}

GUIDANCE_4 = {
# ── financial flexibility and the multipliers ───────────────────────────────
"FF_CASH_DEBT":
 "Cash and bank balances over adjusted total debt, on the latest historical "
 "figures. Sensitivities: exclude margin money and any deposit lodged "
 "against an LC, BG or term loan -- it is not available cash, and including "
 "it is the commonest overstatement here; exclude balances in an escrow or "
 "DSRA unless the REM's basis says otherwise; state the date, since a "
 "year-end figure can be seasonal for a manufacturer. Use the same debt "
 "figure as the leverage ratios so the set is consistent. State both figures.",

"FF_MGMT_RAISE":
 "The promoters' DEMONSTRATED ability and willingness to put money in -- "
 "capacity alone is not enough, and the bands pair the two. Read for: actual "
 "equity or unsecured-loan infusion in the last three years with amounts and "
 "dates, promoter net worth statements and how much of it is liquid rather "
 "than locked in this company's own shares, other group companies that could "
 "fund or that are already drawing support, any pledged shareholding, and "
 "past behaviour in a stressed year. Discriminate: O1 high ability AND a "
 "proven infusion record; O2 good ability with high-net-worth promoters who "
 "have brought funds when needed; O3 fair ability -- average net worth but "
 "credible market access; O4 limited or no ability, or ability without "
 "willingness. A large stated net worth with no infusion history is O3, not "
 "O1: this parameter is about what they have done. Note that COMMITTED "
 "infusion belongs in FR_FUT_TNW; this is the judgement about the promoter.",

"FF_BANK_REL":
 "A mechanical band on the NUMBER of banking relationships and their "
 "VINTAGE, and the nine bands are not in a simple order -- read the band "
 "text and match both facts rather than reasoning about it. Count only "
 "current lenders with live exposure, not closed accounts or a bank holding "
 "a single current account. Vintage runs from the start of the borrowing "
 "relationship, not from account opening. Note O5 pairs one bank of over ten "
 "years WITH three-plus banks of three to five years, and O6 -- worse -- is "
 "three-plus banks under three years, because many new lenders in quick "
 "succession reads as churn rather than depth. State the bank count and the "
 "vintage of each before selecting. Where the number of lenders is not "
 "evidenced, decline; a consortium mentioned without members is not a count.",

"FR_ACCOUNTING_QUALITY":
 "A MULTIPLIER on the financial assessment, not a scored parameter in its "
 "own right -- so it can only move the financial score, and the three bands "
 "are wide. The bands are about DISCLOSURE and AUDIT OPINION: O1 detailed "
 "notes; O2 notes present but not detailed; O3 auditor qualifications. Read "
 "the audit report itself, not a summary of it. Any qualification, adverse "
 "opinion, disclaimer, or emphasis-of-matter going to recoverability, going "
 "concern or related-party balances is O3 -- do not soften a qualification to "
 "O2 because the rest of the disclosure is good. Also read for: CARO "
 "adverse remarks, an auditor change without explanation, related-party "
 "transactions disclosed without terms, and an unusual change in accounting "
 "policy or estimate. State the opinion type and quote the qualification.",

"FR_CONTINGENT_LIAB":
 "A MULTIPLIER. The test is the LIKELY materialisation against NET WORTH, "
 "not the disclosed gross amount -- so a large contingent liability with "
 "little chance of crystallising is O1 while a small one that is likely is "
 "not. Read the contingent-liability note in full and, for each item, judge "
 "likelihood and size: disputed tax demands at which appellate stage, "
 "guarantees given for group entities (which should be treated as likely "
 "where that entity is stressed), claims not acknowledged as debts, and "
 "pending litigation. Discriminate: O1 no likely materialisation; O2 likely "
 "impact under 10 per cent of net worth; O3 above 10 per cent. Compute the "
 "percentage against the same adjusted tangible net worth used elsewhere and "
 "state both numbers. A guarantee for a group company that is itself in "
 "difficulty is likely, whatever the note calls it.",

"FR_FOREX":
 "A MULTIPLIER, and the question is UNHEDGED exposure, not the existence of "
 "foreign-currency transactions. Read for: import and export values, foreign "
 "currency borrowing including buyer's credit and PCFC, the hedging policy "
 "and what proportion is actually hedged, natural hedge from exports "
 "offsetting import payables in the same currency and roughly the same "
 "tenor, and any forex loss in the last two years. Discriminate: O1 no risk "
 "or fully hedged; O2 no significant risk with hedging used; O3 significant "
 "unhedged exposure. A large gross exposure that is genuinely naturally "
 "hedged is O1/O2, and a small but wholly unhedged foreign-currency term "
 "loan on a thin net worth is O3. Quantify the unhedged amount and state it "
 "against net worth. A stated policy of hedging is not hedging -- look for "
 "the outstanding contracts.",

"FF_GEARING_MULT":
 "A MULTIPLIER on financial flexibility, banded on the gearing figure. Three "
 "bands, and O3 CATCHES BOTH ends: above 3.5 AND BELOW ZERO. A negative "
 "figure means negative net worth, which is the worst case and not the best "
 "-- do not let the arithmetic sign read as low gearing. Use the same debt "
 "and net-worth definitions as the leverage ratios. State the figure.",

"FR_LIQUIDITY_MULT":
 "A MULTIPLIER, and it is a MATRIX on three inputs together: cash to debt, "
 "net cash accruals to current portion of long-term debt, and limit "
 "utilisation. O1 requires ALL THREE to be in the strong cell -- cash/debt "
 "above 0.25, NCA/CPLTD above 5, utilisation below the stated threshold -- so "
 "one weak leg takes it out of O1. O3 requires all three in the weak cell. "
 "Everything else is O2, which is most real cases. Compute all three, state "
 "all three, and say which leg decided the band. Sensitivities: cash "
 "excludes margin money and escrow, as in FF_CASH_DEBT; CPLTD is the next "
 "twelve months' repayment, which must be read off the schedule rather than "
 "the balance sheet's current-liability line; utilisation should be an "
 "average over the period, not a point reading, because a month-end figure "
 "is routinely managed down.",

"FR_WC_TREND_MULT":
 "A MULTIPLIER on the DIRECTION of the working-capital cycle, not its level "
 "-- the level is IR_OPERATING_CYCLE at industry scale. Compute the cycle in "
 "days for two comparable periods: inventory days plus receivable days minus "
 "payable days, on the same convention both times. Discriminate: O1 the "
 "cycle reduces by at least 10 per cent; O2 stable within 10 per cent; O3 it "
 "increases by at least 10 per cent. State both cycle figures and the "
 "percentage change. A lengthening cycle funded by stretching creditors can "
 "look stable on the net figure -- report the three components so the "
 "composition is visible, because creditor stretch is a liquidity warning "
 "even when the net cycle has not moved.",

# ── management risk ─────────────────────────────────────────────────────────
"MR_CONSTITUTION":
 "A mechanical band on LEGAL FORM plus VINTAGE, and for a partnership on "
 "WILLINGNESS TO CONVERT. Establish: the exact constitution (private "
 "limited, public limited, LLP, registered partnership, proprietorship), the "
 "date of incorporation or of the partnership deed, and for a partnership "
 "under five years whether there is evidence of agreement to convert. Match "
 "both facts: O1 limited company over ten years; O2 limited over five and "
 "under ten; O3 limited under five years OR an established partnership; O4 "
 "partnership under five years and agreeable to convert; O5 the same but not "
 "agreeable; O6 everything else, which is where a proprietorship lands. "
 "Vintage runs from incorporation of THIS entity, not from when the family "
 "started trading -- business lineage belongs in MR_EXPERIENCE. Use the "
 "incorporation certificate or the MCA record; 'established 1998' on a "
 "letterhead is not evidence of the entity's date.",

"MR_EXPERIENCE":
 "Years of TOP MANAGEMENT experience IN THE SAME BUSINESS -- sector "
 "experience, not general business years, and not the company's age, which "
 "is MR_CONSTITUTION. Read for: each key person's role and the years each "
 "has spent in this line, prior employers or ventures in the sector, "
 "technical qualification relevant to the process, and the depth below the "
 "founder. Discriminate: O1 top management with 15 years or more; O2 10 "
 "years or more; O3 a balanced team, or five to ten years; O4 marginally "
 "experienced; O5 promoters with under five years; O6 no prior sector "
 "experience. Note O3 also covers a BALANCED team -- a mixed bench with "
 "complementary skills answers O3 even where one person's tenure is shorter. "
 "Twenty years in an unrelated sector is O6 on this question, however "
 "distinguished. Name the individuals and their years; an unnamed 'experienced "
 "promoters' is not evidence and should be declined.",

"MR_SUCCESSION":
 "KEY-PERSON dependence and continuity risk, and the bottom bands are about "
 "FAMILY CONFLICT, which for an SME is the live version of this risk. Read "
 "for: breadth of the managerial pool below the promoter, whether "
 "professionals hold real decision rights or only titles, the next "
 "generation's involvement and defined roles, promoter age, any documented "
 "succession or family-settlement arrangement, and evidence of disputes -- "
 "board resignations, litigation between family members, a partition suit, "
 "or a split in the group. Discriminate: O1 a large managerial pool with low "
 "key-person dependence; O2 little risk of infighting; O3 fair dependence on "
 "present leadership, which is the honest answer for most owner-managed "
 "SMEs; O4 future roles uncertain; O5 group infighting or a continuity "
 "concern; O6 legal ownership battles actually affecting operations. Do not "
 "answer O1/O2 from the absence of evidence of conflict -- absence of "
 "reported disputes with a single decision-maker and no named successor is "
 "O3.",

"MR_CREDENTIALS":
 "Promoter reputation and INTEGRITY -- the parameter where a wrong answer "
 "does the most damage in both directions, so hold it to the strictest "
 "evidence standard on this scorecard. Read for: wilful-defaulter and "
 "large-defaulter lists, CIBIL suit-filed records, director "
 "disqualifications under section 164, other group companies' conduct and "
 "any default in them, regulatory action against the promoters personally "
 "(SEBI, ED, tax prosecution), criminal proceedings, and credible trade or "
 "creditor feedback. Discriminate: O1 very high reputation and integrity; O2 "
 "well respected and ethical; O3 reputation intact but transparency weaker "
 "-- related-party dealings not fully explained, group structure opaque; O4 "
 "limited reputation, or customer and creditor dissatisfaction on record; O5 "
 "integrity suspect; O6 severely lacking, with a bad track record. TWO RULES "
 "ON IDENTITY: a hit must be tied to THIS promoter by more than a name -- a "
 "matching DIN, PAN, address or directorship is required, and a name match "
 "alone must be reported as unverified rather than acted on; and an adverse "
 "item found without that corroboration means you DECLINE, not that you "
 "downgrade. Equally, no adverse finding is not evidence of high integrity: "
 "the default for a clean search with no positive reputational evidence is "
 "O3, not O1.",

"MR_TECH_SKILLS":
 "Managerial and TECHNICAL competence in running this business -- distinct "
 "from years served (MR_EXPERIENCE) and from integrity (MR_CREDENTIALS). "
 "Read for: qualifications relevant to the process, demonstrated performance "
 "through a downturn or a crisis, quality of MIS and whether management can "
 "produce its own numbers, systems in use (ERP, costing, quality "
 "accreditation), product development or process improvement achieved, and "
 "any pattern of poor decisions -- an ill-judged diversification, a failed "
 "capex, repeated cost overruns. Discriminate: O1 exceptional qualifications "
 "giving a competitive edge; O2 demonstrated performance through a difficult "
 "period; O3 qualified but decision-making needs improvement; O4 below "
 "industry leaders; O5 faulty decisions, underqualified, or outdated systems; "
 "O6 very poor management driving decline. O2 needs an actual difficult "
 "period to point to -- a borrower that has only traded through good years "
 "cannot evidence it and is O3.",

"MR_POLICY":
 "The RISK APPETITE revealed by business and financial policy -- how "
 "expansion is funded and how related it is. Read for: the capex history and "
 "how each was funded, gearing before and after each expansion, whether "
 "diversification was into related or unrelated lines, dividend and promoter "
 "withdrawal policy against retained earnings, intra-group lending and "
 "guarantees, and any stated policy on gearing. Discriminate on the PAIR of "
 "leverage and relatedness: O1 extremely conservative with phased related "
 "diversification; O2 conservative, no aggressive debt-funded expansion; O3 "
 "significant expansions at moderate to high leverage; O4 high gearing "
 "needing control; O5 reckless expansion or high gearing; O6 highly "
 "risk-prone debt-funded UNRELATED expansion, which is the worst "
 "combination. A conservative balance sheet achieved only because no "
 "opportunity was taken is O2, not O1 -- O1 wants evidence of deliberate "
 "phasing. Funding expansion from accruals and promoter equity is the "
 "clearest evidence for O1/O2.",
}

GUIDANCE_5 = {
# ── account conduct: bank-internal facts, keyed not searched ────────────────
"AC_PAYMENT":
 "Payment track record over three years, and the bands count DELAY DAYS and "
 "INSTANCES together, so both must be established before answering. Read the "
 "statement of account and the bank's own conduct record: each instance of "
 "delay, its length in days, and whether it touched principal, interest or "
 "both. Match carefully: O1 every obligation on or before due date; O2 "
 "delays up to 30 days on at most 2 occasions; O3 either more than 2 "
 "instances of up to 30 days OR one delay of up to 60 days; O4 up to three "
 "delays of up to 60 days; O5 more than three; O6 anything else, including "
 "any delay beyond 60 days and any default. Note O3 catches two different "
 "patterns -- count the instances AND find the longest single delay, then "
 "take the worse band the facts support. A technical delay from a "
 "value-dating or holiday issue should be identified as such in the "
 "rationale. This is a BANK-INTERNAL fact: it cannot be answered from public "
 "sources, and where the conduct record is not supplied, decline.",

"AC_COVENANTS":
 "Compliance with disbursement and ongoing covenants. Three bands and the "
 "top one is demanding: O1 needs a 25 PER CENT BUFFER on the financial "
 "covenants AND full compliance with the non-financial ones -- compliance "
 "alone is not O1, it is O2. O3 is a breach, whether or not it has been "
 "waived; a waived breach is still a breach and should be stated with the "
 "waiver noted. List each covenant, the required level, the actual, and the "
 "headroom as a percentage. Non-financial covenants are the ones most often "
 "overlooked: end-use certification, insurance, creation of security within "
 "the stipulated period, submission of stock statements and audited "
 "accounts on time. Bank-internal -- decline if the covenant schedule and "
 "compliance status are not supplied.",

"AC_CHURN_UTIL":
 "A MATRIX on two facts: average CHURN in the cash-credit or overdraft "
 "account (credit turnover against the sanctioned limit) and average "
 "UTILISATION of that limit. Eight bands, and they are not ordered by either "
 "variable alone -- establish both numbers first, then read the band text and "
 "find the cell. The credit logic: HIGH churn with LOW utilisation is best "
 "(the account is working and the borrower is not dependent on the limit), "
 "and LOW churn with HIGH utilisation is worst (O8) because the limit is "
 "funding a hole rather than a cycle. Use averages over the period, not "
 "month-end readings, which are routinely managed down. State both figures "
 "and the cell you matched. Bank-internal, and applicable only where a "
 "working-capital limit exists -- answer not applicable with the reason where "
 "there is none.",

"AC_CHEQUE":
 "Inward cheque returns over the LAST SIX MONTHS -- a short and specific "
 "window, so state the window dates you used. Count INWARD returns: cheques "
 "issued by the borrower that were dishonoured. The bands are a simple "
 "count: O1 none, O2 one, O3 more than one. Do not count outward returns -- "
 "a customer's cheque bouncing is a receivable-quality fact, not the "
 "borrower's conduct, and confusing the two reverses the meaning of this "
 "parameter. Returns for technical reasons (signature mismatch, post-dating) "
 "should be counted but identified as technical in the rationale. "
 "Bank-internal; decline without the account statement.",

"AC_ADHOC":
 "Instances of adhoc limits or temporary overdrafts in the LAST TWELVE "
 "MONTHS -- a simple count, banded O1 none through O6 more than four. Count "
 "each sanction separately, including a TOD allowed for a day. Read the "
 "sanction records and the account statement for excess drawings over the "
 "drawing power. Recurrent adhocs are the clearest early signal of a "
 "working-capital gap that the sanctioned limit no longer covers -- say so in "
 "the rationale even though the band is a count, because that is the credit "
 "meaning of the number. Bank-internal; decline without the records.",

"AC_LCBG":
 "Devolvement of letters of credit or invocation of bank guarantees in the "
 "last twelve months. A count: O1 none, O2 one, O3 more than one. "
 "Devolvement means the bank had to pay because the borrower did not -- it is "
 "a funding failure at a specific date, not a documentary discrepancy, and "
 "the distinction matters. State the date and amount of each. A single "
 "devolvement is a serious conduct signal for a borrower of this size; say "
 "what it was for. Bank-internal; decline without the records.",

"AC_CIC":
 "Average consumer bureau score ACROSS THE PROMOTERS -- an average, so "
 "establish every promoter's score and state each one and the average. Bands "
 "are arithmetic from 825 down to below 700. Sensitivities: the score must be "
 "for the promoter as an individual, not the entity -- the commercial score "
 "is AC_CMR; a promoter with no credit history has no score and cannot be "
 "averaged in as a zero, so state who is missing and how the average was "
 "computed, or decline if the majority are missing; bureau reports have a "
 "date, and a stale one should be identified. Bank-obtained; decline if no "
 "report is supplied.",

"AC_CMR":
 "The entity's CIBIL MSME Rank or the Experian commercial score. The bands "
 "map two different scales -- CMR runs 1 (best) to 10, Experian 10 (best) to "
 "1 -- so state WHICH scale the figure is on before banding, because reading "
 "one as the other inverts the answer completely. Five bands: O1 CMR1 or "
 "Experian10, down to O5 CMR8-10 or Experian1-3. Where both are available, "
 "state both and say which you banded. Applicable only where a commercial "
 "rank exists; a borrower too new or too small to be ranked should be "
 "answered not applicable with that reason, not banded at the bottom. "
 "Bureau-supplied; decline without the report.",

# ── parent support: about the PARENT, and support strength not a rating ─────
"PN_STRATEGIC":
 "How strategically important this borrower is to its PARENT, banded on the "
 "borrower's share of GROUP TOPLINE crossed with whether it is in the SAME "
 "BUSINESS. Compute the share from the parent's consolidated revenue and "
 "state it. Match both facts: O1 at least 30 per cent and same business; O2 "
 "15 to 30 per cent and same business; O3 at least 30 per cent but a "
 "different business; O4 15 to 30 per cent, different business; O5 under 15 "
 "per cent. Note SAME BUSINESS outranks size -- a 30 per cent subsidiary in "
 "an unrelated line is O3, below a 15 per cent one in the core business, "
 "because integration drives support more reliably than scale. This silo "
 "measures SUPPORT STRENGTH and is read by the notch-up rule; it is not a "
 "rating of the parent. Applicable only where a parent exists.",

"PN_HOLDING":
 "The parent's SHAREHOLDING percentage, banded arithmetically: O1 100 per "
 "cent, O2 75 to under 100, O3 50 to under 75, O4 26 to under 50, O5 under "
 "26. Use the latest shareholding pattern or the annual return and state the "
 "percentage and its date. Sensitivities: use the EFFECTIVE holding where it "
 "runs through intermediate entities, and show the chain; count only equity "
 "carrying voting rights -- preference capital without votes is not control; "
 "note any pledge over the parent's stake, since a pledged holding can "
 "change hands. Where holding is disputed or mid-transfer, state the position "
 "and decline rather than picking a side.",

"PN_ECON":
 "The parent's ECONOMIC INCENTIVE to support, judged on the BORROWER's "
 "profitability now and over the next two years -- the logic being that a "
 "parent has a reason to support an entity that earns or will earn, and less "
 "reason for one that will not. Bands pair current and projected: O1 "
 "profitable now and projected profitable for the next two years; O2 "
 "loss-making now but profitable by the end of two years; O3 profitable now "
 "but loss projected within two years; O4 loss-making and remaining so. Note "
 "O2 OUTRANKS O3 -- an improving loss-maker beats a deteriorating "
 "profit-maker, because the incentive follows the direction of travel. State "
 "the actual and projected PBT figures you used. Applicable only where a "
 "parent exists.",

"PN_CONTROL":
 "How integrated management and treasury are, which is evidence of how "
 "support would actually flow. Two binary facts: common or separate BOARD, "
 "and common or separate TREASURY. O1 both common; O2 separate boards but "
 "common treasury; O3 common board but separate treasury; O4 both separate. "
 "Note COMMON TREASURY outranks a common board -- a shared cash-management "
 "arrangement moves money, while overlapping directors only express "
 "intention. Read for: the board list against the parent's, whether cash is "
 "pooled or swept, inter-corporate deposits in either direction, shared "
 "banking arrangements, and who signs off on the borrower's borrowing. State "
 "which of the two facts you established and how.",

"PN_POSTURE":
 "What the parent has actually COMMITTED to, ranked by ENFORCEABILITY -- and "
 "this is the parameter most often over-read. O1 requires LEGALLY "
 "ENFORCEABLE support: a corporate guarantee, or a shortfall undertaking "
 "drafted to be enforceable. O2 is assurances, a DSRA arrangement or a "
 "shortfall undertaking short of enforceable. O3 is a HISTORY of equity or "
 "unsecured-loan support without any current commitment. O4 is no comfort. A "
 "letter of comfort is O2 at best -- it is by design not a guarantee, and "
 "reading one as O1 is the classic error here. A statement in the parent's "
 "annual report that it will support its subsidiaries is O2; a past infusion "
 "with nothing said about the future is O3. Quote the operative words of the "
 "instrument and name it. Do not upgrade on management's oral assurance.",

"PN_NAME":
 "Binary: does the borrower share the parent's name? O1 common name, O2 not. "
 "The credit logic is reputational contagion -- a shared name means the "
 "parent cannot let the borrower fail without damage to itself, which is a "
 "real if informal support mechanism. Establish from the legal names, not "
 "from a brand or logo used under licence; state both names. A shared name "
 "with the GROUP rather than the immediate parent still counts, and should be "
 "explained.",

"PN_DOMICILE":
 "Binary: is the parent in the SAME COUNTRY as the borrower? O1 same, O2 "
 "different. The logic is that cross-border support faces exchange-control "
 "approval, remittance timing and a foreign parent's weaker regulatory "
 "exposure to a local default -- so same-country support is more reliable, "
 "whatever the parent's size. Name the parent's country of incorporation. Do "
 "not soften O2 because the parent is large or well rated; that is captured "
 "elsewhere.",

"PN_LISTING":
 "The parent's listing status, as a proxy for disclosure, scrutiny and "
 "market access: O1 listed public, O2 unlisted public, O3 unlisted private, "
 "O4 none. State the exchange and the entity. Where an intermediate holding "
 "company is unlisted but the ultimate parent is listed, state the chain and "
 "say which you banded and why -- the entity that would actually provide "
 "support is usually the right one.",

"PN_CAPMARKET":
 "The parent's demonstrated PROPENSITY to raise capital from the markets -- "
 "an indicator of whether it could fund support if it chose to. Three bands: "
 "high, medium, low. Read for: equity or bond issues in the last three to "
 "five years with amounts and dates, the parent's own credit rating and "
 "outlook, current headroom under sanctioned lines, and any failed or "
 "withdrawn issue, which is material. Discriminate on DEMONSTRATED access: "
 "high needs actual raises on record; medium a rating and relationships that "
 "would plausibly support one; low no evidence of access. A large but "
 "never-tested balance sheet is medium, not high. State the issues you relied "
 "on.",

# ── government support ──────────────────────────────────────────────────────
"GN_HOLDING":
 "Government shareholding percentage, banded arithmetically: O1 100 per "
 "cent, O2 75 to under 100, O3 50 to under 75, O4 26 to under 50, O5 under "
 "26. Aggregate central, state and government-owned-entity holdings and show "
 "the components. Use effective holding through intermediate PSUs and show "
 "the chain. State the source and date. Note whether a disinvestment is "
 "announced, since it changes the forward position; band the current holding "
 "and say so. Applicable only to a government-owned borrower.",

"GN_POLITICAL":
 "The POLITICAL cost of letting this borrower default, banded on two facts: "
 "EMPLOYEE numbers and the size of RETAIL or FOREIGN-CURRENCY debt. The "
 "logic is that a default hurting many workers, or many small savers, or "
 "foreign creditors holding sovereign-adjacent paper, is politically "
 "expensive and therefore less likely to be allowed. O1 high employees AND "
 "large retail or FX debt; O2 low employees but large retail or FX debt; O3 "
 "high employees but small retail or FX debt; O4 both low. Note the RETAIL "
 "and FX leg outranks the employee leg -- O2 beats O3 -- because external and "
 "small-saver creditors carry consequences beyond the borrower's own "
 "workforce. State the headcount and the retail and FX debt amounts.",

"GN_ECON":
 "The ECONOMIC consequence of a default and the government's cost of "
 "preventing it. Read for: the borrower's role in a strategic sector, "
 "whether it is a monopoly or near-monopoly supplier of something essential, "
 "spillover to suppliers and customers, infrastructure dependence, and the "
 "size of support needed against the relevant budget. Three bands: O1 strong "
 "sector or economy impact together with a high government cost of "
 "inaction; O2 marginal impact or minimal cost; O3 no impact or negligible "
 "cost. The two halves are both required for O1 -- an entity whose failure "
 "matters but whose rescue is trivially cheap, or vice versa, is O2. State "
 "the mechanism of the spillover rather than asserting importance.",

"GN_PERCEPTION":
 "Whether the MARKET perceives sovereign backing -- an observable fact "
 "about pricing and language, not an opinion about whether backing exists. "
 "Read for: the borrower's spread against comparable private issuers of "
 "similar standalone strength, how rating agencies describe the linkage in "
 "published rationales, whether the name is treated as quasi-sovereign in "
 "market commentary, and whether lenders have cited government ownership in "
 "their own sanctions. Three bands: O1 very positive perception; O2 moderate; "
 "O3 none perceived. Cite the observation -- a spread, a rating rationale's "
 "words -- rather than inferring perception from the shareholding, which is "
 "already GN_HOLDING.",

"GN_POSTURE":
 "What the government has actually COMMITTED to, ranked by enforceability, "
 "exactly as for a corporate parent. O1 requires LEGALLY ENFORCEABLE "
 "provisions -- a statutory guarantee, a budgetary line item with a "
 "guarantee, an explicit undertaking in an Act or notification. O2 is a "
 "history of equity infusion or unsecured loans with no current commitment. "
 "O3 is no comfort. A statement of intent in a budget speech, a ministry "
 "letter of support, or an administrative assurance is NOT O1 -- it is O2 at "
 "most. Quote the operative provision and cite the instrument. Repeated past "
 "infusions establish O2 and no more, however consistent they have been.",
}


GUIDANCE = {}
for _block in (GUIDANCE_1, GUIDANCE_2, GUIDANCE_3, GUIDANCE_4, GUIDANCE_5):
    _dupes = set(_block) & set(GUIDANCE)
    if _dupes:
        raise SystemExit("guidance defined twice for: %s" % sorted(_dupes))
    GUIDANCE.update(_block)


# ── which parameters may be answered from the public web ─────────────────────
# The test applied to every one of the 69: IS THE ANSWER A MATTER OF PUBLIC
# RECORD that an external source can legitimately evidence? Not "could a search
# return something" -- a search returns something for everything.
#
# Three groups pass, and the reason differs per group:
#
#   INDUSTRY (IR_*, and the sector-facing business-risk ones). The question is
#   about the sector, not the borrower, so an industry report or a regulator's
#   notification IS the right source -- better than the borrower's own account
#   of its industry, which is what an uploaded appraisal note contains. These
#   run industry-scoped queries: no identity corroboration, and the evidence is
#   labelled as being about the sector so nothing reads it as a fact about this
#   company.
#
#   PUBLIC RECORD ABOUT THE BORROWER OR ITS PROMOTERS. Incorporation, directors,
#   disqualifications, wilful-defaulter listings, pollution-board actions. This
#   is the classic adverse-record search and the highest-value use of it. Full
#   identity corroboration applies, because a wrong hit here caps a rating.
#
#   PARENT AND SOVEREIGN. Every one of these parameters is about the PARENT's or
#   the government's public posture and standing -- shareholding, listing,
#   stated support, credit rating. The parent is usually the larger, often
#   listed entity, so this is public by nature.
#
# What is deliberately EXCLUDED, and why:
#
#   ALL 21 FINANCIAL PARAMETERS. Every one is defined over Annexure 1 ADJUSTED
#   figures from the borrower's own statements. A number found on the web is a
#   different number computed on a different basis, and would be indistinguishable
#   from the right one once it was in the ledger.
#
#   ALL 8 ACCOUNT-CONDUCT PARAMETERS. Bank-internal by definition -- cheque
#   returns, TODs, limit utilisation -- and AC_CIC and AC_CMR are bureau scores.
#   A web answer here would be a fabrication with a citation.
#
#   EVERY MEASUREMENT OVER THE BORROWER'S OWN ACCOUNTS: operating cycle, revenue
#   stability, capacity utilisation, supplier bargaining power. Same reason as
#   the financials.
#
#   THE INTERNAL MANAGEMENT QUESTIONS: succession planning, technical skills,
#   business and financial policy. Not public, and not inferable from public
#   material without inventing the inference.
#
#   BR_CUSTOMER_CONC. Customer concentration comes from the borrower's own
#   disclosures. For an unlisted SME there is no public filing that carries it,
#   and a trade-press guess about who its customers are is not a basis.
#
# THIS IS A METHODOLOGY DECISION THE REM DOES NOT MAKE. It is recorded as an
# assumption needing the methodology owner's sign-off, the same as the other
# thirteen. Two further gates sit under it regardless: the case-level run only
# searches a parameter that came back UNANSWERED, and the validation chain still
# requires a verbatim quote that is re-findable in the stored snapshot.
WEB_SEARCH = {
    # Industry risk -- the sector, not the borrower.
    "IR_GOV_POLICY":        ("policy_environment",),
    "IR_TECH_CHANGE":       ("technology_shift",),
    "IR_DEMAND_SUPPLY":     ("demand_supply",),
    "IR_COMPETITION":       ("industry_competition",),
    "IR_ENVIRONMENT":       ("environmental_regime",),
    "IR_LIFECYCLE":         ("industry_lifecycle",),

    # Business risk -- only the sector-facing ones and the public-record one.
    "BR_RM_VOLATILITY":     ("input_prices",),
    "BR_KEY_FACTOR":        ("factor_availability",),
    "BR_OTHER_FACTORS":     ("factor_availability",),
    "BR_ENV_RISK":          ("environmental_action", "environmental_regime"),
    "BR_COMP_ADV":          ("market_position", "industry_competition"),

    # Management -- public record only.
    "MR_CONSTITUTION":      ("incorporation_record",),
    "MR_EXPERIENCE":        ("incorporation_record", "management_change"),
    "MR_CREDENTIALS":       ("promoter_record", "adverse_regulatory",
                             "litigation"),

    # Parent support -- the parent's public posture and standing.
    "PN_STRATEGIC":         ("parent_posture", "parent_standing"),
    "PN_HOLDING":           ("parent_standing",),
    "PN_ECON":              ("parent_posture", "parent_standing"),
    "PN_CONTROL":           ("parent_standing",),
    "PN_POSTURE":           ("parent_posture",),
    "PN_NAME":              ("parent_standing",),
    "PN_DOMICILE":          ("parent_standing",),
    "PN_LISTING":           ("parent_standing",),
    "PN_CAPMARKET":         ("parent_standing",),

    # Government support -- public by nature.
    "GN_HOLDING":           ("sovereign_posture",),
    "GN_POLITICAL":         ("sovereign_posture",),
    "GN_ECON":              ("sovereign_posture",),
    "GN_PERCEPTION":        ("sovereign_posture",),
    "GN_POSTURE":           ("sovereign_posture",),
}


def web_block(code, base):
    """`base` with web search switched on for the parameters in WEB_SEARCH.

    `min_source_tier` is tightened to 2 for the borrower-and-promoter searches:
    a disqualification or a wilful-defaulter listing should come from a court
    record, a regulator or a reputable outlet, not from a tier-3 aggregator.
    Industry questions stay at 3, where a trade publication is a legitimate
    source for a sector view.
    """
    intents = WEB_SEARCH.get(code)
    if not intents:
        return base
    unknown = [i for i in intents if i not in SEARCH_TEMPLATES]
    if unknown:
        raise SystemExit("%s declares intents with no query template: %s"
                         % (code, ", ".join(unknown)))
    borrower_facing = [i for i in intents if i not in INDUSTRY_INTENTS]
    block = dict(base)
    block["web_search_enabled"] = True
    block["search_intents"] = list(intents)
    if borrower_facing:
        block["min_source_tier"] = min(int(base.get("min_source_tier", 3)), 2)
    return block


def qualitative(code, name, weight, definition, opts, dimensions,
                guidance="", evidence=None, escalate=(), conditional=False):
    """One AI-scored parameter.

    `guidance` DEFAULTS TO EMPTY and stays empty for every parameter the REM
    did not supply guidance for. An earlier draft filled it with "Apply the REM
    value statements exactly", which is not guidance -- it is an instruction to
    read the option list the prompt already contains. A non-statement occupying
    the field reads as methodology and hides that none was supplied; an empty
    field shows as "none set" on the Parameters tab, which is true.
    """
    return {
        "parameter_code": code, "parameter_name": name,
        "parameter_type": "ai_qualitative", "weight": weight,
        # Derived, never asserted -- see `measured`.
        "mandatory": not conditional,
        "allow_not_applicable": conditional,
        "parameter_definition": definition,
        "answer_options": opts,
        "objective_sub_parameters": dimensions,
        "evidence": evidence or web_block(code, {
            # The REM says "supplied PDFs" and "citation required". Two items
            # is this engine's way of saying a single sentence is not a basis.
            "allowed_sources": ["annual_report", "credit_appraisal",
                                "industry_report", "regulatory_filing",
                                "court_record", "company_profile",
                                "reputable_news", "official_website"],
            "preferred_sources": ["credit_appraisal", "annual_report"],
            "min_source_tier": 3,
            "lookback_period_months": 36,
            "minimum_evidence_items": 1,
            "web_search_enabled": False,
            "require_identity_corroboration": True,
        }),
        "review": {"human_review_required": True,
                   "escalate_if_option_in": list(escalate),
                   "self_consistency_samples": 1},
        # An explicit `guidance=` argument wins; otherwise the authored table
        # supplies it. Still omitted entirely when neither has anything, so a
        # parameter with no guidance shows as "none set" rather than carrying
        # an empty field that reads as methodology.
        **({"rating_guidance": guidance or GUIDANCE.get(code, "")}
           if (guidance or GUIDANCE.get(code)) else {}),
    }


# What each measurement parameter measures, in the REM's own words, recovered
# from the methodology owner's exported prompts -- see
# scripts/fix_rem_prompt_table.py, which un-transposed the three fields this
# comes from. Baked in as a literal rather than read from the corrected export,
# because that export is generated FROM this config and reading it here would
# make the dependency circular.
#
# Eight account-conduct parameters are deliberately empty. The export's formula
# for them is the placeholder "direct count/average/matrix per REM" and its
# period is "specified lookback"; neither says anything, and "per REM" tells a
# model to consult a document it cannot see. Their definitions and band labels
# carry the measurement instead -- "Inward cheque returns in the last six
# months", banded "No cheque bounce / One / More than one" -- which is a
# complete instruction on its own.
MEASUREMENT = {
    "IR_OPERATING_CYCLE":    {
        "formula": 'debtors days + inventory days - creditors days',
        "period": 'industry operating cycle',
    },
    "BR_REVENUE_STABILITY":  {
        "formula": 'CAGR and year-on-year turnover movement',
        "inputs": ['Net Sales'],
        "period": 'latest three years',
    },
    "BR_CAPACITY_UTIL":      {
        "formula": 'actual production / installed capacity',
        "period": 'industry-relative utilization',
    },
    "BR_SUPPLIER_POWER":     {
        "formula": 'company offtake / key supplier output',
        "period": 'key supplier relationship',
    },
    "FR_PAST_OP_MARGIN":     {
        "formula": 'Operating PBITDA / Net Sales',
        "inputs": ['Operating PBITDA', 'Net Sales'],
        "period": 'past 3 years weighted 3:2:1 with conservative cap',
    },
    "FR_PAST_INT_COVER":     {
        "formula": 'Adjusted PBITDA / Adjusted Interest',
        "inputs": ['PBITDA adjusted', 'Adjusted Interest'],
        "period": 'past 3 years weighted 3:2:1 with conservative cap',
    },
    "FR_PAST_ROCE":          {
        "formula": 'Annualized adjusted EBIT / Adjusted Capital Employed',
        "inputs": ['PBITDA adjusted', 'Depreciation', 'Net non-operating income/expense', 'Adjusted Capital Employed'],
        "period": 'past 3 years weighted 3:2:1 with conservative cap',
    },
    "FR_PAST_TD_TNW":        {
        "formula": 'Adjusted Total Debt / Adjusted Tangible Net Worth',
        "inputs": ['Adjusted Total Debt', 'Adjusted Tangible Net Worth'],
        "period": 'past 3 years weighted 3:2:1 with conservative cap',
    },
    "FR_PAST_NCA_TD":        {
        "formula": 'Cash Accruals / Adjusted Total Debt',
        "inputs": ['Cash Accruals', 'Adjusted Total Debt'],
        "period": 'latest year only',
    },
    "FR_PAST_TNW":           {
        "formula": 'Tangible Net Worth - DTA - financial instrument equity adjustment',
        "inputs": ['Tangible Net Worth', 'Deferred Tax Asset', 'Financial instrument adjustment'],
        "period": 'latest year only',
    },
    "FR_FUT_OP_MARGIN":      {
        "formula": 'Operating PBITDA / Net Sales',
        "inputs": ['Operating PBITDA', 'Net Sales'],
        "period": 'simple average of +1 and +2; +1 if +2 unavailable',
    },
    "FR_FUT_INT_COVER":      {
        "formula": 'Adjusted PBITDA / Adjusted Interest',
        "inputs": ['PBITDA adjusted', 'Adjusted Interest'],
        "period": 'simple average of +1 and +2; +1 if +2 unavailable',
    },
    "FR_FUT_ROCE":           {
        "formula": 'Annualized adjusted EBIT / Adjusted Capital Employed',
        "inputs": ['PBITDA adjusted', 'Depreciation', 'Net non-operating income/expense', 'Adjusted Capital Employed'],
        "period": 'simple average of +1 and +2; +1 if +2 unavailable',
    },
    "FR_FUT_TD_TNW":         {
        "formula": 'Adjusted Total Debt / Adjusted Tangible Net Worth',
        "inputs": ['Adjusted Total Debt', 'Adjusted Tangible Net Worth'],
        "period": 'simple average of +1 and +2; +1 if +2 unavailable',
    },
    "FR_FUT_NCA_TD":         {
        "formula": 'Cash Accruals / Adjusted Total Debt',
        "inputs": ['Cash Accruals', 'Adjusted Total Debt'],
        "period": '+1 projection only',
    },
    "FR_FUT_TNW":            {
        "formula": 'Tangible Net Worth - DTA - financial instrument equity adjustment',
        "inputs": ['Tangible Net Worth', 'Deferred Tax Asset', 'Financial instrument adjustment'],
        "period": '+1 projection only',
    },
    "FF_CASH_DEBT":          {
        "formula": 'Cash and bank balances / Adjusted Total Debt',
        "inputs": ['Cash and bank balances', 'Adjusted Total Debt'],
        "period": 'latest historical',
    },
    "FF_BANK_REL":           {
        "formula": 'matrix(number of banks, relationship vintage)',
        "period": 'bank count and vintage',
    },
    "FF_GEARING_MULT":       {
        "formula": 'Debt / Equity',
        "inputs": ['Debt', 'Equity'],
        "period": 'latest historical',
    },
    "FR_LIQUIDITY_MULT":     {
        "formula": 'matrix(Cash/Debt,NCA/CPLTD,limit utilization)',
        "inputs": ['Cash', 'Debt', 'NCA', 'CPLTD', 'OD/CC utilization'],
        "period": 'latest historical',
    },
    "FR_WC_TREND_MULT":      {
        "formula": 'DSO + inventory days - payable days',
        "period": 'trend between comparable periods',
    },
    "AC_PAYMENT":            {},
    "AC_COVENANTS":          {},
    "AC_CHURN_UTIL":         {},
    "AC_CHEQUE":             {},
    "AC_ADHOC":              {},
    "AC_LCBG":               {},
    "AC_CIC":                {},
    "AC_CMR":                {},
    "PPIR_IRR":              {
        "formula": 'IRR(project net cash flows)',
        "period": 'project life / bank exposure period',
    },
    "PPIR_MIN_DSCR":         {
        "formula": 'minimum CFO / annual debt service while exposed',
        "period": 'project life / bank exposure period',
    },
    "PPIR_GEARING":          {
        "formula": 'total project debt / total project equity',
        "period": 'project life / bank exposure period',
    },
    "PPIR_BREAKEVEN":        {
        "formula": 'break-even sales / optimum-year sales',
        "period": 'project life / bank exposure period',
    },
    "PPIR_DSCR_SENS":        {
        "formula": 'minimum stressed CFO / debt service',
        "period": 'project life / bank exposure period',
    },
}


def measured(code, name, weight, opts, definition="", guidance="",
             conditional=False):
    """A parameter the MODEL measures and bands.

    Was `analyst`, keyed by a person. The methodology owner's decision is that
    everything is AI-scored and a human only overrides, and the REM's own
    exported prompts already asked a model to do exactly this: extract the
    inputs, calculate, and map the result to one band.

    `ai_measurement` rather than `ai_qualitative` because the task is a
    different one -- see the prompt renderer -- and because a screen that
    called a leverage ratio "qualitative" would mislead whoever read it.
    """
    out = {"parameter_code": code, "parameter_name": name,
           "parameter_type": "ai_measurement", "weight": weight,
           # Derived, never asserted: `mandatory` is the mirror of
           # allow_not_applicable, and the loader refuses a config where the
           # two disagree. Six parameters used to claim both.
           "mandatory": not conditional,
           "allow_not_applicable": conditional,
           "answer_options": opts,
           "review": {"human_review_required": True,
                      "escalate_if_option_in": [],
                      "self_consistency_samples": 1}}
    if definition:
        out["parameter_definition"] = definition
    # An explicit argument wins over the authored table; a measurement
    # parameter's guidance carries the adjusted-figure warning AND the
    # sensitivities specific to that ratio.
    authored = guidance or GUIDANCE.get(code, "")
    if authored:
        out["rating_guidance"] = authored
    block = MEASUREMENT.get(code)
    if block:
        out["measurement"] = dict(block)
    return out


# The old name, kept pointing at the new behaviour so the call sites below read
# as what they are. Nothing in this model is analyst-keyed any more.
analyst = measured


def multiplier(code, name, opts, definition, target, dimensions=None,
               guidance="", conditional=False):
    """A parameter whose option multiplies a node instead of scoring.

    `target` is the assumption to check: the REM states that these modify the
    assessment but not, in what was supplied, which component they modify.
    """
    out = {"parameter_code": code, "parameter_name": name,
           "parameter_type": "ai_qualitative",
           "multiplier_target": target, "mandatory": not conditional,
           # A multiplier the REM applies only to some cases is answered
           # not-applicable on the rest. Without this it would have to be
           # answered on every case, which would make a conditional
           # adjustment unconditional.
           "allow_not_applicable": conditional,
           "parameter_definition": definition,
           "answer_options": opts,
           "review": {"human_review_required": True,
                      "escalate_if_option_in": [],
                      "self_consistency_samples": 1}}
    authored = guidance or GUIDANCE.get(code, "")
    if authored:
        out["rating_guidance"] = authored
    if dimensions:
        out["objective_sub_parameters"] = dimensions
    return out


def analyst_multiplier(code, name, opts, definition, target,
                       conditional=False):
    """A multiplier the model measures. Same change as `measured`."""
    out = multiplier(code, name, opts, definition, target,
                     conditional=conditional)
    out["parameter_type"] = "ai_measurement"
    block = MEASUREMENT.get(code)
    if block:
        out["measurement"] = dict(block)
    return out


# ── industry risk ────────────────────────────────────────────────────────────
SEVEN = 1.0 / 7.0

IR_COMPANY = [
    qualitative(
        "IR_GOV_POLICY", "Impact of Government Policies", SEVEN,
        "Three-year government-policy impact on the industry",
        options((10, "Highly favorable and unambiguous; likely to continue"),
                (8, "Moderately favorable; positive profitability impact"),
                (6, "Neutral impact"),
                (4, "Negative influence"),
                (2, "Significantly negative influence"),
                (0, "Extremely unfavorable")),
        subs(("POLICY_DIRECTION", "Policy direction and explicit measures",
              "Identify enacted/proposed taxes, incentives, restrictions, "
              "subsidies or mandates and classify their direction."),
             ("PROFITABILITY_IMPACT", "Demonstrated cost or margin impact",
              "Extract quantified or explicitly described impact on input "
              "cost, pricing, demand or profitability."),
             ("POLICY_CERTAINTY", "Clarity, implementation status and continuity",
              "Assess whether measures are enacted, funded and likely to "
              "persist versus uncertain or temporary."),
             ("INDUSTRY_COVERAGE", "Breadth of industry impact",
              "Determine whether impact covers the industry broadly or only "
              "selected products/geographies."))),
    qualitative(
        "IR_TECH_CHANGE", "Impact of Change in Technology", SEVEN,
        "Impact of change in technology on the industry",
        options((10, "Least impact"), (8, "Marginal impact"),
                (6, "Moderate impact"), (4, "High impact"),
                (2, "Very high impact"), (0, "Extremely high impact")),
        subs(("OBSOLESCENCE", "Product/process obsolescence exposure",
              "Evidence of replacement, substitution or shortening technology "
              "cycles."),
             ("UPGRADE_CAPEX", "Upgrade capital and implementation burden",
              "Required capex, downtime, skills and implementation complexity."),
             ("ADOPTION_PACE", "Industry adoption pace",
              "Observed adoption by customers, peers or regulators and "
              "expected timing."),
             ("ADAPTABILITY", "Ability of industry participants to adapt",
              "Availability of vendors, skills, standards and viable upgrade "
              "paths."))),
    analyst(
        "IR_OPERATING_CYCLE", "Length of Operating Cycle", SEVEN,
        options((10, "<1 month"), (8, ">=1 and <2 months"),
                (6, ">=2 and <3 months"), (4, ">=3 and <4 months"),
                (2, ">=4 and <6 months"), (0, ">=6 months")),
        definition="Industry operating cycle: debtor days plus inventory days "
                   "less creditor days.",
        guidance="The REM computes this from industry figures, not the "
                 "borrower's own working capital. Band the industry cycle."),
    qualitative(
        "IR_DEMAND_SUPPLY", "Demand Supply Scenario", SEVEN,
        "Demand and supply balance over the assessment horizon",
        options((10, "Extremely favorable gap"), (8, "Positive/stable gap"),
                (6, "Marginal gap or slight overcapacity"),
                (4, "Moderate oversupply"), (2, "Serious oversupply"),
                (0, "Product outdated; structurally declining")),
        subs(("DEMAND_GROWTH", "Three-year demand growth outlook",
              "Quantified demand growth, order growth or consumption outlook."),
             ("CAPACITY_PIPELINE", "Existing capacity and committed additions",
              "Current capacity, utilization and commissioning pipeline."),
             ("BALANCE", "Demand-supply gap or overcapacity",
              "Explicit deficit, balance or excess-capacity conclusion with "
              "period."),
             ("SUBSTITUTION", "Replacement and substitution effects",
              "Evidence of replacement demand, product substitution or "
              "import/export effects."))),
    qualitative(
        "IR_COMPETITION", "Competition", SEVEN,
        "Structure and intensity of competition in the industry",
        options((10, "Monopoly; new entry unlikely"),
                (8, "Few large players; high capital barriers"),
                (6, "Fragmented; moderate barriers"),
                (4, "Many players; scope for entry"),
                (2, "Highly fragmented; replicable processes"),
                (0, "Extreme competition; near-zero barriers")),
        subs(("CONCENTRATION", "Number and share of leading participants",
              "Market-share concentration or documented fragmentation."),
             ("ENTRY_BARRIERS",
              "Capital, regulatory and technology entry barriers",
              "Minimum scale, approvals, investment and know-how required."),
             ("REPLICABILITY", "Ease of product/process replication",
              "Patents, know-how, distribution or commoditisation evidence."),
             ("PRICE_INTENSITY", "Pricing and margin competition",
              "Price wars, discounting, tender intensity or margin pressure."))),
    qualitative(
        "IR_ENVIRONMENT", "Environmental Issues", SEVEN,
        "Industry susceptibility to environmental regulation and action",
        options((10, "Extremely environment friendly"),
                (8, "Very low susceptibility"), (6, "Marginal susceptibility"),
                (4, "Moderate susceptibility"), (2, "High susceptibility"),
                (0, "Very high susceptibility")),
        subs(("POLLUTION_INTENSITY", "Pollution and resource intensity",
              "Emissions, effluent, waste, water or energy intensity."),
             ("REGULATORY_EXPOSURE", "Permits and environmental standards",
              "Applicable consents, tightening standards and compliance "
              "burden."),
             ("COMPLIANCE_COST", "Industry compliance cost",
              "Capex/opex needed to meet environmental requirements."),
             ("ADVERSE_EVENTS", "Closures, litigation or community action",
              "Documented notices, shutdowns, penalties, protests or "
              "litigation."))),
    qualitative(
        "IR_LIFECYCLE", "Stage in Industry Life Cycle", SEVEN,
        "Where the industry sits in its life cycle",
        options((10, "Mature with differentiation"), (8, "High sales growth"),
                (6, "Growth with channel expansion"),
                (4, "Early growth/brand building"),
                (2, "Introductory/undeveloped"),
                (0, "Declining/no sales growth")),
        subs(("GROWTH_RATE", "Sustained industry sales/volume growth",
              "Multi-year industry growth and trend direction."),
             ("PENETRATION", "Customer penetration and adoption",
              "Market penetration, awareness and remaining whitespace."),
             ("ENTRY_EXIT", "Entry, consolidation and exit pattern",
              "New entrants, consolidation, closures and competitive "
              "maturity."),
             ("INNOVATION_INVESTMENT",
              "Product development and capacity investment",
              "Innovation intensity, channel expansion and capacity "
              "additions."))),
]


# ── business risk ────────────────────────────────────────────────────────────
BR_COMPANY = [
    qualitative(
        "BR_COMP_ADV", "Competitive Advantage", 0.0875,
        "The borrower's own competitive position and its durability",
        options((10, "Monopoly or premium differentiated offering"),
                (8, "Limited alternatives/market leadership"),
                (6, "Few players; difficult replication"),
                (4, "High replication/substitution"),
                (2, "Large number of players/easy replication"),
                (0, "Extreme competition/aggressive price wars")),
        subs(("MARKET_POSITION", "Borrower market rank/share",
              "Entity-specific rank, share or leadership evidence."),
             ("DIFFERENTIATION", "Product/service differentiation",
              "Quality, niche, certification, brand, technology or "
              "criticality."),
             ("SUBSTITUTES", "Availability of close substitutes",
              "Number and strength of alternative suppliers/products."),
             ("PRICING_POWER", "Price premium and pass-through ability",
              "Evidence of premium, retention despite price changes or cost "
              "pass-through."))),
    qualitative(
        "BR_CUSTOMER_CONC", "Customer Concentration Risk", 0.0875,
        "Dependence on a small number of counterparties for revenue",
        options((10, "Minimal dependency; longstanding reputed customers"),
                (8, "Large base with medium/long contracts"),
                (6, "Fairly diverse; medium contracts"),
                (4, "Small base; few key relationships"),
                (2, "Top five >=70% revenue"),
                (0, "Single-customer dependence/no medium contract")),
        subs(("TOP1_SHARE", "Largest customer revenue share",
              "Latest revenue percentage from largest customer."),
             ("TOP5_SHARE", "Top five customer revenue share",
              "Latest revenue percentage from five largest customers."),
             ("CONTRACT_TENOR", "Contract and relationship durability",
              "Contract tenor, renewal history and relationship vintage."),
             ("REPLACEMENT_CAPACITY", "Ability to replace customer loss",
              "Pipeline, diversified channels and time/margin needed to "
              "replace lost business."))),
    qualitative(
        "BR_CUSTOMER_QUALITY", "Quality of Customers", 0.0875,
        "Credit quality and standing of the major buyers",
        options((10, "Major buyers representing 80% are large and reputed"),
                (8, "Major buyers representing 50% are large and reputed"),
                (6, "Major buyers representing 80% are midsized and reputed"),
                (4, "At least 20% of major buyers are reputed"),
                (0, "None of major buyers are renowned")),
        subs(("REPUTED_SHARE", "Revenue share from large/reputed buyers",
              "Percentage of revenue from independently evidenced large or "
              "reputed buyers."),
             ("CREDIT_QUALITY", "Independent buyer credit quality",
              "Ratings, listed status, government ownership or audited scale."),
             ("PAYMENT_RECORD", "Customer payment behaviour",
              "Receivable ageing, delays, disputes and write-offs by major "
              "buyers."),
             ("RELATIONSHIP_STABILITY",
              "Continuity of major-customer relationships",
              "Relationship duration, repeat orders and renewal evidence."))),
    analyst(
        "BR_REVENUE_STABILITY", "Stability of Revenue", 0.0875,
        options((10, "Consistent increase; >10% CAGR each year"),
                (8, "Consistent increase; >5% CAGR each year"),
                (6, "Marginal increase <5% consistently"),
                (4, "Stable within +/-2%"),
                (2, "Moderate decrease <10% or high fluctuation"),
                (0, "Steep decrease >10%")),
        definition="Turnover CAGR and year-on-year movement over the latest "
                   "three years.",
        guidance="Banded from net sales across three years. Both the CAGR and "
                 "the consistency matter: a good CAGR with one collapsing year "
                 "is high fluctuation, not consistent increase."),
    qualitative(
        "BR_KEY_FACTOR", "Availability of Key Factor of Production", 0.117,
        "Availability and security of the single most critical input",
        options((10, "Surplus availability; no future uncertainty"),
                (8, "Good availability; little uncertainty"),
                (6, "Average; future uncertain"),
                (4, "Some constraint/disadvantage"),
                (2, "Poor and worsening"),
                (0, "Frequent shutdown challenge")),
        subs(("CURRENT_AVAILABILITY", "Current availability of critical factor",
              "Quantity, quality and lead-time adequacy for the key factor."),
             ("SOURCE_CONCENTRATION", "Supplier/geography concentration",
              "Single-source, top-source and geographic dependence."),
             ("CONTRACT_COVER", "Committed supply or service coverage",
              "Contract period, minimum quantity and price protection."),
             ("DISRUPTION_HISTORY", "Shortage and shutdown history",
              "Frequency and duration of production disruption caused by the "
              "factor."))),
    qualitative(
        "BR_OTHER_FACTORS", "Availability of Other Factors of Production",
        0.078, "Availability of the material secondary factors of production",
        options((10, "Both excellent"),
                (8, "One good; lesser factor average"),
                (6, "Both average"), (4, "One average; lesser factor poor"),
                (2, "Important factor poor; other average"),
                (0, "Both major challenges")),
        subs(("FACTOR_ONE", "Availability of first material secondary factor",
              "Assess identified secondary factor using supply, quality and "
              "lead time."),
             ("FACTOR_TWO", "Availability of second material secondary factor",
              "Assess second factor on the same evidence dimensions."),
             ("SUBSTITUTABILITY", "Ability to substitute constrained factors",
              "Alternative inputs, suppliers, labour or energy arrangements."),
             ("DISRUPTION_IMPACT", "Operational impact of constraints",
              "Observed or expected downtime, cost increase or capacity "
              "loss."))),
    qualitative(
        "BR_RM_VOLATILITY", "Volatility in Raw Material Prices", 0.065,
        "Raw-material price volatility and the ability to pass it through",
        options((10, "<2% YoY variation"),
                (8, "Slight volatility; fully passed through"),
                (6, "Moderate fluctuation/manageable"),
                (4, "Volatile; majority passed through"),
                (2, "High volatility; partial pass-through"),
                (0, ">40% increase; no pass-through")),
        subs(("PRICE_VARIATION", "Observed raw-material price variation",
              "Year-on-year or intra-year movement for major materials."),
             ("COST_SHARE", "Raw-material share of operating cost",
              "Materiality of volatile inputs to cost structure."),
             ("PASS_THROUGH", "Contractual/observed pass-through ability",
              "Extent and lag of pricing adjustment."),
             ("MARGIN_EFFECT", "Demonstrated margin impact",
              "Relationship between input movement and operating margin."))),
    qualitative(
        "BR_ENV_RISK", "Environmental Risk", 0.065,
        "The borrower's own environmental exposure and mitigation",
        options((10, "Non-polluting or fully compliant with extreme measures"),
                (8, "Adequate measures"), (6, "Key measures"),
                (4, "Problems with partial measures"),
                (2, "Entity/cluster facing environmental problems"),
                (0, "No measures; agitations/closure threats")),
        subs(("ENTITY_EXPOSURE", "Entity pollution/resource exposure",
              "Plant-level emissions, effluent, waste, water and energy "
              "profile."),
             ("MITIGATION", "Implemented mitigation systems",
              "Treatment, recycling, monitoring, certification and capex."),
             ("COMPLIANCE", "Consent and compliance status",
              "Validity of approvals, inspections, notices and penalties."),
             ("INCIDENTS", "Environmental incidents and stakeholder action",
              "Spills, shutdowns, litigation, protests and remediation "
              "status.")),
        escalate=("O5", "O6")),
    analyst(
        "BR_CAPACITY_UTIL", "Capacity Utilization", 0.13,
        options((10, "Close to industry maximum"),
                (8, "Generally close to maximum"),
                (6, "Above average; bottlenecks prevent full"),
                (4, "Moderate; unlikely to change"),
                (2, "Low due to shortages/technology/imbalance"),
                (0, "Largely unutilized")),
        definition="Actual production against installed capacity, judged "
                   "against what the industry achieves.",
        guidance="Industry-relative, not absolute: 70% may be the practical "
                 "maximum in one industry and poor in another."),
    qualitative(
        "BR_TECHNOLOGY", "Nature of Technology Employed", 0.065,
        "Vintage, reliability and cost-competitiveness of the technology used",
        options((10, "Most advanced proven/cost effective"),
                (8, "Very good, proven and reliable"),
                (6, "Acceptable; better available"),
                (4, "Advanced but unproven"),
                (2, "Outdated/cost disadvantage"),
                (0, "Completely outdated")),
        subs(("VINTAGE", "Technology vintage versus industry",
              "Age and generation of principal production technology."),
             ("RELIABILITY", "Proven operating reliability",
              "Breakdowns, yields, uptime and operating track record."),
             ("COST_EFFICIENCY", "Unit-cost competitiveness",
              "Energy, labour, material yield and maintenance implications."),
             ("UPGRADE_PATH", "Obsolescence and upgrade plan",
              "Remaining useful relevance, planned upgrades and funding "
              "readiness.")),
        conditional=True),
    analyst(
        "BR_SUPPLIER_POWER", "Bargaining Power with Suppliers", 0.13,
        options((10, "Company buys >90% of supplier output"),
                (8, "75-90%"), (6, "60-75%"), (4, "50-60%"), (2, "25-50%"),
                (0, "<25%")),
        definition="The borrower's offtake as a share of its key supplier's "
                   "output.",
        guidance="Higher offtake share means more bargaining power, so the "
                 "scale runs the opposite way to a concentration measure."),
]


# ── financial risk ───────────────────────────────────────────────────────────
# The REM defines these over Annexure 1 ADJUSTED figures and 3:2:1 weighted
# averages. Annexure 1 was never supplied, and on the methodology owner's
# instruction these are computed from the figures AS REPORTED instead --
# "ignore adjusted numbers, use the direct numbers".
#
# That instruction is worth more than it sounds. With a known formula over
# known accounts, the six PAST ratios and two of the flexibility ones stop
# being ai_measurement and become numeric_derived: the ENGINE computes them
# from the confirmed financial submission, deterministically, with the
# arithmetic stored and replayable. Eight parameters carrying 1.0 of the
# financial silos' weight no longer depend on a model reading a number off a
# page correctly.
#
# WHAT STAYS ai_measurement, and why -- each of these is a real limit, not an
# oversight:
#   The six FUTURE ratios. Projections are not in the financial submission,
#   which holds historical periods only. Deriving them would need a projection
#   series the schema does not carry.
#   FR_LIQUIDITY_MULT. A matrix on three inputs at once, one of which is
#   average limit utilisation -- a bank-internal figure, not an account.
#   FR_WC_TREND_MULT. Needs inventory, receivable and payable DAYS over two
#   periods; the chart of accounts has none of the three.
#   FF_BANK_REL. A count of lenders and their vintage. Not a financial ratio.
#
# BAND CONVENTIONS DIFFER BY PARAMETER IN THE REM, and both are honoured
# exactly. Interest cover, ROCE, leverage and net worth are stated as
# ">=x and <y" -- [lower, upper), which is max_exclusive. Operating margin is
# stated as ">x and <=y" -- (lower, upper], which is max_inclusive. Expressing
# the second with the first puts a figure landing exactly on a threshold in
# the wrong band, one notch out, and only ever on the boundary -- which is
# precisely where a figure rounded to two places in a statement lands.
_FIN_BANDS = {
    "OP_MARGIN": ((0, "<=1.84%"), (2, ">1.84% and <=4.62%"),
                  (4, ">4.62% and <=7.4%"), (6, ">7.4% and <=16%"),
                  (8, ">16% and <=24%"), (10, ">24%")),
    "INT_COVER": ((0, "<0.96"), (2, ">=0.96 and <1.5"), (4, ">=1.5 and <2.01"),
                  (6, ">=2.01 and <4.5"), (8, ">=4.5 and <6.95"),
                  (10, ">=6.95")),
    "ROCE": ((0, "<2.83%"), (2, ">=2.83% and <11.22%"),
             (4, ">=11.22% and <15%"), (6, ">=15% and <18%"),
             (8, ">=18% and <24%"), (10, ">=24%")),
    "TD_TNW": ((0, ">=7.75 or <0"), (2, ">=5 and <7.75"),
               (4, ">=2.45 and <5"), (6, ">=1.5 and <2.45"),
               (8, ">=0.6 and <1.5"), (10, ">=0 and <0.6")),
    "NCA_TD": ((0, "<=0"), (2, ">0 and <0.06"), (4, ">=0.06 and <0.12"),
               (6, ">=0.12 and <0.18"), (8, ">=0.18 and <0.46"),
               (10, ">=0.46")),
    "TNW": ((0, "<50 lakhs"), (2, ">=50 and <165 lakhs"),
            (4, ">=165 and <501 lakhs"), (6, ">=501 and <1000 lakhs"),
            (8, ">=1000 and <4401 lakhs"), (10, ">=4401 lakhs")),
}
_FIN_DEFS = {
    "OP_MARGIN": ("Operating Margin", "Operating PBITDA / Net Sales", 0.1),
    "INT_COVER": ("Interest Coverage", "Adjusted PBITDA / Adjusted Interest",
                  0.18),
    "ROCE": ("ROCE",
             "Annualized adjusted EBIT / Adjusted Capital Employed", 0.18),
    "TD_TNW": ("Total Debt to Tangible Net Worth",
               "Adjusted Total Debt / Adjusted Tangible Net Worth", 0.18),
    "NCA_TD": ("NCA to Total Debt", "Cash Accruals / Adjusted Total Debt",
               0.18),
    "TNW": ("Tangible Net Worth",
            "Tangible Net Worth less DTA less financial-instrument equity "
            "adjustment", 0.18),
}


# Formula, the accounts it needs, and the bands -- ascending by threshold, so
# the option codes run worst-first for a higher-is-better ratio and best-first
# for a lower-is-better one. `options()` mints O1 for the best score, so these
# code lists are the reverse of _FIN_BANDS above and are written out rather
# than derived: a silent reversal here would score every borrower upside down.
_DERIVED = {
    "FR_PAST_OP_MARGIN": {
        "formula": "ratio.sme_operating_margin_pct",
        "accounts": ["EBITDA", "REVENUE"],
        # ">x and <=y" -- inclusive upper.
        "bands": [("i", 1.84, "O6"), ("i", 4.62, "O5"), ("i", 7.4, "O4"),
                  ("i", 16, "O3"), ("i", 24, "O2"), ("open", None, "O1")],
    },
    "FR_PAST_INT_COVER": {
        "formula": "ratio.sme_interest_coverage",
        "accounts": ["EBITDA", "INTEREST_EXPENSE"],
        # ">=x and <y" -- exclusive upper.
        "bands": [("e", 0.96, "O6"), ("e", 1.5, "O5"), ("e", 2.01, "O4"),
                  ("e", 4.5, "O3"), ("e", 6.95, "O2"), ("open", None, "O1")],
    },
    "FR_PAST_ROCE": {
        "formula": "ratio.sme_roce_pct",
        "accounts": ["EBIT", "TOTAL_EQUITY", "TOTAL_DEBT"],
        "bands": [("e", 2.83, "O6"), ("e", 11.22, "O5"), ("e", 15, "O4"),
                  ("e", 18, "O3"), ("e", 24, "O2"), ("open", None, "O1")],
    },
    "FR_PAST_TD_TNW": {
        "formula": "ratio.sme_total_debt_to_tangible_net_worth",
        "accounts": ["TOTAL_DEBT", "TANGIBLE_NET_WORTH"],
        # LOWER is better here, so the codes ascend. The REM's worst band is
        # ">=7.75 OR <0" -- two disjoint ranges -- and a band list carries one
        # upper bound each, so the NEGATIVE half is a leading band mapped to
        # the same option code. Without it a negative tangible net worth falls
        # into the first band and scores BEST, which is the single worst
        # arithmetic error this parameter could make.
        "bands": [("e", 0, "O6"),
                  ("e", 0.6, "O1"), ("e", 1.5, "O2"), ("e", 2.45, "O3"),
                  ("e", 5, "O4"), ("e", 7.75, "O5"), ("open", None, "O6")],
    },
    "FR_PAST_NCA_TD": {
        "formula": "ratio.sme_nca_to_total_debt",
        "accounts": ["PROFIT_AFTER_TAX", "DEPRECIATION", "TOTAL_DEBT"],
        # "<=0" then ">0 and <0.06": the zero boundary is INCLUSIVE in the
        # worst band and the rest are exclusive.
        "bands": [("i", 0, "O6"), ("e", 0.06, "O5"), ("e", 0.12, "O4"),
                  ("e", 0.18, "O3"), ("e", 0.46, "O2"), ("open", None, "O1")],
    },
    "FR_PAST_TNW": {
        "formula": "ratio.sme_tangible_net_worth",
        "accounts": ["TANGIBLE_NET_WORTH"],
        # An ABSOLUTE amount in LAKHS, not a ratio. The submission's unit must
        # match: a statement in crores against these bands misstates it by a
        # factor of a hundred.
        "bands": [("e", 50, "O6"), ("e", 165, "O5"), ("e", 501, "O4"),
                  ("e", 1000, "O3"), ("e", 4401, "O2"), ("open", None, "O1")],
    },
}


def _derive(param):
    """Turn an analyst-banded financial parameter into an engine-derived one.

    The option codes, descriptions and weight are untouched: only HOW the
    option is reached changes. That is what keeps decisions and eval labels
    recorded against this parameter comparable across the switch.
    """
    spec = _DERIVED.get(param["parameter_code"])
    if spec is None:
        return param
    bands = []
    for kind, bound, code in spec["bands"]:
        if kind == "open":
            bands.append({"max_exclusive": None, "option_code": code})
        elif kind == "i":
            bands.append({"max_inclusive": bound, "option_code": code})
        else:
            bands.append({"max_exclusive": bound, "option_code": code})
    codes = {o["code"] for o in param["answer_options"]}
    unknown = {b["option_code"] for b in bands} - codes
    if unknown:
        raise SystemExit("%s: bands name options that do not exist: %s"
                         % (param["parameter_code"], sorted(unknown)))
    out = dict(param)
    out["parameter_type"] = "numeric_derived"
    out["formula"] = spec["formula"]
    out["required_accounts"] = list(spec["accounts"])
    out["basis"] = "consolidated"
    out["bands"] = bands
    out.pop("measurement", None)     # the engine computes it; no prose formula
    out["rating_guidance"] = DERIVED_GUIDANCE
    return out


DERIVED_GUIDANCE = (
    "COMPUTED BY THE ENGINE, not by a model and not keyed by an analyst. The "
    "formula runs over the figures AS REPORTED in the confirmed financial "
    "submission -- on the methodology owner's instruction to use the direct "
    "numbers rather than the REM's Annexure 1 adjusted basis, which was never "
    "supplied. The arithmetic and every operand are stored, so the band is "
    "reproducible and the replay test fails on any drift. There is nothing "
    "here for a model to judge: if the figure looks wrong the fix is a "
    "financial correction, which supersedes the whole submission and re-runs "
    "the gates, not an override on this parameter. WHAT THIS IS NOT: the "
    "REM's adjusted figure. Where an adjustment would move the ratio across a "
    "band -- a revaluation reserve in net worth, capitalised interest, a "
    "one-off in operating profit -- the derived answer differs from the REM's "
    "and the difference is not visible in the band. That is the accepted cost "
    "of the direct-numbers decision and it is recorded as an assumption."
)


def _financial(prefix, key, period_rule):
    name, formula, weight = _FIN_DEFS[key]
    return analyst(
        "%s_%s" % (prefix, key), "%s %s" % (prefix.split("_")[-1].title(), name),
        weight, options(*_FIN_BANDS[key]),
        definition="%s. %s." % (formula, period_rule),
        guidance="Compute the ratio per REM Annexure 1 and band it. The "
                 "adjusted-figure definitions are not implemented here, so "
                 "this is keyed by the analyst rather than derived -- do not "
                 "read the option back as a computed value.")


PAST_RULE = "Past three years weighted 3:2:1 with the REM's conservative cap"
LATEST_RULE = "Latest audited year only"
FUTURE_RULE = "Simple average of +1 and +2; +1 alone if +2 is unavailable"
PLUS_ONE_RULE = "+1 projection only"

# Every past ratio is engine-derived. The period rule still describes what the
# REM asks for; the engine computes on the submission's confirmed period, and
# the 3:2:1 weighted average the REM specifies is NOT implemented -- see the
# assumption. That divergence is in the definition text on each parameter.
FR_PAST = [
    _derive(_financial("FR_PAST", "OP_MARGIN", PAST_RULE)),
    _derive(_financial("FR_PAST", "INT_COVER", PAST_RULE)),
    _derive(_financial("FR_PAST", "ROCE", PAST_RULE)),
    _derive(_financial("FR_PAST", "TD_TNW", PAST_RULE)),
    _derive(_financial("FR_PAST", "NCA_TD", LATEST_RULE)),
    _derive(_financial("FR_PAST", "TNW", LATEST_RULE)),
]

FR_FUTURE = [
    _financial("FR_FUT", "OP_MARGIN", FUTURE_RULE),
    _financial("FR_FUT", "INT_COVER", FUTURE_RULE),
    _financial("FR_FUT", "ROCE", FUTURE_RULE),
    _financial("FR_FUT", "TD_TNW", FUTURE_RULE),
    _financial("FR_FUT", "NCA_TD", PLUS_ONE_RULE),
    _financial("FR_FUT", "TNW", PLUS_ONE_RULE),
    multiplier(
        "FR_PROJECTION_EFFECT", "Effectiveness of Projections",
        options((1.0, "Reasonable and acceptable"),
                (0.8, "Optimistic to some extent"),
                (0.6, "Very rosy and unreasonable")),
        "Whether the projections the future financials rest on are credible",
        target="FR_FUTURE",
        dimensions=subs(
            ("ASSUMPTIONS", "Support for key assumptions",
             "Evidence for volume, price, margin, capex and working-capital "
             "assumptions."),
            ("HISTORICAL_ACCURACY", "Past forecast versus actual achievement",
             "Compare prior projections with audited actuals."),
            ("INDUSTRY_ALIGNMENT",
             "Consistency with documented industry outlook",
             "Compare assumptions with supplied sector evidence."),
            ("INTERNAL_CONSISTENCY", "Cross-statement consistency",
             "Check sales, capacity, funding, interest, tax and cash-flow "
             "consistency."))),
    multiplier(
        "FR_MEET_PROJ", "Ability to Meet Projections",
        options((1.0, "Actuals meet projections"),
                (0.8, "Actuals below 90% of topline or PBT")),
        "Whether past projections were actually met. Review cases only.",
        target="FR_FUTURE", conditional=True,
        dimensions=subs(
            ("TOPLINE_ACHIEVEMENT", "Actual revenue versus projection",
             "Actual/projection percentage for comparable period."),
            ("PBT_ACHIEVEMENT", "Actual PBT versus projection",
             "Actual/projection percentage and shortfall cause."),
            ("CASHFLOW_ACHIEVEMENT",
             "Actual accrual/cash flow versus projection",
             "Compare projected versus actual cash generation."),
            ("RECURRING_VARIANCE", "Persistence and direction of misses",
             "Frequency and direction across available review periods."))),
]

FR_FLEX = [
    analyst(
        "FF_CASH_DEBT", "Cash to Debt", 0.4,
        options((0, "<5%"), (2, ">=5% and <7.5%"), (4, ">=7.5% and <10%"),
                (6, ">=10% and <12.5%"), (8, ">=12.5% and <15%"),
                (10, ">=15%")),
        definition="Cash and bank balances / Adjusted Total Debt, latest "
                   "historical.",
        guidance="Per REM Annexure 1; keyed rather than derived."),
    qualitative(
        "FF_MGMT_RAISE", "Management Competence to Raise Funds", 0.3,
        "Demonstrated ability and willingness to bring in funds when needed",
        options((10, "High ability and proven infusion track record"),
                (7, "Good ability; HNW promoters and funds brought when "
                    "required"),
                (4, "Fair ability; average net worth but market access"),
                (0, "Limited/no ability or unwilling")),
        subs(("PROMOTER_CAPACITY", "Promoter liquid financial capacity",
              "Verified net worth, liquidity and encumbrance."),
             ("INFUSION_RECORD", "Past equity/unsecured-fund infusion",
              "Amount, timing and fulfilment of commitments."),
             ("GROUP_SUPPORT", "Group funding capacity and record",
              "Group liquidity and documented support actions."),
             ("MARKET_ACCESS", "Demonstrated debt/equity market access",
              "Completed issuances, lender breadth and undrawn funding."))),
    analyst(
        "FF_BANK_REL", "Banking Relationships", 0.3,
        options((10, "3+ banks >10 years"), (9, "3+ banks, 5-10 years"),
                (8, "2-3 banks >10 years"), (7, "2-3 banks, 5-10 years"),
                (6, "1 bank >10 years; or 3+ banks, 3-5 years"),
                (4, "3+ banks <3 years"),
                (3, "1 bank, 5-10 years; or 2-3 banks, 3-5 years"),
                (1, "2-3 banks <3 years"),
                (0, "1 bank and vintage <=5 years")),
        definition="Number of banking relationships against their vintage.",
        guidance="A matrix in the REM: read both the count and the vintage, "
                 "then take the cell. Options are ordered best first, so the "
                 "score order is not the REM's row order."),
]

FR_MODIFIERS = [
    multiplier(
        "FR_ACCOUNTING_QUALITY", "Accounting Quality",
        options((1.0, "Detailed notes"), (0.95, "Notes not detailed"),
                (0.9, "Auditor qualifications")),
        "Quality and completeness of the financial disclosure relied on",
        target="FINANCIAL",
        dimensions=subs(
            ("AUDIT_OPINION", "Audit opinion and qualifications",
             "Qualifications, emphasis, disclaimer or adverse opinion."),
            ("NOTE_DEPTH", "Detail and reconciliation of notes",
             "Segment, debt, related-party and contingency disclosures."),
            ("POLICY_CONSISTENCY", "Accounting-policy consistency",
             "Policy changes, restatements and comparability."),
            ("CONTROL_SIGNALS", "Control and governance signals",
             "Auditor changes, delays, control weaknesses and regulator "
             "observations."))),
    multiplier(
        "FR_CONTINGENT_LIAB", "Contingent Liabilities",
        options((1.0, "No likely materialization"),
                (0.9, "Likely impact <10% of net worth"),
                (0.8, "Likely impact >10% of net worth")),
        "Contingent liabilities weighed against tangible net worth",
        target="FINANCIAL",
        dimensions=subs(
            ("PROBABILITY", "Likelihood of crystallisation",
             "Legal/tax status, counsel/auditor view and stage."),
            ("QUANTUM", "Exposure as percentage of tangible net worth",
             "Compute supported maximum or likely exposure/TNW."),
            ("TIMING", "Expected resolution horizon",
             "Appeal stage, due dates and near-term triggers."),
            ("MITIGANTS", "Insurance, indemnity or provision coverage",
             "Verified provisions, insurance, escrow or indemnity."))),
    multiplier(
        "FR_FOREX", "Forex and Repatriation Risk",
        options((1.05, "No risk or fully hedged"),
                (1.0, "No significant risk; hedging used"),
                (0.9, "Significant unhedged risk")),
        "Unhedged currency exposure. Applies where exports exceed 40% of "
        "sales.",
        target="FINANCIAL", conditional=True,
        dimensions=subs(
            ("NET_EXPOSURE", "Net unhedged currency exposure",
             "Foreign-currency inflows less outflows and natural hedge."),
            ("HEDGE_COVER", "Hedge percentage and tenor",
             "Coverage, instruments and maturity alignment."),
            ("VOLATILITY_IMPACT", "Observed earnings/cash-flow sensitivity",
             "Quantified forex gains/losses or sensitivity."),
            ("REPATRIATION", "Country convertibility/repatriation exposure",
             "Explicit restrictions, delays and country concentration."))),
    analyst_multiplier(
        "FF_GEARING_MULT", "Gearing Multiplier to Financial Flexibility",
        options((1.1, "<1"), (1.0, "1 to 3.5"), (0.8, ">3.5 or <0")),
        "Debt to equity, latest historical.", target="FR_FLEX"),
    analyst_multiplier(
        "FR_LIQUIDITY_MULT", "Liquidity Assessment",
        options((1.16, "Cash/debt >0.25, NCA/CPLTD >5, utilization <0.75"),
                (1.0, "All other scenarios"),
                (0.84, "Cash/debt <0.035, NCA/CPLTD <1, utilization >0.9")),
        "A matrix over cash/debt, NCA/CPLTD and limit utilization.",
        target="FINANCIAL"),
    analyst_multiplier(
        "FR_WC_TREND_MULT", "Working Capital Cycle Trend",
        options((1.1, "Cycle reduces by minimum 10%"),
                (1.0, "Stable within 10%"),
                (0.9, "Cycle increases by minimum 10%")),
        "Debtor plus inventory less payable days, trend between comparable "
        "periods.", target="FINANCIAL"),
]


# ── management risk ──────────────────────────────────────────────────────────
MR_COMPANY = [
    qualitative(
        "MR_CONSTITUTION", "Constitution of Borrower", 0.12,
        "Legal constitution of the borrower and how long it has held it",
        options((10, "Limited company >10 years"),
                (8, "Limited company >5 and <10 years"),
                (6, "Limited company <5 years or established partnership "
                    ">5 years"),
                (4, "Partnership <5 years and agreeable to convert"),
                (2, "Partnership <5 years and not agreeable"),
                (0, "All other")),
        subs(("LEGAL_FORM", "Current legal constitution",
              "Verified company/partnership/proprietorship form."),
             ("ENTITY_AGE", "Years since incorporation/formation",
              "Compute from verified formation date."),
             ("PARTNERSHIP_AGE", "Years under current partnership",
              "Applicable relationship vintage."),
             ("CONVERSION_COMMITMENT", "Documented willingness to convert",
              "Board/partner resolution or formal commitment where "
              "relevant."))),
    qualitative(
        "MR_EXPERIENCE", "Years of Experience in Same Business", 0.2,
        "Depth of the management team's experience in this line of business",
        options((10, "Top management 15+ years"),
                (8, "Top management 10+ years"),
                (6, "Balanced or 5-10 years"), (4, "Marginally experienced"),
                (2, "Promoters <5 years"), (0, "No prior sector experience")),
        subs(("PROMOTER_TENURE", "Promoter years in same business",
              "Verified years for active promoters."),
             ("KEY_MGMT_TENURE", "Senior-management sector tenure",
              "Relevant experience of CEO/CFO/operations heads."),
             ("BALANCE", "Breadth across functions",
              "Coverage of finance, operations, sales and technology."),
             ("CYCLE_RECORD", "Performance through an adverse cycle",
              "Documented continuity and outcomes in downturn/stress."))),
    qualitative(
        "MR_SUCCESSION", "Management Succession Plans", 0.1,
        "Continuity of leadership and dependence on individuals",
        options((10, "Large managerial pool; low key-person dependence"),
                (8, "Little risk of infighting"),
                (6, "Fair dependence on present leadership"),
                (4, "Uncertain future roles"),
                (2, "Group infighting/continuity concern"),
                (0, "Legal ownership battles affecting operations")),
        subs(("SUCCESSOR_IDENTIFIED", "Identified and prepared successor",
              "Named successor with role/readiness evidence."),
             ("SECOND_LINE", "Depth of professional second line",
              "Coverage and tenure of key functions."),
             ("KEY_PERSON_DEPENDENCE", "Operational dependence on individuals",
              "Concentration of approvals, relationships and know-how."),
             ("OWNERSHIP_ALIGNMENT", "Family/ownership role clarity",
              "Documented roles, agreements, disputes and continuity "
              "arrangements."))),
    qualitative(
        "MR_CREDENTIALS", "Promoter Credentials and Background", 0.18,
        "The promoters' integrity, reputation and dealings with stakeholders",
        options((10, "Very high reputation and integrity"),
                (8, "Well respected and ethical"),
                (6, "Reputation but weaker transparency"),
                (4, "Limited reputation/customer-creditor dissatisfaction"),
                (2, "Integrity suspect"),
                (0, "Severely lacking integrity/bad track record")),
        subs(("INTEGRITY_RECORD", "Integrity and legal/regulatory record",
              "Verified fraud, wilful-default, regulatory or criminal adverse "
              "evidence."),
             ("STAKEHOLDER_RECORD", "Customer, supplier and creditor record",
              "Disputes, unpaid obligations and relationship evidence."),
             ("TRANSPARENCY", "Disclosure and cooperation quality",
              "Timeliness, completeness and consistency of information."),
             ("REPUTATION", "Independent reputation evidence",
              "Rating reports, lender references and documented market "
              "standing.")),
        escalate=("O5", "O6")),
    qualitative(
        "MR_TECH_SKILLS", "Management Competence and Technical Skills", 0.1,
        "Technical and managerial competence, systems and bench strength",
        options((10, "Exceptional qualifications/competitive edge"),
                (8, "Demonstrated difficult-period performance and strong "
                    "second line"),
                (6, "Qualified but decision-making improvement needed"),
                (4, "Below industry leaders"),
                (2, "Faulty decisions/underqualified/outdated systems"),
                (0, "Very poor management driving decline")),
        subs(("QUALIFICATIONS", "Role-relevant qualifications and experience",
              "Verified education/certification and sector experience."),
             ("EXECUTION", "Operating and strategic execution record",
              "Delivery on capex, growth, margins and remediation."),
             ("SYSTEMS", "Management information and control systems",
              "MIS, ERP, costing, budgeting and risk controls."),
             ("SECOND_LINE", "Technical and managerial bench strength",
              "Qualified functional heads and delegation."))),
    qualitative(
        "MR_POLICY", "Business and Financial Policy", 0.3,
        "How aggressively the borrower funds and expands",
        options((10, "Extremely conservative; phased related diversification"),
                (8, "Conservative; no aggressive debt expansion"),
                (6, "Significant expansions; moderate-high leverage"),
                (4, "High gearing; needs control"),
                (2, "Reckless expansion/high gearing"),
                (0, "Highly risk-prone debt-funded unrelated expansion")),
        subs(("LEVERAGE_APPETITE", "Debt and gearing policy",
              "Leverage targets, covenant headroom and funding mix."),
             ("CAPEX_DISCIPLINE", "Expansion and acquisition discipline",
              "Phase, return thresholds and completion record."),
             ("DIVERSIFICATION", "Related versus unrelated diversification",
              "Strategic adjacency and management capability."),
             ("DISTRIBUTIONS_RPT",
              "Dividend and related-party funding discipline",
              "Withdrawals, loans, guarantees and cash leakage."))),
]


# ── account conduct ──────────────────────────────────────────────────────────
# Every one of these is read off a bank statement or a bureau report. None is
# derivable from the financial statements, so all are analyst-keyed.
ACCOUNT_CONDUCT = [
    analyst("AC_PAYMENT", "Payment Track Record, Past 3 Years", 0.2,
            options((10, "All obligations on/before due date"),
                    (7, "<=30-day delays, up to 2 instances"),
                    (5, "<=30-day delays >2 or one <=60-day delay"),
                    (3, "<=60-day delays, up to 3"),
                    (2, "<=60-day delays >3"), (0, "All other/default")),
            definition="Delays in servicing obligations over three years."),
    analyst("AC_COVENANTS", "Compliance with Disbursement Covenants", 0.15,
            options((10, "25% financial covenant buffer and full "
                        "non-financial compliance"),
                    (6, "All other scenarios"), (0, "Breach")),
            definition="Covenant compliance. Review cases only.",
            conditional=True),
    analyst("AC_CHURN_UTIL", "Average Churn vs Limit Utilization", 0.1,
            options((10, "Churn >75%, utilization <=50%"),
                    (8, "Churn >75%, utilization 50-75%; or churn 50-75%, "
                        "utilization <=50%"),
                    (7, "Churn >75%, utilization 75-90%"),
                    (6, "Churn 50-75%, utilization 50-75%"),
                    (5, "Churn 50-75%, utilization 75-90%"),
                    (4, "Churn 25-50%, utilization <=50%; or churn >75%, "
                        "utilization >90%"),
                    (2, "Other specified intermediate cells"),
                    (0, "Low churn with high utilization")),
            definition="Account churn against working-capital limit "
                       "utilization.", conditional=True),
    analyst("AC_CHEQUE", "Inward Cheque Returns, Last 6 Months", 0.1,
            options((10, "No cheque bounce"), (5, "One cheque bounce"),
                    (0, "More than one")),
            definition="Inward cheque returns in the last six months."),
    analyst("AC_ADHOC", "Adhoc Limits or TODs, Last 12 Months", 0.1,
            options((10, "No instance"), (8, "One"), (6, "Two"), (4, "Three"),
                    (2, "Four"), (0, "More than four")),
            definition="Ad-hoc limits or temporary overdrafts. Review cases "
                       "only.", conditional=True),
    analyst("AC_LCBG", "LC/BG Devolvement, Last 12 Months", 0.1,
            options((10, "None"), (5, "One"), (0, "More than one")),
            definition="Devolvement of letters of credit or guarantees. "
                       "Review cases only.", conditional=True),
    analyst("AC_CIC", "Average Promoter CIC Score", 0.15,
            options((10, ">=825"), (8, ">=800 and <825"),
                    (6, ">=775 and <800"), (4, ">=750 and <775"),
                    (2, ">=700 and <750"), (0, "<700")),
            definition="Average consumer bureau score across the promoters."),
    analyst("AC_CMR", "CMR or Experian Commercial Score", 0.1,
            options((10, "CMR1 or Experian10"),
                    (7, "CMR2-3 or Experian8-9"),
                    (5, "CMR4-5 or Experian6-7"),
                    (3, "CMR6-7 or Experian4-5"),
                    (0, "CMR8-10 or Experian1-3")),
            definition="Commercial bureau rank for the entity.",
            conditional=True),
]


# ── project implementation risk ──────────────────────────────────────────────
PIR = [
    qualitative(
        "PIR_EXEC", "Promoter Ability to Execute Project", 0.134,
        "The promoter's demonstrated record of completing similar projects",
        options((10, ">2 similar projects completed"),
                (7.5, "<=2 similar projects successful"),
                (5, ">1 smaller half-size projects successful"),
                (2.5, "Similar projects with significant delays"),
                (0, "All other")),
        subs(("SIMILAR_PROJECTS", "Number of completed similar projects",
              "Verified count of comparable completed projects."),
             ("SCALE_COMPARABILITY",
              "Size/complexity relative to current project",
              "Compare capacity, cost and technology."),
             ("DELIVERY_RECORD", "Historical time and cost performance",
              "Documented overruns and completion outcomes."),
             ("PROJECT_TEAM", "Dedicated project-management capability",
              "EPC/PMC team, key personnel and governance."))),
    qualitative(
        "PIR_CLEAR", "Clearances", 0.067,
        "Status of the statutory and regulatory clearances the project needs",
        options((10, "All relevant clearances obtained"),
                (8, "All critical and most significant obtained"),
                (6, "Few critical pending but likely soon"), (4, "Midway"),
                (2, "Majority critical pending"),
                (0, "None; extreme difficulty")),
        subs(("CRITICAL_CLEARANCES", "Critical approvals obtained",
              "Count and status of land, environment, construction and sector "
              "approvals."),
             ("OTHER_CLEARANCES", "Non-critical approvals obtained",
              "Status of remaining prescribed approvals."),
             ("DEPENDENCIES", "Conditions and linked dependencies",
              "Preconditions, litigation and sequencing dependencies."),
             ("TIMELINE", "Expected completion timing",
              "Documented target dates versus project schedule."))),
    qualitative(
        "PIR_CAPACITY", "Time to Optimum Capacity Utilization", 0.067,
        "How long the project takes to reach its designed utilization",
        options((10, "Extremely low"), (7.5, "Moderately low"),
                (5, "Average"), (2.5, "Moderately high"),
                (0, "Extremely high")),
        subs(("RAMP_CURVE", "Documented utilization ramp-up curve",
              "Time from commissioning to targeted utilization."),
             ("OFFTAKE", "Customer/offtake readiness",
              "Contracts, orders and channel readiness."),
             ("PROCESS_STABILISATION", "Trial and stabilization period",
              "Commissioning, yield and certification requirements."),
             ("RESOURCE_READINESS", "Input and workforce readiness",
              "Raw material, utilities and staffing for ramp-up."))),
    qualitative(
        "PIR_COMPLEX", "Project Complexity", 0.1005,
        "Technical, site and contractual complexity of the project",
        options((10, "Extremely low difficulty"),
                (7, "Few complexities; no significant slippage"),
                (3, "Moderately high complexity"),
                (0, "Extremely complicated; completion affected")),
        subs(("TECH_COMPLEXITY", "Technology novelty and integration",
              "Proven/unproven technology and integration interfaces."),
             ("SITE_COMPLEXITY", "Site and civil-work complexity",
              "Geology, access, relocation and logistics."),
             ("CONTRACT_INTERFACES", "Number and clarity of interfaces",
              "EPC packages, responsibility gaps and coordination."),
             ("EXECUTION_DEPENDENCIES", "External execution dependencies",
              "Imports, approvals, utilities and third parties."))),
    qualitative(
        "PIR_DURATION", "Expected or Balance Project Duration", 0.1005,
        "Remaining implementation period",
        options((10, "<6 months"), (7.5, ">=6 and <12 months"),
                (5, ">=12 and <24 months"), (2.5, ">=24 and <36 months"),
                (0, ">=36 months")),
        subs(("BALANCE_MONTHS", "Verified balance implementation months",
              "Months from assessment to scheduled completion."),
             ("CRITICAL_PATH", "Critical-path realism",
              "Milestone sequence, float and dependencies."),
             ("PROCUREMENT_LEAD", "Long-lead equipment status",
              "Orders, manufacturing and delivery dates."),
             ("CONTINGENCY", "Schedule contingency",
              "Explicit buffer relative to remaining risks."))),
    qualitative(
        "PIR_COST_OVERRUN", "Expected Cost Overrun", 0.1005,
        "Expected overrun against the approved project cost",
        options((10, "None"), (7.5, ">0 and <=10%"), (5, ">10% and <=25%"),
                (2.5, ">25% and <=40%"), (0, ">40%")),
        subs(("COST_TO_COMPLETE", "Latest cost-to-complete estimate",
              "Reconciled estimate versus approved project cost."),
             ("COMMITTED_COST", "Contracted versus uncommitted cost",
              "Share fixed/awarded and residual exposure."),
             ("CONTINGENCY", "Available cost contingency",
              "Unutilized contingency relative to risks."),
             ("FUNDING_PLAN", "Funding of identified overrun",
              "Tied-up promoter/debt support for overrun.")),
        conditional=True),
    qualitative(
        "PIR_TIME_OVERRUN", "Expected Time Overrun", 0.1005,
        "Expected overrun against the approved schedule",
        options((10, "On stipulated time"), (7.5, ">0 and <=10%"),
                (5, ">10% and <=15%"), (2.5, ">15% and <=25%"), (0, ">25%")),
        subs(("SCHEDULE_VARIANCE", "Current schedule variance",
              "Elapsed delay versus approved schedule."),
             ("MILESTONE_STATUS", "Critical milestone completion",
              "Planned versus actual milestone dates."),
             ("RECOVERY_PLAN", "Credible recovery actions",
              "Resources, revised contracts and approvals."),
             ("RESIDUAL_RISK", "Remaining delay drivers",
              "Unresolved critical-path dependencies.")),
        conditional=True),
    qualitative(
        "PIR_FIN_CLOSE", "Financial Closure", 0.165,
        "How much of the project funding is actually tied up",
        options((10, "Fully tied"), (8, ">70%, very minor hurdles"),
                (6, ">70%, moderate hurdles"), (4, "50-70%"), (2, "<50%"),
                (0, "No funds tied")),
        subs(("DEBT_TIED", "Debt facilities sanctioned/documents executed",
              "Percentage of required debt tied up."),
             ("EQUITY_TIED", "Promoter equity commitment and infusion",
              "Committed and infused equity percentage."),
             ("DISBURSEMENT_CONDITIONS", "Conditions precedent status",
              "Material undischarged conditions."),
             ("RESIDUAL_GAP", "Unfunded gap and closure timeline",
              "Amount, source and documented closure date."))),
    qualitative(
        "PIR_FIN_FLEX", "Sponsor Financial Flexibility", 0.165,
        "The sponsor's capacity to fund shortfalls in the project",
        options((10, "Financially strong enough"),
                (8, "Internal/group cash flows"), (6, "Divestment/IPO/FPO"),
                (4, "Moderate ability"),
                (2, "Contribution through external debt instruments"),
                (0, "Limited visibility/inability")),
        subs(("SPONSOR_LIQUIDITY", "Sponsor liquid resources",
              "Verified cash, investments and unencumbered assets."),
             ("INTERNAL_ACCRUAL", "Internal/group cash flow available",
              "Free cash after obligations."),
             ("MARKET_ACCESS", "Demonstrated financing access",
              "Completed debt/equity raising and lender support."),
             ("COMMITMENT_RECORD", "Past support fulfilment",
              "Timeliness and quantum of support to projects/group "
              "entities."))),
]


# ── post-project financial risk ──────────────────────────────────────────────
PPIR_FINANCIAL = [
    analyst("PPIR_IRR", "Project IRR", 0.15,
            options((10, ">=20%"), (8, ">=18% and <20%"),
                    (6, ">=16% and <18%"), (4, ">=14% and <16%"),
                    (2, ">=12% and <14%"), (0, "<12%")),
            definition="Project IRR over project life or the bank exposure "
                       "period."),
    analyst("PPIR_MIN_DSCR", "Project Minimum DSCR", 0.35,
            options((10, ">=2.2"), (8, ">=1.8 and <2.2"),
                    (6, ">=1.6 and <1.8"), (4, ">=1.25 and <1.6"),
                    (2, ">=1 and <1.25"), (0, "<1")),
            definition="Minimum cash flow from operations against annual debt "
                       "service while the bank is exposed."),
    analyst("PPIR_GEARING", "Project Gearing", 0.25,
            options((10, ">=0 and <0.75"), (8, ">=0.75 and <1.25"),
                    (6, ">=1.25 and <1.75"), (4, ">=1.75 and <2.25"),
                    (2, ">=2.25 and <2.5"), (0, ">=2.5")),
            definition="Total project debt against total project equity."),
    analyst("PPIR_BREAKEVEN", "Project Break-even Sales", 0.15,
            options((10, "<40%"), (8, ">=40% and <50%"),
                    (6, ">=50% and <60%"), (4, ">=60% and <70%"),
                    (2, ">=70% and <80%"), (0, ">=80%")),
            definition="Break-even sales as a share of optimum-year sales."),
    analyst("PPIR_DSCR_SENS", "Minimum DSCR after 10% Sales Fall", 0.1,
            options((10, ">=2"), (8, ">=1.8 and <2"), (6, ">=1.5 and <1.8"),
                    (4, ">=1.2 and <1.5"), (2, ">=1 and <1.2"), (0, "<1")),
            definition="Minimum stressed cash flow against debt service."),
    multiplier(
        "PPIR_MEET_PROJ", "Project Ability to Meet Projections",
        options((1.1, "Actuals > projections by 10% on topline and bottom "
                      "line"),
                (1.0, "Actuals meet projections"),
                (0.8, "Actuals <90% of topline or PBT")),
        "Whether the project's own projections were met. Review cases only.",
        target="PPIR_FIN_SILO", conditional=True,
        dimensions=subs(
            ("REVENUE", "Project actual revenue versus projection",
             "Comparable actual/projection percentage."),
            ("PBT", "Project actual PBT versus projection",
             "Comparable actual/projection percentage."),
            ("UTILIZATION", "Actual capacity utilization versus plan",
             "Comparable utilization milestone."),
            ("DEBT_SERVICE", "Actual coverage/cash flow versus plan",
             "Project debt-service performance."))),
]


# ── support overlays ─────────────────────────────────────────────────────────
# These do not contribute to the base score. They produce a support SCORE which
# a notch-up rule reads, which is why they sit in their own scorecards and are
# never children of the company tree.
def _support(code, name, weight, definition, opts, dimensions):
    return qualitative(code, name, weight, definition, opts, dimensions)


PARENT_SUPPORT = [
    _support("PN_STRATEGIC", "Strategic Importance", 0.16,
             "How strategically important the borrower is to its parent",
             options((4, "Topline >=30%, same business"),
                     (3, "15-30%, same business"),
                     (2, ">=30%, different business"),
                     (1, "15-30%, different business"), (0, "<15%")),
             subs(("REVENUE_SHARE",
                   "Subsidiary share of parent/group revenue",
                   "Compute from comparable consolidated data."),
                  ("BUSINESS_ALIGNMENT", "Same/adjacent business alignment",
                   "Products, customers, technology and value-chain linkage."),
                  ("OPERATIONAL_INTEGRATION", "Shared operations and systems",
                   "Procurement, production, distribution, treasury or "
                   "branding."),
                  ("REPLACEABILITY",
                   "Cost/difficulty of replacing subsidiary",
                   "Critical assets, licences, contracts and time to "
                   "replace."))),
    _support("PN_HOLDING", "Parent Holding", 0.16,
             "The parent's ownership of the borrower",
             options((4, "100%"), (3, "75-<100%"), (2, "50-<75%"),
                     (1, "26-<50%"), (0, "<26%")),
             subs(("EQUITY_PERCENT", "Direct and indirect parent ownership",
                   "Verified fully diluted percentage."),
                  ("VOTING_RIGHTS", "Parent voting control",
                   "Verified voting percentage and special rights."),
                  ("DILUTION_RISK", "Committed or potential dilution",
                   "Options, pledges and planned issuance."),
                  ("OWNERSHIP_STABILITY", "Historical stability of holding",
                   "Changes and stated ownership intent."))),
    _support("PN_ECON", "Economic Incentive", 0.08,
             "The parent's economic reason to support the borrower",
             options((4, "Profitable and projected profitable next 2 years"),
                     (2.5, "Loss-making, profitable by end of next 2 years"),
                     (1.25, "Profitable now, loss in next 2 years"),
                     (0, "Loss-making and remains so")),
             subs(("CURRENT_PROFIT", "Current profitability of borrower",
                   "Audited profit/loss position."),
                  ("TWO_YEAR_OUTLOOK",
                   "Documented two-year profitability outlook",
                   "Projected break-even/profit trajectory."),
                  ("SUPPORT_COST", "Expected cost of support to parent",
                   "Funding need relative to parent capacity."),
                  ("VALUE_AT_RISK", "Economic value protected by support",
                   "Investment, guarantees, supply-chain or reputation "
                   "exposure."))),
    _support("PN_CONTROL", "Management Control", 0.15,
             "How far the parent controls the borrower's management",
             options((4, "Common board and treasury"),
                     (2.5, "Separate boards, common treasury"),
                     (1.25, "Common board, separate treasury"),
                     (0, "Separate boards and treasuries")),
             subs(("BOARD_CONTROL", "Parent control of board/management",
                   "Appointment rights and common directors."),
                  ("TREASURY_CONTROL", "Treasury and funding integration",
                   "Cash pooling, approvals and guarantees."),
                  ("POLICY_CONTROL", "Common policies and risk controls",
                   "Budget, audit, procurement and delegation."),
                  ("REPORTING_CONTROL",
                   "Frequency and depth of parent reporting",
                   "MIS, consolidation and monitoring."))),
    _support("PN_POSTURE", "Parent Stated Posture", 0.15,
             "What the parent has actually committed to",
             options((4, "Legally enforceable support"),
                     (2.5, "Assurances/DSRA/shortfall undertaking"),
                     (1.25, "Historical equity/unsecured-loan support"),
                     (0, "No comfort")),
             subs(("LEGAL_SUPPORT", "Legally enforceable support",
                   "Guarantee, keepwell or undertaking terms."),
                  ("LIQUIDITY_SUPPORT", "Liquidity/shortfall mechanisms",
                   "DSRA, shortfall or funding commitments."),
                  ("HISTORICAL_SUPPORT", "Past support actions",
                   "Equity, loans, guarantees and timeliness."),
                  ("PUBLIC_COMMITMENT", "Explicit public/stated intent",
                   "Board, filing or lender communication."))),
    _support("PN_NAME", "Shared Name", 0.15,
             "Whether the borrower trades under the parent's name",
             options((4, "Common name"), (0, "No common name")),
             subs(("LEGAL_NAME", "Use of parent/group name",
                   "Exact legal naming linkage."),
                  ("BRAND_USE", "Shared brand and trademarks",
                   "Licensing and customer-facing branding."),
                  ("REPUTATION_LINK", "Public association with parent",
                   "Website, filings and marketing association."),
                  ("WITHDRAWAL_RISK",
                   "Ability/likelihood of brand withdrawal",
                   "Contractual rights and stated policy."))),
    _support("PN_DOMICILE", "Domiciliary Status", 0.05,
             "Whether parent and borrower sit in the same jurisdiction",
             options((4, "Same country"), (0, "Different countries")),
             subs(("INCORPORATION_COUNTRY",
                   "Parent and borrower incorporation country",
                   "Verified legal domicile."),
                  ("OPERATING_COUNTRY", "Principal operating locations",
                   "Revenue/assets by geography."),
                  ("TRANSFERABILITY", "Funds-transfer restrictions",
                   "Explicit legal, tax or exchange restrictions."),
                  ("ENFORCEABILITY", "Cross-border enforceability",
                   "Jurisdiction and enforceability of support."))),
    _support("PN_LISTING", "Parent Listing Status", 0.04,
             "The parent's listing and disclosure regime",
             options((4, "Listed public"), (2, "Unlisted public"),
                     (1, "Unlisted private"), (0, "None")),
             subs(("LEGAL_STATUS", "Public/private company status",
                   "Verified registry status."),
                  ("EXCHANGE_LISTING", "Recognized exchange listing",
                   "Exchange, symbol and active status."),
                  ("DISCLOSURE_REGIME", "Applicable disclosure obligations",
                   "Frequency and regulatory oversight."),
                  ("MARKET_ACCESS", "Observed access linked to listing",
                   "Completed issuance and liquidity evidence."))),
    _support("PN_CAPMARKET", "Capital-market Fundraising Propensity", 0.06,
             "How readily the parent raises capital",
             options((4, "High"), (2, "Medium"), (0, "Low")),
             subs(("ISSUANCE_FREQUENCY", "Frequency of debt/equity issuance",
                   "Completed transactions over available history."),
                  ("ISSUANCE_SCALE", "Amount raised relative to needs",
                   "Size and diversity of completed raises."),
                  ("INVESTOR_BREADTH", "Breadth of investors and instruments",
                   "Bank, bond, equity and institutional participation."),
                  ("STRESS_ACCESS", "Ability to raise during stress",
                   "Evidence of funding through adverse periods."))),
]

GOV_SUPPORT = [
    _support("GN_HOLDING", "Government Shareholding", 0.2,
             "Government ownership of the borrower",
             options((4, "100%"), (3, "75-<100%"), (2, "50-<75%"),
                     (1, "26-<50%"), (0, "<26%")),
             subs(("GOV_EQUITY", "Direct/indirect government shareholding",
                   "Verified fully diluted percentage."),
                  ("VOTING_CONTROL",
                   "Government voting and appointment rights",
                   "Control rights and board appointments."),
                  ("OWNERSHIP_LEVEL", "Central/state/local ownership level",
                   "Identify sovereign tier."),
                  ("DILUTION_INTENT", "Stated divestment or dilution plan",
                   "Official policy or transaction evidence."))),
    _support("GN_POLITICAL", "Political Implications of Default", 0.2,
             "The political cost of letting the borrower default",
             options((4, "High employees and large retail/FX debt"),
                     (2.5, "Low employees; large retail/FX debt"),
                     (1.25, "High employees; small retail/FX debt"),
                     (0, "Low employees and small retail/FX debt")),
             subs(("EMPLOYMENT",
                   "Direct and dependent employment significance",
                   "Verified employee and dependent ecosystem scale."),
                  ("PUBLIC_DEBT", "Retail/public debt exposure",
                   "Holder base and amount."),
                  ("FOREIGN_DEBT",
                   "Foreign-currency/foreign-creditor exposure",
                   "Amount and sovereign reputation linkage."),
                  ("VISIBILITY", "Public and political visibility",
                   "Official statements, mandate and public-service role."))),
    _support("GN_ECON", "Economic Implications of Default", 0.2,
             "The economic cost of letting the borrower default",
             options((4, "Strong sector/economy impact; high government "
                         "cost"),
                     (2, "Marginal impact/minimal cost"),
                     (0, "No impact/negligible cost")),
             subs(("SECTOR_CRITICALITY",
                   "Criticality to essential sector/service",
                   "Role in infrastructure, utilities or strategic supply."),
                  ("ECONOMIC_LINKAGES",
                   "Upstream/downstream economic dependence",
                   "Suppliers, customers, regions and output share."),
                  ("REPLACEMENT_COST",
                   "Cost/time for government to replace service",
                   "Alternative capacity and disruption cost."),
                  ("FISCAL_COST",
                   "Expected fiscal/contagion cost of default",
                   "Guarantees, recapitalisation and systemic effects."))),
    _support("GN_PERCEPTION", "Public Perception of Sovereign Backing", 0.2,
             "Whether the market treats the borrower as government-backed",
             options((4, "Very positive perception"),
                     (2, "Moderate support perception"),
                     (0, "No backing perceived")),
             subs(("EXPLICIT_ASSOCIATION",
                   "Public identification as government-backed",
                   "Legal name, mandate and official communication."),
                  ("HISTORICAL_SUPPORT",
                   "Observed government support record",
                   "Capital, guarantees, grants and intervention."),
                  ("MARKET_TREATMENT", "Creditor/market treatment",
                   "Pricing, access or counterparty treatment explicitly "
                   "linked to support."),
                  ("DISCLAIMER_RISK",
                   "Explicit denial or limitation of support",
                   "Contractual or official disclaimers."))),
    _support("GN_POSTURE", "Government Stated Posture", 0.2,
             "What the government has actually committed to",
             options((4, "Legally enforceable provisions"),
                     (3, "Historical equity/unsecured-loan support"),
                     (0, "No comfort")),
             subs(("LEGAL_COMMITMENT",
                   "Legally enforceable government support",
                   "Guarantee, statute or undertaking."),
                  ("BUDGETARY_SUPPORT",
                   "Approved budget/capital mechanisms",
                   "Budget allocations, recapitalisation or grants."),
                  ("HISTORICAL_ACTION", "Past support actions",
                   "Amount, form and timeliness."),
                  ("FORWARD_INTENT", "Current official support posture",
                   "Recent official statements or policy."))),
]


# ── the scale ────────────────────────────────────────────────────────────────
# The REM writes min_score_exclusive / max_score_inclusive, so the engine is
# told score_bound "exclusive": SME1 needs a score ABOVE 9.5, and a borrower
# scoring exactly 9.5 is SME2. On an inclusive reading every one of the twelve
# boundaries would be off by one grade, and the boundaries are round numbers
# that scores actually land on.
_SCALE = (
    ("SME1", 9.5, "Investment"), ("SME2", 8.75, "Investment"),
    ("SME3", 8.0, "Investment"), ("SME4", 7.5, "Investment"),
    ("SME5", 7.0, "Investment"), ("SME6", 6.5, "Sub-Investment"),
    ("SME7", 6.0, "Sub-Investment"), ("SME8", 5.75, "Sub-Investment"),
    ("SME9", 5.0, "Sub-Investment"), ("SME10", 3.5, "Sub-Investment"),
    ("SME11", 2.5, "Sub-Investment"), ("SME12", 1.5, "Sub-Investment"),
    ("SME13", 0.0, "Default"),
)
RATING_SCALE = {"grades": [
    # pd is OMITTED, not invented. The REM supplies a median score, a numeric
    # scale and an equivalent common grade -- none of which is a probability of
    # default. The engine reports pd as null until the owner supplies one.
    {"grade": g, "min_score": floor, "category": cat}
    for g, floor, cat in _SCALE
]}


# ── silos ────────────────────────────────────────────────────────────────────
def silo(code, name, group, params, refs=None, floor=0.6,
         na_treatment="pro_rata", hidden=False):
    out = {"code": code, "name": name, "group": group,
           # Silo weight is unused on the tree path -- the node that includes a
           # silo sets its weight, and PPIR includes some of these silos at
           # different weights from the company tree. Kept at 1.0 rather than
           # left out so the field never reads as a real weight.
           "weight": 1.0,
           "na_treatment": na_treatment,
           "min_answered_weight_pct": floor,
           "parameters": params}
    # HIDDEN, not deleted. The parameters, their options, their weights and
    # their prompts all stay in the file; the freezer drops the silo from the
    # scoring tree, from every node that named it and from `primary`. Setting
    # this back to False is the whole of turning the branch back on.
    if hidden:
        out["hidden"] = True
    if refs:
        out["parameter_refs"] = refs
    return out


def renormalised(params, codes=None):
    """A subset of a silo's parameters, re-weighted to sum to 1.0.

    Used where the REM reuses part of a silo at the project stage: it restates
    the silo's weight but not the parameter weights inside it, so the company
    weights are carried across in proportion. Computed from the subset rather
    than divided by a written-down constant, because a constant would silently
    stop matching the moment a parameter weight moves.
    """
    chosen = [p for p in params if codes is None
              or p["parameter_code"] in codes]
    total = sum(p["weight"] for p in chosen)
    return [{"code": p["parameter_code"], "weight": p["weight"] / total}
            for p in chosen]


# The REM splits project implementation risk 0.67 construction / 0.33 funding.
# Those are exactly the sums of the two groups of PIR parameter weights, which
# is how the split is recovered rather than assumed: financial closure and
# sponsor flexibility are the funding half at 0.165 each.
PIR_FUNDING_CODES = ("PIR_FIN_CLOSE", "PIR_FIN_FLEX")
PIR_CONSTRUCTION = [p for p in PIR
                    if p["parameter_code"] not in PIR_FUNDING_CODES]
PIR_FUNDS = [p for p in PIR if p["parameter_code"] in PIR_FUNDING_CODES]
assert abs(sum(p["weight"] for p in PIR_CONSTRUCTION) - 0.67) < 1e-9
assert abs(sum(p["weight"] for p in PIR_FUNDS) - 0.33) < 1e-9


def _rescaled(params):
    total = sum(p["weight"] for p in params)
    out = []
    for p in params:
        copy = dict(p)
        copy["weight"] = p["weight"] / total
        out.append(copy)
    return out


# THE PROJECT BRANCH IS HIDDEN, on the methodology owner's instruction: hidden,
# not deleted. Every project parameter, option, weight, sub-parameter and
# scorecard stays in this file and in the generated config. What the freezer
# does with the flag is drop these six silos from the scoring tree, which in
# turn empties the PIR and PPIR scorecards and the PROJECT_EARLY / PROJECT_LATE
# blends that read them, leaving `primary` selecting COMPANY alone.
#
# Turning the branch back on is this one name.
#
# Deriving the rest rather than also editing the scorecards and `primary` by
# hand is deliberate: three lists that have to agree is three chances for a
# rating to be taken over a tree that no longer adds up.
HIDE_PROJECT = True

SILOS = [
    silo("IR_COMPANY", "Industry Risk - Company", "non_financial", IR_COMPANY),
    silo("BR_COMPANY", "Business Risk - Company", "non_financial", BR_COMPANY),
    silo("FR_PAST", "Past Financials", "financial", FR_PAST),
    silo("FR_FUTURE", "Future Financials", "financial", FR_FUTURE),
    silo("FR_FLEX", "Financial Flexibility", "financial", FR_FLEX),
    # Multipliers only: no weight to cover, so the coverage gate does not
    # apply, but each one still has to be answered before publication.
    silo("FR_MODIFIERS", "Financial Multipliers", "financial", FR_MODIFIERS,
         floor=0.0),
    silo("MR_COMPANY", "Management Risk - Company", "non_financial",
         MR_COMPANY),
    silo("ACCOUNT_CONDUCT", "Account Conduct Risk", "non_financial",
         ACCOUNT_CONDUCT),
    silo("PIR_CONSTRUCTION", "Project Construction Risk", "non_financial",
         _rescaled(PIR_CONSTRUCTION), hidden=HIDE_PROJECT),
    silo("PIR_FUNDING", "Project Funding Risk", "non_financial",
         _rescaled(PIR_FUNDS), hidden=HIDE_PROJECT),
    silo("PPIR_FIN_SILO", "Post-project Financial Risk", "financial",
         PPIR_FINANCIAL, hidden=HIDE_PROJECT),
    # PPIR's industry, business and management risk are the SAME parameters as
    # the company assessment, at the project's own weights. Referenced rather
    # than duplicated: two copies would be two decisions on one question.
    silo("PPIR_IR", "Post-project Industry Risk", "non_financial", [],
         refs=renormalised(IR_COMPANY), hidden=HIDE_PROJECT),
    # The REM's PPIR list carries six of the eleven business-risk parameters --
    # customer quality, revenue stability, raw-material volatility, capacity
    # utilisation and supplier power are absent, all of them measures of a
    # business already running.
    silo("PPIR_BR", "Post-project Business Risk", "non_financial", [],
         refs=renormalised(BR_COMPANY, (
             "BR_COMP_ADV", "BR_CUSTOMER_CONC", "BR_KEY_FACTOR",
             "BR_OTHER_FACTORS", "BR_ENV_RISK", "BR_TECHNOLOGY")),
         hidden=HIDE_PROJECT),
    silo("PPIR_MR", "Post-project Management Risk", "non_financial", [],
         refs=renormalised(MR_COMPANY), hidden=HIDE_PROJECT),
    silo("PARENT_SUPPORT", "Parent Support", "non_financial", PARENT_SUPPORT,
         na_treatment="disallowed"),
    silo("GOV_SUPPORT", "Government Support", "non_financial", GOV_SUPPORT,
         na_treatment="disallowed"),
]


# ── scorecards ───────────────────────────────────────────────────────────────
def node(weight, key=None, silo=None, scorecard=None, children=None):
    out = {"weight": weight}
    if key:
        out["key"] = key
    if silo:
        out["silo"] = silo
    if scorecard:
        out["scorecard"] = scorecard
    if children:
        out["children"] = children
    return out


# The company tree, straight from the REM's company_silo_weights, with the
# financial 0.35 splitting again into past/future/flexibility 0.5/0.25/0.25.
# That second level is the reason a two-level group split could not express
# this model.
COMPANY_TREE = node(1.0, key="COMPANY", children=[
    node(0.10, silo="IR_COMPANY"),
    node(0.25, silo="BR_COMPANY"),
    node(0.35, key="FINANCIAL", children=[
        node(0.50, silo="FR_PAST"),
        node(0.25, key="FR_FUTURE", children=[node(1.0, silo="FR_FUTURE")]),
        node(0.25, key="FR_FLEX", children=[node(1.0, silo="FR_FLEX")]),
    ]),
    node(0.12, silo="MR_COMPANY"),
    node(0.18, silo="ACCOUNT_CONDUCT"),
])

# Project implementation: construction and funding, at the REM's 0.67/0.33.
PIR_TREE = node(1.0, key="PIR", children=[
    node(0.67, silo="PIR_CONSTRUCTION"),
    node(0.33, silo="PIR_FUNDING"),
])

# Post-project: the REM's PPIR weights, industry 0.1, business 0.2,
# financial 0.3, management 0.4.
PPIR_TREE = node(1.0, key="PPIR", children=[
    node(0.10, silo="PPIR_IR"),
    node(0.20, silo="PPIR_BR"),
    node(0.30, silo="PPIR_FIN_SILO"),
    node(0.40, silo="PPIR_MR"),
])

# Completion decides the blend. Two scorecards rather than one with a variable
# weight, so which blend applied to a case is a fact recorded in the steps
# rather than a number to be reverse-engineered.
PROJECT_EARLY = node(1.0, key="PROJECT_EARLY", children=[
    node(0.75, scorecard="PIR"), node(0.25, scorecard="PPIR"),
])
PROJECT_LATE = node(1.0, key="PROJECT_LATE", children=[
    node(0.25, scorecard="PIR"), node(0.75, scorecard="PPIR"),
])

# The support overlays are scorecards so their score is COMPUTED and readable
# by a notch rule, but they are deliberately absent from `primary.of`: support
# adjusts a rating, it is never the rating.
PARENT_TREE = node(1.0, key="PARENT", children=[
    node(1.0, silo="PARENT_SUPPORT")])
GOVERNMENT_TREE = node(1.0, key="GOVERNMENT", children=[
    node(1.0, silo="GOV_SUPPORT")])

SCORECARDS = [
    {"code": "COMPANY", "root": COMPANY_TREE,
     "note": "The company assessment. Always applies."},
    {"code": "PIR", "root": PIR_TREE,
     "when": {"op": "eq", "var": "project.under_implementation", "value": True},
     "note": "Applies where a project is under implementation."},
    {"code": "PPIR", "root": PPIR_TREE,
     "when": {"op": "eq", "var": "project.under_implementation", "value": True},
     "note": "The post-project view of the same borrower."},
    {"code": "PROJECT_EARLY", "root": PROJECT_EARLY,
     "when": {"all": [
         {"op": "eq", "var": "project.under_implementation", "value": True},
         {"op": "lt", "var": "project.completion_pct", "value": 0.8}]},
     "note": "Below 80% complete: implementation risk dominates, 0.75/0.25."},
    {"code": "PROJECT_LATE", "root": PROJECT_LATE,
     "when": {"all": [
         {"op": "eq", "var": "project.under_implementation", "value": True},
         {"op": "gte", "var": "project.completion_pct", "value": 0.8}]},
     "note": "At or above 80% complete: the post-project view dominates, "
             "0.25/0.75."},
    {"code": "PARENT", "root": PARENT_TREE,
     "when": {"op": "eq", "var": "borrower.has_parent", "value": True},
     "note": "Support strength, not a rating. Read by PARENT_NOTCHUP."},
    {"code": "GOVERNMENT", "root": GOVERNMENT_TREE,
     "when": {"op": "eq", "var": "borrower.government_owned", "value": True},
     "note": "Support strength, not a rating. Read by GOV_NOTCHUP."},
]

# ASSUMPTION. The REM says the overall rating is PPIR where PPIR is lower, and
# it triggers a project assessment where investment exceeds 25% of capital. It
# does not say, in what was supplied, how the project rating combines with the
# company rating. `min` is the conservative reading and it is declared here
# rather than buried in code, so the methodology owner can change it without a
# deploy. Only scorecards that APPLY are considered, so a borrower with no
# project is rated on COMPANY alone.
PRIMARY = {"select": "min",
           "of": ["COMPANY", "PROJECT_EARLY", "PROJECT_LATE", "PPIR"]}


# ── rules ────────────────────────────────────────────────────────────────────
# The REM states these as sentences. Turning them into structured conditions is
# the conversion's most consequential step, because a condition the engine
# cannot evaluate raises a blocker rather than passing silently -- so every
# variable named here has to be supplied per case.
RULE_PIPELINE = [
    {"id": "DEFAULT_CAP", "type": "cap", "precedence": 100,
     "when": {"any": [
         {"op": "gt", "var": "account.days_past_due", "value": 90},
         {"op": "eq", "var": "account.stress_restructuring", "value": True}]},
     "action": {"max_grade": "SME13"},
     "note": "Outstanding over 90 days, or restructuring under stress, is "
             "default."},
    {"id": "SUBINV_CAP", "type": "cap", "precedence": 80,
     "when": {"op": "gte", "var": "modifiers.cap_triggers", "value": 1},
     "action": {"max_category": "Sub-Investment"},
     "note": "Any cap modifier holds the rating out of the investment grades. "
             "Stated as a CATEGORY so it survives a change to the scale."},
    {"id": "NOTCHDOWN_TWO", "type": "notch", "precedence": 90,
     "when": {"all": [
         {"op": "gte", "var": "modifiers.count", "value": 2},
         {"op": "lt", "var": "modifiers.count", "value": 3}]},
     "action": {"notches": -1},
     "note": "Two modifiers true: one notch down."},
    {"id": "NOTCHDOWN_THREE", "type": "notch", "precedence": 91,
     "when": {"op": "gte", "var": "modifiers.count", "value": 3},
     "action": {"notches": -2},
     "note": "Three or more modifiers true: two notches down."},
    {"id": "PARENT_NOTCHUP", "type": "notch", "precedence": 110,
     "when": {"all": [
         # The support scorecard scores 0-4, not 0-10, so 35% of it is 1.4.
         # Read from the score the engine computed, not re-derived.
         {"op": "gt", "var": "scorecard.PARENT.score", "value": 1.4},
         # The parent must be the STRONGER side. That is a comparison of two
         # ratings, and this system holds only one of them, so the parent's
         # position on the scale has to be supplied per case. Absent, the
         # condition is unresolved and the notch does not fire -- which is the
         # right failure: a support notch-up granted without knowing the
         # parent is stronger is a rating improved on no evidence.
         {"op": "lt", "var": "parent.notch",
          "var2": "scorecard.COMPANY.notch"},
         {"op": "ne", "var": "borrower.defaulted", "value": True}]},
     "action": {"notches": 1},
     "note": "Fires only where parent.notch is supplied. A notch is a "
             "one-way improvement, so it is left unfired rather than "
             "approximated."},
    {"id": "GOV_NOTCHUP", "type": "notch", "precedence": 120,
     "when": {"all": [
         {"op": "gt", "var": "scorecard.GOVERNMENT.score", "value": 1.4},
         {"op": "lt", "var": "sovereign.notch",
          "var2": "scorecard.COMPANY.notch"},
         {"op": "ne", "var": "borrower.defaulted", "value": True}]},
     "action": {"notches": 1},
     "note": "Fires only where sovereign.notch is supplied."},
]

# The REM's guardrails are comparisons between silo GRADES, which no condition
# over parameter answers can express. They are coherence rules -- findings for
# an analyst to resolve -- not caps: two silos being far apart is a reason to
# look again, not a reason to move the rating.
COHERENCE_RULES = [
    {"id": "GUARDRAIL_BR_IR", "severity": "medium",
     # Both notches are computed by the engine, so nothing has to be supplied
     # per case and the two sides cannot disagree with the rating they came
     # from.
     "when": {"op": "abs_diff_gt", "var": "silo.BR_COMPANY.notch",
              "var2": "silo.IR_COMPANY.notch", "value": 6},
     "message": "Business risk and industry risk are more than six notches "
                "apart. One of them is probably reading the wrong entity."},
    {"id": "GUARDRAIL_FR_BR", "severity": "medium",
     "when": {"op": "abs_diff_gt", "var": "node.FINANCIAL.notch",
              "var2": "silo.BR_COMPANY.notch", "value": 3},
     "message": "Financial risk and business risk are more than three notches "
                "apart. A strong business with weak financials, or the "
                "reverse, needs an explanation on the record."},
]


ASSUMPTIONS = [
    "EVIDENCE FILTERS ON 34 PARAMETERS. The REM's annexure supported an "
    "evidence block on 44 of the 84 parameters; 34 had none and 6 "
    "numeric_derived ones need none, since the engine computes them. The 34 "
    "were authored here, keyed by silo. Every one of the supplied 44 lists "
    "the SAME eight sources and discriminates only on source tier, which is "
    "defensible for a qualitative judgement and not for these: an operating "
    "margin does not come from a court record and a cheque-return count does "
    "not come from an industry report. So ACCOUNT_CONDUCT reads the appraisal "
    "memo, the annual report and regulatory filings over TWELVE months "
    "(conduct is recent behaviour); FR_FUTURE, FR_FLEX and PPIR_FIN_SILO read "
    "the memo and the annual report; FR_MODIFIERS adds regulatory filings for "
    "the notes-to-accounts questions; business and industry measurements add "
    "the industry report at tier 3. `annual_report` and `credit_appraisal` "
    "are in every list deliberately, so no plausible upload is excluded -- a "
    "filter that is too narrow starves a parameter and a starved parameter "
    "returns insufficient_evidence, which is a silent downgrade. The windows "
    "and the tiers are a credit judgement and need the methodology owner's "
    "confirmation; the supplied 44 were not touched.",
    "MULTIPLIER TARGETS. The REM states that accounting quality, contingent "
    "liabilities, forex, liquidity and the working-capital trend modify the "
    "assessment, but not which component they modify. They are pointed at the "
    "FINANCIAL node; gearing is pointed at FR_FLEX and the projection "
    "multipliers at FR_FUTURE, which is where each is described. Every one "
    "needs the methodology owner's confirmation.",
    "COMPANY AND PROJECT. How a project rating combines with a company rating "
    "is not stated in the source. `primary.select` is `min` -- the "
    "conservative reading of 'the overall is PPIR where PPIR is lower'. "
    "Changing it is a config edit, not a code change.",
    "PARENT AND GOVERNMENT NOTCH-UP. The REM requires the parent or sovereign "
    "to be BETTER RATED than the borrower. That is a comparison of two "
    "ratings and this system holds only the borrower's, so the rule reads "
    "parent.notch / sovereign.notch as a supplied input. Where it is not "
    "supplied the condition is unresolved and the notch does not fire. The "
    "support threshold itself -- 35% of the support scorecard's 0-4 scale, so "
    "1.4 -- is read from the score the engine computed. NOT an approximation "
    "of the missing comparison: a notch-up granted without knowing the parent "
    "is stronger would improve a rating on no evidence.",
    "PROBABILITY OF DEFAULT. Not supplied by the REM and not invented: pd is "
    "null on every grade, so the engine reports no pd rather than a made-up "
    "one. The median score, numeric scale and common-grade equivalent in the "
    "source are none of them a pd.",
    "DIRECT FIGURES, NOT THE REM'S ADJUSTED ONES. Every REM financial "
    "parameter is defined over Annexure 1 adjusted figures and 3:2:1 weighted "
    "averages. Annexure 1 was never supplied, and the methodology owner "
    "instructed that the DIRECT reported numbers be used instead. That turned "
    "the six PAST ratios from ai_measurement into numeric_derived: the ENGINE "
    "computes them from the confirmed financial submission, the arithmetic and "
    "every operand are stored, and the replay test fails on any drift -- so "
    "six parameters carrying 1.0 of the past-financial silo no longer depend "
    "on a model reading a figure off a page. WHAT IT COSTS, stated because it "
    "is invisible in the output: where an adjustment would move a ratio "
    "across a band -- a revaluation reserve in tangible net worth, "
    "capitalised interest in coverage, a one-off in operating profit -- the "
    "derived answer differs from the REM's and nothing in the band shows it. "
    "The 3:2:1 weighted average is also NOT implemented: the engine bands the "
    "submission's confirmed period. WHAT COULD NOT MOVE, each a real limit: "
    "the six FUTURE ratios, because projections are not in the financial "
    "submission at all; FR_LIQUIDITY_MULT, a matrix on three inputs one of "
    "which is average limit utilisation, a bank-internal figure and not an "
    "account; FR_WC_TREND_MULT, which needs inventory, receivable and payable "
    "DAYS over two periods and the chart of accounts carries none of the "
    "three; and FF_BANK_REL, a count of lenders. Those nine stay "
    "ai_measurement. SIGNED OFF: see _sign_offs.",
    "EVERYTHING IS AI-SCORED AND A HUMAN ONLY OVERRIDES, on the methodology "
    "owner's instruction. There are no analyst-answered parameters left, and "
    "the API refuses a decision on a parameter the model has not answered "
    "yet: an analyst answer recorded first would sit in the scorecard looking "
    "exactly like a model answer somebody had reviewed. The consequence worth "
    "naming is that a model call stands behind 63 of the 69 scored "
    "parameters, so for those the quality of the extraction is the quality of "
    "the rating. The six PAST financial ratios are the exception: the ENGINE "
    "computes them from the confirmed submission -- see the direct-figures "
    "assumption -- so they are arithmetic rather than judgement. A person "
    "still only overrides on all 69; on those six an override is the wrong "
    "tool, because a figure that looks wrong is fixed by a financial "
    "correction, which supersedes the whole submission and re-runs the twelve "
    "gates, rather than by overriding a band.",
    "FIVE PARAMETERS ARE OPTIONAL AND THE REM DOES NOT SAY WHEN. "
    "BR_TECHNOLOGY, AC_CHURN_UTIL, AC_CMR, PIR_COST_OVERRUN and "
    "PIR_TIME_OVERRUN are marked optional in the methodology owner's own "
    "export with no applicability condition stated anywhere -- unlike the six "
    "that say \"review cases only\" or \"exports exceed 40% of sales\". The "
    "converter reported the disagreement rather than guessing, and the "
    "methodology owner settled it: they are non-mandatory, so each may be "
    "answered \"not applicable\" and drops out of its silo's coverage pro "
    "rata. What is still not on the record is the CONDITION. An analyst "
    "deciding one of these is not applicable has nothing to point at, so the "
    "reason belongs in rating_guidance before a real case runs.",
    "THE PROJECT BRANCH IS HIDDEN, not deleted. Project implementation risk "
    "and the post-project view -- six silos, fifteen parameters, four "
    "scorecards -- are all still in this file with `hidden: true` on the "
    "silos, and the freezer derives the rest: the scorecards empty, the "
    "PROJECT_EARLY and PROJECT_LATE blends that read them go, and `primary` "
    "selects the company scorecard alone. While it stands, a borrower with a "
    "project under implementation is rated on its company assessment only, "
    "and `project.under_implementation` changes nothing.",
    "PARAMETER DEFINITIONS ARE AUTHORED, NOT QUOTED. The REM as supplied "
    "repeats the parameter's name in its definition field, so the one-line "
    "definitions here were written during conversion. They are the text the "
    "model reasons from, which makes them the highest-value thing for the "
    "methodology owner to replace -- on the Parameters tab, column H.",
    "RATING GUIDANCE WAS EMPTY on every parameter, because the REM supplied "
    "none -- left blank rather than filled with a non-statement, so the "
    "Parameters tab showed 'none set' and the gap stayed visible. It was the "
    "single biggest thing missing before this model assessed anything real: "
    "guidance is where a methodology says 'absence of downturn evidence caps "
    "this at B', and without it the model had only the option labels. It has "
    "SINCE BEEN AUTHORED for all 69 live parameters -- see the separate "
    "assumption on authored credit practice, which is the one now carrying "
    "the risk. This entry stays because it records what the SOURCE DOCUMENT "
    "contained, which is a different question from what the config contains "
    "today, and an auditor asks the first one.",
    "OPTION CODES. The REM keys its options by score alone. Codes O1..On are "
    "minted best-first, because a score cannot be referenced by a decision, "
    "an eval label or a shadow run.",
    "PPIR BUSINESS RISK. The REM reuses six of the eleven business-risk "
    "parameters at the project stage and restates the silo weight but not the "
    "parameter weights, so the company weights are carried across in "
    "proportion.",
    "RULE VARIABLES. Every condition names a variable the case must supply: "
    "project.under_implementation, project.completion_pct, "
    "borrower.has_parent, borrower.government_owned, account.days_past_due, "
    "account.stress_restructuring, modifiers.count, modifiers.cap_triggers "
    "and borrower.defaulted. An unresolved cap or knockout raises a blocker "
    "rather than passing, so none of these is optional. The guardrails need "
    "nothing supplied: they read silo and node values the engine computes.",

    "WHICH PARAMETERS MAY BE ANSWERED FROM THE PUBLIC WEB. The REM does not "
    "say, so 28 of the 69 are opted in and 41 are not, on one test: is the "
    "answer a matter of PUBLIC RECORD that an external source can legitimately "
    "evidence? The 28 are the six industry-risk parameters and five "
    "sector-facing business-risk ones (searched as questions about the SECTOR, "
    "not this borrower, and labelled as such so nothing reads an industry fact "
    "as a company fact); three management parameters that are genuinely public "
    "record -- constitution, years in business, and promoter credentials, which "
    "is the adverse-record search; and all nine parent-support and five "
    "government-support parameters, every one of which asks about the parent's "
    "or the government's public posture and standing. Excluded deliberately: "
    "all 21 financial parameters, because each is defined over Annexure 1 "
    "ADJUSTED figures and a number found on the web is a different number on a "
    "different basis; all eight account-conduct parameters, which are "
    "bank-internal or bureau scores; every measurement over the borrower's own "
    "accounts; the internal management questions -- succession, technical "
    "skills, policy; and customer concentration, which for an unlisted SME has "
    "no public filing behind it. Borrower-facing searches are held to source "
    "tier 2 rather than 3: a disqualification should come from a court record, "
    "a regulator or a reputable outlet, not an aggregator. Two gates sit under "
    "all of it regardless -- a case-level run searches only parameters that "
    "came back UNANSWERED, and the validation chain still requires a verbatim "
    "quote re-findable in the stored snapshot. This list is a judgement about "
    "what evidence is admissible for which question, which is a methodology "
    "judgement and not a technical one -- so it needed the methodology "
    "owner's confirmation. SIGNED OFF: see _sign_offs for who, when, and the "
    "config hash it covers. ADDING a parameter to the opted-in list, lowering "
    "a source tier, or adding a query intent falls OUTSIDE that sign-off.",

    "RATING GUIDANCE IS AUTHORED CREDIT PRACTICE, NOT QUOTED METHODOLOGY. The "
    "REM supplied none, so 51 of the 69 live parameters rendered \"Rating "
    "guidance: (not supplied)\" and the model was given a one-line definition "
    "plus the REM's terse value statements and asked to pick one -- enough for "
    "an answer, not enough for a credit-appropriate one. All 69 now carry "
    "guidance that names the discriminating evidence, walks the bands where "
    "their order is NOT monotonic, separates the parameters most often "
    "confused with each other, and says when to decline. It is tier-3 text, "
    "so the methodology owner can edit any of it from the Parameters workbook "
    "without a code change. It is credit "
    "practice this system asserts on the REM's behalf, and where it "
    "diverges from house practice the workbook is where to correct it. Where "
    "guidance states a THRESHOLD the REM did not state -- that a red-category "
    "sector is at best O4 on the regime alone, that a letter of comfort is "
    "O2 and not O1, that a clean adverse-media search with no positive "
    "reputational evidence defaults to O3 rather than O1 -- those were the "
    "specific judgements put up for review. SIGNED OFF: see _sign_offs for "
    "who, when, and the config hash it covers. The guidance is tier-3 text "
    "and editable from the Parameters workbook, so it can move after that "
    "date -- the sign-off pins the text as at the hash it names, and a later "
    "edit shows the sign-off as STALE rather than carrying it forward.",
]


def signed_hash(raw):
    """The config hash of everything EXCEPT the sign-off block.

    A sign-off cannot carry the hash of the file it lives in -- adding it
    changes the hash it would have to contain. So it pins the hash of the
    config WITHOUT `_sign_offs`, which is precisely "the methodology as
    signed" and which any reviewer can recompute: drop the key, hash the rest.
    Without this the sign-off pins nothing and a later edit could sit under it
    unnoticed, which is the failure mode a sign-off exists to prevent.
    """
    import copy
    from config.loader import config_hash
    stripped = {k: v for k, v in copy.deepcopy(dict(raw)).items()
                if k != "_sign_offs"}
    return config_hash(stripped)


# ── sign-offs ────────────────────────────────────────────────────────────────
# WHY THIS IS SEPARATE FROM THE ASSUMPTION TEXT. The assumption records WHAT
# was assumed and stays exactly as written; this records that somebody
# accountable accepted it, and when. Overwriting the assumption with "approved"
# would destroy the more important half -- an auditor asks what was assumed
# before asking who signed it.
#
# Only the assumptions listed here are signed off. The other thirteen are NOT,
# and the absence of an entry is the record of that. Nothing here is inferred:
# an entry exists only where a named person said so.
#
# `scope` is the part of the assumption that was accepted, restated in one
# line, so a reviewer can see what the sign-off actually covers without
# re-reading the whole entry -- and so a later change to the underlying list
# is visibly OUTSIDE what was signed.
#: The config hash each sign-off ACTUALLY covered, recorded once at signing.
#:
#: `build()` used to stamp every sign-off with the hash of whatever config it
#: had just produced. That is not a record of a sign-off, it is a record of the
#: last time the script ran: populating the evidence filters moved the hash
#: from e8763af2d4c159bb to a new one and all three sign-offs silently followed
#: it, asserting that somebody had approved a config they never saw. A pinned
#: hash whose whole job is to go stale cannot be recomputed.
SIGNED_AGAINST = "e8763af2d4c159bb"

SIGN_OFFS = [
    {
        "assumption": "WHICH PARAMETERS MAY BE ANSWERED FROM THE PUBLIC WEB",
        "assumption_index": 14,
        "scope": "The 28 opted-in parameters and the 41 excluded ones as "
                 "listed at this config revision; the source-tier 2 floor on "
                 "borrower-facing searches; and the treatment of "
                 "industry-scoped results as evidence about the SECTOR that "
                 "must not be read as a fact about the borrower.",
        "signed_off_by": "siddharth.shah3@crisil.com",
        "signed_off_at": "2026-09-16",
        "how": "Instructed in the Claude Code session that authored the "
               "change, on being shown the opted-in list, the exclusions and "
               "the reasoning for each.",
        # Filled by build(): see signed_hash().
        "note": "Adding a parameter to the opted-in list, lowering a source "
                "tier, or adding a query intent is a change OUTSIDE this "
                "sign-off and needs a fresh one.",
    },
    {
        "assumption": "DIRECT FIGURES, NOT THE REM'S ADJUSTED ONES",
        "assumption_index": 5,
        "scope": "Computing the six past financial ratios from the figures AS "
                 "REPORTED in the confirmed submission rather than on the "
                 "REM's Annexure 1 adjusted basis, and banding the "
                 "submission's confirmed period rather than the REM's 3:2:1 "
                 "weighted average. Accepts that where an adjustment would "
                 "move a ratio across a band, the derived answer differs from "
                 "the REM's and the band does not show it.",
        "signed_off_by": "siddharth.shah3@crisil.com",
        "signed_off_at": "2026-09-16",
        "how": "Instructed in the Claude Code session that authored the "
               "change: ignore adjusted numbers, use the direct numbers.",
        "note": "The assumption to revisit first when Annexure 1 arrives. "
                "Switching back changes the formula behind six parameters and "
                "nothing else -- option codes, weights and bands stay, so "
                "decisions and eval labels recorded against them stay "
                "comparable across the switch.",
    },
    {
        "assumption": "RATING GUIDANCE IS AUTHORED CREDIT PRACTICE",
        "assumption_index": 15,
        "scope": "The rating guidance on all 69 live parameters as written at "
                 "this config revision, including the three thresholds the "
                 "REM does not state: that a red-category sector is at best "
                 "O4 on the regime alone (IR_ENVIRONMENT), that a letter of "
                 "comfort is O2 and never O1 (PN_POSTURE, GN_POSTURE), and "
                 "that a clean adverse-media search with no positive "
                 "reputational evidence defaults to O3 rather than O1 "
                 "(MR_CREDENTIALS).",
        "signed_off_by": "siddharth.shah3@crisil.com",
        "signed_off_at": "2026-09-16",
        "how": "Instructed in the Claude Code session that authored the "
               "change, on being shown the three invented thresholds called "
               "out as the ones to review first.",
        "note": "Guidance is tier-3 text and is editable from the Parameters "
                "workbook without a code change, so it can move after this "
                "date. The config revision and its diff are the record of "
                "what changed; this sign-off covers the text as at the "
                "revision named above, not whatever the field holds later.",
    },
]


# ── evidence filters for the parameters the REM left without one ────────────
#
# 44 of the 84 already carried an evidence block; 34 did not, and 6
# numeric_derived ones neither need nor get one -- the engine computes them
# from the confirmed submission, so there is no retrieval to filter.
#
# THE EXISTING 44 DO NOT NARROW BY DOCUMENT TYPE. Every one of them lists the
# same eight sources and varies only in `min_source_tier`, `web_search_enabled`
# and `search_intents`. That is defensible for a qualitative judgement, which
# can legitimately rest on a news report or a registry filing. It is not
# defensible for the 34 below: an operating margin does not come from a court
# record, and a cheque-return count does not come from an industry report.
# Offering them makes the retrieval noisier without making it more evidential,
# and since the page context now follows the retrieval, it makes every prompt
# longer for nothing.
#
# FAILING SAFE. A filter that is too narrow starves a parameter, and a starved
# parameter returns insufficient_evidence -- a silent downgrade, which is the
# failure this codebase keeps finding. So `annual_report` and `credit_appraisal`
# are in EVERY list: they are the two the tier-2 policy names as authoritative
# and the two the intake picker offers first, so no plausible upload is
# excluded by the narrowing. `doc_type` at upload is free text, though, so a
# document typed as something else is inert here -- which is why
# admissible_doc_types() surfaces the list on the intake screen.
_CORE = ["annual_report", "credit_appraisal"]


def _filter(sources, preferred, tier, lookback):
    return {
        "allowed_sources": list(sources),
        "preferred_sources": list(preferred),
        "min_source_tier": tier,
        "lookback_period_months": lookback,
        "minimum_evidence_items": 1,
        "web_search_enabled": False,
        "require_identity_corroboration": True,
    }


#: Keyed by SILO, because the discriminating question is the same for every
#: parameter in one: all eight account-conduct parameters read the same
#: documents over the same window.
EVIDENCE_BY_SILO = {
    # Banking conduct. The appraisal memo is authoritative for it by the tier-2
    # policy, and the bureau reports arrive as regulatory filings. TWELVE
    # months, because conduct is recent behaviour -- a clean record three years
    # ago is not evidence about this year's cheque returns, and a 36-month
    # window would let one in.
    "ACCOUNT_CONDUCT": _filter(
        _CORE + ["regulatory_filing"], ["credit_appraisal"], 2, 12),
    # Projections live in the appraisal memo, not in an annual report.
    "FR_FUTURE": _filter(_CORE, ["credit_appraisal"], 2, 18),
    "FR_FLEX": _filter(_CORE, ["credit_appraisal"], 2, 18),
    # Modifiers are notes-to-accounts questions: accounting quality,
    # contingent liabilities, unhedged forex.
    "FR_MODIFIERS": _filter(
        _CORE + ["regulatory_filing"], ["annual_report"], 2, 24),
    # Project financials, from the appraisal and the techno-economic report.
    "PPIR_FIN_SILO": _filter(_CORE, ["credit_appraisal"], 2, 18),
}

#: Industry- and business-level measurements are judged against the sector, so
#: the industry report earns its place where the rest of the house list does
#: not. Tier 3 rather than 2, because a recognised industry publication is the
#: right source for a sector operating cycle and is not audited.
EVIDENCE_BUSINESS = _filter(
    _CORE + ["industry_report"], ["annual_report", "industry_report"], 3, 36)


def _fill_evidence(raw):
    """Give every retrieval-backed parameter an evidence filter.

    A post-pass rather than an argument threaded through `qualitative()` and
    `measured()`, because the rule is per SILO and the builders do not know
    which silo they are being assembled into. Same shape as GUIDANCE and
    WEB_SEARCH: keyed, applied here, auditable as data.

    Never overwrites: the 44 the REM's own annexure supported keep exactly
    what they had, so this cannot quietly reinterpret supplied methodology.
    """
    filled = []
    for silo in raw["silos"]:
        for param in silo["parameters"]:
            if param.get("evidence"):
                continue
            if param["parameter_type"] == "numeric_derived":
                continue
            param["evidence"] = dict(
                EVIDENCE_BY_SILO.get(silo["code"], EVIDENCE_BUSINESS))
            filled.append(param["parameter_code"])
    return filled


def build():
    raw = _build()
    _fill_evidence(raw)
    # VERIFIED, not stamped. The hash a sign-off pins is the hash of this
    # config minus the sign-offs; it is recorded at signing and never
    # recomputed, so a later methodology change leaves the sign-off visibly
    # stale instead of silently current.
    digest = signed_hash(raw)
    raw["_sign_offs"] = [
        dict(entry,
             covers_config_hash_at_signing=SIGNED_AGAINST,
             stale=SIGNED_AGAINST != digest,
             **({} if SIGNED_AGAINST == digest else {
                 "stale_because":
                     "The config has changed since this was signed: it now "
                     "hashes to %s. The sign-off still stands for what it "
                     "covers, and does not extend to the change. Re-signing "
                     "means updating SIGNED_AGAINST in "
                     "scripts/convert_sme_rem.py to %s, which is a "
                     "governance act." % (digest, digest)}))
        for entry in SIGN_OFFS]
    return raw


def _build():
    return {
        "model_code": "SME_MANUFACTURING_V1",
        "version": 1,
        "entity_types": ["domestic_manufacturing_sme"],
        "coa_version": 1,
        "score_bound": "exclusive",
        "score_max": 10.0,
        "rating_scale": RATING_SCALE,
        # Unused on the tree path, but the field is not optional: stated as
        # zero so it never reads as a live weight.
        "aggregation": {"financial_weight": 0.0, "non_financial_weight": 0.0},
        "silos": SILOS,
        "hidden_note": (
            "The project branch -- project implementation risk and the "
            "post-project view -- is hidden on the methodology owner's "
            "instruction. Nothing is deleted: the parameters, weights and "
            "scorecards are all still in this file, and clearing the `hidden` "
            "flag on the six PIR/PPIR silos restores them. While it is "
            "hidden, `primary` selects the company scorecard alone."
            if HIDE_PROJECT else ""),
        "scorecards": SCORECARDS,
        "primary": PRIMARY,
        "rule_pipeline": RULE_PIPELINE,
        "coherence_rules": COHERENCE_RULES,
        "override_policy": {
            "max_notches_up": 1, "max_notches_down": 2,
            "reason_codes": ["FORWARD_LOOKING_INFO", "PEER_COMPARISON",
                             "POLICY", "OTHER"],
            "approver_role": "credit_head",
        },
        "prompt_policy": {
            "version": 1,
            "owner": "methodology.head",
            "notes": "SME manufacturing. Tier 1 rules are enforced in code "
                     "and cannot be changed from here.",
            "source_hierarchy": [
                "Audited financial statements and regulatory filings are "
                "authoritative.",
                "The credit appraisal memo is authoritative for account "
                "conduct and banking relationships.",
                "Management representation is corroborating, never "
                "sufficient on its own.",
            ],
            "recency_posture": "Evidence older than the parameter's lookback "
                               "window is reported as stale rather than "
                               "quietly relied on.",
            "decline_posture": "Return insufficient_evidence rather than "
                               "choosing the middle option. A weak or "
                               "conflicting reading is a finding, not a "
                               "not-applicable.",
            "contradiction_posture": "Where two admissible sources disagree, "
                                     "say so and cite both.",
            "tone": "Write for a credit committee: short, specific, and "
                    "sourced.",
        },
        "_source": "SME Manufacturing Model REM.docx, as supplied",
        "_generated_by": "scripts/convert_sme_rem.py",
        "_assumptions": ASSUMPTIONS,
        # Stamped below, once the rest of the config exists.
        "_sign_offs": [],
    }


def _check_option_order(raw):
    """O1 is the best option on every parameter, or the codes mean nothing."""
    for silo in raw["silos"]:
        for param in silo["parameters"]:
            scores = [o["score"] for o in param["answer_options"]]
            assert scores == sorted(scores, reverse=True), (
                "%s: options are not ordered best first" %
                param["parameter_code"])


def main():
    raw = build()
    _check_option_order(raw)
    with open(OUT, "w", encoding="utf-8") as handle:
        json.dump(raw, handle, indent=1, sort_keys=False)
        handle.write("\n")
    params = sum(len(s["parameters"]) for s in raw["silos"])
    refs = sum(len(s.get("parameter_refs") or ()) for s in raw["silos"])
    subs_count = sum(len(p.get("objective_sub_parameters") or ())
                     for s in raw["silos"] for p in s["parameters"])
    mults = sum(1 for s in raw["silos"] for p in s["parameters"]
                if p.get("multiplier_target"))
    print("wrote %s" % OUT)
    print("  silos %d  parameters %d  reused slots %d" %
          (len(raw["silos"]), params, refs))
    print("  multipliers %d  sub-parameters %d  scorecards %d" %
          (mults, subs_count, len(raw["scorecards"])))
    signed = {entry["assumption_index"] for entry in raw["_sign_offs"]}
    print("  assumptions: %d  signed off: %d  OPEN: %d"
          % (len(ASSUMPTIONS), len(signed), len(ASSUMPTIONS) - len(signed)))
    if signed:
        print("  signed off by %s on %s: %s"
              % (raw["_sign_offs"][0]["signed_off_by"],
                 raw["_sign_offs"][0]["signed_off_at"],
                 ", ".join(str(n) for n in sorted(signed))))
        if any(entry.get("stale") for entry in raw["_sign_offs"]):
            print("  *** STALE: the config has changed since those were "
                  "signed. They stand for what")
            print("      they cover and do not extend to the change. "
                  "Re-signing means updating")
            print("      SIGNED_AGAINST in this script -- a governance act, "
                  "not a regeneration.")
        print("  covering config hash %s (this file without _sign_offs)"
              % raw["_sign_offs"][0]["covers_config_hash_at_signing"])


if __name__ == "__main__":
    main()
