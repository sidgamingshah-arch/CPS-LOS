#!/usr/bin/env python3
"""
SYNTHETIC provider wire shapes for the external data stub (U3 lane e, docs/INTEGRATIONS.md §2d-W).

Every shape here is INVENTED for the four reference wire mappings in helix-common `ingest/wire/` — no licensed provider
schema, host or credential, and no real institution: lenders are "Lender A" / "Lender B", identifiers are synthetic.
Importing this module registers into `external_data_stub.WIRE`:

    registry_v1            SYNTH_REGISTRY_WIRE_1          (MCA)
    commercial_bureau_v1   SYNTH_COMMERCIAL_BUREAU_WIRE_1 (CIBIL)
    crilc_v1               SYNTH_CRILC_WIRE_1             (CRILC)
    gst_returns_v1         SYNTH_GST_RETURNS_WIRE_1       (GSTN)

and, for each, a CANONICAL twin `canonical_<domain>` (canonical_mca, canonical_cibil, canonical_crilc, canonical_gstn):
the same fixture served as a `helix.external-data.response/1` envelope, for an UNMAPPED provider on the same stub. A
provider with path /wire/<shape> is reached at POST /<prefix>/wire/<shape>.

The common wire envelope (SyntheticWire.java):

    request : {"hdr": {"ver", "msgId", "ts"}, "qry": {the mapping's declared subject keys only}}
    answer  : {"hdr": {"ver", "msgId", "ts"}, "res": {"cd", "ref", "asOn" dd-MM-yyyy}, "body": {...}}
              res.cd "00" FOUND, "04" NO_RECORD (an explicit no-hit), anything else an error inside a 200

Wire modes (the stub's down / slow / reject / invalid apply first, as on the canonical route):

    ok            FOUND with the fixture (default)
    no_record     res.cd 04, no body
    notfound      HTTP 404 with a no-hit body
    wire_error    res.cd 91 in a 200
    unknown_code  a coded field carries an unknown code with the distinctive token TOKEN
    wire_v2       hdr.ver "2"
    wrong_request hdr.msgId names another request
    unit_scaled   body.unit "100000"
    bad_date      res.asOn as yyyy-MM-dd (not the declared dd-MM-yyyy)
    no_ref        res.ref absent
    no_record_no_ref  a NO_RECORD answer with no res.ref
    absent_code   the closed-table code ABSENT_CODES_AT[shape][0] left out
    absent_code:<n>  the closed-table code ABSENT_CODES_AT[shape][n] left out (one mode per required code)
    sparse        optional numbers / flags left out (SPARSE_DROP); the twin serves expected_sparse
    eicar         FOUND, with the EICAR anti-virus test string in a text field

`expected_canonical(shape)` is the canonical `data` a mapping must produce for the fixture, HAND-WRITTEN here (never
computed from the wire fixture), so a suite compares the Java translation against it without calling Java. The
canonical twins serve exactly it. The reference is the prefix's fixed reference when one is set, else
`SYN-<DOMAIN>-0001-v<version>`; the as-of date is the fixed `AS_OF`.
"""
import copy
import uuid

import external_data_stub as XS

TOKEN = "ZQX9TOKEN71"
# The value each unusable mode plants outside the fixture body, distinctive enough to be searched for in a message
# (the "never a value" rule is checked against the planted value of EVERY mode, not only the unknown code's TOKEN).
PLANTED_CD = "9Q7"          # wire_error: a result code no mapping knows
PLANTED_VER = "7Q2"         # wire_v2: a wire version no mapping reads
PLANTED_UNIT = "100000"     # unit_scaled
LAST_PLANTED = {}           # wrong_request: the random msgId the answer last carried, per shape


def planted(shape, mode):
    """The value an unusable mode put into the answer (bad_date plants the ISO date in res.asOn)."""
    return {"wire_error": PLANTED_CD, "wire_v2": PLANTED_VER, "unit_scaled": PLANTED_UNIT, "bad_date": AS_OF,
            "unknown_code": TOKEN, "wrong_request": LAST_PLANTED.get(shape)}.get(mode)
AS_OF = "2026-11-30"          # the fixtures' as-of date (ISO)
AS_ON = "30-11-2026"          # the same date in the wire's declared format

SHAPES = {
    "registry_v1": {"code": "SYNTH_REGISTRY_WIRE_1", "domain": "MCA", "sends": ["cin", "registrationNo"]},
    "commercial_bureau_v1": {"code": "SYNTH_COMMERCIAL_BUREAU_WIRE_1", "domain": "CIBIL", "sends": ["pan", "cin"]},
    "crilc_v1": {"code": "SYNTH_CRILC_WIRE_1", "domain": "CRILC", "sends": ["pan", "cin"]},
    "gst_returns_v1": {"code": "SYNTH_GST_RETURNS_WIRE_1", "domain": "GSTN", "sends": ["gstin"]},
}
TWIN = {"registry_v1": "canonical_mca", "commercial_bureau_v1": "canonical_cibil", "crilc_v1": "canonical_crilc",
        "gst_returns_v1": "canonical_gstn"}

# ---------------------------------------------------------------- the wire fixtures (synthetic)

WIRE_BODY = {
    "registry_v1": {
        "co": {"id": "U99999MH2011PTC000777", "nm": "Synthetic Fixture Castings Pvt Ltd", "st": "A",
               "inc": "01-04-2011", "addr": "Unit 7, Synthetic Industrial Estate", "authCap": 500000000,
               "paidCap": 320000000, "ccy": "INR", "agm": "28-09-2026", "bs": "31-03-2026",
               "dir": [{"din": "90000001", "nm": "Director One", "des": "Managing Director", "frm": "01-04-2011"},
                       {"din": "90000002", "nm": "Director Two", "des": "Director", "frm": "15-07-2014",
                        "to": "30-06-2025"}]},
        "chg": [{"id": "C-70001", "hld": "Lender A", "amt": 300000000, "ccy": "INR", "st": "O", "crt": "15-06-2019",
                 "ast": "Plant and machinery at Unit 7"},
                {"id": "C-70002", "hld": "Lender B", "amt": 120000000, "ccy": "INR", "st": "S", "crt": "10-02-2016",
                 "sat": "31-03-2021"}],
    },
    "commercial_bureau_v1": {
        "scr": {"rk": "RANK-4", "val": 742, "mdl": "Synthetic score model"},
        "enq12": 2, "wd": "N", "sf": "N",
        "acc": [{"lnd": "Lender A", "typ": "TL", "snc": 300000000, "out": 240000000, "ovd": 0, "ccy": "INR", "dpd": 0,
                 "ac": "STD"},
                {"lnd": "Lender B", "typ": "CC", "snc": 150000000, "out": 110000000, "ovd": 18000000, "ccy": "INR",
                 "dpd": 45, "ac": "SM1"}],
    },
    "crilc_v1": {
        "wd": "N", "nc": "N",
        "exp": [{"lnd": "Lender A", "fb": 240000000, "nfb": 50000000, "ccy": "INR", "sma": "S1", "ac": "STD",
                 "rpt": "10-11-2026"},
                {"lnd": "Lender B", "fb": 110000000, "nfb": 0, "ccy": "INR", "sma": "STD", "ac": "STD",
                 "rpt": "10-11-2026"}],
    },
    "gst_returns_v1": {
        "gstin": "27AAAAA9999A1Z5", "nm": "Synthetic Fixture Castings Pvt Ltd", "st": "ACT",
        "rtn": [{"prd": "102026", "typ": "3B", "fil": "18-11-2026", "due": "20-11-2026", "txv": 40000000,
                 "tax": 7200000, "ccy": "INR"},
                {"prd": "092026", "typ": "3B", "fil": "29-10-2026", "due": "20-10-2026", "txv": 38500000,
                 "tax": 6930000, "ccy": "INR"},
                {"prd": "082026", "typ": "R1", "fil": "11-09-2026", "due": "11-09-2026", "txv": 39000000,
                 "tax": 7020000, "ccy": "INR"}],
    },
}

# ---------------------------------------------------------------- the canonical data each fixture must translate to
# HAND-WRITTEN (the connectors' own field names and vocabulary): never derived from WIRE_BODY by code.

EXPECTED = {
    "registry_v1": {
        "company": {"cin": "U99999MH2011PTC000777", "legalName": "Synthetic Fixture Castings Pvt Ltd", "status": "ACTIVE",
                    "dateOfIncorporation": "2011-04-01", "registeredAddress": "Unit 7, Synthetic Industrial Estate",
                    "authorisedCapital": 500000000, "paidUpCapital": 320000000, "currency": "INR",
                    "lastAgmDate": "2026-09-28", "lastBalanceSheetDate": "2026-03-31",
                    "directors": [{"din": "90000001", "name": "Director One", "designation": "Managing Director",
                                   "appointedOn": "2011-04-01"},
                                  {"din": "90000002", "name": "Director Two", "designation": "Director",
                                   "appointedOn": "2014-07-15", "ceasedOn": "2025-06-30"}]},
        "charges": [{"chargeId": "C-70001", "holder": "Lender A", "amount": 300000000, "currency": "INR", "status": "OPEN",
                     "createdOn": "2019-06-15", "assets": "Plant and machinery at Unit 7"},
                    {"chargeId": "C-70002", "holder": "Lender B", "amount": 120000000, "currency": "INR",
                     "status": "SATISFIED", "createdOn": "2016-02-10", "satisfiedOn": "2021-03-31"}],
    },
    "commercial_bureau_v1": {
        "rank": "RANK-4", "score": 742, "scoreModel": "Synthetic score model", "enquiriesLast12m": 2,
        "wilfulDefaulter": False, "suitFiled": False,
        "facilities": [{"lender": "Lender A", "facilityType": "Term loan", "sanctioned": 300000000,
                        "outstanding": 240000000, "overdue": 0, "currency": "INR", "dpd": 0,
                        "assetClassification": "STANDARD"},
                       {"lender": "Lender B", "facilityType": "Cash credit", "sanctioned": 150000000,
                        "outstanding": 110000000, "overdue": 18000000, "currency": "INR", "dpd": 45,
                        "assetClassification": "SMA-1"}],
    },
    "crilc_v1": {
        "exposures": [{"lender": "Lender A", "fundBased": 240000000, "nonFundBased": 50000000, "currency": "INR",
                       "smaStatus": "SMA-1", "assetClassification": "STANDARD", "reportedOn": "2026-11-10"},
                      {"lender": "Lender B", "fundBased": 110000000, "nonFundBased": 0, "currency": "INR",
                       "smaStatus": "STANDARD", "assetClassification": "STANDARD", "reportedOn": "2026-11-10"}],
        "wilfulDefaulter": False, "nonCooperative": False,
    },
    "gst_returns_v1": {
        "gstin": "27AAAAA9999A1Z5", "legalName": "Synthetic Fixture Castings Pvt Ltd", "status": "ACTIVE",
        "returns": [{"period": "2026-10", "returnType": "GSTR-3B", "filedOn": "2026-11-18", "dueOn": "2026-11-20",
                     "taxableTurnover": 40000000, "taxPaid": 7200000, "currency": "INR"},
                    {"period": "2026-09", "returnType": "GSTR-3B", "filedOn": "2026-10-29", "dueOn": "2026-10-20",
                     "taxableTurnover": 38500000, "taxPaid": 6930000, "currency": "INR"},
                    {"period": "2026-08", "returnType": "GSTR-1", "filedOn": "2026-09-11", "dueOn": "2026-09-11",
                     "taxableTurnover": 39000000, "taxPaid": 7020000, "currency": "INR"}],
    },
}

# where each mode plants its value: (path to the containing object, key)
UNKNOWN_CODE_AT = {"registry_v1": (("co",), "st"), "commercial_bureau_v1": (("acc", 1), "ac"),
                   "crilc_v1": (("exp", 0), "sma"), "gst_returns_v1": (("rtn", 0), "typ")}
# `absent_code[:<n>]`: EVERY closed-table code the shape's mapping reads with required=true, each at a row where the
# fixture states it (hand-written from the mapping classes, not derived from them). Entry 0 is the round-2 target.
ABSENT_CODES_AT = {"registry_v1": [(("co",), "st"), (("chg", 0), "st")],
                   "commercial_bureau_v1": [(("acc", 1), "ac"), (("acc", 0), "typ")],
                   "crilc_v1": [(("exp", 0), "sma"), (("exp", 1), "ac")],
                   "gst_returns_v1": [(("rtn", 0), "typ"), ((), "st")]}
# `sparse`: optional numbers and flags LEFT OUT of the wire fixture (path to the containing object, key). Required codes
# stay (round 2). What each must translate to is EXPECTED_SPARSE, hand-written below: the key ABSENT, never 0 / false.
SPARSE_DROP = {
    "registry_v1": [(("chg", 0), "amt")],
    "commercial_bureau_v1": [(("acc", 0), "ovd"), (("acc", 0), "dpd"), ((), "wd"), ((), "sf"), ((), "enq12")],
    "crilc_v1": [((), "wd"), ((), "nc"), (("exp", 1), "nfb")],
    "gst_returns_v1": [(("rtn", 0), "tax")],
}
EICAR_AT = {"registry_v1": (("co",), "addr"), "commercial_bureau_v1": (("scr",), "mdl"),
            "crilc_v1": (("exp", 1), "lnd"), "gst_returns_v1": ((), "nm")}


def expected_canonical(shape, subject=None):
    """The canonical `data` the shape's mapping must produce for its fixture (hand-written above; the subject does not
    change it — one fixture serves every counterparty, so a mapped provider and its twin can be compared)."""
    return copy.deepcopy(EXPECTED[shape])


# HAND-WRITTEN: the canonical keys the sparse fixture no longer states (each ABSENT from the landed data, never 0 /
# false). Every other value is EXPECTED's.
EXPECTED_SPARSE_ABSENT = {
    "registry_v1": [(("charges", 0), "amount")],
    "commercial_bureau_v1": [(("facilities", 0), "overdue"), (("facilities", 0), "dpd"), ((), "wilfulDefaulter"),
                             ((), "suitFiled"), ((), "enquiriesLast12m")],
    "crilc_v1": [((), "wilfulDefaulter"), ((), "nonCooperative"), (("exposures", 1), "nonFundBased")],
    "gst_returns_v1": [(("returns", 0), "taxPaid")],
}


def expected_sparse(shape):
    """EXPECTED with the hand-listed keys of EXPECTED_SPARSE_ABSENT removed."""
    e = copy.deepcopy(EXPECTED[shape])
    for path, key in EXPECTED_SPARSE_ABSENT[shape]:
        del _at(e, path)[key]
    return e


def fixture_values(shape):
    """Every scalar leaf of the wire fixture of four or more characters (what a refusal message must never quote)."""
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
    return out


def _at(body, path):
    o = body
    for p in path:
        o = o[p]
    return o


def _reference(shape, version, reference):
    return reference or f"SYN-{SHAPES[shape]['domain']}-0001-v{version}"


def _wire(shape):
    def answer(req, mode, version, reference):
        hdr = req.get("hdr") if isinstance(req.get("hdr"), dict) else {}
        msg_id = hdr.get("msgId")
        body = copy.deepcopy(WIRE_BODY[shape])
        res = {"cd": "00", "ref": _reference(shape, version, reference), "asOn": AS_ON}
        out_hdr = {"ver": "1", "msgId": msg_id, "ts": "2026-11-30T10:15:00Z"}
        if mode == "no_record":
            return 200, {"hdr": out_hdr, "res": dict(res, cd="04")}
        if mode == "no_record_no_ref":
            # a no-hit with no reference: res.ref is required on NO_RECORD too (Decision 10)
            return 200, {"hdr": out_hdr, "res": {"cd": "04", "asOn": AS_ON}}
        if mode == "notfound":
            return 404, {"hdr": out_hdr, "res": dict(res, cd="04"), "message": "no record for the subject"}
        if mode == "wire_error":
            res["cd"] = PLANTED_CD
        elif mode == "unknown_code":
            path, key = UNKNOWN_CODE_AT[shape]
            _at(body, path)[key] = TOKEN
        elif mode == "absent_code" or str(mode).startswith("absent_code:"):
            # the closed-table code the shape reads is LEFT OUT: an absent code is unusable, never a silent absence
            n = int(mode.split(":", 1)[1]) if ":" in mode else 0
            path, key = ABSENT_CODES_AT[shape][n]
            del _at(body, path)[key]
        elif mode == "sparse":
            for path, key in SPARSE_DROP[shape]:
                del _at(body, path)[key]
        elif mode == "wire_v2":
            out_hdr["ver"] = PLANTED_VER
        elif mode == "wrong_request":
            out_hdr["msgId"] = str(uuid.uuid4())
            LAST_PLANTED[shape] = out_hdr["msgId"]
        elif mode == "unit_scaled":
            body["unit"] = PLANTED_UNIT
        elif mode == "bad_date":
            res["asOn"] = AS_OF
        elif mode == "no_ref":
            del res["ref"]
        elif mode == "eicar":
            path, key = EICAR_AT[shape]
            _at(body, path)[key] = XS.EICAR
        return 200, {"hdr": out_hdr, "res": res, "body": body}
    return answer


def _twin(shape):
    def answer(req, mode, version, reference):
        out = {"contract": "helix.external-data.response/1", "domain": SHAPES[shape]["domain"],
               "requestId": req.get("requestId"), "providerReference": _reference(shape, version, reference),
               "asOf": AS_OF, "status": "NO_RECORD" if mode == "no_record" else "FOUND"}
        if mode != "no_record":
            out["data"] = expected_sparse(shape) if mode == "sparse" else expected_canonical(shape)
        return 200, out
    return answer


for _shape in SHAPES:
    XS.WIRE[_shape] = _wire(_shape)
    XS.WIRE[TWIN[_shape]] = _twin(_shape)
