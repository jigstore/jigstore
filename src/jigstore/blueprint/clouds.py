"""Resources mode: a neutral list of buckets and queues for any target.

`{"resources": [{"kind": "bucket", "name": "assets"}], "target": ...}`. AWS targets reuse the
`private-bucket` and `sqs-with-dlq` patterns, so their secure defaults are the same text. Azure
and GCP get their own small model here: each resource carries its security settings as explicit
props, `check_cloud` fails closed if one is loosened, and the emitters only print them.

Only `bucket` and `queue` exist outside AWS. Anything else is a SpecError, never a guess.
"""

from __future__ import annotations

import hashlib
import re

from ..chart.render import SpecError
from .model import P, Pattern, Plan, Resource, check_name
from .patterns import PATTERNS
from .terraform import Blk, Ctx, Raw, q

MAX_RESOURCES = 10
AWS_TARGETS = ("aws-terraform", "aws-cfn", "aws-cdk")
CLOUD_TARGETS = {"azure-bicep": "bicep", "azure-terraform": "tf", "gcp-terraform": "tf"}
RG_RE = r"[A-Za-z0-9_()-]([A-Za-z0-9._()-]{0,88}[A-Za-z0-9_()-])?"
PROJECT_RE = r"[a-z][a-z0-9-]{4,28}[a-z0-9]"
KINDS = {
    "bucket": Pattern(
        "bucket",
        "private bucket",
        (P("versioning", "bool", True), P("expire_old_versions_days", "int", 30, 0, 3650)),
        None,
    ),
    "queue": Pattern(
        "queue",
        "queue with a dead letter queue",
        (
            P("max_receive", "int", 5, 5, 100),
            P("retention_days", "int", 4, 1, 7),
            P("visibility_timeout", "int", 30, 10, 300),
        ),
        None,
    ),
}
SCOPES = {
    "azure": Pattern(
        "azure",
        "",
        (
            P("resource_group", "str", required=True, regex=RG_RE, hint="an existing resource group name"),
            P(
                "location",
                "str",
                required=True,
                regex=r"[a-z][a-z0-9]{2,29}",
                hint="an Azure region such as westeurope",
            ),
        ),
        None,
    ),
    "gcp": Pattern(
        "gcp",
        "",
        (
            P("project", "str", required=True, regex=PROJECT_RE, hint="a project ID such as my-project-123"),
            P(
                "location",
                "str",
                None,
                regex=r"[A-Za-z][A-Za-z0-9-]{1,29}",
                hint="a location such as EU, required with a bucket",
            ),
        ),
        None,
    ),
    "aws": Pattern("aws", "", (), None),
}
SOFT_DELETE_DAYS = 7
GCP_DLQ_DAYS = 7  # the longest a Pub/Sub subscription keeps messages
DRIVERS = {
    "azure-bucket": "Blob storage and transactions, version and soft delete storage",
    "azure-queue": "Service Bus Standard monthly base charge and operations",
    "gcp-bucket": "Cloud Storage storage and operations, old version storage",
    "gcp-queue": "Pub/Sub message volume and retained messages, dead letter subscription",
}
REVIEW = {
    "azure": "shared key and local auth are off, so grant data roles to identities; check location and LRS redundancy",
    "gcp": "check the location, and that the Pub/Sub service agent may publish to the dead letter topic",
}


def cloud_of(target: str) -> str:
    return target.split("-")[0]


def resolve(items, target: str, given) -> tuple:
    """-> (resolved resources, scope params). Each resource is (kind, name, params)."""
    if not isinstance(items, list) or not 1 <= len(items) <= MAX_RESOURCES:
        raise SpecError(f'"resources" must be a list of 1 to {MAX_RESOURCES} resources; {{"resources": []}} shows how')
    out, seen = [], set()
    for it in items:
        if not isinstance(it, dict):
            raise SpecError('each resource must be an object like {"kind": "bucket", "name": "assets"}')
        rest = dict(it)
        kind = rest.pop("kind", None)
        if kind not in KINDS:
            raise SpecError(f'resource "kind" must be one of: {", ".join(KINDS)}; got {str(kind)[:30]!r}')
        if "name" not in rest:
            raise SpecError(f'each resource needs a "name"; {kind} takes: {KINDS[kind].line()}')
        name = check_name(rest.pop("name"))
        if name in seen:
            raise SpecError(f'two resources are named "{name}"; names must differ')
        seen.add(name)
        out.append((kind, name, KINDS[kind].resolve(rest)))
    cloud = cloud_of(target)
    scope = SCOPES[cloud].resolve(given)
    if cloud == "gcp":
        if scope["location"] is None and any(k == "bucket" for k, _, _ in out):
            raise SpecError('param "location" is required with a bucket on gcp-terraform, such as EU or europe-west1')
        if any("goog" in n for _, n, _ in out):
            raise SpecError('names containing "goog" are not allowed on Google Cloud')
    if cloud == "azure":
        prefixes = [n.replace("-", "")[:16] for k, n, _ in out if k == "bucket"]
        if len(set(prefixes)) != len(prefixes):
            raise SpecError("two bucket names are the same once hyphens are removed; Azure account names need that")
    if len({ident(n) for _, n, _ in out}) != len(out):
        raise SpecError("two names are the same once hyphens are removed; change one")
    return out, scope


def ident(name: str) -> str:
    """A camel-case name from a hyphenated one: orders-api -> ordersApi."""
    return re.sub(r"-(.)", lambda m: m.group(1).upper(), name)


def snake(name: str) -> str:
    return name.replace("-", "_")


# ---------------------------------------------------------------- AWS: reuse the patterns


def _rename(v, f):
    from .model import Join, Ref

    if isinstance(v, Ref):
        return Ref(f(v.res), v.attr)
    if isinstance(v, Join):
        return Join(tuple(_rename(x, f) for x in v.parts))
    if isinstance(v, dict):
        return {k: _rename(x, f) for k, x in v.items()}
    if isinstance(v, list):
        return [_rename(x, f) for x in v]
    if isinstance(v, tuple):
        return tuple(_rename(x, f) for x in v)
    return v


def aws_plan(items) -> Plan:
    """The pattern plans, with each resource name prefixed by the list name so the names stay unique and stable."""
    resources, cost, drivers, defaults, review = [], "free", [], [], []
    order = ("free", "low", "paid")
    for kind, name, p in items:
        pat = PATTERNS["private-bucket" if kind == "bucket" else "sqs-with-dlq"]
        sub = pat.build(name, pat.resolve(p))
        pre = snake(name) + "_"
        for r in sub.resources:
            resources.append(Resource(r.kind, pre + r.name, _rename(r.props, lambda x, pre=pre: pre + x)))
        if order.index(sub.cost) > order.index(cost):
            cost = sub.cost
        for lst, add in ((drivers, sub.drivers), (defaults, sub.defaults), (review, [sub.review])):
            lst.extend(x for x in add if x not in lst)
    return Plan(resources, cost, drivers, defaults, "; ".join(review))


# ---------------------------------------------------------------- Azure and GCP model


def cloud_plan(target: str, items) -> Plan:
    cloud, res, defaults, drivers = cloud_of(target), [], [], []
    for kind, name, p in items:
        if cloud == "azure" and kind == "bucket":
            props = {
                "prefix": name.replace("-", "")[:16],
                "https_only": True,
                "min_tls": "1.2",
                "public_access": False,
                "shared_key": False,
                "versioning": p["versioning"],
                "soft_delete_days": SOFT_DELETE_DAYS,
                "expire_days": p["expire_old_versions_days"] if p["versioning"] else 0,
            }
            add = ["https only", "TLS 1.2 minimum", "no public blob access", "shared key off"]
            add += ["soft delete 7 days"] + (["versioning"] if p["versioning"] else [])
        elif cloud == "azure":
            props = {
                "min_tls": "1.2",
                "local_auth": False,
                "dead_letter": True,
                "max_receive": p["max_receive"],
                "ttl_days": p["retention_days"],
                "lock_seconds": p["visibility_timeout"],
            }
            add = ["TLS 1.2 minimum", "local auth off", "dead letter on"]
        elif kind == "bucket":
            props = {
                "uniform_access": True,
                "public_prevention": "enforced",
                "versioning": p["versioning"],
                "soft_delete_days": SOFT_DELETE_DAYS,
                "expire_days": p["expire_old_versions_days"] if p["versioning"] else 0,
            }
            add = ["uniform bucket-level access", "public access prevention enforced", "soft delete 7 days"]
            add += ["versioning"] if p["versioning"] else []
        else:
            props = {
                "dead_letter": True,
                "max_receive": p["max_receive"],
                "retention_days": p["retention_days"],
                "ack_seconds": p["visibility_timeout"],
            }
            add = ["dead letter topic and subscription", "subscriptions never expire"]
        res.append(Resource(f"{cloud}_{kind}", name, props))
        defaults += [x for x in ["encrypted at rest"] + add if x not in defaults]
        drivers.append(DRIVERS[f"{cloud}-{kind}"])
    plan = Plan(res, "low", list(dict.fromkeys(drivers)), defaults, REVIEW[cloud])
    check_cloud(plan)
    return plan


def check_cloud(plan: Plan) -> None:
    """The security defaults per cloud. A change that loosens one fails here, before any text is written."""
    for r in plan.resources:
        p, bad = r.props, None
        if r.kind == "azure_bucket":
            bad = not (p["https_only"] and p["min_tls"] == "1.2" and not p["public_access"] and not p["shared_key"])
            bad = bad or p["soft_delete_days"] < 1
        elif r.kind == "azure_queue":
            bad = not (p["min_tls"] == "1.2" and not p["local_auth"] and p["dead_letter"])
        elif r.kind == "gcp_bucket":
            bad = not (p["uniform_access"] and p["public_prevention"] == "enforced" and p["soft_delete_days"] >= 1)
        elif r.kind == "gcp_queue":
            bad = not p["dead_letter"]
        else:
            bad = True
        if bad:
            raise SpecError(f"internal: {r.name} has a loosened security default")


# ---------------------------------------------------------------- Bicep

BICEP_TYPES = {
    "Microsoft.Storage/storageAccounts@2023-05-01",
    "Microsoft.Storage/storageAccounts/blobServices@2023-05-01",
    "Microsoft.Storage/storageAccounts/blobServices/containers@2023-05-01",
    "Microsoft.Storage/storageAccounts/managementPolicies@2023-05-01",
    "Microsoft.ServiceBus/namespaces@2024-01-01",
    "Microsoft.ServiceBus/namespaces/queues@2024-01-01",
}
SUFFIX = "take(uniqueString(resourceGroup().id), 8)"


def _bicep(sym, rtype, lines) -> str:
    body = "\n".join(f"  {ln}" if ln else "" for ln in lines)
    return f"resource {sym} '{rtype}' = {{\n{body}\n}}\n"


def _b(v) -> str:
    return "true" if v is True else "false" if v is False else str(v)


def emit_bicep(plan: Plan, scope: dict, header: str) -> str:
    parts = [
        header,
        "targetScope = 'resourceGroup'\n",
        f"param location string = '{scope['location']}'\n",
    ]
    for r in plan.resources:
        p, i = r.props, ident(r.name)
        if r.kind == "azure_bucket":
            acct = f"{i}Account"
            blob = f"{i}Blob"
            parts.append(
                _bicep(
                    acct,
                    "Microsoft.Storage/storageAccounts@2023-05-01",
                    [
                        f"name: '{p['prefix']}${{{SUFFIX}}}'",
                        "location: location",
                        "kind: 'StorageV2'",
                        "sku: {",
                        "  name: 'Standard_LRS'",
                        "}",
                        "properties: {",
                        f"  supportsHttpsTrafficOnly: {_b(p['https_only'])}",
                        "  minimumTlsVersion: 'TLS1_2'",
                        f"  allowBlobPublicAccess: {_b(p['public_access'])}",
                        f"  allowSharedKeyAccess: {_b(p['shared_key'])}",
                        "  defaultToOAuthAuthentication: true",
                        "}",
                    ],
                )
            )
            days = p["soft_delete_days"]
            parts.append(
                _bicep(
                    blob,
                    "Microsoft.Storage/storageAccounts/blobServices@2023-05-01",
                    [
                        f"parent: {acct}",
                        "name: 'default'",
                        "properties: {",
                        f"  isVersioningEnabled: {_b(p['versioning'])}",
                        "  deleteRetentionPolicy: {",
                        "    enabled: true",
                        f"    days: {days}",
                        "  }",
                        "  containerDeleteRetentionPolicy: {",
                        "    enabled: true",
                        f"    days: {days}",
                        "  }",
                        "}",
                    ],
                )
            )
            parts.append(
                _bicep(
                    f"{i}Container",
                    "Microsoft.Storage/storageAccounts/blobServices/containers@2023-05-01",
                    [
                        f"parent: {blob}",
                        "name: 'data'",
                        "properties: {",
                        "  publicAccess: 'None'",
                        "}",
                    ],
                )
            )
            if p["expire_days"]:
                parts.append(
                    _bicep(
                        f"{i}Lifecycle",
                        "Microsoft.Storage/storageAccounts/managementPolicies@2023-05-01",
                        [
                            f"parent: {acct}",
                            "name: 'default'",
                            "properties: {",
                            "  policy: {",
                            "    rules: [",
                            "      {",
                            "        enabled: true",
                            "        name: 'expire-old-versions'",
                            "        type: 'Lifecycle'",
                            "        definition: {",
                            "          actions: {",
                            "            version: {",
                            "              delete: {",
                            f"                daysAfterCreationGreaterThan: {p['expire_days']}",
                            "              }",
                            "            }",
                            "          }",
                            "          filters: {",
                            "            blobTypes: [",
                            "              'blockBlob'",
                            "            ]",
                            "          }",
                            "        }",
                            "      }",
                            "    ]",
                            "  }",
                            "}",
                        ],
                    )
                )
        else:
            ns = f"{i}Namespace"
            parts.append(
                _bicep(
                    ns,
                    "Microsoft.ServiceBus/namespaces@2024-01-01",
                    [
                        f"name: '{r.name}-${{{SUFFIX}}}'",
                        "location: location",
                        "sku: {",
                        "  name: 'Standard'",
                        "  tier: 'Standard'",
                        "}",
                        "properties: {",
                        "  minimumTlsVersion: '1.2'",
                        f"  disableLocalAuth: {_b(not p['local_auth'])}",
                        "}",
                    ],
                )
            )
            parts.append(
                _bicep(
                    f"{i}Queue",
                    "Microsoft.ServiceBus/namespaces/queues@2024-01-01",
                    [
                        f"parent: {ns}",
                        f"name: '{r.name}'",
                        "properties: {",
                        f"  maxDeliveryCount: {p['max_receive']}",
                        f"  deadLetteringOnMessageExpiration: {_b(p['dead_letter'])}",
                        f"  defaultMessageTimeToLive: 'P{p['ttl_days']}D'",
                        f"  lockDuration: 'PT{p['lock_seconds']}S'",
                        "}",
                    ],
                )
            )
    return "\n".join(parts)


# ---------------------------------------------------------------- Terraform (azurerm and google)


def _tf_head(provider: str, source: str, version: str, block: Blk) -> list:
    cx = Ctx({})
    req = Blk("required_providers").a(provider, {"source": source, "version": version})
    head = Blk("terraform").a("required_version", ">= 1.5").b(req)
    return [head.text(cx), block.text(cx)]


def _hash(expr: str) -> Raw:
    return Raw(expr)


def emit_azure_tf(plan: Plan, scope: dict, header: str) -> str:
    cx = Ctx({})
    rg = "data.azurerm_resource_group.main"
    loc = q(scope["location"])
    suffix = f"${{substr(sha256({rg}.id), 0, 8)}}"
    prov = Blk("provider", q("azurerm")).a("storage_use_azuread", True).b(Blk("features"))
    parts = _tf_head("azurerm", "hashicorp/azurerm", ">= 4.30, < 5.0", prov)
    parts.append(Blk("data", q("azurerm_resource_group"), q("main")).a("name", scope["resource_group"]).text(cx))
    for r in plan.resources:
        p, n = r.props, snake(r.name)
        if r.kind == "azure_bucket":
            acct = (
                Blk("resource", q("azurerm_storage_account"), q(n))
                .a("name", Raw(f'"{p["prefix"]}{suffix}"'))
                .a("resource_group_name", Raw(f"{rg}.name"))
                .a("location", Raw(loc))
                .a("account_kind", "StorageV2")
                .a("account_tier", "Standard")
                .a("account_replication_type", "LRS")
                .a("https_traffic_only_enabled", p["https_only"])
                .a("min_tls_version", "TLS1_2")
                .a("allow_nested_items_to_be_public", p["public_access"])
                .a("shared_access_key_enabled", p["shared_key"])
                .a("default_to_oauth_authentication", True)
            )
            blob = Blk("blob_properties").a("versioning_enabled", p["versioning"])
            blob.b(Blk("delete_retention_policy").a("days", p["soft_delete_days"]))
            blob.b(Blk("container_delete_retention_policy").a("days", p["soft_delete_days"]))
            acct.b(blob).b(Blk("lifecycle").a("prevent_destroy", True))
            parts.append(acct.text(cx))
            ref = Raw(f"azurerm_storage_account.{n}.id")
            parts.append(
                Blk("resource", q("azurerm_storage_container"), q(n))
                .a("name", "data")
                .a("storage_account_id", ref)
                .a("container_access_type", "private")
                .text(cx)
            )
            if p["expire_days"]:
                rule = Blk("rule").a("name", "expire-old-versions").a("enabled", True)
                rule.b(Blk("filters").a("blob_types", ["blockBlob"]))
                rule.b(Blk("actions").b(Blk("version").a("delete_after_days_since_creation", p["expire_days"])))
                parts.append(
                    Blk("resource", q("azurerm_storage_management_policy"), q(n))
                    .a("storage_account_id", ref)
                    .b(rule)
                    .text(cx)
                )
        else:
            parts.append(
                Blk("resource", q("azurerm_servicebus_namespace"), q(n))
                .a("name", Raw(f'"{r.name}-{suffix}"'))
                .a("resource_group_name", Raw(f"{rg}.name"))
                .a("location", Raw(loc))
                .a("sku", "Standard")
                .a("minimum_tls_version", p["min_tls"])
                .a("local_auth_enabled", p["local_auth"])
                .text(cx)
            )
            parts.append(
                Blk("resource", q("azurerm_servicebus_queue"), q(n))
                .a("name", r.name)
                .a("namespace_id", Raw(f"azurerm_servicebus_namespace.{n}.id"))
                .a("max_delivery_count", p["max_receive"])
                .a("dead_lettering_on_message_expiration", p["dead_letter"])
                .a("default_message_ttl", f"P{p['ttl_days']}D")
                .a("lock_duration", f"PT{p['lock_seconds']}S")
                .text(cx)
            )
    return header + "\n" + "\n".join(parts)


def emit_gcp_tf(plan: Plan, scope: dict, header: str) -> str:
    cx = Ctx({})
    project = scope["project"]
    prov = Blk("provider", q("google")).a("project", project)
    parts = _tf_head("google", "hashicorp/google", ">= 6.0, < 7.0", prov)
    if any(r.kind == "gcp_queue" for r in plan.resources):
        parts.append(Blk("data", q("google_project"), q("main")).a("project_id", project).text(cx))
    agent = Raw('"serviceAccount:service-${data.google_project.main.number}@gcp-sa-pubsub.iam.gserviceaccount.com"')
    for r in plan.resources:
        p, n = r.props, snake(r.name)
        if r.kind == "gcp_bucket":
            b = (
                Blk("resource", q("google_storage_bucket"), q(n))
                .a("name", f"{r.name}-{hashlib.sha256(project.encode()).hexdigest()[:8]}")
                .a("location", scope["location"])
                .a("uniform_bucket_level_access", p["uniform_access"])
                .a("public_access_prevention", p["public_prevention"])
                .b(Blk("versioning").a("enabled", p["versioning"]))
                .b(Blk("soft_delete_policy").a("retention_duration_seconds", p["soft_delete_days"] * 86400))
            )
            if p["expire_days"]:
                rule = Blk("lifecycle_rule").b(Blk("action").a("type", "Delete"))
                rule.b(Blk("condition").a("days_since_noncurrent_time", p["expire_days"]).a("with_state", "ARCHIVED"))
                b.b(rule)
            b.b(Blk("lifecycle").a("prevent_destroy", True))
            parts.append(b.text(cx))
            continue
        topic = lambda s, n=n: Raw(f"google_pubsub_topic.{n}_{s}.id")  # noqa: E731
        for s in ("topic", "dlq"):
            parts.append(Blk("resource", q("google_pubsub_topic"), q(f"{n}_{s}")).a("name", f"{r.name}-{s}").text(cx))
        main = (
            Blk("resource", q("google_pubsub_subscription"), q(f"{n}_sub"))
            .a("name", f"{r.name}-sub")
            .a("topic", topic("topic"))
            .a("ack_deadline_seconds", p["ack_seconds"])
            .a("message_retention_duration", f"{p['retention_days'] * 86400}s")
            .b(
                Blk("dead_letter_policy")
                .a("dead_letter_topic", topic("dlq"))
                .a("max_delivery_attempts", p["max_receive"])
            )
            .b(Blk("expiration_policy").a("ttl", ""))
        )
        parts.append(main.text(cx))
        parts.append(
            Blk("resource", q("google_pubsub_subscription"), q(f"{n}_dlq_sub"))
            .a("name", f"{r.name}-dlq-sub")
            .a("topic", topic("dlq"))
            .a("message_retention_duration", f"{GCP_DLQ_DAYS * 86400}s")
            .b(Blk("expiration_policy").a("ttl", ""))
            .text(cx)
        )
        parts.append(
            Blk("resource", q("google_pubsub_topic_iam_member"), q(f"{n}_dlq_publisher"))
            .a("topic", topic("dlq"))
            .a("role", "roles/pubsub.publisher")
            .a("member", agent)
            .text(cx)
        )
        parts.append(
            Blk("resource", q("google_pubsub_subscription_iam_member"), q(f"{n}_subscriber"))
            .a("subscription", Raw(f"google_pubsub_subscription.{n}_sub.id"))
            .a("role", "roles/pubsub.subscriber")
            .a("member", agent)
            .text(cx)
        )
    return header + "\n" + "\n".join(parts)
