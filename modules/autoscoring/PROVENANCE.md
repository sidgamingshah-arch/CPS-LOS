# autoscoring — CPS module

Imported into CPS from `sidgamingshah-arch/AI-Model-scoring` at commit `48f5fb2` (branch `claude/credit-rating-workbench-rp74ta`). The source repository is not modified; this copy is part of the CPS product and evolves here.

## CPS changes

- Step 3b (config half), PD configuration engine: added the read-only route `GET /api/models/{code}/config/{id}/cps-calibration` (`config_service.cps_calibration`, `tests/test_cps_calibration.py`). It serves a PUBLISHED revision's grade scale and PDs, its `config_hash`, a `calibration_hash` over `[{grade, pd}]`, its `created_by` / `published_by`, and whether a later published revision supersedes it. It writes nothing. The publish path, the approver routes and embedded-mode authentication are unchanged; CPS never publishes here.
