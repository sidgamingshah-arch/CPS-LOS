#!/usr/bin/env python3
"""
Theme T, week 4 (T5): the Islamic capital treatment — an optional `islamic` block on the CAPITAL_SA pack — on a PRIVATE
stack (scripts/_islamic_fixture.py over _ai_safety_harness.Stack, OS-assigned ports), driven through its gateway.

  - the block's schema (helix-common IslamicCapitalSchema) is refused at draft (400) and again at sign-off (409);
  - signing the block moves no stored capital row: a row moves only when capital is next run;
  - a conventional deal (one facility and two) is byte-identical across the version that adds the block, and so are a
    Murabaha's figures (COUNTERPARTY: only the trace gains `islamic`);
  - an Ijara's residual value share and a Musharaka's equity RWA are recomputed here, independently, from the engine's
    own exposure, collateral and counterparty weight, on the single-facility path and the per-facility path;
  - a deal mixing Islamic and conventional facilities is 409 ISLAMIC_DEAL_MIXED (nothing saved); a block naming no
    treatment for a contract the deal holds is 409 ISLAMIC_CAPITAL_NOT_CONFIGURED; removing the block returns every
    deal to the engine's figure;
  - the rating and pricing rows of record are untouched by every capital run.

Run:  python3 scripts/e2e_islamic_capital.py        (needs the jars: mvn -DskipTests clean package)
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _ai_safety_harness as H  # noqa: E402
import _islamic_fixture as F  # noqa: E402
from _islamic_fixture import msg, g, must  # noqa: E402

R = H.Results()
FIGURE_KEYS = ("ead", "rwa", "capitalRequired", "appliedRiskWeight", "baseRiskWeight", "securedPortion",
               "unsecuredPortion", "collateralHaircut", "capitalRatio", "exposureClass")


def check(name, cond, detail=""):
    R.check(name, cond, detail)


def r2(x):
    """The engine's rounding (Math.round(v * 100) / 100), half-up at the cent."""
    from decimal import Decimal, ROUND_HALF_UP
    return float(Decimal(repr(float(x))).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def capital(ref):
    return g("POST", f"/risk/api/risk/{ref}/capital", actor="credit.ops")


def stored_capital(ref):
    return F.risk_summary(ref).get("capital") or {}


def comparable(c):
    """A capital row's figures and trace, without the row id and the pack-version stamps (which name the new pack)."""
    trace = dict(c.get("trace") or {})
    trace.pop("rulePacks", None)
    return H.canon({"figures": {k: c.get(k) for k in FIGURE_KEYS}, "trace": trace})


def rating_pricing(ref):
    rs = F.risk_summary(ref)
    rating, pricing = rs.get("rating") or {}, rs.get("pricing") or {}
    return H.canon({"rating": {k: rating.get(k) for k in ("id", "finalGrade", "pd", "lgd", "ead", "confirmed")},
                    "pricing": {k: pricing.get(k) for k in ("id", "recommendedRate", "raroc", "breakdown")}})


def capital_with(block):
    base = F.active("CAPITAL_SA")
    payload = json.loads(json.dumps(base["payload"]))
    if block is None:
        payload.pop("islamic", None)
    else:
        payload["islamic"] = block
    return base, payload


def expected_slice(treatment, exposure, secured, weight, ratio=None):
    """Independent arithmetic of one facility's RWA under the block (the brief's formulas)."""
    t = treatment["treatment"]
    if t == "COUNTERPARTY_WITH_RESIDUAL":
        share, rw = treatment["residualValueShare"], treatment["residualValueRiskWeight"]
        residual = exposure * share
        rest = exposure - residual
        sec = min(rest, secured)
        return r2((rest - sec) * weight + residual * rw), r2(sec)
    if t == "EQUITY":
        return r2(exposure * treatment["riskWeight"]), 0.0
    return None, secured


def add_facility(ref, ftype, amount, tenor=36):
    return must(*g("POST", f"/origination/api/applications/{ref}/facilities",
                   {"facilityType": ftype, "amount": amount, "currency": "BHD", "tenorMonths": tenor,
                    "purpose": "Second line"}, actor="rm.user"), f"add {ftype} facility")


def deal(tag, ftype, amount=2_000_000, second=None):
    ref = F.make_app(F.make_party(tag), ftype, amount, tenor=36)
    if second:
        add_facility(ref, second, 700_000)
    F.rate_and_capital(ref)
    return ref


def run():
    stack = F.boot("islamic-capital")
    F.bind(stack, check)
    try:
        F.setup()
        content, _, _ = F.islamic_content()
        cap = next(p for p in content["packs"] if p["type"] == "CAPITAL_SA")
        block = cap["value"]

        print("\n-- [T5] the CAPITAL_SA `islamic` block: draft validation (400) --")
        bad_blocks = (
            ("an unknown treatment", {"MURABAHA": {"treatment": "ASSET"}}),
            ("EQUITY on an Ijara", {"IJARA": {"treatment": "EQUITY", "riskWeight": 4.0}}),
            ("a residual on a Murabaha", {"MURABAHA": {"treatment": "COUNTERPARTY_WITH_RESIDUAL",
                                                       "residualValueShare": 0.1, "residualValueRiskWeight": 1.0}}),
            ("a residual share of 1", {"IJARA": {"treatment": "COUNTERPARTY_WITH_RESIDUAL", "residualValueShare": 1.0,
                                                 "residualValueRiskWeight": 1.0}}),
            ("a residual weight of 0", {"IJARA": {"treatment": "COUNTERPARTY_WITH_RESIDUAL", "residualValueShare": 0.1,
                                                  "residualValueRiskWeight": 0}}),
            ("an equity weight above 12.5", {"MUSHARAKA": {"treatment": "EQUITY", "riskWeight": 13}}),
            ("collateral named on the equity", {"MUSHARAKA": {"treatment": "EQUITY", "riskWeight": 4.0,
                                                              "collateralHaircut": 0.2}}),
            ("an unknown contract", {"SUKUK": {"treatment": "COUNTERPARTY"}}),
            ("no contract", {"illustrative": True}),
            ("a non-object block", "COUNTERPARTY"),
        )
        for label, b in bad_blocks:
            base, payload = capital_with(b)
            st, body = F.draft("CAPITAL_SA", base["code"], payload, f"e2e_islamic_capital: {label}")
            check(f"[T5] a CAPITAL_SA draft with {label} is 400, nothing drafted",
                  st == 400 and "islamic" in msg(body), f"{st} {msg(body)[:300]}")

        print("\n-- [T5] ...and the sign-off re-runs it (409) --")
        base, good = capital_with(block)
        probe = must(*F.draft("CAPITAL_SA", base["code"], good, "e2e_islamic_capital: sign-off probe"), "probe draft")
        bad = json.loads(json.dumps(good))
        bad["islamic"]["MUSHARAKA"] = {"treatment": "EQUITY", "riskWeight": 20}
        F.set_pack_payload(probe["id"], bad)
        st, body = F.sign(probe)
        check("[T5] a draft whose stored block was made malformed is refused at sign-off (409), nothing activated",
              st == 409 and "islamic" in msg(body) and F.active("CAPITAL_SA")["id"] == base["id"],
              f"{st} {msg(body)[:300]}")

        print("\n-- [T5] the deals, capitalised under the pack WITHOUT the block --")
        conv1 = deal("CapConvOne", "TERM_LOAN")
        conv2 = deal("CapConvTwo", "TERM_LOAN", second="TERM_LOAN")
        mur = deal("CapMurabaha", "MURABAHA")
        ija = deal("CapIjara", "IJARA")
        mus = deal("CapMusharaka", "MUSHARAKA")
        multi = deal("CapMulti", "MURABAHA", second="MUSHARAKA")
        ija2 = deal("CapIjaraTwo", "IJARA", second="IJARA")
        mixed = F.make_app(F.make_party("CapMixed"), "MURABAHA", 2_000_000, tenor=36)
        add_facility(mixed, "TERM_LOAN", 500_000)
        F.rate_and_capital(mixed)
        deals = (conv1, conv2, mur, ija, mus, multi, ija2, mixed)
        before = {r: stored_capital(r) for r in deals}
        priced = (conv1, mur, ija, mus)
        F.sign_islamic_packs()   # the PRICING islamic block, so the Islamic deals carry a price of record
        for r in priced:
            F.price_accept(r)
        rp_before = {r: rating_pricing(r) for r in deals}
        check("[T5] four deals (a conventional, a Murabaha, an Ijara and a Musharaka) carry a price of record before any "
              "block is signed, so the pricing half of the unchanged check below compares real rows",
              all(json.loads(rp_before[r])["pricing"]["id"] is not None for r in priced), "")
        check("[T5] with no block, every deal (Islamic, conventional and mixed) is capitalised as before (no trace.islamic)",
              all(before[r].get("rwa") is not None and "islamic" not in (before[r].get("trace") or {}) for r in deals),
              json.dumps({r: (before[r].get("trace") or {}).get("islamic") for r in deals})[:300])

        print("\n-- [T5] the block, drafted and dual-signed --")
        base, good = capital_with(block)
        d = must(*F.draft("CAPITAL_SA", base["code"], good, cap["rationale"]), "draft islamic CAPITAL_SA")
        st, b = F.sign(d)
        check("[T5] the CAPITAL_SA version with the content file's islamic block activates on the dual sign-off",
              st == 200 and (b or {}).get("active"), f"{st} {msg(b)[:300]}")
        check("[T5] signing it moves no stored capital row (a row moves only when capital is next run)",
              all(stored_capital(r) == before[r] for r in deals), "")

        print("\n-- [T5] conventional deals: byte-identical across the version that adds the block --")
        for label, r in (("one facility", conv1), ("two facilities", conv2)):
            st, c = capital(r)
            check(f"[T5] a conventional deal ({label}): figures and trace identical to its capital before the block "
                  f"(only the pack version stamp differs)",
                  st == 200 and comparable(c) == comparable(before[r]) and "islamic" not in (c.get("trace") or {})
                  and c.get("capitalPackVersion") == F.active("CAPITAL_SA")["version"], f"{st} {msg(c)[:300]}")

        print("\n-- [T5] Murabaha: COUNTERPARTY, the figures unchanged --")
        st, c = capital(mur)
        isl = (c.get("trace") or {}).get("islamic") or {}
        b0 = before[mur]
        check("[T5] a Murabaha's RWA, capital, weight and secured portion are unchanged; trace.islamic states "
              "COUNTERPARTY with RWA before == after and changed false",
              st == 200 and all(c.get(k) == b0.get(k) for k in FIGURE_KEYS)
              and isl.get("changed") is False and isl.get("contract") == "MURABAHA"
              and (isl.get("facilities") or [{}])[0].get("treatment") == "COUNTERPARTY"
              and (isl.get("facilities") or [{}])[0].get("rwaBefore") == (isl.get("facilities") or [{}])[0].get("rwaAfter")
              == b0.get("rwa"), f"{st} {msg(isl)[:300]}")
        check("[T5] trace.islamic names the pack and carries the block's illustrative flag and basis",
              isl.get("packCode") == F.active("CAPITAL_SA")["code"] and isl.get("illustrative") is True
              and "ILLUSTRATIVE" in (isl.get("basis") or "") and isl.get("deterministic") is True, msg(isl)[:200])

        print("\n-- [T5] Ijara: the residual value share at its own weight, no collateral on it (single path) --")
        st, c = capital(ija)
        b0, t0 = before[ija], before[ija].get("trace") or {}
        E, sec0, w = t0.get("exposureAfterCcf"), b0.get("securedPortion"), b0.get("appliedRiskWeight")
        exp_rwa, exp_sec = expected_slice(block["IJARA"], E, sec0, w)
        isl = (c.get("trace") or {}).get("islamic") or {}
        check(f"[T5] the Ijara RWA is recomputed independently: (E×0.9 − min(E×0.9, secured)) × w + E×0.1 × 1.0 = "
              f"{exp_rwa} (E {E}, secured {sec0}, w {w})",
              st == 200 and c.get("rwa") == exp_rwa and c.get("securedPortion") == exp_sec, f"{st} {msg(c)[:300]}")
        check("[T5] ...capital is RWA × the pack's ratio, and the single facility's applied weight is restated as "
              "RWA / unsecured",
              c.get("capitalRequired") == r2(exp_rwa * b0.get("capitalRatio"))
              and abs(c.get("appliedRiskWeight") - exp_rwa / (E - exp_sec)) < 1e-6
              and isl.get("appliedRiskWeightBefore") == w and isl.get("changed") is True, msg(c)[:300])
        check("[T5] ...the EAD, base weight and exposure class are the engine's (nothing else moved)",
              all(c.get(k) == b0.get(k) for k in ("ead", "baseRiskWeight", "exposureClass", "capitalRatio")), "")
        f0 = (isl.get("facilities") or [{}])[0]
        check("[T5] ...trace.islamic states the treatment, the residual share and weight, RWA before and after",
              f0.get("treatment") == "COUNTERPARTY_WITH_RESIDUAL" and f0.get("residualValueShare") == 0.1
              and f0.get("residualValueRiskWeight") == 1.0 and f0.get("rwaBefore") == b0.get("rwa")
              and f0.get("rwaAfter") == exp_rwa and isl.get("rwaBefore") == b0.get("rwa"), msg(f0)[:300])

        print("\n-- [T5] Musharaka: equity, EAD × 4.0 with no collateral mitigation (single path) --")
        st, c = capital(mus)
        b0, t0 = before[mus], before[mus].get("trace") or {}
        E = t0.get("exposureAfterCcf")
        exp_rwa = r2(E * block["MUSHARAKA"]["riskWeight"])
        check(f"[T5] the Musharaka RWA is E × 4.0 = {exp_rwa}, its secured portion 0 (the collateral is not recognised)",
              st == 200 and c.get("rwa") == exp_rwa and c.get("securedPortion") == 0
              and c.get("capitalRequired") == r2(exp_rwa * b0.get("capitalRatio"))
              and abs(c.get("appliedRiskWeight") - 4.0) < 1e-6 and b0.get("securedPortion") > 0,
              f"{st} rwa={c.get('rwa')} sec={c.get('securedPortion')} before sec={b0.get('securedPortion')}")

        print("\n-- [T5] the per-facility path: a Murabaha + a Musharaka, and two Ijaras --")
        for label, r in (("Murabaha + Musharaka", multi), ("two Ijara facilities", ija2)):
            st, c = capital(r)
            b0 = before[r]
            rows0 = (b0.get("trace") or {}).get("perFacility") or []
            rows1 = (c.get("trace") or {}).get("perFacility") or []
            ok = st == 200 and len(rows0) == 2 and len(rows1) == 2
            total = 0.0
            for f0, f1 in zip(rows0, rows1):
                t = block["IJARA" if f0.get("facilityType") == "IJARA" else
                          "MUSHARAKA" if f0.get("facilityType") == "MUSHARAKA" else "MURABAHA"]
                exp, exp_sec = expected_slice(t, f0.get("exposureAfterCcf"), f0.get("securedPortion"),
                                              f0.get("appliedRiskWeight"))
                exp = f0.get("rwa") if exp is None else exp
                ok = ok and f1.get("rwa") == exp and f1.get("securedPortion") == exp_sec
                total += exp
            check(f"[T5] {label}: each facility's RWA recomputed independently, the deal RWA their sum and capital "
                  f"RWA × ratio; the deal's applied weight stays the engine's",
                  ok and c.get("rwa") == r2(total) and c.get("capitalRequired") == r2(r2(total) * b0.get("capitalRatio"))
                  and c.get("appliedRiskWeight") == b0.get("appliedRiskWeight")
                  and ((c.get("trace") or {}).get("islamic") or {}).get("method") == "PER_FACILITY",
                  f"{st} {json.dumps(rows1)[:300]} total={r2(total)} got={c.get('rwa')}")

        print("\n-- [T5] a mixed deal is refused --")
        st, b = capital(mixed)
        check("[T5] a deal mixing a Murabaha and a term loan: capital is 409 ISLAMIC_DEAL_MIXED, nothing saved",
              st == 409 and "ISLAMIC_DEAL_MIXED" in msg(b) and stored_capital(mixed) == before[mixed],
              f"{st} {msg(b)[:300]}")

        print("\n-- [T5] the rating and pricing rows are untouched by every capital run --")
        check("[T5] the rating and pricing rows of every deal are byte-identical", all(
            rating_pricing(r) == rp_before[r] for r in deals), "")

        print("\n-- [T5] a block naming no treatment for a contract the deal holds --")
        base, part = capital_with({"MURABAHA": {"treatment": "COUNTERPARTY"}, "illustrative": True})
        d = must(*F.draft("CAPITAL_SA", base["code"], part, "e2e_islamic_capital: Murabaha only"), "draft partial")
        must(*F.sign(d), "sign partial")
        mus_stored = stored_capital(mus)
        st, b = capital(mus)
        check("[T5] a Musharaka under a block naming only MURABAHA: 409 ISLAMIC_CAPITAL_NOT_CONFIGURED, nothing saved",
              st == 409 and "ISLAMIC_CAPITAL_NOT_CONFIGURED" in msg(b) and stored_capital(mus) == mus_stored,
              f"{st} {msg(b)[:300]}")
        st, c = capital(mur)
        check("[T5] ...a Murabaha still capitalises (its contract is named)", st == 200
              and all(c.get(k) == before[mur].get(k) for k in FIGURE_KEYS), f"{st} {msg(c)[:200]}")

        print("\n-- [T5] removing the block returns every deal to the engine's figure --")
        base, none = capital_with(None)
        d = must(*F.draft("CAPITAL_SA", base["code"], none, "e2e_islamic_capital: block removed"), "draft no block")
        must(*F.sign(d), "sign no block")
        for label, r in (("Ijara", ija), ("Musharaka", mus), ("Murabaha + Musharaka", multi), ("mixed", mixed)):
            st, c = capital(r)
            check(f"[T5] with no block, the {label} deal's capital is the engine's figure again (identical to before "
                  f"the block, no trace.islamic)",
                  st == 200 and comparable(c) == comparable(before[r]), f"{st} {msg(c)[:200]}")
    finally:
        stack.stop()


if __name__ == "__main__":
    try:
        run()
    except Exception as e:  # a setup failure is a failure, never a silent pass
        R.check(f"suite ran to the end ({type(e).__name__})", False, str(e)[:600])
    print(f"\n{R.passed} passed, {R.failed} failed")
    sys.exit(1 if R.failed else 0)
