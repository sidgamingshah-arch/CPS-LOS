# The RBI / India jurisdiction pack (IN-RBI): the pack review and the identity domains

Week U2, lane d. IN-RBI is the regime Helix seeds by default (`RulePackSeeder.seedRbi()`: 18 codes over 16 pack
types). Its values were authored for the product, not read from a circular. This pack adds **content** that reviews
them against RBI publications, and two India identity data domains as configuration. Like every regime, it is
**overlay data, never a code branch**.

**Nothing in it is in force on delivery, and an unapplied base is byte-identical.** No seeder loads any file here,
no seeded pack version changes, and no new domain is listed on any counterparty's External data panel. Applied, the
overlays below only add **unsigned, inactive** pack drafts and domain records whose providers can never be called.

## What ships

| Piece | Where | State on delivery | What the bank must supply |
|---|---|---|---|
| The pack review | `config/jurisdiction-packs/IN-RBI/pack-review.json` | a content file, **not loaded** | its compliance function's confirmation that each source is the one in force; its own figures for every BANK_SUPPLIED value |
| The pack revisions | `config/jurisdiction-packs/IN-RBI/pack-revisions/manifest.json` (`helix.overlay/1`) | a content file, **not loaded**; applied, two unsigned, inactive drafts | the policy signer and a *different* model-risk signer for each draft |
| The identity domains `PAN_VERIFY`, `CKYC` | `config/jurisdiction-packs/IN-RBI/identity-domains/manifest.json` (`helix.overlay/1`) | a content file, **not loaded**; applied, two IN-RBI-only domains, each with ONE contract stub **not approved, not connected**, and a routing record | the licensed provider, its host on the DATA egress channel, the real identifier shapes and fact paths |
| Indian agencies | `pack-review.json` `agencies[]` | reviewed only; **no record added or changed** | an agency's own published scale before CRISIL / ICRA records could be authored |

## The pack review (`helix.jurisdiction-pack.pack-review/1`)

`packs[]` holds one entry per seeded IN-RBI **code** (its `type`, `seededCode`, `seededVersion` — 1 for every code
except the unsigned `rbi_doa_matrix_v2`, which is 2 — and `scope`).

- **`LEAVES`** — the six regulatory packs (EXPOSURE_LIMITS, CONCENTRATION_LIMITS, PROVISIONING, CDD_TIERS,
  CAPITAL_SA, ECRA_MAPPING) list every leaf of the seeded v1 payload once (`id`, JSON-pointer `path`, `unit`,
  `seeded`, `status`, `proposed`, `source`, `reason`). A leaf is a scalar, or a list of scalars taken as one value.
- **`PACK`** — every other code, at pack level: BANK_SUPPLIED for the bank's own models, authorities, prices and
  processes (RATING_PD_MAP, SCORECARD, LGD_MAP, GROUP_GRADE, DOA_MATRIX ×2, PRICING, WORKFLOW_DEFINITION ×2,
  ASSESSMENT_METHOD, AUTO_DECISION_POLICY); NOT_STATED for NPA_STAGING: its DPD and SMA cuts (and the restructure
  hold and classification floor) mirror the PROVISIONING keys in `FLAT_PROVISIONING_KEYS` and are reviewed there;
  `irac.lossMinDpd`, `irac.lossGrades`, `eclStaging.stage2Grades`, `stage3Grades` and `lifetimePdHorizonYears`, and
  `restructure.stageFloor` and `daysPerMonth` have no PROVISIONING twin and are not reviewed.

**The status vocabulary is closed.**

| Status | Meaning |
|---|---|
| `NOT_STATED` | no source was retrieved, or the source states the value under conditions the pack cannot express (for example by sector, where the pack holds one value). `proposed` and `source` are null; `reason` names the gap |
| `BANK_SUPPLIED` | a figure about the bank or its own vocabulary that no circular states (its capital base, its authority names, its product mappings) |
| `SOURCED_CONFIRMED` | the source states the seeded value |
| `SOURCED_CHANGE` | the source states another value (`proposed`, the same JSON type) |

A `source` is an RBI publication on `rbi.org.in`: its reference as printed, date, title, paragraph, https URL,
retrieval date, the sha256 of the bytes retrieved, and a **verbatim quote** (at most 600 characters of the page's
text) with `quoteFigure` inside it and `quoteScale` (1; 1e5 / 1e7 for lakh / crore; 12 for years held in months).
`number(quoteFigure) × quoteScale` must equal `proposed` (a per cent read as a RATIO divided by 100; a figure under a
column printed `(%)` reads as a per cent). Only an HTML page retrieved with a raw HTTP fetch counts; never a search
result, a summary, a mirror, client material or memory.

`heldFor: "NPA_STAGING"` marks every PROVISIONING entry whose key is one of `NpaStagingSchema.FLAT_PROVISIONING_KEYS`
(the DPD and SMA cuts, the SICR keys, the restructure hold and floor). Such a value is never drafted into
PROVISIONING: moving a cut is an NPA_STAGING act with its Staging Impact Preview.

### What was sourced (retrieved 2026-12-24)

| Entry | Path | Seeded | Status | Source |
|---|---|---|---|---|
| EL-01 / CL-06 | single counterparty limit | 0.15 | **SOURCED_CHANGE → 0.20** | Large Exposures Framework, RBI/2018-19/196, ¶5.1: "… must not be higher than 20 percent of the bank’s available eligible capital base at all times." |
| EL-02 / CL-08 | group of connected counterparties | 0.25 | SOURCED_CONFIRMED | the same circular, ¶5.2 (25 percent) |
| PV-08 | `irac_provision_rates/LOSS` | 1.00 | SOURCED_CONFIRMED | IRAC Master Circular, RBI/2025-26/13, ¶5.2 (100 percent) |
| PV-17 – PV-19 | doubtful age bands D1 / D2 / D3 (secured portion) | 0.25 / 0.40 / 1.00 | SOURCED_CONFIRMED | the same, ¶5.3.2 (25 / 40 / 100 %) |
| PV-20 | `irac_doubtful_unsecured_rate` | 1.00 | SOURCED_CONFIRMED | the same, ¶5.3.1 (100 percent) |
| PV-16 | `crilc_exposure_threshold` | ₹5 crore | SOURCED_CONFIRMED | the same, ¶8.5 (₹5 crore and above) |
| PV-13 – PV-15 | SMA-0 / 1 / 2 cuts | 30 / 60 / 90 days | SOURCED_CONFIRMED, **held for NPA_STAGING** | the same, ¶8.1 |

The circular's base for the large-exposure limits is the **eligible capital base**, as the circular's paragraph 5.3
defines it (Tier 1 capital as per the last audited balance sheet, plus Tier 1 infused after that date on the conditions the
paragraph sets; paragraph 5.3 is not among the recorded quotes, and
`--verify-sources` checks its defining sentence on the same page). The pack reads its limits against its
BANK_SUPPLIED `capital_base`, which the seeder's own javadoc describes as the bank's capital funds. **The 0.20
revision is correct only when `capital_base` holds the eligible capital base** (Tier 1, not Tier 1 plus Tier 2), and
the same figure is read by every limit the pack states against it. The circular's figures are ceilings ("must not be
higher than"), not required settings. The Board's additional 5 percent in exceptional cases is not expressed by the
pack.

### What is NOT_STATED

- Retrieved, but conditional (the pack holds one value where the source states several): the standard-asset rate
  (by sector), the sub-standard rate (an unsecured addition), the single doubtful rate (by age band), the NPA cut
  (whether the engine's comparison reads "more than 90 days"), the doubtful classification and the two doubtful
  age-band cuts (PV-10, PV-21, PV-22: the IRAC Master Circular states them as a period in a category, ¶4.1.2 and
  ¶5.3.2, where the pack holds a DPD count), the UBO threshold (by entity type, KYC Master Direction) and the re-KYC
  intervals (by customer risk category, not CDD tier).
- Not retrieved in this review: CAPITAL_SA and ECRA_MAPPING (cut, Tier 3), the sector / geography / unsecured caps,
  the SICR keys, the restructure keys and the drawing-power margins.

Counts per status are in the lane's handoff, `docs/handoff/u2-lane-d.md` §1.

## How a bank brings a revision into force

1. **Read first.** `python3 scripts/apply_overlay.py config/jurisdiction-packs/IN-RBI/pack-revisions/manifest.json
   --plan` prints each step's base (the line's latest version) and head; it writes nothing.
2. **The maker** runs `--role maker` under their own identity. Each step drafts the line's next version: the base's
   code, the patched value, `active` false, both signatures null. The seeded v1 stays in force. `--check` reports
   each step DRIFT until it is signed.
3. **The signers.** The policy signer and a *different* model-risk signer sign each draft, on the rule-pack screens or
   in the bank's client overlay. The manifest has no sign-off step: signing is the bank's act, never content's.
4. **The bank's own figures.** The bank's `capital_base` / `portfolio_base` belong in its own version (a client
   overlay's `pack-patch`), drafted the same way.

The manifest is `illustrative: true` as a label only: `apply_overlay.py --stage production` does not refuse it (its
production refusals read a payload's own `illustrative` flag and a seeded illustrative base, and these bases are
neither). The gate is the two signers: nothing drafted here applies until both have signed.

## How a bank connects PAN_VERIFY / CKYC

1. Apply `config/jurisdiction-packs/IN-RBI/identity-domains/manifest.json`: a maker run, then a *different*
   `master-checker`, alternating until `--check` exits 0 (each later record waits on the approval of the one before).
   **Every payload in the shipped manifest is `illustrative: true`, so `--stage production` refuses all of it**
   (`e2e_pan_ckyc_domains` asserts the refusal names every master step): the shipped file as-is is for `uat` or
   evaluation only. For production the bank copies the manifest into its client overlay
   (`client/<name>/overlay/manifest.json`), replaces the stub providers with its licensed provider (`approved`,
   licence, coverage, host), confirms the identifier shapes and the fact paths with that provider's contract, sets
   `illustrative: false` on each payload, and then applies it under `--stage production`. Nothing in the shipped
   manifest is approved or active.
2. Enter the licensed provider: an `EXTERNAL_DATA_PROVIDER` record with `approved: true`, its licence reference,
   coverage and exact host, approved by a second person; put the host on the DATA egress channel; point the routing
   record at it.
3. Optionally map the identity policy (`INDIVIDUAL_IDENTITY_POLICY` `onlineChecks`: PAN → PAN_VERIFY, identifier
   `panNumber`, match fact `matchResult`) in the bank's client overlay (`docs/INDIVIDUALS.md` §10).

**What the domains hold.** Each is scoped to IN-RBI (`jurisdictions`), declares the counterparty's own `pan` and a
request-entered `panNumber` under the identity policy's PAN pattern (a field PII masking already masks), and lands
minimal facts only: PAN_VERIFY `matchResult` (required) and `panStatus`; CKYC `recordStatus` (required) and
`lastUpdatedOn`. There is no name, date of birth, address, photo, contact detail, relative, CKYC identifier or Aadhaar
field. **What is sent is wider than what lands:** the hub sends one subject for every domain (the legal name,
registration number, CIN, GSTIN and country beside the PAN); narrowing it is hub code, not configuration. Until a
provider is approved, nothing is sent.

## Proof

- `scripts/e2e_in_rbi_pack.py` — the review's completeness against the live seeded packs, the quote rule, the shipped
  and a probe pack-patch drafted unsigned and inactive through the overlay tool, `--check` drift, and every existing
  IN-RBI / AE-CBUAE pack version and consumer read byte-identical. `--verify-sources` re-fetches each source (needs
  the network; never in the regression).
- `scripts/e2e_pan_ckyc_domains.py` — the identity-domains overlay applied by maker ≠ checker; unapproved stubs 409
  with nothing sent, another jurisdiction 409, a mis-shaped PAN 400 never echoed, a request PAN masked; a suite-only
  provider lands typed facts; the PAN mapping as configuration; the counterparty master, the D3 stubs, the BH
  domains, the identity policy and the pack canon byte-identical.
