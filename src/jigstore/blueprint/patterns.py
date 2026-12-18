"""The blueprint patterns. Each one turns a name and checked params into a `Plan` of neutral resources.

`private_bucket()` and `cmk()` are shared helpers: every pattern that needs a bucket or a
customer-managed key builds it the same way, so the secure defaults live in one place.
"""

from __future__ import annotations

from ..chart.render import SpecError
from .model import Az, Join, P, Pattern, Plan, Pseudo, Ref, Resource, account_root, tls_deny

DOMAIN_RE = r"(?=.{4,100}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,24}"
ZONE_RE = r"Z[A-Z0-9]{5,30}"
ATTR_RE = r"[A-Za-z][A-Za-z0-9_]{0,63}"
PRICE_CLASS = {"100": "PriceClass_100", "200": "PriceClass_200", "all": "PriceClass_All"}
CMK_COST = "KMS key monthly fee and KMS requests"


def cmk(label: str, extra: tuple = ()) -> Resource:
    """A customer-managed KMS key. The key policy is the one place `Resource *` and `kms:*` are allowed.

    `extra` adds service statements (CloudWatch Logs, CloudTrail) next to the account statement.
    """
    statement = {
        "Sid": "AccountAdmin",
        "Effect": "Allow",
        "Principal": {"AWS": account_root()},
        "Action": "kms:*",
        "Resource": "*",
    }
    return Resource("kms_key", "key", {"description": f"Key for {label}", "statements": [statement, *extra]})


def private_bucket(
    prefix: str,
    name: str,
    *,
    versioning: bool = True,
    expire_days: int = 0,
    kms: Ref | None = None,
    retain: bool = True,
    allow: tuple = (),
) -> list:
    """A private bucket and its policy. `allow` adds Allow statements; the TLS-only deny is always there."""
    bucket = Resource(
        "bucket",
        f"{prefix}bucket",
        {
            "name": Join((name, "-", Pseudo())),
            "versioning": versioning,
            "expire_days": expire_days,
            "kms": kms,
            "retain": retain,
        },
    )
    ref = Ref(bucket.name, "arn")
    statements = list(allow) + [tls_deny("s3", ref, Join((ref, "/*")))]
    policy = Resource("bucket_policy", f"{prefix}policy", {"bucket": Ref(bucket.name), "statements": statements})
    return [bucket, policy]


def _encryption_cost(cmk_on: bool, drivers: list):
    return "low" if cmk_on else None, drivers + ([CMK_COST] if cmk_on else [])


# ---------------------------------------------------------------- private-bucket


def _private_bucket(name, p) -> Plan:
    use_cmk = p["encryption"] == "cmk"
    out = [cmk(f"{name} bucket")] if use_cmk else []
    kms = Ref("key", "arn") if use_cmk else None
    out += private_bucket(
        "", name, versioning=p["versioning"], expire_days=p["expire_old_versions_days"], kms=kms, retain=p["retain"]
    )
    flag, drivers = _encryption_cost(use_cmk, ["S3 storage and requests"])
    defaults = ["public access blocked", "TLS only", "owner enforced ownership", "encryption on"]
    defaults += ["versioning on"] if p["versioning"] else []
    return Plan(
        out, flag or "free", drivers, defaults, "bucket name is global: check it is free; check retain and expiry"
    )


# ---------------------------------------------------------------- sqs-with-dlq


def _queue(name, p) -> Plan:
    use_cmk = p["encryption"] == "cmk"
    out = [cmk(f"{name} queues")] if use_cmk else []
    kms = Ref("key", "arn") if use_cmk else None
    day = 86400
    out.append(
        Resource(
            "queue",
            "dlq",
            {
                "name": f"{name}-dlq",
                "retention": p["dlq_retention_days"] * day,
                "visibility": p["visibility_timeout"],
                "kms": kms,
                "dead_letter": None,
                "max_receive": 0,
            },
        )
    )
    out.append(
        Resource(
            "queue",
            "main",
            {
                "name": name,
                "retention": p["retention_days"] * day,
                "visibility": p["visibility_timeout"],
                "kms": kms,
                "dead_letter": Ref("dlq", "arn"),
                "max_receive": p["max_receive"],
            },
        )
    )
    for q in ("dlq", "main"):
        out.append(
            Resource(
                "queue_policy",
                f"{q}_policy",
                {"queue": Ref(q, "id"), "statements": [tls_deny("sqs", Ref(q, "arn"))]},
            )
        )
    flag, drivers = _encryption_cost(use_cmk, ["SQS requests"])
    defaults = ["encryption on", "TLS only", "failed messages move to a dead letter queue"]
    return Plan(
        out, flag or "free", drivers, defaults, "check max_receive and how long the dead letter queue keeps messages"
    )


# ---------------------------------------------------------------- dynamodb-table


def _table(name, p) -> Plan:
    if p["range_key"] == p["hash_key"]:
        raise SpecError('param "range_key" must differ from "hash_key"')
    use_cmk = p["encryption"] == "cmk"
    out = [cmk(f"{name} table")] if use_cmk else []
    out.append(
        Resource(
            "table",
            "table",
            {
                "name": name,
                "hash_key": p["hash_key"],
                "hash_type": p["hash_type"],
                "range_key": p["range_key"],
                "range_type": p["range_type"],
                "pitr": p["pitr"],
                "kms": Ref("key", "arn") if use_cmk else None,
                "ttl": p["ttl_attribute"],
                "deletion_protection": p["deletion_protection"],
            },
        )
    )
    drivers = ["DynamoDB reads, writes and storage"] + (["point-in-time recovery storage"] if p["pitr"] else [])
    flag, drivers = _encryption_cost(use_cmk, drivers)
    defaults = ["encryption on", "on-demand billing"]
    defaults += ["point-in-time recovery on"] if p["pitr"] else []
    defaults += ["deletion protection on"] if p["deletion_protection"] else []
    return Plan(
        out,
        flag or ("low" if p["pitr"] else "free"),
        drivers,
        defaults,
        "check the key names and types: they cannot change later",
    )


# ---------------------------------------------------------------- static-site

URLS_JS = """function handler(event) {
  var req = event.request;
%(www)s%(clean)s  return req;
}
"""
WWW_JS = """  var host = req.headers.host ? req.headers.host.value : "";
  if (host === "www.%(d)s") {
    return { statusCode: 301, statusDescription: "Moved Permanently",
      headers: { location: { value: "https://%(d)s" + req.uri } } };
  }
"""
CLEAN_JS = """  var uri = req.uri;
  if (uri.endsWith("/")) {
    req.uri = uri + "index.html";
  } else if (uri.split("/").pop().indexOf(".") === -1) {
    req.uri = uri + ".html";
  }
"""
HEADERS_JS = """function handler(event) {
  var h = event.response.headers;
  h["strict-transport-security"] = { value: "max-age=63072000; includeSubDomains" };
  h["x-content-type-options"] = { value: "nosniff" };
  h["x-frame-options"] = { value: "DENY" };
  h["referrer-policy"] = { value: "strict-origin-when-cross-origin" };
  return event.response;
}
"""


def _static_site(name, p) -> Plan:
    domain, zone = p["domain"], p["hosted_zone_id"]
    www = p["include_www"]
    names = [domain] + ([f"www.{domain}"] if www else [])
    read = {
        "Sid": "CloudFrontReadOnly",
        "Effect": "Allow",
        "Principal": {"Service": "cloudfront.amazonaws.com"},
        "Action": "s3:GetObject",
        "Resource": Join((Ref("site_bucket", "arn"), "/*")),
        "Condition": {"StringEquals": {"AWS:SourceArn": Ref("dist", "arn")}},
    }
    out = private_bucket("site_", name, allow=(read,))
    out.append(Resource("oac", "oac", {"name": f"{name}-site"}))
    functions = []
    if p["clean_urls"] or www:
        code = URLS_JS % {
            "www": WWW_JS % {"d": domain} if www else "",
            "clean": CLEAN_JS if p["clean_urls"] else "",
        }
        out.append(
            Resource("cf_function", "urls_fn", {"name": f"{name}-urls", "comment": "Clean URLs and www", "code": code})
        )
        functions.append(("viewer-request", Ref("urls_fn", "arn")))
    out.append(
        Resource(
            "cf_function", "headers_fn", {"name": f"{name}-headers", "comment": "Security headers", "code": HEADERS_JS}
        )
    )
    functions.append(("viewer-response", Ref("headers_fn", "arn")))
    out.append(Resource("certificate", "cert", {"domain": domain, "alternates": names[1:], "zone_id": zone}))
    out.append(
        Resource(
            "distribution",
            "dist",
            {
                "comment": domain,
                "aliases": names,
                "origin": Ref("site_bucket", "regional_domain"),
                "oac": Ref("oac"),
                "cert": Ref("cert", "arn"),
                "functions": functions,
                "error_page": p["error_page"],
                "price_class": PRICE_CLASS[p["price_class"]],
            },
        )
    )
    for label, host in zip(("apex", "www"), names):
        for rtype in ("A", "AAAA"):
            out.append(
                Resource(
                    "dns_alias",
                    f"{label}_{rtype.lower()}",
                    {"zone_id": zone, "name": host, "rtype": rtype, "target": Ref("dist", "domain")},
                )
            )
    drivers = ["CloudFront requests and data transfer", "Route 53 DNS queries", "S3 storage and requests"]
    defaults = ["bucket private, read only through CloudFront", "HTTPS only, TLS 1.2 or newer", "security headers"]
    review = f"needs the Route 53 zone {zone}; upload 404.html to the bucket"
    return Plan(out, "low", drivers, defaults, review, us_east_1=True)


# ---------------------------------------------------------------- sns-sqs-fanout


def _fanout(name, p) -> Plan:
    use_cmk = p["encryption"] == "cmk"
    out = [cmk(f"{name} topic")] if use_cmk else []
    out.append(Resource("topic", "topic", {"name": name, "kms": Ref("key", "arn") if use_cmk else "alias/aws/sns"}))
    out.append(
        Resource(
            "topic_policy",
            "topic_policy",
            {"topic": Ref("topic"), "statements": [tls_deny("sns", Ref("topic", "arn"))]},
        )
    )
    day = 86400
    for i in range(1, p["queues"] + 1):
        q, d = f"q{i}", f"q{i}_dlq"
        for res, qname, retention, dead in (
            (d, f"{name}-{q}-dlq", p["dlq_retention_days"], None),
            (q, f"{name}-{q}", p["retention_days"], Ref(d, "arn")),
        ):
            out.append(
                Resource(
                    "queue",
                    res,
                    {
                        "name": qname,
                        "retention": retention * day,
                        "visibility": p["visibility_timeout"],
                        "kms": None,
                        "dead_letter": dead,
                        "max_receive": p["max_receive"] if dead else 0,
                    },
                )
            )
        allow = {
            "Sid": "OnlyThisTopic",
            "Effect": "Allow",
            "Principal": {"Service": "sns.amazonaws.com"},
            "Action": "sqs:SendMessage",
            "Resource": Ref(q, "arn"),
            "Condition": {"ArnEquals": {"aws:SourceArn": Ref("topic", "arn")}},
        }
        out.append(
            Resource("queue_policy", f"{d}_policy", {"queue": Ref(d), "statements": [tls_deny("sqs", Ref(d, "arn"))]})
        )
        out.append(
            Resource(
                "queue_policy", f"{q}_policy", {"queue": Ref(q), "statements": [allow, tls_deny("sqs", Ref(q, "arn"))]}
            )
        )
        out.append(Resource("subscription", f"sub{i}", {"topic": Ref("topic", "arn"), "queue": Ref(q, "arn")}))
    flag, drivers = _encryption_cost(use_cmk, ["SNS publishes and deliveries", "SQS requests"])
    defaults = ["topic and queues encrypted", "TLS only", "only this topic can send to the queues"]
    defaults += ["every queue has a dead letter queue"]
    review = "queues use SQS-managed keys; check who may publish to the topic (the policy only blocks plain HTTP)"
    return Plan(out, flag or "free", drivers, defaults, review)


# ---------------------------------------------------------------- lambda-http-api

STUBS = {
    "python3.13": (
        "index.py",
        "import json\n\n\n"
        "def handler(event, context):\n"
        "    return {\n"
        '        "statusCode": 200,\n'
        '        "headers": {"content-type": "application/json"},\n'
        '        "body": json.dumps({"message": "ok"}),\n'
        "    }\n",
    ),
    "nodejs22.x": (
        "index.js",
        "exports.handler = async () => ({\n"
        "  statusCode: 200,\n"
        '  headers: { "content-type": "application/json" },\n'
        '  body: JSON.stringify({ message: "ok" }),\n'
        "});\n",
    ),
}
ACCESS_LOG = (
    '{"requestId":"$context.requestId","ip":"$context.identity.sourceIp","requestTime":"$context.requestTime",'
    '"routeKey":"$context.routeKey","status":"$context.status","responseLength":"$context.responseLength",'
    '"integrationError":"$context.integrationErrorMessage"}'
)
BUCKET_RE = r"[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]"
KEY_RE = r"[A-Za-z0-9_./-]{1,200}"
HANDLER_RE = r"[A-Za-z0-9_./-]{1,100}"


def _http_api(name, p) -> Plan:
    s3b, s3k = p["s3_bucket"], p["s3_key"]
    if (s3b is None) != (s3k is None):
        raise SpecError('params "s3_bucket" and "s3_key" go together: give both or neither')
    if s3b is None and p["handler"] != "index.handler":
        raise SpecError('param "handler" needs "s3_bucket" and "s3_key"; the inline stub uses index.handler')
    days = p["log_retention_days"]
    logs = Join(("arn:aws:logs:", Pseudo("region"), ":", Pseudo(), ":log-group:/aws/lambda/", name, ":*"))
    trust = {
        "Effect": "Allow",
        "Principal": {"Service": "lambda.amazonaws.com"},
        "Action": "sts:AssumeRole",
    }
    perms = {
        "Sid": "WriteOwnLogs",
        "Effect": "Allow",
        "Action": ["logs:CreateLogStream", "logs:PutLogEvents"],
        "Resource": logs,
    }
    code = {"bucket": s3b, "key": s3k} if s3b else {"stub": STUBS[p["runtime"]]}
    out = [
        Resource("log_group", "fn_logs", {"name": f"/aws/lambda/{name}", "days": days}),
        Resource("log_group", "api_logs", {"name": f"/aws/apigateway/{name}", "days": days}),
        Resource(
            "iam_role",
            "role",
            {"name": f"{name}-fn", "trust": [trust], "policy_name": "write-own-logs", "statements": [perms]},
        ),
        Resource(
            "lambda",
            "fn",
            {
                "name": name,
                "role": Ref("role", "arn"),
                "runtime": p["runtime"],
                "handler": p["handler"],
                "memory": p["memory_mb"],
                "timeout": p["timeout_seconds"],
                "code": code,
                "log_group": "fn_logs",
            },
        ),
        Resource(
            "http_api",
            "api",
            {
                "name": name,
                "lambda": Ref("fn", "arn"),
                "auth": "AWS_IAM" if p["auth"] == "iam" else "NONE",
                "rate": p["rate_limit"],
                "burst": p["rate_limit"] * 2,
                "access_log": Ref("api_logs", "arn"),
                "access_format": ACCESS_LOG,
            },
        ),
    ]
    drivers = ["API Gateway requests", "Lambda invocations and run time", "CloudWatch Logs ingestion and storage"]
    defaults = [
        "function role can only write its own log streams",
        "API requests need IAM signatures" if p["auth"] == "iam" else "no authorizer (open to the internet)",
        f"throttled at {p['rate_limit']} requests a second",
        "access logs on",
    ]
    review = "the API is public unless auth is iam; check the code source and the log retention"
    if p["auth"] == "none":
        review = "auth is none: anyone on the internet can call this API; add an authorizer before real use"
    return Plan(out, "low", drivers, defaults, review)


# ---------------------------------------------------------------- budget-alarm

EMAIL_RE = r"[A-Za-z0-9._+-]{1,64}@(?=.{4,190}$)(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+[A-Za-z]{2,24}"


def _budget(name, p) -> Plan:
    res = Resource("budget", "budget", {"name": name, "limit": p["monthly_limit_usd"], "email": p["email"]})
    drivers = ["none: AWS Budgets is free when it has no actions"]
    defaults = ["email at 80 percent of spend", "email at 100 percent of forecast spend"]
    return Plan(
        [res],
        "free",
        drivers,
        defaults,
        "confirm the address is read by a person; a budget alerts and never stops spending",
    )


# ---------------------------------------------------------------- github-oidc-deploy-role

GITHUB_HOST = "token.actions.githubusercontent.com"
GITHUB_THUMBPRINT = "6938fd4d98bab03faadb97b34396831e3780aea1"
REPO_RE = r"[A-Za-z0-9][A-Za-z0-9-]{0,38}/[A-Za-z0-9_.-]{1,100}"
BRANCH_RE = r"(?!.*\.\.)(?!.*//)(?!.*[/.]$)[A-Za-z0-9_.][A-Za-z0-9_./-]{0,99}"
ACTION_RE = r"[a-z0-9-]{2,30}:[A-Za-z0-9]{2,64}"
ARN_RE = r"arn:aws:[a-z0-9-]{2,30}:[a-z0-9-]{0,20}:[0-9]{0,12}:[A-Za-z0-9_.@+=,/:-][A-Za-z0-9_.@+=,/:*-]{0,200}"


def _oidc(name, p) -> Plan:
    out = []
    if p["create_provider"]:
        out.append(Resource("oidc_provider", "provider", {"host": GITHUB_HOST, "thumbprint": GITHUB_THUMBPRINT}))
        federated = Ref("provider", "arn")
    else:
        federated = Join(("arn:aws:iam::", Pseudo(), ":oidc-provider/", GITHUB_HOST))
    sub = f"repo:{p['repo']}:ref:refs/heads/{p['branch']}"
    trust = {
        "Effect": "Allow",
        "Principal": {"Federated": federated},
        "Action": "sts:AssumeRoleWithWebIdentity",
        "Condition": {"StringEquals": {f"{GITHUB_HOST}:aud": "sts.amazonaws.com", f"{GITHUB_HOST}:sub": sub}},
    }
    perms = {"Sid": "Deploy", "Effect": "Allow", "Action": list(p["actions"]), "Resource": list(p["resources"])}
    out.append(
        Resource("iam_role", "role", {"name": name, "trust": [trust], "policy_name": "deploy", "statements": [perms]})
    )
    defaults = [
        "only one repository and branch can assume the role",
        "audience sts.amazonaws.com",
        "only the listed actions on the listed resources",
        "one hour sessions",
    ]
    review = f"check the {len(p['actions'])} actions and {len(p['resources'])} resources; trust is {sub}"
    if p["create_provider"]:
        review += "; create_provider true fails if the account already has the GitHub provider (use false)"
    return Plan(out, "free", ["none: IAM roles and the OIDC provider have no charge"], defaults, review)


# ---------------------------------------------------------------- vpc-private-subnets

VPC_RE = r"10\.(?:25[0-5]|2[0-4][0-9]|1[0-9]{2}|[1-9]?[0-9])\.0\.0/16"
VPC_ID_RE = r"vpc-[0-9a-f]{8,17}"
SUBNET_ID_RE = r"subnet-[0-9a-f]{8,17}"
SG_ID_RE = r"sg-[0-9a-f]{8,17}"
KMS_USE = ["kms:Encrypt*", "kms:Decrypt*", "kms:ReEncrypt*", "kms:GenerateDataKey*", "kms:Describe*"]


def log_group_arn(group: str) -> Join:
    return Join(("arn:aws:logs:", Pseudo("region"), ":", Pseudo(), ":log-group:", group))


def _vpc(name, p) -> Plan:
    octet, azs, nat = p["cidr"].split(".")[1], p["azs"], p["nat_gateway"]
    group = f"/aws/vpc/{name}-flow"
    logs_allow = {
        "Sid": "AllowFlowLogGroup",
        "Effect": "Allow",
        "Principal": {"Service": Join(("logs.", Pseudo("region"), ".amazonaws.com"))},
        "Action": KMS_USE,
        "Resource": "*",
        "Condition": {"ArnEquals": {"kms:EncryptionContext:aws:logs:arn": log_group_arn(group)}},
    }
    out = [cmk(f"{name} flow logs", (logs_allow,))]
    out.append(
        Resource(
            "log_group", "flow_logs", {"name": group, "days": p["flow_log_retention_days"], "kms": Ref("key", "arn")}
        )
    )
    out.append(
        Resource(
            "iam_role",
            "flow_role",
            {
                "name": f"{name}-flow-logs",
                "trust": [
                    {
                        "Effect": "Allow",
                        "Principal": {"Service": "vpc-flow-logs.amazonaws.com"},
                        "Action": "sts:AssumeRole",
                    }
                ],
                "policy_name": "write-flow-logs",
                "statements": [
                    {
                        "Sid": "WriteFlowLogs",
                        "Effect": "Allow",
                        "Action": ["logs:CreateLogStream", "logs:PutLogEvents", "logs:DescribeLogStreams"],
                        "Resource": Join((log_group_arn(group), ":*")),
                    }
                ],
            },
        )
    )
    out.append(
        Resource(
            "vpc",
            "vpc",
            {
                "name": name,
                "cidr": p["cidr"],
                "azs": azs,
                "nat": nat,
                "log_group": Ref("flow_logs", "arn"),
                "role": Ref("flow_role", "arn"),
            },
        )
    )
    private = []
    for i in range(azs):
        sub = f"private_{i + 1}"
        private.append(sub)
        out.append(
            Resource(
                "subnet",
                sub,
                {
                    "name": f"{name}-private-{i + 1}",
                    "vpc": Ref("vpc"),
                    "cidr": f"10.{octet}.{16 * i}.0/20",
                    "az": Az(i),
                    "public": False,
                },
            )
        )
    out.append(Resource("route_table", "private_rt", {"name": f"{name}-private", "vpc": Ref("vpc")}))
    out += [Resource("rt_assoc", f"{sub}_assoc", {"subnet": Ref(sub), "rt": Ref("private_rt")}) for sub in private]
    if nat:
        out.append(
            Resource(
                "subnet",
                "public_1",
                {
                    "name": f"{name}-public-1",
                    "vpc": Ref("vpc"),
                    "cidr": f"10.{octet}.240.0/24",
                    "az": Az(0),
                    "public": True,
                },
            )
        )
        out.append(Resource("igw", "igw", {"name": name, "vpc": Ref("vpc")}))
        out.append(Resource("route_table", "public_rt", {"name": f"{name}-public", "vpc": Ref("vpc")}))
        out.append(Resource("rt_assoc", "public_1_assoc", {"subnet": Ref("public_1"), "rt": Ref("public_rt")}))
        out.append(
            Resource(
                "route",
                "public_route",
                {"rt": Ref("public_rt"), "dest": "0.0.0.0/0", "via": "igw", "target": Ref("igw")},
            )
        )
        out.append(Resource("eip", "nat_ip", {"name": f"{name}-nat", "after": Ref("igw")}))
        out.append(
            Resource(
                "nat",
                "nat",
                {"name": name, "eip": Ref("nat_ip", "alloc"), "subnet": Ref("public_1"), "after": Ref("igw")},
            )
        )
        out.append(
            Resource(
                "route",
                "private_route",
                {"rt": Ref("private_rt"), "dest": "0.0.0.0/0", "via": "nat", "target": Ref("nat")},
            )
        )
    for svc in ("s3", "dynamodb"):
        out.append(
            Resource(
                "vpc_endpoint",
                f"{svc}_endpoint",
                {
                    "vpc": Ref("vpc"),
                    "service": Join(("com.amazonaws.", Pseudo("region"), f".{svc}")),
                    "rts": [Ref("private_rt")],
                },
            )
        )
    out.append(Resource("default_sg", "default_sg", {"vpc": Ref("vpc")}))
    out.append(
        Resource(
            "flow_log", "flow_log", {"vpc": Ref("vpc"), "log_group": Ref("flow_logs"), "role": Ref("flow_role", "arn")}
        )
    )
    drivers = [CMK_COST, "CloudWatch Logs ingestion and storage for the flow logs"]
    defaults = [
        "private subnets only, no public IPs"
        if not nat
        else "private subnets plus one public subnet for the NAT gateway",
        "no internet gateway or NAT gateway" if not nat else "one NAT gateway for all private subnets",
        "S3 and DynamoDB gateway endpoints",
        "flow logs to an encrypted log group",
        "default security group has no rules (Terraform and CDK)",
    ]
    review = "the CIDR must not overlap a network you will connect to"
    if nat:
        drivers = ["NAT gateway hours and data processed", "Elastic IP address of the NAT gateway"] + drivers
        review = "the NAT gateway is billed by the hour: drop nat_gateway if nothing in the subnets needs the internet"
    return Plan(out, "paid" if nat else "low", drivers, defaults, review)


# ---------------------------------------------------------------- rds-postgres

DB_CLASSES = ("db.t4g.micro", "db.t4g.small", "db.t4g.medium", "db.t4g.large", "db.m7g.large", "db.r7g.large")
DB_NAME_RE = r"[a-z][a-z0-9_]{0,62}"
DB_PORT = 5432


def _rds(name, p) -> Plan:
    use_cmk = p["encryption"] == "cmk"
    out = [cmk(f"{name} database")] if use_cmk else []
    out.append(
        Resource(
            "security_group",
            "db_sg",
            {
                "name": f"{name}-db",
                "description": "PostgreSQL from one client security group",
                "vpc": p["vpc_id"],
                "ingress": [{"port": DB_PORT, "source": p["client_sg"]}],
                "egress": [],
            },
        )
    )
    out.append(Resource("db_subnet_group", "subnets", {"name": name, "subnets": list(p["subnet_ids"])}))
    out.append(
        Resource(
            "db_param_group",
            "params",
            {
                "name": f"{name}-pg{p['engine_version']}",
                "family": f"postgres{p['engine_version']}",
                "params": {"rds.force_ssl": "1"},
            },
        )
    )
    out.append(
        Resource(
            "db_instance",
            "db",
            {
                "name": name,
                "instance_class": p["instance_class"],
                "storage_gb": p["storage_gb"],
                "engine_version": p["engine_version"],
                "db_name": p["db_name"],
                "backup_days": p["backup_retention_days"],
                "multi_az": p["multi_az"],
                "kms": Ref("key", "arn") if use_cmk else None,
                "subnet_group": Ref("subnets", "name"),
                "sg": Ref("db_sg"),
                "param_group": Ref("params", "name"),
            },
        )
    )
    drivers = ["RDS instance hours", "RDS storage and backup storage", "Secrets Manager secret monthly fee"]
    drivers += ["a second instance for Multi-AZ"] if p["multi_az"] else []
    drivers += [CMK_COST] if use_cmk else []
    defaults = [
        "storage encrypted",
        "not publicly accessible",
        "master password kept in Secrets Manager, never in the spec or the output",
        "TLS required by the parameter group",
        f"backups kept {p['backup_retention_days']} days",
        "deletion protection on, final snapshot kept",
        "only the client security group can connect",
    ]
    review = "the subnets must be private (no route to an internet gateway); the password is in Secrets Manager"
    return Plan(out, "paid", drivers, defaults, review)


# ---------------------------------------------------------------- ecs-fargate-service

IMAGE_RE = r"(?!.*\.\.)[a-z0-9][a-z0-9._/-]{0,199}(?::[A-Za-z0-9_.-]{1,128})?(?:@sha256:[0-9a-f]{64})?"
ECR_ARN_RE = r"arn:aws:ecr:[a-z0-9-]{5,20}:[0-9]{12}:repository/[a-z0-9][a-z0-9._/-]{1,200}"
SIZES = {"small": (256, 512), "medium": (512, 1024), "large": (1024, 2048)}


def _ecs_trust():
    return [{"Effect": "Allow", "Principal": {"Service": "ecs-tasks.amazonaws.com"}, "Action": "sts:AssumeRole"}]


def _ecs(name, p) -> Plan:
    repo, acts, rsrc = p["ecr_repository_arn"], p["task_actions"], p["task_resources"]
    if (acts is None) != (rsrc is None):
        raise SpecError('params "task_actions" and "task_resources" go together: give both or neither')
    cpu, mem = SIZES[p["size"]]
    group = f"/ecs/{name}"
    exec_statements = [
        {
            "Sid": "WriteOwnLogs",
            "Effect": "Allow",
            "Action": ["logs:CreateLogStream", "logs:PutLogEvents"],
            "Resource": Join((log_group_arn(group), ":*")),
        }
    ]
    if repo:
        exec_statements.append(
            {
                "Sid": "PullOneImageRepository",
                "Effect": "Allow",
                "Action": ["ecr:BatchGetImage", "ecr:GetDownloadUrlForLayer"],
                "Resource": repo,
            }
        )
        exec_statements.append(
            {"Sid": "EcrLogin", "Effect": "Allow", "Action": ["ecr:GetAuthorizationToken"], "Resource": "*"}
        )
    task_statements = (
        [{"Sid": "TaskAccess", "Effect": "Allow", "Action": list(acts), "Resource": list(rsrc)}] if acts else []
    )
    ingress = [{"port": p["container_port"], "source": p["allowed_source_sg"]}] if p["allowed_source_sg"] else []
    out = [
        Resource("log_group", "task_logs", {"name": group, "days": p["log_retention_days"], "kms": None}),
        Resource(
            "iam_role",
            "exec_role",
            {"name": f"{name}-exec", "trust": _ecs_trust(), "policy_name": "run-task", "statements": exec_statements},
        ),
        Resource(
            "iam_role",
            "task_role",
            {
                "name": f"{name}-task",
                "trust": _ecs_trust(),
                "policy_name": "task-access",
                "statements": task_statements,
            },
        ),
        Resource("ecs_cluster", "cluster", {"name": name}),
        Resource(
            "task_def",
            "task",
            {
                "family": name,
                "cpu": cpu,
                "memory": mem,
                "exec_role": Ref("exec_role", "arn"),
                "task_role": Ref("task_role", "arn"),
                "container": name,
                "image": p["image"],
                "port": p["container_port"],
                "readonly_root": p["readonly_root"],
                "log_group": group,
                "after": [Ref("task_logs", "arn")],
            },
        ),
        Resource(
            "security_group",
            "svc_sg",
            {
                "name": f"{name}-svc",
                "description": "Fargate tasks",
                "vpc": p["vpc_id"],
                "ingress": ingress,
                "egress": [{"port": 443, "cidr": "0.0.0.0/0"}],
            },
        ),
        Resource(
            "ecs_service",
            "service",
            {
                "name": name,
                "cluster": Ref("cluster"),
                "task_def": Ref("task", "arn"),
                "count": p["desired_count"],
                "subnets": list(p["subnet_ids"]),
                "sg": Ref("svc_sg"),
                "public_ip": p["public_ip"],
                "after": [Ref("task_logs", "arn")],
            },
        ),
    ]
    drivers = ["Fargate vCPU and memory hours", "CloudWatch Logs ingestion and storage"]
    drivers += ["the NAT gateway or VPC endpoints that private subnets need to pull the image"]
    drivers += ["public IPv4 address hours"] if p["public_ip"] else []
    defaults = [
        "tasks get a public IP" if p["public_ip"] else "no public IP on the tasks",
        "task role holds only the listed actions" if acts else "task role has no permissions",
        "execution role writes only this log group" + (" and pulls one repository" if repo else ""),
        "ingress only from one security group" if ingress else "no inbound traffic",
        "outbound HTTPS only",
        "failed deploys roll back",
    ]
    defaults += ["read-only root filesystem"] if p["readonly_root"] else []
    review = "add outbound rules for your backends; private subnets need a NAT gateway or endpoints; no load balancer"
    if repo:
        review += "; ecr:GetAuthorizationToken needs Resource * because AWS gives it no ARN"
    return Plan(out, "paid", drivers, defaults, review)


# ---------------------------------------------------------------- cloudtrail-baseline

S3_BUCKET_ARN_RE = r"arn:aws:s3:::[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]"


def _trail(name, p) -> Plan:
    use_cmk = p["encryption"] == "cmk"
    data = p["data_event_buckets"]
    trail_arn = Join(("arn:aws:cloudtrail:", Pseudo("region"), ":", Pseudo(), ":trail/", name))
    out = []
    if use_cmk:
        base = {"Effect": "Allow", "Principal": {"Service": "cloudtrail.amazonaws.com"}, "Resource": "*"}
        here = {"StringEquals": {"aws:SourceArn": trail_arn}}
        encrypt = {
            **base,
            "Sid": "TrailEncrypts",
            "Action": ["kms:GenerateDataKey*"],
            "Condition": {
                **here,
                "StringLike": {
                    "kms:EncryptionContext:aws:cloudtrail:arn": Join(("arn:aws:cloudtrail:*:", Pseudo(), ":trail/*"))
                },
            },
        }
        describe = {**base, "Sid": "TrailDescribesKey", "Action": ["kms:DescribeKey"], "Condition": here}
        out.append(cmk(f"{name} trail", (encrypt, describe)))
    bucket_arn = Ref("logs_bucket", "arn")
    allow = (
        {
            "Sid": "CloudTrailAclCheck",
            "Effect": "Allow",
            "Principal": {"Service": "cloudtrail.amazonaws.com"},
            "Action": "s3:GetBucketAcl",
            "Resource": bucket_arn,
            "Condition": {"StringEquals": {"aws:SourceArn": trail_arn}},
        },
        {
            "Sid": "CloudTrailWrite",
            "Effect": "Allow",
            "Principal": {"Service": "cloudtrail.amazonaws.com"},
            "Action": "s3:PutObject",
            "Resource": Join((bucket_arn, "/AWSLogs/", Pseudo(), "/*")),
            "Condition": {"StringEquals": {"aws:SourceArn": trail_arn, "s3:x-amz-acl": "bucket-owner-full-control"}},
        },
    )
    # the bucket keeps S3 managed keys: CloudTrail itself encrypts each log file with the trail key
    out += private_bucket("logs_", f"{name}-trail", expire_days=0, allow=allow)
    out.append(
        Resource(
            "trail",
            "trail",
            {
                "name": name,
                "bucket": Ref("logs_bucket"),
                "multi_region": p["multi_region"],
                "kms": Ref("key", "arn") if use_cmk else None,
                "data_buckets": list(data) if data else [],
                "after": [Ref("logs_policy", "id")],
            },
        )
    )
    drivers = ["S3 storage for the log files, which grow until you add a lifecycle rule"]
    drivers += [CMK_COST] if use_cmk else []
    flag = "low" if use_cmk else "free"
    if data:
        drivers.append("S3 data events, billed per 100,000 events recorded")
        flag = "paid"
    defaults = [
        "log file validation on",
        "log bucket private, TLS only, only this trail can write",
        "all regions and global events" if p["multi_region"] else "this region only",
        "management events only" if not data else f"data events for {len(data)} bucket(s)",
        "encrypted with your KMS key" if use_cmk else "encrypted with S3 managed keys",
    ]
    review = "a second trail in the account is billed; add a lifecycle rule to expire old logs"
    return Plan(out, flag, drivers, defaults, review)


# ---------------------------------------------------------------- the table

ENC_S3 = P("encryption", "enum", "sse-s3", choices=("sse-s3", "cmk"))
PATTERNS = {
    p.name: p
    for p in (
        Pattern(
            "private-bucket",
            "private S3 bucket",
            (
                P("versioning", "bool", True),
                P("expire_old_versions_days", "int", 30, 0, 3650),
                P("retain", "bool", True),
                ENC_S3,
            ),
            _private_bucket,
        ),
        Pattern(
            "static-site",
            "S3 and CloudFront site with HTTPS and a DNS name",
            (
                P("domain", "str", required=True, regex=DOMAIN_RE, hint="a lowercase domain such as example.com"),
                P("hosted_zone_id", "str", required=True, regex=ZONE_RE, hint="a Route 53 zone ID such as Z0123456789"),
                P("include_www", "bool", False),
                P("clean_urls", "bool", True),
                P("error_page", "bool", True),
                P("price_class", "enum", "all", choices=("100", "200", "all")),
            ),
            _static_site,
        ),
        Pattern(
            "sqs-with-dlq",
            "SQS queue plus a dead letter queue",
            (
                P("max_receive", "int", 5, 1, 1000),
                P("retention_days", "int", 4, 1, 14),
                P("dlq_retention_days", "int", 14, 1, 14),
                P("visibility_timeout", "int", 30, 0, 43200),
                P("encryption", "enum", "sqs-managed", choices=("sqs-managed", "cmk")),
            ),
            _queue,
        ),
        Pattern(
            "dynamodb-table",
            "on-demand DynamoDB table",
            (
                P("hash_key", "str", "pk", regex=ATTR_RE, hint="an attribute name"),
                P("hash_type", "enum", "S", choices=("S", "N", "B")),
                P("range_key", "str", None, regex=ATTR_RE, hint="an attribute name"),
                P("range_type", "enum", "S", choices=("S", "N", "B")),
                P("ttl_attribute", "str", None, regex=ATTR_RE, hint="an attribute name"),
                P("pitr", "bool", True),
                P("deletion_protection", "bool", True),
                P("encryption", "enum", "aws-managed", choices=("aws-managed", "cmk")),
            ),
            _table,
        ),
        Pattern(
            "sns-sqs-fanout",
            "SNS topic that fans out to encrypted SQS queues, each with a dead letter queue",
            (
                P("queues", "int", 2, 1, 10),
                P("max_receive", "int", 5, 1, 1000),
                P("retention_days", "int", 4, 1, 14),
                P("dlq_retention_days", "int", 14, 1, 14),
                P("visibility_timeout", "int", 30, 0, 43200),
                P("encryption", "enum", "aws-managed", choices=("aws-managed", "cmk")),
            ),
            _fanout,
        ),
        Pattern(
            "lambda-http-api",
            "HTTP API in front of one Lambda function with a log-only role",
            (
                P("runtime", "enum", "python3.13", choices=("python3.13", "nodejs22.x")),
                P("memory_mb", "int", 128, 128, 1024),
                P("timeout_seconds", "int", 10, 1, 30),
                P("auth", "enum", "iam", choices=("iam", "none")),
                P("rate_limit", "int", 50, 1, 10000),
                P("log_retention_days", "intenum", 14, choices=(7, 14, 30, 60, 90, 180, 365)),
                P("s3_bucket", "str", None, regex=BUCKET_RE, hint="the S3 bucket holding the code zip"),
                P("s3_key", "str", None, regex=KEY_RE, hint="the S3 key of the code zip"),
                P("handler", "str", "index.handler", regex=HANDLER_RE, hint="a handler such as index.handler"),
            ),
            _http_api,
        ),
        Pattern(
            "budget-alarm",
            "monthly cost budget that emails you",
            (
                P("email", "str", required=True, regex=EMAIL_RE, hint="an email address"),
                P("monthly_limit_usd", "int", 20, 1, 100000),
            ),
            _budget,
        ),
        Pattern(
            "github-oidc-deploy-role",
            "IAM role that one GitHub repository and branch can assume, with a listed set of actions",
            (
                P("repo", "str", required=True, regex=REPO_RE, hint="owner/repo"),
                P("branch", "str", required=True, regex=BRANCH_RE, hint="a branch name, no wildcards"),
                P(
                    "actions",
                    "list",
                    required=True,
                    lo=1,
                    hi=20,
                    regex=ACTION_RE,
                    hint="action such as s3:PutObject, no *",
                ),
                P("resources", "list", required=True, lo=1, hi=20, regex=ARN_RE, hint="ARN, not a bare *"),
                P("create_provider", "bool", True),
            ),
            _oidc,
        ),
        Pattern(
            "vpc-private-subnets",
            "VPC with private subnets, no NAT by default, S3 and DynamoDB endpoints, flow logs",
            (
                P("cidr", "str", "10.0.0.0/16", regex=VPC_RE, hint="a range such as 10.0.0.0/16 (10.x.0.0/16 only)"),
                P("azs", "int", 2, 2, 3),
                P("nat_gateway", "bool", False),
                P("flow_log_retention_days", "intenum", 14, choices=(7, 14, 30, 60, 90, 180, 365)),
            ),
            _vpc,
        ),
        Pattern(
            "rds-postgres",
            "encrypted private PostgreSQL instance with the password in Secrets Manager",
            (
                P("vpc_id", "str", required=True, regex=VPC_ID_RE, hint="a VPC ID such as vpc-0123abcd"),
                P("subnet_ids", "list", required=True, lo=2, hi=6, regex=SUBNET_ID_RE, hint="a private subnet ID"),
                P("client_sg", "str", required=True, regex=SG_ID_RE, hint="the security group ID allowed to connect"),
                P("instance_class", "enum", "db.t4g.micro", choices=DB_CLASSES),
                P("storage_gb", "int", 20, 20, 1000),
                P("engine_version", "enum", "16", choices=("15", "16", "17")),
                P("db_name", "str", "app", regex=DB_NAME_RE, hint="a database name"),
                P("backup_retention_days", "int", 7, 1, 35),
                P("multi_az", "bool", False),
                P("encryption", "enum", "aws-managed", choices=("aws-managed", "cmk")),
            ),
            _rds,
        ),
        Pattern(
            "ecs-fargate-service",
            "private Fargate service with a log group and a least-privilege task role",
            (
                P("vpc_id", "str", required=True, regex=VPC_ID_RE, hint="a VPC ID such as vpc-0123abcd"),
                P("subnet_ids", "list", required=True, lo=1, hi=6, regex=SUBNET_ID_RE, hint="a subnet ID"),
                P("image", "str", required=True, regex=IMAGE_RE, hint="a container image such as repo/app:1.0"),
                P("container_port", "int", 8080, 1, 65535),
                P("size", "enum", "small", choices=("small", "medium", "large")),
                P("desired_count", "int", 1, 1, 10),
                P("public_ip", "bool", False),
                P("readonly_root", "bool", True),
                P("log_retention_days", "intenum", 14, choices=(7, 14, 30, 60, 90, 180, 365)),
                P("allowed_source_sg", "str", None, regex=SG_ID_RE, hint="a security group ID allowed to connect"),
                P(
                    "ecr_repository_arn",
                    "str",
                    None,
                    regex=ECR_ARN_RE,
                    hint="the ECR repository ARN the image comes from",
                ),
                P("task_actions", "list", None, lo=1, hi=20, regex=ACTION_RE, hint="action such as s3:GetObject, no *"),
                P("task_resources", "list", None, lo=1, hi=20, regex=ARN_RE, hint="ARN, not a bare *"),
            ),
            _ecs,
        ),
        Pattern(
            "cloudtrail-baseline",
            "CloudTrail with a private log bucket and log file validation",
            (
                P("multi_region", "bool", True),
                P("encryption", "enum", "sse-s3", choices=("sse-s3", "cmk")),
                P("data_event_buckets", "list", None, lo=1, hi=10, regex=S3_BUCKET_ARN_RE, hint="a bucket ARN"),
            ),
            _trail,
        ),
    )
}
