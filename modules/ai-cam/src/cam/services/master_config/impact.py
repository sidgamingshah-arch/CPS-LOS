"""What a master change affects, said before it lands (ADR-0047).

The approver of a master change used to see a JSON diff and, on a retirement
only, a 409 naming at most five blockers — read from the version in force
TODAY. A template v2 published to come into force next month could require a
document type that was then retired without a word, and on v2's day every run
of the template failed on a type with no published version. This builds one
report for both decisions an approver takes:

  * retiring an item: what still points at it, in every published version that
    is or will be in force. What the retire guard refuses on BLOCKS; what only
    weakens is AFFECTED;
  * publishing one version: what it changes against the version it takes over
    from, which masters those changes reach, and which masters it names that
    will not be in force when it is.

The retire guard IS this report: `_retire_blockers` returns its blocking
messages, so the refusal and what the approver was shown cannot disagree.

Pure: main.py reads the rows and the one setting the report needs and hands
them over, and nothing here reads a database, a setting or another service.
What lives elsewhere — the house heading mapping, cases, the industry library,
runs already created — is named in `not_assessed` rather than guessed at, so a
report that found nothing never reads as "nothing is affected" (ADR-0033). It
names masters only, never a case (ADR-0016).
"""
from __future__ import annotations

from collections.abc import Iterable, Iterator
from dataclasses import asdict, dataclass, field
from datetime import datetime

from cam.common.db import iso
from cam.common.placeholders import find_placeholders

from .schemas import AGENT_RULE_KEYS, GENERIC_KEY, GLOBAL_PROMPT_KEY, GLOBAL_PROMPT_KEYS
from .variants import ANY, base_key, is_variant, parse_key

# What a reference does to the master holding it once the change is in force.
BLOCKS_RUNS = "blocks_runs"      # run creation fails with `not_published`
DEGRADES = "degrades"            # something silently weakens
INFORMATIONAL = "informational"  # worth knowing; changes nothing

# A type as a sentence names it.
LABEL = {"prompt": "prompt", "template": "template", "doctype": "document type",
         "industry": "industry", "kpi_set": "KPI set", "codelist": "code list",
         "policy": "policy", "validity": "validity rule"}

# Which types can point at a target of each type, in the order the retire guard
# has always listed them: its refusal names the first five, so the order is
# part of what the guard says.
_REFERRERS = {"doctype": ("prompt", "template", "policy", "validity"),
              "prompt": ("template", "prompt", "kpi_set", "doctype"),
              "industry": ("prompt", "kpi_set"),
              "codelist": ("codelist",)}

# The payload fields that carry a code from a code list — the codes
# `validate_payload` checks against that list — and what a sentence says the
# master does with one.
_CODE_FIELDS = {"segment": (("template", "segment"),),
                "relationship": (("template", "relationship"),),
                "product": (("template", "products"), ("prompt", "product_code")),
                "exposure_country": (("policy", "country_code"),)}
_CODE_USE = {("template", "segment"): "serves segment",
             ("template", "relationship"): "serves relationship",
             ("template", "products"): "offers product",
             ("prompt", "product_code"): "is written for product",
             ("policy", "country_code"): "is keyed on"}

_AGENT_ROLE = {rule_key: role for role, rule_key in AGENT_RULE_KEYS.items()}
_ROLE_WORDS = {"rac_extraction": "risk-acceptance reading"}

_DEACTIVATED = ", and once it is deactivated no new document is tagged as this type"

# What the report cannot see, each with why. Named only for the changes that
# can reach it.
_HOUSE = {"what": "the house heading mapping",
          "why": "the output service keeps it, by template and section, and this report "
                 "does not read it"}
_CASES = {"what": "cases", "why": "the document service keeps them, and this report names none"}
_EXPOSED = {"what": "cases",
            "why": "the document service keeps the countries each case is exposed to, and "
                   "this report names no case"}
_LIBRARY = {"what": "the industry library",
            "why": "the retrieval service keeps it, and this report does not read it"}
_IN_FLIGHT = {"what": "runs in flight", "why": "each keeps the master versions it was created with"}
_PLATFORM = {"what": "the platform's own code",
             "why": "it may read a document type by its code beyond the ones this report names"}


@dataclass(frozen=True)
class VersionRow:
    """One stored version, as the report needs it."""
    mtype: str
    key: str
    version_no: int
    status: str
    effective_from: datetime | None
    payload: dict


@dataclass(frozen=True)
class Ref:
    """A master the change reaches, and what the change does to it."""
    mtype: str
    key: str
    version: int | None
    via: str          # the field the reference runs through
    effect: str       # BLOCKS_RUNS | DEGRADES | INFORMATIONAL
    message: str      # the sentence the approver reads, and a 409 repeats

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class Report:
    mtype: str
    key: str
    change: str                       # "retire" | "publish"
    version: int | None = None        # the version a publish is about
    replaces: int | None = None       # the version it takes over from
    effective_from: str | None = None
    blocking: list[Ref] = field(default_factory=list)
    affected: list[Ref] = field(default_factory=list)
    changes: list[dict] = field(default_factory=list)
    not_assessed: list[dict] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {"mtype": self.mtype, "key": self.key, "change": self.change,
                "version": self.version, "replaces": self.replaces,
                "effective_from": self.effective_from,
                "blocking": [r.to_dict() for r in self.blocking],
                "affected": [r.to_dict() for r in self.affected],
                "changes": self.changes, "not_assessed": self.not_assessed}


@dataclass(frozen=True)
class _Edge:
    """One reference a version makes to another master."""
    via: str
    target: tuple[str, str]   # (mtype, key) referred to
    effect: str               # what losing the target does to the referrer
    blocks: bool              # the retire guard refuses while it stands
    subject: str              # the referrer, as the sentence names it
    predicate: str            # what it does with the target: "requires it"
    outbound: str = ""        # the same reference said by the referrer, for a publish


class Catalogue:
    """Every master's published versions — the one in force, each one scheduled,
    and any older one a later one now shadows — plus whatever other version a
    publish report is about. Items keep the order they were read in."""

    def __init__(self, rows: Iterable[VersionRow], *, now: datetime,
                 governs: dict[str, str], kpi_injection: bool = False,
                 read_by_code: dict[str, str] | None = None) -> None:
        self.now = _naive(now)
        # code list -> the master type validated against it, which the retire
        # guard holds the list in service for
        self.governs = dict(governs)
        self.kpi_injection = bool(kpi_injection)
        # document type -> what stops once it is withdrawn, for the types the
        # platform's own code reads by their code (main.READ_BY_CODE)
        self.read_by_code = dict(read_by_code or {})
        self._keys: dict[str, list[str]] = {}
        self._rows: dict[tuple[str, str], dict[int, VersionRow]] = {}
        for row in rows:
            versions = self._rows.setdefault((row.mtype, row.key), {})
            if not versions:
                self._keys.setdefault(row.mtype, []).append(row.key)
            versions[row.version_no] = row

    # ------------------------------------------------------------ the two reports
    def retire_impact(self, mtype: str, key: str) -> Report:
        """What withdrawing the item would affect. A dependent counts while any
        published version of it that is or will be in force names the item —
        the scheduled ones included, which is what the guard used to miss. What
        reads the item by its key, and what a version that retiring brings back
        needs, is said as well, and never blocks."""
        report = Report(mtype, key, "retire")
        for version, start, edge in self._inbound((mtype, key), self.now):
            ref = Ref(version.mtype, version.key, version.version_no, edge.via, edge.effect,
                      _sentence(edge.subject, edge.predicate, version, start))
            (report.blocking if edge.blocks else report.affected).append(ref)
        # Two levels (D-24): a prompt variant or KPI set may be keyed on an
        # Industry (the master's sector), which exists while any of its
        # sub-industries does. Retiring the last one takes the Industry with it,
        # so what is written for the Industry degrades too. It never blocks:
        # the guard refuses only what a sub-industry is named by.
        sector = self._last_of_sector(key) if mtype == "industry" else ""
        if sector:
            for version, start, edge in self._inbound((mtype, sector), self.now):
                report.affected.append(Ref(
                    version.mtype, version.key, version.version_no, edge.via, edge.effect,
                    _sentence(edge.subject, edge.predicate, version, start)
                    + f", and '{key}' is the last sub-industry of industry '{sector}'"))
        if mtype == "codelist":
            self._governed(report, key)
            report.affected += self._code_users(key, None, self.now)
        if mtype == "prompt" and key in GLOBAL_PROMPT_KEYS:
            report.affected.append(self._house_defaults(key))
        if mtype == "kpi_set":
            report.affected.append(self._kpi_injection(retiring=True))
        # Retiring withdraws the version in force and nothing else. One it only
        # shadows is still published — approving a later-dated version leaves
        # the one before it in service, and nothing retires that one on the day
        # — so it is back in force at once; and a version of the item scheduled
        # to come into force brings it back on its day. Until one does, what
        # reads the item by its key goes without it; and each version that comes
        # back is checked as a publish of it would be.
        current = self._in_force(mtype, key, self.now)
        returning = (self._timeline(mtype, key, self.now, without=current.version_no)
                     if current else [])
        back = returning[0][0] if returning and returning[0][1] is None else None
        if current and not back:
            report.affected += self._withdrawn(current)
        if back:
            report.affected.append(Ref(
                mtype, key, back.version_no, "status", INFORMATIONAL,
                f"its v{back.version_no} is still published, so retiring the version in "
                f"force brings v{back.version_no} back into force"))
        for version, start in returning:
            if start is not None:
                report.affected.append(Ref(
                    mtype, key, version.version_no, "effective_from", INFORMATIONAL,
                    f"its v{version.version_no} comes into force on {_day(start)}, and "
                    "retiring the version in force does not withdraw it"))
        for version, start in returning:
            report.affected += self._returning(version, start)
        report.not_assessed = _not_assessed(mtype, key, "retire")
        return report

    def publish_impact(self, mtype: str, key: str, version: int) -> Report:
        """What publishing `version` would change, against the version it takes
        over from when it comes into force: the one in force then other than
        itself. For a version already in force that is usually none, because
        publishing it retired the one before."""
        candidate = self._rows[(mtype, key)][version]
        starts = max(self.now, _naive(candidate.effective_from)) \
            if candidate.effective_from else self.now
        replaced = self._in_force(mtype, key, starts, without=version)
        before = replaced.payload if replaced else None
        # A first version lists no field changes: every value would read as new,
        # and its summary already says it becomes the first published version
        report = Report(mtype, key, "publish", version=version,
                        replaces=replaced.version_no if replaced else None,
                        effective_from=iso(candidate.effective_from),
                        changes=_changes(mtype, before, candidate.payload or {})
                        if replaced else [])
        # What this version names that will not be in force when it is. Run
        # creation resolves every one of these and fails on a gap, so those
        # block; the rest weaken. Nothing here holds the approval back.
        for edge in _edges(candidate, self.kpi_injection):
            if not edge.outbound or self._in_force(*edge.target, starts):
                continue
            later = next(iter(self._timeline(*edge.target, starts)), None)
            status = (f"is not in force until {_day(later[1])}" if later
                      else "has no published version")
            ref = Ref(edge.target[0], edge.target[1], later[0].version_no if later else None,
                      edge.via, edge.effect, f"this version {edge.outbound}, which {status}")
            (report.blocking if edge.effect == BLOCKS_RUNS else report.affected).append(ref)
        after = candidate.payload or {}
        # A deactivated type drops out of tagging (`published/doctypes` lists
        # active types only) while what names it still does: run creation does
        # not fail on it, so it weakens.
        if mtype == "doctype" and before is not None and before.get("active", True) \
                and not after.get("active", True):
            for dependent, start, edge in self._inbound((mtype, key), starts):
                if edge.effect != INFORMATIONAL:
                    report.affected.append(Ref(
                        dependent.mtype, dependent.key, dependent.version_no, edge.via, DEGRADES,
                        _sentence(edge.subject, edge.predicate, dependent, start) + _DEACTIVATED))
        if mtype == "codelist":
            report.affected += self._code_users(key, _codes_gone(before, after), starts)
        if mtype == "kpi_set":
            report.affected.append(self._kpi_injection(retiring=False))
        # Approving a version that is in force at once retires every other
        # published version of the item, the scheduled ones too
        # (engine.approve); one dated later shadows, for good, each
        # lower-numbered version due on or after its day.
        if candidate.status != "published":
            for other, start in self._timeline(mtype, key, self.now):
                if start is not None and (starts == self.now
                                          or (start >= starts and other.version_no < version)):
                    report.affected.append(Ref(
                        mtype, key, other.version_no, "effective_from", INFORMATIONAL,
                        f"its v{other.version_no}, scheduled to come into force on "
                        f"{_day(start)}, would no longer come into force"))
        report.not_assessed = _not_assessed(mtype, key, "publish")
        return report

    # ------------------------------------------------------------ effective dating
    def _published(self, mtype: str, key: str) -> list[VersionRow]:
        return [v for v in self._rows.get((mtype, key), {}).values() if v.status == "published"]

    def _last_of_sector(self, key: str) -> str:
        """The sector of industry `key` when no other industry in force shares
        it, else "" (D-24: the sector is the Industry level)."""
        current = self._in_force("industry", key, self.now)
        sector = str((current.payload if current else {}).get("sector_code") or "")
        if not sector or sector == key:
            return ""
        for other in self._keys.get("industry", []):
            if other == key:
                continue
            row = self._in_force("industry", other, self.now)
            if row and str((row.payload or {}).get("sector_code") or "") == sector:
                return ""
        return sector

    def _in_force(self, mtype: str, key: str, at: datetime,
                  without: int | None = None) -> VersionRow | None:
        """The version `engine.published_version` resolves at `at`: the highest
        published version_no whose effective_from is unset or not after it."""
        live = [v for v in self._published(mtype, key) if v.version_no != without
                and (v.effective_from is None or _naive(v.effective_from) <= at)]
        return max(live, key=lambda v: v.version_no, default=None)

    def _timeline(self, mtype: str, key: str, since: datetime,
                  without: int | None = None) -> list[tuple[VersionRow, datetime | None]]:
        """The versions in force from `since` on, in the order they take over:
        the one in force at `since` (no date), then each scheduled one that will
        itself come into force, by date. A scheduled version that a higher one
        already shadows on its day never comes into force, so it is left out.
        `without` is a version as good as retired: the timeline a retirement
        leaves."""
        out: list[tuple[VersionRow, datetime | None]] = []
        current = self._in_force(mtype, key, since, without=without)
        if current:
            out.append((current, None))
        scheduled = sorted((v for v in self._published(mtype, key)
                            if v.version_no != without and v.effective_from is not None
                            and _naive(v.effective_from) > since),
                           key=lambda v: (_naive(v.effective_from), v.version_no))
        for version in scheduled:
            start = _naive(version.effective_from)
            taking_over = self._in_force(mtype, key, start, without=without)
            if taking_over and taking_over.version_no == version.version_no:
                out.append((version, start))
        return out

    # ------------------------------------------------------------ references
    def _inbound(self, target: tuple[str, str],
                 since: datetime) -> Iterator[tuple[VersionRow, datetime | None, _Edge]]:
        """Every reference to `target` from a version in force from `since` on.
        Each referrer's reference through one field is said once, by the first
        version on its timeline that makes it: v3 requiring what v2 already
        requires is the same dependent, not a second one."""
        for kind in _REFERRERS.get(target[0], ()):
            for other in self._keys.get(kind, []):
                if (kind, other) == target:
                    continue
                said: set[str] = set()
                for version, start in self._timeline(kind, other, since):
                    for edge in _edges(version, self.kpi_injection):
                        if edge.target == target and edge.via not in said:
                            said.add(edge.via)
                            yield version, start, edge

    def _governed(self, report: Report, key: str) -> None:
        """A code list that template or policy keys are validated against is
        held in service by every published master of that type — one blocker
        for all those in force, worded as the guard always worded it, and one
        of its own for each that is only scheduled."""
        dependent = self.governs.get(key)
        if not dependent:
            return
        via = next((name for kind, name in _CODE_FIELDS.get(key, ()) if kind == dependent), key)
        live = [k for k in self._keys.get(dependent, []) if self._in_force(dependent, k, self.now)]
        if live:
            report.blocking.append(Ref(
                dependent, "", None, via, DEGRADES,
                f"{len(live)} published {dependent}(s) are validated against this list "
                f"({', '.join(sorted(live)[:3])}{'…' if len(live) > 3 else ''})"))
        for other in self._keys.get(dependent, []):
            timeline = [] if other in live else self._timeline(dependent, other, self.now)
            if timeline:
                version, start = timeline[0]
                report.blocking.append(Ref(
                    dependent, other, version.version_no, via, DEGRADES,
                    _sentence(f"{dependent} '{other}'", "is validated against this list",
                              version, start)))

    def _code_users(self, list_key: str, gone: dict[str, str] | None,
                    since: datetime) -> list[Ref]:
        """The masters that name a code of this list.

        With `gone` (code -> "removes" | "deactivates"), a publish: every master
        naming a code the version takes out of use, and every child list's
        active entries filed under one — no one, when it takes none out. With
        None, a retirement: the names that the list's governed type does not
        already account for — a product variant keeps resolving by its key, so
        this is said, not held."""
        retiring = gone is None
        out: list[Ref] = []
        for kind, name in _CODE_FIELDS.get(list_key, ()):
            if retiring and kind == self.governs.get(list_key):
                continue
            for other in self._keys.get(kind, []):
                said: set[str] = set()
                for version, start in self._timeline(kind, other, since):
                    for code in _codes_used(version, name):
                        if code in said or (not retiring and code not in gone):
                            continue
                        said.add(code)
                        subject = (f"prompt variant '{other}'" if kind == "prompt"
                                   else f"{LABEL[kind]} '{other}'")
                        use = f"{_CODE_USE[(kind, name)]} '{code}'"
                        if retiring:
                            out.append(Ref(kind, other, version.version_no, name, INFORMATIONAL,
                                           _sentence(subject, f"{use} from this list",
                                                     version, start)))
                        else:
                            out.append(Ref(kind, other, version.version_no, name, DEGRADES,
                                           _sentence(subject, use, version, start)
                                           + f", which this version {gone[code]}"))
        if retiring:
            return out
        for other in self._keys.get("codelist", []):
            if other == list_key:
                continue
            said = set()
            for version, start in self._timeline("codelist", other, since):
                payload = version.payload or {}
                if payload.get("parent_list") != list_key:
                    continue
                for code, verb in gone.items():
                    filed = sum(1 for e in payload.get("entries") or []
                                if e.get("parent_code") == code and e.get("active", True))
                    if filed and code not in said:
                        said.add(code)
                        out.append(Ref(
                            "codelist", other, version.version_no, "entries.parent_code", DEGRADES,
                            _sentence(f"code list '{other}'",
                                      f"files {filed} {'entry' if filed == 1 else 'entries'} "
                                      f"under '{code}'", version, start)
                            + f", which this version {verb}"))
        return out

    def _house_defaults(self, key: str) -> Ref:
        """The bank's standing rules and each agent's rules are read by key on
        every run, not named by any master: without a published version the
        reader falls back to the house defaults."""
        current = self._in_force("prompt", key, self.now)
        version = current.version_no if current else None
        if key == GLOBAL_PROMPT_KEY:
            return Ref("prompt", key, version, "global_rules", DEGRADES,
                       "every new run falls back to the house defaults in place of the "
                       "bank's standing rules")
        role = _AGENT_ROLE.get(key, key)
        if role == "copilot":
            # the conversational agent, by the name the screens give it
            return Ref("prompt", key, version, "agent_rules", DEGRADES,
                       "the assistant falls back to its house defaults on every memo")
        return Ref("prompt", key, version, "agent_rules", DEGRADES,
                   f"the {_ROLE_WORDS.get(role, role)} agent falls back to its house "
                   "defaults on every new run")

    def _withdrawn(self, current: VersionRow) -> list[Ref]:
        """What reads the item by its key, not through any master, and loses it
        once nothing of the item is in force: a policy's checks, a variant's
        transactions, a type the platform reads by its code. Like the house
        defaults, it weakens and is never refused."""
        mtype, key, p = current.mtype, current.key, current.payload or {}
        if mtype == "policy":
            # an absent check reads as a satisfied one (resolve_checklist)
            n = len(p.get("items") or [])
            if not n:
                return []
            # the country code in capitals, as the screens show it
            runs = ("every new run, for any case," if key == GENERIC_KEY
                    else f"every new run for a case exposed to country {key.upper()}")
            return [Ref("policy", key, current.version_no, "items", DEGRADES,
                        f"{runs} stops checking its {n} item{'s' if n > 1 else ''}")]
        if mtype == "prompt" and is_variant(key):
            # Generation takes the most specific published prompt a transaction
            # matches (variants.candidate_keys). Without this variant, one lower
            # on that ladder may match some of them: below a variant for an
            # industry and a product, another of that industry; below any
            # variant, one written for a product alone.
            base, industry, product = parse_key(key)
            below = ("", industry) if industry and product else ("",)
            others = sorted(k for k in self._keys.get("prompt", [])
                            if k != key and is_variant(k) and base_key(k) == base
                            and parse_key(k)[1] in below
                            and self._in_force("prompt", k, self.now))
            message = (f"new runs for transactions it matches are drafted from the base "
                       f"prompt '{base}' instead")
            if others:
                message += (f", or from another variant of it that matches them "
                            f"({_quoted(others[:3])}{'…' if len(others) > 3 else ''})")
            return [Ref("prompt", key, current.version_no, "section_code", DEGRADES, message)]
        if mtype == "doctype" and key in self.read_by_code:
            return [Ref("doctype", key, current.version_no, "read_by_code", DEGRADES,
                        f"the platform's own code names this type, so "
                        f"{self.read_by_code[key]}")]
        return []

    def _returning(self, version: VersionRow, start: datetime | None) -> list[Ref]:
        """What a version that a retirement brings back into force names that
        will not be in force when it is, checked as a publish of it is checked.
        Said, never refused: retiring withdraws only the version in force, so a
        guard that refused would leave the item impossible to retire."""
        n = version.version_no
        at = start or self.now
        when = (f"which comes into force on {_day(start)}" if start
                else "which retiring brings back into force")
        out: list[Ref] = []
        for edge in _edges(version, self.kpi_injection):
            if not edge.outbound or self._in_force(*edge.target, at):
                continue
            later = next(iter(self._timeline(*edge.target, at)), None)
            status = (f"is not in force until {_day(later[1])}" if later
                      else "has no published version")
            label = LABEL.get(edge.target[0], edge.target[0])
            remedy = (f"publish that {label} before then, or retire v{n} too once it is in force"
                      if start else f"publish that {label}, or retire v{n} too")
            out.append(Ref(edge.target[0], edge.target[1], later[0].version_no if later else None,
                           edge.via, edge.effect,
                           f"its v{n}, {when}, {edge.outbound}, which {status}: {remedy}"))
        return out

    def _kpi_injection(self, retiring: bool) -> Ref:
        """A KPI set reaches a memo only while KPI injection is on, which it
        ships off — so a KPI change is reported with the setting as stored."""
        if not self.kpi_injection:
            return Ref("settings", "kpi_injection_enabled", None, "kpi_injection_enabled",
                       INFORMATIONAL, "KPI injection is off, so no section uses this KPI set now")
        if retiring:
            return Ref("settings", "kpi_injection_enabled", None, "kpi_injection_enabled",
                       DEGRADES, "KPI injection is on, so sections whose prompt asks for the "
                                 "KPI block get none for this industry")
        return Ref("settings", "kpi_injection_enabled", None, "kpi_injection_enabled",
                   INFORMATIONAL, "KPI injection is on, so these metrics reach every section "
                                  "whose prompt asks for the KPI block")


# ---------------------------------------------------------------- the references
def _edges(row: VersionRow, kpi_injection: bool) -> Iterator[_Edge]:
    """Every reference one version makes. The blocking ones are those the retire
    guard has always held, worded as it worded them; a scheduled version says
    the same with its number and its day."""
    p, key = row.payload or {}, row.key
    if row.mtype == "prompt":
        subject = f"prompt '{key}'"
        for code in _unique(p.get("source_doc_types") or []):
            yield _Edge("source_doc_types", ("doctype", code), BLOCKS_RUNS, True, subject,
                        "grounds a section on it", f"grounds a section on document type '{code}'")
        for code in _doc_placeholders(p.get("prompt_text")):
            yield _Edge("prompt_text", ("doctype", code), DEGRADES, False, subject,
                        f"names it in a {{{{doc:{code}}}}} placeholder",
                        f"points a {{{{doc:{code}}}}} placeholder at document type '{code}'")
        if is_variant(key):
            # A variant may only exist where its base does (ADR-0008): retiring
            # the base first would leave a transaction the variant does not
            # match with no prompt at all.
            variant = f"prompt variant '{key}'"
            yield _Edge("section_code", ("prompt", base_key(key)), BLOCKS_RUNS, True, variant,
                        "falls back to it")
            industry = parse_key(key)[1]
            if industry:
                yield _Edge("industry_code", ("industry", industry), DEGRADES, True, variant,
                            "is written for it", f"is written for industry '{industry}'")
    elif row.mtype == "template":
        subject = f"template '{key}'"
        sections = p.get("sections") or []
        for code in _unique(p.get("required_doc_types") or []):
            yield _Edge("required_doc_types", ("doctype", code), BLOCKS_RUNS, True, subject,
                        "requires it", f"requires document type '{code}'")
        for code in _unique(s.get("include_if_doctype") for s in sections):
            yield _Edge("sections.include_if_doctype", ("doctype", code), BLOCKS_RUNS, True,
                        subject, "makes a section conditional on it",
                        f"makes a section conditional on document type '{code}'")
        for code in _unique(s.get("section_code") for s in sections):
            yield _Edge("sections.section_code", ("prompt", code), BLOCKS_RUNS, True, subject,
                        "has it as a section", f"has prompt '{code}' as a section")
        for code in _doc_placeholders(p.get("template_instructions")):
            yield _Edge("template_instructions", ("doctype", code), DEGRADES, False, subject,
                        f"names it in a {{{{doc:{code}}}}} placeholder",
                        f"points a {{{{doc:{code}}}}} placeholder at document type '{code}'")
    elif row.mtype == "kpi_set":
        yield _Edge("industry_code", ("industry", key), DEGRADES, True, "a published KPI set",
                    "is keyed on it", f"is keyed on industry '{key}'")
        by_section: dict[str, list[str]] = {}
        for kpi in p.get("kpis") or []:
            for section in kpi.get("sections") or []:
                by_section.setdefault(section, []).append(kpi.get("code", ""))
        setting = "on" if kpi_injection else "off"
        for section, codes in by_section.items():
            codes = _unique(codes)
            metrics = f"metric{'s' if len(codes) > 1 else ''} {_quoted(codes)}"
            yield _Edge("kpis.sections", ("prompt", section),
                        DEGRADES if kpi_injection else INFORMATIONAL, False, f"KPI set '{key}'",
                        f"assigns {metrics} to this section (KPI injection is {setting})")
    elif row.mtype == "policy":
        by_doctype: dict[str, list[str]] = {}
        for item in p.get("items") or []:
            for code in item.get("evidence_doc_types") or []:
                by_doctype.setdefault(code, []).append(item.get("code", ""))
        for code, items in by_doctype.items():
            items = _unique(items)
            which = f"item{'s' if len(items) > 1 else ''} {_quoted(items)}"
            # the item becomes "cannot assess" without its evidence
            yield _Edge("items.evidence_doc_types", ("doctype", code), DEGRADES, False,
                        f"policy '{key}'", f"uses it as evidence for {which}",
                        f"takes evidence for {which} from document type '{code}'")
    elif row.mtype == "validity":
        # Decided D6 (ADR-0041): never a blocker. The documents already filed
        # under a retired type keep being dated, which is why it is said.
        yield _Edge("doctype_code", ("doctype", p.get("doctype_code") or key), INFORMATIONAL,
                    False, f"validity rule '{key}'",
                    "dates documents of this type, and keeps dating those already filed")
    elif row.mtype == "doctype":
        for section in _unique(p.get("feeds_sections") or []):
            yield _Edge("feeds_sections", ("prompt", section), INFORMATIONAL, False,
                        f"document type '{key}'", "lists it among the sections it feeds")
    elif row.mtype == "codelist":
        parent = p.get("parent_list") or ""
        if parent:
            # document intake checks a child's code against its parent's only
            # while both lists are published
            yield _Edge("parent_list", ("codelist", parent), DEGRADES, False,
                        f"code list '{key}'", "names it as its parent list")


def _codes_used(row: VersionRow, name: str) -> list[str]:
    """The codes one version takes from a code list through one field."""
    p = row.payload or {}
    if name == "products":
        return _unique(p.get("products") or [])
    if name == "product_code":
        product = parse_key(row.key)[2] if is_variant(row.key) else ""
        return [product] if product else []
    if name == "country_code":
        return [] if row.key == GENERIC_KEY else [row.key]
    value = p.get(name) or ""
    return [value] if value and value != ANY else []


def _codes_gone(before: dict | None, after: dict) -> dict[str, str]:
    """The codes a code-list version takes out of use: those it drops, and
    those it deactivates. Intake and the dropdowns offer active entries only."""
    old, new = _entries(before), _entries(after)
    gone = {code: "removes" for code in old if code not in new}
    gone.update({code: "deactivates" for code, entry in new.items()
                 if code in old and old[code].get("active", True)
                 and not entry.get("active", True)})
    return dict(sorted(gone.items()))


# ---------------------------------------------------------------- what changes
def _changes(mtype: str, before: dict | None, after: dict) -> list[dict]:
    """The fields that make a version change matter, against the version it
    takes over from. A first version is given none (`publish_impact`)."""
    b = before or {}
    if mtype == "doctype":
        return _value("active", b.get("active"), after.get("active"))
    if mtype == "prompt":
        return (_listed("source_doc_types", b.get("source_doc_types"),
                        after.get("source_doc_types"))
                + _mapping("checks", b.get("checks"), after.get("checks"))
                + _value("uses_external_context", b.get("uses_external_context"),
                         after.get("uses_external_context")))
    if mtype == "template":
        def sections(p):
            return [s.get("section_code") for s in p.get("sections") or []]

        def conditional(p):
            return [f"{s.get('section_code')} if {s['include_if_doctype']}"
                    for s in p.get("sections") or [] if s.get("include_if_doctype")]
        return (_listed("sections", sections(b), sections(after))
                + _listed("required_doc_types", b.get("required_doc_types"),
                          after.get("required_doc_types"))
                + _listed("sections.include_if_doctype", conditional(b), conditional(after))
                + _value("segment", b.get("segment"), after.get("segment"))
                + _value("relationship", b.get("relationship"), after.get("relationship"))
                + _listed("products", b.get("products"), after.get("products")))
    if mtype == "codelist":
        old, new = _entries(before), _entries(after)
        both = old.keys() & new.keys()
        return (_listed("entries", old, new)
                + _listed("entries.active",
                          [c for c in both if old[c].get("active", True)],
                          [c for c in both if new[c].get("active", True)]))
    if mtype == "industry":
        # what `{{industry_name}}` prints
        return _value("industry_name", b.get("industry_name"), after.get("industry_name"))
    if mtype == "kpi_set":
        return _members("kpis", b.get("kpis"), after.get("kpis"))
    if mtype == "policy":
        return _members("items", b.get("items"), after.get("items"))
    if mtype == "validity":
        return (_value("valid_for", b.get("valid_for"), after.get("valid_for"))
                + _value("unit", b.get("unit"), after.get("unit"))
                + _value("measured_from", b.get("measured_from"), after.get("measured_from")))
    return []


def _listed(name: str, before, after) -> list[dict]:
    old, new = set(before or []), set(after or [])
    change: dict = {"field": name}
    if new - old:
        change["added"] = sorted(new - old)
    if old - new:
        change["removed"] = sorted(old - new)
    return [change] if len(change) > 1 else []


def _value(name: str, before, after) -> list[dict]:
    return [] if before == after else [{"field": name, "before": before, "after": after}]


def _mapping(name: str, before, after) -> list[dict]:
    """Only the keys whose values differ, so a one-switch edit reads as one."""
    if before == after:
        return []
    if not isinstance(before, dict) or not isinstance(after, dict):
        return [{"field": name, "before": before, "after": after}]
    keys = sorted(k for k in before.keys() | after.keys() if before.get(k) != after.get(k))
    return [{"field": name, "before": {k: before.get(k) for k in keys},
             "after": {k: after.get(k) for k in keys}}]


def _members(name: str, before, after) -> list[dict]:
    """A list of coded members (KPI metrics, policy items): which codes come and
    go, then what changed in each one kept."""
    old = {m.get("code"): m for m in before or [] if m.get("code")}
    new = {m.get("code"): m for m in after or [] if m.get("code")}
    out = _listed(name, old, new)
    for code in sorted(old.keys() & new.keys()):
        out += _mapping(f"{name}.{code}", old[code], new[code])
    return out


# ---------------------------------------------------------------- small pieces
def _not_assessed(mtype: str, key: str, change: str) -> list[dict]:
    """What lives outside master-config and this change can reach. Never empty:
    every change reaches something the report cannot read."""
    out = []
    if mtype == "template" or (mtype == "prompt" and change == "retire"
                               and key not in GLOBAL_PROMPT_KEYS and not is_variant(key)):
        out.append(_HOUSE)
    if mtype in ("doctype", "industry", "codelist", "template", "validity"):
        out.append(_CASES)
    if mtype == "policy" and change == "retire":
        # a country policy reaches the cases exposed to its country, which the
        # case says; the generic policy reaches every case, whatever its countries
        out.append(_CASES if key == GENERIC_KEY else _EXPOSED)
    if mtype in ("doctype", "industry", "validity"):
        out.append(_LIBRARY)
    # a run reads no validity rule: the document service applies them
    if mtype != "validity":
        out.append(_IN_FLIGHT)
    if mtype == "doctype" and change == "retire":
        # read_by_code names the readers known; an empty report must not read
        # as "nothing is affected"
        out.append(_PLATFORM)
    return [dict(n) for n in out]


def _sentence(subject: str, predicate: str, version: VersionRow,
              start: datetime | None) -> str:
    """"template 't' requires it", or for a scheduled version
    "template 't' (v2, in force from 2027-01-01) requires it"."""
    when = f" (v{version.version_no}, in force from {_day(start)})" if start else ""
    return f"{subject}{when} {predicate}"


def _entries(payload: dict | None) -> dict[str, dict]:
    return {e.get("code"): e for e in (payload or {}).get("entries") or [] if e.get("code")}


def _doc_placeholders(text: str | None) -> list[str]:
    return _unique(t[4:] for t in find_placeholders(text or "") if t.startswith("doc:"))


def _unique(values) -> list:
    seen: set = set()
    return [v for v in values if v and not (v in seen or seen.add(v))]


def _quoted(values: list[str]) -> str:
    return ", ".join(f"'{v}'" for v in values)


def _day(at: datetime) -> str:
    return _naive(at).date().isoformat()


def _naive(dt: datetime) -> datetime:
    # stored effective dates are naive UTC, as engine.published_version reads them
    return dt.replace(tzinfo=None)
