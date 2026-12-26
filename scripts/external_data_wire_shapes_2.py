#!/usr/bin/env python3
"""
SYNTHETIC provider wire shapes II for the external data stub (U4 lane e, docs/INTEGRATIONS.md §2d-W).

Every shape here is INVENTED for the reference wire mappings U4 lane e adds to helix-common `ingest/wire/` — no
licensed provider schema, host or credential, and no real institution: courts are "Court A" / "Tribunal B",
publishers "Publisher A" / "Publisher B", lenders "Lender A" / "Lender B"; people and identifiers are synthetic.
Importing this module registers into `external_data_stub.WIRE` (beside U3 lane e's shapes, which it does not touch):

    litigation_v1          SYNTH_LITIGATION_WIRE_1          (LITIGATION)
    news_v1                SYNTH_NEWS_WIRE_1                (NEWS)
    sanctions_v1           SYNTH_SANCTIONS_WIRE_1           (SCREENING_RT)
    consumer_bureau_v1     SYNTH_CONSUMER_BUREAU_WIRE_1     (IN_CONSUMER_BUREAU)
    person_sanctions_v1    SYNTH_PERSON_SANCTIONS_WIRE_1    (SCREENING_RT_PERSON)

and, for each, a CANONICAL twin (canonical_litigation, canonical_news, canonical_sanctions, canonical_consumer_bureau,
canonical_person_sanctions): the same fixture served as a `helix.external-data.response/1` envelope.

The envelope is U3 lane e's (SyntheticWire.java); U3 lane e's ten modes apply (ok, no_record, notfound, wire_error,
unknown_code, wire_v2, wrong_request, unit_scaled, bad_date, no_ref, plus eicar), and these per-shape modes:

    bad_status            litigation: a case's st / consumer bureau: rpt.fs is an unknown code (the TOKEN)
    amount_no_currency    litigation: a case states an amount with no ccy
    bad_scale             news: body.sntScale / sanctions: body.scr.sc is another scale (PLANTED_SCALE)
    bad_url               news: an item's u is not http / https (carries the TOKEN)
    unknown_list          sanctions: a hit's list code is the TOKEN
    bad_score             sanctions: a hit's score is PLANTED_SCORE (above 1)
    empty_hits            sanctions: a FOUND answer with an empty hit list (the only clean answer); twins too
    score_out_of_range    consumer bureau: the score is PLANTED_RANGE, above the stated max
    no_history_with_score consumer bureau: fs N with a score stated
    absent_code           every shape: the closed-table code at UNKNOWN_CODE_AT[shape] LEFT OUT (U3 lane e's rule: every
                          closed-table code a shape reads is required, so the answer is INVALID_RESPONSE "<path> is
                          required", never a record with the code missing)
    no_record_no_ref      every shape: res.cd 04 with no res.ref (unusable: res.ref is required)
    sparse                consumer bureau: enq12 / odAcc / odAmt / ccy left out (each ABSENT from the facts, never 0)
    ok_b                  consumer bureau: a SECOND person's report (score 655, no enquiries, no overdue account, no
                          overdue amount or currency) — EXPECTED_FACTS_B, so two people's checks differ
    reject_echo           consumer bureau: a 422 whose message echoes the requested PAN (the provider text the door must
                          never quote; the hub masks it on its call row)
    down_echo             consumer bureau: a 503 whose message echoes the requested PAN (the hub masks it on its call row
                          and in its EXTERNAL_DATA_PROVIDER_UNAVAILABLE event)
    down_echo_long        consumer bureau: a 503 with a one-line PLAIN-TEXT body — 'bureau busy', dots, then the PAN at
                          index 235 (characters 236-245), so the hub's 240-character cut of plain text would keep five of
                          its characters unless the body is masked before the cut
    reject_echo_ids       canonical twins: a 422 whose message echoes the request subject's gstin and cin (a PAN sits
                          inside the GSTIN: the hub masks the longest value first)
    empty_cases           litigation: a FOUND answer with cs [] (lands FOUND, cases 0)
    snt_no_scale          news: an item states a sentiment but body.sntScale is left out (refused at body.sntScale)
    empty_lists           sanctions / person sanctions: body.scr.lst is [] (refused at body.scr.lst)

The canonical twins also take `no_history_scored` (consumer bureau: a canonical FOUND answer with fileStatus NO_HISTORY
that states a score — a canonical answer may say so; the derived bureauScore must not read it). An UNKNOWN mode raises
in both the wire answer and the twin (`TWIN_MODES` lists what a twin serves): a typo is never served as `ok`.

`expected_canonical(shape, mode)` is HAND-WRITTEN (never computed from the wire fixture).
"""
import copy
import uuid

import external_data_stub as XS
import external_data_wire_shapes as WS  # noqa: F401  (U3 lane e's shapes stay registered beside these)

TOKEN = WS.TOKEN
AS_OF = WS.AS_OF
AS_ON = WS.AS_ON
PLANTED_SCALE = "0Q-100"
PLANTED_SCORE = 1.37
PLANTED_RANGE = 951
LAST_PLANTED = {}

SHAPES = {
    "litigation_v1": {"code": "SYNTH_LITIGATION_WIRE_1", "domain": "LITIGATION", "sends": ["legalName"]},
    "news_v1": {"code": "SYNTH_NEWS_WIRE_1", "domain": "NEWS", "sends": ["legalName"]},
    "sanctions_v1": {"code": "SYNTH_SANCTIONS_WIRE_1", "domain": "SCREENING_RT", "sends": ["legalName"]},
    "consumer_bureau_v1": {"code": "SYNTH_CONSUMER_BUREAU_WIRE_1", "domain": "IN_CONSUMER_BUREAU",
                           "sends": ["panNumber"]},
    "person_sanctions_v1": {"code": "SYNTH_PERSON_SANCTIONS_WIRE_1", "domain": "SCREENING_RT_PERSON",
                            "sends": ["personName", "nationality"]},
}
TWIN = {"litigation_v1": "canonical_litigation", "news_v1": "canonical_news", "sanctions_v1": "canonical_sanctions",
        "consumer_bureau_v1": "canonical_consumer_bureau", "person_sanctions_v1": "canonical_person_sanctions"}

# ---------------------------------------------------------------- the wire fixtures (synthetic)

WIRE_BODY = {
    "litigation_v1": {
        "cs": [{"no": "CS-SYN-1001/2025", "ct": "Court A", "fd": "12-03-2025", "nh": "15-01-2027",
                "ty": "Commercial recovery suit", "sm": "Recovery suit filed by Lender A", "rl": "R", "st": "PND",
                "amt": 45000000, "ccy": "INR"},
               {"no": "OA-SYN-2002/2023", "ct": "Tribunal B", "fd": "05-07-2023", "ty": "Recovery application",
                "sm": "Application disposed", "rl": "P", "st": "DSP"}],
    },
    "news_v1": {
        "sntScale": "-1..1",
        "it": [{"hl": "Synthetic subject commissions a second line", "pb": "Publisher A", "pd": "26-11-2026",
                "u": "https://news.example.invalid/syn-1", "snt": 0.4, "cat": "BUS"},
               {"hl": "Regulator seeks disclosures from a synthetic subject", "pb": "Publisher B", "pd": "21-11-2026",
                "u": "https://news.example.invalid/syn-2", "snt": -0.35, "cat": "ADV"}],
    },
    "sanctions_v1": {
        "scr": {"nm": "Synthetic Fixture Castings Pvt Ltd", "lst": ["UN", "OF", "EU", "LC"], "sc": "0-1"},
        "hit": [{"l": "OF", "n": "SYNTHETIC FIXTURE CASTINGS TRADING", "s": 0.91, "r": "H", "f": ["NM", "CT"]}],
    },
    "consumer_bureau_v1": {
        # the name, address, lender list and date of birth reach only the evidence bytes, never the record
        "rpt": {"fs": "S", "sc": {"v": 748, "min": 300, "max": 900}, "enq12": 3, "odAcc": 1, "odAmt": 25000,
                "ccy": "INR", "nm": "Person Synthetic Bureau", "addr": "Flat 9, Synthetic Lane",
                "dob": "01-01-1980", "lnd": ["Lender A", "Lender B"]},
    },
    "person_sanctions_v1": {
        "scr": {"nm": "Person Synthetic Screened", "lst": ["UN", "LC"], "sc": "0-1"},
        "hit": [{"l": "UN", "n": "PERSON SYNTHETIC SCREENED", "s": 0.82, "r": "M", "f": ["NM", "AL"]}],
    },
}

# ---------------------------------------------------------------- HAND-WRITTEN canonical data

EXPECTED = {
    "litigation_v1": {"cases": [
        {"caseNumber": "CS-SYN-1001/2025", "court": "Court A", "filedOn": "2025-03-12", "role": "RESPONDENT",
         "caseType": "Commercial recovery suit", "status": "PENDING", "amountClaimed": 45000000, "currency": "INR",
         "nextHearing": "2027-01-15", "summary": "Recovery suit filed by Lender A"},
        {"caseNumber": "OA-SYN-2002/2023", "court": "Tribunal B", "filedOn": "2023-07-05", "role": "PETITIONER",
         "caseType": "Recovery application", "status": "DISPOSED", "summary": "Application disposed"}]},
    "news_v1": {"items": [
        {"headline": "Synthetic subject commissions a second line", "publisher": "Publisher A",
         "publishedOn": "2026-11-26", "url": "https://news.example.invalid/syn-1", "sentiment": 0.4,
         "category": "BUSINESS"},
        {"headline": "Regulator seeks disclosures from a synthetic subject", "publisher": "Publisher B",
         "publishedOn": "2026-11-21", "url": "https://news.example.invalid/syn-2", "sentiment": -0.35,
         "category": "ADVERSE"}]},
    "sanctions_v1": {"screenedName": "Synthetic Fixture Castings Pvt Ltd", "lists": ["UN", "OFAC", "EU", "LOCAL"],
                     "matches": [{"list": "OFAC", "name": "SYNTHETIC FIXTURE CASTINGS TRADING", "score": 0.91,
                                  "risk": "HIGH", "fields": ["NAME", "COUNTRY"]}]},
    "consumer_bureau_v1": {"report": {"fileStatus": "SCORED", "score": 748, "enquiriesLast12m": 3,
                                      "overdueAccounts": 1, "overdueAmount": 25000, "overdueCurrency": "INR"}},
    "person_sanctions_v1": {"screenedName": "Person Synthetic Screened", "lists": ["UN", "LOCAL"],
                            "matches": [{"list": "UN", "name": "PERSON SYNTHETIC SCREENED", "score": 0.82,
                                         "risk": "MEDIUM", "fields": ["NAME", "ALIAS"]}]},
}

# The landed facts of the consumer bureau's FACTS domain (the domain's declared fact keys), by hand.
EXPECTED_FACTS = {"fileStatus": "SCORED", "score": 748, "enquiriesLast12m": 3, "overdueAccounts": 1,
                  "overdueAmount": 25000, "overdueCurrency": "INR"}
# ok_b: the second person's report, by hand (no overdue amount or currency is stated: ABSENT, never 0)
EXPECTED_FACTS_B = {"fileStatus": "SCORED", "score": 655, "enquiriesLast12m": 0, "overdueAccounts": 0}
# sparse: the optional counts and the overdue amount left out (ABSENT, never 0)
EXPECTED_FACTS_SPARSE = {"fileStatus": "SCORED", "score": 748}
# no_history_scored (canonical twin): a NO_HISTORY file that states a score
NO_HISTORY_SCORE = 701
EXPECTED_FACTS_NO_HISTORY = {"fileStatus": "NO_HISTORY", "score": NO_HISTORY_SCORE}

UNKNOWN_CODE_AT = {"litigation_v1": (("cs", 0), "rl"), "news_v1": (("it", 1), "cat"),
                   "sanctions_v1": (("hit", 0), "r"), "consumer_bureau_v1": (("rpt",), "fs"),
                   "person_sanctions_v1": (("hit", 0), "r")}
UNKNOWN_CODE_PATH = {"litigation_v1": "body.cs[0].rl", "news_v1": "body.it[1].cat", "sanctions_v1": "body.hit[0].r",
                     "consumer_bureau_v1": "body.rpt.fs", "person_sanctions_v1": "body.hit[0].r"}
EICAR_AT = {"litigation_v1": (("cs", 0), "sm"), "news_v1": (("it", 0), "hl"), "sanctions_v1": (("hit", 0), "n"),
            "consumer_bureau_v1": (("rpt",), "addr"), "person_sanctions_v1": (("hit", 0), "n")}

# the field path each per-shape unusable mode's refusal must name
MODE_PATH = {
    ("litigation_v1", "bad_status"): "body.cs[0].st",
    ("litigation_v1", "amount_no_currency"): "body.cs[0].ccy",
    ("news_v1", "bad_scale"): "body.sntScale",
    ("news_v1", "bad_url"): "body.it[0].u",
    ("sanctions_v1", "bad_scale"): "body.scr.sc",
    ("sanctions_v1", "bad_score"): "body.hit[0].s",
    ("sanctions_v1", "unknown_list"): "body.hit[0].l",
    ("person_sanctions_v1", "bad_score"): "body.hit[0].s",
    ("consumer_bureau_v1", "score_out_of_range"): "body.rpt.sc.v",
    ("consumer_bureau_v1", "no_history_with_score"): "body.rpt.sc.v",
    ("consumer_bureau_v1", "bad_status"): "body.rpt.fs",
}
# the refusal of the modes that REMOVE or empty a value (nothing planted to quote)
REMOVED_PATH = {("news_v1", "snt_no_scale"): "body.sntScale", ("sanctions_v1", "empty_lists"): "body.scr.lst",
                ("person_sanctions_v1", "empty_lists"): "body.scr.lst"}
GENERIC_PATH = {"no_record_no_ref": "res.ref", "wire_error": "res.cd", "wire_v2": "hdr.ver", "wrong_request": "hdr.msgId", "unit_scaled": "body.unit",
                "bad_date": "res.asOn", "no_ref": "res.ref"}


def expected_canonical(shape, mode="ok"):
    """The canonical `data` the shape's mapping must produce (hand-written); `empty_hits` clears the matches."""
    e = copy.deepcopy(EXPECTED[shape])
    if mode == "empty_hits":
        e["matches"] = []
    elif mode == "empty_cases":
        e["cases"] = []
    elif mode == "ok_b":
        e = {"report": dict(EXPECTED_FACTS_B)}
    elif mode == "sparse":
        e = {"report": dict(EXPECTED_FACTS_SPARSE)}
    elif mode == "no_history_scored":
        e = {"report": dict(EXPECTED_FACTS_NO_HISTORY)}
    return e


def planted(shape, mode):
    """The value an unusable mode put into the answer (what a refusal message must never quote)."""
    return {"wire_error": WS.PLANTED_CD, "wire_v2": WS.PLANTED_VER, "unit_scaled": WS.PLANTED_UNIT,
            "bad_date": AS_OF, "unknown_code": TOKEN, "bad_status": TOKEN,
            "unknown_list": TOKEN, "bad_url": LAST_PLANTED.get(("bad_url", shape)), "bad_scale": PLANTED_SCALE, "bad_score": str(PLANTED_SCORE),
            "score_out_of_range": str(PLANTED_RANGE), "no_history_with_score": "748",
            "amount_no_currency": "45000000", "wrong_request": LAST_PLANTED.get(shape)}.get(mode)


# The declared scales a refusal names as what it accepts ("a scale other than -1..1"): vocabulary, not a fixture value.
VOCABULARY = {"-1..1", "0-1"}


def fixture_values(shape):
    """Every scalar leaf of the wire fixture of four or more characters (what a refusal message must never quote),
    less the declared scales in VOCABULARY."""
    out = set()

    def walk(o):
        if isinstance(o, dict):
            for v in o.values():
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)
        elif o is not None and not isinstance(o, bool) and len(str(o)) >= 4:
            out.add(str(o))
    walk(WIRE_BODY[shape])
    return out - VOCABULARY


def _at(body, path):
    o = body
    for p in path:
        o = o[p]
    return o


def _reference(shape, version, reference):
    return reference or f"SYN2-{SHAPES[shape]['domain']}-0001-v{version}"


def _wire(shape):
    def answer(req, mode, version, reference):
        hdr = req.get("hdr") if isinstance(req.get("hdr"), dict) else {}
        body = copy.deepcopy(WIRE_BODY[shape])
        res = {"cd": "00", "ref": _reference(shape, version, reference), "asOn": AS_ON}
        out_hdr = {"ver": "1", "msgId": hdr.get("msgId"), "ts": "2026-11-30T10:15:00Z"}
        if mode == "no_record":
            return 200, {"hdr": out_hdr, "res": dict(res, cd="04")}
        if mode == "no_record_no_ref":
            r = dict(res, cd="04")
            del r["ref"]
            return 200, {"hdr": out_hdr, "res": r}
        if mode == "reject_echo":
            # the provider's own error text echoing the identifier it was asked on (a 4xx: the chain stops)
            return 422, {"message": "invalid PAN " + str(((req.get("qry") or {}).get("panNumber")))}
        if mode == "down_echo":
            # an outage whose text echoes the identifier (a 5xx: the chain goes on to the next provider)
            return 503, {"message": "bureau busy for PAN " + str(((req.get("qry") or {}).get("panNumber")))}
        if mode == "down_echo_long":
            # plain text, no whitespace in the padding (a whitespace run would collapse and move the PAN): the PAN starts
            # at index 235, across the hub's 240-character cut of a plain-text body
            pan = str(((req.get("qry") or {}).get("panNumber")))
            head = "bureau busy"
            return 503, (head + "." * (235 - len(head)) + pan).encode()
        if mode == "notfound":
            return 404, {"hdr": out_hdr, "res": dict(res, cd="04"), "message": "no record for the subject"}
        if mode == "wire_error":
            res["cd"] = WS.PLANTED_CD
        elif mode == "unknown_code":
            path, key = UNKNOWN_CODE_AT[shape]
            _at(body, path)[key] = TOKEN
        elif mode == "wire_v2":
            out_hdr["ver"] = WS.PLANTED_VER
        elif mode == "wrong_request":
            out_hdr["msgId"] = str(uuid.uuid4())
            LAST_PLANTED[shape] = out_hdr["msgId"]
        elif mode == "unit_scaled":
            body["unit"] = WS.PLANTED_UNIT
        elif mode == "bad_date":
            res["asOn"] = AS_OF
        elif mode == "no_ref":
            del res["ref"]
        elif mode == "eicar":
            path, key = EICAR_AT[shape]
            _at(body, path)[key] = XS.EICAR
        elif mode == "bad_status":
            if shape == "litigation_v1":
                body["cs"][0]["st"] = TOKEN
            else:
                body["rpt"]["fs"] = TOKEN
        elif mode == "amount_no_currency":
            del body["cs"][0]["ccy"]
        elif mode == "bad_scale":
            if shape == "news_v1":
                body["sntScale"] = PLANTED_SCALE
            else:
                body["scr"]["sc"] = PLANTED_SCALE
        elif mode == "bad_url":
            body["it"][0]["u"] = f"ftp://{TOKEN.lower()}.example.invalid/file"
            LAST_PLANTED[("bad_url", shape)] = body["it"][0]["u"]
        elif mode == "unknown_list":
            body["hit"][0]["l"] = TOKEN
        elif mode == "bad_score":
            body["hit"][0]["s"] = PLANTED_SCORE
        elif mode == "empty_hits":
            body["hit"] = []
        elif mode == "score_out_of_range":
            body["rpt"]["sc"]["v"] = PLANTED_RANGE
        elif mode == "no_history_with_score":
            body["rpt"]["fs"] = "N"
        elif mode == "absent_code":
            path, key = UNKNOWN_CODE_AT[shape]
            del _at(body, path)[key]
        elif mode == "sparse":
            for k in ("enq12", "odAcc", "odAmt", "ccy"):
                del body["rpt"][k]
        elif mode == "ok_b":
            body["rpt"]["sc"]["v"] = 655
            body["rpt"]["enq12"] = 0
            body["rpt"]["odAcc"] = 0
            del body["rpt"]["odAmt"]
            del body["rpt"]["ccy"]
        elif mode == "empty_cases":
            body["cs"] = []
        elif mode == "snt_no_scale":
            del body["sntScale"]
        elif mode == "empty_lists":
            body["scr"]["lst"] = []
        elif mode not in ("ok", "slow", None, ""):
            raise ValueError(f"unknown wire mode {mode!r} for {shape}")
        return 200, {"hdr": out_hdr, "res": res, "body": body}
    return answer


# the modes a canonical twin serves: ok (and slow / None / "" as the wire answer takes them), no_record, and every mode
# expected_canonical names; any other raises
TWIN_MODES = ("ok", "slow", None, "", "no_record", "empty_hits", "empty_cases", "ok_b", "sparse", "no_history_scored",
              "reject_echo_ids")


def _twin(shape):
    def answer(req, mode, version, reference):
        if mode not in TWIN_MODES:
            raise ValueError(f"unknown twin mode {mode!r} for {shape}")
        if mode == "reject_echo_ids":
            subj = req.get("subject") or {}
            return 422, {"message": f"subject not on register: gstin {subj.get('gstin')} cin {subj.get('cin')}"}
        out = {"contract": "helix.external-data.response/1", "domain": SHAPES[shape]["domain"],
               "requestId": req.get("requestId"), "providerReference": _reference(shape, version, reference),
               "asOf": AS_OF, "status": "NO_RECORD" if mode == "no_record" else "FOUND"}
        if mode != "no_record":
            out["data"] = expected_canonical(shape, mode)
        return 200, out
    return answer


for _shape in SHAPES:
    XS.WIRE[_shape] = _wire(_shape)
    XS.WIRE[TWIN[_shape]] = _twin(_shape)
