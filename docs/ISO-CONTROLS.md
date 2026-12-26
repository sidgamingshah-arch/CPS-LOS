# ISO/IEC 27001 and ISO/IEC 42001: where this repository holds evidence

**What this is.** A product self-assessment of where this repository holds evidence for each control of
ISO/IEC 27001:2022 Annex A and ISO/IEC 42001:2023 Annex A. It is **not** a certification, an audit opinion or a
statement of applicability; a bank's auditor decides those against the bank's own ISMS and AI management system.

**How to read it.**

- **Organisational, people and physical controls are largely the bank's** ISMS / AIMS: the bank operates Helix, so
  most controls are the bank's to operate even where the product supplies a mechanism.
- **Owner** is `PRODUCT` (the repository implements it), `BANK` (the operator's), or `SHARED` (the product supplies a
  mechanism the bank must configure, operate or extend).
- **Status** is `EVIDENCED` (an executable check in this repository proves the product's part: a suite registered in
  `scripts/run_regression.py`, a script a CI workflow runs, or a CI job), `PARTLY_EVIDENCED` (documentation or code
  only, or the product's part is a fraction of the control), or `NOT_EVIDENCED`.
- **`NOT_EVIDENCED` means this repository holds nothing for the control,** not that the bank lacks it. Such a row cites
  nothing and says who would hold the evidence.
- **Evidence** is backticked tokens: a path (optionally `:line` or `§n`), a suite `e2e_*`, or a CI job `ci:<job>`.
  Each was checked by opening it; no row is marked from a feature's name. `python3 scripts/check_iso_controls.py`
  checks the tokens resolve and the rules above hold.
- **As of the commit the file is read at.** Work merged later updates the rows it touches.
- **No text of either standard is reproduced.** Each row gives the control's id and a short label of our own (eight
  words at most); the standard is the reference for what each control requires.

## ISO/IEC 27001:2022 Annex A

| Control | Label | Owner | Status | Evidence | Note |
|---|---|---|---|---|---|
| 5.1 | Security policies set and approved | BANK | NOT_EVIDENCED | | The bank's ISMS holds its policies. |
| 5.2 | Security roles and responsibilities defined | BANK | NOT_EVIDENCED | | The bank's ISMS assigns the roles. |
| 5.3 | Conflicting duties kept apart | SHARED | EVIDENCED | `e2e_masters` `e2e_rbac_gates` `e2e_pricing_proposal_acts` `CLAUDE.md` | Maker-checker is enforced server-side across masters, packs and gates; the bank assigns who holds which role. |
| 5.4 | Management backs security duties | BANK | NOT_EVIDENCED | | The bank's management holds this. |
| 5.5 | Contact with authorities | BANK | NOT_EVIDENCED | | The bank's compliance function holds this. |
| 5.6 | Contact with specialist groups | BANK | NOT_EVIDENCED | | The bank's security function holds this. |
| 5.7 | Threat intelligence gathered | BANK | NOT_EVIDENCED | | The bank's security operations hold this. |
| 5.8 | Security in project work | SHARED | PARTLY_EVIDENCED | `docs/handoff` `docs/KNOWN-DEFECTS.md` | Each delivery round records its security decisions and open questions; the bank's project governance is its own. |
| 5.9 | Inventory of information assets | SHARED | EVIDENCED | `e2e_data_protection` `sbom/helix-maven.cdx.json` `sbom/helix-frontend.cdx.json` | Each service declares its personal-data inventory; the SBOM lists the software components. The bank's asset register is its own. |
| 5.10 | Acceptable use of information | BANK | NOT_EVIDENCED | | The bank's acceptable-use policy holds this. |
| 5.11 | Assets returned on leaving | BANK | NOT_EVIDENCED | | The bank's HR and IT processes hold this. |
| 5.12 | Information classified | SHARED | PARTLY_EVIDENCED | `helix-common/src/main/java/com/helix/common/privacy/DataProtection.java` | Personal-data categories are declared in code; a classification scheme is the bank's. |
| 5.13 | Information labelled | SHARED | PARTLY_EVIDENCED | `e2e_document_integrity` | Watermarked document copies exist; labelling rules are the bank's. |
| 5.14 | Information transfer protected | SHARED | EVIDENCED | `e2e_cbs_writeback` `e2e_connector_hub` `e2e_security_extras` | Outbound transfers go only to approved hosts; protected exports are password-protected. Transfer agreements are the bank's. |
| 5.15 | Access control rules | SHARED | EVIDENCED | `e2e_rbac` `e2e_rbac_config` `helix-common/src/main/java/com/helix/common/rbac/ActorDirectory.java` | Role-based access fails closed; the bank defines who holds each role. |
| 5.16 | Identities managed through their life | SHARED | PARTLY_EVIDENCED | `e2e_actor_identity` `e2e_auth_sso` `e2e_user_admin` | The product resolves identities from the directory or the bank's identity provider, and the joiner / mover / leaver of a built-in identity is one act proposed and approved by two access administrators. Who joins, moves and leaves is the bank's. |
| 5.17 | Authentication secrets handled | SHARED | EVIDENCED | `e2e_login_hardening` `e2e_client_credentials` `e2e_auth_session` | Client secrets are shown once and kept as hashes; tokens are revocable. Password policy under the bank's identity provider is the bank's. |
| 5.18 | Access rights granted and reviewed | SHARED | PARTLY_EVIDENCED | `e2e_rbac_config` `e2e_user_admin` | Role grants are maker-checker master records, and a user change that grants or removes a role takes effect only on a second access administrator's approval; periodic access review is the bank's. |
| 5.19 | Supplier security managed | BANK | NOT_EVIDENCED | | The bank's supplier management holds this. |
| 5.20 | Security in supplier agreements | BANK | NOT_EVIDENCED | | The bank's contracts hold this. |
| 5.21 | ICT supply chain controlled | PRODUCT | EVIDENCED | `ci:supply-chain` `ci:dependency-audit` `scripts/check_pinned_supply_chain.py` `sbom/helix-maven.cdx.json` | Every action, base image and chart image is pinned by digest; dependencies are audited in CI. |
| 5.22 | Supplier services monitored | SHARED | PARTLY_EVIDENCED | `e2e_connector_hub` | External data providers are called through one hub with a call log, quota and cost; supplier reviews are the bank's. |
| 5.23 | Cloud service use secured | SHARED | EVIDENCED | `ci:deploy-perf-static` `e2e_deploy_templates` `e2e_deploy_k8s` `docs/DEPLOYMENT-AWS.md` `docs/DEPLOYMENT-K8S.md` | The AWS reference (CI job and suite) and the Kubernetes reference (suite) are linted offline; the bank's cloud governance is its own. |
| 5.24 | Incident management prepared | BANK | NOT_EVIDENCED | | The bank's incident process holds this. |
| 5.25 | Security events assessed | BANK | NOT_EVIDENCED | | The bank's security operations hold this. |
| 5.26 | Incidents responded to | BANK | NOT_EVIDENCED | | The bank's incident process holds this. |
| 5.27 | Lessons taken from incidents | BANK | NOT_EVIDENCED | | The bank's incident process holds this. |
| 5.28 | Evidence collected and kept | SHARED | EVIDENCED | `e2e_audit_attribution` `helix-common/src/main/java/com/helix/common/audit/AuditService.java` | Every write is on an append-only, attributed audit trail; forensic handling is the bank's. |
| 5.29 | Security kept during disruption | SHARED | PARTLY_EVIDENCED | `docs/DEPLOYMENT-HA-DR.md§6` | Runbooks are documented; the bank's continuity plan is its own. |
| 5.30 | ICT ready for continuity | SHARED | EVIDENCED | `e2e_postgres_profile` `e2e_module_failover` `docs/DEPLOYMENT-HA-DR.md§6` `docs/MODULE-HA.md§4` | Failover and restore drills run against a private PostgreSQL cluster; a module's standby takeover is drilled on one host for Auto-scoring and FinExtract (not AI CAM, not across hosts); module RTO / RPO are not stated yet. |
| 5.31 | Legal and contractual duties met | SHARED | PARTLY_EVIDENCED | `e2e_data_protection` | Data-protection duties (retention, erasure refusal under obligation) are enforced; the bank's legal register is its own. |
| 5.32 | Intellectual property respected | SHARED | PARTLY_EVIDENCED | `sbom/helix-frontend.cdx.json` `frontend/src/assets/fonts/fonts-manifest.json` | Bundled fonts carry their licence and hash; licence review is the bank's. |
| 5.33 | Records protected | SHARED | EVIDENCED | `e2e_audit_attribution` `e2e_data_protection` | The audit trail is append-only and never in a retention sweep's scope. |
| 5.34 | Privacy and personal data protected | SHARED | EVIDENCED | `e2e_data_protection` `e2e_individuals_privacy` | Consent, retention, erasure and masking are governed; the bank is the data fiduciary. |
| 5.35 | Independent security review | BANK | NOT_EVIDENCED | | The bank's internal audit holds this. |
| 5.36 | Compliance with security rules checked | SHARED | EVIDENCED | `e2e_base_posture` `ci:content-guard` | The shipped in-force posture is checked against its declaration; the bank's compliance reviews are its own. |
| 5.37 | Operating procedures documented | SHARED | PARTLY_EVIDENCED | `docs/DEPLOYMENT-HA-DR.md§6` `docs/DEPLOYMENT-AWS.md` `docs/DEPLOYMENT-K8S.md` | Deployment and recovery procedures are documented; the bank's operating manuals are its own. |
| 6.1 | Staff screened before joining | BANK | NOT_EVIDENCED | | The bank's HR holds this. |
| 6.2 | Security in employment terms | BANK | NOT_EVIDENCED | | The bank's HR holds this. |
| 6.3 | Security awareness and training | BANK | NOT_EVIDENCED | | The bank's training programme holds this. |
| 6.4 | Disciplinary process exists | BANK | NOT_EVIDENCED | | The bank's HR holds this. |
| 6.5 | Duties after leaving | BANK | NOT_EVIDENCED | | The bank's HR holds this. |
| 6.6 | Confidentiality agreements signed | BANK | NOT_EVIDENCED | | The bank's legal function holds this. |
| 6.7 | Remote working secured | BANK | NOT_EVIDENCED | | The bank's IT policy holds this. |
| 6.8 | Staff report security events | BANK | NOT_EVIDENCED | | The bank's incident process holds this. |
| 7.1 | Physical perimeters defined | BANK | NOT_EVIDENCED | | The bank or its hosting provider holds this. |
| 7.2 | Physical entry controlled | BANK | NOT_EVIDENCED | | The bank or its hosting provider holds this. |
| 7.3 | Offices and rooms secured | BANK | NOT_EVIDENCED | | The bank holds this. |
| 7.4 | Premises monitored | BANK | NOT_EVIDENCED | | The bank or its hosting provider holds this. |
| 7.5 | Physical and environmental threats addressed | BANK | NOT_EVIDENCED | | The bank or its hosting provider holds this. |
| 7.6 | Work in secure areas | BANK | NOT_EVIDENCED | | The bank holds this. |
| 7.7 | Clear desk and screen | BANK | NOT_EVIDENCED | | The bank's policy holds this. |
| 7.8 | Equipment sited and protected | BANK | NOT_EVIDENCED | | The bank or its hosting provider holds this. |
| 7.9 | Assets off premises protected | BANK | NOT_EVIDENCED | | The bank holds this. |
| 7.10 | Storage media handled | BANK | NOT_EVIDENCED | | The bank or its hosting provider holds this. |
| 7.11 | Supporting utilities protected | BANK | NOT_EVIDENCED | | The bank or its hosting provider holds this. |
| 7.12 | Cabling protected | BANK | NOT_EVIDENCED | | The bank or its hosting provider holds this. |
| 7.13 | Equipment maintained | BANK | NOT_EVIDENCED | | The bank or its hosting provider holds this. |
| 7.14 | Equipment disposed of securely | BANK | NOT_EVIDENCED | | The bank or its hosting provider holds this. |
| 8.1 | User devices protected | BANK | NOT_EVIDENCED | | The bank's endpoint management holds this. |
| 8.2 | Privileged access restricted | SHARED | EVIDENCED | `e2e_rbac_gates` `e2e_governance_posture` `e2e_user_admin` | Governance controls and sign-offs are person-only and role-gated, and a user change is never approved by its proposer or its subject; the bank assigns privileged roles. |
| 8.3 | Access to information restricted | SHARED | EVIDENCED | `e2e_decision_memory` `e2e_reporting_exports` `e2e_individuals` | Readers see only their scope (bank-wide or own book); identity documents need their role. |
| 8.4 | Source code access controlled | BANK | NOT_EVIDENCED | | The bank's (or vendor's) repository host settings hold this. |
| 8.5 | Authentication secured | SHARED | EVIDENCED | `e2e_auth_session` `e2e_login_hardening` `helix-auth/src/main/java/com/helix/auth/SessionToken.java` | One token codec with issuer, audience and revocation; lockout, throttle and step-up are governed. |
| 8.6 | Capacity managed | SHARED | PARTLY_EVIDENCED | `scripts/perf_load_suite.py` `config/perf/targets.json` | A reference load measurement exists; it is not a regression gate, and capacity planning is the bank's. |
| 8.7 | Protection against malware | SHARED | EVIDENCED | `e2e_document_integrity` `e2e_image_forensics` | Every stored document is scanned and a quarantine blocks it; the built-in scan is a signature check, so the bank plugs in its scanner. A JPEG / PNG the platform also reads as a PDF gets the PDF checks too, active content included (advisory, never blocking). |
| 8.8 | Technical vulnerabilities managed | SHARED | EVIDENCED | `ci:dependency-audit` `ci:sast` `ci:zap-baseline` `.github/dependabot.yml` | Dependencies, code and the running UI are scanned in CI; the bank's patch management is its own. |
| 8.9 | Configuration managed | SHARED | EVIDENCED | `ci:backend` `scripts/check_migration_parity.py` `e2e_base_posture` `e2e_overlay_applier` | Configuration is governed rule packs and masters with maker-checker; schema lines are kept in parity. |
| 8.10 | Information deleted when due | SHARED | EVIDENCED | `e2e_data_protection` | Retention sweeps are dry runs until a second person approves; erasure under an obligation is refused. |
| 8.11 | Data masked for readers | SHARED | EVIDENCED | `e2e_data_protection` `e2e_individuals` | The governed masking policy masks named fields; IDs are shown masked and matched by blind index. |
| 8.12 | Data leakage prevented | SHARED | PARTLY_EVIDENCED | `e2e_airgap_check` `e2e_security_extras` | No outbound path is open by default and exports can be tokenised; endpoint DLP is the bank's. |
| 8.13 | Backups taken and tested | SHARED | PARTLY_EVIDENCED | `e2e_postgres_profile` `docs/DEPLOYMENT-HA-DR.md§6` | A restore drill runs on a private cluster; the bank's backup schedule and tests are its own. |
| 8.14 | Redundant processing facilities | SHARED | EVIDENCED | `e2e_postgres_profile` `e2e_cache_invalidation_bus` `e2e_module_failover` `docker/module_front.py` `docs/DEPLOYMENT-HA-DR.md§8` | Services run as several instances on a replicated database; a built-in module keeps one writer, with an opt-in standby copy behind its health-gated front (`docker-compose.module-ha.yml`), drilled on one host for Auto-scoring and FinExtract only (not AI CAM, not across hosts). |
| 8.15 | Activity logged | SHARED | EVIDENCED | `e2e_audit_attribution` `e2e_api_platform` `helix-common/src/main/java/com/helix/common/audit/AuditService.java` | Every write is audited with actor and kind; API usage is recorded per service. Log retention, protection and SIEM review are the bank's. |
| 8.16 | Activity monitored | SHARED | PARTLY_EVIDENCED | `e2e_api_platform` `e2e_ai_telemetry` | Usage and AI telemetry are readable; metrics are pull-only and off by default. The bank's monitoring is its own. |
| 8.17 | Clocks synchronised | BANK | NOT_EVIDENCED | | The bank's platform (hosts or cluster) holds this. |
| 8.18 | Privileged utilities restricted | SHARED | PARTLY_EVIDENCED | `docs/DEPLOYMENT-K8S.md` `docs/DEPLOYMENT-AWS.md` | The references drop every capability and turn off ECS Exec; operator tooling on the bank's estate is its own. |
| 8.19 | Software installation controlled | SHARED | PARTLY_EVIDENCED | `scripts/check_pinned_supply_chain.py` `docs/DEPLOYMENT-AIR-GAPPED.md§4` | Images are pinned and the build works offline; installation on the bank's estate is its own. |
| 8.20 | Networks secured | SHARED | EVIDENCED | `ci:deploy-perf-static` `e2e_deploy_templates` `e2e_deploy_k8s` `e2e_gateway_module_trust` | The AWS security groups and the Kubernetes NetworkPolicies are linted; a NetworkPolicy is enforced only by the bank's CNI, so the Kubernetes part is PARTLY_EVIDENCED. |
| 8.21 | Network services secured | SHARED | PARTLY_EVIDENCED | `e2e_gateway_trusted_proxy` `docs/DEPLOYMENT-K8S.md` | The gateway trusts forwarded headers only from listed proxies; the ingress controller's TLS and WAF are the bank's. |
| 8.22 | Networks segregated | SHARED | EVIDENCED | `e2e_deploy_templates` `e2e_deploy_k8s` `e2e_gateway_module_trust` | Each service admits only its callers; on Kubernetes this holds only on a CNI that enforces NetworkPolicy. |
| 8.23 | Outbound web access filtered | SHARED | EVIDENCED | `e2e_airgap_check` `e2e_ai_safety_boundary` `scripts/airgap_check.py` | Every egress list is loopback by default and an unlisted host is refused before any byte leaves. The bank runs its own proxy and approves every egress allowlist record. |
| 8.24 | Cryptography used correctly | SHARED | EVIDENCED | `e2e_field_encryption` `e2e_individuals` `helix-common/src/main/java/com/helix/common/util/EncryptedStringConverter.java` `helix-common/src/main/java/com/helix/common/util/BlindIndex.java` | Personal fields are encrypted and IDs matched by keyed blind index; key custody is the bank's. |
| 8.25 | Secure development lifecycle | PRODUCT | EVIDENCED | `ci:sast` `ci:backend` `ci:frontend` `frontend/scripts/ui-contract-lint.mjs` | Static analysis, the regression contract and the UI lint run in CI. |
| 8.26 | Security requirements stated | PRODUCT | PARTLY_EVIDENCED | `CLAUDE.md` `docs/UI-CONTRACT.md` | The security invariants are written down per feature; each is proved by its own suite elsewhere in this table. |
| 8.27 | Secure architecture principles | PRODUCT | PARTLY_EVIDENCED | `docs/ARCHITECTURE.md` `CLAUDE.md` | Fail-closed RBAC, advisory AI and deterministic figures are the stated principles. |
| 8.28 | Secure coding | PRODUCT | EVIDENCED | `ci:sast` `ci:supply-chain` `scripts/check_http_client_timeouts.py` | Semgrep, the pinned supply chain and the HTTP-timeout guard run in CI. |
| 8.29 | Security testing in development | PRODUCT | EVIDENCED | `ci:zap-baseline` `e2e_gateway_path_normal_form` `e2e_prompt_injection` `e2e_aicam_model_lane` | A dynamic scan, path-normalisation, prompt-injection and AI CAM module-egress suites run. |
| 8.30 | Outsourced development supervised | BANK | NOT_EVIDENCED | | The bank's vendor management holds this. |
| 8.31 | Environments kept separate | SHARED | PARTLY_EVIDENCED | `e2e_lifecycle_coherence` `docs/DEPLOYMENT-AWS.md` | The ADMIN status-patch test fixture refuses to boot outside security mode `none` (STATUS_PATCH_FENCE), and the deployment lints refuse test-only switches; environment separation is the bank's. |
| 8.32 | Changes controlled | SHARED | EVIDENCED | `scripts/check_migration_parity.py` `ci:backend` `e2e_pd_calibration` | Every schema migration needs its PostgreSQL twin; a RATING_PD_MAP draft activates only after a POLICY_APPROVER and a MODEL_RISK signer have both signed, neither its author and not the same person. The bank's change board is its own. |
| 8.33 | Test data protected | PRODUCT | PARTLY_EVIDENCED | `scripts/golden_datasets/synthetic_v1` `docs/EVAL-HARNESS.md` | The shipped evaluation data is synthetic and labelled so; a bank's own test data is the bank's to protect. |
| 8.34 | Audits avoid disrupting systems | SHARED | PARTLY_EVIDENCED | `e2e_case_view` | Audit and case reads are read-only; scheduling of audit testing is the bank's. |

## ISO/IEC 42001:2023 Annex A

| Control | Label | Owner | Status | Evidence | Note |
|---|---|---|---|---|---|
| A.2.2 | AI policy written | BANK | NOT_EVIDENCED | | The bank's AI management system holds its AI policy. |
| A.2.3 | AI policy fits other policies | BANK | NOT_EVIDENCED | | The bank's AI management system holds this. |
| A.2.4 | AI policy reviewed | BANK | NOT_EVIDENCED | | The bank's AI management system holds this. |
| A.3.2 | AI roles assigned | SHARED | PARTLY_EVIDENCED | `e2e_rbac_gates` | Human gates over AI output are role-gated and person-only; the bank names the people. |
| A.3.3 | Concerns about AI reportable | BANK | NOT_EVIDENCED | | The bank's whistle-blowing and complaints process holds this. |
| A.4.2 | AI resources documented | PRODUCT | EVIDENCED | `sbom/helix-ai-bom.json` `scripts/build_sbom.py` `e2e_airgap_check` | The AI-BOM lists every model label and a hash per prompt site. |
| A.4.3 | Data resources documented | SHARED | PARTLY_EVIDENCED | `docs/EVAL-HARNESS.md` `scripts/golden_datasets/synthetic_v1` | The shipped evaluation dataset and its format are documented; the bank documents its own data. |
| A.4.4 | Tooling resources documented | PRODUCT | PARTLY_EVIDENCED | `sbom/helix-ai-bom.json` `docs/DEPLOYMENT-AIR-GAPPED.md§5` | The AI-BOM covers the model boundary and prompt sites. |
| A.4.5 | Computing resources documented | SHARED | PARTLY_EVIDENCED | `docs/DEPLOYMENT-AIR-GAPPED.md§3` | GPU sizing guidance for a local model is given; the bank sizes its own. |
| A.4.6 | Human resources for AI | BANK | NOT_EVIDENCED | | The bank's staffing holds this. |
| A.5.2 | AI impact assessment process | BANK | NOT_EVIDENCED | | The bank holds this. Neither model-risk preview (calibration, automated decision) is an AI system impact assessment. |
| A.5.3 | Impact assessments recorded | BANK | NOT_EVIDENCED | | The bank holds this. The preview acknowledgements are model-risk records, not impact assessments. |
| A.5.4 | Impact on individuals assessed | BANK | NOT_EVIDENCED | | The bank holds this. |
| A.5.5 | Societal impact assessed | BANK | NOT_EVIDENCED | | The bank holds this. |
| A.6.1.2 | Responsible development objectives | PRODUCT | PARTLY_EVIDENCED | `CLAUDE.md` `docs/ARCHITECTURE.md` | AI is advisory and never produces a credit-consequential figure; proved under A.9.2. |
| A.6.1.3 | Responsible design processes | PRODUCT | PARTLY_EVIDENCED | `CLAUDE.md` | Each AI feature follows one recipe: an advisory entity, a human gate, an unchanged-figure assertion. |
| A.6.2.2 | AI requirements specified | PRODUCT | PARTLY_EVIDENCED | `docs/UI-CONTRACT.md` `CLAUDE.md` | Provenance, abstention and citation rules are written per feature. |
| A.6.2.3 | AI design documented | PRODUCT | PARTLY_EVIDENCED | `docs/ARCHITECTURE.md` `docs/SCOPE-D5-RECORDED-PROVIDER-LANE.md` | The model boundary and its lanes are documented. |
| A.6.2.4 | AI verified and validated | SHARED | EVIDENCED | `e2e_eval_harness` `scripts/eval_harness.py` `docs/EVAL-HARNESS.md` | Thresholds are governed; the shipped dataset is synthetic, so the bank validates on its own. |
| A.6.2.5 | AI deployment controlled | SHARED | EVIDENCED | `e2e_ai_off` `e2e_auto_decision_preview` `e2e_auto_decision_monitoring` | Capabilities can be switched off; an automated decision policy activates only after its preview and has a kill switch. |
| A.6.2.6 | AI operation monitored | SHARED | EVIDENCED | `e2e_ai_telemetry` `e2e_auto_decision_monitoring` | Rates are stated with their denominators and drift alerts fire once per metric per day. |
| A.6.2.7 | AI technical documentation | PRODUCT | PARTLY_EVIDENCED | `docs/EVAL-HARNESS.md` `docs/DEPLOYMENT-AIR-GAPPED.md§2` | The evaluation harness and the local-model boundary are documented. |
| A.6.2.8 | AI events logged | PRODUCT | EVIDENCED | `e2e_ai_telemetry` `e2e_audit_attribution` | Every model call is on the usage ledger and every AI output on the audit trail as AI. |
| A.7.2 | Data for AI development managed | SHARED | PARTLY_EVIDENCED | `scripts/golden_datasets/synthetic_v1` | No model is trained here; the evaluation data is synthetic. |
| A.7.3 | Data acquisition governed | SHARED | EVIDENCED | `e2e_connector_hub` `e2e_ingest_idempotency` | External data arrives only through the governed hub and the canonical ingest. |
| A.7.4 | Data quality for AI | SHARED | PARTLY_EVIDENCED | `e2e_ews_data_gap` | A missing input is stated as missing, never a default; data quality rules are the bank's. |
| A.7.5 | Data provenance recorded | PRODUCT | EVIDENCED | `e2e_sector_provenance` `e2e_doc_spread` `e2e_report_intelligence` | Spread cells, extracted findings and figures carry their source and page. |
| A.7.6 | Data prepared for AI | PRODUCT | EVIDENCED | `e2e_ai_safety_boundary` `e2e_prompt_injection` `e2e_aicam_model_lane` `helix-common/src/main/java/com/helix/common/llm/PromptFence.java` | Untrusted text reaches a model only fenced, and an obfuscated or French / Hindi / Arabic directive in it is read as its plain twin. |
| A.8.2 | AI documentation for users | SHARED | PARTLY_EVIDENCED | `docs/DEMO-USER-MANUAL.md` `docs/UI-CONTRACT.md` | AI output is badged as advisory on screen; the bank's user guidance is its own. |
| A.8.3 | External AI reporting | BANK | NOT_EVIDENCED | | The bank's regulatory reporting holds this. |
| A.8.4 | AI incidents communicated | BANK | NOT_EVIDENCED | | The bank's incident process holds this. |
| A.8.5 | Information for interested parties | BANK | NOT_EVIDENCED | | The bank's disclosures hold this. |
| A.9.2 | Responsible use processes | SHARED | EVIDENCED | `e2e_smoke` `e2e_ai_safety_boundary` `e2e_cam_guardrails` `e2e_aicam_model_lane` | Advisory overlays never move the figure of record, AI suggestions need a named person to confirm, and an AI CAM section drafted over an obfuscated hostile answer or document is held. The bank's AI use policy defines its responsible-use processes. |
| A.9.3 | Responsible use objectives | SHARED | PARTLY_EVIDENCED | `CLAUDE.md` | The objectives are the product's thesis; the bank sets its own. |
| A.9.4 | Intended use respected | SHARED | EVIDENCED | `e2e_ai_abstention` `e2e_policy_library` | A model answer that cannot cite its source abstains; a guess is never shown as a figure. The bank's AI use policy states the intended use. |
| A.10.2 | AI responsibilities allocated | SHARED | PARTLY_EVIDENCED | `docs/OVERLAYS.md` | The product's and the bank's parts are separated by overlay; contracts allocate the rest. |
| A.10.3 | AI suppliers governed | SHARED | EVIDENCED | `e2e_ai_safety_boundary` `helix-common/src/main/java/com/helix/common/llm/GovernedLlmClient.java` | A model provider is reachable only on an approved host; supplier due diligence is the bank's. |
| A.10.4 | AI customers considered | BANK | NOT_EVIDENCED | | The bank's customer-facing processes hold this. |
