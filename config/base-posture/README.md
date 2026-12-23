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

```json
{
  "contract": "helix.base-posture/1",
  "lane": "u1-a",
  "inForce": [
    {"kind": "master", "type": "JURISDICTION_AVAILABILITY", "key": "*", "reason": "…"},
    {"kind": "master", "type": "CP_MASTER", "key": "TERM_LOAN", "jurisdiction": "IN-RBI", "reason": "…"},
    {"kind": "pack", "jurisdiction": "IN-RBI", "type": "*", "reason": "…"}
  ]
}
```

- `master`: `type` (or `*`), `key` (or `*`), optional `jurisdiction` (or `*`; absent = any).
- `pack`: `jurisdiction` (or `*`) and `type` (or `*`).
- `reason`: why the seed is in force as shipped. Required, never blank.

## Running it

- `python3 scripts/e2e_base_posture.py` — the seeded posture (any point of a regression run; it writes nothing).
- `python3 scripts/e2e_base_posture.py --live` — the current ACTIVE state, run first on a merged, untouched stack.

It reads config-service's SQLite store (`$HELIX_DATA_DIR/config.db`, read-only) to enumerate the seeds; a store it cannot
read is a FAIL.
