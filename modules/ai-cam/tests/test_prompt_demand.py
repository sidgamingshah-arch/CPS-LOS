"""Which section prompt somebody should write next, and the evidence for it.

The dashboard already reports that a section is rewritten by hand on most memos
and calls it the strongest available evidence that its PROMPT is weak. That is
where an administrator's trail went cold: the finding names the failing prompt
and says nothing about what the analysts who rewrote its output were reaching
for, so the next step was to open the prompt, read wording that looks reasonable,
and guess.

Two signals were already being recorded and read by NOTHING: the prompt-lookup
ladder each run walked (`selected.considered` — the more specific keys looked for
first and not found), and the instructions analysts gave the assistant.

What is pinned here:

  * demand is counted from the ladder, once per RUN, and the key that SERVED is
    never counted as unmet demand;
  * a narrower key never outranks a key that generalises it, because the ladder
    tries the narrow one first and it therefore cannot have more demand — the
    coarser proposal absorbs it and says what it absorbed;
  * a variant authored SINCE the runs that wanted it drops off;
  * fixed-format sections stay out of the hand-rewrite signal, or the
    recommendation section tops this list permanently by design;
  * a cluster's label and examples are DRAWN FROM the requests and never
    composed — the governance boundary this whole surface rests on;
  * a signal that could not be measured is named, never silently dropped;
  * the corpus endpoint carries no memo content, and the analyst's instruction is
    capped;
  * the catalogue is fetched from a URL SEGMENT master-config actually serves,
    which is the one mistake here that fails OPEN and so cannot be caught by
    reading the payload.

See docs/adr/0030-evidence-about-a-prompt-is-not-a-prompt.md.
"""
from __future__ import annotations

import pathlib

import pytest
from fastapi.testclient import TestClient

import cam.services.orchestration.main as orch_main
import cam.services.output.main as output_main
from cam.services.master_config.models import MTYPES
from cam.services.orchestration import promptdemand as pd
from cam.services.output import lifecycle
from tests.conftest import make_user_headers

UI = pathlib.Path(__file__).resolve().parents[1] / "frontend" / "src"


def ladder(section_code: str, *keys: str) -> dict:
    return {"section_code": section_code, "considered": list(keys)}


def run(run_id: str, *entries: dict) -> dict:
    return {"run_id": run_id, "considered": list(entries)}


def instr(text: str, section_code: str = "p2_fa", status: str = "accepted", **kw) -> dict:
    return {"section_code": section_code, "status": status, "instruction": text, **kw}


# --------------------------------------------------------------------- terms

def test_a_term_is_a_word_that_says_what_was_asked_for():
    """Stopwords, numbers and fragments carry no signal about WHAT was wanted.

    The verbs an instruction turns on — shorten, add, soften — are the whole
    point, so they must survive; a borrower's leverage ratio must not, or two
    requests that share nothing but a coincidence of arithmetic would group.
    """
    terms = pd._terms("Please add a peer comparison against the 2.43x sector median")
    assert "add" in terms and "peer" in terms and "comparison" in terms
    assert "please" not in terms          # stopword
    assert "against" not in terms         # preposition — added after it reached a label
    assert "the" not in terms and "a" not in terms
    assert not any(c.isdigit() for t in terms for c in t)


def test_an_instruction_with_no_significant_words_groups_with_nothing():
    """0.0, not 1.0 and not a ZeroDivisionError. Two empty term sets are not
    identical requests; they are two requests that said nothing to group on."""
    assert pd._jaccard(frozenset(), frozenset()) == 0.0
    assert pd._jaccard(frozenset({"add"}), frozenset()) == 0.0


def test_a_term_common_to_most_of_a_section_is_not_grouped_on():
    """Every request on the financial-analysis section says "financial", which
    raises the overlap of every pair equally and pushes unrelated requests over
    the threshold. Ordinary document-frequency filtering, per section."""
    corpora = [pd._terms(f"financial {w}") for w in
               ("liquidity", "leverage", "covenant", "peers", "tenor", "margin")]
    assert "financial" in pd._discriminating(corpora)
    assert "liquidity" not in pd._discriminating(corpora)


def test_below_a_real_corpus_a_common_term_is_the_signal_not_noise():
    """With four requests, a term in three of them is far more likely to be what
    they are all asking for than a constant worth dropping."""
    corpora = [pd._terms("financial covenant"), pd._terms("financial covenant"),
               pd._terms("financial covenant")]
    assert pd._discriminating(corpora) == frozenset()


# ------------------------------------------------------------------ clusters

def test_requests_that_ask_for_the_same_thing_group_and_others_do_not():
    rows = [instr("Add a peer comparison on leverage"),
            instr("add peer comparison for leverage"),
            instr("Please add a peer comparison of leverage"),
            instr("Shorten the liquidity paragraph, it repeats the table")]
    clusters = pd.cluster_requests(rows)
    assert len(clusters) == 1, "the lone liquidity request is not a recurring one"
    assert clusters[0]["requests"] == 3
    assert "peer" in clusters[0]["label"]


def test_a_group_below_the_threshold_is_not_a_recurring_request():
    rows = [instr("Add a peer comparison on leverage"),
            instr("add peer comparison for leverage")]
    assert pd.cluster_requests(rows) == []
    assert pd.MIN_CLUSTER == 3


def test_a_cluster_is_described_by_its_members_and_never_composed():
    """The governance boundary the whole surface rests on.

    Nothing this module emits may be model-written or paraphrased, because a
    prompt is a versioned master under maker-checker and text derived from
    analyst instructions and fed back into one is unapproved instruction on a
    round trip. So: every word of a label appears in a member, and every example
    is byte-identical to an input. If either stops holding, something on this
    surface started writing rather than reporting.
    """
    rows = [instr("Add a peer comparison on leverage and coverage"),
            instr("add peer comparison for leverage"),
            instr("Please add a peer comparison of leverage")]
    cluster = pd.cluster_requests(rows)[0]
    member_words = {w for r in rows for w in pd._terms(r["instruction"])}
    assert set(cluster["label"]) <= member_words
    assert set(cluster["examples"]) <= {r["instruction"] for r in rows}


def test_a_label_is_ordered_by_how_many_members_use_the_term():
    """Stable across renders, so the same cluster reads the same way twice."""
    rows = [instr("add peer comparison leverage"),
            instr("add peer comparison"),
            instr("add peer comparison")]
    label = pd.cluster_requests(rows)[0]["label"]
    assert label[0] in ("add", "comparison", "peer")
    assert "leverage" not in label, "one member of three is below half"


def test_a_recurring_request_that_broke_arithmetic_is_marked_not_hidden():
    """An author about to enshrine a request should see that its revisions
    contradicted their own printed totals. Filtering those out would hide the
    reason not to."""
    rows = [instr("Add a peer comparison on leverage", arithmetic=1),
            instr("add peer comparison for leverage", arithmetic=2),
            instr("Please add a peer comparison of leverage",
                  introduced_untraceable=3)]
    cluster = pd.cluster_requests(rows)[0]
    assert cluster["requests"] == 3
    assert cluster["with_arithmetic_findings"] == 2
    assert cluster["with_untraced_figures"] == 1


# -------------------------------------------------------------------- demand

def test_the_key_that_served_is_not_counted_as_unmet_demand():
    """`_select_prompt` appends a candidate then tests it, so the LAST rung is
    the one that served. Counting it would report every run as wanting a prompt
    it was given."""
    demand = pd.variant_demand([run("r1", ladder("p2_fa", "p2_fa__steel__any", "p2_fa"))])
    assert set(demand) == {"p2_fa__steel__any"}


def test_a_multi_party_file_is_one_transaction_not_several():
    """The same section is resolved again for each further industry on the file,
    so the same missing key appears several times in one run."""
    demand = pd.variant_demand([run(
        "r1",
        ladder("p2_fa", "p2_fa__steel__any", "p2_fa"),
        ladder("p2_fa", "p2_fa__steel__any", "p2_fa"),
        ladder("p2_fa", "p2_fa__steel__any", "p2_fa"))])
    assert demand["p2_fa__steel__any"]["runs"] == 1


def test_an_auto_generated_section_has_no_prompt_to_want():
    """`_gaps` and `_deviations` are written by the pipeline and refused by every
    edit path, so a proposal about them is one nobody could act on."""
    demand = pd.variant_demand([run("r1", ladder("_gaps", "_gaps__steel__any", "_gaps"))])
    assert demand == {}


def test_a_narrower_key_never_outranks_the_key_that_generalises_it():
    """The ladder tries the most specific key FIRST, so every run that looked for
    `__steel__term_loan` also looked for `__steel__any` a rung later. Proposing
    both is a worklist with a duplicate in it whose choice the numbers cannot
    settle — so the coarser one stands, and reports what it absorbed."""
    runs = [run(f"r{i}", ladder(
        "p2_fa", "p2_fa__steel__term_loan", "p2_fa__steel__any", "p2_fa"))
        for i in range(5)]
    kept, absorbed = pd.undominated(pd.variant_demand(runs))
    assert set(kept) == {"p2_fa__steel__any"}
    assert absorbed["p2_fa__steel__any"] == [{"key": "p2_fa__steel__term_loan", "runs": 5}]


def test_domination_is_containment_and_not_how_many_axes_a_key_carries():
    """A one-axis key does not dominate a two-axis key it has nothing to do with.

    `p2_fa__cement__any` carries fewer axes than `p2_fa__steel__term_loan`, and
    on an axis COUNT it would suppress it. It must not: a cement prompt does not
    serve a steel term loan, and the demand for the steel wording would vanish
    with nothing left on the worklist to answer it. Containment is the relation
    that means "authoring this one serves those runs too"; axis count only looks
    like it.
    """
    runs = ([run(f"steel{i}", ladder("p2_fa", "p2_fa__steel__term_loan", "p2_fa"))
             for i in range(4)]
            + [run(f"cement{i}", ladder("p2_fa", "p2_fa__cement__any", "p2_fa"))
               for i in range(9)])
    kept, absorbed = pd.undominated(pd.variant_demand(runs))
    assert set(kept) == {"p2_fa__steel__term_loan", "p2_fa__cement__any"}
    assert absorbed == {}


def test_a_variant_of_another_section_never_dominates_this_one():
    """Axis sets do not carry the section code.

    `p9_other__steel__any` carries {industry: steel}, which IS a strict subset of
    `p2_fa__steel__term_loan`'s {industry: steel, product: term_loan}. So without
    the section filter, a busy steel variant of an unrelated section suppresses
    this section's proposal and the demand for it disappears — from a comparison
    that was never about the same document.
    """
    runs = ([run(f"a{i}", ladder("p2_fa", "p2_fa__steel__term_loan", "p2_fa"))
             for i in range(4)]
            + [run(f"b{i}", ladder("p9_other", "p9_other__steel__any", "p9_other"))
               for i in range(20)])
    kept, _ = pd.undominated(pd.variant_demand(runs))
    assert set(kept) == {"p2_fa__steel__term_loan", "p9_other__steel__any"}


def test_a_request_matching_any_member_joins_the_cluster():
    """Single-link, and this is the case that makes it matter.

    Three requests forming a CHAIN: the first and second overlap 0.50, the second
    and third 0.40, the first and third only 0.17. Compared against every member,
    all three are one recurring request — which is what they are, since each asks
    for a peer comparison of leverage.

    Compared only against a cluster's FIRST member, the third fails, forms a
    singleton, and dies below MIN_CLUSTER: the recurring request disappears, and
    whether it does depends on which of the three happened to arrive first. That
    is not a rule about the requests.
    """
    a, b, c = ("add peer comparison", "peer comparison leverage",
               "comparison leverage sector median")
    terms = [pd._terms(x) for x in (a, b, c)]
    assert pd._jaccard(terms[0], terms[1]) >= pd.CLUSTER_SIMILARITY
    assert pd._jaccard(terms[1], terms[2]) >= pd.CLUSTER_SIMILARITY
    # ...and the ends of the chain do NOT match each other
    assert pd._jaccard(terms[0], terms[2]) < pd.CLUSTER_SIMILARITY

    clusters = pd.cluster_requests([instr(a), instr(b), instr(c)])
    assert len(clusters) == 1 and clusters[0]["requests"] == 3


def test_a_domain_constant_does_not_manufacture_a_recurring_request():
    """The filter earning its keep, end to end.

    Eight requests on the financial-analysis section, all of which say
    "financial". Three of them also say "statement" and ask for three DIFFERENT
    things. On unfiltered terms those three score 0.5 against each other — over
    the threshold purely on two words every request in the section shares — and a
    cluster appears labelled `financial statement` that nobody asked for. With
    "financial" dropped they score 0.33 and stay apart, which is correct: they
    are three unrelated requests.

    This is the failure this filter exists to prevent, and it is the kind that
    does damage: a false cluster reads as evidence, and the prompt gets revised
    towards a request that was never made.
    """
    rows = [instr(t) for t in (
        "financial statement liquidity",
        "financial statement leverage",
        "financial statement coverage",
        "financial tenor", "financial margin", "financial covenant",
        "financial guarantor", "financial collateral")]
    assert pd._discriminating([pd._terms(r["instruction"]) for r in rows]) == frozenset(
        {"financial"})
    assert pd.cluster_requests(rows) == []


def test_requests_sharing_no_significant_words_are_not_a_recurring_request():
    """Three requests that say nothing groupable are three unrelated requests.

    Enforced by `_jaccard` returning 0.0 for an empty term set — such a request
    scores 0.0 against everything, including another empty one, so it can neither
    join a cluster nor be joined in one.
    """
    assert pd.cluster_requests([instr("please do it"), instr("do this now"),
                                instr("can you")]) == []


def test_two_keys_that_do_not_generalise_each_other_both_stand():
    """`__steel__any` and `__any__term_loan` each carry one axis and neither
    contains the other. Choosing between them is a credit-policy judgement, not
    an arithmetic one."""
    runs = [run(f"r{i}", ladder("p2_fa", "p2_fa__steel__any",
                                "p2_fa__any__term_loan", "p2_fa"))
            for i in range(5)]
    kept, _ = pd.undominated(pd.variant_demand(runs))
    assert set(kept) == {"p2_fa__steel__any", "p2_fa__any__term_loan"}


# ----------------------------------------------------------------- summarise

def redrafted(section_code, run_ids, rewriter="analyst1"):
    """The per-run redraft facts the output service now emits (ADR-0031)."""
    return [{"run_id": r, "cam_id": f"c{r}", "section_code": section_code,
             "kind": "narrative", "rewriters": [rewriter]} for r in run_ids]


LIFECYCLE = {
    "by_section_code": [
        {"section_code": "p2_fa", "kind": "narrative", "cams": 10,
         "head_written_by_hand": 8, "hand_written_share": 0.8},
        {"section_code": "p1_recommendation", "kind": "fixed_format", "cams": 10,
         "head_written_by_hand": 10, "hand_written_share": 1.0},
    ],
    "redrafts": (redrafted("p2_fa", [f"r{i}" for i in range(8)])
                 + redrafted("p1_recommendation", [f"r{i}" for i in range(10)])),
    "redrafts_truncated": False,
}


def test_a_fixed_format_section_produces_no_redraft_observation():
    """Its prompt instructs it to write `[not provided]` rather than invent a
    figure, so an analyst typing a real risk rating by hand is the system
    working. Reporting it — even as an observation — puts the recommendation
    section on this screen permanently at 100%, saying nothing."""
    out = pd.summarise([], lifecycle=LIFECYCLE, instructions=[], prompt_keys=set())
    assert [p["section_code"] for p in out["proposals"]] == ["p2_fa"]
    assert all(o["kind"] != pd.REDRAFT for p in out["proposals"]
               for o in p["observations"] if p["section_code"] == "p1_recommendation")


def test_demand_below_the_threshold_is_not_a_proposal():
    runs = [run(f"r{i}", ladder("p2_fa", "p2_fa__steel__any", "p2_fa"))
            for i in range(pd.MIN_RUNS_FOR_DEMAND - 1)]
    out = pd.summarise(runs, lifecycle={"by_section_code": []},
                       instructions=[], prompt_keys={"p2_fa"})
    assert out["proposals"] == []


def test_a_variant_authored_since_those_runs_drops_off():
    """Demand is historical and authoring is not. A worklist that still lists
    finished work is a worklist an administrator learns to distrust."""
    runs = [run(f"r{i}", ladder("p2_fa", "p2_fa__steel__any", "p2_fa"))
            for i in range(5)]
    keys = {"p2_fa", "p2_fa__steel__any"}
    out = pd.summarise(runs, lifecycle={"by_section_code": []},
                       instructions=[], prompt_keys=keys)
    assert out["proposals"] == []


def test_an_authored_coarse_key_does_not_suppress_the_narrow_one_still_missing():
    """Domination is decided AFTER the catalogue filter. Deciding it before would
    let a variant the bank has already written hide the narrower one it did
    not — the demand would vanish with nothing to act on."""
    runs = [run(f"r{i}", ladder("p2_fa", "p2_fa__steel__term_loan",
                                "p2_fa__steel__any", "p2_fa"))
            for i in range(5)]
    out = pd.summarise(runs, lifecycle={"by_section_code": []}, instructions=[],
                       prompt_keys={"p2_fa", "p2_fa__steel__any"})
    assert [p["key"] for p in out["proposals"]] == ["p2_fa__steel__term_loan"]


def test_corroboration_outranks_magnitude_and_then_magnitude_orders():
    """Both halves of the ranking rule, on one input.

    `p2_fa__steel__any` and `p9_other__steel__any` carry the SAME 40 runs of
    demand. The first also carries a recurring request, so two agreeing
    measurements beat one big number and it leads — that is corroboration
    winning.

    Below it, two proposals with ONE signal each: the other variant's 40 runs of
    demand, and the base prompt's single recurring request with no demand at all.
    There the tuple falls through to magnitude and the 40 runs win. Corroboration
    outranks magnitude; it does not abolish it.
    """
    runs = [run(f"r{i}", ladder("p2_fa", "p2_fa__steel__any", "p2_fa"),
                ladder("p9_other", "p9_other__steel__any", "p9_other"))
            for i in range(40)]
    out = pd.summarise(runs, lifecycle=None, instructions=[
        instr("Add a peer comparison on leverage"),
        instr("add peer comparison for leverage"),
        instr("Please add a peer comparison of leverage")],
        prompt_keys={"p2_fa", "p9_other"})
    assert [(p["key"], len(p["signals"]), p["demand_runs"]) for p in out["proposals"]] == [
        # two signals agree — it leads whatever the magnitudes are
        ("p2_fa__steel__any", 2, 40),
        # one signal each, so demand breaks the tie
        ("p9_other__steel__any", 1, 40),
        ("p2_fa", 1, 0),
    ]


def test_a_redraft_observation_never_changes_the_order(monkeypatch):
    """The load-bearing consequence of ADR-0031.

    Two keys with identical signals, one of which carries a redraft observation
    at 100%. The order must be the tie-break on key alone — if an observation
    could promote a proposal, the discarded claim ("this prompt is weak because
    people rewrite it") would be back, expressed as a position in a list.
    """
    runs = [run(f"r{i}", ladder("aaa", "aaa__steel__any", "aaa"),
                ladder("zzz", "zzz__steel__any", "zzz")) for i in range(5)]
    lc = {"by_section_code": [
              {"section_code": "zzz", "kind": "narrative", "cams": 10,
               "head_written_by_hand": 10, "hand_written_share": 1.0}],
          "redrafts": redrafted("zzz", [f"r{i}" for i in range(10)]),
          "redrafts_truncated": False}
    out = pd.summarise(runs, lifecycle=lc, instructions=[],
                       prompt_keys={"aaa", "zzz"})
    variants = [p["key"] for p in out["proposals"] if not p["exists"]]
    assert variants == ["aaa__steel__any", "zzz__steel__any"], (
        "an observation must not promote a proposal")
    # ...and it IS being reported, so this is not passing on an empty observation
    zzz = next(p for p in out["proposals"] if p["key"] == "zzz")
    assert [o["kind"] for o in zzz["observations"]] == [pd.REDRAFT]
    assert zzz["observations"][0]["unexplained"] == 10


def test_a_signal_that_could_not_be_measured_is_named():
    """Two of the three cross a service boundary. A surface that quietly falls
    back to one looks exactly like a platform whose prompts are fine."""
    out = pd.summarise([], lifecycle=None, lifecycle_error="HTTP 503",
                       instructions=None, instructions_error="ConnectError",
                       prompt_keys=None, prompt_keys_error="ConnectError")
    named = {n["signal"] for n in out["not_assessed"]}
    assert named == {pd.UNAUTHORED, pd.RECURRING, pd.REDRAFT}
    assert any("HTTP 503" in n["reason"] for n in out["not_assessed"])


def test_every_threshold_is_printed_in_the_basis_of_the_signal_it_governs():
    """A threshold a reader cannot see is an opinion presented as arithmetic."""
    runs = [run(f"r{i}", ladder("p2_fa", "p2_fa__steel__any", "p2_fa"))
            for i in range(5)]
    out = pd.summarise(runs, lifecycle=LIFECYCLE, instructions=[
        instr("Add a peer comparison on leverage"),
        instr("add peer comparison for leverage"),
        instr("Please add a peer comparison of leverage")],
        prompt_keys={"p2_fa"})
    basis = " ".join(s["basis"] for p in out["proposals"] for s in p["signals"])
    assert f"{pd.MIN_RUNS_FOR_DEMAND}+ runs" in basis
    assert f"{pd.MIN_CLUSTER}+ requests" in basis

    # The observation has a basis too, and it states that it has NO threshold —
    # because it is reported rather than triggered. A threshold there would be a
    # decision about when the number means something, which is the decision
    # ADR-0031 says the platform is not entitled to make.
    obs = " ".join(o["basis"] for p in out["proposals"] for o in p["observations"])
    assert "no threshold" in obs
    assert "reported, not triggered" in obs


def test_the_section_level_evidence_says_it_is_measured_per_section_code():
    """It attaches to every key serving the section — the base and a variant of
    it alike — so the basis must never read as being about one key."""
    runs = [run(f"r{i}", ladder("p2_fa", "p2_fa__steel__any", "p2_fa"))
            for i in range(5)]
    out = pd.summarise(runs, lifecycle=LIFECYCLE, instructions=[], prompt_keys={"p2_fa"})
    obs = next(o for p in out["proposals"] for o in p["observations"]
               if o["kind"] == pd.REDRAFT)
    assert "section CODE" in obs["basis"]


# -------------------------------------------------------- the corpus endpoint

def test_the_request_corpus_carries_no_memo_content():
    """`proposed_content`, `diff` and every block's text are the memo. None is
    selected, so no caller can reach them by widening a parameter."""
    row = lifecycle.instruction_row({
        "section_code": "p2_fa", "fixed_format": False, "status": "accepted",
        "instruction": "  Add a peer comparison  ", "created_at": None,
        "decided_at": None,
        "verification": {"arithmetic": ["Total 90 != 40 + 30"],
                         "introduced_untraceable": ["2.43x", "1.9x"],
                         "structure": {"violations": ["row 'EBITDA' missing"]}}})
    assert row["instruction"] == "Add a peer comparison"
    assert row["arithmetic"] == 1 and row["introduced_untraceable"] == 2
    # the STRINGS quote the memo — only the counts leave
    assert "Total 90" not in repr(row) and "EBITDA" not in repr(row)
    assert "proposed_content" not in row and "diff" not in row
    assert "block_review" not in row and "verification" not in row


def test_an_instruction_is_capped_because_a_pasted_section_is_content():
    long = "x" * (lifecycle.MAX_INSTRUCTION + 500)
    row = lifecycle.instruction_row({"section_code": "p2_fa", "status": "accepted",
                                     "instruction": long})
    assert len(row["instruction"]) == lifecycle.MAX_INSTRUCTION


def test_the_corpus_endpoint_answers_and_names_its_scope():
    with TestClient(output_main.app) as client:
        resp = client.get("/api/cams/revision-instructions?days=30",
                          headers=make_user_headers("admin1", ["business_admin"]))
    assert resp.status_code == 200
    body = resp.json()
    assert body["scope"] == "all" and body["window_days"] == 30
    assert isinstance(body["instructions"], list)
    assert body["truncated"] is False


def test_an_analyst_reads_only_their_own_requests():
    with TestClient(output_main.app) as client:
        resp = client.get("/api/cams/revision-instructions",
                          headers=make_user_headers("analyst1", ["analyst"]))
    assert resp.status_code == 200
    assert resp.json()["scope"] == "own"


# ---------------------------------------------------------- the demand endpoint

def test_the_demand_endpoint_answers_and_degrades_honestly(monkeypatch):
    """With every cross-service call failing, the endpoint still answers and says
    which signals it could not measure."""
    monkeypatch.setattr(orch_main, "fetch_memo_lifecycle",
                        lambda days, auth: (None, "HTTP 503"))
    monkeypatch.setattr(orch_main, "fetch_revision_instructions",
                        lambda days, auth: (None, "HTTP 503"))
    monkeypatch.setattr(orch_main, "fetch_prompt_keys",
                        lambda: (None, "ConnectError"))
    with TestClient(orch_main.app) as client:
        resp = client.get("/api/analytics/prompt-demand?days=30",
                          headers=make_user_headers("admin1", ["business_admin"]))
    assert resp.status_code == 200
    body = resp.json()
    assert {n["signal"] for n in body["not_assessed"]} == {
        pd.UNAUTHORED, pd.RECURRING, pd.REDRAFT}


def test_the_demand_window_is_bounded():
    with TestClient(orch_main.app) as client:
        headers = make_user_headers("admin1", ["business_admin"])
        assert client.get("/api/analytics/prompt-demand?days=0",
                          headers=headers).status_code == 422
        assert client.get("/api/analytics/prompt-demand?days=4000",
                          headers=headers).status_code == 422


def test_the_prompt_catalogue_is_fetched_from_a_segment_master_config_serves():
    """The one mistake here that fails OPEN.

    master-config maps URL SEGMENT -> mtype (`{"prompts": "prompt", ...}`), so
    `/api/masters/prompt` 404s. `fetch_prompt_keys` swallows that and reports
    "the catalogue could not be read" — which means the payload looks like a
    service being down rather than like a bug, and no assertion about the
    response would catch it. So the segment is pinned against that map.
    """
    asked: list[str] = []

    def _get(path: str, what: str):
        asked.append(path)
        return [{"key": "p2_fa"}]

    from cam.services.orchestration import resolver
    original = resolver._get
    resolver._get = _get
    try:
        keys, why = orch_main.fetch_prompt_keys()
    finally:
        resolver._get = original

    assert keys == {"p2_fa"} and why == ""
    segment = asked[0].removeprefix("/api/masters/").split("?")[0]
    assert segment in MTYPES, (
        f"'{segment}' is not a master-type URL segment master-config serves; "
        f"it maps {sorted(MTYPES)} -> mtypes")
    assert MTYPES[segment] == "prompt"


# ------------------------------------------------------------------ front end

@pytest.fixture(scope="module")
def panel() -> str:
    return (UI / "pages" / "masters" / "SuggestedRevisions.tsx").read_text()


def test_the_panel_is_reachable_from_the_prompts_workbench(panel):
    workbench = (UI / "pages" / "masters" / "MastersPage.tsx").read_text()
    assert "SuggestedRevisions" in workbench
    assert "'suggested'" in workbench
    assert panel


def test_a_draft_starts_from_the_published_base_never_the_latest(panel):
    """The latest version may be a draft or an in-review proposal. Specialising
    an unapproved wording would put text into a new master that no checker has
    passed — and it would do it under maker-checker's own affordance."""
    assert "published_version" in panel
    assert "versions/${detail.published_version}" in panel
    assert "no published version to specialise" in panel


def test_the_panel_offers_a_draft_and_never_a_publish(panel):
    """Nothing on this surface may reach a memo. The action is a draft v1, and
    the existing gates take it from there."""
    assert "mode=\"create\"" in panel
    for forbidden in ("/approve", "/submit", "'publish'"):
        assert forbidden not in panel, f"{forbidden} must not be reachable from here"


# ------------------------------------------------ the redraft OBSERVATION
#
# ADR-0031. A section whose signed text is not the model's draft is a measurement
# with several possible causes; the platform can rule out two of them from facts
# on the run and cannot rule out the rest. So it is reported as a subtraction a
# reader can check, with the readings the remainder is consistent with — and it
# never ranks anything.

def confounded(section_code, *, gap=False, offline=False, declared=("annual_report",)):
    """One run's worth of the facts `section_confounds` joins."""
    return {"gaps": ["annual_report"] if gap else [],
            "evidence": {section_code: list(declared)},
            "offline": {section_code: True} if offline else {}}


def redraft_case(section_code, *, memos, redraft_runs, gap_runs=(), offline_runs=(),
                 rewriters=None):
    """A section over `memos` memos, of which `redraft_runs` were redrafted."""
    runs = []
    for i in range(memos):
        rid = f"r{i}"
        runs.append({"run_id": rid,
                     "considered": [{"section_code": section_code,
                                     "considered": [f"{section_code}__steel__any",
                                                    section_code]}],
                     **confounded(section_code, gap=rid in gap_runs,
                                  offline=rid in offline_runs)})
    lc = {"by_section_code": [
              {"section_code": section_code, "kind": "narrative", "cams": memos,
               "head_written_by_hand": len(redraft_runs)}],
          "redrafts": [{"run_id": r, "section_code": section_code, "kind": "narrative",
                        "rewriters": [(rewriters or {}).get(r, f"analyst{n}")]}
                       for n, r in enumerate(redraft_runs)],
          "redrafts_truncated": False}
    out = pd.summarise(runs, lifecycle=lc, instructions=[], prompt_keys={section_code})
    return next(o for p in out["proposals"] for o in p["observations"]
                if o["kind"] == pd.REDRAFT)


def test_a_section_drafted_without_its_own_evidence_explains_its_redraft():
    """The biggest confound, and the one the platform is best placed to rule out.

    Every prompt declares the doc types it reads and `Run.gaps` records the
    required ones absent from the pack. Where they intersect, the prompt wrote
    `[not provided]` as instructed and the analyst typed the real figures — the
    platform working as designed. Counting that as a wording defect sends an
    administrator to rewrite a prompt that did the right thing.
    """
    obs = redraft_case("p1_financials_at_a_glance", memos=12,
                       redraft_runs=[f"r{i}" for i in range(9)],
                       gap_runs={f"r{i}" for i in range(5)},
                       offline_runs={"r5", "r6"})
    assert obs["memos"] == 12 and obs["redrafted"] == 9
    assert obs["explained"] == [{"cause": pd.MISSING_EVIDENCE, "memos": 5},
                                {"cause": pd.DRAFTED_OFFLINE, "memos": 2}]
    assert obs["unexplained"] == 2


def test_the_subtraction_always_adds_back_to_the_total():
    """A redraft with TWO causes is attributed to one of them.

    Counting it under both would make the explained figures sum past the
    redrafted total, and a breakdown whose arithmetic does not close is one a
    reader will correctly stop trusting.
    """
    obs = redraft_case("p2_fa", memos=6, redraft_runs=[f"r{i}" for i in range(4)],
                       gap_runs={"r0", "r1"}, offline_runs={"r0", "r1", "r2"})
    assert sum(e["memos"] for e in obs["explained"]) + obs["unexplained"] == obs["redrafted"]
    # r0 and r1 carry both causes and are attributed to the more informative one
    assert obs["explained"][0] == {"cause": pd.MISSING_EVIDENCE, "memos": 2}
    assert pd.CAUSES[0] == pd.MISSING_EVIDENCE


def test_one_person_rewriting_all_of_them_is_reported_as_a_style_question():
    """The one cause the platform CAN separate from a wording defect.

    The same confound that makes a per-analyst style profile hard to justify,
    seen from the other side: if one person accounts for every unexplained
    redraft, the number is about them and not about what the bank published.
    """
    obs = redraft_case("p2_fa", memos=10, redraft_runs=[f"r{i}" for i in range(7)],
                       rewriters={f"r{i}": "analyst2" for i in range(7)})
    assert obs["unexplained"] == 7 and obs["unexplained_rewriters"] == 1
    assert len(obs["readings"]) == 1
    assert "that person's style" in obs["readings"][0]
    assert not any("wording" in r for r in obs["readings"][1:])


def test_an_unexplained_remainder_names_BOTH_readings_and_neither_wins():
    """What the user's objection actually requires: the platform states the two
    things the remainder is consistent with and does not choose between them."""
    obs = redraft_case("p2_fa", memos=11, redraft_runs=[f"r{i}" for i in range(8)],
                       rewriters={f"r{i}": f"a{i % 4}" for i in range(8)})
    assert obs["unexplained"] == 8 and obs["unexplained_rewriters"] == 4
    assert len(obs["readings"]) == 2
    joined = " ".join(obs["readings"])
    assert "wording" in joined and "judgement" in joined


def test_a_fully_explained_redraft_says_so_rather_than_going_quiet():
    """Every redraft accounted for. The observation stays and states it — a
    section that vanishes reads as a section nobody measured."""
    obs = redraft_case("p2_fa", memos=8, redraft_runs=[f"r{i}" for i in range(6)],
                       gap_runs={f"r{i}" for i in range(6)})
    assert obs["unexplained"] == 0
    assert obs["readings"] == ["every redraft here has an explanation that is not "
                               "the prompt"]


def test_a_share_over_too_few_memos_says_it_is_not_meaningful():
    """Three of five is 60% and is also three memos."""
    assert redraft_case("p2_fa", memos=4, redraft_runs=["r0", "r1", "r2"]
                        )["share_is_meaningful"] is False
    assert redraft_case("p2_fa", memos=9, redraft_runs=["r0", "r1", "r2"]
                        )["share_is_meaningful"] is True


def test_a_capped_redraft_list_degrades_the_attribution_and_not_the_rate():
    """The rate comes from the aggregate's own exact tally; the explanations come
    from the per-run list. Where that list is short, the explanations are a FLOOR
    and this says so — rather than reporting a smaller redraft count."""
    lc = {"by_section_code": [{"section_code": "p2_fa", "kind": "narrative",
                               "cams": 40, "head_written_by_hand": 30}],
          "redrafts": redrafted("p2_fa", ["r0", "r1"])}
    out = pd.summarise([], lifecycle=lc, instructions=[], prompt_keys={"p2_fa"})
    obs = out["proposals"][0]["observations"][0]
    assert obs["redrafted"] == 30, "the rate stays exact"
    assert obs["attribution_partial"] is True


def test_a_globally_capped_list_that_covers_THIS_section_is_not_partial():
    """The shortfall is counted per section rather than taken from the
    aggregate's global cap flag.

    `redrafts_truncated` says the whole list was capped, which does not mean this
    section lost a row: 2000 rows can hold every redraft of a section that has
    six. Calling its attribution a floor then is simply wrong, so the flag is not
    consulted and the rows are counted instead.
    """
    lc = {"by_section_code": [{"section_code": "p2_fa", "kind": "narrative",
                               "cams": 9, "head_written_by_hand": 3}],
          "redrafts": redrafted("p2_fa", ["r0", "r1", "r2"]),
          "redrafts_truncated": True}
    out = pd.summarise([], lifecycle=lc, instructions=[], prompt_keys={"p2_fa"})
    assert out["proposals"][0]["observations"][0]["attribution_partial"] is False


def test_an_observation_carries_no_owner_and_no_action():
    """The structural guarantee. A finding names who acts and what to do; this
    deliberately names neither, because it cannot support either."""
    obs = redraft_case("p2_fa", memos=10, redraft_runs=[f"r{i}" for i in range(8)])
    for forbidden in ("owner", "action", "severity", "measure"):
        assert forbidden not in obs, f"an observation must not carry '{forbidden}'"


def test_a_section_with_no_declared_evidence_cannot_be_explained_away():
    """The join needs the prompt to have declared something. A section that reads
    no documents has no evidence to be missing, so its redrafts stay
    unexplained rather than being silently absolved by an empty intersection."""
    runs = [{"run_id": "r0", "considered": [], "gaps": ["annual_report"],
             "evidence": {"p2_fa": []}, "offline": {}}]
    assert pd.section_confounds(runs) == {}


def test_the_panel_renders_an_observation_with_no_control(panel):
    """A button here would be an action derived from an ambiguous number, which
    is exactly what ADR-0031 removed from the dashboard. The observation block
    holds one affordance — a disclosure of how it is measured — and nothing that
    changes anything."""
    start = panel.index("function Redraft(")
    end = panel.index("function Proposal(")
    block = panel[start:end]
    assert "obs.readings.map" in block, "every reading is rendered, not just one"
    assert "attribution_partial" in block
    for forbidden in ("onDraft", "startDraft", "btn-primary", "api.post"):
        assert forbidden not in block, f"an observation must not offer '{forbidden}'"


def test_the_panel_renders_every_reading_rather_than_choosing_one(panel):
    """Picking the first reading would restate "the prompt is weak" as a UI
    decision — the claim removed from the backend, reintroduced in the view."""
    assert "obs.readings[0]" not in panel
    assert "readings.map" in panel


def test_the_front_end_knows_of_no_rewrite_SIGNAL(panel):
    """The signal list is what the chips are built from, so a stale entry would
    render a ranked chip for something that no longer ranks."""
    assert "rewritten_by_hand" not in panel
    types = (UI / "api" / "types.ts").read_text()
    assert "'unauthored_variant' | 'recurring_request'" in types
    assert "rewritten_by_hand" not in types
