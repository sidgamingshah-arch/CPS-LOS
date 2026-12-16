"""Scripted answers for the walkthrough video's provider (scripts/video/scripted_llm.py).

answer(system, user) -> (rule, content). The capability comes from the `capability=<key>` marker the services put in
their system prompts (or from a distinctive phrase where a prompt carries none). Every answer is built from the facts
in the request itself — the figures are copied verbatim from the case data, never made up — so the services' own
grounding and safety checks hold. Where a request carries a rule-built draft "for reference", the answer rewords it
and keeps every fact.
"""
import json
import re

CAP_RE = re.compile(r"capability=([a-z0-9-]+)")


def case_data(user):
    m = re.search(r"<case_data>\s*(.*?)\s*</case_data>", user or "", re.S)
    return m.group(1) if m else (user or "")


def fields(text):
    """'Key: value' lines of the case data, keyed by the lower-cased key (text before ' (' dropped)."""
    out = {}
    for line in (text or "").splitlines():
        m = re.match(r"\s*([A-Za-z][^:]{0,80}?)\s*(?:\([^)]*\))?\s*:\s*(.+)$", line)
        if m:
            val = re.sub(r"\s*\((?:higher|lower|do not|0\.\.1)[^)]*\)\s*$", "", m.group(2).strip())
            out.setdefault(m.group(1).strip().lower(), val)
    return out


def reference(text):
    """The rule-built draft a request offers 'for reference', when it has one."""
    m = re.search(r"(?:for reference|reference narrative|Deterministic metrics)[^:\n]*:\s*(.+?)\s*$", text or "", re.S)
    return m.group(1).strip() if m else None


def tidy(s):
    s = re.sub(r"\*\*|`", "", s or "")
    s = re.sub(r"\b_(.+?)_\b", r"\1", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s


RATIO_WORDS = [
    (r"\bDscr\b", "Debt service cover"), (r"\bCfo dscr\b", "Cash-flow debt service cover"),
    (r"\bEbitda margin\b", "EBITDA margin"), (r"\bNet leverage\b", "Net leverage"),
    (r"\bGross leverage\b", "Gross leverage"), (r"\bInterest coverage\b", "Interest cover"),
    (r"\bCurrent ratio\b", "The current ratio"), (r"\bGearing\b", "Gearing"),
]


def reword(ref):
    """A plainer, more natural rendering of a rule-built draft. Every figure stays exactly as written."""
    s = tidy(ref)
    s = s.replace("Financial position is summarised from the confirmed spread with cell-level provenance.",
                  "The financial position below is taken from the confirmed spread, with every figure traceable to its source.")
    s = s.replace("The authoritative scorecard returns", "The scorecard of record returns")
    s = s.replace("Trends and benchmark flags are reviewed alongside the projections.",
                  "Trends and benchmark flags should be read alongside the projections.")
    for pat, rep in RATIO_WORDS:
        s = re.sub(pat, rep, s)
    s = re.sub(r" of ([0-9.]+) is ", r" of \1 is ", s)
    return s


# ---------------------------------------------------------------- prose capabilities

def screening(user):
    f = fields(case_data(user))
    name = f.get("candidate name", "the candidate")
    src = f.get("list/source", "the screening list")
    score, sev = f.get("match score", "[not provided]"), f.get("severity", "[not provided]")
    attrs = f.get("matched attributes", "[not provided]")
    return (f"“{name}” is a potential {src} match with a match score of {score} and {sev} severity. "
            f"The match rests on these attributes: {attrs}. "
            "This rationale is decision support only; the hit stays open until a named reviewer dispositions it.")


def rag(user):
    d = case_data(user)
    f = fields(d)
    band, score = f.get("rag band", "[not provided]"), f.get("rag score", "[not provided]")
    grade, pd = f.get("authoritative grade", "[not provided]"), f.get("authoritative pd", "[not provided]")
    facs = re.findall(r"\{key=([A-Z_]+), value=([-0-9.E]+), subScore=([-0-9.]+), weight=([-0-9.]+), contribution=([-0-9.]+)\}", d)
    facs = [x for x in facs if x[0] != "AUTHORITATIVE_GRADE"]
    nice = lambda k: k.replace("_", " ").lower().replace("dscr", "DSCR").replace("ebitda", "EBITDA")
    s = f"The name sits in the {band} band with a score of {score}, against an authoritative grade of {grade}."
    if len(facs) >= 2:
        top = sorted(facs, key=lambda x: -float(x[4]))
        a, b, w = top[0], top[1], top[-1]
        s += (f" The strongest support comes from {nice(a[0])} at {a[1]}, contributing {a[4]}, and {nice(b[0])} at {b[1]},"
              f" contributing {b[4]}; {nice(w[0])} at {w[1]} contributes least, at {w[4]}.")
    return s + " This overlay is advisory and does not change the authoritative rating."


def macro(user):
    f = fields(case_data(user))
    sc, b, st = f.get("scenario", "the scenario"), f.get("baseline pd", "[not provided]"), f.get("stressed pd", "[not provided]")
    dl, nt = f.get("pd delta", "[not provided]"), f.get("notch estimate", "[not provided]")
    # The PDs arrive as raw decimals (5.0E-4); the screen shows them as percentages beside this text, so the
    # sentence states the change in basis points, as the request gives it.
    rise = "rises" if not str(dl).strip().startswith("-") else "falls"
    s = (f"Under the {sc} scenario the probability of default {rise} by {str(dl).lstrip('-')} basis points, "
         f"with a notch estimate of {nt} on the implied rating.")
    notes = re.findall(r"note=([^,}]+)", case_data(user))
    if notes:
        drivers = [re.sub(r"\s*→\s*", ": ", n.strip()) for n in notes[:3]]
        s += " The drivers: " + "; ".join(drivers) + "."
    return s + " This view is advisory and does not alter the authoritative rating."


def ubo(user):
    f = fields(case_data(user))
    n, k, t = f.get("nodes resolved", "[not provided]"), f.get("ubos at/above threshold", "[not provided]"), f.get("ubo threshold", "[not provided]")
    circ = f.get("circular ownership detected", "")
    s = f"The ownership graph resolves {n} nodes against a beneficial-ownership threshold of {t}, with {k} owner(s) at or above it."
    if circ.lower() == "false":
        s += " No circular ownership was detected."
    return s + " The ownership figures are fixed by the resolution; a named reviewer confirms the graph."


def from_reference(user):
    ref = reference(case_data(user))
    return reword(ref) if ref else None


def spreading(user):
    out = {}
    for k, v in re.findall(r"^([A-Z_]+)=([-0-9.E]+)\s*$", case_data(user), re.M):
        out[k] = float(v) if re.search(r"[.E]", v) else int(v)
    return json.dumps(out)


# ---------------------------------------------------------------- structured capabilities

FIELD_LABELS = {
    "facilitytype": ["Facility type"], "amount": ["Facility amount"], "currency": ["Currency"],
    "tenormonths": ["Tenor (months)", "Tenor"], "purpose": ["Purpose"], "indicativerate": ["Indicative rate"],
    "ratetype": ["Rate type"], "benchmarkcode": ["Benchmark"], "spreadbps": ["Spread (bps)", "Spread"],
    "borrower": ["Name of borrower", "Legal name"], "gstin": ["GSTIN"],
    "annualturnover": ["Aggregate turnover", "Annual turnover"], "bureauname": ["Name of bureau"],
    "bureauscore": ["Bureau score"], "bureaureportdate": ["Report date"], "defaulterstatus": ["Defaulter status"],
    "willfuldefaulter": ["Willful defaulter"], "crilcreported": ["CRILC reported"], "leadbank": ["Lead bank"],
    "bankingarrangement": ["Banking arrangement"], "accountconductsummary": ["Account conduct"],
    "accountnumber": ["Account No", "Account number"], "averagebalance": ["Average balance"],
}
CONF = [0.97, 0.95, 0.96, 0.93, 0.94, 0.92, 0.95, 0.91]


def document_lines(user):
    m = re.search(r"<document[^>]*>\s*(.*?)\s*</document>", user or "", re.S)
    lines = [ln.rstrip() for ln in (m.group(1) if m else "").splitlines()]
    out = []
    for ln in lines:   # a value wrapped onto the next line joins its label's line
        if out and ln and ":" not in ln and not ln.startswith(("SPECIMEN", "Kestrel Auto Forgings Pvt Ltd ·")) \
                and not re.match(r"^\d+\.", ln) and out[-1].count(":") == 1 and len(out[-1]) > 60:
            out[-1] = out[-1] + " " + ln.strip()
        else:
            out.append(ln)
    return out


def doc_extract(user):
    d = case_data(user)
    hint = re.search(r"Expected fields[^\[]*\[([^\]]*)\]", d)
    want = [w.strip() for w in (hint.group(1).split(",") if hint else []) if w.strip()]
    lines = document_lines(user)
    out = {}
    for i, f in enumerate(want):
        key = re.sub(r"[^a-z]", "", f.lower())
        for label in FIELD_LABELS.get(key, []):
            hit = next((ln for ln in lines if ln.lower().startswith(label.lower() + ":")), None)
            if hit:
                out[f] = {"value": hit.split(":", 1)[1].strip(), "confidence": CONF[i % len(CONF)], "sourceLine": hit.strip()}
                break
    return json.dumps(out) if out else None


METRICS = [("dscr", "DSCR"), ("debt to ebitda", "NET_LEVERAGE"), ("net leverage", "NET_LEVERAGE"),
           ("current ratio", "CURRENT_RATIO"), ("interest coverage", "INTEREST_COVERAGE"), ("interest cover", "INTEREST_COVERAGE"),
           ("gearing", "GEARING"), ("ebitda margin", "EBITDA_MARGIN"), ("net worth", "NET_WORTH")]


def metric_of(line):
    low = line.lower()
    return next((m for k, m in METRICS if k in low), None)


def covenant_extract(user):
    covs = []
    for ln in document_lines(user):
        metric = metric_of(ln)
        num = re.search(r"([0-9]+(?:\.[0-9]+)?)x", ln)
        if not metric or not num:
            continue
        low = ln.lower()
        op = "<=" if re.search(r"not exceed|not more than|at most|maximum", low) else ">="
        freq = ("SEMI_ANNUAL" if "semi-annual" in low else "QUARTERLY" if "quarter" in low
                else "MONTHLY" if "month" in low else "ANNUAL" if "annual" in low else None)
        c = {"metric": metric, "operator": op, "threshold": float(num.group(1)), "sourceText": ln.strip()}
        if freq:
            c["testFrequency"] = freq
        covs.append(c)
    return json.dumps({"covenants": covs}) if covs else None


def covenant_certificate(user):
    out = []
    for ln in document_lines(user):
        metric = metric_of(ln)
        num = re.search(r":\s*([0-9]+(?:\.[0-9]+)?)x", ln)
        if not metric or not num:
            continue
        status = "NOT_COMPLIED" if re.search(r"not complied|breach", ln.lower()) else "COMPLIED" if "complied" in ln.lower() else "UNKNOWN"
        out.append({"metric": metric, "reportedLabel": ln.split(":", 1)[0].strip(),
                    "reportedValue": float(num.group(1)), "reportedStatus": status})
    return json.dumps({"lines": out}) if out else None


WORDS = [("TERM_LOAN", "term loan"), ("WORKING_CAPITAL", "working capital"), ("CONDITIONAL_APPROVE", "approved with conditions"),
         ("CONDITIONALLY_APPROVED", "conditionally approved"), ("APPROVE", "approved"), ("DECIDED", "decided"),
         ("PENDING_APPROVAL", "pending approval"), ("MID_CORPORATE", "mid-corporate"), ("LARGE_CORPORATE", "large-corporate"),
         ("IN-RBI", "RBI jurisdiction")]


def copilot(user):
    d = case_data(user)
    m = re.search(r"Grounded facts[^:]*:\s*(.+?)\s*(?:Sources:|$)", d, re.S)
    if not m:
        return None
    facts = re.sub(r"\s+", " ", m.group(1)).strip()
    for a, b in WORDS:
        facts = re.sub(r"\b" + re.escape(a) + r"\b", b, facts)
    facts = re.sub(r"^(HLX-[0-9]{4}-[A-Z0-9]+) — ", r"\1 is a ", facts)
    facts = re.sub(r"\b(term loan|working capital) (₹[0-9.,]+ ?(?:Cr|Mn|Bn)?)", r"\1 of \2", facts)
    facts = re.sub(r"Grade ([A-Z][A-Z+-]*) \(PD ([0-9.]+%)\)\.", r"It is graded \1, with a probability of default of \2.", facts)
    facts = re.sub(r"RAROC ([0-9.]+%)\.", r"Its risk-adjusted return on capital is \1.", facts)
    facts = facts.replace("Approval: decided, ", "The credit decision is made: ")
    facts = facts.replace("Approval: ", "The approval is ")
    return "From the case's own records: " + facts + " The sources each fact came from are listed below."


def commentary(system, user):
    """A proposal section, written from the request's own facts (every figure copied from its reference draft)."""
    sec = re.search(r"for the '([a-z_]+)' section", system or "")
    sec = sec.group(1) if sec else ""
    ref = reference(case_data(user)) or ""
    num = lambda pat: (re.search(pat, ref) or [None, None])[1]
    if sec == "financial_commentary":
        d, nl, ic, cr = (num(r"Dscr of ([0-9.]+)"), num(r"Net leverage of ([0-9.]+)"),
                         num(r"Interest coverage of ([0-9.]+)"), num(r"Current ratio of ([0-9.]+)"))
        g = re.search(r"grade ([A-Z][A-Z+-]*) with a PD of ([0-9.]+%)", ref)
        if d and nl and ic and cr and g:
            return (f"On the confirmed spread, debt service cover stands at {d}x and net leverage at {nl}x, both well "
                    f"inside appetite. Interest cover of {ic}x and a current ratio of {cr}x point to sound liquidity. "
                    f"The scorecard of record grades the borrower {g[1]}, with a probability of default of {g[2]}, "
                    f"which is consistent with this ratio profile.")
    if sec == "structure_commentary":
        f = re.search(r"(\d+) facility line\(s\) totalling ([A-Z]{3} [0-9,]+) over (\d+) months", ref)
        c = num(r"Security cover stands at ([0-9,]+)")
        if f and c:
            lines = "a single facility line" if f[1] == "1" else f"{f[1]} facility lines"
            on = "secured on property" if "PROPERTY" in case_data(user) else "secured"
            return (f"The proposal is {lines} of {f[2]} over {f[3]} months, {on} with an effective "
                    f"cover of {c}. Perfection of the security is tracked through credit administration, and the "
                    f"limit tree governs any sublimits and interchangeability.")
    if sec == "risk_commentary":
        g = num(r"Authoritative grade is ([A-Z][A-Z+-]*)")
        r = re.search(r"RAROC ([0-9.]+%) vs hurdle ([0-9.]+%)", case_data(user))
        if g and r:
            return (f"The principal risks are mitigated by the covenant package, the security position and "
                    f"early-warning monitoring after disbursement. The grade of record is {g}, and the risk-adjusted "
                    f"return of {r[1]} meets the {r[2]} hurdle. Any departure from the model grade is notch-limited "
                    f"and needs a named person's confirmation.")
    return from_reference(user)


HANDLERS = {
    "copilot": copilot,
    "doc-extract": doc_extract,
    "covenant-extract": covenant_extract,
    "covenant-certificate": covenant_certificate,
    "screening-rationale": screening,
    "rag-narrative": rag,
    "macro-narrative": macro,
    "ubo-narrative": ubo,
    "spreading-extract": spreading,
}


def answer(system, user):
    m = CAP_RE.search(system or "")
    cap = m.group(1) if m else None
    if cap in HANDLERS:
        out = HANDLERS[cap](user)
        if out:
            return cap, out
    if cap is None and "Helix Copilot" in (system or ""):
        out = copilot(user)
        if out:
            return "copilot", out
    if cap is None and "document-intelligence extractor" in (system or ""):
        cap = "doc-extract"
        out = doc_extract(user)
        if out:
            return cap, out
    if cap is None and "section of a wholesale-credit proposal" in (system or ""):
        cap = "commentary"
        out = commentary(system, user)
        if out:
            return cap, out
    out = from_reference(user)
    if out:
        return f"{cap or 'prose'}:reference", out
    return f"{cap or 'unmatched'}:none", "ABSTAIN(MISSING_INFORMATION): the request does not state what is needed."
