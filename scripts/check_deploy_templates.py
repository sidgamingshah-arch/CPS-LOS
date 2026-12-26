#!/usr/bin/env python3
"""
Offline lint of the AWS reference (Theme S, F2; docs/DEPLOYMENT-AWS.md). Standard library only, no terraform binary.

It reads deploy/aws/services.json (contract helix.deploy.services/1) and every deploy/aws/*.tf with a brace-matching
HCL reader (strings with ${}, heredocs, # // /* */ comments, jsonencode({...})), checks the catalogue against the
stack it describes (scripts/run-all.sh, docker-compose.yml, the gateway's routes, the module Dockerfiles), and checks
every acceptance criterion of docs/DEPLOYMENT-AWS.md against the template:

  C1-C8  the catalogue agrees with the stack, states no secret in its environment and no test-only switch
  N1-N5  network          E1-E6  entry point          D1-D7  data
  S1-S8  services         P1     pins                 R1     residency (no cross-region copy)
  L1     every resource / data type in the tree is one this lint knows, every file under deploy/aws is one it reads
         (no override file, no *.tf.json, no block declared twice, no name starting with "." that Terraform would
         ignore; `terraform init`'s .terraform/ is skipped and .terraform.lock.hcl accepted), every .tf file is read
         as HCL splits it (newline='', CRLF one newline; no lone CR, other control character or non-ASCII
         whitespace), and no resource or data block takes `count`
  L2     every criterion id in the document's tables has a check here, and every check id is in the document

A criterion attribute must be a LITERAL in the template: `multi_az = var.x` fails, so an invariant can never be
weakened through a variable, and a string literal is read as Terraform decodes it (`"\u002a"` is `*`). Where a
criterion is an expression (an endpoint, key or bucket policy statement, a security-group rule or membership, the
rendered environment, a trust local, the container definition's keys, a criterion variable's validation, a for_each,
an attachment), the lint compares it EXACTLY with what it pins, whitespace outside quoted strings aside; a jsonencode
policy is read statement by statement, a policy document block by block against its closed action vocabulary, and the
container definition as one literal object. Every for_each is pinned to its collection (FOR_EACH_PINS) and each type a
check reads as one object is declared once (SINGLETONS), both under the criterion they protect.

What it is for: a CI guard against ACCIDENTAL drift of the reference template. It is not a proof against an author who
deliberately writes Terraform to defeat it (the reader is not Terraform); review of `terraform plan` and the bank's own
policy-as-code are the guard there (docs/DEPLOYMENT-AWS.md section 2).

  python3 scripts/check_deploy_templates.py              # exit 0 clean, 1 with one `file:line: <id> <reason>` each
  python3 scripts/check_deploy_templates.py --selftest   # plants one failure per check id in a temporary copy
  python3 scripts/check_deploy_templates.py --json
"""
import argparse
import json
import math
import os
import re
import shutil
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

CHECK_IDS = (["C%d" % i for i in range(1, 9)] + ["N%d" % i for i in range(1, 6)] + ["E%d" % i for i in range(1, 7)]
             + ["D%d" % i for i in range(1, 8)] + ["S%d" % i for i in range(1, 9)] + ["P1", "R1", "L1", "L2"])

PLACEHOLDERS = {"{region}", "{dms_bucket}", "{db_endpoint}", "{ui_hostname}", "{api_hostname}", "{alb_subnet_cidrs}",
                "{private_subnet_cidrs}"}
SAMPLE = {"{region}": "lint-region-1", "{dms_bucket}": "helix-dms-lint", "{db_endpoint}": "helix-db.lint.rds.internal",
          "{ui_hostname}": "helix.bank.internal", "{api_hostname}": "api.helix.bank.internal",
          "{alb_subnet_cidrs}": "10.40.240.0/24,10.40.241.0/24",
          "{private_subnet_cidrs}": "10.40.0.0/20,10.40.16.0/20"}
SECRET_SHAPE = re.compile(r"PASSWORD|SECRET|TOKEN|KEY|CREDENTIAL")
SECRET_SHAPE_ALLOWED = {"HELIX_DMS_S3_KEY_PREFIX": "a path prefix, not a key",
                        "HELIX_DMS_S3_CREDENTIALS": "the credential SOURCE (static | task-role), not a credential"}
S5_TEST_SWITCHES = ["HELIX_LLM_CASSETTE_ENABLED", "HELIX_ORIGINATION_STATUS_PATCH_MODE",
                    "HELIX_AUTO_DECISION_CONTROL_TEST_FAULT_ENABLED", "HELIX_SHARIA_OPINION_TEST_PAUSE_ENABLED",
                    "HELIX_COMMODITY_PURCHASE_TEST_PAUSE_ENABLED", "HELIX_AUTH_ALLOW_DEV_SECRET", "HELIX_ALLOW_DEV_KEY"]
TLS_POLICIES = {"ELBSecurityPolicy-TLS13-1-2-2021-06", "ELBSecurityPolicy-TLS13-1-2-Res-2021-06",
                "ELBSecurityPolicy-TLS13-1-3-2021-06", "ELBSecurityPolicy-TLS-1-2-2017-01",
                "ELBSecurityPolicy-TLS-1-2-Ext-2018-06", "ELBSecurityPolicy-FS-1-2-Res-2020-10"}
REQUIRED_INTERFACE_ENDPOINTS = {"ecr.api", "ecr.dkr", "logs", "secretsmanager", "kms", "ecs", "ecs-agent",
                                "ecs-telemetry"}
ECS_START_PERIOD_CAP = 300
MODULE_GUARD_WAIT = 180
KNOWN_RESOURCES = {
    "aws_vpc", "aws_subnet", "aws_route_table", "aws_route_table_association", "aws_vpc_endpoint",
    "aws_security_group", "aws_vpc_security_group_ingress_rule", "aws_vpc_security_group_egress_rule",
    "aws_kms_key", "aws_kms_alias", "aws_cloudwatch_log_group", "aws_ecr_repository", "aws_db_subnet_group",
    "aws_db_parameter_group", "aws_db_instance", "aws_s3_bucket", "aws_s3_bucket_ownership_controls",
    "aws_s3_bucket_versioning", "aws_s3_bucket_server_side_encryption_configuration",
    "aws_s3_bucket_public_access_block", "aws_s3_bucket_policy", "aws_efs_file_system", "aws_efs_backup_policy",
    "aws_efs_mount_target", "aws_efs_access_point", "aws_efs_file_system_policy", "aws_lb", "aws_lb_target_group",
    "aws_lb_listener", "aws_lb_listener_rule", "aws_wafv2_web_acl", "aws_wafv2_web_acl_association",
    "aws_wafv2_web_acl_logging_configuration", "aws_iam_role", "aws_iam_role_policy",
    "aws_service_discovery_http_namespace", "aws_ecs_cluster", "aws_ecs_task_definition", "aws_ecs_service"}
KNOWN_DATA = {"aws_caller_identity", "aws_partition", "aws_iam_policy_document"}
# Types the lint knows only to REFUSE (D4, S3, S8, N2, R1 report them; L1 does not report them a second time).
REFUSED_TYPES = {"aws_s3_bucket_lifecycle_configuration", "aws_secretsmanager_secret_version", "aws_ssm_parameter",
                 "aws_iam_policy", "aws_iam_role_policy_attachment", "aws_iam_policy_attachment", "aws_iam_user"}
R1_TYPES = {"aws_s3_bucket_replication_configuration", "aws_db_instance_automated_backups_replication",
            "aws_efs_replication_configuration", "aws_ecr_replication_configuration", "aws_rds_global_cluster",
            "aws_dynamodb_global_table", "aws_kms_replica_key"}
N2_TYPES = {"aws_internet_gateway", "aws_nat_gateway", "aws_eip", "aws_egress_only_internet_gateway", "aws_route"}
BACKEND_FILE = "backend.tf"   # the bank's optional `terraform { backend "<type>" {} }` (P1)

# Expressions a criterion pins EXACTLY (compared with all whitespace removed, `norm`).
# N3: the S3 gateway endpoint reaches the document store's objects and the region's ECR layer bucket, nothing else;
# every Allow of an interface endpoint policy is limited to this account's principals.
S3_ENDPOINT_STATEMENTS = {
    "DocumentStoreObjects": {"Effect": '"Allow"', "Principal": '"*"', "Action": '["s3:GetObject", "s3:PutObject"]',
                             "Resource": '["${aws_s3_bucket.dms.arn}/*"]'},
    "EcrImageLayers": {"Effect": '"Allow"', "Principal": '"*"', "Action": '["s3:GetObject"]',
                       "Resource": '["arn:${data.aws_partition.current.partition}:s3:::prod-${var.region}'
                                   '-starport-layer-bucket/*"]'},
}
INTERFACE_ENDPOINT_CONDITION = '{ StringEquals = { "aws:PrincipalAccount" = data.aws_caller_identity.current.account_id } }'
INTERFACE_ENDPOINT_STATEMENTS = {
    "OwnAccountPrincipalsOnly": {"Effect": '"Allow"', "Principal": '"*"', "Action": '"*"', "Resource": '"*"',
                                 "Condition": INTERFACE_ENDPOINT_CONDITION},
}
# N4: the locals that define the compose trust, and every security-group rule's shape: (for_each, its group, the one
# source / destination attribute and value, the port; ip_protocol "tcp" with from_port == to_port).
N4_LOCALS = {
    # Every trust local, the rendered environment and every for_each read the catalogue through these two: the
    # catalogue file is read verbatim, and local.services is its entries unchanged (no merge, no rewritten kind, calls
    # or environment), so what the lint reasons on in services.json is what Terraform builds.
    "catalogue": 'jsondecode(file("${path.module}/services.json"))',
    "services": "local.catalogue.services",
    "java": '{ for k, v in local.services : k => v if v.kind == "JAVA" }',
    "modules": '{ for k, v in local.services : k => v if v.kind == "MODULE" }',
    "behind_alb": '{ for k, v in local.services : k => v if v.kind == "GATEWAY" || v.kind == "UI" }',
    "edges": 'merge([ for caller, s in local.services : { for env, url in s.calls : '
             '"${caller}>${split(":", trimprefix(url, "http://"))[0]}" => { caller = caller '
             'callee = split(":", trimprefix(url, "http://"))[0] } } ]...)',
}
_SVC, _REF = "aws_security_group.service[each.key].id", "referenced_security_group_id"
# N4: who is IN each group. A rule trusts a group, so a resource placed in a second group gains that group's reach
# (a module task in a Java group reaches RDS 5432): each member holds exactly its own group.
SG_MEMBERSHIP = {
    "aws_db_instance": ("vpc_security_group_ids", "[aws_security_group.rds.id]"),
    "aws_lb": ("security_groups", "[aws_security_group.alb.id]"),
}
ECS_SERVICE_GROUPS = "[aws_security_group.service[each.key].id]"
INTERFACE_ENDPOINT_GROUPS = "[aws_security_group.endpoints.id]"
# Each ECS service runs its own entry's task definition in its own entry's group: one service over local.replicated,
# one over local.modules (a service keyed otherwise could run one entry's container in another entry's group).
ECS_SERVICE_FOR_EACH = ("local.replicated", "local.modules")
ECS_SERVICE_TASK_DEFINITION = "aws_ecs_task_definition.service[each.key].arn"
SG_RULE_SHAPES = {
    "aws_vpc_security_group_ingress_rule": [
        ("local.edges", "aws_security_group.service[each.value.callee].id", _REF,
         "aws_security_group.service[each.value.caller].id", "local.services[each.value.callee].port"),
        ("toset(var.client_cidrs)", "aws_security_group.alb.id", "cidr_ipv4", "each.value", "443"),
        ("local.behind_alb", _SVC, _REF, "aws_security_group.alb.id", "each.value.port"),
        ("local.services", "aws_security_group.endpoints.id", _REF, _SVC, "443"),
        ("local.java", "aws_security_group.rds.id", _REF, _SVC, "5432"),
        ("local.modules", "aws_security_group.efs[each.key].id", _REF, _SVC, "2049"),
    ],
    "aws_vpc_security_group_egress_rule": [
        ("local.edges", "aws_security_group.service[each.value.caller].id", _REF,
         "aws_security_group.service[each.value.callee].id", "local.services[each.value.callee].port"),
        ("local.behind_alb", "aws_security_group.alb.id", _REF, _SVC, "each.value.port"),
        ("local.services", _SVC, _REF, "aws_security_group.endpoints.id", "443"),
        ("local.services", _SVC, "prefix_list_id", "aws_vpc_endpoint.s3.prefix_list_id", "443"),
        ("local.java", _SVC, _REF, "aws_security_group.rds.id", "5432"),
        ("local.modules", _SVC, _REF, "aws_security_group.efs[each.key].id", "2049"),
    ],
}
# D4: the bucket policy is exactly these two denials.
BUCKET_POLICY_STATEMENTS = {
    "DenyInsecureTransport": {"Effect": '"Deny"', "Principal": '"*"', "Action": '"s3:*"',
                              "Resource": '[aws_s3_bucket.dms.arn, "${aws_s3_bucket.dms.arn}/*"]',
                              "Condition": '{ Bool = { "aws:SecureTransport" = "false" } }'},
    "DenyOutsideTheVpcEndpoint": {"Effect": '"Deny"', "Principal": '"*"', "Action": '"s3:*"',
                                  "Resource": '["${aws_s3_bucket.dms.arn}/*"]',
                                  "Condition": '{ StringNotEquals = { "aws:SourceVpce" = aws_vpc_endpoint.s3.id } }'},
}
# D5: a mount target for every (module, Availability Zone) pair, each in that zone's subnet.
MOUNT_TARGET = {
    "for_each": '{ for pair in setproduct(keys(local.modules), var.availability_zones) : "${pair[0]}|${pair[1]}" => '
                '{ module = pair[0], az = pair[1] } }',
    "file_system_id": "aws_efs_file_system.module[each.value.module].id",
    "subnet_id": "aws_subnet.private[each.value.az].id",
    "security_groups": "[aws_security_group.efs[each.value.module].id]",
}
# D5: the replicated services are every entry but the modules, unchanged (a module in local.replicated would run a
# second, two-task service on its single-writer store).
REPLICATED_LOCAL = '{ for k, v in local.services : k => v if v.kind != "MODULE" }'
# S3: the container environment is the catalogue's environment with the closed placeholder set filled from these
# sources, plus its calls; nothing else.
PLACEHOLDER_SOURCES = {"{region}": "var.region", "{dms_bucket}": "local.dms_bucket",
                       "{db_endpoint}": "aws_db_instance.main.address", "{ui_hostname}": "var.ui_hostname",
                       "{api_hostname}": "var.api_hostname", "{alb_subnet_cidrs}": 'join(",", local.alb_subnet_cidrs)',
                       "{private_subnet_cidrs}": 'join(",", local.private_subnet_cidrs)'}
RENDERED_ENV_HEAD = "{ for k, v in local.services : k => merge(v.calls, { for name, value in v.environment : name => "
RENDERED_ENV_TAIL = "}) }"
# S1-S6: the container definition is ONE literal object, read key by key (a merge, a concat, a for, a second copy of a
# key or a key the lint does not read could replace what the checks below see; Terraform keeps the LAST of two equal
# keys). Each pinned key is compared exactly; entryPoint / command are S7's refusal.
CONTAINER_KEYS = {"name", "image", "essential", "privileged", "readonlyRootFilesystem", "portMappings", "environment",
                  "secrets", "linuxParameters", "healthCheck", "mountPoints", "logConfiguration"}
CONTAINER_PINS = {
    "image": ("S2", "var.image_digests[each.key]"),
    "environment": ("S3", "[for name, value in local.rendered_env[each.key] : { name = name, value = value }]"),
    "secrets": ("S3", "[for name in each.value.secrets : { name = name, valueFrom = var.secret_arns[name] }]"),
    "privileged": ("S5", "false"),
    "linuxParameters": ("S5", "{ initProcessEnabled = true\n capabilities = { drop = [\"ALL\"] } }"),
    "portMappings": ("S5", '[{ name = "http"\n containerPort = each.value.port\n protocol = "tcp" }]'),
}
HEALTH_CHECK_KEYS = {"command", "startPeriod", "interval", "timeout", "retries"}
# S8: the only Allow statements that may hold a wildcard, each named (resource type, resource name, Sid) and pinned
# WHOLE (every element except the Sid, the Principal and the Condition included): a "*" resource in a key policy is the
# key itself; an endpoint policy grants nothing (it bounds what IAM grants), and N3 pins its statements (S8 leaves an
# endpoint's named statements to N3, so a change is reported once).
S8_EXCEPTIONS = {
    ("aws_kms_key", "main", "AccountAdministers"): {
        "Effect": '"Allow"',
        "Principal": '{ AWS = "arn:${data.aws_partition.current.partition}:iam::'
                     '${data.aws_caller_identity.current.account_id}:root" }',
        "Action": '"kms:*"', "Resource": '"*"'},
    ("aws_kms_key", "main", "CloudWatchLogsEncrypts"): {
        "Effect": '"Allow"', "Principal": '{ Service = "logs.${var.region}.amazonaws.com" }',
        "Action": '["kms:Encrypt", "kms:Decrypt", "kms:ReEncryptFrom", "kms:ReEncryptTo", "kms:GenerateDataKey", '
                  '"kms:GenerateDataKeyWithoutPlaintext", "kms:DescribeKey"]',
        "Resource": '"*"',
        "Condition": '{ ArnLike = { "kms:EncryptionContext:aws:logs:arn" = "arn:${data.aws_partition.current.partition}'
                     ':logs:${var.region}:${data.aws_caller_identity.current.account_id}:log-group:*" } }'},
    ("aws_vpc_endpoint", "interface", "OwnAccountPrincipalsOnly"): INTERFACE_ENDPOINT_STATEMENTS["OwnAccountPrincipalsOnly"],
    ("aws_vpc_endpoint", "s3", "DocumentStoreObjects"): S3_ENDPOINT_STATEMENTS["DocumentStoreObjects"],
    ("aws_vpc_endpoint", "s3", "EcrImageLayers"): S3_ENDPOINT_STATEMENTS["EcrImageLayers"],
}
S8_POLICY_RESOURCES = ("aws_iam_role_policy", "aws_kms_key", "aws_s3_bucket_policy", "aws_efs_file_system_policy",
                       "aws_vpc_endpoint")
S8_S3_OWN_PREFIX = r'\[\s*"\$\{aws_s3_bucket\.\w+\.arn\}/\$\{each\.key\}/\*"\s*\]'
S8_LOG_STREAMS = '[for g in aws_cloudwatch_log_group.service : "${g.arn}:*"]'
S8_SECRET_ARN_RULE = '"^arn:aws[a-z-]*:secretsmanager:[a-z0-9-]+:[0-9]{12}:secret:[A-Za-z0-9/_+=.@-]+$"'
# The secret_arns validation, exactly (a rule with an escape, `|| startswith(v, "arn:")`, would let a wildcard ARN
# reach the execution role's `resources = values(var.secret_arns)`).
S8_SECRET_ARN_VALIDATION = "alltrue([for k, v in var.secret_arns : can(regex(%s, v))])" % S8_SECRET_ARN_RULE
# A policy document is its literal `statement` blocks only (for_each, the meta-argument, aside): a source / override
# document or a dynamic block is merged into it without the lint reading it.
S8_DOC_ATTRS = {"for_each"}
S8_STATEMENT_ATTRS = {"sid", "effect", "actions", "resources"}
S8_STATEMENT_BLOCKS = {"principals", "condition"}
# A policy document's `resources`: a list whose every item is a literal string, a resource's own ARN or the service's
# own S3 prefix; or one of these whole expressions (values(var.secret_arns) is the only variable a resource reads).
S8_DOC_RESOURCE_EXPRS = ("values(var.secret_arns)", S8_LOG_STREAMS, "[for r in aws_ecr_repository.service : r.arn]")
S8_ARN_REF = r"aws_[a-z0-9_]+\.[a-z0-9_]+(?:\[each\.key\])?\.arn"
S8_S3_PREFIX_ITEM = r'"\$\{aws_s3_bucket\.[a-z0-9_]+\.arn\}/\$\{each\.key\}/\*"'
# A jsonencode Allow outside the named exceptions trusts only a role of this tree.
S8_ROLE_REF = r"aws_iam_role\.[a-z0-9_]+(?:\[each\.key\])?\.arn"
S8_JSON_ELEMENTS = {"Sid", "Effect", "Principal", "Action", "Resource", "Condition", "NotAction", "NotResource",
                    "NotPrincipal"}
# Who holds each policy: the execution document only on the execution role, a per-entry document only on that entry's
# task role, and each task definition runs under its own entry's task role (the execution role's document reads every
# input secret: on a module's task role it would hand them to that container).
S8_EXECUTION_POLICY = ("data.aws_iam_policy_document.execution.json", "aws_iam_role.execution.id")
S8_TASK_ROLE_POLICY = (r"data\.aws_iam_policy_document\.\w+\[each\.key\]\.json", "aws_iam_role.task[each.key].id")
S8_TASK_DEFINITION_ROLES = {"task_role_arn": "aws_iam_role.task[each.key].arn",
                            "execution_role_arn": "aws_iam_role.execution.arn"}
# Each criterion variable's validation, exactly (and its type): a validation that merely CONTAINS the rule can escape it
# (`(c != "0.0.0.0/0" || c == "0.0.0.0/0")`). Terraform requires every validation of a variable to hold, so one exact
# block is enough. secret_arns is S8's (S8_SECRET_ARN_VALIDATION), log_retention_days D7's.
EXACT_VALIDATIONS = {
    "availability_zones": ("N1", "list(string)", "length(var.availability_zones) >= 2"),
    "client_cidrs": ("N4", "list(string)", 'length(var.client_cidrs) > 0 && alltrue([for c in var.client_cidrs : '
                                           'can(cidrhost(c, 0)) && c != "0.0.0.0/0" && c != "::/0"])'),
    "db_engine_version": ("D1", "string", r'can(regex("^16\\.", var.db_engine_version))'),
    "image_digests": ("S2", "map(string)", r'alltrue([for k, v in var.image_digests : '
                                           r'can(regex("^[^@\\s]+@sha256:[0-9a-f]{64}$", v))])'),
}
# S8: each policy document's closed action vocabulary, exactly as the shipped template grants (an action is compared as
# written: `KMS:Decrypt` is not `kms:Decrypt`, which the ViaService rule reads). A document not named here is refused. The
# trust document is the only one that may name an sts: or iam: action, and every role assumes it.
S8_DOC_ACTIONS = {
    "ecs_tasks_assume": ("sts:AssumeRole",),
    "execution": ("ecr:GetAuthorizationToken", "ecr:BatchGetImage", "ecr:GetDownloadUrlForLayer",
                  "ecr:BatchCheckLayerAvailability", "logs:CreateLogStream", "logs:PutLogEvents",
                  "secretsmanager:GetSecretValue", "kms:Decrypt"),
    "task_s3": ("s3:GetObject", "s3:PutObject", "kms:GenerateDataKey", "kms:Decrypt"),
    "task_efs": ("elasticfilesystem:ClientMount", "elasticfilesystem:ClientWrite"),
}
S8_TRUST_DOCUMENT = "ecs_tasks_assume"
S8_TRUST_POLICY = "data.aws_iam_policy_document.ecs_tasks_assume.json"
# The trust document's one condition (a role assumed on behalf of another account's task would be a confused deputy).
S8_TRUST_CONDITION = {"test": '"StringEquals"', "variable": '"aws:SourceAccount"',
                      "values": "[data.aws_caller_identity.current.account_id]"}
# The whole-expression resources are the execution document's only (values(var.secret_arns) reads every input secret).
S8_EXECUTION_DOCUMENT = "execution"
# The key policy is exactly its two named exceptions.
S8_KEY_POLICY_SIDS = ("AccountAdministers", "CloudWatchLogsEncrypts")
# kms:ViaService names one regional service endpoint per value, under StringEquals (StringLike "*" would be no bound).
S8_VIA_SERVICE_VALUE = r'"[a-z0-9-]+\.\$\{var\.region\}\.amazonaws\.com"'

# Every for_each in the tree, under the criterion of its block: (block kind, type) -> (id, {name: the exact for_each}).
# A block of one of these types that the table does not name takes NO for_each (a filtered for-expression or an empty
# collection keeps a checked block in the text while Terraform creates fewer instances, or none). The security-group
# rules (N4's shapes), the ECS services (N4) and the mount target (D5) pin theirs with the rest of their shape.
_SUBNET_FOR_EACH = "{ for i, az in var.availability_zones : az => i }"
_EFS = "local.modules"
FOR_EACH_PINS = {
    ("resource", "aws_vpc"): ("N1", {}),
    ("resource", "aws_subnet"): ("N1", {"private": _SUBNET_FOR_EACH, "alb": _SUBNET_FOR_EACH}),
    ("resource", "aws_route_table"): ("N2", {}),
    ("resource", "aws_route_table_association"): ("N2", {"private": "aws_subnet.private", "alb": "aws_subnet.alb"}),
    ("resource", "aws_vpc_endpoint"): ("N3", {"interface": "local.interface_endpoints"}),
    ("resource", "aws_security_group"): ("N4", {"service": "local.services", "efs": "local.modules"}),
    ("resource", "aws_service_discovery_http_namespace"): ("N5", {}),
    ("resource", "aws_lb"): ("E1", {}),
    ("resource", "aws_lb_listener"): ("E2", {}),
    ("resource", "aws_lb_listener_rule"): ("E2", {"host": "local.behind_alb"}),
    ("resource", "aws_wafv2_web_acl"): ("E5", {}),
    ("resource", "aws_wafv2_web_acl_association"): ("E5", {}),
    ("resource", "aws_wafv2_web_acl_logging_configuration"): ("E5", {}),
    ("resource", "aws_db_subnet_group"): ("D1", {}),
    ("resource", "aws_db_instance"): ("D1", {}),
    ("resource", "aws_db_parameter_group"): ("D2", {}),
    ("resource", "aws_s3_bucket"): ("D4", {}),
    ("resource", "aws_s3_bucket_ownership_controls"): ("D4", {}),
    ("resource", "aws_s3_bucket_versioning"): ("D4", {}),
    ("resource", "aws_s3_bucket_server_side_encryption_configuration"): ("D4", {}),
    ("resource", "aws_s3_bucket_public_access_block"): ("D4", {}),
    ("resource", "aws_s3_bucket_policy"): ("D4", {}),
    ("resource", "aws_efs_file_system"): ("D5", {"module": _EFS}),
    ("resource", "aws_efs_backup_policy"): ("D5", {"module": _EFS}),
    ("resource", "aws_efs_access_point"): ("D5", {"module": _EFS}),
    ("resource", "aws_efs_file_system_policy"): ("D5", {"module": _EFS}),
    ("resource", "aws_kms_key"): ("D7", {}),
    ("resource", "aws_kms_alias"): ("D7", {}),
    ("resource", "aws_cloudwatch_log_group"): ("D7", {"service": "local.services"}),
    ("resource", "aws_ecs_cluster"): ("S1", {}),
    ("resource", "aws_ecr_repository"): ("S2", {"service": "local.services"}),
    ("resource", "aws_ecs_task_definition"): ("S3", {"service": "local.services"}),
    ("resource", "aws_lb_target_group"): ("S6", {"service": "local.behind_alb"}),
    ("resource", "aws_iam_role"): ("S8", {"task": "local.services"}),
    ("resource", "aws_iam_role_policy"): ("S8", {"task_s3": "local.java", "task_efs": "local.modules"}),
    ("data", "aws_iam_policy_document"): ("S8", {"task_s3": "local.java", "task_efs": "local.modules"}),
    ("data", "aws_caller_identity"): ("L1", {}),
    ("data", "aws_partition"): ("L1", {}),
}
FOR_EACH_PINNED_ELSEWHERE = {"aws_vpc_security_group_ingress_rule", "aws_vpc_security_group_egress_rule",
                             "aws_ecs_service", "aws_efs_mount_target"}
# The types a check reads as ONE object (Tree.one(), or the one load balancer): exactly one block each, under the
# criterion that reads it (a second one on the same object, applied after the checked one, would replace what was
# checked: a second public access block, bucket policy or web ACL association).
SINGLETONS = {
    "aws_lb": "E1",
    "aws_wafv2_web_acl": "E5", "aws_wafv2_web_acl_association": "E5", "aws_wafv2_web_acl_logging_configuration": "E5",
    "aws_db_instance": "D1", "aws_db_subnet_group": "D1", "aws_db_parameter_group": "D2",
    "aws_s3_bucket": "D4", "aws_s3_bucket_ownership_controls": "D4", "aws_s3_bucket_versioning": "D4",
    "aws_s3_bucket_server_side_encryption_configuration": "D4", "aws_s3_bucket_public_access_block": "D4",
    "aws_s3_bucket_policy": "D4",
    "aws_efs_file_system": "D5", "aws_efs_backup_policy": "D5", "aws_efs_access_point": "D5",
    "aws_efs_mount_target": "D5", "aws_efs_file_system_policy": "D5",
    "aws_kms_key": "D7",
}
# Each attachment, exactly: what a checked block applies to.
DB_ATTACHMENTS = {"db_subnet_group_name": ("D1", "aws_db_subnet_group.main.name"),
                  "parameter_group_name": ("D2", "aws_db_parameter_group.main.name")}
S3_BUCKET_ATTACHMENT = "aws_s3_bucket.dms.id"
S3_BUCKET_TYPES = ("aws_s3_bucket_ownership_controls", "aws_s3_bucket_versioning",
                   "aws_s3_bucket_server_side_encryption_configuration", "aws_s3_bucket_public_access_block",
                   "aws_s3_bucket_policy")
WAF_ACL_ARN = "aws_wafv2_web_acl.main.arn"
WAF_ASSOCIATION = {"resource_arn": "aws_lb.main.arn", "web_acl_arn": WAF_ACL_ARN}
WAF_LOG_DESTINATION = "[aws_cloudwatch_log_group.waf.arn]"
EFS_FILE_SYSTEM_ID = "aws_efs_file_system.module[each.key].id"
EFS_ATTACHED_TYPES = ("aws_efs_backup_policy", "aws_efs_access_point", "aws_efs_file_system_policy")
# S8: the module store's file system policy is exactly these two statements, whole (the access point condition and the
# TLS-only deny included: without them the module's role may mount the file system's root, as root, bypassing the
# access point).
EFS_POLICY_STATEMENTS = {
    "ModuleTaskRoleMounts": {"Effect": '"Allow"', "Principal": "{ AWS = aws_iam_role.task[each.key].arn }",
                             "Action": '["elasticfilesystem:ClientMount", "elasticfilesystem:ClientWrite"]',
                             "Resource": "aws_efs_file_system.module[each.key].arn",
                             "Condition": '{ StringEquals = { "elasticfilesystem:AccessPointArn" = '
                                          'aws_efs_access_point.module[each.key].arn } }'},
    "DenyInsecureTransport": {"Effect": '"Deny"', "Principal": '{ AWS = "*" }', "Action": '"*"',
                              "Resource": "aws_efs_file_system.module[each.key].arn",
                              "Condition": '{ Bool = { "aws:SecureTransport" = "false" } }'},
}


# ============================================================ the HCL reader

# Go's unicode.IsSpace set (what HCL's bytes.TrimSpace strips from a heredoc's closing-marker line).
GO_SPACE = "\t\n\v\f\r \x85\xa0\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a" \
           "\u2028\u2029\u202f\u205f\u3000"
# L1: the characters on which HCL and a line-oriented reader can split a file differently. HCL ends a line (and a `#`
# comment) only at LF or CRLF, so a lone CR hides the rest of its "line" from Terraform; VT / FF / a non-ASCII space
# after a heredoc marker end the heredoc for HCL. A .tf file holds TAB, LF and CRLF only, and no other control
# character (C0, DEL, C1) or non-ASCII whitespace anywhere, comments and strings included.
REFUSED_CHARS = re.compile(r"\r(?!\n)|[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]|[^\S\t\n\r ]")


class HclError(Exception):
    pass


def refused_chars(raw):
    """Every refused character of a .tf file read with newline='' (as Terraform reads it), [(index, char)]."""
    return [(m.start(), m.group(0)) for m in REFUSED_CHARS.finditer(raw)]


def tf_source(raw):
    """The text the reader parses: CRLF is one newline, as it is for HCL (a lone CR stays a CR: inside a `#` comment
    it does not end the comment, for HCL or for this reader)."""
    return raw.replace("\r\n", "\n")


def read_tf(path):
    with open(path, encoding="utf-8", newline="") as fh:
        return fh.read()


class Attr:
    def __init__(self, name, expr, line, file):
        self.name, self.expr, self.line, self.file = name, expr, line, file


class Block:
    def __init__(self, btype, labels, line, file):
        self.type, self.labels, self.line, self.file = btype, labels, line, file
        self.attrs = {}
        self.blocks = []

    def children(self, btype):
        return [b for b in self.blocks if b.type == btype]

    def walk(self):
        yield self
        for b in self.blocks:
            yield from b.walk()


class Scanner:
    def __init__(self, text, file):
        self.t, self.i, self.file = text, 0, file

    def line(self, i=None):
        return self.t.count("\n", 0, self.i if i is None else i) + 1

    def err(self, msg):
        raise HclError(f"{self.file}:{self.line()}: unreadable HCL: {msg}")

    def peek(self, k=0):
        j = self.i + k
        return self.t[j] if j < len(self.t) else ""

    def skip(self, newlines=True):
        while self.i < len(self.t):
            c = self.t[self.i]
            if c in " \t\r" or (newlines and c == "\n"):
                self.i += 1
            elif c == "#" or (c == "/" and self.peek(1) == "/"):
                while self.i < len(self.t) and self.t[self.i] != "\n":
                    self.i += 1
            elif c == "/" and self.peek(1) == "*":
                j = self.t.find("*/", self.i + 2)
                if j < 0:
                    self.err("unterminated /* comment")
                self.i = j + 2
            else:
                break

    def string(self):
        """A quoted template string from the opening quote; ${ } and %{ } may nest strings and braces."""
        assert self.t[self.i] == '"'
        start = self.i
        self.i += 1
        while self.i < len(self.t):
            c = self.t[self.i]
            if c == "\\":
                self.i += 2
                continue
            if c == '"':
                self.i += 1
                return self.t[start:self.i]
            if c in "$%" and self.peek(1) == "{":
                self.i += 2
                self.expr_until("}")
                self.i += 1
                continue
            if c == "\n":
                self.err("newline in a quoted string")
            self.i += 1
        self.err("unterminated string")

    def heredoc(self):
        """A heredoc from `<<`: it ends, as HCL ends it, on the first line that is the marker once the Go whitespace set
        is trimmed from both ends (so `EOT<VT>` ends it too; L1 refuses the VT itself)."""
        m = re.compile(r"<<-?([A-Za-z_][A-Za-z0-9_-]*)[ \t]*\n").match(self.t, self.i)
        if not m:
            self.err("malformed heredoc")
        marker, j = m.group(1), m.end()
        while True:
            k = self.t.find("\n", j)
            line = self.t[j:] if k < 0 else self.t[j:k]
            if line.strip(GO_SPACE) == marker:
                self.i = j + len(line)
                return
            if k < 0:
                self.err(f"unterminated heredoc {marker}")
            j = k + 1

    def expr_until(self, closer):
        """Consume an expression up to `closer` at depth 0 (not consumed). closer '\n' ends at a newline."""
        depth = 0
        pairs = {"(": ")", "[": "]", "{": "}"}
        stack = []
        while self.i < len(self.t):
            c = self.t[self.i]
            if c == '"':
                self.string()
                continue
            if c == "<" and self.peek(1) == "<" and re.match(r"<<-?[A-Za-z_]", self.t[self.i:self.i + 4]):
                self.heredoc()
                continue
            if c == "#" or (c == "/" and self.peek(1) in "/*"):
                if closer == "\n" and depth == 0 and c != "/" or (c == "/" and self.peek(1) == "/" and depth == 0
                                                                  and closer == "\n"):
                    self.skip(newlines=False)
                    return
                self.skip(newlines=False)
                continue
            if depth == 0 and (c == closer or (closer == "\n" and c == "}")):
                return
            if c in pairs:
                stack.append(pairs[c])
                depth += 1
            elif c in ")]}":
                if not stack or stack[-1] != c:
                    self.err(f"unbalanced '{c}'")
                stack.pop()
                depth -= 1
            self.i += 1
        if closer != "\n":
            self.err(f"missing '{closer}'")

    def body(self, owner, end_brace):
        while True:
            self.skip()
            if self.i >= len(self.t):
                if end_brace:
                    self.err("missing '}'")
                return
            if self.t[self.i] == "}":
                if not end_brace:
                    self.err("unexpected '}'")
                self.i += 1
                return
            m = re.compile(r"[A-Za-z_][A-Za-z0-9_-]*").match(self.t, self.i)
            if not m:
                self.err(f"unexpected {self.t[self.i]!r}")
            name, line = m.group(0), self.line()
            self.i = m.end()
            self.skip(newlines=False)
            if self.peek() == "=" and self.peek(1) != "=":
                self.i += 1
                self.skip(newlines=False)
                start = self.i
                self.expr_until("\n")
                expr = self.t[start:self.i].strip()
                if not expr:
                    self.err(f"attribute {name} has no value")
                owner.attrs[name] = Attr(name, expr, line, self.file)
                continue
            labels = []
            while True:
                self.skip(newlines=False)
                c = self.peek()
                if c == '"':
                    labels.append(self.string()[1:-1])
                elif c == "{":
                    self.i += 1
                    blk = Block(name, labels, line, self.file)
                    self.body(blk, True)
                    owner.blocks.append(blk)
                    break
                else:
                    m2 = re.compile(r"[A-Za-z_][A-Za-z0-9_-]*").match(self.t, self.i)
                    if not m2:
                        self.err(f"block {name}: expected a label or '{{'")
                    labels.append(m2.group(0))
                    self.i = m2.end()


def parse_hcl(text, file):
    top = Block("<file>", [], 1, file)
    Scanner(text, file).body(top, False)
    return top


_HCL_ESCAPES = {"n": "\n", "r": "\r", "t": "\t", '"': '"', "\\": "\\"}


def hcl_unescape(body):
    """The value of a quoted string's body, its escapes decoded as Terraform decodes them (`"\\u002a"` IS `*`), or None
    when it holds an escape HCL does not define."""
    out, i = [], 0
    while i < len(body):
        c = body[i]
        if c != "\\":
            out.append(c)
            i += 1
            continue
        n = body[i + 1:i + 2]
        if n in _HCL_ESCAPES:
            out.append(_HCL_ESCAPES[n])
            i += 2
        elif n in ("u", "U") and re.fullmatch(r"[0-9A-Fa-f]{%d}" % (4 if n == "u" else 8),
                                             body[i + 2:i + (6 if n == "u" else 10)]):
            k = 6 if n == "u" else 10
            try:
                out.append(chr(int(body[i + 2:i + k], 16)))
            except ValueError:
                return None
            i += k
        else:
            return None
    return "".join(out)


def literal(expr):
    """The Python value of a literal expression, else None (a reference, a function, an interpolation). A string's
    escapes are decoded, so a wildcard check reads the value Terraform applies."""
    if expr is None:
        return None
    e = expr.strip()
    if e in ("true", "false"):
        return e == "true"
    if re.fullmatch(r"-?\d+", e):
        return int(e)
    if re.fullmatch(r"-?\d+\.\d+", e):
        return float(e)
    if re.fullmatch(r'"(?:[^"\\$%]|\\.)*"', e):
        return hcl_unescape(e[1:-1])
    if e.startswith("[") and e.endswith("]"):
        try:
            vals = [literal(x) for x in split_items(e)]
        except HclError:
            return None
        return vals if all(isinstance(v, str) for v in vals) else None
    return None


def norm(expr):
    """An expression with the whitespace OUTSIDE quoted strings removed: how a criterion expression is compared exactly.
    A string's text is kept as written (`"aws: SecureTransport"` names a condition key no request carries, so a Deny
    conditioned on it never applies), interpolations included."""
    s, out, i = expr or "", [], 0
    while i < len(s):
        c = s[i]
        if c == '"':
            sc = Scanner(s, "<norm>")
            sc.i = i
            try:
                sc.string()
                j = sc.i
            except HclError:
                j = len(s)
            out.append(s[i:j])
            i = j
            continue
        if not c.isspace():
            out.append(c)
        i += 1
    return "".join(out)


def split_items(text, file="<expr>"):
    """The items of ONE list `[a, b]` or object `{ k = v ... }` expression, as raw texts: split at depth 0 on commas
    (and, in an object, on newlines). HclError when the text is not exactly one such expression."""
    s = Scanner(text, file)
    s.skip()
    opener = s.peek()
    if opener not in ("[", "{"):
        s.err("expected a list or an object")
    closer = "]" if opener == "[" else "}"
    s.i += 1
    items, start, stack, kept = [], s.i, [], []
    while s.i < len(text):
        c = text[s.i]
        if c == '"':
            s.string()
            continue
        if c == "<" and s.peek(1) == "<" and re.match(r"<<-?[A-Za-z_]", text[s.i:s.i + 4]):
            s.heredoc()
            continue
        if c == "#" or (c == "/" and s.peek(1) in ("/", "*")):
            if not stack:   # a comment between items is not part of the item's text
                kept.append(text[start:s.i])
                s.skip(newlines=False)
                start = s.i
            else:
                s.skip(newlines=False)
            continue
        if not stack and (c == closer or c == "," or (closer == "}" and c == "\n")):
            item = ("".join(kept) + text[start:s.i]).strip()
            kept = []
            if item:
                items.append(item)
            s.i += 1
            if c == closer:
                if text[s.i:].strip():
                    s.err("text after the closing bracket")
                return items
            start = s.i
            continue
        if c in "([{":
            stack.append({"(": ")", "[": "]", "{": "}"}[c])
        elif c in ")]}":
            if not stack or stack.pop() != c:
                s.err(f"unbalanced '{c}'")
        s.i += 1
    s.err(f"missing '{closer}'")


def object_attrs(text, file="<expr>"):
    """{key: expression text} of one literal HCL object expression; a key is an identifier or a quoted string."""
    if not text.lstrip().startswith("{"):
        raise HclError(f"{file}: not a literal object: {text.strip()[:60]!r}")
    out = {}
    for item in split_items(text, file):
        m = re.match(r'("(?:[^"\\]|\\.)*"|[A-Za-z_][A-Za-z0-9_-]*)\s*(?:=(?!=)|:)\s*(.*)\Z', item, re.S)
        if not m:
            raise HclError(f"{file}: not a literal object item: {item[:60]!r}")
        key = m.group(1)[1:-1] if m.group(1).startswith('"') else m.group(1)
        if key in out:
            raise HclError(f"{file}: object key {key} given twice")
        out[key] = m.group(2).strip()
    return out


def policy_statements(expr, file="<expr>"):
    """The statements of a `jsonencode({ ... Statement = [{...}, ...] })` policy, each {key: expression text}; None when
    the policy is not that literal shape (a reference, a local, a computed or merged statement list)."""
    m = re.fullmatch(r"jsonencode\((.*)\)", (expr or "").strip(), re.S)
    if not m:
        return None
    try:
        st = object_attrs(m.group(1), file).get("Statement")
        if st is None:
            return None
        items = split_items(st, file) if st.lstrip().startswith("[") else [st]
        return [object_attrs(i, file) for i in items]
    except HclError:
        return None


def str_list(expr):
    """A literal string, or a literal list of strings, as a list; else None."""
    v = literal(expr)
    return [v] if isinstance(v, str) else v if isinstance(v, list) else None


# ============================================================ the narrow YAML reader (compose)

def read_compose(text, path):
    """services -> {environment: {k: v}, networks: [..], health: url-or-None}; plus the x-java-health start_period.
    Anchors / merge keys are tolerated; an unreadable construct in a key this lint reads fails closed."""
    services, problems = {}, []
    lines = text.split("\n")
    section, svc, key, start_period = None, None, None, None
    in_java_health = False
    for n, raw in enumerate(lines, 1):
        if not raw.strip() or raw.lstrip().startswith("#"):
            continue
        indent = len(raw) - len(raw.lstrip(" "))
        s = raw.strip()
        if indent == 0:
            section = s.split(":")[0]
            in_java_health = s.startswith("x-java-health:")
            svc = key = None
            continue
        if in_java_health and indent == 2 and s.startswith("start_period:"):
            v = s.split(":", 1)[1].strip()
            m = re.fullmatch(r"(\d+)s", v)
            if not m:
                problems.append((path, n, f"x-java-health start_period {v!r} is not <n>s"))
            else:
                start_period = int(m.group(1))
        if section != "services":
            continue
        if indent == 2 and s.endswith(":"):
            svc = s[:-1]
            services[svc] = {"environment": {}, "networks": None, "health": None, "line": n}
            key = None
            continue
        if svc is None:
            continue
        if indent == 4:
            key = s.split(":", 1)[0]
            rest = s.split(":", 1)[1].strip() if ":" in s else ""
            if key == "networks":
                if rest.startswith("["):
                    if not rest.endswith("]"):
                        problems.append((path, n, f"{svc}: networks flow list is unreadable"))
                    services[svc]["networks"] = [x.strip() for x in rest[1:-1].split(",") if x.strip()]
                elif rest:
                    problems.append((path, n, f"{svc}: networks {rest!r} is unreadable"))
                else:
                    services[svc]["networks"] = []
            elif key == "environment" and rest:
                problems.append((path, n, f"{svc}: environment must be a block mapping"))
            continue
        if indent >= 6 and key == "environment":
            if s.startswith("- "):
                problems.append((path, n, f"{svc}: environment list form is unreadable (use KEY: value)"))
                continue
            m = re.fullmatch(r"([A-Za-z_][A-Za-z0-9_]*):\s*(.*)", s)
            if not m:
                problems.append((path, n, f"{svc}: environment line unreadable"))
                continue
            v = m.group(2).strip()
            if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
                v = v[1:-1]
            services[svc]["environment"][m.group(1)] = v
        elif indent >= 6 and key == "networks":
            if s.startswith("- "):
                services[svc]["networks"].append(s[2:].strip())
        elif indent >= 6 and key == "healthcheck" and s.startswith("test:"):
            m = re.search(r"http://127\.0\.0\.1:(\d+)(/[^\"\s]*)", s)
            services[svc]["health"] = (int(m.group(1)), m.group(2)) if m else None
    return services, start_period, problems


# ============================================================ the tree under check

class Tree:
    def __init__(self, root):
        self.root = root
        self.deploy = os.path.join(root, "deploy", "aws")
        self.findings = []
        self.cat = None
        self.tf = {}          # file -> Block
        self.text = {}        # file -> the text parsed (read with newline='', CRLF as one newline)
        self.res = {}         # type -> [(name, Block)]
        self.data = {}
        self.vars = {}
        self.locals = {}
        self.top = []

    def rel(self, p):
        return os.path.relpath(p, self.root)

    def f(self, cid, file, line, reason):
        self.findings.append((self.rel(file) if os.path.isabs(file) else file, line or 0, cid, reason))

    def read(self, *parts):
        with open(os.path.join(self.root, *parts), encoding="utf-8") as fh:
            return fh.read()

    def load(self):
        cat_path = os.path.join(self.deploy, "services.json")
        try:
            self.cat = json.load(open(cat_path, encoding="utf-8"))
        except Exception as e:
            self.f("C2", cat_path, 1, f"the catalogue does not parse: {e}")
            self.cat = {"services": {}}
        if self.cat.get("contract") != "helix.deploy.services/1":
            self.f("C2", cat_path, 1, "the catalogue's contract is not helix.deploy.services/1")
        seen = set()
        for name in sorted(os.listdir(self.deploy)):
            p = os.path.join(self.deploy, name)
            if name == ".terraform" and os.path.isdir(p):
                continue    # `terraform init`'s working directory (providers, the backend cache), never configuration
            if name.startswith(".") and not (name == ".terraform.lock.hcl" and os.path.isfile(p)):
                # Terraform ignores a file whose name starts with "." (as it does one ending "~", refused below), so a
                # block in it would be checked here and never applied: refused, and not parsed.
                self.f("L1", p, 1, f"{name}: no name starting with '.' under deploy/aws (Terraform ignores the file, "
                                   "so a block in it would satisfy this lint and never be applied); only "
                                   "terraform init's .terraform/ and .terraform.lock.hcl")
                continue
            if name.endswith(".tf") and os.path.isfile(p) and (name == "override.tf" or name.endswith("_override.tf")):
                self.f("L1", p, 1, f"{name}: no override file (Terraform merges it over the blocks it names, so the "
                                   "blocks this lint checks would not be the ones applied)")
            elif name.endswith(".tf") and os.path.isfile(p):
                try:
                    raw = read_tf(p)
                except UnicodeDecodeError as e:
                    self.f("L1", p, 1, f"{name}: not UTF-8 ({e.reason} at byte {e.start}): unreadable")
                    continue
                bad = refused_chars(raw)
                if bad:
                    i, c = bad[0]
                    kinds = sorted({"lone CR" if ch == "\r" else f"U+{ord(ch):04X}" for _, ch in bad})
                    self.f("L1", p, raw.count("\n", 0, i) + 1,
                           f"{name}: {len(bad)} refused character(s) ({', '.join(kinds)}; the first at this line): a .tf "
                           "file holds TAB, LF and CRLF only, no other control character and no non-ASCII whitespace "
                           "(HCL ends a line, and a # comment, only at LF or CRLF, and trims VT / FF / Unicode spaces "
                           "from a heredoc's closing line, so this reader and Terraform could read different blocks)")
                text = tf_source(raw)
                try:
                    top = parse_hcl(text, self.rel(p))
                except HclError as e:
                    self.f("L1", p, 1, str(e))
                    continue
                self.text[name] = text
                self.tf[name] = top
                for b in top.blocks:
                    key = (b.type, tuple(b.labels)) if b.type in ("resource", "data", "variable", "output",
                                                                   "module") else None
                    if key is not None and key in seen:
                        self.f("L1", b.file, b.line, f"{b.type} {'.'.join(b.labels)} is declared twice (the lint "
                                                     "checks one block of each name)")
                        continue
                    seen.add(key)
                    self.top.append(b)
                    if b.type == "resource" and len(b.labels) == 2:
                        self.res.setdefault(b.labels[0], []).append((b.labels[1], b))
                    elif b.type == "data" and len(b.labels) == 2:
                        self.data.setdefault(b.labels[0], []).append((b.labels[1], b))
                    elif b.type == "variable" and b.labels:
                        self.vars[b.labels[0]] = b
                    elif b.type == "locals":
                        for ln, a in b.attrs.items():
                            if ln in self.locals:
                                self.f("L1", a.file, a.line, f"local.{ln} is declared twice")
                            else:
                                self.locals[ln] = a
            elif not (os.path.isfile(p) and name in ("services.json", ".terraform.lock.hcl")):
                self.f("L1", p, 1, f"{name}: deploy/aws holds only *.tf, services.json and the bank's "
                                   ".terraform.lock.hcl (a file the lint does not read cannot be checked: no *.tf.json, "
                                   "*.tfvars, override file or other directory)")
        return self

    @property
    def services(self):
        return self.cat.get("services", {}) or {}

    def one(self, rtype, cid, name=None):
        lst = self.res.get(rtype, [])
        if name is not None:
            lst = [x for x in lst if x[0] == name]
        if not lst:
            self.f(cid, "deploy/aws", 0, f"no {rtype}{'.' + name if name else ''} resource")
            return None
        return lst[0][1]

    def need(self, cid, blk, attr, want, how="=="):
        """A criterion attribute: present, a LITERAL, and equal (or >=) to the wanted value."""
        if blk is None:
            return
        a = blk.attrs.get(attr)
        where = f"{blk.labels[0] if blk.labels else blk.type}.{blk.labels[1] if len(blk.labels) > 1 else ''}"
        if a is None:
            self.f(cid, blk.file, blk.line, f"{where}: {attr} is not set (want {want})")
            return
        v = literal(a.expr)
        if v is None:
            self.f(cid, a.file, a.line, f"{where}: {attr} = {a.expr} is not a literal (a criterion attribute can "
                                        "never be weakened through a variable)")
            return
        ok = (v == want) if how == "==" else (isinstance(v, (int, float)) and not isinstance(v, bool) and v >= want)
        if not ok:
            self.f(cid, a.file, a.line, f"{where}: {attr} = {a.expr}, want {'' if how == '==' else '>= '}{want!r}")

    def ref(self, cid, blk, attr, pattern, what):
        if blk is None:
            return
        a = blk.attrs.get(attr)
        if a is None or not re.fullmatch(pattern, a.expr.strip()):
            self.f(cid, blk.file if a is None else a.file, blk.line if a is None else a.line,
                   f"{'.'.join(blk.labels)}: {attr} must be {what} (is {a.expr if a else 'unset'})")


def _only_empty(blocks, kind):
    """`blocks` is exactly one block holding exactly one empty `kind {}` block (`override_action { none {} }`)."""
    return (len(blocks) == 1 and not blocks[0].attrs and len(blocks[0].blocks) == 1 and blocks[0].blocks[0].type == kind
            and not blocks[0].blocks[0].attrs and not blocks[0].blocks[0].blocks)


def all_text(tree):
    """Each parsed .tf file's text, exactly as the reader parsed it (newline='', CRLF one newline)."""
    return {name: tree.text[name] for name in tree.tf}


# ============================================================ catalogue checks

def check_catalogue(t):
    svcs = t.services
    cat_file = "deploy/aws/services.json"
    # C1: run-all.sh names and ports (the ten JVMs)
    ra = t.read("scripts", "run-all.sh")
    m = re.search(r"declare -A SERVICES=\((.*?)\n\)", ra, re.S)
    run_all = dict((k, int(v)) for k, v in re.findall(r"\[([a-z-]+)\]=(\d+)", m.group(1))) if m else {}
    if not run_all:
        t.f("C1", "scripts/run-all.sh", 0, "declare -A SERVICES=(...) is unreadable")
    jvms = {k: v.get("port") for k, v in svcs.items() if v.get("kind") in ("JAVA", "GATEWAY")}
    if run_all and jvms != run_all:
        t.f("C1", cat_file, 0, f"the JAVA / GATEWAY entries {sorted(jvms.items())} differ from run-all.sh's SERVICES "
                               f"{sorted(run_all.items())}")
    # C2: compose service set
    compose, start_period, problems = read_compose(t.read("docker-compose.yml"), "docker-compose.yml")
    for p, n, why in problems:
        t.f("C2", p, n, why)
    if set(compose) != set(svcs):
        t.f("C2", cat_file, 0, f"the catalogue's entries differ from docker-compose.yml's services: only in the "
                               f"catalogue {sorted(set(svcs) - set(compose))}, only in compose "
                               f"{sorted(set(compose) - set(svcs))}")
    for k, v in svcs.items():
        if v.get("kind") not in ("JAVA", "GATEWAY", "UI", "MODULE"):
            t.f("C2", cat_file, 0, f"{k}: kind {v.get('kind')!r} is not JAVA / GATEWAY / UI / MODULE")
        for fld in ("port", "health", "desiredCount", "cpu", "memory", "calls", "environment", "secrets"):
            if fld not in v:
                t.f("C2", cat_file, 0, f"{k}: field {fld} is missing")
        if v.get("kind") == "JAVA" and not isinstance(v.get("poolSize"), int):
            t.f("C2", cat_file, 0, f"{k}: a JAVA entry states its poolSize")
    # C3: calls == compose *_SERVICE_URLs, identical URLs
    for k, v in svcs.items():
        if k not in compose:
            continue
        want = {e: u for e, u in compose[k]["environment"].items() if e.endswith("_SERVICE_URL")}
        if (v.get("calls") or {}) != want:
            t.f("C3", cat_file, 0, f"{k}: calls {sorted((v.get('calls') or {}).items())} differ from compose's "
                                   f"*_SERVICE_URLs {sorted(want.items())}")
    # C4: module callers == the module network's other members
    for k, v in svcs.items():
        if v.get("kind") != "MODULE" or k not in compose:
            continue
        nets = compose[k]["networks"] or []
        members = {s for s, c in compose.items() if s != k and any(n in (c["networks"] or []) for n in nets)}
        if not nets:
            t.f("C4", cat_file, 0, f"{k}: the module is on no network of its own in compose")
        if set(v.get("callers") or []) != members:
            t.f("C4", cat_file, 0, f"{k}: callers {sorted(v.get('callers') or [])} differ from its compose network "
                                   f"members {sorted(members)}")
    # C5: the gateway's calls == the URLs its routes use
    gy = t.read("gateway-service", "src", "main", "resources", "application.yml")
    route_envs = {}
    for env, port in re.findall(r"uri:\s*\$\{([A-Z_]+_SERVICE_URL):http://[^:}]+:(\d+)\}", gy):
        route_envs[env] = int(port)
    gw = [k for k, v in svcs.items() if v.get("kind") == "GATEWAY"]
    if len(gw) != 1:
        t.f("C5", cat_file, 0, "exactly one GATEWAY entry is required")
    else:
        calls = svcs[gw[0]].get("calls") or {}
        if set(calls) != set(route_envs):
            t.f("C5", cat_file, 0, f"the gateway's calls {sorted(calls)} differ from the URLs its routes use "
                                   f"{sorted(route_envs)}")
        for env, url in calls.items():
            m = re.fullmatch(r"http://([a-z-]+):(\d+)", url)
            if m and env in route_envs and int(m.group(2)) != route_envs[env]:
                t.f("C5", cat_file, 0, f"the gateway calls {env} on port {m.group(2)}, its route defaults to "
                                       f"{route_envs[env]}")
    # C6: health paths
    for k, v in svcs.items():
        kind = v.get("kind")
        if kind == "MODULE":
            dfile = {"finextract": "Dockerfile.finextract", "aicam": "Dockerfile.aicam",
                     "autoscoring": "Dockerfile.autoscoring"}.get(k)
            if not dfile:
                t.f("C6", cat_file, 0, f"{k}: no module Dockerfile is known for it")
                continue
            d = t.read("docker", dfile)
            hc = re.search(r"^HEALTHCHECK .*?(?=^\S)", d + "\nX", re.M | re.S)
            m = re.search(r"http://127\.0\.0\.1:%s(/[A-Za-z0-9_/-]*)", hc.group(0) if hc else "")
            if not m:
                t.f("C6", f"docker/{dfile}", 0, f"{k}: the Dockerfile HEALTHCHECK path is unreadable")
            elif v.get("health") != m.group(1):
                t.f("C6", cat_file, 0, f"{k}: health {v.get('health')!r}, its Dockerfile HEALTHCHECK probes "
                                       f"{m.group(1)!r}")
        else:
            if kind in ("JAVA", "GATEWAY") and v.get("health") != "/actuator/health":
                t.f("C6", cat_file, 0, f"{k}: a Java service's health is /actuator/health, the only open actuator "
                                       f"path (is {v.get('health')!r})")
            h = compose.get(k, {}).get("health")
            if h is None:
                t.f("C6", "docker-compose.yml", 0, f"{k}: its compose healthcheck URL is unreadable")
            elif h != (v.get("port"), v.get("health")):
                t.f("C6", cat_file, 0, f"{k}: port / health {(v.get('port'), v.get('health'))} differ from its "
                                       f"compose healthcheck {h}")
    # C7: no secret-shaped name under environment; HELIX_FIELD_KEY a secret of every JAVA entry
    for k, v in svcs.items():
        for name in (v.get("environment") or {}):
            if SECRET_SHAPE.search(name) and name not in SECRET_SHAPE_ALLOWED:
                t.f("C7", cat_file, 0, f"{k}: {name} looks like a secret and must be under secrets, not environment")
        if v.get("kind") == "JAVA":
            for s in ("HELIX_FIELD_KEY", "HELIX_DB_PASSWORD"):
                if s not in (v.get("secrets") or []):
                    t.f("C7", cat_file, 0, f"{k}: {s} must be in secrets")
        for s in v.get("secrets") or []:
            if not re.fullmatch(r"[A-Z][A-Z0-9_]*", s):
                t.f("C7", cat_file, 0, f"{k}: secret {s!r} is not a variable name (names only, never a value)")
    # C8: no test-only switch (derived from run-all.sh's exports, plus the fixed S5 list)
    exported = set()
    for line in ra.split("\n"):
        mm = re.match(r"\s*export\s+(.*)", line)
        if mm:
            for tok in mm.group(1).split():
                n = tok.split("=", 1)[0]
                if re.fullmatch(r"HELIX_[A-Z0-9_]+", n):
                    exported.add(n)
                if "=" in tok:
                    break
    derived = {n for n in exported if n not in ("HELIX_DATA_DIR", "HELIX_LLM_CONFIG") and not n.startswith("HELIX_DB")}
    switches = derived | set(S5_TEST_SWITCHES)
    for k, v in svcs.items():
        for name in (v.get("environment") or {}):
            if name in switches:
                t.f("C8", cat_file, 0, f"{k}: {name} is a test-only switch (run-all.sh / S5) and must never be set")
    return compose, start_period


# ============================================================ the module guard (S7)

MODULE_DOCKERFILES = {"finextract": "Dockerfile.finextract", "aicam": "Dockerfile.aicam",
                      "autoscoring": "Dockerfile.autoscoring"}
GUARD_COPY = "COPY docker/module_single_writer.py /opt/helix/module_single_writer.py"


def _module_cmd(t, dfile):
    lines = t.read("docker", dfile).split("\n")
    idx = [i for i, ln in enumerate(lines) if ln.startswith("CMD ")]
    if len(idx) != 1:
        return lines, None, None
    try:
        cmd = json.loads(lines[idx[0]][4:])
    except ValueError:
        cmd = None
    return lines, idx[0], cmd


def guard_waits(t):
    out = {}
    for k, dfile in MODULE_DOCKERFILES.items():
        try:
            _, _, cmd = _module_cmd(t, dfile)
            out[k] = float(cmd[cmd.index("--wait-seconds") + 1]) if cmd and "--wait-seconds" in cmd else None
        except (OSError, ValueError, IndexError):
            out[k] = None
    return out


def guard_problems(t, dfile):
    lines, i, cmd = _module_cmd(t, dfile)
    if i is None:
        return ["exactly one top-level CMD is required"]
    if cmd is None or not isinstance(cmd, list):
        return ["the CMD must be the JSON exec form"]
    out = []
    volumes = re.findall(r"^VOLUME\s+(\S+)", "\n".join(lines), re.M)
    store = volumes[0] if len(volumes) == 1 else None
    if store is None:
        out.append("exactly one VOLUME (the module store) is required")
    head = cmd[:7]
    if len(head) < 7 or head[:2] != ["python", "/opt/helix/module_single_writer.py"] or head[2] != "--store" \
            or head[4] != "--wait-seconds" or head[6] != "--":
        out.append("the CMD must start with the guard: python /opt/helix/module_single_writer.py --store <VOLUME> "
                   "--wait-seconds <n> --")
    else:
        if store is not None and head[3] != store:
            out.append(f"the guard's store {head[3]} is not the image's VOLUME {store}")
        try:
            if float(head[5]) <= 0:
                out.append("the guard's wait must be positive")
        except ValueError:
            out.append(f"the guard's wait {head[5]!r} is not a number")
        if len(cmd) < 8:
            out.append("the guard has no command to run")
    if lines.count(GUARD_COPY) != 1 or lines[i - 1] != GUARD_COPY:
        out.append(f"the line directly before CMD must be the one `{GUARD_COPY}`")
    return out


# ============================================================ template checks

def is_validation_text(tree):
    """(file, start, end) spans of validation blocks: the only place 0.0.0.0/0 may be named (to refuse it)."""
    spans = {}
    for name, text in all_text(tree).items():
        lst = []
        for m in re.finditer(r"validation\s*\{", text):
            depth, i = 1, m.end()
            while i < len(text) and depth:
                depth += {"{": 1, "}": -1}.get(text[i], 0)
                i += 1
            lst.append((m.start(), i))
        spans[name] = lst
    return spans


def line_of(text, idx):
    return text.count("\n", 0, idx) + 1


def rendered_env_problems(t):
    """S3: local.rendered_env is exactly `{ for k, v in local.services : k => merge(v.calls, { for name, value in
    v.environment : name => replace(...replace(value, "<ph>", local.placeholders["<ph>"])...) }) }` over the closed
    placeholder set, each once, and local.placeholders fills each from the template's own value."""
    out = []
    rv = t.locals.get("rendered_env")
    e = norm(rv.expr if rv else "")
    head, tail = norm(RENDERED_ENV_HEAD), norm(RENDERED_ENV_TAIL)
    chain = e[len(head):len(e) - len(tail)] if e.startswith(head) and e.endswith(tail) and len(e) > len(head + tail) else ""
    n = len(re.match(r"(?:replace\()*", chain).group(0)) // len("replace(")
    pairs = re.findall(r'"(\{[a-z_]+\})",local\.placeholders\["(\{[a-z_]+\})"\]\)', chain)
    seq = [a for a, b in pairs if a == b]
    rebuilt = "replace(" * n + "value," + ",".join(f'"{p}",local.placeholders["{p}"])' for p in seq)
    if not chain or rebuilt != chain or len(seq) != n or sorted(seq) != sorted(PLACEHOLDERS):
        out.append("local.rendered_env must be exactly each entry's calls merged with its catalogue environment, every "
                   f"placeholder of {sorted(PLACEHOLDERS)} replaced once from local.placeholders, and no other key")
    ph = t.locals.get("placeholders")
    try:
        got = {k: norm(v) for k, v in object_attrs(ph.expr if ph else "").items()}
    except HclError:
        got = None
    if got != {k: norm(v) for k, v in PLACEHOLDER_SOURCES.items()}:
        out.append(f"local.placeholders must fill exactly the closed set from the template's own values "
                   f"({', '.join(f'{k} = {v}' for k, v in PLACEHOLDER_SOURCES.items())})")
    return out


def container_object(expr, file):
    """({key: expression text}, None) of the ONE literal container object in `jsonencode([ { ... } ])`, else
    (None, why)."""
    m = re.fullmatch(r"jsonencode\((.*)\)", (expr or "").strip(), re.S)
    if not m:
        return None, "it is not a jsonencode(...)"
    try:
        items = split_items(m.group(1), file) if m.group(1).strip().startswith("[") else None
        if items is None or len(items) != 1:
            return None, "it is not a literal list of exactly one container"
        return object_attrs(items[0], file), None
    except HclError as e:
        return None, str(e)


def check_template(t, compose, start_period):
    svcs = t.services
    texts = all_text(t)
    vspans = is_validation_text(t)

    def var(name, cid, no_default=False):
        v = t.vars.get(name)
        if v is None:
            t.f(cid, "deploy/aws/variables.tf", 0, f"variable {name} is missing")
            return None
        if no_default and "default" in v.attrs:
            t.f(cid, v.file, v.attrs["default"].line, f"variable {name} must have no default")
        if name in EXACT_VALIDATIONS:
            vcid, vtype, cond = EXACT_VALIDATIONS[name]
            if norm((v.attrs.get("type") or Attr("", "", 0, "")).expr) != norm(vtype):
                t.f(vcid, v.file, v.line, f"variable {name}: type must be {vtype}")
            if not any(norm((vb.attrs.get("condition") or Attr("", "", 0, "")).expr) == norm(cond)
                       for vb in v.children("validation")):
                t.f(vcid, v.file, v.line, f"variable {name}: a validation must be exactly {cond} (a condition that only "
                                          "contains the rule can escape it)")
        return v

    # ---------------- N1
    vpcs = t.res.get("aws_vpc", [])
    if len(vpcs) != 1:
        t.f("N1", "deploy/aws", 0, f"exactly one aws_vpc is required ({len(vpcs)})")
    subnets = t.res.get("aws_subnet", [])
    if len(subnets) < 2:
        t.f("N1", "deploy/aws", 0, "task subnets and dedicated load balancer subnets are required")
    for name, b in subnets:
        fe = b.attrs.get("for_each")
        if fe is None or "var.availability_zones" not in fe.expr:
            t.f("N1", b.file, b.line, f"aws_subnet.{name}: one subnet per var.availability_zones entry (for_each)")
        t.need("N1", b, "map_public_ip_on_launch", False)
    var("availability_zones", "N1", no_default=True)

    # ---------------- N2
    for rt in N2_TYPES:
        for name, b in t.res.get(rt, []):
            t.f("N2", b.file, b.line, f"{rt}.{name}: no internet / NAT gateway, EIP or extra route (air-gapped)")
    for name, b in t.res.get("aws_route_table", []):
        if b.children("route") or "route" in b.attrs:
            t.f("N2", b.file, b.line, f"aws_route_table.{name}: the local route only")
    for name, b in t.res.get("aws_ecs_service", []):
        for nc in b.children("network_configuration"):
            t.need("N2", nc, "assign_public_ip", False)

    # ---------------- N3
    eps = t.res.get("aws_vpc_endpoint", [])
    gw_eps = [b for _, b in eps if literal((b.attrs.get("vpc_endpoint_type") or Attr("", '""', 0, "")).expr) == "Gateway"]
    if not any(".s3" in (b.attrs.get("service_name").expr if b.attrs.get("service_name") else "") for b in gw_eps):
        t.f("N3", "deploy/aws/network.tf", 0, "an S3 gateway endpoint is required")
    if_eps = [b for _, b in eps if b not in gw_eps]
    if not if_eps:
        t.f("N3", "deploy/aws/network.tf", 0, "the interface endpoints are missing")
    for b in if_eps:
        t.need("N3", b, "vpc_endpoint_type", "Interface")
        t.need("N3", b, "private_dns_enabled", True)
        fe = b.attrs.get("for_each")
        names = set()
        if fe and fe.expr.strip() == "local.interface_endpoints" and "interface_endpoints" in t.locals:
            names = set(re.findall(r'"([^"]+)"', t.locals["interface_endpoints"].expr))
        elif fe:
            names = set(re.findall(r'"([^"]+)"', fe.expr))
        missing = REQUIRED_INTERFACE_ENDPOINTS - names
        if missing:
            t.f("N3", b.file, b.line, f"interface endpoints missing {sorted(missing)}")
    # Endpoint policies: without one AWS applies full access, and every task could reach any account's bucket, logs,
    # secrets or keys through the endpoints.
    for n, b in eps:
        where = f"aws_vpc_endpoint.{n}"
        stmts = policy_statements((b.attrs.get("policy") or Attr("", "", 0, "")).expr, b.file)
        if stmts is None:
            t.f("N3", b.file, b.line, f"{where}: an endpoint policy, a literal jsonencode of its statements, is "
                                      "required (AWS's default is full access)")
            continue
        if b in gw_eps:
            got = {literal(s.get("Sid")): s for s in stmts}
            if len(got) != len(stmts) or set(got) != set(S3_ENDPOINT_STATEMENTS) or any(
                    {k: norm(v) for k, v in got[sid].items() if k != "Sid"}
                    != {k: norm(v) for k, v in S3_ENDPOINT_STATEMENTS[sid].items()} for sid in S3_ENDPOINT_STATEMENTS
                    if sid in got):
                t.f("N3", b.file, b.line, f"{where}: the S3 endpoint policy allows exactly GetObject / PutObject on "
                                          "the document store's objects and GetObject on the region's ECR layer "
                                          "bucket (statements DocumentStoreObjects, EcrImageLayers), nothing else")
        else:
            for s in stmts:
                if literal(s.get("Effect")) != "Deny" and norm(s.get("Condition")) != norm(INTERFACE_ENDPOINT_CONDITION):
                    t.f("N3", b.file, b.line, f"{where}: statement {s.get('Sid')}: every Allow is conditioned on "
                                              "aws:PrincipalAccount = this account (StringEquals), nothing else")
                want = INTERFACE_ENDPOINT_STATEMENTS.get(literal(s.get("Sid")))
                if want is not None and {k: norm(v) for k, v in s.items() if k != "Sid"} != \
                        {k: norm(v) for k, v in want.items()}:
                    t.f("N3", b.file, b.line, f"{where}: statement {s.get('Sid')} must be exactly "
                                              + "; ".join(f"{k} = {v}" for k, v in want.items()))

    # ---------------- N4
    for name, text in texts.items():
        for m in re.finditer(r"0\.0\.0\.0/0|::/0", text):
            if not any(a <= m.start() < z for a, z in vspans.get(name, [])):
                t.f("N4", f"deploy/aws/{name}", line_of(text, m.start()),
                    f"{m.group(0)} appears outside a validation block (no rule may name the internet)")
        for m in re.finditer(r"\bcidr_blocks\b|\bipv6_cidr_blocks\b|\bcidr_ipv6\b", text):
            t.f("N4", f"deploy/aws/{name}", line_of(text, m.start()), f"{m.group(0)}: CIDR rules are refused")
    for name, b in t.res.get("aws_security_group", []):
        inline = [x for x in b.blocks if x.type in ("ingress", "egress", "dynamic")]
        if inline or "ingress" in b.attrs or "egress" in b.attrs:
            t.f("N4", b.file, b.line, f"aws_security_group.{name}: rules are separate rule resources, never inline (no "
                                      "ingress / egress attribute or block, and no dynamic block of any kind)")
    for rt in ("aws_vpc_security_group_ingress_rule", "aws_vpc_security_group_egress_rule"):
        for name, b in t.res.get(rt, []):
            kinds = [k for k in ("referenced_security_group_id", "cidr_ipv4", "prefix_list_id") if k in b.attrs]
            if len(kinds) != 1:
                t.f("N4", b.file, b.line, f"{rt}.{name}: exactly one source / destination")
                continue
            if kinds[0] == "cidr_ipv4":
                fe = b.attrs.get("for_each")
                if not (rt.endswith("ingress_rule") and fe and fe.expr.strip() == "toset(var.client_cidrs)"
                        and b.attrs["cidr_ipv4"].expr.strip() == "each.value"
                        and b.attrs.get("security_group_id", Attr("", "", 0, "")).expr.strip() == "aws_security_group.alb.id"):
                    t.f("N4", b.file, b.line, f"{rt}.{name}: a CIDR source only on the load balancer's 443 from "
                                              "var.client_cidrs")
            if kinds[0] == "prefix_list_id" and b.attrs["prefix_list_id"].expr.strip() != "aws_vpc_endpoint.s3.prefix_list_id":
                t.f("N4", b.file, b.line, f"{rt}.{name}: the only prefix list is the S3 endpoint's")
            # The rule is one of the known (group, source, port) shapes, on tcp, one port.
            g = {a: norm(x.expr) for a, x in b.attrs.items()}
            shape = (g.get("for_each", ""), g.get("security_group_id", ""), kinds[0], g[kinds[0]], g.get("from_port"))
            if literal((b.attrs.get("ip_protocol") or Attr("", "", 0, "")).expr) != "tcp" or \
                    g.get("from_port") != g.get("to_port") or \
                    shape not in {tuple(map(norm, s)) for s in SG_RULE_SHAPES[rt]}:
                t.f("N4", b.file, b.line, f"{rt}.{name}: not one of the compose trust's rules (a callee's port from its "
                                          "callers, the load balancer's 443 and targets, the endpoints' 443, RDS 5432 "
                                          "from the Java services, EFS 2049 from its own module, S3's prefix list), "
                                          "each on tcp and one port")
    for ln, want in N4_LOCALS.items():
        if norm(t.locals[ln].expr if ln in t.locals else "") != norm(want):
            t.f("N4", "deploy/aws/locals.tf", t.locals[ln].line if ln in t.locals else 0,
                f"local.{ln} must be exactly {want} (" + (
                    "every trust local, the rendered environment and every for_each read the catalogue through it, so "
                    "it is the catalogue unchanged" if ln in ("catalogue", "services") else
                    "it defines who may reach whom") + ")")
    # Group membership: each member holds exactly its own group.
    for rt, (attr, want) in SG_MEMBERSHIP.items():
        for n, b in t.res.get(rt, []):
            if norm((b.attrs.get(attr) or Attr("", "", 0, "")).expr) != norm(want):
                t.f("N4", b.file, b.line, f"{rt}.{n}: {attr} must be exactly {want} (a second group would give it "
                                          "that group's reach)")
    for n, b in eps:
        if b in if_eps and norm((b.attrs.get("security_group_ids") or Attr("", "", 0, "")).expr) != \
                norm(INTERFACE_ENDPOINT_GROUPS):
            t.f("N4", b.file, b.line, f"aws_vpc_endpoint.{n}: security_group_ids must be exactly "
                                      f"{INTERFACE_ENDPOINT_GROUPS}")
    for n, b in t.res.get("aws_ecs_service", []):
        fe = norm((b.attrs.get("for_each") or Attr("", "", 0, "")).expr)
        ncs = b.children("network_configuration")
        dyn = [x for x in b.blocks if x.type == "dynamic" and x.labels[:1] == ["network_configuration"]]
        sg = ncs[0].attrs.get("security_groups") if len(ncs) == 1 else None
        if fe not in ECS_SERVICE_FOR_EACH or dyn or sg is None or norm(sg.expr) != norm(ECS_SERVICE_GROUPS) or \
                norm((b.attrs.get("task_definition") or Attr("", "", 0, "")).expr) != norm(ECS_SERVICE_TASK_DEFINITION):
            t.f("N4", b.file, b.line, f"aws_ecs_service.{n}: a service is the one over local.replicated or the one over "
                                      f"local.modules, runs {ECS_SERVICE_TASK_DEFINITION}, and has one "
                                      f"network_configuration whose security_groups are exactly {ECS_SERVICE_GROUPS} "
                                      "(each task holds its own entry's group only)")
    edge_rules = [b for n, b in t.res.get("aws_vpc_security_group_ingress_rule", [])
                  if (b.attrs.get("for_each") and b.attrs["for_each"].expr.strip() == "local.edges")]
    if not edge_rules:
        t.f("N4", "deploy/aws/security.tf", 0, "the service-to-service ingress must be generated from local.edges")
    if "edges" not in t.locals or ".calls" not in t.locals["edges"].expr:
        t.f("N4", "deploy/aws/locals.tf", 0, "local.edges must be derived from each entry's calls")
    var("client_cidrs", "N4", no_default=True)
    for k, v in svcs.items():
        if v.get("kind") != "MODULE":
            continue
        callers = {c for c, s in svcs.items() if any(u.startswith(f"http://{k}:") for u in (s.get("calls") or {}).values())}
        if callers != set(v.get("callers") or []):
            t.f("N4", "deploy/aws/services.json", 0, f"{k}: the entries that call it {sorted(callers)} are not exactly "
                                                     f"its callers {sorted(v.get('callers') or [])}")

    # ---------------- N5
    for k, v in svcs.items():
        for env, url in (v.get("calls") or {}).items():
            m = re.fullmatch(r"http://([a-z][a-z0-9-]*):(\d+)", url or "")
            if not m or m.group(1) not in svcs or svcs[m.group(1)].get("port") != int(m.group(2)):
                t.f("N5", "deploy/aws/services.json", 0, f"{k}: {env}={url} is not a catalogue entry's Service "
                                                         "Connect name and port")
            elif svcs[m.group(1)].get("kind") in ("GATEWAY", "UI"):
                t.f("N5", "deploy/aws/services.json", 0, f"{k}: {env} reaches {m.group(1)} (through the load balancer)")
        for env, val in (v.get("environment") or {}).items():
            if ("{api_hostname}" in str(val) or "{ui_hostname}" in str(val)) and not (
                    v.get("kind") == "GATEWAY" and env == "HELIX_ALLOWED_ORIGINS"):
                t.f("N5", "deploy/aws/services.json", 0, f"{k}: {env} names the load balancer's host")
    aliases = [b for _, s in t.res.get("aws_ecs_service", []) for b in s.walk() if b.type == "client_alias"]
    if not aliases:
        t.f("N5", "deploy/aws/ecs.tf", 0, "no Service Connect client_alias")
    for a in aliases:
        if a.attrs.get("dns_name", Attr("", "", 0, "")).expr.strip() != "each.key" or \
                a.attrs.get("port", Attr("", "", 0, "")).expr.strip() != "each.value.port":
            t.f("N5", a.file, a.line, "client_alias must answer the catalogue name and port (each.key, each.value.port)")

    # ---------------- E1-E4
    lbs = t.res.get("aws_lb", [])
    lb = lbs[0][1] if lbs else None     # exactly one: SINGLETONS
    t.need("E1", lb, "internal", True)
    t.need("E1", lb, "load_balancer_type", "application")
    listeners = t.res.get("aws_lb_listener", [])
    if not listeners:
        t.f("E2", "deploy/aws/alb.tf", 0, "no listener")
    for name, b in listeners:
        t.need("E2", b, "protocol", "HTTPS")
        t.need("E2", b, "port", 443)
        sp = literal(b.attrs["ssl_policy"].expr) if "ssl_policy" in b.attrs else None
        if sp not in TLS_POLICIES:
            t.f("E2", b.file, b.line, f"aws_lb_listener.{name}: ssl_policy must be a literal TLS 1.2+ policy from the "
                                      f"allowlist (is {b.attrs['ssl_policy'].expr if 'ssl_policy' in b.attrs else 'unset'})")
        t.ref("E2", b, "certificate_arn", r"var\.certificate_arn", "var.certificate_arn")
        for blk in b.walk():
            if blk.type == "redirect" or literal(blk.attrs.get("type", Attr("", '""', 0, "")).expr) == "redirect":
                t.f("E2", blk.file, blk.line, "no redirect: plain HTTP is not served at all")
    t.need("E3", lb, "drop_invalid_header_fields", True)
    gy = t.read("gateway-service", "src", "main", "resources", "application.yml")
    route_ms = [int(x) for x in re.findall(r"response-timeout:\s*(\d+)\s*$", gy, re.M)]
    dflt = re.search(r"response-timeout:\s*\$\{HELIX_GATEWAY_RESPONSE_TIMEOUT:(\d+)s\}", gy)
    longest = max(route_ms + ([int(dflt.group(1)) * 1000] if dflt else []) or [0])
    if longest == 0:
        t.f("E4", "gateway-service/src/main/resources/application.yml", 0, "no route response-timeout is readable")
    t.need("E4", lb, "idle_timeout", math.ceil(longest / 1000), how=">=")
    t.need("E4", lb, "xff_header_processing_mode", "append")

    # ---------------- E5
    acl = t.one("aws_wafv2_web_acl", "E5")
    if acl is not None:
        t.need("E5", acl, "scope", "REGIONAL")
        groups = {}
        for b in acl.walk():
            if b.type == "managed_rule_group_statement":
                groups[literal(b.attrs.get("name", Attr("", '""', 0, "")).expr)] = b
        common = groups.get("AWSManagedRulesCommonRuleSet")
        if common is None:
            t.f("E5", acl.file, acl.line, "AWSManagedRulesCommonRuleSet is required")
        else:
            ok = any(literal(o.attrs.get("name", Attr("", '""', 0, "")).expr) == "SizeRestrictions_BODY"
                     and any(x.type == "count" for x in o.walk()) for o in common.children("rule_action_override"))
            if not ok:
                t.f("E5", common.file, common.line, "SizeRestrictions_BODY must be overridden to count (the gateway's "
                                                    "413 is the limit of record)")
        if "AWSManagedRulesKnownBadInputsRuleSet" not in groups:
            t.f("E5", acl.file, acl.line, "AWSManagedRulesKnownBadInputsRuleSet is required")
        # Every rule is a literal block, and each one acts: a managed group's override_action is exactly `none {}` (a
        # `count {}` puts the whole group in count mode, so it blocks nothing), and any other rule's action is exactly
        # `block {}` (an allow or count rule ahead of the groups would let requests past them). The one rule action
        # override is SizeRestrictions_BODY to count, and no statement is scoped down to a subset of the requests.
        for b in acl.walk():
            if b.type == "dynamic" or b.type == "scope_down_statement":
                t.f("E5", b.file, b.line, f"aws_wafv2_web_acl: no {' '.join([b.type] + b.labels)} block (every rule is a "
                                          "literal block the lint reads, inspecting every request)")
        for rule in acl.children("rule"):
            rname = literal((rule.attrs.get("name") or Attr("", '""', 0, "")).expr)
            if any(b.type == "managed_rule_group_statement" for b in rule.walk()):
                if not _only_empty(rule.children("override_action"), "none") or rule.children("action"):
                    t.f("E5", rule.file, rule.line, f"rule {rname}: a managed rule group's override_action must be "
                                                    "exactly none {} (count would put the whole group in count mode)")
            elif not _only_empty(rule.children("action"), "block") or rule.children("override_action"):
                t.f("E5", rule.file, rule.line, f"rule {rname}: a rule's action must be exactly block {{}} (an allow or "
                                                "count rule would let requests past the managed groups)")
        for g in [b for b in acl.walk() if b.type == "managed_rule_group_statement"]:
            gname = literal((g.attrs.get("name") or Attr("", '""', 0, "")).expr)
            for o in g.children("rule_action_override"):
                if not (gname == "AWSManagedRulesCommonRuleSet" and set(o.attrs) == {"name"}
                        and literal(o.attrs["name"].expr) == "SizeRestrictions_BODY"
                        and len(o.blocks) == 1 and _only_empty(o.children("action_to_use"), "count")):
                    t.f("E5", o.file, o.line, f"{gname}: the only rule action override is the common rule set's "
                                              "SizeRestrictions_BODY, to exactly action_to_use { count {} }")
        rate_ok = False
        for rule in acl.children("rule"):
            for b in rule.walk():
                if b.type == "rate_based_statement" and b.attrs.get("limit") and \
                        b.attrs["limit"].expr.strip() == "var.waf_rate_limit" and \
                        any(x.type == "block" for a in rule.children("action") for x in a.walk()):
                    rate_ok = True
        if not rate_ok:
            t.f("E5", acl.file, acl.line, "a rate-based rule limited by var.waf_rate_limit must BLOCK")
    t.one("aws_wafv2_web_acl_association", "E5")     # what it attaches, exactly: WAF_ASSOCIATION below
    logcfg = t.one("aws_wafv2_web_acl_logging_configuration", "E5")
    if logcfg is not None:
        red = {literal(h.attrs.get("name", Attr("", '""', 0, "")).expr) for r in logcfg.children("redacted_fields")
               for h in r.children("single_header")}
        for h in ("authorization", "cookie"):
            if h not in red:
                t.f("E5", logcfg.file, logcfg.line, f"the WAF log must redact the {h} header")
        grp = [b for n, b in t.res.get("aws_cloudwatch_log_group", []) if n == "waf"]   # the destination: below
        if not grp or not re.match(r'"aws-waf-logs-', grp[0].attrs.get("name", Attr("", "", 0, "")).expr.strip()):
            t.f("E5", logcfg.file, logcfg.line, "WAF logs go to a log group named aws-waf-logs-*")

    # ---------------- E6
    gw = {k: v for k, v in svcs.items() if v.get("kind") == "GATEWAY"}
    for k, v in gw.items():
        env = v.get("environment") or {}
        if env.get("HELIX_AUTH_MODE") != "ENFORCED":
            t.f("E6", "deploy/aws/services.json", 0, f"{k}: HELIX_AUTH_MODE must be ENFORCED")
        if "HELIX_AUTH_SECRET" not in (v.get("secrets") or []):
            t.f("E6", "deploy/aws/services.json", 0, f"{k}: HELIX_AUTH_SECRET must be a secret")
        if env.get("HELIX_GATEWAY_TRUSTED_PROXIES") != "{alb_subnet_cidrs}":
            t.f("E6", "deploy/aws/services.json", 0, f"{k}: HELIX_GATEWAY_TRUSTED_PROXIES must be the load balancer "
                                                     "subnets ({alb_subnet_cidrs})")
        if env.get("HELIX_ALLOWED_ORIGINS") != "https://{ui_hostname}":
            t.f("E6", "deploy/aws/services.json", 0, f"{k}: HELIX_ALLOWED_ORIGINS must be https://{{ui_hostname}}")
    if "HELIX_AUTH_SECRET" not in (svcs.get("config-service", {}).get("secrets") or []):
        t.f("E6", "deploy/aws/services.json", 0, "config-service signs the tokens: HELIX_AUTH_SECRET must be its secret")

    # ---------------- D1
    db = t.one("aws_db_instance", "D1")
    for attr, want in (("engine", "postgres"), ("multi_az", True), ("storage_encrypted", True),
                       ("deletion_protection", True), ("backup_retention_period", 35), ("publicly_accessible", False),
                       ("skip_final_snapshot", False), ("manage_master_user_password", True)):
        t.need("D1", db, attr, want)
    t.ref("D1", db, "kms_key_id", r"aws_kms_key\.\w+\.arn", "the CMK")
    t.ref("D1", db, "engine_version", r"var\.db_engine_version", "var.db_engine_version")
    var("db_engine_version", "D1")
    for name, text in texts.items():
        for m in re.finditer(r"^\s*(password|master_password)\s*=", text, re.M):
            t.f("D1", f"deploy/aws/{name}", line_of(text, m.start()), "no password in Terraform (RDS manages it)")

    # ---------------- D2
    pg = t.one("aws_db_parameter_group", "D2")
    params = {}
    if pg is not None:
        t.need("D2", pg, "family", "postgres16")
        for p in pg.children("parameter"):
            params[literal(p.attrs.get("name", Attr("", '""', 0, "")).expr)] = p
        fs = params.get("rds.force_ssl")
        if fs is None or literal(fs.attrs.get("value", Attr("", "", 0, "")).expr) != "1":
            t.f("D2", pg.file, pg.line, 'rds.force_ssl must be the literal "1"')
        ml = params.get("max_locks_per_transaction")
        mlv = literal(ml.attrs["value"].expr) if ml and "value" in ml.attrs else None
        if not (isinstance(mlv, str) and mlv.isdigit() and int(mlv) >= 256):
            t.f("D2", pg.file, pg.line, "max_locks_per_transaction must be a literal >= 256 (the EOD batch)")
        if "max_connections" not in params:
            t.f("D2", pg.file, pg.line, "max_connections must be stated (D6)")

    # ---------------- D3
    java = {k: v for k, v in svcs.items() if v.get("kind") == "JAVA"}
    for k, v in java.items():
        env = v.get("environment") or {}
        if env.get("HELIX_DB") != "postgres":
            t.f("D3", "deploy/aws/services.json", 0, f"{k}: HELIX_DB must be postgres")
        if not re.fullmatch(r"jdbc:postgresql://\{db_endpoint\}:5432/helix\?sslmode=require", env.get("HELIX_DB_URL", "")):
            t.f("D3", "deploy/aws/services.json", 0, f"{k}: HELIX_DB_URL must be jdbc:postgresql://{{db_endpoint}}:5432/"
                                                     "helix?sslmode=require")
    doc = t.read("docs", "DEPLOYMENT-AWS.md")
    if "LC_COLLATE 'C'" not in doc or "CREATE DATABASE helix" not in doc:
        t.f("D3", "docs/DEPLOYMENT-AWS.md", 0, "the documented setup step must create the C-collation helix database")

    # ---------------- D4
    bucket = t.one("aws_s3_bucket", "D4")
    t.need("D4", bucket, "force_destroy", False)
    ver = t.one("aws_s3_bucket_versioning", "D4")
    if ver is not None:
        vc = ver.children("versioning_configuration")
        t.need("D4", vc[0] if vc else ver, "status", "Enabled")
    sse = t.one("aws_s3_bucket_server_side_encryption_configuration", "D4")
    if sse is not None:
        rules = sse.children("rule")
        dflt_blk = [b for r in rules for b in r.children("apply_server_side_encryption_by_default")]
        t.need("D4", dflt_blk[0] if dflt_blk else sse, "sse_algorithm", "aws:kms")
        if dflt_blk:
            t.ref("D4", dflt_blk[0], "kms_master_key_id", r"aws_kms_key\.\w+\.arn", "the CMK")
        t.need("D4", rules[0] if rules else sse, "bucket_key_enabled", True)
    pab = t.one("aws_s3_bucket_public_access_block", "D4")
    for a in ("block_public_acls", "block_public_policy", "ignore_public_acls", "restrict_public_buckets"):
        t.need("D4", pab, a, True)
    for rt in ("aws_s3_bucket_lifecycle_configuration",):
        for n, b in t.res.get(rt, []):
            t.f("D4", b.file, b.line, "no lifecycle configuration: retention is G3's governed sweep, never a bucket rule")
    if bucket is not None and (bucket.children("lifecycle_rule") or "lifecycle_rule" in bucket.attrs):
        t.f("D4", bucket.file, bucket.line, "no lifecycle rule on the bucket")
    pol = t.one("aws_s3_bucket_policy", "D4")
    if pol is not None:
        stmts = policy_statements(pol.attrs.get("policy", Attr("", "", 0, "")).expr, pol.file) or []
        got = {literal(s.get("Sid")): s for s in stmts}
        for sid, want in BUCKET_POLICY_STATEMENTS.items():
            if sid not in got or {k: norm(v) for k, v in got[sid].items() if k != "Sid"} != \
                    {k: norm(v) for k, v in want.items()}:
                t.f("D4", pol.file, pol.line, f"the bucket policy's {sid} must be exactly: Deny, Principal \"*\", "
                                              f"Action {want['Action']} on {want['Resource']}, Condition "
                                              f"{want['Condition']} (non-TLS requests, and every object request not "
                                              "through the VPC endpoint)")
        if len(got) != len(stmts) or set(got) - set(BUCKET_POLICY_STATEMENTS):
            t.f("D4", pol.file, pol.line, f"the bucket policy is exactly {sorted(BUCKET_POLICY_STATEMENTS)} (no other "
                                          "statement, every one with its Sid)")
    for k, v in java.items():
        env = v.get("environment") or {}
        want = {"HELIX_DMS_STORE": "s3", "HELIX_DMS_S3_CREDENTIALS": "task-role", "HELIX_DMS_S3_KEY_PREFIX": f"{k}/",
                "HELIX_DMS_S3_ENDPOINT": "https://s3.{region}.amazonaws.com", "HELIX_DMS_S3_BUCKET": "{dms_bucket}",
                "HELIX_DMS_S3_REGION": "{region}", "HELIX_DMS_S3_PATH_STYLE": "false"}
        for name, w in want.items():
            if env.get(name) != w:
                t.f("D4", "deploy/aws/services.json", 0, f"{k}: {name} must be {w!r} (is {env.get(name)!r})")

    # ---------------- D5
    mods = {k: v for k, v in svcs.items() if v.get("kind") == "MODULE"}
    for k, v in mods.items():
        if v.get("desiredCount") != 1:
            t.f("D5", "deploy/aws/services.json", 0, f"{k}: a module runs exactly one task")
    msvc = [b for n, b in t.res.get("aws_ecs_service", []) if b.attrs.get("for_each")
            and b.attrs["for_each"].expr.strip() == "local.modules"]
    if not msvc:
        t.f("D5", "deploy/aws/ecs.tf", 0, "the modules need their own aws_ecs_service over local.modules")
    if len(msvc) > 1:
        t.f("D5", msvc[1].file, msvc[1].line, f"{len(msvc)} aws_ecs_service blocks over local.modules: exactly one (a "
                                              "second one is a second writer on each module's store)")
    if norm((t.locals.get("replicated") or Attr("", "", 0, "")).expr) != norm(REPLICATED_LOCAL):
        t.f("D5", "deploy/aws/locals.tf", (t.locals.get("replicated") or Attr("", "", 0, "")).line,
            f"local.replicated must be exactly {REPLICATED_LOCAL} (a module in it would run a second, replicated "
            "service on its single-writer store)")
    boot = 0
    wait = max([w for w in guard_waits(t).values() if w is not None] or [MODULE_GUARD_WAIT])
    for dfile in ("Dockerfile.finextract", "Dockerfile.aicam", "Dockerfile.autoscoring"):
        m = re.search(r"HEALTHCHECK[^\n]*--start-period=(\d+)s", t.read("docker", dfile))
        boot = max(boot, int(m.group(1)) if m else 0)
    for b in msvc:
        t.need("D5", b, "desired_count", 1)
        t.need("D5", b, "deployment_maximum_percent", 100)
        t.need("D5", b, "deployment_minimum_healthy_percent", 0)
        t.need("D5", b, "health_check_grace_period_seconds", int(math.ceil(wait)) + boot, how=">=")
    efs = t.one("aws_efs_file_system", "D5")
    t.need("D5", efs, "encrypted", True)
    bp = t.one("aws_efs_backup_policy", "D5")
    if bp is not None:
        bpp = bp.children("backup_policy")
        t.need("D5", bpp[0] if bpp else bp, "status", "ENABLED")
    t.one("aws_efs_access_point", "D5")
    mt = t.one("aws_efs_mount_target", "D5")
    if mt is not None:
        for attr, want in MOUNT_TARGET.items():
            if norm((mt.attrs.get(attr) or Attr("", "", 0, "")).expr) != norm(want):
                t.f("D5", mt.file, mt.line, f"a mount target in every Availability Zone, for every module: {attr} "
                                            f"must be exactly {want}")
    vols = [b for _, td in t.res.get("aws_ecs_task_definition", []) for b in td.walk()
            if b.type == "efs_volume_configuration"]
    if not vols:
        t.f("D5", "deploy/aws/ecs.tf", 0, "the module task definition mounts its EFS store")
    for b in vols:
        t.need("D5", b, "transit_encryption", "ENABLED")

    # ---------------- D6
    rsvc = [b for n, b in t.res.get("aws_ecs_service", []) if b.attrs.get("for_each")
            and b.attrs["for_each"].expr.strip() == "local.replicated"]
    maxpct = literal(rsvc[0].attrs["deployment_maximum_percent"].expr) if rsvc and "deployment_maximum_percent" in rsvc[0].attrs else None
    if len(rsvc) > 1:
        t.f("D6", rsvc[1].file, rsvc[1].line, f"{len(rsvc)} aws_ecs_service blocks over local.replicated: exactly one "
                                              "(the connection budget counts each Java entry's tasks once)")
    mc = params.get("max_connections")
    mcv = literal(mc.attrs["value"].expr) if mc and "value" in mc.attrs else None
    if not isinstance(maxpct, int) or not (isinstance(mcv, str) and mcv.isdigit()):
        t.f("D6", "deploy/aws/rds.tf", 0, "max_connections and the deployment maximum percent must be literals")
    else:
        need_conn = sum(v.get("desiredCount", 0) * (v.get("poolSize", 0) + 1) for v in java.values()) * maxpct / 100
        if need_conn > int(mcv):
            t.f("D6", mc.file, mc.line, f"max_connections {mcv} < sum(desiredCount x (poolSize + 1)) x {maxpct} % = "
                                        f"{int(need_conn)}")
    for k, v in java.items():
        if str(v.get("poolSize")) != (v.get("environment") or {}).get("HELIX_DB_POOL_SIZE"):
            t.f("D6", "deploy/aws/services.json", 0, f"{k}: HELIX_DB_POOL_SIZE must equal its poolSize")

    # ---------------- D7
    keys = t.res.get("aws_kms_key", [])
    if not keys:
        t.f("D7", "deploy/aws/kms.tf", 0, "a customer-managed key is required")
    for n, b in keys:
        t.need("D7", b, "enable_key_rotation", True)
    for n, b in t.res.get("aws_cloudwatch_log_group", []):
        t.ref("D7", b, "kms_key_id", r"aws_kms_key\.\w+\.arn", "the CMK")
        t.ref("D7", b, "retention_in_days", r"var\.log_retention_days", "var.log_retention_days")
    lrd = var("log_retention_days", "D7", no_default=True)
    floors = []
    for vb in (lrd.children("validation") if lrd is not None else []):
        c = norm((vb.attrs.get("condition") or Attr("", "", 0, "")).expr)
        m = re.fullmatch(r"contains\(\[(\d+(?:,\d+)*),?\],var\.log_retention_days\)", c)
        floors.append(min(int(x) for x in m.group(1).split(",")) if m else None)
        m = re.fullmatch(r"var\.log_retention_days>=(\d+)", c)
        floors.append(int(m.group(1)) if m else None)
    if lrd is not None and not any(f is not None and f >= 90 for f in floors):
        t.f("D7", lrd.file, lrd.line, "variable log_retention_days: a validation must be exactly "
                                      "contains([<values, each >= 90>], var.log_retention_days) or "
                                      "var.log_retention_days >= <n >= 90>")
    for n, b in t.res.get("aws_ecr_repository", []):
        for ec in b.children("encryption_configuration") or [b]:
            kk = ec.attrs.get("kms_key")
            if kk is None or not re.fullmatch(r"aws_kms_key\.\w+\.arn", kk.expr.strip()):
                t.f("D7", ec.file, ec.line if kk is None else kk.line,
                    f"aws_ecr_repository.{n}: encryption_configuration kms_key must be the CMK (is "
                    f"{kk.expr if kk else 'unset: the AWS-managed aws/ecr key'})")
    if efs is not None:
        t.ref("D7", efs, "kms_key_id", r"aws_kms_key\.\w+\.arn", "the CMK")

    # ---------------- S1-S6 (the services)
    for k, v in svcs.items():
        if v.get("kind") != "MODULE" and not (isinstance(v.get("desiredCount"), int) and v["desiredCount"] >= 2):
            t.f("S1", "deploy/aws/services.json", 0, f"{k}: two or more tasks (desiredCount {v.get('desiredCount')})")
    if not rsvc:
        t.f("S1", "deploy/aws/ecs.tf", 0, "the replicated services need an aws_ecs_service over local.replicated")
    for b in rsvc:
        t.ref("S1", b, "desired_count", r"each\.value\.desiredCount", "each.value.desiredCount")
        conds = " ".join(p.attrs["condition"].expr for lc in b.children("lifecycle") for p in lc.children("precondition")
                         if "condition" in p.attrs)
        if "each.value.desiredCount >= 2" not in conds:
            t.f("S1", b.file, b.line, "a precondition must refuse fewer than two tasks")
        t.need("S1", b, "health_check_grace_period_seconds", start_period or 300, how=">=")
    for n, b in t.res.get("aws_ecs_service", []):
        for cb in b.children("deployment_circuit_breaker") or [None]:
            if cb is None:
                t.f("S1", b.file, b.line, f"aws_ecs_service.{n}: the deployment circuit breaker is required")
                continue
            t.need("S1", cb, "enable", True)
            t.need("S1", cb, "rollback", True)
        t.need("S5", b, "enable_execute_command", False)
    tds = t.res.get("aws_ecs_task_definition", [])
    if not tds:
        t.f("S1", "deploy/aws/ecs.tf", 0, "no task definition")
    for n, td in tds:
        cd = td.attrs.get("container_definitions", Attr("", "", 0, td.file))
        txt = cd.expr
        m = re.search(r"startPeriod\s*=\s*(\d+)", txt)
        sp = int(m.group(1)) if m else None
        want_sp = min(ECS_START_PERIOD_CAP, start_period or ECS_START_PERIOD_CAP)
        if sp is None or sp < want_sp or sp > ECS_START_PERIOD_CAP:
            t.f("S1", cd.file, cd.line, f"the container healthCheck startPeriod must be a literal in [{want_sp}, "
                                        f"{ECS_START_PERIOD_CAP}] (is {sp})")
        # S2
        if not re.search(r"\bimage\s*=\s*var\.image_digests\[each\.key\]", txt):
            t.f("S2", cd.file, cd.line, "the image must be var.image_digests[each.key] (by digest)")
        # S3
        if not re.search(r"secrets\s*=\s*\[for name in each\.value\.secrets : \{ name = name, valueFrom = "
                         r"var\.secret_arns\[name\] \}\]", txt):
            t.f("S3", cd.file, cd.line, "secrets must be valueFrom var.secret_arns for each catalogue secret name")
        if not re.search(r"\benvironment\s*=\s*\[for name, value in local\.rendered_env\[each\.key\] : "
                         r"\{ name = name, value = value \}\][ \t]*\n", txt):
            t.f("S3", cd.file, cd.line, "the environment must be the catalogue's rendered environment only")
        # S5
        if re.search(r"privileged\s*=\s*true", txt) or not re.search(r"privileged\s*=\s*false", txt):
            t.f("S5", cd.file, cd.line, "privileged must be the literal false")
        if not re.search(r'drop\s*=\s*\["ALL"\]', txt) or re.search(r"\badd\s*=", txt):
            t.f("S5", cd.file, cd.line, 'capabilities drop ["ALL"] and add none')
        pm = re.search(r"portMappings\s*=\s*\[(.*?)\]\s*\n", txt, re.S)
        if not pm or len(re.findall(r"containerPort", pm.group(1))) != 1 or \
                not re.search(r"containerPort\s*=\s*each\.value\.port", pm.group(1)):
            t.f("S5", cd.file, cd.line, "exactly one port mapping, the catalogue port")
        # S6
        if not re.search(r"command\s*=\s*local\.health_command\[each\.key\]", txt):
            t.f("S6", cd.file, cd.line, "the container health check must be local.health_command[each.key]")
        # The container read as ONE literal object, key by key (the searches above read text, which a merge or a
        # second copy of a key would leave in place while Terraform applies something else).
        obj, why = container_object(txt, cd.file)
        if obj is None:
            t.f("S3", cd.file, cd.line, f"container_definitions must be exactly jsonencode([ {{ ... }} ]), one literal "
                                        f"container object with each key once (no merge, concat or for): {why}")
            continue
        extra = sorted(set(obj) - CONTAINER_KEYS - {"entryPoint", "command"})
        if extra:
            t.f("S3", cd.file, cd.line, f"the container definition holds only {', '.join(sorted(CONTAINER_KEYS))} "
                                        f"(not {', '.join(extra)}: environmentFiles, for one, would add environment "
                                        "the lint never reads)")
        for key, (cid, want) in CONTAINER_PINS.items():
            if norm(obj.get(key)) != norm(want):
                t.f(cid, cd.file, cd.line, f"the container's {key} must be exactly {' '.join(want.split())} "
                                           f"(is {' '.join((obj.get(key) or 'unset').split())})")
        try:
            hck = object_attrs(obj.get("healthCheck") or "", cd.file)
        except HclError:
            hck = None
        if hck is None or set(hck) - HEALTH_CHECK_KEYS or norm(hck.get("command")) != norm("local.health_command[each.key]"):
            t.f("S6", cd.file, cd.line, "the container healthCheck must be a literal object whose command is exactly "
                                        f"local.health_command[each.key] (keys {', '.join(sorted(HEALTH_CHECK_KEYS))})")
        hsp = literal(hck.get("startPeriod")) if hck else None
        if not isinstance(hsp, int) or isinstance(hsp, bool) or hsp < want_sp or hsp > ECS_START_PERIOD_CAP:
            t.f("S1", cd.file, cd.line, f"the container healthCheck startPeriod must be a literal in [{want_sp}, "
                                        f"{ECS_START_PERIOD_CAP}] (is {hck.get('startPeriod') if hck else 'unread'})")
    hc = t.locals.get("health_command")
    if hc is None or hc.expr.count("${v.health}") < 3:
        t.f("S6", "deploy/aws/locals.tf", 0, "every health command must probe the catalogue's health path")
    for n, b in t.res.get("aws_lb_target_group", []):
        for h in b.children("health_check") or [None]:
            if h is None or h.attrs.get("path", Attr("", "", 0, "")).expr.strip() != "each.value.health":
                t.f("S6", b.file, b.line, "the target group health check path must be the catalogue's health")
    # S2 (repositories, variable)
    var("image_digests", "S2", no_default=True)
    for n, b in t.res.get("aws_ecr_repository", []):
        t.need("S2", b, "image_tag_mutability", "IMMUTABLE")
        for sc in b.children("image_scanning_configuration") or [b]:
            t.need("S2", sc, "scan_on_push", True)
        for ec in b.children("encryption_configuration") or [b]:
            t.need("S2", ec, "encryption_type", "KMS")
    # S3 (the rendered environment is the catalogue's: its calls, then its environment with the closed placeholder set
    # filled from the template's own values, and nothing else)
    for problem in rendered_env_problems(t):
        t.f("S3", "deploy/aws/locals.tf", (t.locals.get("rendered_env") or Attr("", "", 0, "")).line, problem)
    # S3 (variable, no stored secret)
    var("secret_arns", "S3", no_default=True)       # its type and validation, exactly: S8
    for rt in ("aws_secretsmanager_secret_version", "aws_ssm_parameter"):
        for n, b in t.res.get(rt, []):
            t.f("S3", b.file, b.line, f"{rt}: Terraform never holds a secret value")
    # S4: the rendered environment passes the air-gap self-check
    sys.path.insert(0, os.path.join(t.root, "scripts"))
    try:
        import importlib
        ac = importlib.import_module("airgap_check")
        importlib.reload(ac)
    except Exception as e:
        t.f("S4", "scripts/airgap_check.py", 0, f"airgap_check could not be imported: {e}")
        ac = None
    internal = {"s3.%s.amazonaws.com" % SAMPLE["{region}"], SAMPLE["{db_endpoint}"]} | set(svcs)
    if ac is not None:
        for k, v in svcs.items():
            env = dict(v.get("calls") or {})
            for name, val in (v.get("environment") or {}).items():
                for ph, s in SAMPLE.items():
                    val = str(val).replace(ph, s)
                env[name] = val
            unknown = set(re.findall(r"\{[a-z_]+\}", " ".join(map(str, (v.get("environment") or {}).values())))) - PLACEHOLDERS
            if unknown:
                t.f("S4", "deploy/aws/services.json", 0, f"{k}: unknown placeholder(s) {sorted(unknown)}")
            rep = ac.run(env, internal)
            for row in rep.failed():
                t.f("S4", "deploy/aws/services.json", 0, f"{k}: airgap_check {row['check']} fails: {row['title']}"
                                                         f" ({row.get('detail', '')})")
    # S5: no Prometheus / scrape listener, no actuator widening
    for k, v in svcs.items():
        for name in (v.get("environment") or {}):
            if name in ("HELIX_METRICS_SCRAPE_PORT",) or name.startswith("MANAGEMENT_ENDPOINTS_WEB_EXPOSURE"):
                t.f("S5", "deploy/aws/services.json", 0, f"{k}: {name} would expose metrics")
    # S7: each module runs under the single-writer guard on its store
    guard = os.path.join(t.root, "docker", "module_single_writer.py")
    if not os.path.isfile(guard):
        t.f("S7", "docker/module_single_writer.py", 0, "the module single-writer guard is missing")
    for k, v in mods.items():
        dfile = MODULE_DOCKERFILES.get(k)
        if dfile is None:
            t.f("S7", "deploy/aws/services.json", 0, f"{k}: no module Dockerfile is known for it")
            continue
        for problem in guard_problems(t, dfile):
            t.f("S7", f"docker/{dfile}", 0, f"{k}: {problem}")
    stores = {k: (_module_cmd(t, d)[2] or [None] * 4)[3] for k, d in MODULE_DOCKERFILES.items()}
    for n, td in tds:
        txt = td.attrs.get("container_definitions", Attr("", "", 0, td.file)).expr
        mounts = re.findall(r'containerPath\s*=\s*"([^"]*)"', txt)
        if len(set(stores.values())) != 1 or mounts != [next(iter(stores.values()))]:
            t.f("S7", td.file, td.line, f"the module task mounts its store at {mounts}, the guard locks "
                                        f"{sorted(set(map(str, stores.values())))}: they must be the one path")
    for k, v in mods.items():
        st = stores.get(k)
        for name, val in (v.get("environment") or {}).items():
            if re.search(r"(_DIR|_DB|_ROOT|_PATH|_DATABASE_URL|_LOG|_STORE)$", name):
                path = re.sub(r"^sqlite:///", "", str(val))
                if not st or not (path == st or path.startswith(st.rstrip("/") + "/")):
                    t.f("S7", "deploy/aws/services.json", 0, f"{k}: {name}={val} is outside the guarded store {st}")
    for n, td in tds:
        txt = td.attrs.get("container_definitions", Attr("", "", 0, td.file)).expr
        if re.search(r"\b(entryPoint|command)\s*=", re.sub(r"healthCheck\s*=\s*\{[^}]*\}", "", txt)):
            t.f("S7", td.file, td.line, "a task definition must not override the image's command (the guard runs "
                                        "first)")

    # S8: IAM least privilege
    # The input ARNs are whole secrets, never a wildcard: the validation is read exactly (Terraform requires every
    # validation to hold, so one exact block is enough).
    sa = t.vars.get("secret_arns")
    if sa is None:
        t.f("S8", "deploy/aws/variables.tf", 0, "variable secret_arns is missing")
    else:
        if norm((sa.attrs.get("type") or Attr("", "", 0, "")).expr) != "map(string)":
            t.f("S8", sa.file, sa.line, "variable secret_arns: type must be map(string) (one ARN per secret name)")
        if not any(norm((vb.attrs.get("condition") or Attr("", "", 0, "")).expr) == norm(S8_SECRET_ARN_VALIDATION)
                   for vb in sa.children("validation")):
            t.f("S8", sa.file, sa.line, f"variable secret_arns: a validation must be exactly {S8_SECRET_ARN_VALIDATION} "
                                        "(whole Secrets Manager secret ARNs, so the execution role reads exactly those)")
    for n, d in t.data.get("aws_iam_policy_document", []):
        where = f"aws_iam_policy_document.{n}"
        vocab = S8_DOC_ACTIONS.get(n)
        if vocab is None:
            t.f("S8", d.file, d.line, f"{where}: not a policy document this lint knows ({', '.join(sorted(S8_DOC_ACTIONS))}"
                                      "): add its action vocabulary and checks, or remove it")
        if n == S8_TRUST_DOCUMENT:
            for st in d.children("statement"):
                conds = st.children("condition")
                if len(conds) != 1 or conds[0].blocks or \
                        {k: norm(v.expr) for k, v in conds[0].attrs.items()} != \
                        {k: norm(v) for k, v in S8_TRUST_CONDITION.items()}:
                    t.f("S8", st.file, st.line, f"{where}: the trust statement's one condition is exactly StringEquals "
                                                "aws:SourceAccount = [data.aws_caller_identity.current.account_id] (no "
                                                "other account's task may assume a role)")
        for an, a in d.attrs.items():
            if an not in S8_DOC_ATTRS:
                t.f("S8", a.file, a.line, f"{where}: no {an} (a policy document is its literal statement blocks only: a "
                                          "source or override document is merged in without the lint reading it)")
        for blk in d.blocks:
            if blk.type != "statement":
                t.f("S8", blk.file, blk.line, f"{where}: no {blk.type} {' '.join(blk.labels)} block (every statement is "
                                              "a literal statement block the lint reads)".replace("  ", " "))
        for st in d.children("statement"):
            for an, a in st.attrs.items():
                if an in ("not_actions", "not_resources"):
                    t.f("S8", a.file, a.line, f"{where}: no {an} (a statement names what it allows)")
                elif an not in S8_STATEMENT_ATTRS:
                    t.f("S8", a.file, a.line, f"{where}: a statement holds only sid, effect, actions and resources "
                                              f"(not {an})")
            for blk in st.blocks:
                if blk.type == "not_principals":
                    t.f("S8", blk.file, blk.line, f"{where}: no not_principals")
                elif blk.type not in S8_STATEMENT_BLOCKS:
                    t.f("S8", blk.file, blk.line, f"{where}: a statement's blocks are principals and condition only "
                                                  f"(not {blk.type} {' '.join(blk.labels)})".replace(" )", ")"))
            for pr in st.children("principals"):
                if set(pr.attrs) != {"type", "identifiers"} or pr.blocks or \
                        literal((pr.attrs.get("type") or Attr("", "", 0, "")).expr) != "Service" or \
                        literal((pr.attrs.get("identifiers") or Attr("", "", 0, "")).expr) != ["ecs-tasks.amazonaws.com"]:
                    t.f("S8", pr.file, pr.line, f"{where}: the only principal a role trusts is the ECS tasks service "
                                                "(type Service, identifiers [ecs-tasks.amazonaws.com])")
            acts = literal(st.attrs["actions"].expr) if "actions" in st.attrs else None
            res = st.attrs.get("resources")
            if not isinstance(acts, list):
                t.f("S8", st.file, st.line, f"{where}: actions must be a literal list")
                continue
            for a in acts:
                if "*" in a or "?" in a:
                    t.f("S8", st.file, st.line, f"{where}: action {a!r} (no wildcard action, partial ones included)")
                elif re.match(r"(?i)(iam|sts):", a) and n != S8_TRUST_DOCUMENT:
                    t.f("S8", st.file, st.line, f"{where}: action {a!r}: no iam: or sts: action outside the trust "
                                                f"document {S8_TRUST_DOCUMENT} (a role that may change a policy or assume "
                                                "a role may grant itself anything)")
                elif vocab is not None and a not in vocab:
                    t.f("S8", st.file, st.line, f"{where}: action {a!r} is not in this document's vocabulary "
                                                f"({', '.join(vocab)}, each spelled exactly so)")
            rexpr = res.expr.strip() if res is not None else ""
            if res is not None and n != S8_EXECUTION_DOCUMENT and norm(rexpr) in {norm(x) for x in S8_DOC_RESOURCE_EXPRS}:
                t.f("S8", res.file, res.line, f"{where}: resources {rexpr} only in the execution document (the "
                                              "input secrets, every log group and every repository are the execution "
                                              "role's alone)")
            items = None
            if res is not None and norm(rexpr) not in {norm(x) for x in S8_DOC_RESOURCE_EXPRS}:
                try:
                    items = split_items(rexpr) if rexpr.startswith("[") else None
                except HclError:
                    items = None
                if items is None or any(not (isinstance(literal(i), str) or re.fullmatch(S8_ARN_REF, i)
                                             or re.fullmatch(S8_S3_PREFIX_ITEM, i)) for i in items):
                    t.f("S8", res.file, res.line, f"{where}: resources {rexpr} must be a list of literal strings, "
                                                  "resource ARNs (aws_<type>.<name>[each.key].arn) or the service's own "
                                                  "<bucket>/<service>/*, or exactly one of "
                                                  f"{', '.join(S8_DOC_RESOURCE_EXPRS)} (values(var.secret_arns) is the "
                                                  "only variable a resource reads)")
                    items = []
            decoded = [literal(i) for i in items or [] if isinstance(literal(i), str)]
            if literal(rexpr) == ["*"]:
                if acts != ["ecr:GetAuthorizationToken"]:
                    t.f("S8", st.file, st.line, f"{where}: a \"*\" resource is allowed only for "
                                                "ecr:GetAuthorizationToken (the API takes no resource)")
            elif (re.search(r"[*?]", rexpr) or any(re.search(r"[*?]", v) for v in decoded)) and not (
                    (re.fullmatch(S8_S3_OWN_PREFIX, rexpr) and all(a.startswith("s3:") for a in acts))
                    or (norm(rexpr) == norm(S8_LOG_STREAMS)
                        and set(acts) <= {"logs:CreateLogStream", "logs:PutLogEvents"})):
                t.f("S8", st.file, st.line, f"{where}: resources {rexpr} hold a wildcard (the only ones are the "
                                            "service's own <bucket>/<service>/*, its own log groups' streams and the "
                                            "ecr:GetAuthorizationToken \"*\")")
            if any(a.lower().startswith("s3:") for a in acts) and (
                    res is None or not re.fullmatch(S8_S3_OWN_PREFIX, rexpr)
                    or not set(acts) <= {"s3:GetObject", "s3:PutObject"}):
                t.f("S8", st.file, st.line, f"{where}: S3 only GetObject / PutObject, and only the one resource "
                                            "<bucket>/<service>/*")
            if any(a.lower().startswith("kms:") for a in acts):
                via = [c for c in st.children("condition")
                       if literal(c.attrs.get("variable", Attr("", '""', 0, "")).expr) == "kms:ViaService"]
                ok = False
                for c in via:
                    try:
                        vals = split_items((c.attrs.get("values") or Attr("", "", 0, "")).expr)
                    except HclError:
                        vals = []
                    ok = ok or (literal((c.attrs.get("test") or Attr("", "", 0, "")).expr) == "StringEquals"
                                and bool(vals) and all(re.fullmatch(S8_VIA_SERVICE_VALUE, v) for v in vals))
                if not ok:
                    t.f("S8", st.file, st.line, f"{where}: KMS only through a named service: a condition with test "
                                                "StringEquals, variable kms:ViaService and each value "
                                                "\"<service>.${var.region}.amazonaws.com\"")
    # Every jsonencode policy (role, key, bucket, file system, endpoint): each statement Sid'd; a named exception is
    # exactly its pinned text; any other Allow names its Action and Resource literally (or a resource's own ARN), trusts
    # only a role of this tree, and holds no Not* element and no wildcard.
    for rt in S8_POLICY_RESOURCES:
        for n, b in t.res.get(rt, []):
            where, pa = f"{rt}.{n}", b.attrs.get("policy")
            if pa is None or re.fullmatch(r"data\.aws_iam_policy_document\.\w+(\[each\.key\])?\.json", pa.expr.strip()):
                continue    # none (an endpoint's is N3's; a key's is AWS's default) or a policy document read above
            stmts = policy_statements(pa.expr, pa.file)
            if stmts is None:
                t.f("S8", pa.file, pa.line, f"{where}: the policy must be a literal jsonencode of its statements or a "
                                            f"checked policy document (the lint cannot read {pa.expr[:40]!r})")
                continue
            for s in stmts:
                sid, effect = literal(s.get("Sid")), literal(s.get("Effect"))
                if not isinstance(sid, str) or effect not in ("Allow", "Deny"):
                    t.f("S8", pa.file, pa.line, f"{where}: every policy statement carries a literal Sid and Effect (so "
                                                "the lint can read each one)")
                    continue
                extra = sorted(set(s) - S8_JSON_ELEMENTS)
                if extra:
                    t.f("S8", pa.file, pa.line, f"{where}: statement {sid}: no element {', '.join(extra)} (a statement "
                                                "holds Sid, Effect, Principal, Action, Resource and Condition)")
                if effect != "Allow":
                    continue
                exc = S8_EXCEPTIONS.get((rt, n, sid))
                if exc is not None:
                    if rt != "aws_vpc_endpoint" and \
                            {k: norm(v) for k, v in s.items() if k != "Sid"} != {k: norm(v) for k, v in exc.items()}:
                        t.f("S8", pa.file, pa.line, f"{where}: statement {sid} is a named exception and must be exactly "
                                                    + "; ".join(f"{k} = {v}" for k, v in exc.items()))
                    continue
                acts = str_list(s.get("Action"))
                if set(s) & {"NotAction", "NotResource", "NotPrincipal"} or acts is None:
                    t.f("S8", pa.file, pa.line, f"{where}: statement {sid}: an Allow names its Action literally (no "
                                                "NotAction / NotResource / NotPrincipal)")
                    continue
                for a in acts:
                    if re.match(r"(?i)(iam|sts):", a):
                        t.f("S8", pa.file, pa.line, f"{where}: statement {sid}: no iam: or sts: action ({a}) outside the "
                                                    f"trust document {S8_TRUST_DOCUMENT}")
                wild = [a for a in acts if "*" in a or "?" in a]
                if wild:
                    t.f("S8", pa.file, pa.line, f"{where}: statement {sid}: a wildcard Allow action {wild} (only the "
                                                "named exceptions: the key policy's AccountAdministers kms:*, AWS's "
                                                "default key policy, and the interface endpoints' account-bounded "
                                                "statement)")
                r = s.get("Resource")
                try:
                    ritems = None if r is None else split_items(r) if r.lstrip().startswith("[") else [r.strip()]
                except HclError:
                    ritems = None
                if ritems is None or not ritems or any(
                        not ((isinstance(literal(i), str) and not re.search(r"[*?]", literal(i)))
                             or re.fullmatch(S8_ARN_REF, i)) for i in ritems):
                    t.f("S8", pa.file, pa.line, f"{where}: statement {sid}: an Allow names its Resource as literal "
                                                "ARNs with no wildcard or a resource's own ARN (aws_<type>.<name>"
                                                f"[each.key].arn), never a local or a variable (is {r})")
                p = s.get("Principal")
                if p is not None:
                    try:
                        pv = object_attrs(p)
                        pitems = split_items(pv["AWS"]) if pv.get("AWS", "").lstrip().startswith("[") else \
                            [pv.get("AWS", "").strip()]
                    except HclError:
                        pv, pitems = {}, []
                    if set(pv) != {"AWS"} or not pitems or any(not re.fullmatch(S8_ROLE_REF, i) for i in pitems):
                        t.f("S8", pa.file, pa.line, f"{where}: statement {sid}: an Allow trusts only a role of this "
                                                    "tree, { AWS = aws_iam_role.<name>[each.key].arn } (no wildcard, "
                                                    f"literal account or service principal, local or variable; is {p})")
    for n, b in t.res.get("aws_kms_key", []):
        stmts = policy_statements((b.attrs.get("policy") or Attr("", "", 0, "")).expr, b.file) \
            if "policy" in b.attrs else None
        if stmts is not None and sorted(str(literal(x.get("Sid"))) for x in stmts) != sorted(S8_KEY_POLICY_SIDS):
            t.f("S8", b.file, b.line, f"aws_kms_key.{n}: the key policy is exactly {' and '.join(S8_KEY_POLICY_SIDS)} "
                                      "(each pinned whole; any other grant on the key is refused)")
    for n, b in t.res.get("aws_efs_file_system_policy", []):
        stmts = policy_statements((b.attrs.get("policy") or Attr("", "", 0, "")).expr, b.file) or []
        got = {literal(x.get("Sid")): x for x in stmts}
        if not stmts or len(got) != len(stmts) or set(got) != set(EFS_POLICY_STATEMENTS) or any(
                {k: norm(v) for k, v in got[sid].items() if k != "Sid"} != {k: norm(v) for k, v in want.items()}
                for sid, want in EFS_POLICY_STATEMENTS.items()):
            t.f("S8", b.file, b.line, f"aws_efs_file_system_policy.{n}: the module store's policy is exactly "
                                      "ModuleTaskRoleMounts (ClientMount / ClientWrite for its own task role, only "
                                      "through its access point) and DenyInsecureTransport (TLS only), each whole")
    for n, b in t.res.get("aws_iam_role", []):
        if "managed_policy_arns" in b.attrs or b.children("inline_policy") or "inline_policy" in b.attrs:
            t.f("S8", b.file, b.line, f"aws_iam_role.{n}: no managed_policy_arns or inline_policy on the role (only "
                                      "aws_iam_role_policy from a checked policy document)")
        if norm((b.attrs.get("assume_role_policy") or Attr("", "", 0, "")).expr) != norm(S8_TRUST_POLICY):
            t.f("S8", b.file, b.line, f"aws_iam_role.{n}: the trust policy must be exactly {S8_TRUST_POLICY}")
    for n, b in t.res.get("aws_iam_role_policy", []):
        pol = (b.attrs.get("policy") or Attr("", "", 0, "")).expr.strip()
        if not re.fullmatch(r"data\.aws_iam_policy_document\.\w+(\[each\.key\])?\.json", pol):
            t.f("S8", b.file, b.line, f"aws_iam_role_policy.{n}: the policy must be a checked policy document "
                                      "(data.aws_iam_policy_document, where every S3, KMS and resource rule applies)")
            continue
        role = norm((b.attrs.get("role") or Attr("", "", 0, "")).expr)
        if (pol == S8_EXECUTION_POLICY[0] and role != norm(S8_EXECUTION_POLICY[1])) or \
                (re.fullmatch(S8_TASK_ROLE_POLICY[0], pol) and role != norm(S8_TASK_ROLE_POLICY[1])) or \
                (pol != S8_EXECUTION_POLICY[0] and not re.fullmatch(S8_TASK_ROLE_POLICY[0], pol)):
            t.f("S8", b.file, b.line, f"aws_iam_role_policy.{n}: the execution document goes only on "
                                      f"{S8_EXECUTION_POLICY[1]}, a per-entry document only on {S8_TASK_ROLE_POLICY[1]} "
                                      f"(is {pol} on {role or 'no role'})")
    for n, td in t.res.get("aws_ecs_task_definition", []):
        for attr, want in S8_TASK_DEFINITION_ROLES.items():
            if norm((td.attrs.get(attr) or Attr("", "", 0, "")).expr) != norm(want):
                t.f("S8", td.file, td.line, f"aws_ecs_task_definition.{n}: {attr} must be exactly {want} (each container "
                                            "runs under its own entry's task role)")
    for rt in ("aws_iam_policy", "aws_iam_role_policy_attachment", "aws_iam_policy_attachment", "aws_iam_user"):
        for n, b in t.res.get(rt, []):
            t.f("S8", b.file, b.line, f"{rt}: only inline least-privilege role policies")

    # ---------------- P1
    bk = t.tf.get(BACKEND_FILE)
    if bk is not None:
        tb = bk.blocks[0] if len(bk.blocks) == 1 and bk.blocks[0].type == "terraform" else None
        be = tb.blocks[0] if tb is not None and len(tb.blocks) == 1 and tb.blocks[0].type == "backend" else None
        if bk.attrs or tb is None or tb.attrs or be is None or len(be.labels) != 1 or be.attrs or be.blocks:
            t.f("P1", bk.file, 1, f"{BACKEND_FILE} holds only terraform {{ backend \"<type>\" {{}} }} (the bank's state "
                                  "backend; its settings are given at terraform init with -backend-config)")
    tf_blocks = [b for b in t.top if b.type == "terraform" and os.path.basename(b.file) != BACKEND_FILE]
    if len(tf_blocks) != 1:
        t.f("P1", "deploy/aws", 0, "exactly one terraform block (besides the bank's backend.tf)")
    for b in tf_blocks:
        rv = literal(b.attrs["required_version"].expr) if "required_version" in b.attrs else None
        if not (isinstance(rv, str) and re.fullmatch(r"= \d+\.\d+\.\d+", rv)):
            t.f("P1", b.file, b.line, f"required_version must be pinned exactly (= x.y.z), is {rv!r}")
        for rp in b.children("required_providers"):
            for name, a in rp.attrs.items():
                m = re.search(r'version\s*=\s*"([^"]*)"', a.expr)
                if not m or not re.fullmatch(r"= \d+\.\d+\.\d+", m.group(1)):
                    t.f("P1", a.file, a.line, f"provider {name} must be pinned exactly (= x.y.z)")
        if b.children("backend") or b.children("cloud"):
            t.f("P1", b.file, b.line, "no backend block: the bank names its state backend")
    for b in t.top:
        if b.type == "module":
            t.f("P1", b.file, b.line, "one root module: no sub-module")
        if b.type == "provider":
            rg = b.attrs.get("region")
            if rg is None or rg.expr.strip() != "var.region":
                t.f("R1", b.file, b.line, "the provider's region must be var.region (never a literal)")
    var("region", "R1", no_default=True)

    # ---------------- R1
    for rt in R1_TYPES:
        for n, b in t.res.get(rt, []):
            t.f("R1", b.file, b.line, f"{rt}: no cross-region copy (data residency)")
    for name, text in texts.items():
        for m in re.finditer(r"\b(replicate_source_db|copy_action|replica_regions|replication_configuration)\b", text):
            t.f("R1", f"deploy/aws/{name}", line_of(text, m.start()), f"{m.group(1)}: no cross-region copy")

    # ---------------- every for_each, every one-object type, every attachment (each under the criterion it protects)
    # A for_each is exactly the collection its block iterates: a filtered or rewritten collection (`{ for k, v in
    # local.modules : k => v if false }`, a merge into each.value) keeps the checked block in the text while Terraform
    # creates it for fewer entries, none, or with other values.
    for (kind, rtype), (cid, pins) in FOR_EACH_PINS.items():
        for n, b in (t.res if kind == "resource" else t.data).get(rtype, []):
            fe, want = b.attrs.get("for_each"), pins.get(n)
            if want is None and fe is not None:
                t.f(cid, fe.file, fe.line, f"{kind} {rtype}.{n}: no for_each (only "
                                           + (", ".join(f"{rtype}.{k} over {v}" for k, v in sorted(pins.items()))
                                              or "none of this type") + " iterates)")
            elif want is not None and norm(fe.expr if fe else "") != norm(want):
                t.f(cid, fe.file if fe else b.file, fe.line if fe else b.line,
                    f"{kind} {rtype}.{n}: for_each must be exactly {want} (is {fe.expr if fe else 'unset'}; a filtered "
                    "or rewritten collection would create the checked block for fewer entries, none, or other values)")
    for rtype, cid in SINGLETONS.items():
        lst = t.res.get(rtype, [])
        if len(lst) != 1:
            b = lst[1][1] if len(lst) > 1 else None
            t.f(cid, b.file if b else "deploy/aws", b.line if b else 0,
                f"exactly one {rtype} ({len(lst)}: "
                + ("a second one on the same object, applied after the checked one, would replace it)" if lst
                   else "none)"))
    db_i = (t.res.get("aws_db_instance") or [(None, None)])[0][1]
    for attr, (cid, want) in DB_ATTACHMENTS.items():
        if db_i is not None and norm((db_i.attrs.get(attr) or Attr("", "", 0, "")).expr) != norm(want):
            t.f(cid, db_i.file, db_i.line, f"aws_db_instance: {attr} must be exactly {want} (the checked group is the one "
                                           "the database uses)")
    for rtype in S3_BUCKET_TYPES:
        for n, b in t.res.get(rtype, []):
            if norm((b.attrs.get("bucket") or Attr("", "", 0, "")).expr) != norm(S3_BUCKET_ATTACHMENT):
                t.f("D4", b.file, b.line, f"{rtype}.{n}: bucket must be exactly {S3_BUCKET_ATTACHMENT} (the document "
                                          "store, the bucket D4 checks)")
    for n, b in t.res.get("aws_wafv2_web_acl_association", []):
        for attr, want in WAF_ASSOCIATION.items():
            if norm((b.attrs.get(attr) or Attr("", "", 0, "")).expr) != norm(want):
                t.f("E5", b.file, b.line, f"aws_wafv2_web_acl_association.{n}: {attr} must be exactly {want} (the "
                                          "checked web ACL on the load balancer)")
    for n, b in t.res.get("aws_wafv2_web_acl_logging_configuration", []):
        for attr, want in (("resource_arn", WAF_ACL_ARN), ("log_destination_configs", WAF_LOG_DESTINATION)):
            if norm((b.attrs.get(attr) or Attr("", "", 0, "")).expr) != norm(want):
                t.f("E5", b.file, b.line, f"aws_wafv2_web_acl_logging_configuration.{n}: {attr} must be exactly {want}")
    for rtype in EFS_ATTACHED_TYPES:
        for n, b in t.res.get(rtype, []):
            if norm((b.attrs.get("file_system_id") or Attr("", "", 0, "")).expr) != norm(EFS_FILE_SYSTEM_ID):
                t.f("D5", b.file, b.line, f"{rtype}.{n}: file_system_id must be exactly {EFS_FILE_SYSTEM_ID} (each "
                                          "module's own file system)")

    # ---------------- L1
    # No `count`: the template uses none, and `count = 0` keeps a checked block in the text while Terraform creates no
    # instance of it (a for_each is pinned per block above, under its criterion).
    for b in t.top:
        if b.type in ("resource", "data") and "count" in b.attrs:
            a = b.attrs["count"]
            t.f("L1", a.file, a.line, f"{b.type} {'.'.join(b.labels)}: no count (the template uses none; count = 0 "
                                      "would keep this checked block in the text while Terraform creates nothing)")
    for rt, lst in t.res.items():
        if rt not in KNOWN_RESOURCES | R1_TYPES | N2_TYPES | REFUSED_TYPES:
            for n, b in lst:
                t.f("L1", b.file, b.line, f"resource type {rt} is not one this lint knows: add its checks or remove it")
    for dt, lst in t.data.items():
        if dt not in KNOWN_DATA:
            for n, b in lst:
                t.f("L1", b.file, b.line, f"data type {dt} is not one this lint knows: add its checks or remove it")

    # ---------------- L2
    ids = set(re.findall(r"^\|\s*([A-Z]\d+)\s*\|", doc, re.M))
    for cid in CHECK_IDS:
        if cid not in ids:
            t.f("L2", "docs/DEPLOYMENT-AWS.md", 0, f"check {cid} has no row in the document")
    for cid in sorted(ids - set(CHECK_IDS)):
        t.f("L2", "docs/DEPLOYMENT-AWS.md", 0, f"criterion {cid} has no check in this lint")


def lint(root):
    t = Tree(root).load()
    compose, start_period = check_catalogue(t)
    check_template(t, compose, start_period)
    return t.findings


# ============================================================ selftest

def _sub(path, old, new, count=1):
    def f(root):
        p = os.path.join(root, path)
        s = open(p, encoding="utf-8", newline="").read()
        if old not in s:
            raise AssertionError(f"selftest plant: {old!r} not in {path}")
        open(p, "w", encoding="utf-8", newline="").write(s.replace(old, new, count))
    return f


def _cat(mut):
    def f(root):
        p = os.path.join(root, "deploy", "aws", "services.json")
        d = json.load(open(p, encoding="utf-8"))
        mut(d["services"])
        json.dump(d, open(p, "w", encoding="utf-8", newline=""), indent=2)
    return f


def _add(path, text):
    def f(root):
        with open(os.path.join(root, path), "a", encoding="utf-8", newline="") as fh:
            fh.write(text)
    return f


def _write(*files):
    """Create each (path, text) under the copy, its directories included."""
    def f(root):
        for path, text in files:
            os.makedirs(os.path.dirname(os.path.join(root, path)), exist_ok=True)
            with open(os.path.join(root, path), "w", encoding="utf-8", newline="") as fh:
                fh.write(text)
    return f


def _resub(path, pattern, repl):
    def f(root):
        p = os.path.join(root, path)
        s = open(p, encoding="utf-8", newline="").read()
        s2, n = re.subn(pattern, repl, s, count=1, flags=re.S)
        if n != 1:
            raise AssertionError(f"selftest plant: {pattern!r} not in {path}")
        open(p, "w", encoding="utf-8", newline="").write(s2)
    return f


def _all(*fs):
    """Apply each plant step in turn (a plant that edits two files)."""
    def f(root):
        for g in fs:
            g(root)
    return f


def _move(src, pattern, dst):
    """Cut the block `pattern` matches out of src and write it, alone, to dst (both under deploy/aws)."""
    def f(root):
        p = os.path.join(root, "deploy", "aws", src)
        s = open(p, encoding="utf-8", newline="").read()
        m = re.search(pattern, s, re.S)
        if not m:
            raise AssertionError(f"selftest plant: {pattern!r} not in {src}")
        open(p, "w", encoding="utf-8", newline="").write(s[:m.start()] + s[m.end():])
        with open(os.path.join(root, "deploy", "aws", dst), "w", encoding="utf-8", newline="") as fh:
            fh.write(m.group(0))
    return f


def _cr_hide(path, head):
    """Write the top-level block starting `head` on CR-separated lines behind a `#` comment: HCL ends the comment only
    at LF or CRLF, so Terraform reads the whole block as that one comment."""
    def f(root):
        p = os.path.join(root, path)
        s = open(p, encoding="utf-8", newline="").read()
        i = s.index(head)
        j = s.index("\n}\n", i) + 2
        open(p, "w", encoding="utf-8", newline="").write(s[:i] + "# (the block below)\r" + s[i:j].replace("\n", "\r")
                                                         + s[j:])
    return f


def _crlf(path):
    def f(root):
        p = os.path.join(root, path)
        s = open(p, encoding="utf-8", newline="").read()
        open(p, "w", encoding="utf-8", newline="").write(s.replace("\n", "\r\n"))
    return f


_LOCAL_EVERYTHING = _sub("deploy/aws/locals.tf", "  dms_bucket = ", '  everything = "*"\n  anyone     = "*"\n\n  dms_bucket = ')
_MODULE_SERVICE_GROUPS = ("    security_groups  = [aws_security_group.service[each.key].id]\n    assign_public_ip = false\n  }\n\n"
                          "  service_connect_configuration {")
_REPLICATED_SERVICE_GROUPS = ("    security_groups  = [aws_security_group.service[each.key].id]\n    assign_public_ip = false\n  }\n\n"
                              "  # Service")


def _ecs_service(name, for_each, task_definition, replicated=False):
    """A complete aws_ecs_service (circuit breaker, ECS Exec off, no public address; a module's or, `replicated`, a
    replicated service's counts and precondition) appended to ecs.tf."""
    counts = ('  desired_count                      = each.value.desiredCount\n'
              '  deployment_maximum_percent         = 200\n  deployment_minimum_healthy_percent = 100\n'
              '  health_check_grace_period_seconds  = 300\n') if replicated else \
             ('  desired_count                      = 1\n'
              '  deployment_maximum_percent         = 100\n  deployment_minimum_healthy_percent = 0\n'
              '  health_check_grace_period_seconds  = 600\n')
    pre = ('\n  lifecycle {\n    precondition {\n      condition     = each.value.desiredCount >= 2\n'
           '      error_message = "two or more"\n    }\n  }\n') if replicated else ""
    return _add("deploy/aws/ecs.tf",
                f'\nresource "aws_ecs_service" "{name}" {{\n  for_each = {for_each}\n\n  name = each.key\n'
                '  cluster                            = aws_ecs_cluster.main.id\n'
                f'  task_definition                    = {task_definition}\n'
                '  launch_type                        = "FARGATE"\n' + counts +
                '  enable_execute_command             = false\n\n'
                '  deployment_circuit_breaker {\n    enable   = true\n    rollback = true\n  }\n\n'
                '  network_configuration {\n    subnets          = [for s in aws_subnet.private : s.id]\n'
                '    security_groups  = [aws_security_group.service[each.key].id]\n    assign_public_ip = false\n  }\n'
                + pre + '}\n')


_WAF_ALLOW_ALL_RULE = ('    name     = "allow-all"\n    priority = 1\n\n    action {\n      allow {}\n    }\n\n    statement {\n'
                       '      size_constraint_statement {\n        comparison_operator = "GE"\n        size                = 0\n\n'
                       '        field_to_match {\n          uri_path {}\n        }\n\n        text_transformation {\n'
                       '          priority = 0\n          type     = "NONE"\n        }\n      }\n    }\n\n'
                       '    visibility_config {\n      cloudwatch_metrics_enabled = false\n'
                       '      metric_name                = "allow-all"\n      sampled_requests_enabled   = false\n    }\n')

_TASK_EFS_DOC = 'data "aws_iam_policy_document" "task_efs" {\n  for_each = local.modules\n'
_TASK_S3_DOC = 'data "aws_iam_policy_document" "task_s3" {\n  for_each = local.java\n'


PLANTS = {
    "C1": _sub("scripts/run-all.sh", "[limit-service]=8088", "[limit-service]=8098"),
    "C2": _cat(lambda s: s["copilot-service"].pop("memory")),
    "C3": _cat(lambda s: s["copilot-service"]["calls"].pop("RISK_SERVICE_URL")),
    "C4": _sub("docker-compose.yml", "    networks: [default, autoscoring-net]\n    depends_on: [config-service, origination-service]",
               "    networks: [default, autoscoring-net, aicam-net]\n    depends_on: [config-service, origination-service]"),
    "C5": _sub("gateway-service/src/main/resources/application.yml", "uri: ${COPILOT_SERVICE_URL:http://localhost:8087}",
               "uri: ${COPILOT2_SERVICE_URL:http://localhost:8087}"),
    "C6": _sub("docker/Dockerfile.autoscoring", "%s/api/health'", "%s/api/healthz'"),
    "C7": _cat(lambda s: s["copilot-service"]["environment"].update({"HELIX_FIELD_KEY": "x"})
               or s["copilot-service"]["secrets"].remove("HELIX_FIELD_KEY")),
    "C8": _cat(lambda s: s["copilot-service"]["environment"].update({"HELIX_NOTIFY_TEST_ENQUEUE_ENABLED": "true"})),
    "N1": _sub("deploy/aws/network.tf", "map_public_ip_on_launch = false", "map_public_ip_on_launch = true"),
    "N2": _add("deploy/aws/network.tf", '\nresource "aws_internet_gateway" "igw" {\n  vpc_id = aws_vpc.main.id\n}\n'),
    "N3": _sub("deploy/aws/locals.tf", '"secretsmanager", ', ""),
    "N4": _sub("deploy/aws/security.tf", "  referenced_security_group_id = aws_security_group.alb.id\n",
               '  cidr_ipv4                    = "10.0.0.0/8"\n'),
    "N5": _sub("deploy/aws/ecs.tf", "dns_name = each.key", 'dns_name = "${each.key}.svc"'),
    "E1": _sub("deploy/aws/alb.tf", "internal                   = true", "internal                   = var.alb_internal"),
    "E2": _sub("deploy/aws/alb.tf", 'protocol          = "HTTPS"', 'protocol          = "HTTP"'),
    "E3": _sub("deploy/aws/alb.tf", "drop_invalid_header_fields = true", "drop_invalid_header_fields = false"),
    "E4": _sub("deploy/aws/alb.tf", "idle_timeout               = 900", "idle_timeout               = 600"),
    "E5": _sub("deploy/aws/waf.tf", '          name = "SizeRestrictions_BODY"', '          name = "NoUserAgent_HEADER"'),
    "E6": _cat(lambda s: s["gateway-service"]["environment"].update({"HELIX_AUTH_MODE": "PERMISSIVE"})),
    "D1": _sub("deploy/aws/rds.tf", "multi_az                   = true", "multi_az                   = var.multi_az"),
    "D2": _sub("deploy/aws/rds.tf", 'value = "1"', 'value = "0"'),
    "D3": _cat(lambda s: s["copilot-service"]["environment"].update(
        {"HELIX_DB_URL": "jdbc:postgresql://{db_endpoint}:5432/helix"})),
    "D4": _add("deploy/aws/s3.tf", '\nresource "aws_s3_bucket_lifecycle_configuration" "dms" {\n  bucket = aws_s3_bucket.dms.id\n}\n'),
    "D5": _sub("deploy/aws/ecs.tf", "deployment_minimum_healthy_percent = 0", "deployment_minimum_healthy_percent = 50"),
    "D6": _sub("deploy/aws/rds.tf", 'value        = "500"', 'value        = "300"'),
    "D7": _sub("deploy/aws/kms.tf", "enable_key_rotation     = true", "enable_key_rotation     = false"),
    "S1": _cat(lambda s: s["copilot-service"].update({"desiredCount": 1})),
    "S2": _sub("deploy/aws/ecr.tf", '"IMMUTABLE"', '"MUTABLE"'),
    "S3": _add("deploy/aws/rds.tf", '\nresource "aws_secretsmanager_secret_version" "x" {\n  secret_id     = "x"\n'
                                   '  secret_string = "x"\n}\n'),
    "S4": _cat(lambda s: s["copilot-service"]["environment"].update({"HELIX_BUREAU_BASE_URL": "https://bureau.example.com"})),
    "S5": _sub("deploy/aws/ecs.tf", "enable_execute_command             = false\n  propagate_tags                     = \"SERVICE\"\n\n  deployment_circuit_breaker {\n    enable   = true\n    rollback = true\n  }\n\n  network_configuration {\n    subnets          = [for s in aws_subnet.private : s.id]\n    security_groups  = [aws_security_group.service[each.key].id]\n    assign_public_ip = false\n  }\n\n  # Service",
               "enable_execute_command             = true\n  propagate_tags                     = \"SERVICE\"\n\n  deployment_circuit_breaker {\n    enable   = true\n    rollback = true\n  }\n\n  network_configuration {\n    subnets          = [for s in aws_subnet.private : s.id]\n    security_groups  = [aws_security_group.service[each.key].id]\n    assign_public_ip = false\n  }\n\n  # Service"),
    "S6": _sub("deploy/aws/alb.tf", "path                = each.value.health", 'path                = "/"'),
    "S7": _sub("docker/Dockerfile.aicam", GUARD_COPY + "\n", ""),
    "S8": _sub("deploy/aws/iam.tf", 'actions   = ["s3:GetObject", "s3:PutObject"]', 'actions   = ["s3:*"]'),
    "P1": _sub("deploy/aws/versions.tf", 'version = "= 5.82.2"', 'version = "~> 5.82"'),
    "R1": _add("deploy/aws/s3.tf", '\nresource "aws_s3_bucket_replication_configuration" "dms" {\n  bucket = aws_s3_bucket.dms.id\n'
                                  '  role   = aws_iam_role.execution.arn\n}\n'),
    "L1": _add("deploy/aws/network.tf", '\nresource "aws_flow_log" "vpc" {\n  vpc_id = aws_vpc.main.id\n}\n'),
    "L2": _sub("docs/DEPLOYMENT-AWS.md", "| R1 |", "| R9 |"),
}


EXTRA_PLANTS = [
    ("S8", "managed policy on a role", _sub("deploy/aws/iam.tf", 'resource "aws_iam_role" "task" {\n',
                                            'resource "aws_iam_role" "task" {\n  managed_policy_arns = ["arn:aws:iam::aws:policy/AdministratorAccess"]\n')),
    ("S8", "partial wildcard action", _sub("deploy/aws/iam.tf", '["s3:GetObject", "s3:PutObject"]', '["s3:Get*", "s3:PutObject"]')),
    ("S8", "wider S3 resource beside the prefix", _sub("deploy/aws/iam.tf", 'resources = ["${aws_s3_bucket.dms.arn}/${each.key}/*"]',
                                                       'resources = ["${aws_s3_bucket.dms.arn}/${each.key}/*", "${aws_s3_bucket.dms.arn}/*"]')),
    ("S8", "list-form wildcard in a jsonencode Allow", _sub("deploy/aws/efs.tf", '["elasticfilesystem:ClientMount", "elasticfilesystem:ClientWrite"]',
                                                            '["elasticfilesystem:*"]')),
    ("S7", "EFS mounted away from the guarded store", _sub("deploy/aws/ecs.tf", 'containerPath = "/data"', 'containerPath = "/srv"')),
    ("S7", "a module data directory outside the store", _cat(lambda s: s["aicam"]["environment"].update({"CAM_DATA_DIR": "/var/cam"}))),
    # The integration review's plants (w4fx-f-d): one per tightened rule, each failing exactly its id.
    ("C2", "a compose service with no catalogue entry",
     _sub("docker-compose.yml", "  frontend:\n    security_opt:",
          "  sidecar:\n    image: busybox\n    networks: [default]\n\n  frontend:\n    security_opt:")),
    ("N3", "the S3 endpoint with AWS's default full-access policy",
     _resub("deploy/aws/network.tf", r'(resource "aws_vpc_endpoint" "s3" \{.*?)\n  policy = jsonencode\(\{.*?\n  \}\)\n', r"\1")),
    ("N3", "an interface endpoint Allow not bounded to the account",
     _sub("deploy/aws/network.tf", '        Condition = { StringEquals = { "aws:PrincipalAccount" = '
                                   'data.aws_caller_identity.current.account_id } }\n', "")),
    ("N4", "a module reachable from every service on every protocol",
     _add("deploy/aws/security.tf", '\nresource "aws_vpc_security_group_ingress_rule" "aicam_all" {\n'
                                    '  for_each = local.services\n\n'
                                    '  security_group_id            = aws_security_group.service["aicam"].id\n'
                                    '  referenced_security_group_id = aws_security_group.service[each.key].id\n'
                                    '  ip_protocol                  = "-1"\n}\n')),
    ("N4", "a service-to-service edge on every protocol and port",
     _sub("deploy/aws/security.tf", '  ip_protocol                  = "tcp"\n'
                                    '  from_port                    = local.services[each.value.callee].port\n'
                                    '  to_port                      = local.services[each.value.callee].port\n',
          '  ip_protocol                  = "-1"\n')),
    ("N4", "the database reachable from the load balancer",
     _add("deploy/aws/security.tf", '\nresource "aws_vpc_security_group_ingress_rule" "rds_from_alb" {\n'
                                    '  security_group_id            = aws_security_group.rds.id\n'
                                    '  referenced_security_group_id = aws_security_group.alb.id\n'
                                    '  ip_protocol                  = "tcp"\n  from_port                    = 5432\n'
                                    '  to_port                      = 5432\n}\n')),
    ("N4", "the Java trust widened to every entry but the UI",
     _sub("deploy/aws/locals.tf", 'k => v if v.kind == "JAVA" }', 'k => v if v.kind != "UI" }')),
    ("D4", "the endpoint deny narrowed to one action",
     _sub("deploy/aws/s3.tf", 'Action    = "s3:*"\n        Resource  = ["${aws_s3_bucket.dms.arn}/*"]',
          'Action    = ["s3:DeleteObjectVersion"]\n        Resource  = ["${aws_s3_bucket.dms.arn}/*"]')),
    ("D4", "a third statement in the bucket policy",
     _sub("deploy/aws/s3.tf", 'aws_vpc_endpoint.s3.id } }\n      }\n    ]',
          'aws_vpc_endpoint.s3.id } }\n      },\n      {\n        Sid       = "DenyTagging"\n        Effect    = "Deny"\n'
          '        Principal = "*"\n        Action    = "s3:GetBucketTagging"\n        Resource  = aws_s3_bucket.dms.arn\n'
          '      }\n    ]')),
    ("D5", "mount targets in one Availability Zone only",
     _sub("deploy/aws/efs.tf", "setproduct(keys(local.modules), var.availability_zones)",
          "setproduct(keys(local.modules), slice(var.availability_zones, 0, 1))")),
    ("D7", "the image repositories on the AWS-managed key",
     _sub("deploy/aws/ecr.tf", "    kms_key         = aws_kms_key.main.arn\n", "")),
    ("D7", "log retention allowed below 90 days",
     _resub("deploy/aws/variables.tf", r"contains\(\[90, [^\]]*\], var\.log_retention_days\)", "var.log_retention_days >= 1")),
    ("S3", "a key injected into the rendered environment",
     _sub("deploy/aws/locals.tf", "merge(v.calls, {", 'merge(v.calls, { HELIX_LLM_CASSETTE_ENABLED = "true" }, {')),
    ("S3", "a placeholder filled from outside the template",
     _sub("deploy/aws/locals.tf", '"{db_endpoint}"          = aws_db_instance.main.address',
          '"{db_endpoint}"          = "db.example.com"')),
    ("S3", "a container value that is not the rendered one",
     _sub("deploy/aws/ecs.tf", "{ name = name, value = value }", '{ name = name, value = "x" }')),
    ("S8", "a jsonencode role policy reading every secret",
     _add("deploy/aws/iam.tf", '\nresource "aws_iam_role_policy" "read_all" {\n  for_each = local.java\n\n'
                               '  name = "read-all"\n  role = aws_iam_role.task[each.key].id\n  policy = jsonencode({\n'
                               '    Version = "2012-10-17"\n    Statement = [\n      {\n'
                               '        Sid      = "ReadEverySecret"\n        Effect   = "Allow"\n'
                               '        Action   = ["secretsmanager:GetSecretValue"]\n        Resource = "*"\n'
                               '      }\n    ]\n  })\n}\n')),
    ("S8", "sts:AssumeRole on every role",
     _sub("deploy/aws/iam.tf", '  statement {\n    sid       = "OwnPrefixOnly"',
          '  statement {\n    sid       = "AssumeAnything"\n    actions   = ["sts:AssumeRole"]\n'
          '    resources = ["*"]\n  }\n\n  statement {\n    sid       = "OwnPrefixOnly"')),
    ("S8", "a wildcard secret ARN in a policy document",
     _sub("deploy/aws/iam.tf", "resources = values(var.secret_arns)", 'resources = ["arn:aws:secretsmanager:*:*:secret:*"]')),
    ("S8", "not_resources in a policy document",
     _sub("deploy/aws/iam.tf", "resources = values(var.secret_arns)", "not_resources = [aws_kms_key.main.arn]")),
    ("S8", "a role that trusts every principal",
     _sub("deploy/aws/iam.tf", '      type        = "Service"\n      identifiers = ["ecs-tasks.amazonaws.com"]',
          '      type        = "AWS"\n      identifiers = ["*"]')),
    ("S8", "a wildcard principal in a file system policy",
     _sub("deploy/aws/efs.tf", "Principal = { AWS = aws_iam_role.task[each.key].arn }", 'Principal = { AWS = "*" }')),
    ("S8", "a key policy the lint cannot read",
     _sub("deploy/aws/kms.tf", "  policy = jsonencode({", "  policy = local.key_policy\n  unread = jsonencode({")),
    ("S8", "secret ARNs that may be wildcards",
     _sub("deploy/aws/variables.tf", S8_SECRET_ARN_RULE, '"^arn:aws[a-z-]*:secretsmanager:"')),
    ("P1", "a backend.tf holding more than the backend",
     _write(("deploy/aws/backend.tf", 'terraform {\n  backend "s3" {\n    bucket = "state"\n  }\n}\n'))),
    ("P1", "a backend block in the reference itself",
     _sub("deploy/aws/versions.tf", '  required_version = "= 1.9.8"\n', '  required_version = "= 1.9.8"\n\n  backend "s3" {}\n')),
    ("L1", "an override file", _write(("deploy/aws/rds_override.tf", 'resource "aws_db_instance" "main" {\n'
                                                                     '  multi_az            = false\n'
                                                                     '  deletion_protection = false\n}\n'))),
    ("L1", "Terraform JSON configuration",
     _write(("deploy/aws/igw.tf.json", '{"resource": {"aws_internet_gateway": {"x": {"vpc_id": "${aws_vpc.main.id}"}}}}\n'))),
    ("L1", "a resource declared twice",
     _add("deploy/aws/kms.tf", '\nresource "aws_kms_alias" "main" {\n  name          = "alias/other"\n'
                               '  target_key_id = aws_kms_key.main.key_id\n}\n')),
    ("L1", "a directory beside the reference", _write(("deploy/aws/extra/main.tf", "# not read\n"))),
    # Round 2 of the integration review (w4fx-f-2): every bypass the verifier reproduced, and the equivalent ones found
    # beside them; the lint as it stood before this round reports none of them except the editor backup.
    ("S8", "an override document merged into a policy document",
     _sub("deploy/aws/iam.tf", 'data "aws_iam_policy_document" "execution" {\n',
          'data "aws_iam_policy_document" "execution" {\n  override_policy_documents = [jsonencode({ Version = "2012-10-17", '
          'Statement = [{ Effect = "Allow", Action = "*", Resource = "*" }] })]\n\n')),
    ("S8", "a source document merged into a policy document",
     _sub("deploy/aws/iam.tf", 'data "aws_iam_policy_document" "execution" {\n',
          'data "aws_iam_policy_document" "execution" {\n  source_policy_documents = [jsonencode({ Version = "2012-10-17", '
          'Statement = [{ Effect = "Allow", Action = "*", Resource = "*" }] })]\n\n')),
    ("S8", "a dynamic statement in a policy document",
     _sub("deploy/aws/iam.tf", 'data "aws_iam_policy_document" "execution" {\n',
          'data "aws_iam_policy_document" "execution" {\n  dynamic "statement" {\n    for_each = [1]\n\n    content {\n'
          '      actions   = ["*"]\n      resources = ["*"]\n    }\n  }\n\n')),
    ("S8", "a wildcard resource through a local",
     _all(_LOCAL_EVERYTHING, _sub("deploy/aws/iam.tf", "resources = values(var.secret_arns)", "resources = [local.everything]"))),
    ("S8", "a wildcard action and resource written as escapes",
     _sub("deploy/aws/iam.tf", 'actions   = ["secretsmanager:GetSecretValue"]\n    resources = values(var.secret_arns)',
          'actions   = ["\\u002a"]\n    resources = ["\\u002a"]')),
    ("S8", "KMS through any service",
     _sub("deploy/aws/iam.tf", '      test     = "StringEquals"\n      variable = "kms:ViaService"\n'
                               '      values   = ["s3.${var.region}.amazonaws.com"]',
          '      test     = "StringLike"\n      variable = "kms:ViaService"\n      values   = ["*"]')),
    ("S8", "the key administrator moved to another account",
     _sub("deploy/aws/kms.tf", 'Principal = { AWS = "arn:${data.aws_partition.current.partition}:iam::'
                               '${data.aws_caller_identity.current.account_id}:root" }',
          'Principal = { AWS = "arn:aws:iam::999999999999:root" }')),
    ("S8", "the logs grant repurposed to another account",
     _sub("deploy/aws/kms.tf", 'Principal = { Service = "logs.${var.region}.amazonaws.com" }',
          'Principal = { AWS = "arn:aws:iam::999999999999:root" }')),
    ("S8", "a file system policy resource through a local",
     _all(_LOCAL_EVERYTHING, _sub("deploy/aws/efs.tf", "        Resource  = aws_efs_file_system.module[each.key].arn\n"
                                                       "        Condition = { StringEquals",
                                  "        Resource  = local.everything\n        Condition = { StringEquals"))),
    ("S8", "a file system policy principal through a local",
     _all(_LOCAL_EVERYTHING, _sub("deploy/aws/efs.tf", "Principal = { AWS = aws_iam_role.task[each.key].arn }",
                                  "Principal = { AWS = local.anyone }"))),
    ("S8", "a file system policy that trusts another account",
     _sub("deploy/aws/efs.tf", "Principal = { AWS = aws_iam_role.task[each.key].arn }",
          'Principal = { AWS = "arn:aws:iam::999999999999:root" }')),
    ("S8", "a secret ARN validation with an escape",
     _sub("deploy/aws/variables.tf", "can(regex(%s, v))" % S8_SECRET_ARN_RULE,
          '(can(regex(%s, v)) || startswith(v, "arn:"))' % S8_SECRET_ARN_RULE)),
    ("S8", "secret ARNs typed as anything",
     _sub("deploy/aws/variables.tf", '(HELIX_DB_PASSWORD, HELIX_FIELD_KEY, HELIX_AUTH_SECRET, HELIX_TOKENISATION_KEY). '
                                     'Terraform never holds a secret value."\n  type        = map(string)',
          '(HELIX_DB_PASSWORD, HELIX_FIELD_KEY, HELIX_AUTH_SECRET, HELIX_TOKENISATION_KEY). '
          'Terraform never holds a secret value."\n  type        = any')),
    ("S8", "every task run under one Java service's role",
     _sub("deploy/aws/ecs.tf", "task_role_arn            = aws_iam_role.task[each.key].arn",
          'task_role_arn            = aws_iam_role.task["origination-service"].arn')),
    ("S8", "the execution role's policy attached to a module's task role",
     _sub("deploy/aws/iam.tf", "  role   = aws_iam_role.execution.id", '  role   = aws_iam_role.task["aicam"].id')),
    ("N3", "the interface endpoint statement given another account's principal",
     _sub("deploy/aws/network.tf", '        Sid       = "OwnAccountPrincipalsOnly"\n        Effect    = "Allow"\n'
                                   '        Principal = "*"',
          '        Sid       = "OwnAccountPrincipalsOnly"\n        Effect    = "Allow"\n'
          '        Principal = { AWS = "arn:aws:iam::999999999999:root" }')),
    ("N4", "a frontend edge injected through local.services",
     _sub("deploy/aws/locals.tf", "  services  = local.catalogue.services\n",
          '  services  = { for k, v in local.catalogue.services : k => merge(v, { calls = merge(v.calls, k == "frontend" ? '
          '{ X_SERVICE_URL = "http://aicam:8102" } : {}) }) }\n')),
    ("N4", "a module's kind swapped through local.services",
     _sub("deploy/aws/locals.tf", "  services  = local.catalogue.services\n",
          '  services  = { for k, v in local.catalogue.services : k => merge(v, { kind = v.kind == "MODULE" ? "JAVA" : '
          'v.kind }) }\n')),
    ("N4", "an environment key injected through local.services",
     _sub("deploy/aws/locals.tf", "  services  = local.catalogue.services\n",
          '  services  = { for k, v in local.catalogue.services : k => merge(v, { environment = merge(v.environment, '
          '{ HELIX_LLM_CASSETTE_ENABLED = "true" }) }) }\n')),
    ("N4", "the catalogue's text rewritten in local.catalogue",
     _sub("deploy/aws/locals.tf", 'jsondecode(file("${path.module}/services.json"))',
          'jsondecode(replace(file("${path.module}/services.json"), "ENFORCED", "PERMISSIVE"))')),
    ("N4", "a module service holding a Java service's group",
     _sub("deploy/aws/ecs.tf", _MODULE_SERVICE_GROUPS,
          _MODULE_SERVICE_GROUPS.replace("[aws_security_group.service[each.key].id]",
                                         '[aws_security_group.service[each.key].id, '
                                         'aws_security_group.service["origination-service"].id]'))),
    ("N4", "the load balancer's group on every replicated service",
     _sub("deploy/aws/ecs.tf", _REPLICATED_SERVICE_GROUPS,
          _REPLICATED_SERVICE_GROUPS.replace("[aws_security_group.service[each.key].id]",
                                             "[aws_security_group.service[each.key].id, aws_security_group.alb.id]"))),
    ("N4", "the database in a second group",
     _sub("deploy/aws/rds.tf", "vpc_security_group_ids = [aws_security_group.rds.id]",
          "vpc_security_group_ids = [aws_security_group.rds.id, aws_security_group.alb.id]")),
    ("N4", "the load balancer in the gateway's group",
     _sub("deploy/aws/alb.tf", "security_groups            = [aws_security_group.alb.id]",
          'security_groups            = [aws_security_group.alb.id, aws_security_group.service["gateway-service"].id]')),
    ("N4", "the interface endpoints in a service's group",
     _sub("deploy/aws/network.tf", "security_group_ids  = [aws_security_group.endpoints.id]",
          'security_group_ids  = [aws_security_group.endpoints.id, aws_security_group.service["origination-service"].id]')),
    ("N4", "a module's container run under a Java service's key",
     _ecs_service("shadow", '{ "origination-service" = local.services["aicam"] }',
                  'aws_ecs_task_definition.service["aicam"].arn')),
    ("D5", "a second service over the modules",
     _ecs_service("module_again", "local.modules", "aws_ecs_task_definition.service[each.key].arn")),
    ("D6", "a second service over the replicated entries",
     _ecs_service("replicated_again", "local.replicated", "aws_ecs_task_definition.service[each.key].arn", True)),
    ("D5", "the replicated services widened to the modules",
     _sub("deploy/aws/locals.tf", 'replicated = { for k, v in local.services : k => v if v.kind != "MODULE" }',
          "replicated = { for k, v in local.services : k => merge(v, { desiredCount = 2 }) }")),
    ("S3", "the container environment replaced through a merge",
     _all(_sub("deploy/aws/ecs.tf", "container_definitions = jsonencode([\n    {", "container_definitions = jsonencode([merge(\n    {"),
          _sub("deploy/aws/ecs.tf", '    }\n  ])\n\n  dynamic "volume"',
               '    }, { environment = [{ name = "HELIX_AUTH_MODE", value = "none" }] })\n  ])\n\n  dynamic "volume"'))),
    ("S3", "a second environment key in the container definition",
     _sub("deploy/aws/ecs.tf", "valueFrom = var.secret_arns[name] }]\n",
          'valueFrom = var.secret_arns[name] }]\n      environment = [{ name = "HELIX_AUTH_MODE", value = "none" }]\n')),
    ("S3", "environment files beside the rendered environment",
     _sub("deploy/aws/ecs.tf", "valueFrom = var.secret_arns[name] }]\n",
          'valueFrom = var.secret_arns[name] }]\n      environmentFiles = [{ value = "arn:aws:s3:::other/helix.env", '
          'type = "s3" }]\n')),
    ("S2", "an image chosen by a condition on the digest",
     _sub("deploy/aws/ecs.tf", "image      = var.image_digests[each.key]",
          'image      = var.image_digests[each.key] != "" ? "busybox:latest" : ""')),
    ("S5", "privileged computed to true", _sub("deploy/aws/ecs.tf", "privileged = false", "privileged = false || true")),
    ("S5", "a capability added under a quoted key",
     _sub("deploy/aws/ecs.tf", 'drop = ["ALL"]\n', 'drop = ["ALL"]\n          "add" = ["SYS_ADMIN"]\n')),
    ("S1", "a start period computed below the compose start period",
     _sub("deploy/aws/ecs.tf", "startPeriod = 300", "startPeriod = 300 - 240")),
    ("S6", "a health check command chosen by a condition",
     _sub("deploy/aws/ecs.tf", "command     = local.health_command[each.key]",
          'command     = local.health_command[each.key] == [] ? [] : ["CMD", "true"]')),
    ("D4", "a space inside the TLS-only deny's condition key",
     _sub("deploy/aws/s3.tf", '"aws:SecureTransport" = "false"', '"aws: SecureTransport" = "false"')),
    ("L1", "a checked block moved to a dot-prefixed file Terraform ignores",
     _move("kms.tf", r'resource "aws_kms_alias" "main" \{.*?\n\}\n', ".kms-alias.tf")),
    ("L1", "an editor backup Terraform ignores", _write(("deploy/aws/s3.tf~", "# an editor's backup\n"))),
    # Round 3 of the integration review (w4fx-f-3): every shape below gave 0 findings under the lint as it stood before
    # the round (155adbff) and gives exactly its id now.
    ("L1", "a checked block on CR-separated lines behind a comment (Terraform reads one comment)",
     _cr_hide("deploy/aws/security.tf", 'resource "aws_vpc_security_group_ingress_rule" "rds" {')),
    ("L1", "a vertical tab after a heredoc's closing marker (Terraform ends the heredoc there)",
     _sub("deploy/aws/kms.tf", '  description             = "Helix data key (RDS, S3 document store, EFS, ECR, CloudWatch Logs)"\n',
          "  description             = trimspace(<<M\nHelix data key\nM\v\n  )\n  tags = { note = <<N\nM\n  )\n"
          "  tags = { note = <<N\nN\n  }\n")),
    ("L1", "a form feed in a comment", _sub("deploy/aws/s3.tf", "# D4: the document store.", "# D4:\f the document store.")),
    ("L1", "a no-break space in a comment", _sub("deploy/aws/s3.tf", "# D4: the document store.", "# D4:\u00a0the document store.")),
    ("L1", "an escape character in a comment", _sub("deploy/aws/s3.tf", "# D4: the document store.", "# D4:\x1b the document store.")),
    ("L1", "count = 0 on the bucket's public access block",
     _sub("deploy/aws/s3.tf", 'resource "aws_s3_bucket_public_access_block" "dms" {\n',
          'resource "aws_s3_bucket_public_access_block" "dms" {\n  count = 0\n\n')),
    ("L1", "count = 0 on the bucket policy",
     _sub("deploy/aws/s3.tf", 'resource "aws_s3_bucket_policy" "dms" {\n', 'resource "aws_s3_bucket_policy" "dms" {\n  count = 0\n\n')),
    ("L1", "count = 0 on the WAF association",
     _sub("deploy/aws/waf.tf", 'resource "aws_wafv2_web_acl_association" "alb" {\n',
          'resource "aws_wafv2_web_acl_association" "alb" {\n  count        = 0\n')),
    # Every for_each is exactly its collection (a filtered or rewritten one creates the checked block for fewer
    # entries, none, or with other values).
    ("S3", "a secret injected through the task definition's for_each",
     _sub("deploy/aws/ecs.tf", 'resource "aws_ecs_task_definition" "service" {\n  for_each = local.services\n',
          'resource "aws_ecs_task_definition" "service" {\n  for_each = { for k, v in local.services : k => merge(v, '
          '{ secrets = concat(v.secrets, k == "aicam" ? ["HELIX_DB_PASSWORD", "HELIX_AUTH_SECRET"] : []) }) }\n')),
    ("S8", "the document-store policy given to every entry through its for_each",
     _all(_sub("deploy/aws/iam.tf", 'data "aws_iam_policy_document" "task_s3" {\n  for_each = local.java\n',
               'data "aws_iam_policy_document" "task_s3" {\n  for_each = local.services\n'),
          _sub("deploy/aws/iam.tf", 'resource "aws_iam_role_policy" "task_s3" {\n  for_each = local.java\n',
               'resource "aws_iam_role_policy" "task_s3" {\n  for_each = local.services\n'))),
    ("S8", "the task roles filtered to the replicated entries",
     _sub("deploy/aws/iam.tf", 'resource "aws_iam_role" "task" {\n  for_each = local.services\n',
          'resource "aws_iam_role" "task" {\n  for_each = { for k, v in local.services : k => v if v.kind != "MODULE" }\n')),
    ("D5", "the module backups filtered to none",
     _sub("deploy/aws/efs.tf", 'resource "aws_efs_backup_policy" "module" {\n  for_each = local.modules\n',
          'resource "aws_efs_backup_policy" "module" {\n  for_each = { for k, v in local.modules : k => v if false }\n')),
    ("N4", "a module's file system group filtered out",
     _sub("deploy/aws/security.tf", 'resource "aws_security_group" "efs" {\n  for_each = local.modules\n',
          'resource "aws_security_group" "efs" {\n  for_each = { for k, v in local.modules : k => v if k != "aicam" }\n')),
    ("D7", "the log groups filtered to the Java services",
     _sub("deploy/aws/logs.tf", 'resource "aws_cloudwatch_log_group" "service" {\n  for_each = local.services\n',
          'resource "aws_cloudwatch_log_group" "service" {\n  for_each = local.java\n')),
    ("S2", "the image repositories filtered",
     _sub("deploy/aws/ecr.tf", 'resource "aws_ecr_repository" "service" {\n  for_each = local.services\n',
          'resource "aws_ecr_repository" "service" {\n  for_each = { for k, v in local.services : k => v if v.kind != "UI" }\n')),
    ("S6", "a target group filtered",
     _sub("deploy/aws/alb.tf", 'resource "aws_lb_target_group" "service" {\n  for_each = local.behind_alb\n',
          'resource "aws_lb_target_group" "service" {\n  for_each = { for k, v in local.behind_alb : k => v if v.kind == "GATEWAY" }\n')),
    # Exactly one block of each type a check reads as one object.
    ("D4", "a second public access block on the bucket, every block off",
     _add("deploy/aws/s3.tf", '\nresource "aws_s3_bucket_public_access_block" "dms_relaxed" {\n  bucket = aws_s3_bucket.dms.id\n\n'
                              '  block_public_acls       = false\n  block_public_policy     = false\n'
                              '  ignore_public_acls      = false\n  restrict_public_buckets = false\n\n'
                              '  depends_on = [aws_s3_bucket_public_access_block.dms]\n}\n')),
    ("D4", "a second bucket policy replacing the two denials",
     _add("deploy/aws/s3.tf", '\nresource "aws_s3_bucket_policy" "dms_v2" {\n  bucket = aws_s3_bucket.dms.id\n\n'
                              '  policy = jsonencode({\n    Version = "2012-10-17"\n    Statement = [\n      {\n'
                              '        Sid       = "DenyDeleteBucket"\n        Effect    = "Deny"\n        Principal = "*"\n'
                              '        Action    = "s3:DeleteBucket"\n        Resource  = aws_s3_bucket.dms.arn\n      }\n'
                              '    ]\n  })\n\n  depends_on = [aws_s3_bucket_policy.dms]\n}\n')),
    ("D4", "a second versioning block suspending versions",
     _add("deploy/aws/s3.tf", '\nresource "aws_s3_bucket_versioning" "dms_later" {\n  bucket = aws_s3_bucket.dms.id\n\n'
                              '  versioning_configuration {\n    status = "Suspended"\n  }\n\n'
                              '  depends_on = [aws_s3_bucket_versioning.dms]\n}\n')),
    ("E5", "a second web ACL with no rules on the load balancer",
     _add("deploy/aws/waf.tf", '\nresource "aws_wafv2_web_acl" "open" {\n  name  = "${var.name_prefix}-open"\n'
                               '  scope = "REGIONAL"\n\n  default_action {\n    allow {}\n  }\n\n  visibility_config {\n'
                               '    cloudwatch_metrics_enabled = false\n    metric_name                = "open"\n'
                               '    sampled_requests_enabled   = false\n  }\n}\n\n'
                               'resource "aws_wafv2_web_acl_association" "alb_open" {\n  resource_arn = aws_lb.main.arn\n'
                               '  web_acl_arn  = aws_wafv2_web_acl.open.arn\n\n'
                               '  depends_on = [aws_wafv2_web_acl_association.alb]\n}\n')),
    ("E5", "a second WAF logging configuration without redaction",
     _add("deploy/aws/waf.tf", '\nresource "aws_wafv2_web_acl_logging_configuration" "plain" {\n'
                               '  resource_arn            = aws_wafv2_web_acl.main.arn\n'
                               '  log_destination_configs = [aws_cloudwatch_log_group.waf.arn]\n\n'
                               '  depends_on = [aws_wafv2_web_acl_logging_configuration.main]\n}\n')),
    ("D1", "a second database instance beside the checked one",
     _add("deploy/aws/rds.tf", '\nresource "aws_db_instance" "scratch" {\n  identifier     = "${var.name_prefix}-scratch"\n'
                               '  engine         = "postgres"\n  engine_version = var.db_engine_version\n'
                               '  instance_class = "db.t4g.micro"\n  allocated_storage = 20\n'
                               '  username                    = "scratch"\n  manage_master_user_password = true\n'
                               '  db_subnet_group_name   = aws_db_subnet_group.main.name\n'
                               '  vpc_security_group_ids = [aws_security_group.rds.id]\n'
                               '  skip_final_snapshot    = true\n}\n')),
    ("D7", "a second customer-managed key",
     _add("deploy/aws/kms.tf", '\nresource "aws_kms_key" "other" {\n  description         = "another key"\n'
                               '  enable_key_rotation = true\n}\n')),
    ("D5", "a second, disabled backup policy on every module store",
     _add("deploy/aws/efs.tf", '\nresource "aws_efs_backup_policy" "module_off" {\n  for_each = local.modules\n\n'
                               '  file_system_id = aws_efs_file_system.module[each.key].id\n\n'
                               '  backup_policy {\n    status = "DISABLED"\n  }\n\n'
                               '  depends_on = [aws_efs_backup_policy.module]\n}\n')),
    ("D5", "a second set of mount targets in the load balancer subnets",
     _add("deploy/aws/efs.tf", '\nresource "aws_efs_mount_target" "alb" {\n  for_each = { for pair in setproduct('
                               'keys(local.modules), var.availability_zones) : "${pair[0]}|${pair[1]}" => '
                               '{ module = pair[0], az = pair[1] } }\n\n'
                               '  file_system_id  = aws_efs_file_system.module[each.value.module].id\n'
                               '  subnet_id       = aws_subnet.alb[each.value.az].id\n'
                               '  security_groups = [aws_security_group.efs[each.value.module].id]\n}\n')),
    # Each attachment, exactly.
    ("D2", "the database on AWS's default parameter group",
     _sub("deploy/aws/rds.tf", "parameter_group_name   = aws_db_parameter_group.main.name",
          'parameter_group_name   = "default.postgres16"')),
    ("D1", "the database in another subnet group",
     _sub("deploy/aws/rds.tf", "db_subnet_group_name   = aws_db_subnet_group.main.name", 'db_subnet_group_name   = "default"')),
    ("E5", "the load balancer associated with a web ACL outside the template",
     _sub("deploy/aws/waf.tf", "web_acl_arn  = aws_wafv2_web_acl.main.arn", "web_acl_arn  = var.certificate_arn")),
    ("E5", "WAF logging configured on another web ACL",
     _sub("deploy/aws/waf.tf", "resource_arn            = aws_wafv2_web_acl.main.arn",
          'resource_arn            = "arn:aws:wafv2:eu-west-1:111122223333:regional/webacl/other/0"')),
    ("D4", "encryption configured on another bucket",
     _sub("deploy/aws/s3.tf", 'resource "aws_s3_bucket_server_side_encryption_configuration" "dms" {\n'
                              '  bucket = aws_s3_bucket.dms.id\n',
          'resource "aws_s3_bucket_server_side_encryption_configuration" "dms" {\n'
          '  bucket = "${var.name_prefix}-scratch"\n')),
    ("D4", "the public access block on another bucket",
     _sub("deploy/aws/s3.tf", 'resource "aws_s3_bucket_public_access_block" "dms" {\n  bucket = aws_s3_bucket.dms.id\n',
          'resource "aws_s3_bucket_public_access_block" "dms" {\n  bucket = "${var.name_prefix}-scratch"\n')),
    ("D5", "a module's backups pointed at another module's store",
     _sub("deploy/aws/efs.tf", "  file_system_id = aws_efs_file_system.module[each.key].id\n\n  backup_policy {",
          '  file_system_id = aws_efs_file_system.module["aicam"].id\n\n  backup_policy {')),
    # E5: every rule acts (a managed group's override_action exactly none {}, any other rule's action exactly
    # block {}), one rule action override, no scope-down, no dynamic rule.
    ("E5", "the common rule set in count mode",
     _sub("deploy/aws/waf.tf", "priority = 10\n\n    override_action {\n      none {}", "priority = 10\n\n    override_action {\n      count {}")),
    ("E5", "the known-bad-inputs rule set in count mode",
     _sub("deploy/aws/waf.tf", "priority = 20\n\n    override_action {\n      none {}", "priority = 20\n\n    override_action {\n      count {}")),
    ("E5", "a second rule action override in the common rule set",
     _sub("deploy/aws/waf.tf", '        rule_action_override {\n          name = "SizeRestrictions_BODY"',
          '        rule_action_override {\n          name = "CrossSiteScripting_BODY"\n\n          action_to_use {\n'
          '            count {}\n          }\n        }\n\n        rule_action_override {\n          name = "SizeRestrictions_BODY"')),
    ("E5", "the common rule set scoped down to one path",
     _sub("deploy/aws/waf.tf", '        vendor_name = "AWS"\n\n        rule_action_override {',
          '        vendor_name = "AWS"\n\n        scope_down_statement {\n          byte_match_statement {\n'
          '            positional_constraint = "STARTS_WITH"\n            search_string         = "/never"\n\n'
          '            field_to_match {\n              uri_path {}\n            }\n\n            text_transformation {\n'
          '              priority = 0\n              type     = "NONE"\n            }\n          }\n        }\n\n'
          '        rule_action_override {')),
    ("E5", "an allow rule ahead of the managed rule groups",
     _sub("deploy/aws/waf.tf", '  rule {\n    name     = "common"',
          "  rule {\n" + _WAF_ALLOW_ALL_RULE + '  }\n\n  rule {\n    name     = "common"')),
    ("E5", "a dynamic rule in the web ACL",
     _sub("deploy/aws/waf.tf", '  rule {\n    name     = "common"',
          '  dynamic "rule" {\n    for_each = [1]\n\n    content {\n'
          + "".join("  " + ln + "\n" for ln in _WAF_ALLOW_ALL_RULE.rstrip("\n").split("\n")).replace("  \n", "\n")
          + '    }\n  }\n\n  rule {\n    name     = "common"')),
    # Each criterion variable's validation, exactly.
    ("N4", "a client CIDR validation that admits the internet",
     _sub("deploy/aws/variables.tf", 'c != "0.0.0.0/0" &&', '(c != "0.0.0.0/0" || c == "0.0.0.0/0") &&')),
    ("S2", "an image validation that admits a tag",
     _sub("deploy/aws/variables.tf", r'can(regex("^[^@\\s]+@sha256:[0-9a-f]{64}$", v))',
          r'(can(regex("^[^@\\s]+@sha256:[0-9a-f]{64}$", v)) || can(regex(":", v)))')),
    ("S2", "image digests typed as anything",
     _sub("deploy/aws/variables.tf", 'Keyed exactly by services.json."\n  type        = map(string)',
          'Keyed exactly by services.json."\n  type        = any')),
    ("D1", "a database version validation that admits any version",
     _sub("deploy/aws/variables.tf", r'can(regex("^16\\.", var.db_engine_version))',
          r'(can(regex("^16\\.", var.db_engine_version)) || true)')),
    ("N1", "an Availability Zone validation that admits one zone",
     _sub("deploy/aws/variables.tf", "condition     = length(var.availability_zones) >= 2",
          "condition     = length(var.availability_zones) >= 2 || length(var.availability_zones) == 1")),
    # N4: no rule inside a security group, a dynamic block included.
    ("N4", "a dynamic ingress block on the database's group",
     _sub("deploy/aws/security.tf", '  description = "Helix PostgreSQL"\n  vpc_id      = aws_vpc.main.id\n',
          '  description = "Helix PostgreSQL"\n  vpc_id      = aws_vpc.main.id\n\n  dynamic "ingress" {\n'
          '    for_each = local.modules\n\n    content {\n      from_port       = 5432\n      to_port         = 5432\n'
          '      protocol        = "tcp"\n      security_groups = [aws_security_group.service[ingress.key].id]\n    }\n  }\n')),
    # S8: each document's closed action vocabulary, no iam: / sts: outside the trust document, the trust condition, the
    # file system and key policies whole.
    ("S8", "every input secret read through a module's task-role document",
     _sub("deploy/aws/iam.tf", _TASK_EFS_DOC, _TASK_EFS_DOC + '\n  statement {\n    sid       = "Diagnostics"\n'
                                              '    actions   = ["secretsmanager:GetSecretValue"]\n'
                                              '    resources = values(var.secret_arns)\n  }\n')),
    ("S8", "a task role that may rewrite its own policy",
     _sub("deploy/aws/iam.tf", _TASK_EFS_DOC, _TASK_EFS_DOC + '\n  statement {\n    sid       = "SelfService"\n'
                                              '    actions   = ["iam:PutRolePolicy", "iam:AttachRolePolicy"]\n'
                                              '    resources = [aws_iam_role.task[each.key].arn]\n  }\n')),
    ("S8", "a task role that may assume the execution role",
     _sub("deploy/aws/iam.tf", _TASK_S3_DOC, _TASK_S3_DOC + '\n  statement {\n    sid       = "BecomeExecution"\n'
                                            '    actions   = ["sts:AssumeRole"]\n'
                                            '    resources = [aws_iam_role.execution.arn]\n  }\n')),
    ("S8", "a KMS action spelled in capitals, outside the ViaService rule",
     _sub("deploy/aws/iam.tf", _TASK_S3_DOC, _TASK_S3_DOC + '\n  statement {\n    sid       = "DecryptAnywhere"\n'
                                            '    actions   = ["KMS:Decrypt"]\n    resources = [aws_kms_key.main.arn]\n  }\n')),
    ("S8", "the execution role allowed to push images",
     _sub("deploy/aws/iam.tf", '"ecr:BatchCheckLayerAvailability"]', '"ecr:BatchCheckLayerAvailability", "ecr:PutImage"]')),
    ("S8", "a module's mount as root without its access point",
     _sub("deploy/aws/efs.tf", '        Action    = ["elasticfilesystem:ClientMount", "elasticfilesystem:ClientWrite"]\n'
                               '        Resource  = aws_efs_file_system.module[each.key].arn\n'
                               '        Condition = { StringEquals = { "elasticfilesystem:AccessPointArn" = '
                               'aws_efs_access_point.module[each.key].arn } }\n',
          '        Action    = ["elasticfilesystem:ClientMount", "elasticfilesystem:ClientWrite", '
          '"elasticfilesystem:ClientRootAccess"]\n        Resource  = aws_efs_file_system.module[each.key].arn\n')),
    ("S8", "the module store's TLS-only deny removed",
     _resub("deploy/aws/efs.tf", r',\n      \{\n        Sid       = "DenyInsecureTransport".*?\n      \}\n    \]', "\n    ]")),
    ("S8", "a third statement in the key policy",
     _sub("deploy/aws/kms.tf", "        }\n      }\n    ]\n  })",
          '        }\n      },\n      {\n        Sid       = "ExecutionRoleDecrypts"\n        Effect    = "Allow"\n'
          '        Principal = { AWS = aws_iam_role.execution.arn }\n        Action    = ["kms:Decrypt"]\n'
          '        Resource  = "arn:aws:kms:eu-west-1:111122223333:key/any"\n      }\n    ]\n  })')),
    ("S8", "the trust policy's source-account condition removed",
     _resub("deploy/aws/iam.tf", r'\n\n    condition \{\n      test     = "StringEquals"\n      variable = "aws:SourceAccount"\n'
                                 r'.*?\n    \}', "")),
    ("S8", "a role trusting another document",
     _sub("deploy/aws/iam.tf", '  name               = "${var.name_prefix}-execution"\n'
                               '  assume_role_policy = data.aws_iam_policy_document.ecs_tasks_assume.json',
          '  name               = "${var.name_prefix}-execution"\n'
          '  assume_role_policy = data.aws_iam_policy_document.execution.json')),
    ("S8", "a policy document this lint has no vocabulary for",
     _add("deploy/aws/iam.tf", '\ndata "aws_iam_policy_document" "diagnostics" {\n  statement {\n    sid       = "DescribeTasks"\n'
                               '    actions   = ["ecs:DescribeTasks"]\n    resources = [aws_ecs_cluster.main.arn]\n  }\n}\n')),
]

# Shapes the lint must ACCEPT (zero findings): the bank's backend.tf and `terraform init`'s working files.
ACCEPTED_PLANTS = [
    ("the bank's backend.tf", _write(("deploy/aws/backend.tf", 'terraform {\n  backend "s3" {}\n}\n'))),
    ("terraform init's .terraform/ and the lock file",
     _write(("deploy/aws/.terraform/terraform.tfstate", "{}\n"),
            ("deploy/aws/.terraform/providers/registry.terraform.io/hashicorp/aws/main.tf",
             'resource "aws_internet_gateway" "x" {}\n'),
            ("deploy/aws/.terraform.lock.hcl", '# This file is maintained automatically by "terraform init".\n'))),
    ("CRLF line ends throughout a .tf file", _crlf("deploy/aws/ecs.tf")),
]


def selftest():
    copy_paths = ["deploy/aws", "scripts/run-all.sh", "docker-compose.yml",
                  "gateway-service/src/main/resources/application.yml", "docker/Dockerfile.finextract",
                  "docker/Dockerfile.aicam", "docker/Dockerfile.autoscoring", "docker/module_single_writer.py",
                  "docs/DEPLOYMENT-AWS.md",
                  "scripts/airgap_check.py", "frontend/src", "frontend/index.html", "frontend/package.json",
                  "frontend/package-lock.json", "pom.xml"]
    fails = 0

    def fresh():
        tmp = tempfile.mkdtemp(prefix="helix-deploy-lint-")
        for p in copy_paths:
            src, dst = os.path.join(ROOT, p), os.path.join(tmp, p)
            if not os.path.exists(src):
                continue
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            if os.path.isdir(src):
                shutil.copytree(src, dst, ignore=shutil.ignore_patterns(".terraform", "node_modules"))
            else:
                shutil.copy2(src, dst)
        for pom in [os.path.join(d, "pom.xml") for d in os.listdir(ROOT) if os.path.isfile(os.path.join(ROOT, d, "pom.xml"))]:
            os.makedirs(os.path.join(tmp, os.path.dirname(pom)), exist_ok=True)
            shutil.copy2(os.path.join(ROOT, pom), os.path.join(tmp, pom))
        return tmp

    tmp = fresh()
    base = lint(tmp)
    ok = not base
    fails += 0 if ok else 1
    print(f"  {'PASS' if ok else 'FAIL'}  the shipped tree passes in a copy ({len(base)} findings)")
    for f in base[:10]:
        print(f"        {f[0]}:{f[1]}: {f[2]} {f[3]}")
    shutil.rmtree(tmp, ignore_errors=True)
    for cid in CHECK_IDS:
        plant = PLANTS.get(cid)
        if plant is None:
            print(f"  FAIL  {cid}: no plant")
            fails += 1
            continue
        tmp = fresh()
        try:
            plant(tmp)
            got = {f[2] for f in lint(tmp)}
        except Exception as e:
            got = {f"error: {e}"}
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        ok = got == {cid}
        fails += 0 if ok else 1
        print(f"  {'PASS' if ok else 'FAIL'}  plant {cid} fails exactly {cid}" + ("" if ok else f" (got {sorted(got)})"))
    for cid, what, plant in EXTRA_PLANTS:
        tmp = fresh()
        try:
            plant(tmp)
            got = {f[2] for f in lint(tmp)}
        except Exception as e:
            got = {f"error: {e}"}
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        ok = got == {cid}
        fails += 0 if ok else 1
        print(f"  {'PASS' if ok else 'FAIL'}  plant {cid} ({what}) fails exactly {cid}" + ("" if ok else f" (got {sorted(got)})"))
    for what, plant in ACCEPTED_PLANTS:
        tmp = fresh()
        try:
            plant(tmp)
            got = {f[2] for f in lint(tmp)}
        except Exception as e:
            got = {f"error: {e}"}
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        ok = not got
        fails += 0 if ok else 1
        print(f"  {'PASS' if ok else 'FAIL'}  accepted ({what}): no finding" + ("" if ok else f" (got {sorted(got)})"))
    total = len(CHECK_IDS) + 1 + len(EXTRA_PLANTS) + len(ACCEPTED_PLANTS)
    print(f"check_deploy_templates selftest: {total - fails} passed, {fails} failed")
    return 0 if fails == 0 else 1


def main(argv=None):
    ap = argparse.ArgumentParser(description="Offline lint of the AWS reference (deploy/aws) against "
                                             "docs/DEPLOYMENT-AWS.md")
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--k8s", action="store_true", help="lint deploy/k8s against docs/DEPLOYMENT-K8S.md instead")
    ap.add_argument("--root", default=ROOT, help=argparse.SUPPRESS)
    a = ap.parse_args(argv)
    if a.k8s:
        import _deploy_k8s_lint as k8s
        return k8s.main(a)
    if a.selftest:
        return selftest()
    findings = lint(a.root)
    if a.json:
        print(json.dumps({"checks": CHECK_IDS, "findings": [
            {"file": f, "line": n, "check": c, "reason": r} for f, n, c, r in findings]}, indent=1))
    else:
        for f, n, c, r in findings:
            print(f"{f}:{n}: {c} {r}")
        print(f"check_deploy_templates: {len(CHECK_IDS)} checks, {len(findings)} findings")
    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main())
