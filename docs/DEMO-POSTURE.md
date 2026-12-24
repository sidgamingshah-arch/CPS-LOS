# The demo posture

The shipped stack is the demo / test contract: the gateway is PERMISSIVE (a token-less request passes with its
client X-Actor) and every illustrative policy ships off. A demonstration that should look like a bank's own posture
runs ENFORCED, with people signing in, and switches the illustrative policies a demo needs on through the demo
overlay — by two people, through maker-checker, never by editing a seeder.

## 1. Run the gateway ENFORCED

```bash
export HELIX_AUTH_SECRET="$(openssl rand -base64 48)"     # 32 characters or more, the same value config-service signs with
HELIX_AUTH_MODE=ENFORCED docker compose up --build
```

- `HELIX_AUTH_MODE` defaults to `PERMISSIVE` (`docker-compose.yml`, the gateway service).
- Under ENFORCED the gateway needs a bearer on every request, reads included, and strips a client X-Actor. It refuses
  to boot (`GATEWAY_SECRET_FENCE`) on the shipped development secret or one under 32 characters.
- `HELIX_AUTH_ALLOW_DEV_SECRET=true` lifts that fence. It exists for a test suite booting a private ENFORCED gateway
  beside the development stack, never for a demonstration.

## 2. The demo personas

Every seeded persona signs in with the demonstration password listed in [DEMO-USER-MANUAL.md](DEMO-USER-MANUAL.md).
The ones the demo overlay and the overlay suite use:

| Persona | Role | Acts as |
|---|---|---|
| `config.admin` | ACCESS_ADMIN | overlay maker; language requester |
| `config.checker` | ACCESS_ADMIN | overlay master-checker |
| `policy.officer` | POLICY_APPROVER | rule-pack policy signer |
| `model.risk.officer` | MODEL_RISK | previews, preview-acks, model-risk signer |
| `treasury.ops`, `finance.ops` | TREASURY_OPS | FX maker and checker |
| `compliance.officer` | COMPLIANCE | language approver |

## 3. Apply the demo overlay with two people

`config/overlays/demo/manifest.json` (stage `uat`, `illustrative: true`) switches on the illustrative SME eligibility
policy, which ships inactive, in IN-RBI and AE-CBUAE, by a `master-patch` `merge {active: true}` over the live record.

```bash
M=config/overlays/demo/manifest.json
python3 scripts/apply_overlay.py --validate $M
python3 scripts/apply_overlay.py $M --plan --receipt /tmp/demo-receipt.json            # writes nothing to the stack

HELIX_TOKEN=<config.admin's bearer>   python3 scripts/apply_overlay.py $M --role maker          --receipt /tmp/demo-receipt.json
HELIX_TOKEN=<config.checker's bearer> python3 scripts/apply_overlay.py $M --role master-checker --receipt /tmp/demo-receipt.json

python3 scripts/apply_overlay.py $M --check                                             # exit 0 once both records are ACTIVE
```

A bearer comes from `POST /config/api/auth/login {username, password}` (the sign-in screen does the same). The maker
cannot approve their own records: the tool refuses before anything is written, and the server would refuse too.

The demo overlay is `uat` only. `--stage production` reports every step SKIPPED_BY_STAGE, and a production overlay
that still carried an `illustrative:true` payload would be refused at plan time ([OVERLAYS.md](OVERLAYS.md) §5).

## 4. Switching it off again

The policy is switched off the same way: a `master-patch` `merge {active: false}` by a maker, approved by a different
person, or the Master Data screen by the same two people.
