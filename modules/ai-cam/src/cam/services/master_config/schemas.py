"""Type-specific payload validation for the five masters.

Validation runs at save time (FR-A04): structural checks via Pydantic, then
referential checks (placeholders, doc-type codes, prompt bindings) against the
current master catalogue. Errors are returned as a list of human-readable
strings and surfaced as a 422 validation_error.
"""
from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, Field, StrictInt, ValidationError

from cam.common import external_queries as eq
from cam.common import limits, structure
from cam.common.annualisation import Measure, annualisation_side
from cam.common.placeholders import validate_placeholders

from .variants import ANY, MAX_KEY_LENGTH, SEP, compose_key, is_variant

# Widened from 64 to the full width of MasterItem.key so a section prompt can
# carry its industry and product axes in the key: a composed variant is three
# slugs joined by '__' ("p2_security_collateral_summary__oilfield_services__
# loan_syndication" is 67 characters). Widening only ADDS acceptable keys, so no
# existing master, export bundle or code-list entry changes meaning.
#
# Each check ends at "\Z", the end of the text: "$" also matches before a final
# line break, so "steel\n" passed a check written with it.
SLUG_RE = re.compile(rf"^[a-z0-9][a-z0-9_\-]{{1,{MAX_KEY_LENGTH - 1}}}\Z")
# A sector's knowledge-base guide is named by its code ("sector-<code>"), and
# the block a run reads takes no other kind (ADR-0048).
SECTOR_CODE_RE = re.compile(r"^[a-z0-9_]{1,64}\Z")


class ModelOverrides(BaseModel):
    # one call's own overrides; bounds from the table of limits (ADR-0046),
    # the same as a generate request's
    model: str | None = None
    temperature: float | None = limits.field(limits.OVERRIDES, "temperature")
    max_tokens: int | None = limits.field(limits.OVERRIDES, "max_tokens")


class TotalSpec(BaseModel):
    """A total row and the rows it is the sum of, checked column by column."""
    row: str = Field(min_length=1)
    of: list[str] = Field(min_length=2)


class TableSpec(BaseModel):
    """The shape one of a section's tables must have.

    `columns`/`rows` are EXACT and in order, for a table authored literally. The
    other forms are for the parts this format GENERATES, and using them is not
    laxity — using the exact form where the authored text is a placeholder is a
    WRONG check that fails a draft which did exactly as instructed. Two of the
    first contracts shipped that way: `p1_financials_at_a_glance` pins five row
    labels the prompt calls "RELATIVE, not literal" ("replace them with the two
    latest audited years"), and `p1_relationship_economics` pins column headers the
    prompt says to "relabel with the evidenced periods".
    """
    # EXACT headers / row labels, in order. Mutually exclusive with the forms below.
    columns: list[str] = []
    rows: list[str] = []
    # Where this format GENERATES part of a header or label, only the part it
    # mandates can be pinned — pinning the authored placeholder literally is not a
    # stricter check but a WRONG one, failing a draft that did as it was told:
    #   column_count   "exactly five rows ... and the ten columns"
    #   columns_start  the first column is literal, the rest become real years
    #   columns_end    `Total` and `SOTL` last, one column per bank in between
    #   rows_required  the eighteen mandated rows, sub-rows expressly permitted
    #   rows_prefixed  `CBRB [Date]` — the label is a prefix, the date is supplied
    #   row_count      "exactly five rows", the labels themselves being relative
    #   min_rows       one row per facility PLUS a mandatory Total
    column_count: int | None = Field(default=None, ge=1, le=40)
    columns_start: list[str] = []
    columns_end: list[str] = []
    rows_required: list[str] = []
    rows_prefixed: list[str] = []
    row_count: int | None = Field(default=None, ge=0, le=200)
    min_rows: int | None = Field(default=None, ge=1, le=200)
    totals: list[TotalSpec] = []
    # figures written to exactly this many decimal places (cells that are not
    # figures — `nil`, `[not provided]`, prose — are not candidates)
    decimals: int | None = Field(default=None, ge=0, le=6)
    no_empty_cells: bool = False


class SectionChecks(BaseModel):
    """Which checks a section gets, and what its structural contract is.

    The critics used to be one size for all twenty-six sections: a single
    `materiality` role master asked "does this cover everything material to a
    credit decision?" of a business assessment AND of a table whose contract is
    that nothing may be added to it. This is where a section says otherwise.
    """
    # the generic credit-materiality critic. Off for a section whose contract is a
    # shape rather than an argument — it cannot meaningfully fail the question, and
    # on a `passed: false` its revision loop invites the drafter to ADD rows.
    materiality: bool = True
    # cross-section figure agreement. Independent of the above: a mandated table
    # is exactly where a figure contradicting another section matters.
    consistency: bool = True
    # the deterministic structural verifier (cam.common.structure). No tokens.
    structure: bool = False
    # appended to the materiality role master for THIS section, so a section can
    # sharpen the question without every other section inheriting it
    critic_prompt: str = ""
    tables: int | None = Field(default=None, ge=0, le=20)
    table_specs: list[TableSpec] = []
    decimals: int | None = Field(default=None, ge=0, le=6)
    no_empty_cells: bool = False
    headings: list[str] = []
    # Mandated lines that are neither table nor sub-heading — the two page-header
    # fields a section is told to open with, the `Pack gaps:` line it must close
    # with. Prefix-matched and ordered, and excluded from max_extra_lines: charging
    # a line to both is what forces the prose cap to be widened until it means
    # nothing.
    required_lines: list[str] = []
    max_extra_lines: int | None = Field(default=None, ge=0, le=50)


class ExternalQuery(BaseModel):
    """One thing a section asks the outside world.

    Governed configuration, on the section's own prompt master under
    maker-checker, for the same reason the section's wording is: what the bank's
    platform searches for on its borrowers' names is the bank's decision, and it
    is not something to leave to whatever the code happened to hard-code.

    `query` may interpolate `cam.common.external_queries.QUERY_TOKENS` — a
    deliberate subset of what the prompt may use. See that module: a rendered
    block in a search box is a wasted vendor credit.
    """
    kind: Literal["news", "search"]
    query: str = Field(min_length=3, max_length=eq.MAX_QUERY_CHARS)
    # How far back to look. None = whatever the connector's own default is; a
    # sector outlook wants a wide window and an adverse-media screen a narrow one.
    recency_days: int | None = Field(default=None, ge=1, le=3650)
    # Caps THIS query, within the platform's own connector_max_items ceiling.
    max_items: int | None = Field(default=None, ge=1, le=20)


class PromptPayload(BaseModel):
    section_code: str
    section_name: str
    scope: Literal["section", "global"] = "section"
    # WHICH transactions this prompt serves. Both empty is the BASE prompt for the
    # section — the one the template references and the one that must exist. Set
    # either or both and this becomes a variant that only serves matching
    # transactions, with the base as the fallback (see variants.candidate_keys).
    #
    # These are the source of truth for the item key, not a description of it:
    # the key is composed from them at save time, so a prompt can never be filed
    # under an industry it does not claim.
    industry_code: str = ""
    product_code: str = ""
    prompt_text: str = Field(min_length=10)
    source_doc_types: list[str] = []
    # Legacy KPI-framework injection ({{industry_kpis}}). Retained so a bank that
    # keeps a central KPI master can switch it back on with the
    # kpi_injection_enabled setting; the sector metrics a section should use now
    # belong in that section's industry-specific prompt text.
    uses_industry_kpis: bool = False
    # when true, and a connector is enabled in settings, this section's
    # The obligor's negotiated TM-RAC parameters are handed to this section as
    # commentary material (ADR-0012): it can observe its own figures against them
    # and say where the transaction sits. NOT the assessment's verdicts — those are
    # reached after Part II is drafted, so a Part II section cannot be given them
    # without a dependency cycle.
    uses_rac_parameters: bool = False
    # extraction grounding is enriched with client-provided news/search context
    uses_external_context: bool = False
    rendering_hints: str = ""
    model_overrides: ModelOverrides | None = None
    # which checks this section gets, and its structural contract (see SectionChecks)
    checks: SectionChecks | None = None
    # WHAT this section asks the outside world, when it consults it at all. Empty
    # means "the run-level default" — the borrower and its industry — which is
    # what every opted-in section used to receive whether it suited them or not.
    external_queries: list[ExternalQuery] = []


class TemplateSection(BaseModel):
    order: int = Field(ge=1)
    section_code: str
    mandatory: bool = True
    # Structural grouping label (e.g. "PART I: CREDIT REQUEST AND BASIS OF APPROVAL").
    # Sections sharing a part are rendered under one part heading, emitted by the
    # exporters when the part changes — so the document's part structure is
    # deterministic configuration, not something a model has to remember to write.
    part: str = ""
    include_if_doctype: str | None = None
    length_guidance: str = ""
    fixed_format: bool = False
    # Section interlinking (FR-D08): section codes whose generated output is fed
    # in as grounding for this section, and which must finish before it starts.
    # depends_on_all is the executive-summary case: depend on every other section
    # (so it is drafted last, consuming the whole memo). Cycles are rejected.
    depends_on: list[str] = []
    depends_on_all: bool = False
    # WHO the section is written about, and whether the parties are covered
    # together or one at a time (FR-D12). Configuration rather than code, because
    # which sections need obligor-by-obligor commentary is a credit judgement the
    # bank owns and changes without a release.
    #   subject=transaction       the deal itself — structure, facility terms,
    #                             security. One commentary, about the borrower's
    #                             transaction, whoever ends up repaying it.
    #   subject=repayment_source  whoever the memo must actually assess: the
    #                             obligors, or — where repayment depends wholly on
    #                             a guarantor or insurer — those providers, who are
    #                             then treated as the obligors.
    #   commentary=per_entity     one labelled block per party in that set.
    #   commentary=combined       one commentary spanning them all (Part I).
    subject: Literal["transaction", "repayment_source"] = "transaction"
    commentary: Literal["combined", "per_entity"] = "combined"


class TemplatePayload(BaseModel):
    name: str = Field(min_length=3)
    # segment + relationship are codes from the 'segment' / 'relationship' code-list
    # masters (validated referentially below); the front end renders them as
    # dropdowns. Free strings here so the code lists own the allowed values.
    # ``any`` on either axis = this template serves every segment / every
    # relationship. The same sentinel the prompt-variant ladder uses (variants.ANY),
    # and the same meaning an empty ``products`` list already carried: one
    # template, no dimension. Without it a bank that runs three coverage segments
    # needs three copies of one document, and a fourth segment added through the
    # code-list master silently has no template and cannot generate.
    segment: str = Field(min_length=1)
    relationship: str = Field(min_length=1)
    # Products this template serves (codes from the 'product' code list). Empty
    # = serves every product in the segment. A transaction can only be generated
    # when a published template covers its segment + product combination.
    products: list[str] = []
    # Request types this template serves (codes from the 'review_type' code list:
    # renewal, concession, short_note, ...). Empty = a GENERAL template, serving
    # every request type. Selection by request type
    # (`GET /api/masters/resolve/template-select`) prefers a published template
    # that names the case's request type and falls back to a general one.
    review_types: list[str] = []
    template_instructions: str = ""
    # Part heading for the system-generated trailers (_deviations, _gaps), which
    # are appended after every configured section. Blank leaves them ungrouped.
    generated_sections_part: str = ""
    sections: list[TemplateSection] = Field(min_length=1)
    required_doc_types: list[str] = []


class CodeListEntry(BaseModel):
    code: str
    label: str = Field(min_length=1)
    active: bool = True
    order: int = 0
    # Hierarchical lists (e.g. product depends on segment): the code of the
    # PARENT list entry this one belongs to. Empty = valid under every parent.
    parent_code: str = ""


class CodeListPayload(BaseModel):
    """A managed reference/code list (code + display label), e.g. 'segment',
    'relationship', 'exposure_country' or 'product'. The front end reads active
    entries to populate dropdowns; a list naming a ``parent_list`` renders as a
    dependent dropdown filtered by the parent selection."""
    name: str  # must equal the item key, e.g. "segment"
    description: str = ""
    # this list is a CHILD of that code list; entries' parent_code values are
    # validated against it (e.g. product.parent_list = "segment")
    parent_list: str = ""
    entries: list[CodeListEntry] = Field(min_length=1)


class FileConstraints(BaseModel):
    formats: list[str] = []
    max_mb: int = Field(default=25, ge=1, le=100)
    max_count: int = Field(default=10, ge=1, le=50)


class DocTypePayload(BaseModel):
    code: str
    name: str = Field(min_length=2)
    description: str = ""
    synonyms: list[str] = []
    keywords: list[str] = []
    active: bool = True
    file_constraints: FileConstraints | None = None
    feeds_sections: list[str] = []


class IndustryPayload(BaseModel):
    sector_code: str
    sector_name: str = Field(min_length=2)
    industry_code: str
    industry_name: str = Field(min_length=2)


# A metric's components, for the interim-annualisation rule. The vocabulary and
# the rule itself live in cam.common.annualisation, because the orchestration
# worker has to render the same rule into the prompt and two copies of it drift.


class Kpi(BaseModel):
    code: str
    name: str = Field(min_length=2)
    definition: str = ""
    unit: str = ""
    polarity: Literal["higher_better", "lower_better"]
    benchmark: str | None = None
    sections: list[str] = []
    # The bank's rule: "any ratio which is a combination of profit and loss and
    # balance sheet item has to be annualised". Declaring the NATURE of each side
    # rather than a boolean flag means annualisation is DERIVED (see
    # ``requires_annualisation``), so the instruction can never drift from the
    # definition — and a flow/flow ratio is correctly left alone, because
    # annualising both sides cancels out.
    numerator: Measure | None = None
    denominator: Measure | None = None

    @property
    def requires_annualisation(self) -> bool:
        """True when an interim ratio must have its flow side scaled to a year."""
        return annualisation_side(self.numerator, self.denominator) is not None


class KpiSetPayload(BaseModel):
    industry_code: str
    kpis: list[Kpi] = Field(min_length=1)


# Deviation-checklist masters (policy + RAC). Both use the reserved key
# ``generic`` for the bank-wide checklist applied to EVERY proposal on top of
# the country/product/industry-specific ones.
GENERIC_KEY = "generic"
Severity = Literal["breach", "deviation", "advisory"]


# The format's "Policy Exception / Breaches" table has exactly three rows, always
# printed in this order. Every policy item declares which row it reports under, so
# that table can be RENDERED from the assessment rather than written a second time
# by a model reading the same documents (ADR-0011).
ExceptionFamily = Literal["credit_policy", "tmrac", "documentation"]


class PolicyItem(BaseModel):
    """One objective check a transaction is tested against.

    `requirement` is what the policy says. Where the requirement is measurable,
    the item also carries the TEST — metric, operator, threshold — so the verdict
    can state an observed value against a stated limit instead of an opinion about
    prose. A genuinely qualitative requirement ("KYC must be complete") leaves the
    test unset and is still assessed, in words; what it must not do is masquerade
    as a measurement.
    """
    code: str
    requirement: str = Field(min_length=5)
    category: str = ""
    severity: Severity = "deviation"
    guidance: str = ""
    # doc types that evidence this item (used to flag "cannot assess" honestly)
    evidence_doc_types: list[str] = []
    # which row of the format's exception table this item reports under
    exception_family: ExceptionFamily = "credit_policy"
    # The objective test, where the requirement has one. Same vocabulary as a
    # risk-acceptance criterion, deliberately: a limit means the same thing
    # whether the bank set it in policy or negotiated it per obligor, and one
    # vocabulary is what lets both render through the same code.
    metric: str = ""
    operator: Literal["gte", "lte", "eq", "range", "qualitative"] = "qualitative"
    threshold: str = ""
    unit: str = ""
    # The period the threshold is tested on. Absent means the policy did not say,
    # which is recorded rather than guessed — a half-year figure tested against a
    # full-year limit manufactures a breach that is not real.
    basis: Literal["as_reported", "annualised", "ltm", "forward_12m"] | None = None


class PolicyPayload(BaseModel):
    """Credit-policy checklist for one exposure country (key = that country code
    from the 'exposure_country' code list), or the reserved 'generic' policy."""
    country_code: str
    name: str = Field(min_length=3)
    description: str = ""
    items: list[PolicyItem] = Field(min_length=1)


# Document validity (ADR-0041). Bounded to 1 month .. 10 years: shorter is not a
# document lifetime, longer is "never" spelt as a number.
VALIDITY_MAX_MONTHS = 120
VALIDITY_MAX_YEARS = 10


class ValidityPayload(BaseModel):
    """How long a document of one type stays current, and from what (key = the
    doctype code).

    `period_end`: from the end of the period the document covers, read from its
    period label (an annual report's year end, an industry report's year); a
    label that cannot be read falls back to the received date, and says so.
    `received`: from when the platform received it (uploaded, or filed by the
    retrieval service). Expiry FLAGS a document; it never deletes or blocks one.
    """
    doctype_code: str
    # Strict, so only a JSON integer is accepted. Pydantic's lax int would store
    # `true` and `1.0` as 1 and the text "3" as 3: a value the maker never typed
    # as a number would publish as one.
    valid_for: StrictInt = Field(ge=1, le=VALIDITY_MAX_MONTHS)
    unit: Literal["months", "years"]
    measured_from: Literal["period_end", "received"]
    note: str = Field(default="", max_length=500)


class RacCriterion(BaseModel):
    """One risk-acceptance criterion.

    No longer a master's payload field (ADR-0010) — this is now the shape a
    criterion takes once it has been READ OUT of an uploaded RAC sheet. Keeping
    the model is what makes the switch invisible downstream: the deviation agent,
    the `ref` a finding quotes and the rendered section all still receive exactly
    this, whether it came from a validated payload or from a document.
    """
    code: str
    metric: str = Field(min_length=2)
    operator: Literal["gte", "lte", "eq", "range", "qualitative"] = "gte"
    # free text so "2.0x", "25%", "<=3 years", "AA-" all express naturally
    threshold: str = ""
    unit: str = ""
    severity: Severity = "deviation"
    guidance: str = ""
    # The basis the threshold is written against. Without it a criterion tested on
    # interim accounts is ambiguous, and the wrong basis produces a deviation that
    # is not real: a half-year cash flow over a full-year debt-service schedule
    # turns a compliant 1.55x DSCR into 0.78x against a 1.25x floor.
    basis: Literal["as_reported", "annualised", "ltm", "forward_12m"] | None = None


PAYLOAD_MODELS = {
    "prompt": PromptPayload,
    "template": TemplatePayload,
    "doctype": DocTypePayload,
    "industry": IndustryPayload,
    "kpi_set": KpiSetPayload,
    "codelist": CodeListPayload,
    "policy": PolicyPayload,
    "validity": ValidityPayload,
}

# which payload field must equal the item key
KEY_FIELD = {"prompt": "section_code", "doctype": "code",
             "industry": "industry_code", "kpi_set": "industry_code",
             "codelist": "name", "policy": "country_code",
             "validity": "doctype_code"}

GLOBAL_PROMPT_KEY = "global_standing_rules"

# Agent-role standing rules are governed prompt-master entries too (scope
# "global"): business admins tune the agents like any other prompt, under
# maker-checker, and they travel in the export bundle.
AGENT_RULE_KEYS = {
    "extraction": "agent_extraction_rules",
    "summarisation": "agent_summarisation_rules",
    "materiality": "agent_materiality_rules",
    "consistency": "agent_consistency_rules",
    # policy/RAC deviation agent (FR-D09)
    "deviation": "agent_deviation_rules",
    # reads risk-acceptance criteria out of the uploaded RAC sheet (ADR-0010).
    # The criteria the memo is judged against are now extracted rather than
    # authored, so HOW they are read is itself bank-governed.
    "rac_extraction": "agent_rac_extraction_rules",
    # The conversational co-pilot (FR-E05/E06) — the SEVENTH agent, and for a long
    # time the only one whose instructions lived in Python. It EDITS what the other
    # six drafted, so leaving it ungoverned meant the bank could tighten a standing
    # rule after an incident, watch generation change at the next run, and leave
    # the assistant that rewrites generation's output running the old method with
    # nothing on any screen saying so (ADR-0022).
    "copilot": "agent_copilot_rules",
}
GLOBAL_PROMPT_KEYS = {GLOBAL_PROMPT_KEY, *AGENT_RULE_KEYS.values()}


def is_section_prompt(key: str) -> bool:
    """A section prompt (keyed by section_code) — as opposed to the global standing
    rules or the agent-role rules. Only section prompts are stored in Opik."""
    return key not in GLOBAL_PROMPT_KEYS


def _resolved_deps(section, code_set: set[str]) -> set[str]:
    """A section's effective dependency set: depends_on_all expands to every
    other section; otherwise the explicit (valid) depends_on codes."""
    if section.depends_on_all:
        return code_set - {section.section_code}
    return {d for d in section.depends_on if d in code_set and d != section.section_code}


def _part_contiguity_errors(sections: list[TemplateSection]) -> list[str]:
    """Sections carrying the same ``part`` must be contiguous in ``order``.

    The exporters emit a part heading whenever the part label changes as they walk
    sections in order, so an interleaved part (I, II, I) would print its heading
    twice and split the part in the rendered document. Rejecting it at publish
    time keeps the rendered structure faithful to the configured one.
    """
    seen: list[str] = []
    for s in sorted(sections, key=lambda x: x.order):
        part = (s.part or "").strip()
        if seen and seen[-1] == part:
            continue
        if part in seen:
            return [f"sections: part '{part}' is not contiguous in order — sections "
                    "sharing a part must be consecutive"]
        seen.append(part)
    return []


def _dependency_cycle_errors(sections, code_set: set[str]) -> list[str]:
    """Reject a section dependency graph that is not a DAG (FR-D08): a cycle
    would deadlock the generation queue. Depends_on_all is included in the graph
    so exec-summary-style 'depend on everything' is validated too."""
    graph = {s.section_code: _resolved_deps(s, code_set) for s in sections}
    # WHITE=unvisited, GREY=on the current DFS stack, BLACK=done
    state: dict[str, int] = {}

    def visit(node: str) -> bool:
        state[node] = 1  # grey
        for dep in graph.get(node, ()):  # noqa: SIM110
            if state.get(dep, 0) == 1:
                return True  # back-edge -> cycle
            if state.get(dep, 0) == 0 and visit(dep):
                return True
        state[node] = 2  # black
        return False

    for code in graph:
        if state.get(code, 0) == 0 and visit(code):
            return ["sections: dependency cycle detected in depends_on "
                    "(the section graph must be acyclic)"]
    return []


def _prompt_key_errors(key: str, parsed, prompt_keys: set[str],
                       industry_codes: set[str], product_codes: set[str]) -> list[str]:
    """The key rules for a section prompt and its industry/product variants.

    The key is DERIVED from the payload, so the only question asked here is
    whether the maker's key matches the axes they declared. Getting this wrong
    silently would be the bad failure — a prompt filed under the wrong industry
    generates the wrong wording for a real transaction and nothing looks broken.
    """
    errors: list[str] = []
    expected = compose_key(parsed.section_code, parsed.industry_code, parsed.product_code)
    if key != expected:
        errors.append(f"key must be '{expected}' for section_code "
                      f"'{parsed.section_code}'" +
                      (f" on industry '{parsed.industry_code}'" if parsed.industry_code else "") +
                      (f" and product '{parsed.product_code}'" if parsed.product_code else ""))
    if SEP in parsed.section_code:
        errors.append(f"section_code must not contain '{SEP}' — it separates the "
                      "industry and product axes in the key")
    for axis, code, known in (("industry_code", parsed.industry_code, industry_codes),
                              ("product_code", parsed.product_code, product_codes)):
        if not code:
            continue
        if code == ANY:
            errors.append(f"{axis}: '{ANY}' is reserved for 'not dimensioned on this axis'")
        elif known and code not in known:
            errors.append(f"{axis}: unknown code '{code}'")
    if parsed.industry_code or parsed.product_code:
        if parsed.scope != "section":
            errors.append("only section-scope prompts can be dimensioned by industry or product")
        # A variant OVERRIDES a base prompt; without the base, a transaction the
        # variant does not match has nothing to generate from — and that shows up
        # as a failed run, not a failed save, unless it is caught here.
        elif parsed.section_code not in prompt_keys:
            errors.append(f"no base prompt for section '{parsed.section_code}': publish the "
                          "undimensioned prompt before adding an industry or product variant")
    return errors


def _checks_errors(checks: "SectionChecks | None") -> list[str]:
    """Refuse a check that cannot fail, and a contract that cannot be evaluated.

    Three ways to author something that reports a reassuring `passed` over nothing
    at all, all of them caught here rather than at generation time:

      * `structure: true` with no constraint behind it. It would verify a draft
        against silence and report a pass, on the run page and in the audit trail.
      * a table spec beyond the declared table count — the spec is unreachable, so
        every constraint in it is dead configuration that looks live.
      * a total naming a row the same table's declared rows do not contain, or
        naming itself as one of its own operands.
    """
    if checks is None:
        return []
    errors: list[str] = []
    contract = checks.model_dump()
    if checks.structure and not structure.declares_a_check(contract):
        errors.append("checks.structure is on but the contract declares nothing to check: "
                      "set tables, headings, max_extra_lines, decimals, no_empty_cells, "
                      "or a table_specs entry")
    if not checks.structure and structure.declares_a_check(contract):
        errors.append("checks declares a structural contract but checks.structure is off, "
                      "so none of it would run")
    if checks.tables is not None and len(checks.table_specs) > checks.tables:
        errors.append(f"checks.table_specs has {len(checks.table_specs)} entries but "
                      f"checks.tables is {checks.tables}: the extra spec(s) can never "
                      "match a table")
    for index, spec in enumerate(checks.table_specs):
        where = f"checks.table_specs[{index}]"
        # An exact list already fixes the header/labels completely, so anything
        # weaker alongside it is either redundant or contradictory — and a reader
        # cannot tell which without running it.
        if spec.columns and (spec.columns_start or spec.columns_end
                             or spec.column_count is not None):
            errors.append(f"{where}: columns is exact, so columns_start, columns_end and "
                          "column_count add nothing — drop them or drop columns")
        if spec.rows and (spec.rows_required or spec.rows_prefixed
                          or spec.row_count is not None or spec.min_rows is not None):
            errors.append(f"{where}: rows is exact, so rows_required, rows_prefixed, "
                          "row_count and min_rows add nothing — drop them or drop rows")
        if spec.row_count is not None and spec.min_rows is not None:
            errors.append(f"{where}: row_count is exact, so min_rows adds nothing")
        edges = len(spec.columns_start) + len(spec.columns_end)
        if spec.column_count is not None and edges > spec.column_count:
            errors.append(f"{where}: columns_start and columns_end name {edges} column(s) "
                          f"but column_count is {spec.column_count}")
        if spec.row_count is not None:
            named = max(len(spec.rows_required), len(spec.rows_prefixed))
            if named > spec.row_count:
                errors.append(f"{where}: {named} row(s) named but row_count is "
                              f"{spec.row_count}")
        declared = {r.strip().lower() for r in spec.rows or spec.rows_required}
        for total in spec.totals:
            if total.row.strip().lower() in {o.strip().lower() for o in total.of}:
                errors.append(f"{where}: total '{total.row}' names itself as one of its "
                              "own operands")
            if not declared:
                continue
            unknown = [name for name in [total.row, *total.of]
                       if name.strip().lower() not in declared]
            if unknown:
                errors.append(f"{where}: total '{total.row}' refers to row(s) {unknown} "
                              "that this table's declared rows do not contain")
    return errors


def _external_query_errors(parsed) -> list[str]:
    """Refuse a query spec that would be saved and then do nothing, or cost a
    vendor credit to retrieve noise."""
    queries = parsed.external_queries or []
    if not queries:
        return []
    errors: list[str] = []

    # The `checks`-without-`structure` trap, exactly. A section that declares
    # what to search for and has not opted into external context at all is a
    # section whose queries are stored, approved, and silently never run — and
    # nothing on any screen would say so.
    if not parsed.uses_external_context:
        errors.append("external_queries: this section declares queries but "
                      "uses_external_context is false, so none of them would ever "
                      "run — set uses_external_context, or remove the queries")

    if len(queries) > eq.MAX_QUERIES_PER_SECTION:
        errors.append(f"external_queries: at most {eq.MAX_QUERIES_PER_SECTION} per "
                      f"section ({len(queries)} declared); a section needing more "
                      "web searches than that is a section whose prompt has not "
                      "been thought through")

    seen: set[tuple[str, str]] = set()
    for i, q in enumerate(queries, start=1):
        where = f"external_queries[{i}]"
        unknown = eq.unknown_tokens(q.query)
        if unknown:
            errors.append(
                f"{where}: cannot use {unknown} in a query. A query may name "
                + ", ".join(sorted(eq.QUERY_TOKENS))
                + " — the others render as multi-line blocks, and a block in a "
                  "search box spends a credit to retrieve nonsense")
        signature = (q.kind, " ".join(q.query.lower().split()))
        if signature in seen:
            errors.append(f"{where}: duplicates an earlier {q.kind} query; it would "
                          "be de-duplicated at run creation anyway, so saying it "
                          "twice only misleads the next reader of this master")
        seen.add(signature)
    return errors


def validate_payload(mtype: str, key: str, payload: dict, *,
                     doctype_codes: set[str], prompt_keys: set[str],
                     industry_codes: set[str],
                     segment_codes: set[str] = frozenset(),
                     relationship_codes: set[str] = frozenset(),
                     codelist_codes: dict[str, set[str]] | None = None) -> tuple[dict, list[str]]:
    """Return (normalised_payload, errors)."""
    model = PAYLOAD_MODELS[mtype]
    try:
        parsed = model.model_validate(payload)
    except ValidationError as exc:
        return payload, [f"{'.'.join(str(p) for p in e['loc'])}: {e['msg']}" for e in exc.errors()]

    errors: list[str] = []
    lists = codelist_codes or {}
    product_codes = lists.get("product", set())
    country_codes = lists.get("exposure_country", set())
    key_field = KEY_FIELD.get(mtype)
    # A section prompt's key is COMPOSED from three payload fields rather than
    # equal to one of them, so it is checked in the prompt branch below.
    if key_field and mtype != "prompt" and getattr(parsed, key_field) != key:
        errors.append(f"payload.{key_field} must equal the item key '{key}'")
    if not SLUG_RE.match(key):
        errors.append("key must be a lowercase slug (a-z, 0-9, '-', '_')")

    if mtype == "prompt":
        errors += _prompt_key_errors(key, parsed, prompt_keys, industry_codes, product_codes)
        errors += validate_placeholders(parsed.prompt_text, doctype_codes)
        for code in parsed.source_doc_types:
            if code not in doctype_codes:
                errors.append(f"source_doc_types: unknown document type '{code}'")
        if parsed.scope == "global" and key not in GLOBAL_PROMPT_KEYS:
            errors.append("global-scope prompts must use one of the reserved keys: "
                          + ", ".join(sorted(GLOBAL_PROMPT_KEYS)))
        if parsed.scope == "section" and key in GLOBAL_PROMPT_KEYS:
            errors.append(f"'{key}' is reserved for a global-scope prompt")
        errors += _checks_errors(parsed.checks)
        errors += _external_query_errors(parsed)

    elif mtype == "template":
        errors += validate_placeholders(parsed.template_instructions, doctype_codes)
        # segment / relationship are code-list codes; enforced only once the list
        # is populated, so existing data keeps working until a list is defined.
        if segment_codes and parsed.segment not in segment_codes | {ANY}:
            errors.append(f"segment: '{parsed.segment}' is not in the 'segment' code list "
                          f"(use '{ANY}' to serve every segment)")
        if relationship_codes and parsed.relationship not in relationship_codes | {ANY}:
            errors.append(f"relationship: '{parsed.relationship}' is not in the "
                          f"'relationship' code list (use '{ANY}' to serve every relationship)")
        orders = [s.order for s in parsed.sections]
        if len(set(orders)) != len(orders):
            errors.append("sections: order values must be unique")
        codes = [s.section_code for s in parsed.sections]
        if len(set(codes)) != len(codes):
            errors.append("sections: section_code values must be unique")
        code_set = set(codes)
        for s in parsed.sections:
            if is_variant(s.section_code):
                errors.append(f"sections: '{s.section_code}' is an industry/product variant; "
                              "name the section and let generation resolve the variant")
            elif s.section_code not in prompt_keys:
                errors.append(f"sections: no prompt-master entry for section '{s.section_code}' (FR-A14)")
            if s.include_if_doctype and s.include_if_doctype not in doctype_codes:
                errors.append(f"sections: unknown include_if_doctype '{s.include_if_doctype}'")
            for dep in s.depends_on:
                if dep == s.section_code:
                    errors.append(f"sections: section '{s.section_code}' cannot depend on itself")
                elif dep not in code_set:
                    errors.append(f"sections: '{s.section_code}' depends_on unknown section '{dep}'")
        errors += _dependency_cycle_errors(parsed.sections, code_set)
        errors += _part_contiguity_errors(parsed.sections)
        for s in parsed.sections:
            # There is only ever one transaction, so there is nothing to iterate:
            # per-entity commentary needs a set of parties to write about.
            if s.commentary == "per_entity" and s.subject != "repayment_source":
                errors.append(f"sections: '{s.section_code}' asks for per-entity commentary "
                              f"but its subject is '{s.subject}', which is a single subject "
                              "(use subject='repayment_source')")
        for code in parsed.required_doc_types:
            if code not in doctype_codes:
                errors.append(f"required_doc_types: unknown document type '{code}'")
        if product_codes:
            for code in parsed.products:
                if code not in product_codes:
                    errors.append(f"products: '{code}' is not in the 'product' code list")
        if len(set(parsed.products)) != len(parsed.products):
            errors.append("products: values must be unique")
        review_codes = lists.get("review_type", set())
        if review_codes:
            for code in parsed.review_types:
                if code not in review_codes:
                    errors.append(f"review_types: '{code}' is not in the 'review_type' code list")
        if len(set(parsed.review_types)) != len(parsed.review_types):
            errors.append("review_types: values must be unique")

    elif mtype == "kpi_set":
        if key not in industry_codes:
            errors.append(f"kpi-set industry '{key}' is not in the industry taxonomy (FR-A09)")
        kpi_codes = [k.code for k in parsed.kpis]
        if len(set(kpi_codes)) != len(kpi_codes):
            errors.append("kpis: code values must be unique")

    elif mtype == "codelist":
        codes = [e.code for e in parsed.entries]
        if len(set(codes)) != len(codes):
            errors.append("entries: code values must be unique")
        for e in parsed.entries:
            if not SLUG_RE.match(e.code):
                errors.append(f"entries: code '{e.code}' must be a lowercase slug (a-z, 0-9, '-', '_')")
        if parsed.parent_list:
            if parsed.parent_list == key:
                errors.append("parent_list: a code list cannot be its own parent")
            parent_codes = lists.get(parsed.parent_list, set())
            if parent_codes:
                for e in parsed.entries:
                    if e.parent_code and e.parent_code not in parent_codes:
                        errors.append(f"entries: parent_code '{e.parent_code}' is not in the "
                                      f"'{parsed.parent_list}' code list")
        else:
            for e in parsed.entries:
                if e.parent_code:
                    errors.append(f"entries: '{e.code}' sets parent_code but no parent_list "
                                  "is declared on this code list")

    elif mtype == "policy":
        if key != GENERIC_KEY and country_codes and key not in country_codes:
            errors.append(f"policy key '{key}' is not in the 'exposure_country' code list "
                          f"(use '{GENERIC_KEY}' for the bank-wide policy)")
        item_codes = [i.code for i in parsed.items]
        if len(set(item_codes)) != len(item_codes):
            errors.append("items: code values must be unique")
        for i in parsed.items:
            if not SLUG_RE.match(i.code):
                errors.append(f"items: code '{i.code}' must be a lowercase slug")
            for code in i.evidence_doc_types:
                if code not in doctype_codes:
                    errors.append(f"items.{i.code}: unknown evidence document type '{code}'")

    elif mtype == "validity":
        # A rule for a type that does not exist would date nothing and look like
        # a policy in force. Checked against every doctype ITEM, retired ones
        # included, as every other reference is: the documents already filed
        # under a retired type keep being dated.
        if parsed.doctype_code not in doctype_codes:
            errors.append(f"doctype_code: unknown document type '{parsed.doctype_code}'")
        if parsed.unit == "years" and parsed.valid_for > VALIDITY_MAX_YEARS:
            errors.append(f"valid_for: {parsed.valid_for} years is longer than the "
                          f"{VALIDITY_MAX_YEARS}-year maximum")

    elif mtype == "industry":
        # A sector published under any other code could never have a guide, and
        # a run for it would ask for one the knowledge base refuses (ADR-0048).
        if not SECTOR_CODE_RE.match(parsed.sector_code):
            errors.append("sector_code must be a lowercase code (a-z, 0-9, '_'), "
                          "at most 64 characters")

    return parsed.model_dump(), errors
