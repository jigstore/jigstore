"""AWS CDK (TypeScript) emitter: the neutral plan in, one Stack class file out.

The output is a snippet for `lib/<name>-stack.ts`, not an app: no `bin/` file, no `cdk.json`.
It uses L2 constructs and sets every security property in the text (public access block, TLS
only, encryption, key rotation, deletion policy) instead of relying on a CDK default. Where a CDK
construct adds a statement itself (`enforceSSL`, `S3BucketOrigin`, `SqsSubscription`), the plan's
matching policy statement is not written twice.

Every string goes through `s()` (single quotes) or `tl()` (template literal). Specs are checked
before this runs; the escaping is a second layer. The text is not compiled here: `check.check_cdk`
looks at its structure, and `tsc` on your side is the real test.
"""

from __future__ import annotations

import re

from ..chart.render import SpecError
from .cfn import camel_keys, logical_id, resource_entry
from .model import Join, Pseudo, Ref, Resource

CDK_MIN = "2.200.0"  # shortcut: no compiler run here; raise this when a newer construct is used
MODULES = {
    "cdk": "aws-cdk-lib",
    "acm": "aws-cdk-lib/aws-certificatemanager",
    "apigwv2": "aws-cdk-lib/aws-apigatewayv2",
    "authorizers": "aws-cdk-lib/aws-apigatewayv2-authorizers",
    "integrations": "aws-cdk-lib/aws-apigatewayv2-integrations",
    "budgets": "aws-cdk-lib/aws-budgets",
    "cloudtrail": "aws-cdk-lib/aws-cloudtrail",
    "cloudfront": "aws-cdk-lib/aws-cloudfront",
    "origins": "aws-cdk-lib/aws-cloudfront-origins",
    "dynamodb": "aws-cdk-lib/aws-dynamodb",
    "ec2": "aws-cdk-lib/aws-ec2",
    "ecs": "aws-cdk-lib/aws-ecs",
    "iam": "aws-cdk-lib/aws-iam",
    "kms": "aws-cdk-lib/aws-kms",
    "lambda": "aws-cdk-lib/aws-lambda",
    "logs": "aws-cdk-lib/aws-logs",
    "rds": "aws-cdk-lib/aws-rds",
    "route53": "aws-cdk-lib/aws-route53",
    "targets": "aws-cdk-lib/aws-route53-targets",
    "s3": "aws-cdk-lib/aws-s3",
    "sns": "aws-cdk-lib/aws-sns",
    "subs": "aws-cdk-lib/aws-sns-subscriptions",
    "sqs": "aws-cdk-lib/aws-sqs",
}
REFS = {
    ("kms_key", "arn"): "keyArn",
    ("bucket", "arn"): "bucketArn",
    ("queue", "arn"): "queueArn",
    ("topic", "arn"): "topicArn",
    ("log_group", "arn"): "logGroupArn",
    ("iam_role", "arn"): "roleArn",
    ("lambda", "arn"): "functionArn",
    ("oidc_provider", "arn"): "attrArn",
    ("bucket", "id"): "bucketName",
    ("log_group", "id"): "logGroupName",
    ("security_group", "id"): "attrGroupId",
    ("db_subnet_group", "name"): "ref",
    ("db_param_group", "name"): "ref",
    ("ecs_cluster", "id"): "ref",
    ("task_def", "arn"): "ref",
}
# Kinds written as the CloudFormation resource (an L1 construct) with the same properties as cfn.py.
L1 = {
    "security_group": "ec2.CfnSecurityGroup",
    "db_subnet_group": "rds.CfnDBSubnetGroup",
    "db_param_group": "rds.CfnDBParameterGroup",
    "db_instance": "rds.CfnDBInstance",
    "ecs_cluster": "ecs.CfnCluster",
    "task_def": "ecs.CfnTaskDefinition",
    "ecs_service": "ecs.CfnService",
    "trail": "cloudtrail.CfnTrail",
}
# Network kinds the one ec2.Vpc construct creates for us, so they write nothing of their own.
VPC_PARTS = frozenset("subnet route_table rt_assoc igw eip nat route vpc_endpoint default_sg flow_log".split())
SERVICES = ("cloudfront.amazonaws.com", "sns.amazonaws.com")
ATTR_TYPE = {"S": "STRING", "N": "NUMBER", "B": "BINARY"}
RETENTION = {
    7: "ONE_WEEK",
    14: "TWO_WEEKS",
    30: "ONE_MONTH",
    60: "TWO_MONTHS",
    90: "THREE_MONTHS",
    180: "SIX_MONTHS",
    365: "ONE_YEAR",
}
PRICE = {"PriceClass_100": "PRICE_CLASS_100", "PriceClass_200": "PRICE_CLASS_200", "PriceClass_All": "PRICE_CLASS_ALL"}
RUNTIME = {"python3.13": "PYTHON_3_13", "nodejs22.x": "NODEJS_22_X"}
IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


class Raw(str):
    """TypeScript written as is. Only emitter code makes these, never a spec value."""


def s(text: str) -> str:
    """A single-quoted TypeScript string."""
    return "'" + text.replace("\\", "\\\\").replace("'", "\\'").replace("\n", "\\n").replace("\r", "\\r") + "'"


def tl_text(text: str) -> str:
    return text.replace("\\", "\\\\").replace("`", "\\`").replace("${", "\\${")


def camel(name: str) -> str:
    head, *rest = name.split("_")
    return head + "".join(w.capitalize() for w in rest)


def pascal(name: str) -> str:
    return "".join(w.capitalize() for w in re.split(r"[-_]", name))


class Cx:
    def __init__(self, by_name):
        self.by_name = by_name

    def var(self, ref: Ref) -> str:
        return camel(ref.res)

    def ref(self, r: Ref) -> str:
        res = self.by_name[r.res]
        try:
            return f"{camel(res.name)}.{REFS[(res.kind, r.attr)]}"
        except KeyError:
            raise SpecError(f"internal: no CDK attribute for {res.kind}.{r.attr}") from None

    def expr(self, v) -> str:
        """A neutral value as a TypeScript expression."""
        if isinstance(v, Ref):
            return self.ref(v)
        if isinstance(v, Pseudo):
            return "cdk.Aws.REGION" if v.what == "region" else "cdk.Aws.ACCOUNT_ID"
        if isinstance(v, Join):
            return "`" + "".join(tl_text(p) if isinstance(p, str) else "${" + self.expr(p) + "}" for p in v.parts) + "`"
        if isinstance(v, str):
            return s(v)
        raise SpecError("internal: bad CDK value")


def ts(v, cx: Cx, ind: int = 0) -> str:
    pad, end = "  " * (ind + 1), "  " * ind
    if isinstance(v, Raw):
        return str(v)
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, int):
        return str(v)
    if isinstance(v, (str, Ref, Pseudo, Join)):
        return cx.expr(v)
    if isinstance(v, (list, tuple)):
        items = [ts(x, cx, ind + 1) for x in v]
        if all("\n" not in i for i in items) and sum(len(i) for i in items) < 70:
            return "[" + ", ".join(items) + "]"
        return "[\n" + "".join(f"{pad}{i},\n" for i in items) + end + "]"
    if isinstance(v, dict):
        rows = [(k if IDENT.fullmatch(k) else s(k), ts(x, cx, ind + 1)) for k, x in v.items() if x is not None]
        if not rows:
            return "{}"
        return "{\n" + "".join(f"{pad}{k}: {x},\n" for k, x in rows) + end + "}"
    raise SpecError("internal: value cannot be written as TypeScript")


def new(cx: Cx, res: Resource, cls: str, props: dict, cid: str | None = None) -> str:
    cid = cid or "".join(w.capitalize() for w in res.name.split("_"))
    return f"const {camel(res.name)} = new {cls}(this, {s(cid)}, {ts(props, cx, 0)});\n"


def days(n: int) -> Raw:
    return Raw(f"cdk.Duration.days({n})")


def secs(n: int) -> Raw:
    return Raw(f"cdk.Duration.seconds({n})")


def remove(retain: bool) -> Raw:
    return Raw("cdk.RemovalPolicy.RETAIN" if retain else "cdk.RemovalPolicy.DESTROY")


def statement(st: dict, cx: Cx) -> Raw:
    """An Allow statement for an inline role policy: sid, actions and resources only."""
    if set(st) - {"Sid", "Effect", "Action", "Resource"} or st["Effect"] != "Allow":
        raise SpecError("internal: CDK role statements take Allow with actions and resources only")
    acts = st["Action"] if isinstance(st["Action"], list) else [st["Action"]]
    rsrc = st["Resource"] if isinstance(st["Resource"], list) else [st["Resource"]]
    props = {"sid": st["Sid"], "effect": Raw("iam.Effect.ALLOW"), "actions": acts, "resources": rsrc}
    return Raw("new iam.PolicyStatement(" + ts(props, cx, 3) + ")")


def policy_statement(st: dict, cx: Cx) -> Raw:
    """An Allow statement with a service principal and conditions, for `addToResourcePolicy`."""
    who = st["Principal"].get("Service")
    if st["Effect"] != "Allow" or who is None:
        raise SpecError("internal: CDK resource statements take Allow with a service principal only")
    acts = st["Action"] if isinstance(st["Action"], list) else [st["Action"]]
    rsrc = st["Resource"] if isinstance(st["Resource"], list) else [st["Resource"]]
    props = {
        "sid": st["Sid"],
        "effect": Raw("iam.Effect.ALLOW"),
        "principals": [Raw(f"new iam.ServicePrincipal({cx.expr(who)})")],
        "actions": acts,
        "resources": rsrc,
        "conditions": st.get("Condition"),
    }
    return Raw("new iam.PolicyStatement(" + ts(props, cx, 1) + ")")


def principal(st: dict, cx: Cx) -> Raw:
    who = st["Principal"]
    if "Service" in who:
        return Raw(f"new iam.ServicePrincipal({s(who['Service'])})")
    if "Federated" in who:
        cond = st.get("Condition", {})
        return Raw(f"new iam.WebIdentityPrincipal({cx.expr(who['Federated'])}, {ts(cond, cx, 0)})")
    raise SpecError("internal: CDK trust statement has no known principal")


def _code(p, cx: Cx) -> Raw:
    code = p["code"]
    if "stub" in code:
        return Raw("lambda.Code.fromInline(`" + tl_text(code["stub"][1]) + "`)")
    bucket = f"s3.Bucket.fromBucketName(this, 'CodeBucket', {s(code['bucket'])})"
    return Raw(f"lambda.Code.fromBucket({bucket}, {s(code['key'])})")


def emit_one(r: Resource, cx: Cx) -> str:
    p, k = r.props, r.kind
    if k == "kms_key":
        props = {
            "description": p["description"],
            "enableKeyRotation": True,
            "pendingWindow": days(30),
            "removalPolicy": remove(False),
        }
        text = new(cx, r, "kms.Key", props)
        for st in p["statements"][1:]:
            text += f"{camel(r.name)}.addToResourcePolicy({policy_statement(st, cx)});\n"
        return text
    if k == "bucket":
        rule = {"id": "tidy-up", "enabled": True, "abortIncompleteMultipartUploadAfter": days(7)}
        if p["versioning"] and p["expire_days"]:
            rule["noncurrentVersionExpiration"] = days(p["expire_days"])
        props = {
            "bucketName": p["name"],
            "blockPublicAccess": Raw("s3.BlockPublicAccess.BLOCK_ALL"),
            "enforceSSL": True,
        }
        if p["kms"] is None:
            props["encryption"] = Raw("s3.BucketEncryption.S3_MANAGED")
        else:
            props.update(
                encryption=Raw("s3.BucketEncryption.KMS"), encryptionKey=Raw(cx.var(p["kms"])), bucketKeyEnabled=True
            )
        props.update(
            objectOwnership=Raw("s3.ObjectOwnership.BUCKET_OWNER_ENFORCED"),
            versioned=p["versioning"],
            lifecycleRules=[rule],
            removalPolicy=remove(p["retain"]),
        )
        return new(cx, r, "s3.Bucket", props)
    if k in ("bucket_policy", "queue_policy", "topic_policy"):
        extra = [st for st in p["statements"] if st["Effect"] == "Allow"]
        who = [st.get("Principal", {}).get("Service") for st in extra]
        if not all(w in SERVICES + ("cloudtrail.amazonaws.com",) for w in who):
            raise SpecError("internal: CDK has no emitter for this policy statement")
        # enforceSSL, S3BucketOrigin and SqsSubscription write the CloudFront and SNS statements themselves
        return "".join(
            f"{cx.var(p['bucket'])}.addToResourcePolicy({policy_statement(st, cx)});\n"
            for st in extra
            if st["Principal"]["Service"] == "cloudtrail.amazonaws.com"
        )
    if k == "queue":
        props = {
            "queueName": p["name"],
            "retentionPeriod": secs(p["retention"]),
            "visibilityTimeout": secs(p["visibility"]),
        }
        if p["kms"] is None:
            props["encryption"] = Raw("sqs.QueueEncryption.SQS_MANAGED")
        else:
            props.update(
                encryption=Raw("sqs.QueueEncryption.KMS"),
                encryptionMasterKey=Raw(cx.var(p["kms"])),
                dataKeyReuse=secs(300),
            )
        props["enforceSSL"] = True
        if p["dead_letter"] is not None:
            props["deadLetterQueue"] = {"queue": Raw(cx.var(p["dead_letter"])), "maxReceiveCount": p["max_receive"]}
        return new(cx, r, "sqs.Queue", props)
    if k == "topic":
        key = (
            Raw(cx.var(p["kms"]))
            if isinstance(p["kms"], Ref)
            else Raw(f"kms.Alias.fromAliasName(this, 'SnsKey', {s(p['kms'])})")
        )
        return new(cx, r, "sns.Topic", {"topicName": p["name"], "masterKey": key, "enforceSSL": True})
    if k == "subscription":
        q = cx.var(p["queue"])
        return (
            f"{cx.var(p['topic'])}.addSubscription(new subs.SqsSubscription({q}, {{ rawMessageDelivery: false }}));\n"
        )
    if k == "table":
        key_type = lambda t: Raw(f"dynamodb.AttributeType.{ATTR_TYPE[t]}")  # noqa: E731
        props = {
            "tableName": p["name"],
            "partitionKey": {"name": p["hash_key"], "type": key_type(p["hash_type"])},
            "sortKey": {"name": p["range_key"], "type": key_type(p["range_type"])} if p["range_key"] else None,
            "billingMode": Raw("dynamodb.BillingMode.PAY_PER_REQUEST"),
            "pointInTimeRecoverySpecification": {"pointInTimeRecoveryEnabled": p["pitr"]},
        }
        if p["kms"] is None:
            props["encryption"] = Raw("dynamodb.TableEncryption.AWS_MANAGED")
        else:
            props.update(
                encryption=Raw("dynamodb.TableEncryption.CUSTOMER_MANAGED"), encryptionKey=Raw(cx.var(p["kms"]))
            )
        props.update(
            deletionProtection=p["deletion_protection"],
            removalPolicy=remove(p["deletion_protection"]),
            timeToLiveAttribute=p["ttl"] or None,
        )
        return new(cx, r, "dynamodb.Table", props)
    if k == "oac":
        return "// The origin below creates the origin access control.\n"
    if k == "cf_function":
        code = Raw("cloudfront.FunctionCode.fromInline(`" + tl_text(p["code"]) + "`)")
        props = {
            "functionName": p["name"],
            "comment": p["comment"],
            "runtime": Raw("cloudfront.FunctionRuntime.JS_2_0"),
            "code": code,
        }
        return new(cx, r, "cloudfront.Function", props)
    if k == "certificate":
        zone = f"const zone = route53.HostedZone.fromHostedZoneId(this, 'Zone', {s(p['zone_id'])});\n"
        props = {
            "domainName": p["domain"],
            "subjectAlternativeNames": list(p["alternates"]) or None,
            "validation": Raw("acm.CertificateValidation.fromDns(zone)"),
        }
        return zone + new(cx, r, "acm.Certificate", props)
    if k == "distribution":
        origin = cx.var(p["origin"])
        behavior = {
            "origin": Raw(f"origins.S3BucketOrigin.withOriginAccessControl({origin})"),
            "viewerProtocolPolicy": Raw("cloudfront.ViewerProtocolPolicy.REDIRECT_TO_HTTPS"),
            "allowedMethods": Raw("cloudfront.AllowedMethods.ALLOW_GET_HEAD"),
            "cachedMethods": Raw("cloudfront.CachedMethods.CACHE_GET_HEAD"),
            "compress": True,
            "cachePolicy": Raw("cloudfront.CachePolicy.CACHING_OPTIMIZED"),
            "functionAssociations": [
                {
                    "function": Raw(cx.var(fn)),
                    "eventType": Raw("cloudfront.FunctionEventType." + event.upper().replace("-", "_")),
                }
                for event, fn in p["functions"]
            ],
        }
        props = {
            "comment": p["comment"],
            "domainNames": p["aliases"],
            "certificate": Raw(cx.var(p["cert"])),
            "defaultRootObject": "index.html",
            "httpVersion": Raw("cloudfront.HttpVersion.HTTP2_AND_3"),
            "enableIpv6": True,
            "priceClass": Raw("cloudfront.PriceClass." + PRICE[p["price_class"]]),
            "minimumProtocolVersion": Raw("cloudfront.SecurityPolicyProtocol.TLS_V1_2_2021"),
            "sslSupportMethod": Raw("cloudfront.SSLMethod.SNI"),
            "defaultBehavior": behavior,
        }
        if p["error_page"]:
            props["errorResponses"] = [
                {"httpStatus": c, "responseHttpStatus": 404, "responsePagePath": "/404.html", "ttl": secs(60)}
                for c in (403, 404)
            ]
        return new(cx, r, "cloudfront.Distribution", props)
    if k == "dns_alias":
        cls = "route53.ARecord" if p["rtype"] == "A" else "route53.AaaaRecord"
        props = {
            "zone": Raw("zone"),
            "recordName": p["name"] + ".",
            "target": Raw("route53.RecordTarget.fromAlias(new targets.CloudFrontTarget(dist))"),
        }
        return new(cx, r, cls, props)
    if k == "log_group":
        props = {
            "logGroupName": p["name"],
            "retention": Raw("logs.RetentionDays." + RETENTION[p["days"]]),
            "encryptionKey": Raw(cx.var(p["kms"])) if p.get("kms") is not None else None,
            "removalPolicy": remove(False),
        }
        return new(cx, r, "logs.LogGroup", props)
    if k == "iam_role":
        trust = p["trust"][0]
        props = {
            "roleName": p["name"],
            "assumedBy": principal(trust, cx),
            "maxSessionDuration": Raw("cdk.Duration.hours(1)"),
            "inlinePolicies": {
                p["policy_name"]: Raw(
                    "new iam.PolicyDocument({ statements: ["
                    + ", ".join(statement(st, cx) for st in p["statements"])
                    + "] })"
                )
            }
            if p["statements"]
            else None,
        }
        return new(cx, r, "iam.Role", props)
    if k == "oidc_provider":
        props = {
            "url": "https://" + p["host"],
            "clientIdList": ["sts.amazonaws.com"],
            "thumbprintList": [p["thumbprint"]],
        }
        return new(cx, r, "iam.CfnOIDCProvider", props)
    if k == "lambda":
        props = {
            "functionName": p["name"],
            "runtime": Raw("lambda.Runtime." + RUNTIME[p["runtime"]]),
            "handler": p["handler"],
            "code": _code(p, cx),
            "role": Raw(camel(p["role"].res)),
            "memorySize": p["memory"],
            "timeout": secs(p["timeout"]),
            "logGroup": Raw(camel(p["log_group"])),
        }
        return new(cx, r, "lambda.Function", props)
    if k == "http_api":
        integ = f"new integrations.HttpLambdaIntegration('{pascal(r.name)}Integration', {cx.var(p['lambda'])})"
        props = {
            "apiName": p["name"],
            "createDefaultStage": False,
            "defaultIntegration": Raw(integ),
            "defaultAuthorizer": Raw("new authorizers.HttpIamAuthorizer()") if p["auth"] == "AWS_IAM" else None,
        }
        text = new(cx, r, "apigwv2.HttpApi", props)
        if p["auth"] != "AWS_IAM":
            text = "// No authorizer: anyone on the internet can call this API.\n" + text
        stage = {
            "apiId": Raw(f"{camel(r.name)}.apiId"),
            "stageName": "$default",
            "autoDeploy": True,
            "defaultRouteSettings": {"throttlingBurstLimit": p["burst"], "throttlingRateLimit": p["rate"]},
            "accessLogSettings": {"destinationArn": p["access_log"], "format": p["access_format"]},
        }
        return text + f"new apigwv2.CfnStage(this, '{pascal(r.name)}Stage', {ts(stage, cx, 0)});\n"
    if k == "budget":
        alerts = [
            {
                "notification": {
                    "notificationType": kind,
                    "comparisonOperator": "GREATER_THAN",
                    "threshold": pct,
                    "thresholdType": "PERCENTAGE",
                },
                "subscribers": [{"subscriptionType": "EMAIL", "address": p["email"]}],
            }
            for kind, pct in (("ACTUAL", 80), ("FORECASTED", 100))
        ]
        budget = {
            "budgetName": p["name"],
            "budgetType": "COST",
            "timeUnit": "MONTHLY",
            "budgetLimit": {"amount": p["limit"], "unit": "USD"},
        }
        props = {"budget": budget, "notificationsWithSubscribers": alerts}
        return new(cx, r, "budgets.CfnBudget", props)
    if k == "vpc":
        return _vpc(r, cx)
    if k in VPC_PARTS:
        return ""
    if k in L1:
        return _l1(r, cx)
    raise SpecError(f"internal: no CDK emitter for {k}")


def _vpc(r: Resource, cx: Cx) -> str:
    """One ec2.Vpc: it makes the subnets, route tables, endpoints, flow logs and the default security group rules."""
    p = r.props
    kind = "PRIVATE_WITH_EGRESS" if p["nat"] else "PRIVATE_ISOLATED"
    subnets = [{"name": "private", "subnetType": Raw(f"ec2.SubnetType.{kind}"), "cidrMask": 20}]
    if p["nat"]:
        public = {"name": "public", "subnetType": Raw("ec2.SubnetType.PUBLIC"), "cidrMask": 24}
        subnets.insert(0, {**public, "mapPublicIpOnLaunch": False})
    dest = f"ec2.FlowLogDestination.toCloudWatchLogs({cx.var(p['log_group'])}, {cx.var(p['role'])})"
    props = {
        "vpcName": p["name"],
        "ipAddresses": Raw(f"ec2.IpAddresses.cidr({s(p['cidr'])})"),
        "maxAzs": p["azs"],
        "natGateways": 1 if p["nat"] else 0,
        "subnetConfiguration": subnets,
        "enableDnsSupport": True,
        "enableDnsHostnames": True,
        "restrictDefaultSecurityGroup": True,
        "gatewayEndpoints": {
            "S3": {"service": Raw("ec2.GatewayVpcEndpointAwsService.S3")},
            "DynamoDB": {"service": Raw("ec2.GatewayVpcEndpointAwsService.DYNAMODB")},
        },
        "flowLogs": {"FlowLogs": {"destination": Raw(dest), "trafficType": Raw("ec2.FlowLogTrafficType.ALL")}},
    }
    return new(cx, r, "ec2.Vpc", props)


def _l1(r: Resource, cx: Cx) -> str:
    """The CloudFormation resource as an L1 construct: same properties as the CloudFormation output."""
    entry = resource_entry(r)[""]
    text = new(cx, r, L1[r.kind], camel_keys(entry["Properties"]))
    var = camel(r.name)
    if entry.get("DeletionPolicy") == "Snapshot":
        text += f"{var}.applyRemovalPolicy(cdk.RemovalPolicy.SNAPSHOT);\n"
    deps = entry.get("DependsOn") or []
    for lid in [deps] if isinstance(deps, str) else deps:
        target = next(x for x in cx.by_name.values() if logical_id(x.name) == lid)
        if target.kind == "bucket_policy":  # the policy is a child of the bucket construct, not a variable
            target = cx.by_name[target.props["bucket"].res]
        text += f"{var}.node.addDependency({camel(target.name)});\n"
    return text


def emit_cdk(plan, name: str, header: str) -> str:
    by_name = {r.name: r for r in plan.resources}
    clash = [n for n in by_name if camel(n) in MODULES]
    if clash:  # a variable named like an import alias would shadow it
        raise SpecError(f"internal: resource {clash[0]} has the name of a CDK import")
    cx = Cx(by_name)
    body = "".join(emit_one(r, cx) for r in plan.resources)
    used = ["cdk"] + sorted(a for a in MODULES if a != "cdk" and re.search(rf"(?<![\w'./:-]){a}\.[A-Za-z]", body))
    imports = "".join(f"import * as {a} from {s(MODULES[a])};\n" for a in used)
    imports += "import { Construct } from 'constructs';\n"
    inner, in_text = "", False  # lines inside a template literal keep their own indent (Python stubs need it)
    for ln in body.rstrip("\n").split("\n"):
        inner += ("    " + ln if ln and not in_text else ln) + "\n"
        in_text ^= len(re.findall(r"(?<!\\)`", ln)) % 2 == 1
    cls = pascal(name) + "Stack"
    return (
        header
        + "\n"
        + imports
        + f"\nexport class {cls} extends cdk.Stack {{\n"
        + "  constructor(scope: Construct, id: string, props?: cdk.StackProps) {\n"
        + "    super(scope, id, props);\n\n"
        + inner
        + "  }\n}\n"
    )
