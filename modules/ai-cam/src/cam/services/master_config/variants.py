"""Industry / product dimensioning of section prompts.

A section no longer has to be served by one prompt. Alongside the BASE prompt —
the one the template references and the one that must exist — a bank may publish
VARIANTS that serve a single industry, a single product, or one pairing of the
two. Generation picks the most specific published variant the transaction
matches, and falls back to the base.

Why the dimensions live in the item KEY rather than in a column:

  * a prompt's whole governance story (maker-checker, version numbers, publish /
    retire, the Opik commit, the export bundle) hangs off ``MasterItem``. Giving
    the steel prompt its own item gives it its own version history and its own
    approver, which is what a credit-policy team actually wants — the steel
    wording is not a field of the generic wording, it is a separate document
    that happens to serve the same section;
  * every masters endpoint, the export/import round-trip and the SPA already
    address a master by ``(mtype, key)``. A new dimension column would have to
    be threaded through all of them to arrive at the same place.

The key is composed, never hand-typed: ``payload.industry_code`` and
``payload.product_code`` are the source of truth and :func:`compose_key` derives
the key from them, so a key can never disagree with the payload it holds.

    p2_financial_analysis                       base — serves everything
    p2_financial_analysis__steel__any           steel, any product
    p2_financial_analysis__any__term_loan       any industry, term loans
    p2_financial_analysis__steel__term_loan     steel term loans

``__`` is the separator because keys must satisfy the platform's slug rule
(lowercase, ``a-z0-9_-``) and no code in any master list contains a double
underscore, so parsing stays unambiguous even though the codes themselves
contain single underscores (``oilfield_services``, ``loan_syndication``).
"""
from __future__ import annotations

SEP = "__"

# Stands in for "not dimensioned on this axis". Reserved: a real industry or
# product code of "any" is rejected at save time, because it would make
# `p2_x__any__term_loan` mean two different things.
ANY = "any"

# MasterItem.key is VARCHAR(80); a composed key has to fit it on PostgreSQL as
# well as SQLite, so the limit is enforced here rather than discovered on insert.
MAX_KEY_LENGTH = 80


def compose_key(section_code: str, industry_code: str = "", product_code: str = "") -> str:
    """The item key for a section prompt on the given axes.

    With neither axis set this is the section code itself — the base prompt keeps
    the key it has always had, so dimensioning costs nothing to a bank that never
    uses it.
    """
    industry = (industry_code or "").strip()
    product = (product_code or "").strip()
    if not industry and not product:
        return section_code
    return f"{section_code}{SEP}{industry or ANY}{SEP}{product or ANY}"


def parse_key(key: str) -> tuple[str, str, str]:
    """``(section_code, industry_code, product_code)`` — "" for an unset axis.

    A key that is not a composed variant parses as a base prompt, which is what
    every existing key does.
    """
    parts = key.split(SEP)
    if len(parts) != 3:
        return key, "", ""
    section_code, industry, product = parts
    return (section_code,
            "" if industry == ANY else industry,
            "" if product == ANY else product)


def is_variant(key: str) -> bool:
    """True for a dimensioned prompt — i.e. not the section's base prompt.

    Used to keep variants out of places that mean "one entry per section": the
    template's section references, the prompt rail's chapter counts, the
    completeness check that every configured section has a prompt.
    """
    return len(key.split(SEP)) == 3


def base_key(key: str) -> str:
    """The section code a key serves, variant or not."""
    return parse_key(key)[0]


def candidate_keys(section_code: str, industry_code: str = "",
                   products: list[str] | None = None, parent_code: str = "") -> list[str]:
    """The lookup ladder for a transaction, most specific first.

    Specificity order, and the reasoning for it:

      1. industry + product — the narrowest thing a bank can author, so it wins;
      2. industry          — sector wording that holds across products;
      3. product           — product wording that holds across sectors;
      4. base.

    The taxonomy has two levels (D-24): Industry, and an optional Sub-industry
    under it (stored as the sector and the industry). ``industry_code`` is the
    transaction's most specific code, a sub-industry or, when none was chosen, an
    industry; ``parent_code`` is the industry above a sub-industry. The industry
    axis then has two rungs, the sub-industry's above its industry's:
    sub-industry + product, sub-industry, industry + product, industry, product,
    base. The codes of the two levels never collide, so one axis holds either.

    Industry outranks product because the bank's own format organises its
    analytical sections by sector ("Sector Specific Metrics"), while product
    shapes the structure sections. A bank that disagrees changes the order here
    and nowhere else.

    Products are tried in the order the transaction lists them, so a multi-product
    facility resolves deterministically rather than by whichever variant happens
    to exist.
    """
    industry = (industry_code or "").strip()
    parent = (parent_code or "").strip()
    codes = [p for p in (products or []) if p]
    ladder: list[str] = []
    for level in [c for c in (industry, parent) if c]:
        ladder += [compose_key(section_code, level, p) for p in codes]
        ladder.append(compose_key(section_code, level, ""))
    ladder += [compose_key(section_code, "", p) for p in codes]
    ladder.append(section_code)
    # a duplicate would only arise from a repeated product code, but the ladder is
    # walked against the database, so de-duplicate rather than query twice
    seen: set[str] = set()
    return [k for k in ladder if not (k in seen or seen.add(k))]
