# BDB open questions (verbatim)

The Bahrain-specific questions recorded during the build. Each is quoted verbatim from commit `aa72df5f` (the week-4
tip), with its source `path:line`. Base keeps the Bahrain pack as product content (illustrative, unsigned, inactive);
these questions are what only the bank and the owner can answer before it is brought into force.

When an answer arrives, record it under its question with the date and who gave it, then turn it into overlay data under
`client/bdb/overlay/` (a master record, a rule-pack payload, a governed switch). Never turn an answer into a base code change.

## 1. Default language: `en`, or Arabic for Bahrain

| Source | Verbatim |
|---|---|
| `docs/handoff/w3-brief-c.md:225` | 5. One platform default language (`en`), no per-jurisdiction default; Bahrain could want `ar`. |
| `docs/handoff/w3-lane-c.md:194` | 5. One default language, `en`; or should Bahrain run Arabic as its default (this needs §5 #1)? |
| `docs/handoff/w4-brief-c.md:443` | 5. Default `en`, or Arabic for Bahrain: the switch is built. The shipped default stays `en`, and no pack changes it. |
| `docs/handoff/w4-lane-c.md:195` | 5. Default `en`, or Arabic for Bahrain: the switch is built. The shipped default stays `en`, and no pack changes it. |

## 2. Clause text per jurisdiction, or one global text

| Source | Verbatim |
|---|---|
| `docs/handoff/w4-brief-c.md:456` | 7. Per-jurisdiction clause text (Bahrain versus India wording), or one global text with placeholders? |
| `docs/handoff/w4-lane-c.md:207` | 7. Per-jurisdiction clause text (Bahrain versus India wording), or one global text with placeholders? |

## 3. CBB / IFSB Islamic risk weights, Musharaka especially

| Source | Verbatim |
|---|---|
| `docs/handoff/w3-brief-e.md:101` | - Capital is unchanged: CCF 1.0 funded and the standard exposure class. Record the CBB / IFSB risk weights as an open question, Musharaka especially. |
| `docs/handoff/w4-brief-e.md:431` | - **5 CBB / IFSB risk weights:** a governed block with illustrative values (T5). The real values are the owner's. |

## 4. Whether re-review scholars must differ

| Source | Verbatim |
|---|---|
| `config/jurisdiction-packs/BH-CBB/islamic-finance.json:97-98` | `"payload": {"rereviewScholarsMustDiffer": false, "illustrative": true},` — "whether a re-review after the credit decision (an amendment's round or a re-review of a stale review) must be given by scholars other than those of the standing round. Illustrative false = the built-in default; the bank's Sharia board decides it, through maker-checker." |

## 5. Limit release before utilisation for Islamic deals

| Source | Verbatim |
|---|---|
| `decision-service/src/main/java/com/helix/decision/commodity/ShariaMoneyGate.java:29-30` | A product processor's direct UTILISE at limit-service is not covered here (an open question for the owner; the BH-CBB content recommends {@code release_required_for_utilisation: true}). |
| `docs/INTEGRATIONS.md:790-791` | A product processor's direct UTILISE at limit-service is not covered: the BH-CBB content recommends the limit pack's `release_required_for_utilisation: true`, and the question is the owner's. |
| `config/jurisdiction-packs/BH-CBB/islamic-finance.json:64` | "… With this key true on the BH-CBB limit pack every node of a new tree is created SANCTIONED and is usable only after the CAD limit release, so the gates cover it. Whether it is mandatory is the owner's decision." |

(On base the recommendation's pack type is corrected from `LIMIT` to `EXPOSURE_LIMITS`, the pack that holds the key.)

## 6. Which BRD response-time line maps to which endpoint

| Source | Verbatim |
|---|---|
| `config/perf/targets.json:3` | "… The class bounds are the BDB RFP's response-time classes as read by the delivery team; which BRD line maps to which endpoint is an open question for the bank, and the endpoint map below is a default. …" |

The file as it stood is kept here as `docs/config/perf/targets.json`.

## 7. PDPL obligations

| Source | Verbatim |
|---|---|
| `config/jurisdiction-packs/BH-CBB/data-protection.json:5` | "Theme U. ILLUSTRATIVE retention periods and processing purposes for a bank in Bahrain, under the Personal Data Protection Law (Law No. 30 of 2018) and the CBB Rulebook's record-keeping rules. These are NOT legal advice and are NOT active: a bank's legal / compliance function reviews them and submits each record through Master Data (maker-checker); a second person approves it. …" |

The file holds 11 records; every obligation basis is an illustrative reading the bank must confirm.

## 8. Accepted ID types, their patterns and the eKYC provider

| Source | Verbatim |
|---|---|
| `helix-common/src/main/java/com/helix/common/individual/IndividualIdentityPolicySchema.java:420` | `ids.add(idType("CPR", "Bahrain CPR (personal number)", "^[0-9]{9}$", 3, "BH"));` |
| `…/IndividualIdentityPolicySchema.java:432` | `checks.add(map("idType", "CPR", "domain", "BH_EKYC", "identifierKey", "cpr", "matchFact", "matchResult",` |
| `…/IndividualIdentityPolicySchema.java:437-438` | "Shipped ILLUSTRATIVE (Theme P). The bank supplies its accepted ID types, their patterns and its eKYC provider; AADHAAR is not listed (the law limits storing it, an owner question)." |

## 9. Providers, licences, hosts and costs for the three Bahrain data domains

| Source | Verbatim |
|---|---|
| `config-service/src/main/java/com/helix/config/seed/MasterSeeder.java:1088-1108` | `BH_CR_REGISTRY` "Bahrain commercial registration (CR) register", `BH_CREDIT_BUREAU` "Bahrain credit bureau report", `BH_EKYC` "Bahrain CPR identity check (eKYC)" — each "CBB / Bahrain pack (illustrative): … as configuration". |
| `…/MasterSeeder.java:1114-1116` | `stubs.put("BH_CR_REGISTRY", new Object[]{"BHD", 90});` · `stubs.put("BH_CREDIT_BUREAU", new Object[]{"BHD", 30});` · `stubs.put("BH_EKYC", new Object[]{"BHD", 30});` (stub providers only, not approved) |

## 10. What the bank supplies for each BH-CBB pack, and whether any automated lane applies

| Source | Verbatim |
|---|---|
| `docs/JURISDICTION-PACK-BH-CBB.md:17-37` | the table's last column, "What the bank must supply", one row per pack (for example `DOA_MATRIX`: "the board-approved authority ladder (BHD 2m / 10m / 50m tiers shown)"). |
| `docs/JURISDICTION-PACK-BH-CBB.md:35` | `AUTO_DECISION_POLICY` `cbb_auto_decision_sme_illustrative` — "v1, inactive, unsigned, mode **OFF**" — "whether any automated lane applies at all" |

## 11. Who brings the pack into force, and in what order

| Source | Verbatim |
|---|---|
| `docs/JURISDICTION-PACK-BH-CBB.md:58-72` | "## How a bank brings it into force" — six steps: replace the illustrative values; put **BHD** on limit-service's governed FX table; sign each pack (policy, then model-risk, two different named people); enter each Bahrain data source's licensed provider, host and routing; review `data-protection.json` and submit each record; optionally map bureau scores into the scorecard. |
| `docs/JURISDICTION-PACK-BH-CBB.md:74` | "## Proof" |
