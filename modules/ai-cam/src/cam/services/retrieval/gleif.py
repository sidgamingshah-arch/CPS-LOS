"""Step 2 of the lookup (spec §3): identify the entity in the global register of
Legal Entity Identifiers, for its exact legal name, its country and its
registration number.

GLEIF's API is JSON:API. Two documented calls:

    /api/v1/lei-records/{lei}              one record by LEI
    /api/v1/lei-records?filter[...]=...    records matching a filter; used with
                                           filter[entity.registeredAs] and
                                           filter[entity.legalName], narrowed by
                                           filter[entity.legalAddress.country]

THREE ANSWERS, kept apart because the engine acts differently on each:

    a LeiRecord    identified
    None           GLEIF has no record that is certainly this entity: no
                   match, or several and nothing to choose between them. Not
                   every entity has an LEI (§3 step 2), so this is ordinary, and
                   the engine carries on with the name and registration number
                   the analyst gave.
    an exception   GLEIF could not be asked. FetchError for a server error,
                   the network or a body that is not the documented one; a
                   Barrier, never caught here, for a refusal or a rate limit.

AMBIGUOUS IS NONE. A name search returns every entity registered under that
name, in every country, and the register holds plenty of "Acme Holdings
Limited". Picking one would decide whose annual report lands in the case, and
the proof test downstream checks the document against the identity chosen
HERE, so it would confirm the wrong company's report as the right one's.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

from .fetcher import FETCH_NOT_FOUND, FETCH_SERVER_ERROR, FetchError, PoliteFetcher
from .feeds.base import name_key
from .proof import normalise_identifier

BASE_URL = "https://api.gleif.org/api/v1"

POLICY = (
    "GLEIF API, operated by the Global Legal Entity Identifier Foundation. LEI "
    "reference data is published free of charge under the CC0 1.0 public-domain "
    "dedication, and the API requires no key. The documented rate limit is 60 "
    "requests per minute per user. Documented at https://www.gleif.org/en/lei-data/gleif-api.")

_ACCEPT = {"Accept": "application/vnd.api+json"}

# A search that matches more records than one page shows cannot prove that the
# one it found is the only one, so the page is sized well past any honest
# exact-name collision and an overflow is read as ambiguous.
PAGE_SIZE = 50


@dataclass
class LeiRecord:
    lei: str
    legal_name: str
    country: str                    # ISO 3166 alpha-2: the jurisdiction's, else the legal address's
    registration_number: str        # entity.registeredAs, as GLEIF holds it
    registration_authority: str     # entity.registeredAt: a GLEIF RA code such as RA000585
    status: str                     # entity.status: ACTIVE | INACTIVE
    registration_status: str = ""   # registration.status: ISSUED, LAPSED, RETIRED, ...
    jurisdiction: str = ""          # as GLEIF writes it, "US-DE" included
    # The entity's other names and transliterations. A Japanese or Korean
    # entity's legal name is in its own script; the proof test matches on the
    # identifier there, but an analyst reading the case needs the name they know.
    other_names: list[str] = field(default_factory=list)


def valid_lei(value: str) -> bool:
    """ISO 17442: 18 alphanumerics and two check digits, ISO 7064 MOD 97-10.

    Checked before anything is sent. A mistyped LEI is otherwise one wasted
    request to a rate-limited public service, and its 404 is indistinguishable
    from "this entity has no LEI"."""
    code = str(value or "").strip().upper()
    if not re.fullmatch(r"[A-Z0-9]{18}[0-9]{2}", code):
        return False
    return int("".join(str(int(ch, 36)) for ch in code)) % 97 == 1


def lookup_lei(fetcher: PoliteFetcher, *, lei: str | None = None, legal_name: str | None = None,
               registration_number: str | None = None, country: str | None = None,
               base_url: str = BASE_URL) -> LeiRecord | None:
    """The entity's LEI record, or None when GLEIF has none that is certainly it.

    An LEI is authoritative: when one is given and GLEIF does not know it,
    the answer is None, not a name search that might find someone else. A
    registration number comes next, because it is unique within a country and a
    name is not; a name search is the last resort."""
    base = base_url.rstrip("/")
    iso2 = (country or "").strip().upper()
    if lei:
        code = lei.strip().upper()
        if not valid_lei(code):
            return None
        url = f"{base}/lei-records/{code}"
        try:
            fetched = fetcher.get(url, headers=_ACCEPT)
        except FetchError as exc:
            if exc.kind == FETCH_NOT_FOUND:
                return None
            raise
        data = _body(fetched, url).get("data")
        record = _record(data) if isinstance(data, dict) else None
        return record if record is not None and record.lei == code else None

    if registration_number and normalise_identifier(registration_number):
        wanted = normalise_identifier(registration_number)
        record = _search(fetcher, base, "filter[entity.registeredAs]", registration_number.strip(),
                         iso2, lambda rec: normalise_identifier(rec.registration_number) == wanted)
        if record is not None:
            return record
    if legal_name and name_key(legal_name):
        wanted_name = name_key(legal_name)
        return _search(fetcher, base, "filter[entity.legalName]", legal_name.strip(), iso2,
                       lambda rec: name_key(rec.legal_name) == wanted_name)
    return None


def _search(fetcher: PoliteFetcher, base: str, field_filter: str, value: str, iso2: str,
            same) -> LeiRecord | None:
    params = {field_filter: value, "page[size]": str(PAGE_SIZE), "page[number]": "1"}
    if re.fullmatch(r"[A-Z]{2}", iso2):
        params["filter[entity.legalAddress.country]"] = iso2
    url = f"{base}/lei-records"
    body = _body(fetcher.get(url, params=params, headers=_ACCEPT), url)
    data = body.get("data")
    if not isinstance(data, list):
        raise FetchError(FETCH_SERVER_ERROR, url, None, "GLEIF search returned no data array")
    total = ((body.get("meta") or {}).get("pagination") or {}).get("total")
    if isinstance(total, int) and total > len(data):
        return None                       # more matches than were shown: ambiguous
    # GLEIF's filter is GLEIF's notion of a match. Ours is the proof test's
    # (same digits, same name read through typography), applied again so that
    # what is chosen here is what the proof test will accept later.
    records = [rec for rec in (_record(item) for item in data if isinstance(item, dict))
               if rec is not None and same(rec)]
    if iso2:
        records = [rec for rec in records if rec.country == iso2] or records
    # A live entity over a dissolved one with the same name, and a maintained
    # registration over a lapsed one, before deciding the answer is ambiguous.
    records = [rec for rec in records if rec.status == "ACTIVE"] or records
    records = [rec for rec in records if rec.registration_status == "ISSUED"] or records
    return records[0] if len({rec.lei for rec in records}) == 1 else None


def _body(fetched, url: str) -> dict:
    try:
        body = json.loads(fetched.content)
    except ValueError:
        body = None
    if not isinstance(body, dict):
        raise FetchError(FETCH_SERVER_ERROR, url, fetched.status, "GLEIF did not return a JSON:API document")
    return body


def _record(item: dict) -> LeiRecord | None:
    attributes = item.get("attributes") if isinstance(item.get("attributes"), dict) else {}
    entity = attributes.get("entity") if isinstance(attributes.get("entity"), dict) else {}
    registration = attributes.get("registration") if isinstance(attributes.get("registration"), dict) else {}
    lei = str(attributes.get("lei") or item.get("id") or "").strip().upper()
    legal_name = str(_get(entity, "legalName", "name") or "").strip()
    if not valid_lei(lei) or not legal_name:
        return None
    jurisdiction = str(entity.get("jurisdiction") or "").strip().upper()
    country = jurisdiction[:2] if re.match(r"[A-Z]{2}(?:-|$)", jurisdiction) else ""
    if not country:
        address = str(_get(entity, "legalAddress", "country") or "").strip().upper()
        country = address if re.fullmatch(r"[A-Z]{2}", address) else ""
    registered_at = entity.get("registeredAt") if isinstance(entity.get("registeredAt"), dict) else {}
    others = []
    for key in ("otherNames", "transliteratedOtherNames"):
        for other in entity.get(key) or []:
            name = str(other.get("name") or "").strip() if isinstance(other, dict) else ""
            if name and name not in others and name != legal_name:
                others.append(name)
    return LeiRecord(
        lei=lei, legal_name=legal_name, country=country,
        registration_number=str(entity.get("registeredAs") or "").strip(),
        registration_authority=_authority(registered_at),
        status=str(entity.get("status") or "").strip().upper(),
        registration_status=str(registration.get("status") or "").strip().upper(),
        jurisdiction=jurisdiction, other_names=others)


def _authority(registered_at: dict) -> str:
    # RA888888 is GLEIF's "other" code: the authority is named in `other`, and
    # the code alone would tell a reviewer nothing about where to check.
    code = str(registered_at.get("id") or "").strip()
    other = str(registered_at.get("other") or "").strip()
    return other if (code == "RA888888" or not code) and other else code


def _get(mapping: dict, *path: str):
    for step in path:
        if not isinstance(mapping, dict):
            return None
        mapping = mapping.get(step)
    return mapping
