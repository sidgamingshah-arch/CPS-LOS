# Base posture declarations

`scripts/e2e_base_posture.py` (U1a) classifies every seeded master record and rule pack by its SEEDED version — the
version the seeder's principal wrote (`seed.maker` for a master record; `createdBy "seed"` for a rule pack, in force at
seed only when it carries the seed signers' two signatures). Classes, the first that applies:

| Class | Meaning |
|---|---|
| `ILLUSTRATIVE` | not in force, and marked illustrative (payload `illustrative: true`, or a pack code naming it) |
| `SHIPPED_OFF` | not in force (a pack unsigned or inactive; a master whose payload says `active`, `enabled`, `intakeEnabled` or `approved` false) |
| `JURISDICTION_SCOPED` | in force for one jurisdiction only (a master record with a jurisdiction; every rule pack) |
| `IN_FORCE` | in force everywhere |

Every seed that is in force (`IN_FORCE` or `JURISDICTION_SCOPED`: ACTIVE and read by a running path) must be declared
here, with a reason. A declaration that matches no in-force seed fails the suite too, so a stale line cannot hide a
removed seed.

## The files

`in-force.d/<lane>.json`, one per lane or week (`u1-a.json`, `u1-b.json`, …). A lane adds ONLY its own file, listing
every seed it adds that is in force. The suite reads the whole directory.

Each file is one `helix.base-posture/1` document. One entry names exactly ONE seed, matched exactly: there is no
wildcard, so a new in-force seed needs its own entry and reason, and an entry naming a seed that is gone fails as stale.

```json
{
  "contract": "helix.base-posture/1",
  "lane": "u1-a",
  "inForce": [
    {"kind": "master", "type": "LANGUAGE", "key": "en", "reason": "the shipped language: the code's own text"},
    {"kind": "master", "type": "CP_MASTER", "key": "TERM_LOAN", "jurisdiction": "IN-RBI", "reason": "the seeded conditions precedent of a term loan under IN-RBI"},
    {"kind": "pack", "jurisdiction": "IN-RBI", "type": "PRICING", "code": "rbi_pricing_v1", "reason": "the seeded RAROC pricing pack of IN-RBI, dual-signed at seed"}
  ]
}
```

- `contract`: exactly `helix.base-posture/1`. `inForce`: the list of entries. `lane`: the lane or week that owns the file.
- A `master` entry: `type` and `key`, both exact. `jurisdiction` is optional and exact: absent means the GLOBAL record
  (no jurisdiction), never "any jurisdiction"; a record held per jurisdiction needs one entry per jurisdiction.
- A `pack` entry: `jurisdiction`, `type` and `code`, all exact. It names the pack LINE (every version of that code), not
  one version.
- `reason`: why the seed is in force as shipped. Required on every entry, never blank.
- No `*` anywhere: in `type`, `key`, `jurisdiction` or `code` it is refused, and the file is reported as not well formed.

A seeded pack that shipped dual-signed and was later signed again by people (an earlier suite re-signs the seeded
`rbi_pricing_v1`) is still matched: its entry is not stale.

These files declare what BASE seeds, nothing else. Under `--live`, every ACTIVE pack is in force, whoever drafted it. A
person-drafted v2 of a seeded line is covered by that line's entry (an entry names the line, every version). A
person-drafted NEW line that `--live` reports undeclared is a finding for that deployment's owner to review; it is not
added here, since base does not ship it and the seeded mode would then read its entry as stale.

`python3 scripts/e2e_base_posture.py --selftest` (no stack) checks that the example above is a document the suite
accepts, and that a wildcard, a pack entry without `code`, a master entry without `key` or a blank reason is refused.

## Running it

- `python3 scripts/e2e_base_posture.py` — the seeded posture (any point of a regression run; it writes nothing).
- `python3 scripts/e2e_base_posture.py --live` — the current ACTIVE state, run first on a merged, untouched stack.

It reads config-service's SQLite store (`$HELIX_DATA_DIR/config.db`, read-only) to enumerate the seeds; a store it cannot
read is a FAIL.
