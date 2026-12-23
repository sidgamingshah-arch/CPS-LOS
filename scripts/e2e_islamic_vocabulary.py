#!/usr/bin/env python3
"""
Theme T, week 4 (T1b + T1c): strict Islamic classification, the alias guard, and Islamic types in the pickers only
where a jurisdiction enables them.

Runs on a PRIVATE stack (scripts/_islamic_fixture.py over _ai_safety_harness.Stack, OS-assigned ports).

[T1b]
  - the alias guard, 400 at submit and again at the checker's approve of a pending record: an Islamic contract name as an
    alias key (ISLAMIC_NAME_ALIASED), an alias of an Islamic type not targeting its canonical code
    (ISLAMIC_ALIAS_TARGET_NOT_CANONICAL), a canonical code that is also an alias key (CANONICAL_ALIASED);
  - a bank alias COMMODITY_MURABAHA -> MURABAHA (maker-checker) is Islamic everywhere: the SHARIA_REVIEW stage
    materialises, routing is 409 SHARIA_APPROVAL_REQUIRED until the board approves, and then it routes;
  - an accepted price that classified the facility as another contract is 409 SHARIA_PRICING_NOT_ISLAMIC at convene,
    and after a re-price + accept the board convenes;
  - a conventional deal on canonical codes routes with no `sharia` key;
  - with config-service stopped (the last section): the aliased deal's verdict and convene are 502
    FACILITY_VOCABULARY_UNAVAILABLE and its routing 502, never conventional; a literal MURABAHA deal's verdict is still
    read (an Islamic literal needs no vocabulary).
[T1c]
  - CODE_VALUE FACILITY_TYPE with the three Islamic types scoped to BH-CBB: ?jurisdiction=BH-CBB offers them, IN-RBI
    and a request without the parameter (and the all-domains read) do not; an unscoped domain is byte-identical;
  - an Islamic FACILITY_TYPE value (literal or alias) without jurisdictions is 400 ISLAMIC_TYPE_UNSCOPED, at submit and
    at approve; a malformed jurisdictions list is 400 on any domain;
  - a channel's intake of an Islamic type is refused (the unscoped reader never sees a scoped value); an authored
    FACILITY_TYPE list the unscoped read withholds every value of (planted) refuses every type, and with no list
    authored (planted) an Islamic type is refused explicitly;
  - an alias of an Islamic contract over a FACILITY_TYPE value approved unscoped before it is 400 ISLAMIC_TYPE_UNSCOPED,
    at submit and at approve; with such an alias in force anyway (planted), the unscoped readers (the code-value read
    and a channel's intake) skip the value.

Run:  python3 scripts/e2e_islamic_vocabulary.py        (needs the jars: mvn -DskipTests clean package)
"""
import copy
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _ai_safety_harness as H  # noqa: E402
import _islamic_fixture as F  # noqa: E402
from _islamic_fixture import (BH, SCHOLARS, msg, g, must, verdict, convene, opine, route, figures, master,  # noqa: E402
                              set_master_payload, stages, sharia_basis)

R = H.Results()
ALIAS = "COMMODITY_MURABAHA"
ALIAS2 = "ISLAMIC_WINDOW_SALE"
ALIAS3 = "BANK_DEFERRED_SALE"
CHANNEL_CLIENT = "apiclient.e2e-islamic-intake"


def check(name, cond, detail=""):
    R.check(name, cond, detail)


def active_payload(mtype, key):
    st, rec = g("GET", f"/config/api/masters/{mtype}/{key}", actor=None)
    return copy.deepcopy((rec or {}).get("payload") or {}) if st == 200 else {}


def invalidate(stack):
    for svc in ("decision", "workflow", "risk", "origination"):
        H.call(stack.url(svc), "POST", "/api/facility-types/cache/invalidate", actor="credit.ops")


def refused_both(mtype, key, bad, good, code, label):
    """400 at submit; and a good pending record rewritten to `bad` is 400 again at the checker's approve."""
    st, b = master(mtype, key, bad, approve=False)
    check(f"[{label}] {code} is refused at submit (400)", st == 400 and code in msg(b), f"{st} {msg(b)[:300]}")
    st, rec = master(mtype, key, good, approve=False)
    if st != 200:
        check(f"[{label}] ...a good pending record could be submitted for the approve check", False, f"{st} {msg(rec)[:300]}")
        return
    set_master_payload(rec["id"], bad)
    st2, b2 = g("POST", f"/config/api/masters/records/{rec['id']}/approve", actor="config.checker")
    check(f"[{label}] ...and {code} again at the checker's approve of a pending record (400, nothing ACTIVE)",
          st2 == 400 and code in msg(b2), f"{st2} {msg(b2)[:300]}")
    g("POST", f"/config/api/masters/records/{rec['id']}/reject", {"reason": "e2e_islamic_vocabulary"},
      actor="config.checker")


def codes(domain, jurisdiction=None):
    q = f"?jurisdiction={jurisdiction}" if jurisdiction else ""
    st, b = g("GET", f"/config/api/code-values/{domain}{q}", actor=None)
    return st, [v.get("code") for v in (b or {}).get("values") or []], b


def run():
    stack = F.boot("islamic-vocab")
    F.bind(stack, check)
    try:
        F.setup()
        F.sign_islamic_packs()

        print("\n-- [T1b] the alias guard on FACILITY_TYPE_REGISTRY --")
        reg = active_payload("FACILITY_TYPE_REGISTRY", "default")
        check("setup: the active facility-type vocabulary is readable", bool(reg.get("canonical")), str(reg)[:200])
        for code, mutate in (
                ("ISLAMIC_NAME_ALIASED", lambda p: p["aliases"].update({"MURABAHA": "TERM_LOAN"})),
                ("ISLAMIC_ALIAS_TARGET_NOT_CANONICAL",
                 lambda p: (p.update(canonical=[c for c in p["canonical"] if c != "IJARA"]),
                            p["aliases"].update({"BANK_LEASE": "IJARA"}))),
                ("CANONICAL_ALIASED", lambda p: p["aliases"].update({"TERM_LOAN": "WORKING_CAPITAL"}))):
            bad = copy.deepcopy(reg)
            bad.setdefault("aliases", {})
            mutate(bad)
            refused_both("FACILITY_TYPE_REGISTRY", "default", bad, reg, code, "T1b")
        chained = copy.deepcopy(reg)
        chained.setdefault("aliases", {}).update({"BANK_SALE": "BANK_SALE_2", "BANK_SALE_2": "MURABAHA"})
        st, b = master("FACILITY_TYPE_REGISTRY", "default", chained, approve=False)
        check("[T1b] an alias of an alias ending on an Islamic contract is refused too (400)",
              st == 400 and "ISLAMIC_ALIAS_TARGET_NOT_CANONICAL" in msg(b), f"{st} {msg(b)[:300]}")

        print("\n-- [T1b] a bank alias of MURABAHA, maker-checker --")
        good = copy.deepcopy(reg)
        good.setdefault("aliases", {}).update({ALIAS: "MURABAHA", ALIAS2: "MURABAHA"})
        st, b = master("FACILITY_TYPE_REGISTRY", "default", good)
        check(f"[T1b] the alias {ALIAS} -> MURABAHA is approved through maker-checker", st == 200, f"{st} {msg(b)[:300]}")
        invalidate(stack)

        conv = F.islamic_deal("VocabConv", ftype="TERM_LOAN")
        conv_before = figures(conv)
        st, d = route(conv)
        check("[T1b] a conventional deal on canonical codes routes, with no sharia key in its routing basis",
              st == 200 and "sharia" not in json.dumps((d or {}).get("routingBasis") or {}), f"{st} {msg(d)[:300]}")
        check("[T1b] ...and its figures are byte-identical across the route", figures(conv) == conv_before, "")

        ref = F.islamic_deal("VocabAlias", ftype=ALIAS)
        keys, _ = stages(ref)
        check(f"[T1b] the aliased deal ({ALIAS}) materialises the SHARIA_REVIEW stage", "SHARIA_REVIEW" in keys, str(keys))
        st, b = route(ref)
        check("[T1b] routing the aliased deal is 409 SHARIA_APPROVAL_REQUIRED (it is Islamic, never conventional)",
              st == 409 and "SHARIA_APPROVAL_REQUIRED" in msg(b), f"{st} {msg(b)[:300]}")
        v = verdict(ref)
        check("[T1b] its verdict reads ISLAMIC, contract MURABAHA, NOT_CONVENED",
              v.get("composition") == "ISLAMIC" and v.get("contract") == "MURABAHA" and v.get("status") == "NOT_CONVENED",
              msg(v)[:300])
        before = figures(ref)
        v = F.approve_board(ref)
        st, d = route(ref)
        check("[T1b] once the board approves, the aliased deal routes with routingBasis.sharia",
              v.get("status") == "APPROVED" and st == 200 and sharia_basis(d).get("status") == "APPROVED",
              f"{msg(v)[:200]}; {st} {msg(d)[:300]}")
        check("[T1b] ...and its rating, pricing and capital are byte-identical across the Sharia acts and the route",
              figures(ref) == before, "")

        print("\n-- [T1b] a price of record that classified the facility as another contract --")
        ref2 = F.islamic_deal("VocabRepoint", ftype=ALIAS2)
        repointed = copy.deepcopy(good)
        repointed["aliases"][ALIAS2] = "IJARA"
        st, b = master("FACILITY_TYPE_REGISTRY", "default", repointed)
        invalidate(stack)
        st_c, b_c = convene(ref2)
        check(f"[T1b] after {ALIAS2} is re-pointed to IJARA, convening on the MURABAHA-priced price of record is 409 "
              "SHARIA_PRICING_NOT_ISLAMIC (nothing convened)",
              st == 200 and st_c == 409 and "SHARIA_PRICING_NOT_ISLAMIC" in msg(b_c)
              and verdict(ref2).get("status") == "NOT_CONVENED", f"{st} {msg(b)[:200]}; {st_c} {msg(b_c)[:300]}")
        F.price_accept(ref2)
        st_c, b_c = convene(ref2)
        check("[T1b] ...re-priced (now IJARA) and accepted, the board convenes", st_c == 200
              and verdict(ref2).get("contract") == "IJARA", f"{st_c} {msg(b_c)[:300]}")

        print("\n-- [T1c] jurisdiction-scoped FACILITY_TYPE values --")
        st0, seg_before, segb = codes("SEGMENT")
        st1, seg_param, segp = codes("SEGMENT", BH)
        fac = active_payload("CODE_VALUE", "FACILITY_TYPE")
        _, fac_before, facb = codes("FACILITY_TYPE")
        unscoped = copy.deepcopy(fac)
        unscoped["values"].append({"code": "MURABAHA", "label": "Murabaha"})
        # The scoped record is the content file's own CODE_VALUE entry (review e-conformance-1): the shipped list
        # unchanged and unscoped, then the three Islamic contracts scoped to BH-CBB, approved below through maker-checker.
        content_cv = next((m_ for m_ in F.islamic_content()[0].get("masters") or []
                           if m_.get("masterType") == "CODE_VALUE" and m_.get("recordKey") == "FACILITY_TYPE"), {})
        scoped = copy.deepcopy(content_cv.get("payload") or {})
        sv = scoped.get("values") or []
        isl_vals = [v_ for v_ in sv if v_.get("code") in ("MURABAHA", "IJARA", "MUSHARAKA")]
        check("[T1c] the content file carries the CODE_VALUE FACILITY_TYPE edit: the shipped values as they are, "
              "unscoped, then MURABAHA, IJARA and MUSHARAKA scoped to BH-CBB (illustrative)",
              content_cv.get("illustrative") is True and scoped.get("domain") == "FACILITY_TYPE"
              and [(v_.get("code"), v_.get("label")) for v_ in sv[:len(fac["values"])]]
              == [(v_.get("code"), v_.get("label")) for v_ in fac["values"]]
              and not any(v_.get("jurisdictions") for v_ in sv[:len(fac["values"])])
              and [v_.get("code") for v_ in isl_vals] == ["MURABAHA", "IJARA", "MUSHARAKA"]
              and all(v_.get("jurisdictions") == [BH] for v_ in isl_vals) and len(sv) == len(fac["values"]) + 3,
              json.dumps(content_cv)[:600])
        refused_both("CODE_VALUE", "FACILITY_TYPE", unscoped, scoped, "ISLAMIC_TYPE_UNSCOPED", "T1c")
        alias_unscoped = copy.deepcopy(fac)
        alias_unscoped["values"].append({"code": ALIAS, "label": "Commodity Murabaha"})
        st, b = master("CODE_VALUE", "FACILITY_TYPE", alias_unscoped, approve=False)
        check(f"[T1c] an unscoped bank alias of an Islamic type ({ALIAS}) is ISLAMIC_TYPE_UNSCOPED too (400)",
              st == 400 and "ISLAMIC_TYPE_UNSCOPED" in msg(b), f"{st} {msg(b)[:300]}")
        seg = active_payload("CODE_VALUE", "SEGMENT")
        for label, js in (("an empty list", []), ("an unknown jurisdiction", ["XX-NOWHERE"]), ("a non-list", "BH-CBB")):
            bad = copy.deepcopy(seg)
            bad["values"][0]["jurisdictions"] = js
            st, b = master("CODE_VALUE", "SEGMENT", bad, approve=False)
            check(f"[T1c] a malformed jurisdictions ({label}) is 400 on any domain (SEGMENT)", st == 400
                  and "jurisdiction" in msg(b), f"{st} {msg(b)[:300]}")
        st, b = master("CODE_VALUE", "FACILITY_TYPE", scoped)
        check("[T1c] the content file's three Islamic types scoped to BH-CBB are approved through maker-checker", st == 200,
              f"{st} {msg(b)[:300]}")
        _, in_bh, _ = codes("FACILITY_TYPE", BH)
        _, in_in, _ = codes("FACILITY_TYPE", "IN-RBI")
        _, none, facn = codes("FACILITY_TYPE")
        st_all, allsets = g("GET", "/config/api/code-values", actor=None)
        all_fac = next((s_ for s_ in allsets or [] if s_.get("domain") == "FACILITY_TYPE"), {})
        isl = {"MURABAHA", "IJARA", "MUSHARAKA"}
        check("[T1c] ?jurisdiction=BH-CBB offers the Islamic types after the shipped ones",
              isl <= set(in_bh) and in_bh[:len(fac_before)] == fac_before, str(in_bh))
        check("[T1c] IN-RBI, a request without the parameter and the all-domains read do not offer them, and the "
              "unscoped answer is the shipped list byte for byte",
              not (isl & set(in_in)) and not (isl & set(none)) and none == fac_before
              and not (isl & {v.get("code") for v in all_fac.get("values") or []})
              and H.canon(facn) == H.canon(facb), f"{in_in} / {none}")
        _, seg_after, sega = codes("SEGMENT")
        _, seg_after_p, segap = codes("SEGMENT", BH)
        check("[T1c] an unscoped domain (SEGMENT) is byte-identical with and without the parameter",
              st0 == 200 and H.canon(segb) == H.canon(segp) == H.canon(sega) == H.canon(segap), "")

        print("\n-- [T1c] a channel cannot submit an Islamic type --")
        F.seed_actor("e2e.intake.owner", "Intake owner (e2e)", ["CREDIT_OPS"])
        pol = {"intakeEnabled": True, "instantDecision": False, "principals": [CHANNEL_CLIENT], "jurisdictions": [BH],
               "requiredDocuments": [], "decisionLatencyBudgetMs": 5000, "maxDocuments": 5,
               "maxDocumentBytes": 5 * 1024 * 1024, "illustrative": True}
        st_p, b_p = master("CHANNEL_INTAKE_POLICY", "ONLINE", pol)
        env = {"source": "APPLICATION_INTAKE", "vendor": "ONLINE", "idempotencyKey": f"ISL-{F.SUF}",
               "payloadVersion": "helix.intake/1",
               "payload": {"customer": {"legalName": f"Channel Murabaha {F.SUF} W.L.L.", "legalForm": "PRIVATE_LTD",
                                        "jurisdiction": BH, "segment": "MID_CORPORATE", "sector": "STEEL",
                                        "country": "BH"},
                           "facilityType": "MURABAHA", "requestedAmount": 1_000_000, "currency": "BHD",
                           "tenorMonths": 12, "purpose": "Commodity purchase", "collateralType": "PROPERTY",
                           "collateralValue": 800_000, "secured": True, "documents": []}}
        for svc in ("origination",):
            H.call(stack.url(svc), "POST", "/api/governance/rbac/cache/invalidate", actor="config.admin")
        st, b = H.call(stack.url("origination"), "POST", "/api/intake/applications", env, actor=CHANNEL_CLIENT)
        check("[T1c] a channel's intake of MURABAHA in BH-CBB is refused: the scoped value is not in the channel's "
              "FACILITY_TYPE list (400)", st_p == 200 and st == 400 and "MURABAHA" in msg(b)
              and "FACILITY_TYPE" in msg(b), f"policy {st_p} {msg(b_p)[:200]}; {st} {msg(b)[:300]}")

        print("\n-- [T1c] an Islamic alias over a value approved unscoped before it (review e-governance-4) --")
        cv_now = active_payload("CODE_VALUE", "FACILITY_TYPE")
        with_late = copy.deepcopy(cv_now)
        with_late["values"].append({"code": ALIAS3, "label": "Bank deferred sale"})
        st, b = master("CODE_VALUE", "FACILITY_TYPE", with_late)
        check(f"[T1c] an unscoped value {ALIAS3} that no alias makes Islamic yet is approved (maker-checker)",
              st == 200, f"{st} {msg(b)[:300]}")
        reg_now = active_payload("FACILITY_TYPE_REGISTRY", "default")
        late_alias = copy.deepcopy(reg_now)
        late_alias.setdefault("aliases", {})[ALIAS3] = "MURABAHA"
        refused_both("FACILITY_TYPE_REGISTRY", "default", late_alias, reg_now, "ISLAMIC_TYPE_UNSCOPED", "T1c")
        # Defence in depth: the alias PLANTED into the active registry (past the validator, as a deployment from before
        # the fix could hold it). The unscoped readers then skip the value: it is Islamic under the live vocabulary.
        st_r, reg_rec = g("GET", "/config/api/masters/FACILITY_TYPE_REGISTRY/default", actor=None)
        set_master_payload(reg_rec["id"], late_alias)
        invalidate(stack)
        _, late_none, _ = codes("FACILITY_TYPE")
        _, late_in, _ = codes("FACILITY_TYPE", "IN-RBI")
        env2 = copy.deepcopy(env)
        env2["idempotencyKey"] = f"ISL2-{F.SUF}"
        env2["payload"]["customer"]["legalName"] = f"Channel Deferred Sale {F.SUF} W.L.L."
        env2["payload"]["facilityType"] = ALIAS3
        st_i, b_i = H.call(stack.url("origination"), "POST", "/api/intake/applications", env2, actor=CHANNEL_CLIENT)
        set_master_payload(reg_rec["id"], reg_now)
        invalidate(stack)
        check(f"[T1c] with the alias {ALIAS3} -> MURABAHA in force (planted), the unscoped value is offered nowhere: not "
              "without the parameter, not in IN-RBI", ALIAS3 not in late_none and ALIAS3 not in late_in
              and with_late["values"][0]["code"] in late_none, f"{late_none} / {late_in}")
        check("[T1c] ...and a channel's intake of it is refused: not in the channel's FACILITY_TYPE list (400)",
              st_i == 400 and ALIAS3 in msg(b_i) and "FACILITY_TYPE" in msg(b_i), f"{st_i} {msg(b_i)[:300]}")
        _, back, _ = codes("FACILITY_TYPE")
        check(f"[T1c] ...the registry restored, {ALIAS3} is a plain unscoped value again", ALIAS3 in back, str(back))
        master("CODE_VALUE", "FACILITY_TYPE", cv_now)

        print("\n-- [T1c] an authored FACILITY_TYPE list a channel may take nothing from (review e-r2-3) --")
        st_cv, cv_rec = g("GET", "/config/api/masters/CODE_VALUE/FACILITY_TYPE", actor=None)
        cv_live = copy.deepcopy((cv_rec or {}).get("payload") or {})
        _, before_plant, _ = codes("FACILITY_TYPE")

        def channel_intake(tag, ftype):
            e = copy.deepcopy(env)
            e["idempotencyKey"] = f"ISL-{tag}-{F.SUF}"
            e["payload"]["customer"]["legalName"] = f"Channel {tag} {F.SUF} W.L.L."
            e["payload"]["facilityType"] = ftype
            return H.call(stack.url("origination"), "POST", "/api/intake/applications", e, actor=CHANNEL_CLIENT)

        # PLANTED past the validator (an unscoped Islamic value is ISLAMIC_TYPE_UNSCOPED at submit and approve): a list
        # holding only MURABAHA, unscoped, which the unscoped read withholds; then a record with no values list at all.
        only_islamic = dict(copy.deepcopy(cv_live), values=[{"code": "MURABAHA", "label": "Murabaha"}])
        set_master_payload(cv_rec["id"], only_islamic)
        _, withheld_all, _ = codes("FACILITY_TYPE")
        st_t, b_t = channel_intake("EmptyConv", "TERM_LOAN")
        st_m, b_m = channel_intake("EmptyIsl", "MURABAHA")
        no_list = {k: v for k, v in copy.deepcopy(cv_live).items() if k != "values"}
        set_master_payload(cv_rec["id"], no_list)
        st_n, b_n = channel_intake("NoListIsl", "MURABAHA")
        set_master_payload(cv_rec["id"], cv_live)
        check("[T1c] setup: the FACILITY_TYPE record could be read for the plant, and the planted list offers an "
              "unscoped reader nothing", st_cv == 200 and bool(cv_live.get("values")) and withheld_all == [],
              f"{st_cv} {withheld_all}")
        check("[T1c] an authored list withheld to nothing is not 'no list': a channel's intake of a conventional type "
              "(TERM_LOAN) is refused, 400 naming the list (review e-r2-3)",
              st_t == 400 and "TERM_LOAN" in msg(b_t) and "FACILITY_TYPE" in msg(b_t)
              and "none of them" in msg(b_t), f"{st_t} {msg(b_t)[:300]}")
        check("[T1c] ...and of the withheld MURABAHA itself (400)",
              st_m == 400 and "MURABAHA" in msg(b_m) and "FACILITY_TYPE" in msg(b_m), f"{st_m} {msg(b_m)[:300]}")
        check("[T1c] with NO FACILITY_TYPE list authored (planted), a channel's intake of an Islamic type is still "
              "refused explicitly: 400, an Islamic contract (review e-r2-3)",
              st_n == 400 and "MURABAHA" in msg(b_n) and "Islamic contract" in msg(b_n), f"{st_n} {msg(b_n)[:300]}")
        _, restored, _ = codes("FACILITY_TYPE")
        check("[T1c] ...the FACILITY_TYPE record restored, the unscoped read is the list it was",
              bool(before_plant) and restored == before_plant, f"{before_plant} / {restored}")

        print("\n-- [T1b] config-service stopped (the last section) --")
        lit = F.islamic_deal("VocabLiteral")
        time.sleep(0.5)
        F.stop_service("config")
        st_v, b_v = g("GET", f"/decision/api/sharia/{ref2}", actor="credit.ops")
        st_c, b_c = convene(ref2)
        st_r, b_r = route(ref2)
        # Routing reads the DOA_MATRIX from config before the Sharia gate, so its 502 is not the vocabulary's: it only
        # shows that nothing routes with config down. The classification's strictness is the verdict / convene half.
        check("[T1b] with config stopped, the aliased deal's verdict and convene are 502 FACILITY_VOCABULARY_UNAVAILABLE "
              "(never read as conventional), and nothing routes (502)",
              st_v == 502 and "FACILITY_VOCABULARY_UNAVAILABLE" in msg(b_v) and st_c == 502
              and "FACILITY_VOCABULARY_UNAVAILABLE" in msg(b_c) and st_r == 502,
              f"{st_v} {msg(b_v)[:200]}; {st_c} {msg(b_c)[:200]}; {st_r} {msg(b_r)[:200]}")
        v = verdict(lit)
        check("[T1b] ...while a literal MURABAHA deal's verdict is still read (an Islamic literal needs no vocabulary)",
              v.get("composition") == "ISLAMIC" and v.get("status") == "NOT_CONVENED", msg(v)[:300])
    finally:
        stack.stop()


if __name__ == "__main__":
    try:
        run()
    except Exception as e:  # a setup failure is a failure, never a silent pass
        R.check(f"suite ran to the end ({type(e).__name__})", False, str(e)[:600])
    print(f"\n{R.passed} passed, {R.failed} failed")
    sys.exit(1 if R.failed else 0)
