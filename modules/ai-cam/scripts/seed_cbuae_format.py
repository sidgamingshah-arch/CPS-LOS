"""Publish the product's shipped configuration through the public APIs.

**The product installs this itself.** ``cam.baseline.install`` runs at
master-config startup and installs every master that has never existed
(ADR-0023), so a fresh platform is already usable and this script is not part of
getting started. It remains for two jobs:

- **Filling gaps.** A platform started with ``CAM_INSTALL_BASELINE_MASTERS=false``,
  or one where a master failed validation at install time, has holes. This
  publishes what is missing and reports what it skipped.
- **Re-applying a default the bank has since changed** (``--force``). That is a
  real operation — an administrator who wants the shipped wording back — and it
  goes through maker-checker like any other change: admin1 drafts and submits,
  admin2 approves, and the result is a new version with a maker, a checker and a
  diff. It never rewrites history.

Without ``--force`` a key that already has a published version is left alone.
That is the whole difference between this and the startup install: the install
skips a key that EXISTS at all, because a bank that retired a list meant it;
this skips a key that is PUBLISHED, because an operator running a seeder is
asking for the gaps to be filled.

The content comes from ``cam.baseline.install.baseline_masters()`` — the same
function the service installs from. It used to be re-derived here, and the
duplication cost real bugs twice: ``uses_rac_parameters`` and then ``checks``
were each absent from this body while present in the loader, and because both
default to a benign value the sections published silently without them.

    python scripts/run_stack.py --dev                # in one shell
    python scripts/seed_cbuae_format.py              # in another

Run ``make seed-check`` first: it runs the same validator these endpoints use
over every payload, offline, so a malformed default is reported all at once
instead of as a 422 half-way through.
"""
from __future__ import annotations

import argparse
import sys

import httpx

sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parent))

from cam.baseline.install import baseline_masters  # noqa: E402
from cam.services.master_config.models import MTYPES  # noqa: E402
from seed_demo import GATEWAY, login, publish, retire  # noqa: E402

#: internal master type -> the URL segment the API uses for it
SEGMENT_OF = {mtype: segment for segment, mtype in MTYPES.items()}

# Code lists this format REPLACES, and why. Retired here rather than at install
# time: the startup install only ever CREATES, and withdrawing a master the bank
# is using is a governed decision that needs a maker and a checker.
SUPERSEDED_CODELISTS = {
    "booking_country": "renamed to 'exposure_country': the transaction states the "
                       "countries it is exposed to, and the bank's vocabulary no "
                       "longer uses 'booking' for a country",
}


def _published_keys(client: httpx.Client, headers: dict, segment: str) -> set[str]:
    """Keys of that master type that currently have a published version.

    One request per TYPE, not per key: the listing endpoint already reports each
    item's published version, and a per-key probe over 167 masters spends the
    rate limit on questions the listing has answered.
    """
    r = client.get(f"{GATEWAY}/api/masters/{segment}", headers=headers)
    r.raise_for_status()
    return {item["key"] for item in r.json() if item.get("published_version")}


def seed(client: httpx.Client, force: bool = False) -> dict:
    a1, a2 = login(client, "admin1"), login(client, "admin2")
    v: dict[str, int] = {}

    # 0. WITHDRAW what this format supersedes. Renaming a master means publishing
    #    a NEW key, so the old item stays published unless it is retired: it keeps
    #    appearing in the masters workbench and keeps travelling in the export
    #    bundle, which the import path accepts — so the old word would come back
    #    in any environment built from a bundle.
    #
    #    A fresh database has nothing to retire, and `retire` says so rather than
    #    failing.
    for key, reason in SUPERSEDED_CODELISTS.items():
        if retire(client, a1, a2, "codelists", key, reason):
            v[f"retired:codelist:{key}"] = 1

    masters = baseline_masters()
    already: dict[str, set[str]] = {}
    if not force:
        for segment in {SEGMENT_OF[m] for m, _k, _p in masters}:
            already[segment] = _published_keys(client, a1, segment)

    skipped = 0
    for mtype, key, payload in masters:
        segment = SEGMENT_OF[mtype]
        if not force and key in already.get(segment, set()):
            skipped += 1
            continue
        v[f"{mtype}:{key}"] = publish(client, a1, a2, segment, key, payload,
                                      note="re-applied the shipped default" if force
                                      else "shipped default, published to fill a gap")
    v["_skipped"] = skipped
    return v


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--force", action="store_true",
        help="publish every shipped default as a NEW version even where the bank "
             "already has one — i.e. reset the configuration to what the product "
             "ships. Goes through maker-checker; nothing is rewritten.")
    args = parser.parse_args()

    with httpx.Client(timeout=60.0) as client:
        versions = seed(client, force=args.force)
    skipped = versions.pop("_skipped", 0)
    kinds: dict[str, int] = {}
    for key in versions:
        kinds[key.split(":", 1)[0]] = kinds.get(key.split(":", 1)[0], 0) + 1
    if versions:
        print(f"published {len(versions)} master version(s) under maker-checker:")
        for kind, count in sorted(kinds.items()):
            print(f"  {kind:10} {count}")
    if skipped:
        print(f"left alone: {skipped} master(s) the platform already has published "
              f"(the product installs its own defaults — pass --force to re-apply "
              f"them anyway)")
    if not versions and not skipped:
        print("nothing to do")


if __name__ == "__main__":
    main()
