"""Correct the defects in the methodology owner's exported prompt table.

The generator that produced `config/models/sme_manufacturing_v1.rem_prompts.tsv`
shifted several fields, and the shift reaches the rendered prompt: fifteen
numeric parameters tell the model `Optional=Operating PBITDA / Net Sales`, which
is a formula presented as an optionality flag. The formulas are not lost -- they
are in the wrong columns -- so this recovers them rather than re-deriving them
from the REM.

The method is parse, patch, re-emit. `parse` splits a rendered prompt into its
fields, `render` puts one back together, and `render(parse(t)) == t` is asserted
for every row before anything is patched. That equality is the whole safety
property: it means a corrected prompt differs from the original ONLY where a
correction was applied, and never because re-rendering drifted.

Six defects, each recorded as a Correction with a reason:

  TRANSPOSED_TRIPLE  Formula / Required accounts / Basis are each one slot off
                     for the fifteen rows whose Basis reads the placeholder
                     "REM-defined basis". The real formula is in the `optional`
                     column, the accounts are on the Formula line, and the basis
                     is on the Required accounts line.
  MISPLACED_FORMULA  Two more rows carry the formula in `optional` while the
                     Formula line reads "direct input per REM". Basis and
                     accounts are already right on those.
  OPTIONAL_FLAG      `optional` is then a real boolean again, taken from the
                     shipped config's `allow_not_applicable` -- the engine's
                     own notion of a parameter that may be answered "not
                     applicable".
  DEFINITION         The export repeats the parameter's NAME in its Definition
                     field on 49 of 50 qualitative parameters. The authored
                     definitions in the shipped config replace them; they are
                     what the model would actually reason from here.
  APPLICABILITY      One condition is spelled two ways ("review case only" and
                     "review cases only"). Two spellings of one condition in
                     one export is a defect whichever is preferred.
  SCORED_BY          Added, not corrected. Says who scores each parameter in
                     the shipped model. The export renders an LLM prompt for
                     all 84, and that is now right for all 84: the
                     methodology owner's decision is that everything is
                     AI-scored and a human only overrides, so the divergence
                     this column was added to flag is closed.
  HIDDEN             Added. Fifteen parameters sit in silos the config marks
                     hidden -- the project branch -- and are not scored at
                     all while that stands. A prompt run against one of them
                     would produce an answer nothing reads.

DIVERGENCES are reported and NOT applied. Five parameters are marked optional in
the export with no applicability condition anywhere: BR_TECHNOLOGY,
AC_CHURN_UTIL, AC_CMR, PIR_COST_OVERRUN and PIR_TIME_OVERRUN. Nothing in the REM
as supplied says why, and inventing a condition would be inventing methodology,
so the flag is corrected from the config and the disagreement is printed for the
methodology owner to settle.

Usage:
    python3 scripts/fix_rem_prompt_table.py [--out PATH] [--report PATH]
"""
import ast
import csv
import json
import os
import sys
from dataclasses import dataclass
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TABLE = os.path.join(ROOT, "config", "models",
                     "sme_manufacturing_v1.rem_prompts.tsv")
CONFIG = os.path.join(ROOT, "config", "models", "sme_manufacturing_v1.json")

COLUMNS = ("silo_code", "parameter_code", "parameter_name", "parameter_type",
           "weight", "rem_weight", "optional", "applicability",
           "answer_options_json", "objective_sub_parameters_json",
           "prompt_text", "output_schema", "source")

# Added by this script, after `optional`.
EXTRA_COLUMNS = ("formula", "required_accounts", "basis", "scored_by",
                 "hidden")

BASIS_PLACEHOLDER = "REM-defined basis"
FORMULA_PLACEHOLDER = "direct input per REM"

# The two spellings of one condition, and the one kept.
APPLICABILITY_ALIASES = {"review case only": "review cases only"}


@dataclass
class Correction:
    parameter_code: str
    defect: str
    field: str
    before: str
    after: str

    def __str__(self) -> str:
        return "%-22s %-18s %-18s %r -> %r" % (
            self.parameter_code, self.defect, self.field, self.before,
            self.after)


@dataclass
class Divergence:
    parameter_code: str
    detail: str


# ── parse / render ───────────────────────────────────────────────────────────
# A prompt is a sequence of headed blocks, and the block order must be one of
# the two shapes the generator emits. Anything else raises rather than being
# patched on a guess.
#
# A line that is not a known heading is kept verbatim inside the block it falls
# in, which is why the round-trip assertion is the property worth having: text
# this parser does not understand is preserved rather than corrupted.
HEADINGS = ("SYSTEM ROLE", "GROUNDING", "TASK", "OPTIONS", "BANDS",
            "CONTROLS", "OUTPUT SCHEMA")

SHAPES = (
    ("SYSTEM ROLE", "GROUNDING", "TASK", "OPTIONS", "CONTROLS",
     "OUTPUT SCHEMA"),
    ("SYSTEM ROLE", "GROUNDING", "TASK", "BANDS", "CONTROLS",
     "OUTPUT SCHEMA"),
)


def parse(text: str) -> Dict[str, Any]:
    """Split a rendered prompt into its fields.

    Returns the blocks verbatim plus the TASK and CONTROLS fields broken out.
    Everything needed to rebuild the text byte for byte is in the result.
    """
    blocks: List[Tuple[str, List[str]]] = []
    current: Optional[str] = None
    body: List[str] = []
    for line in text.split("\n"):
        if line in HEADINGS:
            if current is not None:
                blocks.append((current, body))
            current, body = line, []
        else:
            if current is None:
                raise ValueError("text before the first heading: %r" % line)
            body.append(line)
    if current is None:
        raise ValueError("no headings found")
    blocks.append((current, body))

    order = tuple(name for name, _ in blocks)
    if order not in SHAPES:
        raise ValueError("unexpected block order: %r" % (order,))
    out: Dict[str, Any] = {"order": list(order),
                           "blocks": {name: body for name, body in blocks}}

    task = out["blocks"]["TASK"]
    fields: Dict[str, str] = {}
    tail: List[str] = []
    for line in task:
        key, sep, value = line.partition(": ")
        if sep and key in ("Parameter", "Definition", "Formula",
                           "Required accounts", "Basis"):
            fields[key] = value
        elif line.startswith("Use these exact objective sub-parameters"):
            fields["Subs"] = line
        else:
            tail.append(line)
    out["task_fields"] = fields
    out["task_tail"] = tail

    controls = out["blocks"]["CONTROLS"]
    if len(controls) != 1:
        raise ValueError("CONTROLS is %d lines, expected 1" % len(controls))
    out["controls"] = _parse_controls(controls[0])
    return out


def _parse_controls(line: str) -> Dict[str, str]:
    prefix = "Applicability: "
    if not line.startswith(prefix):
        raise ValueError("CONTROLS does not start with %r" % prefix)
    rest = line[len(prefix):]
    applicability, sep, rest = rest.partition(". Optional=")
    if not sep:
        raise ValueError("CONTROLS has no Optional= field")
    optional, sep, tail = rest.partition(". ")
    if not sep:
        raise ValueError("CONTROLS has nothing after Optional=")
    return {"applicability": applicability, "optional": optional, "tail": tail}


def render(parsed: Mapping[str, Any]) -> str:
    """Rebuild the prompt text. Inverse of parse."""
    task_lines: List[str] = []
    fields = parsed["task_fields"]
    for key in ("Parameter", "Definition", "Formula", "Required accounts",
                "Basis"):
        if key in fields:
            task_lines.append("%s: %s" % (key, fields[key]))
    if "Subs" in fields:
        task_lines.append(fields["Subs"])
    task_lines.extend(parsed["task_tail"])

    controls = parsed["controls"]
    control_line = "Applicability: %s. Optional=%s. %s" % (
        controls["applicability"], controls["optional"], controls["tail"])

    out: List[str] = []
    for name in parsed["order"]:
        out.append(name)
        if name == "TASK":
            out.extend(task_lines)
        elif name == "CONTROLS":
            out.append(control_line)
        else:
            out.extend(parsed["blocks"][name])
    return "\n".join(out)


# ── the config, as the authority on definitions and optionality ─────────────
def config_index(config: Mapping[str, Any]) -> Dict[str, Mapping[str, Any]]:
    index: Dict[str, Mapping[str, Any]] = {}
    for silo in config.get("silos", ()):
        for param in silo.get("parameters", ()):
            index[param["parameter_code"]] = param
    return index


def hidden_codes(config: Mapping[str, Any]) -> set:
    """Parameters in a silo the config marks hidden."""
    return {param["parameter_code"]
            for silo in config.get("silos", ())
            if silo.get("hidden")
            for param in silo.get("parameters", ())}


SCORED_BY = {"ai_qualitative": "llm", "ai_measurement": "llm",
             "analyst": "analyst", "numeric_derived": "derived"}


# ── the corrections ─────────────────────────────────────────────────────────
def fix(rows: Sequence[Mapping[str, str]], config: Mapping[str, Any]) -> Tuple[
        List[Dict[str, str]], List[Correction], List[Divergence]]:
    index = config_index(config)
    hidden = hidden_codes(config)
    corrections: List[Correction] = []
    divergences: List[Divergence] = []
    fixed: List[Dict[str, str]] = []

    for row in rows:
        code = row["parameter_code"]
        if code not in index:
            raise ValueError("%s is not in %s" % (code, CONFIG))
        param = index[code]
        parsed = parse(row["prompt_text"])

        # The safety property, asserted per row before it is touched.
        if render(parsed) != row["prompt_text"]:
            raise AssertionError("%s does not round-trip; refusing to patch it"
                                 % code)

        out = dict(row)
        fields = parsed["task_fields"]
        controls = parsed["controls"]
        formula = row["optional"].strip()
        shifted = formula not in ("TRUE", "FALSE", "")

        # -- the formula columns -----------------------------------------
        if shifted and fields.get("Basis") == BASIS_PLACEHOLDER:
            defect = "TRANSPOSED_TRIPLE"
            accounts = fields.get("Formula", "")
            basis = fields.get("Required accounts", "")
            for field, before, after in (
                    ("Formula", accounts, formula),
                    ("Required accounts", basis, accounts),
                    ("Basis", BASIS_PLACEHOLDER, basis)):
                corrections.append(
                    Correction(code, defect, field, before, after))
            fields["Formula"] = formula
            fields["Required accounts"] = accounts
            fields["Basis"] = basis
            out["formula"] = formula
            out["required_accounts"] = accounts
            out["basis"] = basis
        elif shifted:
            defect = "MISPLACED_FORMULA"
            before = fields.get("Formula", "")
            if before != FORMULA_PLACEHOLDER:
                raise AssertionError(
                    "%s has a formula in `optional` but its Formula line is "
                    "%r, not the placeholder -- two formulas, and no way to "
                    "tell which the REM meant" % (code, before))
            corrections.append(
                Correction(code, defect, "Formula", before, formula))
            fields["Formula"] = formula
            out["formula"] = formula
            out["required_accounts"] = fields.get("Required accounts", "")
            out["basis"] = fields.get("Basis", "")
        else:
            out["formula"] = ""
            out["required_accounts"] = fields.get("Required accounts", "")
            out["basis"] = fields.get("Basis", "")

        # -- the optionality flag ----------------------------------------
        # `allow_not_applicable` is the engine's own notion: a parameter that
        # may be answered "not applicable" without blocking the rating.
        optional = "True" if param.get("allow_not_applicable") else "False"
        if controls["optional"] != optional:
            corrections.append(Correction(code, "OPTIONAL_FLAG", "Optional",
                                          controls["optional"], optional))
            controls["optional"] = optional
        if row["optional"].strip() == "TRUE" and not param.get(
                "allow_not_applicable"):
            divergences.append(Divergence(
                code, "the export marks it optional, the config makes it "
                      "mandatory, and no applicability condition is stated "
                      "anywhere. Nothing in the REM as supplied settles it."))
        out["optional"] = "TRUE" if optional == "True" else "FALSE"

        # -- the definition ----------------------------------------------
        if "Definition" in fields:
            authored = str(param.get("parameter_definition", "")).strip()
            if fields["Definition"].strip() == row["parameter_name"].strip():
                if not authored:
                    raise AssertionError(
                        "%s has no definition in either place" % code)
                corrections.append(Correction(
                    code, "DEFINITION", "Definition", fields["Definition"],
                    authored))
                fields["Definition"] = authored

        # -- the applicability spelling ----------------------------------
        canonical = APPLICABILITY_ALIASES.get(controls["applicability"])
        if canonical:
            corrections.append(Correction(
                code, "APPLICABILITY", "Applicability",
                controls["applicability"], canonical))
            controls["applicability"] = canonical
        if APPLICABILITY_ALIASES.get(row["applicability"]):
            out["applicability"] = APPLICABILITY_ALIASES[row["applicability"]]

        # -- who actually scores it, and whether it is scored at all -----
        out["scored_by"] = SCORED_BY[param["parameter_type"]]
        out["hidden"] = "TRUE" if code in hidden else "FALSE"

        out["prompt_text"] = render(parsed)
        fixed.append(out)

    return fixed, corrections, divergences


# ── io ──────────────────────────────────────────────────────────────────────
def read_table(path: str = TABLE) -> List[Dict[str, str]]:
    with open(path, encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle, delimiter="\t")
        if tuple(reader.fieldnames or ()) != COLUMNS:
            raise ValueError("unexpected columns: %r" % (reader.fieldnames,))
        return [dict(row) for row in reader]


def read_config(path: str = CONFIG) -> Mapping[str, Any]:
    with open(path, encoding="utf-8") as handle:
        return json.load(handle)


def write_table(rows: Sequence[Mapping[str, str]], path: str) -> None:
    columns = list(COLUMNS)
    at = columns.index("optional") + 1
    for offset, name in enumerate(EXTRA_COLUMNS):
        columns.insert(at + offset, name)
    with open(path, "w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, columns, delimiter="\t",
                                lineterminator="\n")
        writer.writeheader()
        for row in rows:
            writer.writerow({k: row.get(k, "") for k in columns})


def report(corrections: Sequence[Correction],
           divergences: Sequence[Divergence]) -> str:
    lines = ["# Corrections to the exported prompt table", ""]
    by_defect: Dict[str, List[Correction]] = {}
    for c in corrections:
        by_defect.setdefault(c.defect, []).append(c)
    for defect in sorted(by_defect):
        group = by_defect[defect]
        codes = sorted({c.parameter_code for c in group})
        lines.append("## %s -- %d field(s) across %d parameter(s)"
                     % (defect, len(group), len(codes)))
        lines.append("")
        for c in group:
            lines.append("    " + str(c))
        lines.append("")
    lines.append("## Divergences -- reported, not applied")
    lines.append("")
    if not divergences:
        lines.append("    none")
    for d in divergences:
        lines.append("    %-22s %s" % (d.parameter_code, d.detail))
    lines.append("")
    return "\n".join(lines)


def main(argv: Sequence[str]) -> int:
    out_path = os.path.join(ROOT, "config", "models",
                            "sme_manufacturing_v1.rem_prompts.corrected.tsv")
    report_path = None
    args = list(argv)
    while args:
        flag = args.pop(0)
        if flag == "--out":
            out_path = args.pop(0)
        elif flag == "--report":
            report_path = args.pop(0)
        else:
            sys.stderr.write("unknown argument %r\n" % flag)
            return 2

    rows = read_table()
    fixed, corrections, divergences = fix(rows, read_config())
    write_table(fixed, out_path)
    text = report(corrections, divergences)
    if report_path:
        with open(report_path, "w", encoding="utf-8") as handle:
            handle.write(text)
    sys.stdout.write(text)
    sys.stdout.write("\n%d row(s) written to %s\n" % (len(fixed), out_path))
    changed = len({c.parameter_code for c in corrections})
    sys.stdout.write("%d correction(s) across %d of %d parameter(s)\n"
                     % (len(corrections), changed, len(fixed)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
