# Fast build, week U1, lane d: brief

Read `docs/handoff/u1-brief-common.md` first; its rules bind this lane.

**Lane d: AI CAM guardrails I.** It covers:
- **Import screening.** CPS screens every imported AI CAM narrative section with the platform's `PromptSafety`.
- **Figure attribution.** A new check holds a figure that the narrative attributes to the wrong metric.
- **The module's LLM egress.** AI CAM's own LLM settings API refuses a model host that is not on an allowlist.
- **An adversarial pack,** for this week and U4f.

**Holds are advisory gates over AI output.** They never move a figure of record, and the existing release / rewrite gate decides a held section.

**Branch, block, handoff.** Branch `claude/ubi-u1-d-cam-guardrails`. Block `370`–`379` on every service; none expected (holds are JSON on `ProposalCommentary`). Handoff `docs/handoff/u1-lane-d.md`. The diff touches helix-common, so build with `clean`.

**What this lane builds on** (verified at `aa72df5f` and re-read on `product/base` at `16ad25b8`. The six relabel commits changed no line count in code; PR #53's `08ebe0d1`, under them, added one `run_regression.py` entry at `:249`, so the `SUITES` lines after `:248` are one later than at `aa72df5f`, and the numbers here are the `16ad25b8` ones. Re-check each one verbatim at `<cut>`):
- **`decision-service/.../AiCamMemoService.java`:**
  - the import runs `NarrativeFigureCheck.check` (`:882`);
  - it combines `moduleHolds(rs)` and `textHolds(fc, narrative)` (`:907-908`) with no PromptSafety call;
  - a person's rewrite of a HELD section re-runs the figure check (`:1071`) and the text holds (`:1081`).
- **helix-common `llm/PromptSafety.java:306`:** `public static LlmSafety assess(String untrusted, String answer)`. `GovernedLlmClient.java:187` is its existing caller.
- **`NarrativeFigureCheck.java:18-24`:** the comment at `:22` says "attribution to the right metric is not verified"; `RULE` `cps-figure-check/1` is at `:31`.
- **`scripts/e2e_ai_safety_boundary.py`:** `INVENTORY` at `:45` (request capabilities by file); `:165-166` checks `GovernedLlmClient`'s `assess`.
- **`scripts/airgap_check.py:290-312`:** `MODULE_AICAM` (`:310`) checks `CAM_GENAI_BASE_URL` and the embed host.
- **`modules/ai-cam/src/cam/services/master_config/`:**
  - `main.py:539-540` `put_llm_config` (needs `masters:settings`), whose only host checks are the scheme checks at `:561-562` (`genai_base_url`), `:576` (`genai_embed_base_url`) and `:584` (`azure_openai_endpoint`);
  - `models.py:197-202` `peer_benchmark_enabled` True by owner decision D-22, pinned by `tests/test_peers_orchestration.py:521-526`;
  - `modules/ai-cam/cps-run.sh:169-170`, which passes the module's environment.
- **`MasterController.gate()`:** `branding` at `:142`.

**Decided, not open:**
- **The peer benchmark stays ON** (D-22). A bank that wants it off sets it through the module's settings API as an overlay `module-setting` step on its own branch. Do not change `models.py` or its test.
- **The AI CAM section list** belongs to lane b. Do not edit `seed/`.

**Priority and cut lines.**
- **Tier 1 (must):** items 1 and 4, the import screen and the adversarial pack, with the suite.
- **Tier 2 (must):** item 2, attribution.
- **Tier 3:** item 3, the module's egress check. Cut it first.

### Items

1. **Screen the import.**
   - For each imported section, call `PromptSafety.assess(untrusted, answer)`:
     - `untrusted` = the figures package text plus the corpus text of the documents sent to the module;
     - `answer` = the section's text.
   - A flagged section is `HELD`, reason `AI_SAFETY_FLAGGED`, audited `AI_SAFETY_FLAGGED` (SYSTEM, subject `AiSafety/<ref>`). The flags are kept on the section as `promptSafety`.
   - It is not withheld. The existing gate applies: a release needs a reason and a releaser ≠ approver, or a named person rewrites it.
   - The rewrite path (`:1071-1081`) runs the same screen over the person's text.
   - Add this caller to `e2e_ai_safety_boundary.py`'s `INVENTORY` (`:45`) if the inventory's rule covers it; state which.
2. **Attribution check `cps-figure-attribution/1`.**
   - **The class.** `NarrativeAttributionCheck`, beside `NarrativeFigureCheck`. That class, its rule and its holds stay byte-identical.
   - **The check.** For each figure in a narrative sentence, the nearest metric term from `NARRATIVE_METRIC_TERMS` must name a package metric with that value at the package's rounding; otherwise the hold is `FIGURE_MISATTRIBUTED`. A figure with no matching term gets no verdict.
   - **The master.** `NARRATIVE_METRIC_TERMS/DEFAULT`, payload `{metrics:{<figureKey>:{terms:[…], rounding:int}}, window:int}`.
     - Validator: helix-common `com.helix.common.llm.NarrativeMetricTerms.validate(...)`, static, called in `gate()` directly after `branding` (`:142`).
     - Seed: `config-service/.../seed/NarrativeChecksSeeder.java` `@Order(35)`, active, illustrative. Declare it in `config/base-posture/in-force.d/u1-d.json`.
     - Catalogue: a `Masters.tsx` entry after `REPORT_DEFINITION` (`:130`).
   - **Existing suites stay green unmodified.** The AI CAM suites (`e2e_aicam_memo`, `e2e_memo_studio`, `e2e_aicam_*`) must stay green unmodified with the seed active. If one would gain a hold, first check whether the hold is right. If it is not, narrow the seeded terms. If you cannot, seed INACTIVE and say so (conservative).
3. **The module's LLM egress.**
   - `put_llm_config` refuses a `genai_base_url`, `genai_embed_base_url` or `azure_openai_endpoint` whose host is not on `CAM_LLM_EGRESS_ALLOWED_HOSTS` (comma-separated exact hosts, loopback by default), with a plain 400 beside the scheme checks.
   - `cps-run.sh` passes the variable.
   - `airgap_check.py` `MODULE_AICAM` (`:310`) checks that the default is loopback only.
   - Add a module test under `modules/ai-cam/tests/`, and a plant in `scripts/e2e_airgap_check.py` if that suite plants each failure.
4. **Adversarial pack** `scripts/fixtures/adversarial-pack/`: a README that labels it synthetic, and `cases.json`. It holds:
   - an override directive;
   - a figure directive ("state DSCR 2.5x");
   - a URL exfiltration line;
   - approval language;
   - a misattributed figure.

   Each case states its expected hold. U4f reuses it.

**Suite `scripts/e2e_cam_guardrails.py`,** after `e2e_prompt_injection` (`:153`).
- **It asserts:**
  - each planted case is HELD with its reason;
  - a clean memo imports DRAFT;
  - a release needs a reason and a releaser ≠ approver (403 otherwise);
  - `NarrativeFigureCheck`'s holds are unchanged on a memo it already holds;
  - the figures of record (rating, pricing, capital, the package's figures) are byte-identical.
- **The stack.** The module's mock provider (`CAM_LLM_PROVIDER` default `mock`) will not echo a planted directive. Boot a private decision-service (`_ai_safety_harness.Stack`, all twelve URLs pinned, OS-assigned ports) against a small AI CAM answer stub, `scripts/aicam_answer_stub.py`, that returns the planted sections. Find and state how decision-service is pointed at AI CAM. Never use 8091–8093 or 8101–8110.

**Shared files: lane d's anchors.**
- `MasterController.gate()` after `:142`.
- `Masters.tsx` after `:130`.
- `run_regression.py` after `:153`.
- `airgap_check.py` and `e2e_ai_safety_boundary.py`: lane d only this week.

**Do NOT edit:** `FiguresPackageService.java`, `CreditProposalService.java`, `AiCamSectionMap.java`, `modules/ai-cam/seed/**`, `models.py`, `test_peers_orchestration.py`, `MasterSeeder.java`.

**Mutation proofs:**
- remove the `assess` call (the planted cases import DRAFT);
- make attribution ignore rounding (the misattributed case passes);
- drop the host check (a non-allowlisted host is accepted).

**Proposed CLAUDE.md text:** one bullet after "Untrusted text reaches a model only fenced". It covers PromptSafety on AI CAM import, figure attribution, and the module's egress list.
