"""Render every parameter prompt of a model, exactly as the app sends it.

    python3 scripts/export_prompts.py SME_MANUFACTURING_V1 [out.txt] [--json out.json]

WHY A SCRIPT AND NOT A DOCUMENT. "Give me the prompts" is a recurring
methodology-review request, and a pasted answer is stale the moment somebody
publishes a config revision. This calls `assessment.prompts.compose_system_prompt`
and `render_parameter_prompt` on the model file itself, so what it prints is
what Call B carries -- a transcription cannot make that promise.

THE ONE PART IT CANNOT RENDER is the evidence block, which is assembled per
parameter from a particular case's ledger, filtered by `allowed_sources`,
`min_source_tier` and the lookback window. It is printed as a marked
placeholder; everything around it is fixed by the config.

A `numeric_derived` parameter has no prompt and makes no model call. Those are
printed with their formula, required accounts, bands and recorded guidance
instead of an empty section, because "there is no prompt" is the answer a
reviewer needs for those six and a blank would read as an omission.
"""
import argparse
import json
import os
import sys
import textwrap

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from assessment.prompts import (                                  # noqa: E402
    RESPONSE_SCHEMA, compose_system_prompt, render_parameter_prompt,
)
from config.loader import load_and_freeze                         # noqa: E402

#: Marked, so nobody mistakes it for a real citation. The guillemets are
#: deliberate: they cannot occur in a real evidence id or quote.
PLACEHOLDER = [{
    "id": "EV-«id»",
    "kind": "«fact | representation | opinion»",
    "source_tier": "«1-5»",
    "doc_type": "«annual_report | appraisal_memo | …»",
    "observed_date": "«YYYY-MM-DD»",
    "verbatim_quote": "«the exact words of the document, which the "
                      "validation chain re-finds in the cited page or refuses "
                      "the answer»",
}]
BORROWER = "«borrower legal name»"
AS_AT = "«assessment date, YYYY-MM-DD»"


def _wrap(text, width=72, indent="    "):
    return [indent + line for line in
            textwrap.wrap(" ".join(str(text).split()), width=width) or [""]]


def model_path(code: str) -> str:
    path = os.path.join(ROOT, "config", "models", code.lower() + ".json")
    if not os.path.exists(path):
        available = sorted(
            n[:-5].upper() for n in
            os.listdir(os.path.join(ROOT, "config", "models"))
            if n.endswith(".json"))
        raise SystemExit("no config for %s. Available: %s"
                         % (code, ", ".join(available)))
    return path


def render(code: str):
    """(text, records). `records` is the same content, machine-readable, so a
    reviewer can diff two revisions instead of reading both."""
    path = model_path(code)
    with open(path, encoding="utf-8") as handle:
        raw = json.load(handle)

    # Through the loader, so "scored" means reachable in the aggregation the
    # engine actually walks -- not merely present in the file.
    scored = {p.parameter_code for _, p in load_and_freeze(path).all_parameters}
    system = compose_system_prompt(raw.get("prompt_policy"))

    counts = {}
    for silo in raw["silos"]:
        for param in silo["parameters"]:
            counts[param["parameter_type"]] = (
                counts.get(param["parameter_type"], 0) + 1)
    total = sum(counts.values())

    out, records = [], []
    w = out.append

    w("EXACT PROMPTS FOR EVERY PARAMETER OF %s" % raw["model_code"])
    w("=" * 78)
    w("")
    w("Model      %s, version %s" % (raw["model_code"], raw["version"]))
    w("Source     %s" % os.path.relpath(path, ROOT))
    w("Rendered   by scripts/export_prompts.py, which calls "
      "assessment/prompts.py")
    w("           on that config -- so this is what the app sends, not a "
      "transcription.")
    w("")
    w("Parameters %d in %d silos." % (total, len(raw["silos"])))
    for kind, n in sorted(counts.items()):
        w("           %-16s %d" % (kind, n))
    w("")
    w("%d of the %d are reachable in the live aggregation; the rest sit in "
      "hidden" % (len(scored), total))
    w("silos. Nothing is deleted -- clearing the `hidden` flag restores "
      "them -- so")
    w("their prompts are included below and marked.")
    w("")
    w("THE EVIDENCE BLOCK IS CASE-SPECIFIC. It is assembled per parameter "
      "from that")
    w("case's ledger, filtered by allowed_sources, min_source_tier and the")
    w("lookback window. Below it is a «placeholder» so the "
      "structure is visible;")
    w("everything else on the page is fixed by the config.")
    w("")
    w("")
    w("=" * 78)
    w("PART 1 OF 3  --  THE SYSTEM PROMPT")
    w("=" * 78)
    w("")
    policy = raw.get("prompt_policy") or {}
    w("Tier 1 invariants come first and are enforced in code; tier 2 is this")
    w("model's methodology policy (version %s, owner %s)."
      % (policy.get("version", "-"), policy.get("owner", "-")))
    if policy.get("silo_overrides"):
        w("")
        w("This model DOES set silo_overrides, so the system prompt varies by")
        w("silo. Each override is noted on its silo heading in part 3.")
    else:
        w("This model sets no silo_overrides, so the system prompt is "
          "identical for")
        w("all %d parameters." % total)
    w("")
    w("-" * 78)
    w(system)
    w("-" * 78)
    w("")
    w("")
    w("=" * 78)
    w("PART 2 OF 3  --  INDEX")
    w("=" * 78)
    w("")
    w("%-5s %-26s %-16s %-7s %s"
      % ("#", "CODE", "TYPE", "SCORED", "SILO"))
    index = 0
    for silo in raw["silos"]:
        for param in silo["parameters"]:
            index += 1
            w("%-5d %-26s %-16s %-7s %s"
              % (index, param["parameter_code"], param["parameter_type"],
                 "yes" if param["parameter_code"] in scored else "HIDDEN",
                 silo["code"]))
    w("")
    w("")
    w("=" * 78)
    w("PART 3 OF 3  --  ONE USER PROMPT PER PARAMETER")
    w("=" * 78)

    index = 0
    for silo in raw["silos"]:
        if not silo["parameters"]:
            continue
        w("")
        w("#" * 78)
        w("# SILO  %s  --  %s" % (silo["code"], silo["name"]))
        w("# group %s · weight %s · %d parameter(s)"
          % (silo.get("group") or "-", silo.get("weight"),
             len(silo["parameters"])))
        override = (policy.get("silo_overrides") or {}).get(silo["code"])
        if override:
            w("# TIER 2 OVERRIDE for this silo: %s" % json.dumps(override))
        w("#" * 78)

        for param in silo["parameters"]:
            index += 1
            code_ = param["parameter_code"]
            derived = param["parameter_type"] == "numeric_derived"
            evidence = param.get("evidence") or {}

            w("")
            w("=" * 78)
            w("[%d/%d]  %s  --  %s"
              % (index, total, code_, param["parameter_name"]))
            w("        type %s · %s · silo %s"
              % (param["parameter_type"],
                 "scored" if code_ in scored
                 else "IN A HIDDEN SILO, not scored", silo["code"]))
            if not derived:
                w("        evidence filter: sources=%s min_tier=%s "
                  "lookback=%s min_items=%s"
                  % (evidence.get("allowed_sources") or "any",
                     evidence.get("min_source_tier", 5),
                     evidence.get("lookback_period_months") or "none",
                     evidence.get("minimum_evidence_items", 1)))
            w("=" * 78)

            if derived:
                w("")
                w("NO PROMPT, and NO MODEL CALL. The engine computes this one")
                w("from the confirmed financial submission.")
                w("")
                w("  definition  %s" % param.get("parameter_definition", ""))
                for key, label in (("formula", "formula"),
                                   ("basis", "basis")):
                    if param.get(key):
                        w("  %-11s %s" % (label, param[key]))
                if param.get("required_accounts"):
                    w("  accounts    %s" % ", ".join(param["required_accounts"]))
                if param.get("bands"):
                    w("  bands       %s" % json.dumps(param["bands"]))
                w("  options     %s" % ", ".join(
                    "%s [%s]" % (o["code"], o.get("description", ""))
                    for o in param.get("answer_options", [])))
                if param.get("rating_guidance"):
                    w("")
                    w("  Recorded guidance:")
                    out.extend(_wrap(param["rating_guidance"]))
                records.append({
                    "parameter_code": code_, "silo": silo["code"],
                    "parameter_type": param["parameter_type"],
                    "scored": code_ in scored, "user_prompt": None,
                    "formula": param.get("formula"),
                })
                continue

            user = render_parameter_prompt(param, BORROWER, AS_AT, PLACEHOLDER)
            w("")
            w(user)
            records.append({
                "parameter_code": code_, "silo": silo["code"],
                "parameter_type": param["parameter_type"],
                "scored": code_ in scored, "user_prompt": user,
                "formula": None,
            })

    w("")
    w("")
    w("=" * 78)
    w("APPENDIX  --  THE RESPONSE SCHEMA")
    w("=" * 78)
    w("")
    w("Sent as a FORCED tool call, so the reply is structured or it is an")
    w("error. Identical for every parameter above.")
    w("")
    w(json.dumps(RESPONSE_SCHEMA, indent=2))
    w("")

    return "\n".join(out), {
        "model_code": raw["model_code"], "version": raw["version"],
        "system_prompt": system,
        "response_schema": RESPONSE_SCHEMA,
        "parameters": records,
    }


def main():
    ap = argparse.ArgumentParser(
        prog="export_prompts",
        description="Render every parameter prompt of a model")
    ap.add_argument("model_code")
    ap.add_argument("out", nargs="?", default=None,
                    help="text file to write (default: stdout)")
    ap.add_argument("--json", dest="as_json", default=None,
                    help="also write the same content machine-readable, for "
                         "diffing two revisions")
    args = ap.parse_args()

    text, records = render(args.model_code)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as handle:
            handle.write(text)
        print("wrote %s (%d parameters, %d with a prompt)"
              % (args.out, len(records["parameters"]),
                 sum(1 for r in records["parameters"] if r["user_prompt"])))
    else:
        sys.stdout.write(text)
    if args.as_json:
        with open(args.as_json, "w", encoding="utf-8") as handle:
            json.dump(records, handle, indent=2, ensure_ascii=False)
        print("wrote %s" % args.as_json)


if __name__ == "__main__":
    main()
