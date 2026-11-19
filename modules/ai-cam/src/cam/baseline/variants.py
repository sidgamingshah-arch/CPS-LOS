"""Industry- and product-specific section prompts for the bank's format.

A section's BASE prompt serves every transaction. A VARIANT serves one industry,
one product, or one pairing, and generation picks the most specific published
variant a transaction matches (see master_config/variants.py). This module builds
the variants the bank starts with.

Two kinds are built here, and they arrive from opposite directions.

INDUSTRY variants are a MIGRATION. The bank already curated a sector metric
framework per industry, and it used to be injected into a generic prompt at
runtime as ``{{industry_kpis}}``. That indirection is gone: the metrics a section
computes now sit in that section's own industry prompt, where a credit-policy
team reads them next to the wording that uses them and versions the two together
under one maker-checker cycle. So each variant is the base prompt with the
injection token replaced by the sector's own metrics, rendered by the SAME code
that used to render the injected block — the wording a bank can now read is
exactly the wording the model used to receive.

PRODUCT variants are AUTHORED, in seed/prompt-variants.json. There is no
framework to migrate, so the one the bank starts with is written from its own
un-funded trade RAC: the contingent gearing cap, the crystallisation look-back,
and the instrument mechanics a funded-facility prompt has no reason to ask for.
It also widens its own grounding, which is the point worth seeing — a variant is
a different prompt, not a different paragraph, so it can source different
documents from its base.
"""
from __future__ import annotations

from cam.common.kpis import kpi_line, kpis_for_section
from cam.services.master_config.variants import compose_key

from . import content as fm
from . import prompts as fp

TOKEN = "{{industry_kpis}}"


def _base(section_code: str) -> dict:
    return next(s for s in fp.SECTIONS if s["section_code"] == section_code)


def _inline_framework(text: str, block: str) -> str:
    """Put the metric list where the injection token was.

    The token appears both as its own paragraph and mid-sentence ("selecting only
    from this framework: {{industry_kpis}}. Do not add a metric..."). A bullet
    list cannot sit inside a sentence, so where the token is followed by a full
    stop the list takes the sentence's place and the next sentence starts a new
    paragraph — otherwise the prompt would carry a stray '. ' on its own line.
    """
    if f"{TOKEN}. " in text:
        text = text.replace(f"{TOKEN}. ", f"\n\n{block}\n\n")
    else:
        text = text.replace(TOKEN, block)
    # the token's introducing clause ends in a space ("...from this framework: "),
    # which becomes a trailing space on that line once the list moves to its own
    # paragraph — invisible, but it travels into Opik and every diff
    return "\n".join(line.rstrip() for line in text.split("\n"))


def industry_variants() -> list[dict]:
    """One variant per (section, industry) where the section asked for the
    framework AND the industry defines metrics for that section.

    A section that asked for the framework but has no metrics for this industry
    gets NO variant: an empty list would be a prompt that says "select only from
    this framework" and then shows nothing, which is worse than falling back to
    the base.
    """
    out: list[dict] = []
    for section in fp.SECTIONS:
        if TOKEN not in section["prompt_text"]:
            continue
        code = section["section_code"]
        for _sector, _sname, industry_code, industry_name in fm.INDUSTRIES:
            metrics = kpis_for_section(fm.SECTOR_KPIS.get(industry_code, []), code)
            if not metrics:
                continue
            block = "\n".join(kpi_line(k) for k in metrics)
            payload = {
                **{k: v for k, v in section.items() if k != "prompt_text"},
                "scope": "section",
                "industry_code": industry_code,
                "product_code": "",
                "prompt_text": _inline_framework(section["prompt_text"], block),
                # the framework is IN the text now, so nothing is injected
                "uses_industry_kpis": False,
            }
            out.append({"key": compose_key(code, industry_code, ""),
                        "payload": payload,
                        "note": f"{industry_name}: {len(metrics)} sector metric(s) "
                                "migrated from the KPI master into the prompt"})
    return out


def product_variants() -> list[dict]:
    """The variants a bank AUTHORS for one product, from seed/prompt-variants.json.

    There is no framework to migrate here, so each entry names the section it
    varies, the block to add, and where the block goes: ahead of the base
    prompt's DISCIPLINE paragraph, so the product's own requirements sit with the
    other analytical sub-sections rather than after the output contract that
    closes every prompt.
    """
    out: list[dict] = []
    for spec in fm._json("prompt-variants.json").get("product_variants", []):
        base = _base(spec["section_code"])
        anchor = spec["insert_before"]
        if anchor not in base["prompt_text"]:
            raise fm.SeedError(
                f"{spec['section_code']} no longer carries the insertion point "
                f"{anchor!r} that the {spec['product_code']} variant needs; "
                f"update `insert_before` in seed/prompt-variants.json")
        payload = {
            **{k: v for k, v in base.items() if k != "prompt_text"},
            "scope": "section",
            "industry_code": "",
            "product_code": spec["product_code"],
            "prompt_text": base["prompt_text"].replace(
                anchor, f"\n{spec['block']}{anchor}", 1),
            # a variant can ground differently from its base: the crystallisation
            # look-back needs the credit-administration record of instruments
            # issued and called, which a funded-facility structure section has no
            # reason to read
            "source_doc_types": sorted(set(base.get("source_doc_types", [])
                                           + list(spec.get("extra_source_doc_types") or []))),
        }
        out.append({"key": compose_key(spec["section_code"], "", spec["product_code"]),
                    "payload": payload, "note": spec["note"]})
    return out


def all_variants() -> list[dict]:
    return industry_variants() + product_variants()


if __name__ == "__main__":
    for variant in all_variants():
        print(f"{variant['key']:56} {variant['note']}")
