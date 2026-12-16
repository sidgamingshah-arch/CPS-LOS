"""The parameter workbook: the tier-3 prompt text as a spreadsheet.

WHAT THIS IS FOR. Tier 3 -- what each parameter means, how to grade it, what
each option describes, what evidence is acceptable -- was authorable only by
editing config/models/*.json and redeploying. That is the layer a methodology
team actually iterates on, and it is naturally tabular, so a workbook is a
better authoring surface for it than JSON.

WHAT IT DELIBERATELY WILL NOT DO. It cannot change the scoring ARITHMETIC:
weights, option scores, numeric bands, formulas, silo structure, the rule
pipeline, caps, or the model's parameter and option CODES. Those columns are
exported so the author can see what they are editing against, and an edit to one
is REJECTED, never ignored -- silently dropping a weight change would let
someone believe a rating had changed when it had not.

Three reasons for that line, not one:

* Arithmetic changes belong under code review, where a diff is readable and a
  reviewer can reason about the whole scorecard at once.
* A shadow run compares a candidate against labels recorded per parameter and
  per option code. If the workbook could add or renumber options the comparison
  would be against a moved target, and the number the publish gate depends on
  would be meaningless.
* Weights and bands are the part of the model where a typo is silently wrong.
  Language, by contrast, is reviewable by reading it.

EMPTY MEANS EMPTY. An export fills every cell with its current value, so a blank
cell can only be a deletion the author made. Blanking a cell therefore CLEARS
the field rather than being ignored -- otherwise removing stale guidance would
be impossible from the workbook. The one guard is that an AI-scored parameter
cannot be left with no definition and no option descriptions, because that is
the text the model is asked to reason from.
"""
import copy
import json
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from . import xlsx
from .xlsx import Row, XlsxError

WORKBOOK_VERSION = 1

PARAMETERS = "Parameters"
OPTIONS = "Options"
SUB_PARAMETERS = "Sub-parameters"
EVIDENCE = "Evidence"
REVIEW = "Review"
ABOUT = "About"

# Every sheet is keyed on the parameter code, and Options additionally on the
# option code. Those two columns are the join, so they are read-only by
# definition: change one and the row no longer refers to anything.
PARAM_COLUMNS = ("Silo", "Silo name", "Parameter code", "Parameter name",
                 "Type", "Weight", "Mandatory", "Definition",
                 "Rating guidance")
# Parameter and silo NAMES are read-only. They are labels, not reasoning
# material: they appear in every screen, every stored explanation and every
# eval report, so renaming one is a change to the model's identity rather
# than to its guidance. The definition and the guidance are where the
# methodology language actually lives, and those are editable.
PARAM_EDITABLE = ("Definition", "Rating guidance")

OPTION_COLUMNS = ("Parameter code", "Parameter name", "Option code", "Score",
                  "Description")
OPTION_EDITABLE = ("Description",)

EVIDENCE_COLUMNS = ("Parameter code", "Allowed sources", "Preferred sources",
                    "Min source tier", "Lookback months",
                    "Minimum evidence items", "Web search enabled",
                    "Require identity corroboration")

REVIEW_COLUMNS = ("Parameter code", "Human review required",
                  "Escalate if option in", "Self consistency samples")

# The dimensions a parameter is reasoned across. Prompt scaffolding: nothing
# per dimension is scored or stored, so all three text fields are editable.
# The CODE is the join key and is also the closed list the validation chain
# checks a model's findings against, so it is read-only and rows cannot be
# added or removed here -- whether a parameter has four dimensions or five is a
# change to what the parameter means, not to how it is worded.
SUB_PARAM_COLUMNS = ("Parameter code", "Sub-parameter code", "Name", "Weight",
                     "Measurement")

EVIDENCE_FIELDS = {
    "Allowed sources": ("allowed_sources", "list"),
    "Preferred sources": ("preferred_sources", "list"),
    "Min source tier": ("min_source_tier", "int"),
    "Lookback months": ("lookback_period_months", "int"),
    "Minimum evidence items": ("minimum_evidence_items", "int"),
    "Web search enabled": ("web_search_enabled", "bool"),
    "Require identity corroboration": ("require_identity_corroboration",
                                       "bool"),
}

REVIEW_FIELDS = {
    "Human review required": ("human_review_required", "bool"),
    "Escalate if option in": ("escalate_if_option_in", "list"),
    "Self consistency samples": ("self_consistency_samples", "int"),
}

TRUE_WORDS = ("true", "yes", "y", "1", "t")
FALSE_WORDS = ("false", "no", "n", "0", "f")

INSTRUCTIONS = (
    "Edit the columns listed as EDITABLE below, then upload this file back on "
    "the Parameters tab. Leave the other columns alone.",
    "",
    "EDITABLE: Definition and Rating guidance on the Parameters sheet; "
    "Description on the Options sheet; Name, Weight and Measurement on the "
    "Sub-parameters sheet; every column on the Evidence and Review sheets.",
    "",
    "READ-ONLY: Silo, Silo name, Parameter code, Parameter name, Type, "
    "Weight, Mandatory, Option code, Score and Sub-parameter code. They are "
    "shown so you can see what you are editing against. "
    "Changing one is REJECTED with the row number rather than ignored -- "
    "weights, scores and bands change through the config file and a deploy, "
    "not through this workbook.",
    "",
    "A BLANK CELL CLEARS THE FIELD. Every cell is exported with its current "
    "value, so an empty cell is read as a deletion you meant to make. An "
    "AI-scored parameter cannot be left with no definition, and no option may "
    "be left with no description.",
    "",
    "DELETED ROWS ARE LEFT ALONE. If you remove a row entirely, that "
    "parameter keeps the text it has. Only rows present in the upload can "
    "change anything.",
    "",
    "SUB-PARAMETER WEIGHTS must still sum to 1.0 per parameter. They are not "
    "scored -- they are shown to the model as relative importance -- but a set "
    "that does not sum to 1 says something you did not mean.",
    "",
    "Lists (allowed sources, escalate-if-option-in) are comma-separated. "
    "Yes/no columns accept TRUE, FALSE, yes, no, 1 or 0.",
    "",
    "Do not edit the Config revision on this sheet. It is how the upload "
    "checks that you edited the revision that is still current -- if someone "
    "else published in the meantime, your upload is refused instead of "
    "silently reverting their change.",
)


class WorkbookError(Exception):
    """The workbook cannot be applied, with every reason found."""

    def __init__(self, problems: Sequence[str]):
        self.problems = list(problems)
        super().__init__("; ".join(self.problems))


class Merge:
    """The outcome of applying a workbook to a base config."""

    def __init__(self, config: dict, changes: List[dict], notes: List[str],
                 problems: List[str]):
        self.config = config
        self.changes = changes
        self.notes = notes
        self.problems = problems

    @property
    def ok(self) -> bool:
        return not self.problems

    def as_dict(self) -> dict:
        return {"changes": self.changes, "notes": self.notes,
                "problems": self.problems, "changed": len(self.changes)}


# ── walking the config ───────────────────────────────────────────────────────
def _parameters(raw: Mapping[str, Any], include_hidden: bool = True):
    """(silo, parameter) in config order.

    `include_hidden` is False for the EXPORT and True for the index the merge
    reads. A hidden silo -- the SME model's project branch -- is not part of
    the scorecard anyone is authoring, so its 15 parameters have no business on
    a sheet an analyst edits: they would read as live rows, and 80 option rows
    of a branch that does not score is noise in the one artefact whose job is
    to be reviewable. The merge still needs to SEE them, so that a row for one
    can be refused by name rather than quietly applied.
    """
    for silo in raw.get("silos") or ():
        if not include_hidden and silo.get("hidden"):
            continue
        for param in silo.get("parameters") or ():
            yield silo, param


def hidden_silo_codes(raw: Mapping[str, Any]) -> List[str]:
    """The hidden silos, in config order. Some carry no parameters of their
    own -- the SME model's PPIR_IR, PPIR_BR and PPIR_MR reuse the company
    ones -- so this is not derivable from the parameter list."""
    return [silo.get("code") or "" for silo in raw.get("silos") or ()
            if silo.get("hidden")]


def hidden_codes(raw: Mapping[str, Any]) -> Dict[str, str]:
    """Parameter code -> the hidden silo it belongs to.

    A code that ALSO appears in a live silo is not withheld. The engine
    supports reusing one parameter across silos, so a code can be both hidden
    (at the project level) and live (at the company level) at once -- and the
    live use is what an author is editing. Withholding it would have refused a
    perfectly ordinary edit. The SME model happens to have no such overlap
    today, so this is guarding a case that does not yet occur, which is exactly
    when it is cheap to get right.
    """
    live = {p.get("parameter_code")
            for silo in raw.get("silos") or () if not silo.get("hidden")
            for p in silo.get("parameters") or ()}
    return {code: silo.get("code") or ""
            for silo in raw.get("silos") or () if silo.get("hidden")
            for p in silo.get("parameters") or ()
            for code in [p.get("parameter_code")]
            if code not in live}


def _index(raw: Mapping[str, Any]) -> Dict[str, Tuple[dict, dict]]:
    return {p.get("parameter_code"): (s, p) for s, p in _parameters(raw)}


# ── export ───────────────────────────────────────────────────────────────────
def _yes(value: Any) -> str:
    return "TRUE" if value else "FALSE"


def _joined(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, (list, tuple)):
        return ", ".join(str(v) for v in value)
    return str(value)


def export(raw: Mapping[str, Any], *, revision: int, config_hash: str,
           exported_at: str, status: str = "published") -> bytes:
    """Render a config's tier-3 content as workbook bytes."""
    params, options, evidence, review = [], [], [], []
    dimensions = [list(SUB_PARAM_COLUMNS)]
    params.append(list(PARAM_COLUMNS))
    options.append(list(OPTION_COLUMNS))
    evidence.append(list(EVIDENCE_COLUMNS))
    review.append(list(REVIEW_COLUMNS))

    for silo, param in _parameters(raw, include_hidden=False):
        code = param.get("parameter_code")
        name = param.get("parameter_name") or ""
        params.append([
            silo.get("code"), silo.get("name"), code, name,
            param.get("parameter_type"), param.get("weight"),
            _yes(param.get("mandatory")),
            param.get("parameter_definition") or "",
            param.get("rating_guidance") or "",
        ])
        for option in param.get("answer_options") or ():
            options.append([code, name, option.get("code"),
                            option.get("score"),
                            option.get("description") or ""])
        for sub in param.get("objective_sub_parameters") or ():
            dimensions.append([code, sub.get("code"), sub.get("name") or "",
                               sub.get("weight"),
                               sub.get("measurement") or ""])
        block = param.get("evidence")
        if isinstance(block, Mapping):
            evidence.append([code] + [
                _joined(block.get(field)) if kind == "list"
                else _yes(block.get(field)) if kind == "bool"
                else block.get(field)
                for col in EVIDENCE_COLUMNS[1:]
                for field, kind in (EVIDENCE_FIELDS[col],)])
        block = param.get("review")
        if isinstance(block, Mapping):
            review.append([code] + [
                _joined(block.get(field)) if kind == "list"
                else _yes(block.get(field)) if kind == "bool"
                else block.get(field)
                for col in REVIEW_COLUMNS[1:]
                for field, kind in (REVIEW_FIELDS[col],)])

    about = [["Field", "Value"],
             ["Model code", raw.get("model_code") or ""],
             ["Config revision", revision],
             ["Config status", status],
             ["Config hash", config_hash],
             ["Exported at", exported_at],
             ["Workbook version", WORKBOOK_VERSION],
             ["", ""]]
    withheld = hidden_codes(raw)
    hidden_silos = hidden_silo_codes(raw)
    if hidden_silos:
        about += [
            ["Withheld from this workbook",
             "%d parameter(s) in %d hidden silo(s): %s"
             % (len(withheld), len(hidden_silos), ", ".join(hidden_silos))],
            ["", "Those silos are hidden in the published config, so they are "
                 "not part of the scorecard being authored and are not "
                 "exported. Nothing is deleted -- they are still in the config "
                 "file, and an upload leaves them untouched. A row added for "
                 "one of them is REJECTED rather than applied."],
            ["", ""],
        ]
    about += [["How to use this workbook", ""]]
    about.extend([["", line] for line in INSTRUCTIONS])

    sheets = [
        xlsx.Sheet(PARAMETERS, params,
                   widths=[12, 20, 26, 34, 16, 9, 11, 70, 70]),
        xlsx.Sheet(OPTIONS, options, widths=[26, 34, 11, 8, 70]),
        xlsx.Sheet(EVIDENCE, evidence, widths=[26, 40, 34, 14, 16, 20, 18, 26]),
        xlsx.Sheet(REVIEW, review, widths=[26, 22, 22, 22]),
        xlsx.Sheet(SUB_PARAMETERS, dimensions, widths=[26, 24, 36, 9, 80]),
        xlsx.Sheet(ABOUT, about, widths=[28, 96]),
    ]
    return xlsx.write_workbook(sheets)


# ── coercion ─────────────────────────────────────────────────────────────────
def _as_bool(text: str, where: str, column: str,
             problems: List[str]) -> Optional[bool]:
    word = str(text).strip().casefold()
    if word in TRUE_WORDS:
        return True
    if word in FALSE_WORDS:
        return False
    problems.append(
        "%s: %r is not a yes/no value for %s. Use TRUE or FALSE."
        % (where, text, column))
    return None


def _as_int(text: str, where: str, column: str,
            problems: List[str]) -> Optional[int]:
    word = str(text).strip()
    if not word:
        problems.append("%s: %s cannot be blank." % (where, column))
        return None
    try:
        # Excel hands back "3" for an integer but "3.0" is possible if the cell
        # was ever formatted as a decimal, so go through float and insist the
        # result is whole rather than truncating a real fraction silently.
        number = float(word)
    except ValueError:
        problems.append("%s: %r is not a number for %s."
                        % (where, text, column))
        return None
    if number != int(number):
        problems.append("%s: %s must be a whole number, not %s."
                        % (where, column, word))
        return None
    return int(number)


def _as_list(text: str) -> List[str]:
    parts = [p.strip() for p in str(text).replace("\n", ",").split(",")]
    return [p for p in parts if p]


def _same_number(sheet_text: str, base: Any) -> bool:
    try:
        return abs(float(str(sheet_text).strip()) - float(base)) < 1e-9
    except (TypeError, ValueError):
        return False


def _readonly_matches(row: Row, column: str, base: Any) -> bool:
    text = row.get(column)
    if isinstance(base, bool):
        return str(text).strip().casefold() in (
            TRUE_WORDS if base else FALSE_WORDS)
    if isinstance(base, (int, float)):
        return _same_number(text, base)
    return str(text).strip() == str(base or "").strip()


# ── import ───────────────────────────────────────────────────────────────────
def read_about(book: Mapping[str, List[List[str]]]) -> Dict[str, str]:
    """The About sheet as a field -> value mapping.

    Missing is not an error here: a caller that needs the revision says so, and
    a workbook someone rebuilt by hand without the sheet is still usable if
    they accept the staleness check being skipped.
    """
    rows = book.get(ABOUT) or []
    out: Dict[str, str] = {}
    for row in rows[1:] if rows else []:
        if len(row) >= 2 and str(row[0]).strip():
            out[" ".join(str(row[0]).split()).casefold()] = str(row[1]).strip()
    return out


def merge(base: Mapping[str, Any], data: bytes,
          expect_revision: Optional[int] = None) -> Merge:
    """Apply an uploaded workbook to a base config.

    Never raises for a content problem -- it collects every one, the same way
    config.loader does, because an author fixing a spreadsheet wants the whole
    list rather than one error per upload. It raises only when the FILE cannot
    be read at all.
    """
    book = xlsx.read_workbook(data)
    problems: List[str] = []
    notes: List[str] = []
    changes: List[dict] = []

    missing_sheets = [s for s in (PARAMETERS, OPTIONS) if s not in book]
    if missing_sheets:
        raise WorkbookError([
            "this workbook has no %s sheet. Download the workbook from the "
            "Parameters tab and edit that file rather than building one from "
            "scratch." % " or ".join(missing_sheets)])

    about = read_about(book)
    if expect_revision is not None:
        stamped = about.get("config revision")
        if not stamped:
            problems.append(
                "the About sheet has no Config revision, so this upload cannot "
                "be checked against what is published. Re-download the "
                "workbook and re-apply your edits to it.")
        elif str(stamped).strip() != str(expect_revision):
            problems.append(
                "this workbook was exported from config revision %s, but "
                "revision %s is published now. Someone else published in the "
                "meantime. Re-download the workbook and re-apply your edits, "
                "so their change is not reverted."
                % (stamped, expect_revision))

    declared_model = about.get("model code")
    base_model = base.get("model_code")
    if declared_model and base_model and declared_model != base_model:
        problems.append("this workbook is for model %s, not %s."
                        % (declared_model, base_model))

    candidate = copy.deepcopy(dict(base))
    index = _index(candidate)

    # A hidden silo's parameters are not exported, so a row for one can only
    # come from a hand-edited file. Refused by name and BEFORE anything is
    # applied -- not because editing hidden text is dangerous in itself, but
    # because an upload that silently wrote into a branch the methodology
    # owner has switched off is a change nobody reviewed. Dropping them from
    # the index as well means every later sheet refuses them too, with its own
    # row number, rather than only the Parameters sheet catching it.
    withheld = hidden_codes(candidate)
    if withheld:
        # The code is not in the same column on every sheet: Parameters leads
        # with Silo and Silo name, the rest lead with the code.
        code_column = {
            PARAMETERS: PARAM_COLUMNS.index("Parameter code"),
            OPTIONS: OPTION_COLUMNS.index("Parameter code"),
            EVIDENCE: EVIDENCE_COLUMNS.index("Parameter code"),
            REVIEW: REVIEW_COLUMNS.index("Parameter code"),
            SUB_PARAMETERS: SUB_PARAM_COLUMNS.index("Parameter code"),
        }
        for sheet, column in code_column.items():
            if sheet not in book:
                continue
            for number, row in enumerate(book[sheet][1:], start=2):
                code = str(row[column]).strip() if len(row) > column else ""
                if code in withheld:
                    problems.append(
                        "%s row %d: %s belongs to %s, which is hidden in the "
                        "published config and is not exported. Remove the row. "
                        "Nothing is deleted -- the parameter is still in the "
                        "config file, and an upload without it leaves it "
                        "exactly as it is."
                        % (sheet, number, code, withheld[code]))
        for code in withheld:
            index.pop(code, None)

    _merge_parameters(book, index, changes, problems)
    _merge_options(book, index, changes, problems)
    _merge_sub_parameters(book, index, changes, problems)
    _merge_block(book, EVIDENCE, EVIDENCE_COLUMNS, EVIDENCE_FIELDS, "evidence",
                 index, changes, problems)
    _merge_block(book, REVIEW, REVIEW_COLUMNS, REVIEW_FIELDS, "review",
                 index, changes, problems)

    problems.extend(text_problems(candidate))
    notes.extend(_untouched(book, index))
    return Merge(candidate, changes, notes, problems)


def _rows(book, sheet: str, columns: Sequence[str],
          problems: List[str]) -> List[Row]:
    if sheet not in book:
        return []
    try:
        return xlsx.table(book[sheet], columns)
    except XlsxError as exc:
        problems.append("%s sheet: %s" % (sheet, exc))
        return []


def _record(changes: List[dict], code: str, field: str, before: Any,
            after: Any, option: Optional[str] = None) -> None:
    if (before or "") == (after or ""):
        return
    entry = {"parameter_code": code, "field": field,
             "before": before, "after": after}
    if option:
        entry["option_code"] = option
    changes.append(entry)


def _merge_parameters(book, index, changes, problems) -> None:
    seen = set()
    for row in _rows(book, PARAMETERS, PARAM_COLUMNS, problems):
        code = row.get("Parameter code")
        where = row.where(PARAMETERS)
        if not code:
            problems.append("%s: the parameter code is blank." % where)
            continue
        if code in seen:
            problems.append("%s: %s appears twice on this sheet." % (where, code))
            continue
        seen.add(code)
        if code not in index:
            problems.append(
                "%s: %s is not a parameter in this model. The workbook cannot "
                "add parameters -- that is a config file change."
                % (where, code))
            continue
        silo, param = index[code]

        for column, base_value in (("Silo", silo.get("code")),
                                   ("Silo name", silo.get("name")),
                                   ("Parameter name",
                                    param.get("parameter_name")),
                                   ("Type", param.get("parameter_type")),
                                   ("Weight", param.get("weight")),
                                   ("Mandatory",
                                    bool(param.get("mandatory")))):
            if not _readonly_matches(row, column, base_value):
                problems.append(
                    "%s: %s is read-only. The workbook says %r and the model "
                    "says %r. Weights, types and structure change through the "
                    "config file and a deploy, not here."
                    % (where, column, row.get(column), base_value))

        for column, field in (("Definition", "parameter_definition"),
                              ("Rating guidance", "rating_guidance")):
            after = row.get(column)
            _record(changes, code, field, param.get(field), after)
            if after:
                param[field] = after
            else:
                param.pop(field, None)


def _merge_options(book, index, changes, problems) -> None:
    seen = set()
    for row in _rows(book, OPTIONS, OPTION_COLUMNS, problems):
        code = row.get("Parameter code")
        option_code = row.get("Option code")
        where = row.where(OPTIONS)
        if not code or not option_code:
            problems.append("%s: the parameter code and option code are both "
                            "required." % where)
            continue
        if code not in index:
            problems.append("%s: %s is not a parameter in this model."
                            % (where, code))
            continue
        if (code, option_code) in seen:
            problems.append("%s: %s option %s appears twice."
                            % (where, code, option_code))
            continue
        seen.add((code, option_code))

        _, param = index[code]
        if not _readonly_matches(row, "Parameter name",
                                 param.get("parameter_name")):
            problems.append(
                "%s: Parameter name is read-only here -- it is shown so the "
                "option rows are readable. The workbook says %r and the model "
                "says %r." % (where, row.get("Parameter name"),
                              param.get("parameter_name")))
        options = param.get("answer_options") or ()
        match = next((o for o in options if o.get("code") == option_code), None)
        if match is None:
            problems.append(
                "%s: %s has no option %s. The workbook cannot add or rename "
                "options -- the labelled set and every recorded decision refer "
                "to the option codes, so changing them would invalidate them."
                % (where, code, option_code))
            continue
        if not _readonly_matches(row, "Score", match.get("score")):
            problems.append(
                "%s: Score is read-only. The workbook says %r and the model "
                "says %r." % (where, row.get("Score"), match.get("score")))
        after = row.get("Description")
        _record(changes, code, "option_description", match.get("description"),
                after, option=option_code)
        match["description"] = after


def _merge_sub_parameters(book, index, changes, problems) -> None:
    """The dimensions, by (parameter, sub-parameter) code.

    Rows cannot be added or removed: the code list is what the validation
    chain checks a model's findings against, so adding a dimension here would
    change what the parameter means rather than how it reads.
    """
    seen = set()
    for row in _rows(book, SUB_PARAMETERS, SUB_PARAM_COLUMNS, problems):
        code = row.get("Parameter code")
        sub_code = row.get("Sub-parameter code")
        where = row.where(SUB_PARAMETERS)
        if not code or not sub_code:
            problems.append("%s: the parameter code and sub-parameter code are "
                            "both required." % where)
            continue
        if code not in index:
            problems.append("%s: %s is not a parameter in this model."
                            % (where, code))
            continue
        if (code, sub_code) in seen:
            problems.append("%s: %s dimension %s appears twice."
                            % (where, code, sub_code))
            continue
        seen.add((code, sub_code))
        _, param = index[code]
        subs = param.get("objective_sub_parameters") or ()
        match = next((s for s in subs if s.get("code") == sub_code), None)
        if match is None:
            problems.append(
                "%s: %s has no dimension %s. The workbook cannot add or rename "
                "dimensions -- the list is closed, and the model is refused if "
                "it answers one that was not supplied."
                % (where, code, sub_code))
            continue
        for column, field in (("Name", "name"),
                              ("Measurement", "measurement")):
            after = row.get(column)
            if not after:
                problems.append("%s: %s cannot be blank -- it is what the "
                                "model is told to look for." % (where, column))
                continue
            _record(changes, code, "sub_parameter.%s.%s" % (sub_code, field),
                    match.get(field), after)
            match[field] = after
        weight = _as_number(row.get("Weight"), where, "Weight", problems)
        if weight is not None and match.get("weight") != weight:
            changes.append({"parameter_code": code,
                            "field": "sub_parameter.%s.weight" % sub_code,
                            "before": match.get("weight"), "after": weight})
            match["weight"] = weight


def _as_number(text, where, column, problems):
    word = str(text).strip()
    if not word:
        problems.append("%s: %s cannot be blank." % (where, column))
        return None
    try:
        return float(word)
    except ValueError:
        problems.append("%s: %r is not a number for %s."
                        % (where, text, column))
        return None


def _merge_block(book, sheet, columns, fields, key, index, changes,
                 problems) -> None:
    seen = set()
    for row in _rows(book, sheet, columns, problems):
        code = row.get("Parameter code")
        where = row.where(sheet)
        if not code:
            problems.append("%s: the parameter code is blank." % where)
            continue
        if code in seen:
            problems.append("%s: %s appears twice on this sheet."
                            % (where, code))
            continue
        seen.add(code)
        if code not in index:
            problems.append("%s: %s is not a parameter in this model."
                            % (where, code))
            continue
        _, param = index[code]
        block = param.get(key)
        if not isinstance(block, Mapping):
            problems.append(
                "%s: %s has no %s block in this model, and the workbook cannot "
                "add one -- whether a parameter is evidence-gated at all is a "
                "config file decision." % (where, code, key))
            continue
        for column in columns[1:]:
            field, kind = fields[column]
            before = block.get(field)
            present = field in block
            blank = not row.get(column).strip()
            # An optional field the model never set exports as a blank cell. It
            # must come back absent, not as [] or 0 -- otherwise every download
            # and re-upload would rewrite the config and show phantom changes.
            if blank and not present:
                continue
            if kind == "bool":
                after = _as_bool(row.get(column), where, column, problems)
            elif kind == "int":
                after = _as_int(row.get(column), where, column, problems)
            else:
                after = _as_list(row.get(column))
            if after is None:
                continue
            if before != after:
                changes.append({"parameter_code": code,
                                "field": "%s.%s" % (key, field),
                                "before": before, "after": after})
            block[field] = after


def text_problems(raw: Mapping[str, Any]) -> List[str]:
    """The text an AI-scored parameter cannot be left without.

    Not in config.loader: the loader guards the arithmetic, and a model shipped
    before this workbook existed may legitimately have a parameter with no
    guidance yet. These are the two fields the prompt cannot be composed
    without, so they are checked where text is edited.
    """
    problems = []
    for _, param in _parameters(raw):
        code = param.get("parameter_code")
        subs = param.get("objective_sub_parameters") or ()
        if subs:
            total = sum(float(s.get("weight") or 0) for s in subs)
            if abs(total - 1.0) > 1e-6:
                problems.append(
                    "%s: the dimension weights now sum to %.6f, and must sum "
                    "to 1.0" % (code, total))
        ai = param.get("parameter_type") == "ai_qualitative"
        if ai and not (param.get("parameter_definition") or "").strip():
            problems.append(
                "%s is AI-scored and would be left with no definition. That is "
                "the text the model is asked to reason from, so it cannot be "
                "blank." % code)
        for option in param.get("answer_options") or ():
            if not str(option.get("description") or "").strip():
                problems.append(
                    "%s option %s would be left with no description. The "
                    "options are what the model and the analyst choose between."
                    % (code, option.get("code")))
    return problems


def _untouched(book, index) -> List[str]:
    """Rows the upload left out, so nothing about them changed.

    Reported per sheet rather than once: a parameter can be absent from
    Parameters (its definition and guidance are untouched) while its Options
    rows are present and edited, and a single note could not say that. The
    codes are read through the header, not by column position, because a
    reviewer may have moved or inserted columns.
    """
    notes = []
    for sheet, columns, what in (
            (PARAMETERS, PARAM_COLUMNS,
             "their definition and rating guidance are unchanged"),
            (OPTIONS, OPTION_COLUMNS,
             "their option descriptions are unchanged")):
        if sheet not in book:
            continue
        try:
            mentioned = {row.get("Parameter code")
                         for row in xlsx.table(book[sheet], columns)}
        except XlsxError:
            continue
        absent = sorted(set(index) - mentioned)
        if absent:
            notes.append("not on the %s sheet, so %s: %s"
                         % (sheet, what, ", ".join(absent)))
    return notes
