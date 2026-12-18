"""The blueprint patterns. Each one turns a name and checked params into a `Plan` of neutral resources.

`private_bucket()` and `cmk()` are shared helpers: every pattern that needs a bucket or a
customer-managed key builds it the same way, so the secure defaults live in one place.
"""

from __future__ import annotations

from ..chart.render import SpecError
from .model import Join, P, Pattern, Plan, Pseudo, Ref, Resource, account_root, tls_deny

DOMAIN_RE = r"(?=.{4,100}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,24}"
ZONE_RE = r"Z[A-Z0-9]{5,30}"
ATTR_RE = r"[A-Za-z][A-Za-z0-9_]{0,63}"
PRICE_CLASS = {"100": "PriceClass_100", "200": "PriceClass_200", "all": "PriceClass_All"}
CMK_COST = "KMS key monthly fee and KMS requests"


def cmk(label: str) -> Resource:
    """A customer-managed KMS key. The key policy is the one place `Resource *` and `kms:*` are allowed."""
    statement = {
        "Sid": "AccountAdmin",
        "Effect": "Allow",
        "Principal": {"AWS": account_root()},
        "Action": "kms:*",
        "Resource": "*",
    }
    return Resource("kms_key", "key", {"description": f"Key for {label}", "statements": [statement]})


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
    return Plan(out, "free", ["none: IAM roles and the OIDC provider have no charge"], defaults, review)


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
    )
}
