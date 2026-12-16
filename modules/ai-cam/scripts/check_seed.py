"""Validate the seed data the way the API will, without a running stack.

    python scripts/check_seed.py          # or: make seed-check

The master-config service installs these at startup and skips — with a warning —
any payload that fails validation, so a malformed default costs one missing
master on a running platform. This runs the SAME validator
(cam.services.master_config.schemas.validate_payload) over every payload
offline, from the same `baseline_masters()` list the service installs from, and
reports all the failures at once.

Run this after editing anything under seed/. It is the check the service cannot
give you before it starts.
"""
from __future__ import annotations

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "src"))

import cam.baseline.content as fm  # noqa: E402
from cam.baseline.install import baseline_masters  # noqa: E402
from cam.services.master_config.models import DEFAULT_SETTINGS  # noqa: E402
from cam.services.master_config.schemas import validate_payload  # noqa: E402

DOCTYPE_CODES = set(fm.DOCTYPES)
# a prompt variant or KPI set may name an industry (a sector) or a sub-industry (D-24)
INDUSTRY_CODES = ({code for _s, _sn, code, _n in fm.INDUSTRIES}
                  | {sector for sector, _sn, _c, _n in fm.INDUSTRIES})
CODELIST_CODES = {c["name"]: {e[0] for e in c["entries"]} for c in fm.CODELISTS}
# policy keys are country codes plus the reserved bank-wide entry
CODELIST_CODES.setdefault("exposure_country", set()).add("generic")


def main() -> int:
    # The SAME list the service installs from and the seeder publishes, so this
    # check cannot pass over a payload either of them would actually send. It used
    # to re-derive the payloads here, which meant a shape could be wrong in the
    # install path and right in the checker.
    payloads = baseline_masters()
    # a section prompt's variant is only valid where its base exists, which the
    # validator checks against the keys already known
    prompt_keys = {key for mtype, key, _p in payloads if mtype == "prompt"}

    failures: list[tuple[str, list[str]]] = []
    for mtype, key, payload in payloads:
        label = f"{mtype} {key}"
        _normalised, errors = validate_payload(
            mtype, key, payload, doctype_codes=DOCTYPE_CODES, prompt_keys=prompt_keys,
            industry_codes=INDUSTRY_CODES, segment_codes=CODELIST_CODES.get("segment", set()),
            relationship_codes=CODELIST_CODES.get("relationship", set()),
            codelist_codes=CODELIST_CODES)
        if errors:
            failures.append((label, errors))

    kinds: dict[str, int] = {}
    for mtype, _k, _p in payloads:
        kinds[mtype] = kinds.get(mtype, 0) + 1
    print(f"the product ships {len(payloads)} master payloads:")
    for kind, count in sorted(kinds.items()):
        print(f"  {kind:10} {count}")
    print(f"\ncritical documents (from the bank's list): "
          f"{', '.join(fm.CRITICAL_DOCTYPES)}")
    print(f"the bank's document list: {len(fm.BANK_DOCUMENT_LIST)} types"
          f" (+{len(fm.DOCTYPES) - len(fm.BANK_DOCUMENT_LIST)} platform-required)")
    print(f"document validity: {len(fm.VALIDITY_RULES)} rules; "
          f"{len(fm.NO_VALIDITY_RULE)} types deliberately never expire")
    # Not a failure (Decided D8): an unclassified type simply never expires. It
    # is printed because "never expires" by omission looks exactly like "never
    # expires" by policy, and only the second is a decision.
    unclassified = sorted(set(fm.DOCTYPES) - {r["doctype_code"] for r in fm.VALIDITY_RULES}
                          - set(fm.NO_VALIDITY_RULE))
    if unclassified:
        print(f"  not yet classified in validities.json (they never expire): {unclassified}")

    # The master switch for documents from the internet ships off (ADR-0042):
    # a new install, and an upgrade with no row for it, fetches nothing until a
    # business admin switches it on. Shipped on, it would fetch on first start.
    switch = DEFAULT_SETTINGS.get("internet_documents_enabled")
    print(f"settings: internet_documents_enabled ships "
          f"{'off' if switch is False else repr(switch)}")
    if switch is not False:
        failures.append(("setting internet_documents_enabled",
                         ["must ship False: nothing is fetched from the internet until a "
                          "business admin switches it on"]))

    if failures:
        print(f"\n{len(failures)} payload(s) the API would reject:")
        for label, errors in failures:
            print(f"  {label}")
            for e in errors:
                print(f"      {e}")
        return 1
    print("\nevery payload validates exactly as the API would accept it.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
