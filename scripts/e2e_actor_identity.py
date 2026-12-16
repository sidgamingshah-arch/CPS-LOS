#!/usr/bin/env python3
"""
Actor identity canonicalisation — every maker-checker gate in the platform — e2e.

THE DEFECT (reproduced live by a verifier against the shipped build, then closed)
  Every segregation-of-duties gate in Helix is ultimately one comparison,
  `actor.equalsIgnoreCase(storedName)`, and every one of them was handed the
  X-Actor header verbatim. An actor name carrying a trailing U+00A0 NO-BREAK
  SPACE is therefore:
      * NAMED ENOUGH to pass the "a named human is required" guard, because
        String.isBlank() uses Character.isWhitespace, which answers false for a
        NON-BREAKING space by definition; and
      * DIFFERENT ENOUGH to miss the equality check, which is the whole of a
        maker-checker pair.
  So one operator could perform both halves of a two-human act by sending their
  own name twice, the second time with one invisible byte appended. U+00A0 is
  0xA0 in ISO-8859-1 — exactly how a servlet container decodes header bytes — so
  any HTTP client can send it. Leading/trailing ASCII spaces were already
  stripped as HTTP optional-whitespace and correctly refused, which is what made
  U+00A0 the live vector rather than a theoretical one.

  Worse than evasion: the raw string was also PERSISTED and stamped on the audit
  trail, so a successful bypass wrote a record that renders identically to the
  real person's name in every UI. The trail positively asserted that the
  forbidden act had been performed legitimately.

WHY THIS SUITE IS NOT ABOUT ONE SCREEN
  The fix is at INGRESS — ActorHeaderCanonicalisationFilter in helix-common,
  registered unconditionally in every profile of every service — not at the
  comparison sites. There are ~70 actor comparisons across nine services, and a
  fix applied at each is a fix the next comparison someone writes will not have.
  So this suite attacks a gate that needs NO deal fixture (config-service's
  master maker-checker) and then proves the SAME guarantee is present in every
  other service through a universal helix-common write path. A fix that had been
  applied to the one screen where the defect was found would fail §5.

  Note the secure-profile interaction: AuthenticatedActorHeaderFilter already
  replaced a client X-Actor with the authenticated principal, but ONLY under the
  oidc / ldap profiles. The default profile — the one the regression, the demo
  and any evaluation deployment run under — had no normalisation at all.

WHAT WOULD HAVE TO BREAK (every assertion is falsifiable)
  * Deleting the filter registration, or reverting ActorIdentity.canonicalise to
    String.strip(), makes §2's U+00A0 approval return 200 and the record ACTIVE.
  * Dropping the FORMAT/CONTROL branch makes §2's soft-hyphen and NEL approvals
    succeed (NFKC does not fold either of them away).
  * Normalising BEFORE removing the invisibles — the first version of this fix —
    makes §2's INTERIOR U+00A0 approval succeed, because NFKC turns it into a real
    word break and the gate then sees a different name.
  * §3 is the non-vacuity guard: a genuinely different human must still approve,
    so §2 cannot pass by the gate being broken shut.
  * §1 pins that the canonical form is what is PERSISTED, so the trail cannot
    keep rendering the attacker's raw string even where the gate now refuses it.
  * §4 pins that an actor of nothing but invisible characters names NOBODY, so
    canonicalisation cannot be mistaken for authorisation.
  * §5 fails if the guarantee is local to config-service.

REPEATABILITY (run twice against ONE database)
  Every recordKey is stamped per run (HXAI<stamp>), so run 2 never collides with
  run 1 and never finds its own earlier record. The type is EMAIL_TEMPLATE under
  a stamped key, which NOTHING resolves — no selector, no jurisdiction profile
  and no notification path reads these keys — so an ACTIVE record left by §3 is
  inert for every other suite. No shipped master is submitted, approved,
  rejected or read for mutation.
"""
import datetime
import json
import sys
import urllib.error
import urllib.request

GW = "http://localhost:8080"
PASS, FAIL = 0, 0
STAMP = datetime.datetime.now().strftime("%H%M%S%f")[:10]

# An HTTP header is decoded as ISO-8859-1 by the servlet container, so the vectors that
# can actually ARRIVE through X-Actor are the ones with a latin-1 byte. That is the whole
# reason U+00A0 was the live exploit and not a theoretical one, and it is why this suite
# attacks with latin-1 characters only: urllib refuses to encode anything else into a
# header, exactly as a conforming client would.
NBSP = "\u00a0"        # 0xA0 NO-BREAK SPACE  - category Zs; strip() does NOT remove it
SHY = "\u00ad"         # 0xAD SOFT HYPHEN     - category Cf; invisible, and latin-1
NEL = "\u0085"         # 0x85 NEXT LINE       - category Cc; invisible, and latin-1
# NOT sendable through a header (no latin-1 byte), so not an attack surface here:
# U+200B ZWSP, U+FEFF BOM, U+FF41 fullwidth "a". ActorIdentity handles them for the
# AUTHENTICATED-PRINCIPAL path, where an identity provider can supply them; the ORDER of
# its steps is what section 2's interior-U+00A0 case pins.

MAKER = "alpha.maker"
CHECKER = "beta.checker"

# Every service that carries helix-common, so §5 proves the guarantee is the
# library's and not one service's.
SERVICES = ["config", "counterparty", "origination", "risk", "decision",
            "portfolio", "copilot", "limits", "workflow"]


def call(method, path, body=None, actor=None, raw_actor=None):
    """raw_actor goes on the wire verbatim — that is the whole point of this suite."""
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(GW + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    a = raw_actor if raw_actor is not None else actor
    if a is not None:
        req.add_header("X-Actor", a)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            txt = r.read().decode()
            return r.status, (json.loads(txt) if txt else None)
    except urllib.error.HTTPError as e:
        txt = e.read().decode()
        try:
            return e.code, json.loads(txt) if txt else None
        except Exception:
            return e.code, txt
    except Exception as e:                       # noqa: BLE001 - reported, never swallowed
        return 0, f"{type(e).__name__}: {e}"


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  PASS  {name}")
    else:
        FAIL += 1
        print(f"  FAIL  {name}  {detail}")


def must(st, b, label, status=200):
    if st != status:
        print(f"  ERROR {label}: HTTP {st} {b}")
        sys.exit(1)
    return b


def submit(key_suffix, maker):
    """A fresh PENDING_APPROVAL master record, made by `maker`. Returns its id."""
    key = f"HXAI{STAMP}_{key_suffix}"
    st, rec = call("POST", "/config/api/masters/EMAIL_TEMPLATE", {
        "recordKey": key,
        "payload": {"subject": "actor-identity probe", "body": "inert fixture"},
    }, actor=maker)
    rec = must(st, rec, f"submit {key}")
    return (rec or {}).get("id"), key


print(f"== actor identity canonicalisation (stamp {STAMP}) ==")

# ============================================================ 1. INGRESS
print("\n== 1. The canonical form is what the service PERSISTS, not the raw header ==")
rid, rkey = submit("persist", MAKER + NBSP)
# /history, not /{type}/{key}: the latter serves ACTIVE records only and this one is
# deliberately left PENDING_APPROVAL (an approved fixture would be a live master record).
st, rec = call("GET", f"/config/api/masters/EMAIL_TEMPLATE/{rkey}/history")
rec = must(st, rec, "read back the submitted record")
row = rec[-1] if isinstance(rec, list) and rec else rec
check("a maker name sent with a trailing U+00A0 is stored CANONICALLY",
      (row or {}).get("maker") == MAKER,
      f"stored maker={(row or {}).get('maker')!r}")
# The trail must not render the attacker's raw string either: a gate that refused
# the act while the trail recorded the raw name would still leave a record that
# reads as the real person.
st, aud = call("GET", "/config/api/audit")
aud = aud if isinstance(aud, list) else []
raw_actors = [e for e in aud if isinstance(e.get("actor"), str)
              and any(c in e["actor"] for c in (NBSP, SHY, NEL))]
check("NO audit event anywhere in config-service carries an invisible character in its actor",
      not raw_actors, str([e.get("actor") for e in raw_actors][:5]))

# ============================================================ 2. THE EXPLOIT
print("\n== 2. THE EXPLOIT: the maker cannot become the checker by disguising their name ==")
rid2, rkey2 = submit("exploit", MAKER)

st, blocked = call("POST", f"/config/api/masters/records/{rid2}/approve", actor=MAKER)
check("CONTROL — the maker approving under their own exact name is refused (403)",
      st == 403, f"HTTP {st} {blocked}")

st, upper = call("POST", f"/config/api/masters/records/{rid2}/approve", actor=MAKER.upper())
check("CONTROL — a case variant is refused (the comparison was always case-insensitive)",
      st == 403, f"HTTP {st} {upper}")

st, nb = call("POST", f"/config/api/masters/records/{rid2}/approve", raw_actor=MAKER + NBSP)
check("THE DEFECT — a trailing U+00A0 NO-BREAK SPACE is refused (403, was 200)",
      st == 403, f"HTTP {st} {nb}")

st, shy = call("POST", f"/config/api/masters/records/{rid2}/approve", raw_actor=MAKER + SHY)
check("a trailing U+00AD SOFT HYPHEN is refused (invisible, category Cf, latin-1 sendable)",
      st == 403, f"HTTP {st} {shy}")

st, nel = call("POST", f"/config/api/masters/records/{rid2}/approve", raw_actor=NEL + MAKER)
check("a LEADING U+0085 NEXT LINE control is refused",
      st == 403, f"HTTP {st} {nel}")

# THE CASE THAT CAUGHT THE FIRST VERSION OF THIS FIX. Canonicalising by NFKC FIRST
# folds an interior U+00A0 onto an ordinary space, turning "alpha.<NBSP>maker" into
# "alpha. maker" — which the comparison then correctly reads as a DIFFERENT name,
# so the gate opens for a string that renders indistinguishably from the real one.
# Only removing the invisible BEFORE normalising closes it. This assertion failed,
# with the record going ACTIVE under checker "alpha. maker", until it did.
st, inner = call("POST", f"/config/api/masters/records/{rid2}/approve",
                 raw_actor=MAKER.replace(".", "." + NBSP))
check("an INTERIOR U+00A0 is refused — it is REMOVED, not folded into a word break",
      st == 403, f"HTTP {st} {inner}")

st, both = call("POST", f"/config/api/masters/records/{rid2}/approve",
                raw_actor=NBSP + MAKER.replace(".", SHY + ".") + NBSP + SHY)
check("a name salted with several invisibles at once is refused",
      st == 403, f"HTTP {st} {both}")

# The record must still be exactly where it was — six refusals changed nothing.
st, after = call("GET", f"/config/api/masters/EMAIL_TEMPLATE/{rkey2}/history")
after = must(st, after, "read back after the refusals")
arow = after[-1] if isinstance(after, list) and after else after
check("after SIX refused approvals the record is still PENDING_APPROVAL with no checker",
      (arow or {}).get("status") == "PENDING_APPROVAL" and not (arow or {}).get("checker"),
      f"status={(arow or {}).get('status')} checker={(arow or {}).get('checker')!r}")

# ============================================================ 3. NON-VACUITY
print("\n== 3. NON-VACUITY: a genuinely different human still approves ==")
st, ok = call("POST", f"/config/api/masters/records/{rid2}/approve", actor=CHECKER)
check("a second named human approves the same record (200 -> ACTIVE)",
      st == 200 and (ok or {}).get("status") == "ACTIVE", f"HTTP {st} {ok}")
check("and the checker is recorded as the second human, not the maker",
      (ok or {}).get("checker") == CHECKER and (ok or {}).get("maker") == MAKER,
      f"maker={(ok or {}).get('maker')!r} checker={(ok or {}).get('checker')!r}")
# Canonicalisation must not have smuggled the two identities together.
check("maker and checker remain DIFFERENT strings after canonicalisation",
      (ok or {}).get("maker") != (ok or {}).get("checker"), str(ok))

# ============================================================ 4. NAMED NOBODY
print("\n== 4. An actor of nothing but invisible characters names NOBODY ==")
st, ghost = call("POST", "/config/api/masters/EMAIL_TEMPLATE", {
    "recordKey": f"HXAI{STAMP}_ghost",
    "payload": {"subject": "ghost", "body": "inert"},
}, raw_actor=NBSP + SHY + NEL)
# The submit endpoint defaults a MISSING header to "master.maker", so the contract
# here is narrow and precise: whatever the service does, it must NOT end up
# attributing the record to a person-shaped name made of invisible bytes.
if st == 200:
    check("a record submitted under an all-invisible actor is NOT attributed to one",
          (ghost or {}).get("maker") in (None, "", "master.maker"),
          f"maker={(ghost or {}).get('maker')!r}")
else:
    check("an all-invisible actor is refused outright (4xx)", 400 <= st < 500, f"HTTP {st} {ghost}")
check("canonicalising an actor is not the same as authorising one",
      st != 500, f"HTTP {st} {ghost}")

# ============================================================ 5. EVERY SERVICE
print("\n== 5. The guarantee is helix-common's, so EVERY service has it ==")
# A universal write path: helix-common's query threads exist in every service that
# includes the library, and each stamps X-Actor onto its own audit trail. If the
# canonicalisation had been applied in one service's own code it would fail here.
covered, canonical = 0, 0
for svc in SERVICES:
    st, t = call("POST", f"/{svc}/api/queries", {
        "channel": "INTERNAL",
        "subjectType": "ActorIdentityProbe",
        "subjectRef": f"HXAI{STAMP}-{svc}",
        "topic": "actor canonicalisation probe",
        "question": "does this service canonicalise X-Actor at ingress?",
    }, raw_actor=f"probe.{svc}{NBSP}")
    if st != 200:
        check(f"[{svc}] the universal query write is reachable", False, f"HTTP {st} {t}")
        continue
    covered += 1
    raised = ((t or {}).get("thread") or {}).get("raisedBy")
    ok = raised == f"probe.{svc}"
    if ok:
        canonical += 1
    check(f"[{svc}] a U+00A0-suffixed actor is canonicalised at ingress",
          ok, f"raisedBy={raised!r}")
check("every service carrying helix-common canonicalises the actor (none left out)",
      covered == len(SERVICES) and canonical == covered,
      f"{canonical}/{covered} canonical of {len(SERVICES)} services")

print(f"\n== actor identity canonicalisation e2e: {PASS} passed, {FAIL} failed ==")
sys.exit(1 if FAIL else 0)
