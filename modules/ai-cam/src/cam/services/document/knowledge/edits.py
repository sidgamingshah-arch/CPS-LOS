"""What analysts changed in a finalised memo, cut down to what one notes call
reads (build spec "analysts' edits", section 1.3).

The output service serves each section an analyst changed with its first
draft and its signed text. `plan` compares the two word by word, keeps the
sections whose changes are more than a change of case, spacing, punctuation or
figures, and cuts each change to a passage with a little unchanged text around
it, so that all of it fits one model call. `digest` names what was sent for the
duplicate checks. Pure: no database, no network, no clock.
"""
from __future__ import annotations

import difflib
import hashlib
import json
import re

# changed words a section needs to count as materially changed
MIN_SECTION_WORDS = 3
# unchanged words kept on each side of a change
CONTEXT_WORDS = 12
# characters of one side of one change
MAX_SIDE_CHARS = 1200
# changes sent per section
MAX_CHANGES_PER_SECTION = 8
# sections sent per memo
MAX_SECTIONS_SENT = 16
# characters of each side of a section that are compared
MAX_COMPARE_CHARS = 60000

# the version sources the output service counts as a person's
# (output/lifecycle.py, HUMAN_SOURCES)
HUMAN_SOURCES = ("manual", "chat_suggestion")
# where the two halves of a side that was cut meet
GAP = " … "
# keeps the digest from ever equalling a file's or a memo's: all three share
# the index on live hashes
DIGEST_PREFIX = b"analyst_edits\n"
COUNT_KEYS = ("sections_total", "sections_changed", "sections_sent", "words_changed",
              "changes_sent", "changes_dropped", "fixed_format_skipped", "sections_cut",
              "chars")

# A word's leading and trailing punctuation. The trailing run is tried from its
# first character only (FX2T-1's sweep): `\W+$` alone was tried from every place
# in a run of punctuation inside a word, so its time grew with the square of the
# run (16,000 dashes took 1.4 s). The keys are the same.
_EDGES = re.compile(r"^\W+|(?<!\W)\W+$")
_LETTER = re.compile(r"[^\W\d_]")


def _whole(value) -> int:
    if isinstance(value, bool):
        return 0
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _order(section: dict):
    order = section.get("order")
    return order if isinstance(order, (int, float)) and not isinstance(order, bool) else 0


def _words(text: str) -> tuple[list[str], list[str], bool]:
    """The words of the text's first MAX_COMPARE_CHARS characters, the keys
    they are compared by, and whether the text was longer. A key is the word
    case-folded without its leading and trailing punctuation; a word whose key
    is empty (a dash, a bullet, a table bar) is dropped."""
    text = text or ""
    words: list[str] = []
    keys: list[str] = []
    for word in text[:MAX_COMPARE_CHARS].split():
        key = _EDGES.sub("", word).casefold()
        if key:
            words.append(word)
            keys.append(key)
    return words, keys, len(text) > MAX_COMPARE_CHARS


def _lettered(keys: list[str]) -> int:
    """Words that hold a letter: a figure alone is no changed word."""
    return sum(1 for key in keys if _LETTER.search(key))


def _changed(opcodes, draft_keys: list[str], final_keys: list[str]) -> int:
    return sum(_lettered(draft_keys[i1:i2]) + _lettered(final_keys[j1:j2])
               for tag, i1, i2, j1, j2 in opcodes if tag != "equal")


def _cut(text: str, limit: int) -> str:
    """`text` in at most `limit` characters: its first and last halves, each
    ending at a word boundary, joined by GAP."""
    if len(text) <= limit:
        return text
    if limit <= len(GAP):
        return text[:max(0, limit)]
    half = (limit - len(GAP)) // 2
    head = text[:half]
    if not text[half].isspace() and " " in head:
        head = head[:head.rindex(" ")]
    tail = text[len(text) - half:]
    if not text[len(text) - half - 1].isspace() and " " in tail:
        tail = tail[tail.index(" ") + 1:]
    return head.rstrip() + GAP + tail.lstrip()


def _counted(position: int, section: dict, skip_codes, counts: dict) -> dict | None:
    """One section, compared, when it can count (spec §1.3 steps 1 to 4)."""
    code = str(section.get("section_code") or "")
    draft, final = section.get("draft"), section.get("final")
    if not code or code in skip_codes or not isinstance(draft, dict) \
            or not isinstance(final, dict):
        return None
    if _whole(section.get("human_versions")) < 1:
        return None
    if final.get("source") not in HUMAN_SOURCES:
        # the model wrote the signed text, so none of it is an analyst's
        return None
    if section.get("fixed_format"):
        # a set layout filled with the deal's own values
        counts["fixed_format_skipped"] += 1
        return None
    draft_words, draft_keys, draft_cut = _words(str(draft.get("content") or ""))
    final_words, final_keys, final_cut = _words(str(final.get("content") or ""))
    if draft_cut or final_cut:
        counts["sections_cut"] += 1
    matcher = difflib.SequenceMatcher(None, draft_keys, final_keys, autojunk=False)
    changed = _changed(matcher.get_opcodes(), draft_keys, final_keys)
    if changed < MIN_SECTION_WORDS:
        return None
    return {"position": position, "code": code, "name": str(section.get("name") or code),
            "changed": changed, "matcher": matcher, "draft_words": draft_words,
            "final_words": final_words, "draft_keys": draft_keys, "final_keys": final_keys}


def _changes(entry: dict, share: int, side: int, counts: dict) -> list[dict]:
    """A section's changes, in order, while they fit its share of the budget
    (spec §1.3 steps 7 and 8). A change of figures alone is not sent."""
    out: list[dict] = []
    used, full = 0, False
    for group in entry["matcher"].get_grouped_opcodes(CONTEXT_WORDS):
        if not _changed(group, entry["draft_keys"], entry["final_keys"]):
            continue
        if full or len(out) >= MAX_CHANGES_PER_SECTION:
            counts["changes_dropped"] += 1
            continue
        change = {"draft": _cut(" ".join(entry["draft_words"][group[0][1]:group[-1][2]]), side),
                  "signed": _cut(" ".join(entry["final_words"][group[0][3]:group[-1][4]]),
                                 side)}
        size = len(change["draft"]) + len(change["signed"])
        if used + size > share:
            full = True
            counts["changes_dropped"] += 1
            continue
        out.append(change)
        used += size
    counts["changes_sent"] += len(out)
    counts["chars"] += used
    return out


def plan(memo: dict, *, min_words: int, budget_chars: int, skip_codes: tuple) -> dict:
    """`{"outcome", "sections", "counts"}` for the output service's answer for
    one finalised memo (spec §1.2). `outcome` is `no_edits` when no section
    changed materially, `below_threshold` when the changed words across the
    memo are fewer than `min_words`, else `ok`. Only an `ok` plan has sections:
    `[{"code", "name", "changes": [{"draft", "signed"}]}]`. The counts are
    numbers only."""
    memo = memo if isinstance(memo, dict) else {}
    counts = dict.fromkeys(COUNT_KEYS, 0)
    counts["sections_total"] = _whole(memo.get("sections_total"))
    sections = [s for s in memo.get("sections") or [] if isinstance(s, dict)]
    counted = []
    for position, section in enumerate(sorted(sections, key=_order)):
        entry = _counted(position, section, skip_codes, counts)
        if entry is not None:
            counted.append(entry)
    counts["sections_changed"] = len(counted)
    counts["words_changed"] = sum(entry["changed"] for entry in counted)
    if not counted:
        return {"outcome": "no_edits", "sections": [], "counts": counts}
    if counts["words_changed"] < min_words:
        return {"outcome": "below_threshold", "sections": [], "counts": counts}
    # the most changed, ties by memo order, listed in memo order
    chosen = sorted(counted, key=lambda e: (-e["changed"], e["position"]))[:MAX_SECTIONS_SENT]
    chosen.sort(key=lambda e: e["position"])
    share = max(0, budget_chars) // len(chosen)
    side = min(MAX_SIDE_CHARS, share // 2)
    out = [{"code": entry["code"], "name": entry["name"],
            "changes": _changes(entry, share, side, counts)} for entry in chosen]
    counts["sections_sent"] = len(out)
    return {"outcome": "ok", "sections": out, "counts": counts}


def digest(cam_id: str, sections: list) -> tuple[str, int]:
    """The sha256 that names what was sent, and its size in bytes."""
    data = json.dumps({"cam_id": cam_id, "sections": sections}, sort_keys=True,
                      ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(DIGEST_PREFIX + data).hexdigest(), len(data)
