"""Which section prompt somebody should write next, and the evidence for it.

An administrator asking "which section prompt should I work on next" had one
number to go on, and it was the wrong number read the wrong way: the share of
memos whose signed text a person had rewritten, presented as "the strongest
available evidence that its PROMPT is weak". It is not evidence of that. The
signed text differing from the model's draft happens when the section's evidence
was absent from the pack, when no model was configured, when the section is the
analyst's own judgement, and when one person rewrites everything — and the
platform cannot tell those apart from a wording defect. ADR-0031 has the whole
argument.

So this module reports TWO SIGNALS, each with no inference in it at all, and ONE
OBSERVATION that is honest about being ambiguous.

  UNAUTHORED VARIANTS (signal).  Every run records the prompt-lookup ladder it
  walked, in `selected.considered` — the more specific keys that were looked for
  FIRST and did not exist. That list is the difference between "the bank chose
  this wording" and "the bank has not written that wording yet", and nothing has
  ever read it. Counted across a window: N real transactions wanted a steel
  variant of this section and got the generic one. No inference.

  RECURRING REQUESTS (signal).  What analysts told the assistant to change on
  that section, clustered by shared significant terms. Nine requests that all ask
  for a peer comparison are a finding; the same nine as a wall of text are not.
  No inference — they asked in writing.

  REDRAFTS (observation).  How often the signed text was not the model's draft,
  presented as a SUBTRACTION rather than a rate: how many are explained by the
  section's declared evidence being absent, how many by the offline stand-in, and
  how many remain unexplained — with the readings that remainder is consistent
  with, in the plural. It names no owner, carries no action, and does not rank
  anything.

WHY THE OBSERVATION DOES NOT RANK. The order of this list means "how many
independent signals agree about this prompt". A measurement whose cause the
platform cannot establish is not an agreeing signal, and letting it count would
restate the discarded claim as arithmetic — one indirection along, where it is
harder to see.

WHAT THIS MODULE DOES NOT DO, AND WILL NOT

It does not write prompt text. Not a word of what it produces is destined for a
prompt, and that is a governance boundary rather than a missing feature. A
prompt is a versioned master under maker-checker (FR-A03), and text derived from
analyst instructions and fed back into one is unapproved instruction on a round
trip — the platform's whole architecture exists to prevent exactly that. So the
output is EVIDENCE, addressed to a human author who reads it, exercises
judgement, and writes the change themselves under a second admin's approval.
That author is the control. Nothing here is.

The one thing a proposal may pre-fill is the base prompt's OWN published text as
the starting point for a variant of it, which is a copy of an approved document
rather than a composition — see `main.py`, where that happens; it is deliberately
not this module's business.

CLUSTER LABELS ARE DESCRIPTIVE, NOT GENERATIVE. A cluster's label is the set of
terms its members share, ordered by frequency. It is a description of text a
person wrote, shown to a person, and it goes on a screen and never into a
prompt. It is not prose about the requests and no model produced it.

EVERY THRESHOLD IS A NAMED MODULE CONSTANT, printed in the basis line of the
signal it governs — the same discipline `findings.py` holds, for the same
reason: a threshold a reader cannot see is an opinion presented as arithmetic.
"""
from __future__ import annotations

from cam.services.master_config.variants import parse_key

# Signal kinds. One proposal may carry several, and the compound case is the
# interesting one: a section that is rewritten by hand AND has unmet variant
# demand AND a recurring request is three independent measurements agreeing.
UNAUTHORED = "unauthored_variant"
RECURRING = "recurring_request"

# NOT a signal, and that distinction is the whole of ADR-0031. A section whose
# signed text is not the model's draft is a MEASUREMENT with several possible
# causes, and this module can rule out only some of them. So it is reported as
# something to read, it names no owner and no action, and it does not rank
# anything: a symptom of unknown cause must not inflate "how many independent
# signals agree", which is what the ranking means.
REDRAFT = "redraft"

# Why a redraft on one (run, section) says nothing about the prompt. Ordered by
# precedence — a redraft is attributed to the FIRST cause that applies, so the
# explained counts and the unexplained remainder always add back to the total.
# Evidence absence comes first because it is the more informative explanation:
# it points at document collection, which is somebody's actual job.
MISSING_EVIDENCE = "missing_evidence"
DRAFTED_OFFLINE = "drafted_offline"
CAUSES = (MISSING_EVIDENCE, DRAFTED_OFFLINE)

# --- thresholds, all visible ------------------------------------------------
MIN_RUNS_FOR_DEMAND = 3        # runs that wanted a variant before it is demand
MIN_MEMOS_FOR_SHARE = 5        # memos before a redraft SHARE is worth reading
CLUSTER_SIMILARITY = 0.34      # shared-term overlap that joins two requests
MIN_CLUSTER = 3                # requests saying the same thing before it recurs
COMMON_TERM_SHARE = 0.80       # a term this common in a section discriminates nothing
MIN_CORPUS_FOR_COMMON = 6      # ...and below this many requests, dropping it is noise

# --- reporting caps ---------------------------------------------------------
MAX_CLUSTERS = 4               # clusters reported per section
MAX_CLUSTER_MEMBERS = 8        # requests quoted per cluster
MAX_LABEL_TERMS = 6            # terms in a cluster's label
MAX_PROPOSALS = 30             # a list nobody reads to the end is not a worklist

# Auto-generated sections have no prompt to revise: the pipeline writes them and
# every edit path refuses them. Kept out so they cannot appear as a proposal
# nobody can act on. Same set as `lifecycle.AUTO_SECTION_CODES`, restated because
# this module imports no service.
AUTO_SECTION_CODES = frozenset({"_gaps", "_deviations", "_sources"})

# Words that carry no signal about WHAT was asked for. Deliberately short: the
# verbs an instruction turns on — shorten, add, remove, soften, quantify — are
# the whole point, so only articles, prepositions, pronouns and auxiliaries go.
STOPWORDS = frozenset("""
a an the this that these those there here and or but if then than so as
of in on at to for from by with within without into onto about over under
against between during before after above below through across upon per
out off up down back again once while because until although though since
is are was were be been being am do does did done have has had having
it its it's they them their we us our you your i me my he she him her his
not no nor can could should would will shall may might must
please make made makes just also too very more most much many some any
be-sure need needs needed want wants let lets
""".split())

# A term has to be a word to be a term. Numbers are dropped: "2.43x" is about one
# borrower's leverage, and clustering on it would group two requests that share
# nothing but a coincidence of arithmetic.
MIN_TERM_LENGTH = 3


def _terms(text: str) -> frozenset[str]:
    """The significant words of one request.

    Lowercased, split on anything that is not a letter, stopped, and length-
    filtered. No stemming: "shorten" and "shortened" stay distinct, which loses
    a little recall and keeps the function something a reader can predict
    exactly. A clusterer that surprises the person reading its output is worse
    than one that under-groups.
    """
    words = "".join(c if c.isalpha() else " " for c in (text or "").lower()).split()
    return frozenset(w for w in words
                     if len(w) >= MIN_TERM_LENGTH and w not in STOPWORDS)


def _jaccard(a: frozenset[str], b: frozenset[str]) -> float:
    """Shared terms over total terms. 0.0 when either side has none, rather than
    a ZeroDivisionError or the 1.0 that "two empty sets are identical" would
    give: an instruction with no significant words has said nothing to group on.
    """
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


# This 0.0 is what keeps a request with no significant words OUT of every
# cluster, rather than a separate guard in `cluster_requests`: such a request
# scores 0.0 against everything including another empty one, so it can neither
# join a cluster nor be joined in one, and the singleton it forms dies at
# MIN_CLUSTER. "Six requests that share no significant words are six unrelated
# requests, not a recurring one" is therefore a property of this function.


def _discriminating(corpora: list[frozenset[str]]) -> frozenset[str]:
    """Terms too common in ONE SECTION's requests to group by.

    Every request on the financial-analysis section says "financial", so that
    term raises the overlap of every pair equally and pushes unrelated requests
    over the threshold. Dropping terms that appear in most of a section's corpus
    is ordinary document-frequency filtering, applied per section because that is
    the scope in which a term is a constant.

    Below `MIN_CORPUS_FOR_COMMON` requests this does nothing: with four requests
    a term in three of them is far more likely to be the signal than noise.
    """
    if len(corpora) < MIN_CORPUS_FOR_COMMON:
        return frozenset()
    limit = COMMON_TERM_SHARE * len(corpora)
    counts: dict[str, int] = {}
    for terms in corpora:
        for term in terms:
            counts[term] = counts.get(term, 0) + 1
    return frozenset(t for t, n in counts.items() if n >= limit)


def _label(members: list[dict]) -> list[str]:
    """What a cluster is about: the terms at least half its members share.

    Ordered by how many members use the term, then alphabetically so the label of
    a given cluster is the same on every render. A DESCRIPTION of text people
    wrote, never a paraphrase of it — see the module docstring on why that
    distinction is the load-bearing one here.
    """
    counts: dict[str, int] = {}
    for m in members:
        for term in m["terms"]:
            counts[term] = counts.get(term, 0) + 1
    half = len(members) / 2
    shared = [(n, t) for t, n in counts.items() if n >= half]
    shared.sort(key=lambda nt: (-nt[0], nt[1]))
    return [t for _n, t in shared[:MAX_LABEL_TERMS]]


def cluster_requests(rows: list[dict]) -> list[dict]:
    """Group one section's revision requests by what they ask for.

    Single-link agglomeration against every existing member rather than against
    a cluster representative: a request that matches the third member of a
    cluster belongs in it, and comparing only to the first makes membership
    depend on which request happened to arrive first.

    Deterministic, and order-dependent in one way worth naming: a request that
    could join two clusters joins the earlier one. Input order is the corpus
    order (newest first), so the outcome is stable for a given window and the
    same window always clusters the same way.

    O(n^2) in a section's requests, which is bounded by the corpus cap upstream.
    """
    common = _discriminating([_terms(r.get("instruction", "")) for r in rows])
    clusters: list[list[dict]] = []
    for row in rows:
        member = {**row, "terms": _terms(row.get("instruction", "")) - common}
        terms = member["terms"]
        for cluster in clusters:
            if any(_jaccard(terms, other["terms"]) >= CLUSTER_SIMILARITY
                   for other in cluster):
                cluster.append(member)
                break
        else:
            clusters.append([member])

    out = []
    for cluster in clusters:
        if len(cluster) < MIN_CLUSTER:
            continue
        accepted = [m for m in cluster if m.get("status") == "accepted"]
        out.append({
            "label": _label(cluster),
            "requests": len(cluster),
            "accepted": len(accepted),
            "rejected": sum(1 for m in cluster if m.get("status") == "rejected"),
            # Whether the deterministic checks had anything against the revisions
            # this request produced. An author about to enshrine a recurring
            # instruction should see that six of its nine accepted revisions
            # contradicted their own arithmetic — that is a reason NOT to, and
            # hiding it by filtering these out would hide the reason too.
            "with_arithmetic_findings": sum(1 for m in cluster if m.get("arithmetic")),
            "with_untraced_figures": sum(1 for m in cluster
                                         if m.get("introduced_untraceable")),
            # Verbatim, capped. The analyst's own words are the most useful text
            # on this screen and no summary of them is as good.
            "examples": [m.get("instruction", "") for m in cluster[:MAX_CLUSTER_MEMBERS]],
            "truncated": len(cluster) > MAX_CLUSTER_MEMBERS,
        })
    out.sort(key=lambda c: (-c["requests"], c["label"]))
    return out[:MAX_CLUSTERS]


def variant_demand(runs: list[dict]) -> dict[str, dict]:
    """Prompt keys real transactions wanted and did not find, by key.

    Read out of `selected.considered`, the lookup ladder each run recorded. The
    LAST entry is the key that served — `_select_prompt` appends a candidate and
    then tests it, so the one it returned is the one it stopped on — and every
    entry before it is a key that was looked for and was not there to serve.

    A key is counted once per run, not once per section entry: the same section
    is resolved again for each further industry on a multi-party file, and
    counting those separately would report one transaction as several.
    """
    demand: dict[str, dict] = {}
    for run in runs:
        seen: set[str] = set()
        for entry in run.get("considered") or []:
            ladder = [k for k in (entry.get("considered") or []) if k]
            section_code = entry.get("section_code") or ""
            if not ladder or section_code in AUTO_SECTION_CODES:
                continue
            for key in ladder[:-1]:
                if key in seen:
                    continue
                seen.add(key)
                rec = demand.setdefault(key, {"key": key, "runs": 0, "run_ids": []})
                rec["runs"] += 1
                if len(rec["run_ids"]) < 10:
                    rec["run_ids"].append(run.get("run_id", ""))
    return demand


def _axes(key: str) -> frozenset[tuple[str, str]]:
    """The dimensions a prompt key is specialised on, as (axis, value) pairs.

    The base prompt has none, `p2_x__steel__any` has one, `p2_x__steel__term_loan`
    has two. Set-valued so one key generalising another is a subset test.
    """
    _code, industry, product = parse_key(key)
    return frozenset(([("industry", industry)] if industry else [])
                     + ([("product", product)] if product else []))


def undominated(demand: dict[str, dict]) -> tuple[dict[str, dict], dict[str, list]]:
    """Demanded keys worth proposing, and the narrower ones each absorbed.

    The lookup ladder tries the most specific key FIRST, so every run that looked
    for `p2_x__steel__term_loan` also looked for `p2_x__steel__any` a rung later.
    A narrower key therefore can NEVER have more demand than a key that
    generalises it — which makes proposing both an author's worklist with a
    duplicate in it, and a duplicate whose choice the numbers cannot settle.

    So a key is dropped when some key generalising it — a strict subset of its
    axes, on the same section — has demand at least as large. Authoring that
    coarser prompt answers every run the narrower one would have, plus the ones
    it would not, and a bank that later wants steel TERM-LOAN wording will see it
    in the next window's demand for exactly the same reason.

    Dropped, not discarded: the coarser proposal reports what it absorbed, so an
    author can still see that all four of those runs were term loans and choose
    to write at that granularity instead.

    Comparison is by CONTAINMENT, not by axis count: `__steel__any` and
    `__any__term_loan` both have one axis and neither generalises the other. They
    are different documents a bank might write, and the choice between them is a
    credit-policy judgement rather than an arithmetic one.
    """
    kept: dict[str, dict] = {}
    absorbed: dict[str, list] = {}
    for key, rec in demand.items():
        section = parse_key(key)[0]
        mine = _axes(key)
        # Sorted by KEY, and not by how coarse the dominator is. With two axes,
        # two dominators of one key can only be comparable to each other if one
        # of them is the base — and the base is the LAST rung of every ladder, so
        # it never appears as unmet demand. Preferring "the coarsest" would
        # therefore be a branch that cannot fire. `sorted` is unobservable for
        # the same reason; it is here so the choice is not "whichever run arrived
        # first" on the day a third axis makes it observable.
        dominators = sorted(
            other for other, other_rec in demand.items()
            if other != key and parse_key(other)[0] == section
            and _axes(other) < mine and other_rec["runs"] >= rec["runs"])
        dominator = dominators[0] if dominators else None
        if dominator is None:
            kept[key] = rec
        else:
            absorbed.setdefault(dominator, []).append(
                {"key": key, "runs": rec["runs"]})
    for key in absorbed:
        absorbed[key].sort(key=lambda a: (-a["runs"], a["key"]))
    return kept, absorbed


def section_confounds(runs: list[dict]) -> dict[tuple[str, str], list[str]]:
    """Per (run, section), the reasons a redraft there says nothing about wording.

    Both are facts about THAT RUN, which is why this join has to happen here: the
    output service knows the signed text was not the model's draft and cannot
    know why, and this service knows why and cannot see the signed text.

    MISSING EVIDENCE. Every prompt declares the document types it reads
    (`source_doc_types`), and `Run.gaps` records the required documents that were
    absent from the pack. Where those intersect, the section was drafted without
    its own evidence: the prompt instructed `[not provided]`, the model complied,
    and the analyst typed the real figures afterwards. That is the platform
    working as designed, and counting it as a wording defect sends an
    administrator to rewrite a prompt that did the right thing.

    DRAFTED OFFLINE. With no model configured the stand-in writes placeholder
    prose, so a person rewriting it is not evidence about anything the bank
    authored. `findings.py` already excludes offline drafts from its structure
    finding for exactly this reason; the redraft rate never got the same
    treatment.

    What this CANNOT rule out, and the observation says so rather than implying
    otherwise: a change the credit committee asked for (recorded nowhere), a
    section that is the analyst's own judgement, and content the format mandates
    from systems this platform does not read.
    """
    out: dict[tuple[str, str], list[str]] = {}
    for run in runs:
        run_id = run.get("run_id") or ""
        gapped = {g for g in (run.get("gaps") or []) if g}
        evidence = run.get("evidence") or {}
        offline = run.get("offline") or {}
        for section_code in set(evidence) | set(offline):
            causes = []
            declared = {d for d in (evidence.get(section_code) or []) if d}
            if declared and declared & gapped:
                causes.append(MISSING_EVIDENCE)
            if offline.get(section_code):
                causes.append(DRAFTED_OFFLINE)
            if causes:
                out[(run_id, section_code)] = causes
    return out


def _redraft(section_code: str, tally: dict, redrafts: list[dict],
             confounds: dict[tuple[str, str], list[str]]) -> dict | None:
    """What is known about a section's signed text differing from the draft.

    Reported as a subtraction a reader can check rather than as a rate:

        12 memos · the signed text was not the model's draft on 9
        of those 9 — 5 ran without the section's declared evidence, 2 offline
        2 remain unexplained

    Every number is exact. `memos` and `redrafted` come from the aggregate's own
    tally; the attribution comes from the per-run list, which may be capped. When
    that list does not cover every redraft the tally counted, the explanations are
    a FLOOR and `attribution_partial` says so — the rate itself is never reduced
    to what the list happened to carry.

    That comparison is per section and exact, which is why the aggregate's global
    `redrafts_truncated` flag is not consulted: a capped list can still hold
    every row for THIS section, and calling its attribution partial then is
    simply wrong. Counting is better than being told.

    Each redraft is attributed to ONE cause — the first that applies, in `CAUSES`
    order — so the explained counts and the remainder add back to the total. A
    breakdown that double-counts a redraft with two causes is a breakdown whose
    arithmetic a reader will (correctly) stop trusting.
    """
    memos = tally.get("cams") or 0
    redrafted = tally.get("head_written_by_hand") or 0
    if not memos or not redrafted:
        return None

    mine = [r for r in redrafts if r.get("section_code") == section_code]
    explained: dict[str, int] = {}
    unexplained: list[dict] = []
    for row in mine:
        causes = confounds.get((row.get("run_id") or "", section_code)) or []
        primary = next((c for c in CAUSES if c in causes), None)
        if primary:
            explained[primary] = explained.get(primary, 0) + 1
        else:
            unexplained.append(row)

    rewriters = sorted({w for r in unexplained for w in (r.get("rewriters") or [])})
    accounted = sum(explained.values()) + len(unexplained)
    return {
        "kind": REDRAFT,
        "memos": memos,
        "redrafted": redrafted,
        # keyed by cause so a consumer renders them in its own words
        "explained": [{"cause": c, "memos": n} for c, n in
                      sorted(explained.items(), key=lambda cn: (-cn[1], cn[0]))],
        "unexplained": len(unexplained),
        "unexplained_rewriters": len(rewriters),
        # Only meaningful over enough memos, and said rather than assumed: three
        # of five is 60% and is also three memos.
        "share_is_meaningful": memos >= MIN_MEMOS_FOR_SHARE,
        # True when the per-run list did not cover every redraft this tally
        # counted — so the explanations above are a floor.
        "attribution_partial": accounted < redrafted,
        # WHAT IT MIGHT MEAN, in the plural, because the platform cannot tell.
        # One person rewriting all of them is the one case it CAN separate, and
        # it is a question about house style rather than about wording — the same
        # confound that makes a per-analyst style profile hard to justify, seen
        # from the other side.
        "readings": (["one person wrote every unexplained redraft, so this is a "
                      "question about that person's style rather than about the "
                      "wording"]
                     if len(rewriters) == 1 and unexplained else
                     ["the prompt's wording",
                      "a section that is the analyst's own judgement, which no "
                      "prompt can write for them"]
                     if unexplained else
                     ["every redraft here has an explanation that is not the "
                      "prompt"]),
    }


def _name(names: dict, dimension: str, code: str) -> str:
    """A code as the bank's own master names it, falling OPEN to the code.

    Same choice `findings.Labels` makes: a surface that cannot reach
    master-config should show codes, not an error.
    """
    return ((names or {}).get(dimension) or {}).get(code) or code


def _title(key: str, names: dict) -> str:
    """A prompt key as a sentence an administrator can read.

    `p2_financial_analysis__steel__any` is a filename. "Financial analysis —
    Steel" is what it is for, and this surface is read by people deciding whether
    to spend an afternoon writing one.
    """
    section_code, industry, product = parse_key(key)
    title = _name(names, "section", section_code)
    axes = [_name(names, "industry", industry) if industry else "",
            _name(names, "product", product) if product else ""]
    axes = [a for a in axes if a]
    return f"{title} — {' · '.join(axes)}" if axes else title


def _proposal(key: str, names: dict, exists: bool) -> dict:
    section_code, industry, product = parse_key(key)
    return {"key": key, "section_code": section_code,
            "industry_code": industry, "product_code": product,
            "title": _title(key, names), "exists": exists,
            # SIGNALS rank; OBSERVATIONS are read. Nothing in `observations`
            # contributes to the order of this list, because each one is a
            # measurement whose cause the platform cannot establish (ADR-0031).
            "signals": [], "observations": [], "requests": [],
            # the two ranking measures, published on the row so the order this
            # list is in can be checked against it rather than trusted
            "demand_runs": 0, "recurring_requests": 0}


def _action(proposal: dict) -> str:
    """What to do about this PROPOSAL — never about an observation.

    An observation carries no action by construction: `_redraft` reports a
    subtraction and the readings it is consistent with, and if a reader concludes
    the wording is wrong they act on that themselves. Deriving an action from it
    here would put the discarded claim back, one indirection along.
    """
    if not proposal["exists"]:
        return ("Author this variant, starting from the base prompt's own "
                "published text")
    if any(s["kind"] == RECURRING for s in proposal["signals"]):
        return "Read what was asked for, then revise the wording"
    return "Open the prompt"


def summarise(runs: list[dict], *, lifecycle: dict | None = None,
              lifecycle_error: str = "", instructions: list[dict] | None = None,
              instructions_error: str = "", prompt_keys: set[str] | None = None,
              prompt_keys_error: str = "", names: dict | None = None,
              scope: str = "all") -> dict:
    """The prompts the evidence says to work on, most-corroborated first.

    Pure: every input is a plain list or dict of what the endpoint loaded, so the
    whole surface is testable from literals — the same property that makes
    `findings.py` and `lifecycle.py` checkable without a database.

    THE UNIT IS A PROMPT KEY, not a section. A demanded variant and the base it
    would specialise are two documents with two version histories and two
    approvers, so they are two proposals.

    SIGNALS RANK; OBSERVATIONS ARE READ. Two signals, and each contains no
    inference at all: N runs looked for a key that does not exist, and N requests
    asked for the same thing. The redraft rate is an OBSERVATION — a measurement
    whose cause the platform can narrow and cannot establish — so it carries no
    owner, no action and no weight in the order (ADR-0031). Letting it rank would
    put the discarded claim back as arithmetic.

    THE SECTION-LEVEL EVIDENCE ATTACHES TO EVERY KEY SERVING THAT SECTION. The
    recurring requests and the redraft observation are both measured per section
    CODE — whichever variant served a given memo — and bear on the base wording
    and on a variant of it alike: an author writing the steel variant wants to
    read what analysts asked for on that section as much as an author revising
    the base does. Each basis line says so, so the number is never read as being
    about one key.

    RANKED BY HOW MANY INDEPENDENT SIGNALS AGREE, then by each in turn:
    `(-signals, -demand_runs, -recurring_requests, key)`. Every component is
    published on the row, so the order can be checked rather than trusted.
    Corroboration outranks magnitude deliberately — two independent measurements
    agreeing about one prompt is a stronger case than one large number.

    A SIGNAL THAT COULD NOT BE MEASURED IS NAMED, never dropped. Both cross a
    service boundary. A surface that quietly falls back to one when the output
    service blinks looks exactly like a platform whose prompts are fine.
    """
    names = names or {}
    proposals: dict[str, dict] = {}
    not_assessed: list[dict] = []

    def at(key: str, exists: bool) -> dict:
        if key not in proposals:
            proposals[key] = _proposal(key, names, exists)
        return proposals[key]

    # --- 1. variants real transactions wanted and did not find ---------------
    demanded = {k: v for k, v in variant_demand(runs).items()
                if v["runs"] >= MIN_RUNS_FOR_DEMAND
                # Authored SINCE these runs. The demand was real and has been
                # answered, so it is not work anybody should be shown; where the
                # catalogue could not be read nothing is filtered and
                # `not_assessed` says so. Filtered BEFORE domination is decided,
                # or an authored coarse key would suppress the narrow one that is
                # still missing.
                and not (prompt_keys is not None and k in prompt_keys)}
    demand, absorbed = undominated(demanded)
    for key, rec in sorted(demand.items()):
        proposal = at(key, exists=False)
        proposal["demand_runs"] = rec["runs"]
        proposal["run_ids"] = rec["run_ids"]
        narrower = absorbed.get(key) or []
        if narrower:
            # What this proposal stands in for. An author who would rather write
            # the narrower wording can see that the demand supports it.
            proposal["narrower_wanted"] = narrower
        proposal["signals"].append({
            "kind": UNAUTHORED,
            "measure": f"{rec['runs']} run{'' if rec['runs'] == 1 else 's'}",
            "basis": f"{rec['runs']} run(s) resolved this section and looked for "
                     f"'{key}' before falling back · prompt.selected.considered · "
                     f"threshold: {MIN_RUNS_FOR_DEMAND}+ runs",
        })
    if prompt_keys is None:
        not_assessed.append({
            "signal": UNAUTHORED,
            "reason": f"the prompt catalogue could not be read ({prompt_keys_error or 'unknown'}), "
                      "so a variant authored since these runs is still listed here",
        })

    # --- 2. the redraft observation, per section code -----------------------
    by_code = (lifecycle or {}).get("by_section_code") or []
    if lifecycle is None:
        not_assessed.append({
            "signal": REDRAFT,
            "reason": f"the output service's memo-lifecycle aggregate was "
                      f"unavailable ({lifecycle_error or 'unknown'}), so whether each "
                      "section's signed text was the model's draft is not known here",
        })
    confounds = section_confounds(runs)
    redraft_rows = (lifecycle or {}).get("redrafts") or []
    redraft: dict[str, dict] = {}
    for row in by_code:
        # Narrative only. A fixed-format section's prompt instructs it to write
        # `[not provided]` rather than invent a figure, so an analyst typing a
        # real risk rating by hand is the system working, and pooling those would
        # put the recommendation section at the top of any such list permanently.
        if row.get("kind") != "narrative":
            continue
        found = _redraft(row["section_code"], row, redraft_rows, confounds)
        if found:
            redraft[row["section_code"]] = found

    # --- 3. what analysts asked for, clustered per section ------------------
    if instructions is None:
        not_assessed.append({
            "signal": RECURRING,
            "reason": f"the revision-request corpus was unavailable "
                      f"({instructions_error or 'unknown'}), so what analysts asked "
                      "for on each section is not known here",
        })
    by_section: dict[str, list[dict]] = {}
    for row in instructions or []:
        code = row.get("section_code") or ""
        if code and code not in AUTO_SECTION_CODES:
            by_section.setdefault(code, []).append(row)
    clusters = {code: cluster_requests(rows) for code, rows in by_section.items()}

    # Every section either signal touched needs a proposal at its BASE key, so
    # the evidence has somewhere to land even where no variant was demanded.
    for code in set(redraft) | {c for c, cl in clusters.items() if cl}:
        at(code, exists=prompt_keys is None or code in prompt_keys)

    # --- attach the section-level signals to every key serving that section --
    for proposal in proposals.values():
        code = proposal["section_code"]
        found = redraft.get(code)
        if found:
            proposal["observations"].append({
                **found,
                "basis": f"head SectionVersion.source of this section CODE, "
                         f"whichever prompt served it · narrative sections only · "
                         f"explanations deducted per RUN from Run.gaps against the "
                         f"section's declared source_doc_types, and from "
                         f"checks.structure.drafted_offline · no threshold: this "
                         f"is reported, not triggered",
            })
        found = clusters.get(code) or []
        if found:
            proposal["requests"] = found
            total = sum(c["requests"] for c in found)
            proposal["recurring_requests"] = total
            proposal["signals"].append({
                "kind": RECURRING,
                "measure": f"{total} request{'' if total == 1 else 's'}",
                "basis": f"{total} revision request(s) on this section CODE fall into "
                         f"{len(found)} group(s) of {MIN_CLUSTER} or more that share "
                         f"significant terms · Suggestion.instruction · threshold: "
                         f"{MIN_CLUSTER}+ requests at "
                         f"{round(CLUSTER_SIMILARITY * 100)}% term overlap",
            })

    ranked = sorted(
        proposals.values(),
        key=lambda p: (-len(p["signals"]), -p["demand_runs"],
                       -p["recurring_requests"], p["key"]))
    for proposal in ranked:
        proposal["action"] = _action(proposal)

    return {
        "scope": scope,
        "proposals": ranked[:MAX_PROPOSALS],
        # Reported rather than hidden: a list that silently stops is worse than
        # one that says it stopped.
        "total_proposals": len(ranked),
        "not_assessed": not_assessed,
        "counts": {
            "proposals": len(ranked),
            "to_author": sum(1 for p in ranked if not p["exists"]),
            "to_revise": sum(1 for p in ranked if p["exists"]),
            "corroborated": sum(1 for p in ranked if len(p["signals"]) > 1),
            "with_observations": sum(1 for p in ranked if p["observations"]),
        },
    }
