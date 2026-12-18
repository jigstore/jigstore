"""Terraform (HCL) emitter: one neutral resource in, one or more `resource` blocks out.

Every string that reaches the output goes through `q()`, which escapes quotes, backslashes,
newlines, `${` and `%{`. Specs are checked before this runs; the escaping is a second layer.
"""

from __future__ import annotations

import re

from ..chart.render import SpecError
from .cfn import camel_keys, container_def
from .model import Az, Join, Pseudo, Ref, Resource

TYPES = {
    "kms_key": "aws_kms_key",
    "bucket": "aws_s3_bucket",
    "queue": "aws_sqs_queue",
    "table": "aws_dynamodb_table",
    "oac": "aws_cloudfront_origin_access_control",
    "cf_function": "aws_cloudfront_function",
    "distribution": "aws_cloudfront_distribution",
    "topic": "aws_sns_topic",
    "log_group": "aws_cloudwatch_log_group",
    "iam_role": "aws_iam_role",
    "lambda": "aws_lambda_function",
    "oidc_provider": "aws_iam_openid_connect_provider",
    "http_api": "aws_apigatewayv2_api",
    "vpc": "aws_vpc",
    "subnet": "aws_subnet",
    "route_table": "aws_route_table",
    "igw": "aws_internet_gateway",
    "eip": "aws_eip",
    "nat": "aws_nat_gateway",
    "security_group": "aws_security_group",
    "db_subnet_group": "aws_db_subnet_group",
    "db_param_group": "aws_db_parameter_group",
    "ecs_cluster": "aws_ecs_cluster",
    "task_def": "aws_ecs_task_definition",
    "bucket_policy": "aws_s3_bucket_policy",
}
ATTRS = {
    ("kms_key", "arn"): "arn",
    ("kms_key", "id"): "key_id",
    ("bucket", "id"): "id",
    ("bucket", "arn"): "arn",
    ("bucket", "regional_domain"): "bucket_regional_domain_name",
    ("queue", "arn"): "arn",
    ("queue", "id"): "id",
    ("table", "arn"): "arn",
    ("table", "id"): "id",
    ("oac", "id"): "id",
    ("cf_function", "arn"): "arn",
    ("distribution", "id"): "id",
    ("distribution", "domain"): "domain_name",
    ("distribution", "arn"): "arn",
    ("topic", "arn"): "arn",
    ("topic", "id"): "id",
    ("log_group", "arn"): "arn",
    ("iam_role", "arn"): "arn",
    ("iam_role", "id"): "name",
    ("lambda", "arn"): "arn",
    ("oidc_provider", "arn"): "arn",
    ("http_api", "execution_arn"): "execution_arn",
    ("vpc", "id"): "id",
    ("subnet", "id"): "id",
    ("route_table", "id"): "id",
    ("igw", "id"): "id",
    ("nat", "id"): "id",
    ("eip", "alloc"): "allocation_id",
    ("security_group", "id"): "id",
    ("db_subnet_group", "name"): "name",
    ("db_param_group", "name"): "name",
    ("ecs_cluster", "id"): "id",
    ("task_def", "arn"): "arn",
    ("log_group", "name"): "name",
    ("bucket_policy", "id"): "id",
}
ACCOUNT = "data.aws_caller_identity.current.account_id"
REGION = "data.aws_region.current.id"  # the region name; `id` works in provider 5 and 6, `name` is deprecated in 6
CLOUDFRONT_ZONE = "Z2FDTNDATAQYW2"  # the fixed hosted zone ID of every CloudFront alias target
CACHING_OPTIMIZED = "658327ea-f89d-4fab-a63d-7e88639e58f6"  # the AWS managed CachingOptimized policy
IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


class Raw(str):
    """HCL text written as is. Only emitter code makes these, never a spec value."""


def q(s: str) -> str:
    """A quoted HCL string; the escapes keep any text from closing the string or starting a template."""
    s = s.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n").replace("\r", "\\r").replace("\t", "\\t")
    return '"' + s.replace("${", "$${").replace("%{", "%%{") + '"'


class Ctx:
    def __init__(self, by_name):
        self.by_name = by_name
        self.uses_account = False
        self.uses_region = False
        self.uses_azs = False

    def ref(self, r: Ref) -> str:
        res = self.by_name[r.res]
        if res.kind == "certificate":
            return f"aws_acm_certificate_validation.{res.name}.certificate_arn"
        if res.kind == "distribution" and r.attr == "arn":
            return f"aws_cloudfront_distribution.{res.name}.arn"
        try:
            return f"{TYPES[res.kind]}.{res.name}.{ATTRS[(res.kind, r.attr)]}"
        except KeyError:
            raise SpecError(f"internal: no Terraform attribute for {res.kind}.{r.attr}") from None

    def pseudo(self, p: Pseudo) -> str:
        if p.what == "region":
            self.uses_region = True
            return REGION
        self.uses_account = True
        return ACCOUNT

    def az(self, a: Az) -> str:
        self.uses_azs = True
        return f"data.aws_availability_zones.available.names[{a.index}]"

    def part(self, p) -> str:
        """One piece of a template string, without the quotes."""
        if isinstance(p, str):
            return q(p)[1:-1]
        if isinstance(p, Pseudo):
            return "${" + self.pseudo(p) + "}"
        if isinstance(p, Az):
            return "${" + self.az(p) + "}"
        if isinstance(p, Ref):
            return "${" + self.ref(p) + "}"
        raise SpecError("internal: bad template part")


def val(v, cx: Ctx, ind: int = 0) -> str:
    pad = "  " * (ind + 1)
    end = "  " * ind
    if isinstance(v, Raw):
        return str(v)
    if isinstance(v, tuple) and len(v) == 2 and v[0] == "jsonencode":
        return "jsonencode(" + val(v[1], cx, ind) + ")"
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, int):
        return str(v)
    if isinstance(v, str):
        return q(v)
    if isinstance(v, Ref):
        return cx.ref(v)
    if isinstance(v, Pseudo):
        return cx.pseudo(v)
    if isinstance(v, Az):
        return cx.az(v)
    if isinstance(v, Join):
        return '"' + "".join(cx.part(p) for p in v.parts) + '"'
    if isinstance(v, (list, tuple)):
        items = [val(x, cx, ind + 1) for x in v]
        if all("\n" not in i for i in items) and sum(len(i) for i in items) < 70:
            return "[" + ", ".join(items) + "]"
        return "[\n" + "".join(f"{pad}{i},\n" for i in items) + end + "]"
    if isinstance(v, dict):
        if not v:
            return "{}"
        rows = [(k if IDENT.fullmatch(k) else q(k), val(x, cx, ind + 1)) for k, x in v.items()]
        width = max(len(k) for k, _ in rows) if all("\n" not in x for _, x in rows) else 0
        return "{\n" + "".join(f"{pad}{k.ljust(width)} = {x}\n" for k, x in rows) + end + "}"
    raise SpecError("internal: value cannot be written as HCL")


def heredoc(text: str, cx: Ctx, ind: int) -> str:
    body = text.replace("${", "$${").replace("%{", "%%{")
    if "EOT" in body:
        raise SpecError("internal: heredoc marker in text")
    pad = "  " * (ind + 1)
    lines = "".join(f"{pad}{ln}\n" if ln else "\n" for ln in body.rstrip("\n").split("\n"))
    return "<<-EOT\n" + lines + "  " * ind + "EOT"


class Blk:
    def __init__(self, *header):
        self.header = " ".join(header)
        self.items: list = []

    def a(self, key, value):
        if value is not None:
            self.items.append((key, value))
        return self

    def b(self, blk):
        self.items.append((None, blk))
        return self

    def text(self, cx: Ctx, ind: int = 0) -> str:
        pad = "  " * ind
        if not self.items:
            return f"{pad}{self.header} {{}}\n"
        rows = []  # (key, rendered value) for attributes, a string for a nested block
        for k, v in self.items:
            if k is None:
                rows.append(v.text(cx, ind + 1))
            elif isinstance(v, tuple) and v and v[0] == "heredoc":
                rows.append((k, heredoc(v[1], cx, ind + 1)))
            else:
                rows.append((k, val(v, cx, ind + 1)))
        out, group = [], []

        def flush():
            width = max((len(k) for k, _ in group), default=0)
            out.extend(f"{pad}  {k.ljust(width)} = {v}\n" for k, v in group)
            group.clear()

        for r in rows:
            if isinstance(r, tuple) and "\n" not in r[1]:
                group.append(r)
            else:
                flush()
                out.append(r if isinstance(r, str) else f"{pad}  {r[0]} = {r[1]}\n")
        flush()
        return f"{pad}{self.header} {{\n" + "".join(out) + f"{pad}}}\n"


def resource(rtype, name) -> Blk:
    return Blk("resource", q(rtype), q(name))


def _policy(statements):
    """Value for a `policy` attribute: jsonencode({...}) around the policy document."""
    return ("jsonencode", {"Version": "2012-10-17", "Statement": statements})


def _bucket(r: Resource) -> list:
    p, n = r.props, r.name
    main = resource("aws_s3_bucket", n).a("bucket", p["name"])
    if p["retain"]:
        main.b(Blk("lifecycle").a("prevent_destroy", True))
    out = [main]
    out.append(
        resource("aws_s3_bucket_public_access_block", n)
        .a("bucket", Ref(n, "id"))
        .a("block_public_acls", True)
        .a("block_public_policy", True)
        .a("ignore_public_acls", True)
        .a("restrict_public_buckets", True)
    )
    default = Blk("apply_server_side_encryption_by_default")
    if p["kms"] is None:
        default.a("sse_algorithm", "AES256")
    else:
        default.a("sse_algorithm", "aws:kms").a("kms_master_key_id", p["kms"])
    rule = Blk("rule").b(default)
    if p["kms"] is not None:
        rule.a("bucket_key_enabled", True)
    out.append(resource("aws_s3_bucket_server_side_encryption_configuration", n).a("bucket", Ref(n, "id")).b(rule))
    out.append(
        resource("aws_s3_bucket_ownership_controls", n)
        .a("bucket", Ref(n, "id"))
        .b(Blk("rule").a("object_ownership", "BucketOwnerEnforced"))
    )
    if p["versioning"]:
        out.append(
            resource("aws_s3_bucket_versioning", n)
            .a("bucket", Ref(n, "id"))
            .b(Blk("versioning_configuration").a("status", "Enabled"))
        )
    lc = Blk("rule").a("id", "tidy-up").a("status", "Enabled").b(Blk("filter"))
    lc.b(Blk("abort_incomplete_multipart_upload").a("days_after_initiation", 7))
    if p["versioning"] and p["expire_days"]:
        lc.b(Blk("noncurrent_version_expiration").a("noncurrent_days", p["expire_days"]))
    life = resource("aws_s3_bucket_lifecycle_configuration", n).a("bucket", Ref(n, "id")).b(lc)
    if p["versioning"]:
        life.a("depends_on", Raw(f"[aws_s3_bucket_versioning.{n}]"))
    out.append(life)
    return out


def _emit(r: Resource, by_name) -> list:
    p, n = r.props, r.name
    k = r.kind
    if k == "kms_key":
        return [
            resource("aws_kms_key", n)
            .a("description", p["description"])
            .a("enable_key_rotation", True)
            .a("deletion_window_in_days", 30)
            .a("policy", _policy(p["statements"]))
        ]
    if k == "bucket":
        return _bucket(r)
    if k == "bucket_policy":
        b = resource("aws_s3_bucket_policy", n).a("bucket", p["bucket"])
        b.a("policy", _policy(p["statements"]))
        b.a("depends_on", Raw(f"[aws_s3_bucket_public_access_block.{p['bucket'].res}]"))
        return [b]
    if k == "queue":
        b = resource("aws_sqs_queue", n).a("name", p["name"])
        b.a("message_retention_seconds", p["retention"]).a("visibility_timeout_seconds", p["visibility"])
        if p["kms"] is None:
            b.a("sqs_managed_sse_enabled", True)
        else:
            b.a("kms_master_key_id", p["kms"]).a("kms_data_key_reuse_period_seconds", 300)
        if p["dead_letter"] is not None:
            redrive = {"deadLetterTargetArn": p["dead_letter"], "maxReceiveCount": p["max_receive"]}
            b.a("redrive_policy", ("jsonencode", redrive))
        return [b]
    if k == "queue_policy":
        return [resource("aws_sqs_queue_policy", n).a("queue_url", p["queue"]).a("policy", _policy(p["statements"]))]
    if k == "table":
        b = resource("aws_dynamodb_table", n).a("name", p["name"]).a("billing_mode", "PAY_PER_REQUEST")
        b.a("hash_key", p["hash_key"])
        if p["range_key"]:
            b.a("range_key", p["range_key"])
        b.a("deletion_protection_enabled", p["deletion_protection"])
        b.b(Blk("attribute").a("name", p["hash_key"]).a("type", p["hash_type"]))
        if p["range_key"]:
            b.b(Blk("attribute").a("name", p["range_key"]).a("type", p["range_type"]))
        b.b(Blk("point_in_time_recovery").a("enabled", p["pitr"]))
        sse = Blk("server_side_encryption").a("enabled", True)
        if p["kms"] is not None:
            sse.a("kms_key_arn", p["kms"])
        b.b(sse)
        if p["ttl"]:
            b.b(Blk("ttl").a("attribute_name", p["ttl"]).a("enabled", True))
        return [b]
    if k == "oac":
        return [
            resource("aws_cloudfront_origin_access_control", n)
            .a("name", p["name"])
            .a("origin_access_control_origin_type", "s3")
            .a("signing_behavior", "always")
            .a("signing_protocol", "sigv4")
        ]
    if k == "cf_function":
        return [
            resource("aws_cloudfront_function", n)
            .a("name", p["name"])
            .a("runtime", "cloudfront-js-2.0")
            .a("comment", p["comment"])
            .a("publish", True)
            .a("code", ("heredoc", p["code"]))
        ]
    if k == "certificate":
        return _certificate(r)
    if k == "distribution":
        return _distribution(r)
    if k == "dns_alias":
        alias = Blk("alias").a("name", p["target"]).a("zone_id", CLOUDFRONT_ZONE).a("evaluate_target_health", False)
        return [
            resource("aws_route53_record", n)
            .a("zone_id", p["zone_id"])
            .a("name", p["name"])
            .a("type", p["rtype"])
            .b(alias)
        ]
    if k == "topic":
        return [resource("aws_sns_topic", n).a("name", p["name"]).a("kms_master_key_id", p["kms"])]
    if k == "topic_policy":
        return [resource("aws_sns_topic_policy", n).a("arn", p["topic"]).a("policy", _policy(p["statements"]))]
    if k == "subscription":
        sub = resource("aws_sns_topic_subscription", n).a("topic_arn", p["topic"]).a("protocol", "sqs")
        return [sub.a("endpoint", p["queue"]).a("raw_message_delivery", False)]
    if k == "log_group":
        b = resource("aws_cloudwatch_log_group", n).a("name", p["name"]).a("retention_in_days", p["days"])
        return [b.a("kms_key_id", p.get("kms"))]
    if k == "iam_role":
        role = resource("aws_iam_role", n).a("name", p["name"]).a("max_session_duration", 3600)
        role.a("assume_role_policy", _policy(p["trust"]))
        if not p["statements"]:
            return [role]
        pol = resource("aws_iam_role_policy", n).a("name", p["policy_name"]).a("role", Ref(n, "id"))
        return [role, pol.a("policy", _policy(p["statements"]))]
    if k == "oidc_provider":
        b = resource("aws_iam_openid_connect_provider", n).a("url", "https://" + p["host"])
        return [b.a("client_id_list", ["sts.amazonaws.com"]).a("thumbprint_list", [p["thumbprint"]])]
    if k == "lambda":
        return _lambda(r)
    if k == "http_api":
        return _http_api(r)
    if k == "budget":
        b = resource("aws_budgets_budget", n).a("name", p["name"]).a("budget_type", "COST")
        b.a("limit_amount", str(p["limit"])).a("limit_unit", "USD").a("time_unit", "MONTHLY")
        for kind, pct in (("ACTUAL", 80), ("FORECASTED", 100)):
            note = Blk("notification").a("comparison_operator", "GREATER_THAN").a("threshold", pct)
            note.a("threshold_type", "PERCENTAGE").a("notification_type", kind)
            b.b(note.a("subscriber_email_addresses", [p["email"]]))
        return [b]
    out = _network(r) or _services(r)
    if out is not None:
        return out
    raise SpecError(f"internal: no Terraform emitter for {k}")


def tags(name) -> dict:
    return {"Name": name}


def _depends(names) -> Raw:
    return Raw("[" + ", ".join(names) + "]")


def _network(r: Resource):
    p, n, k = r.props, r.name, r.kind
    if k == "vpc":
        b = resource("aws_vpc", n).a("cidr_block", p["cidr"]).a("enable_dns_support", True)
        return [b.a("enable_dns_hostnames", True).a("tags", tags(p["name"]))]
    if k == "subnet":
        b = resource("aws_subnet", n).a("vpc_id", p["vpc"]).a("cidr_block", p["cidr"]).a("availability_zone", p["az"])
        return [b.a("map_public_ip_on_launch", False).a("tags", tags(p["name"]))]
    if k == "route_table":
        return [resource("aws_route_table", n).a("vpc_id", p["vpc"]).a("tags", tags(p["name"]))]
    if k == "rt_assoc":
        return [resource("aws_route_table_association", n).a("subnet_id", p["subnet"]).a("route_table_id", p["rt"])]
    if k == "igw":
        return [resource("aws_internet_gateway", n).a("vpc_id", p["vpc"]).a("tags", tags(p["name"]))]
    if k in ("eip", "nat"):
        wait = _depends([f"aws_internet_gateway.{p['after'].res}"])
        if k == "eip":
            return [resource("aws_eip", n).a("domain", "vpc").a("tags", tags(p["name"])).a("depends_on", wait)]
        b = resource("aws_nat_gateway", n).a("allocation_id", p["eip"]).a("subnet_id", p["subnet"])
        return [b.a("tags", tags(p["name"])).a("depends_on", wait)]
    if k == "route":
        b = resource("aws_route", n).a("route_table_id", p["rt"]).a("destination_cidr_block", p["dest"])
        return [b.a("gateway_id" if p["via"] == "igw" else "nat_gateway_id", p["target"])]
    if k == "vpc_endpoint":
        b = resource("aws_vpc_endpoint", n).a("vpc_id", p["vpc"]).a("service_name", p["service"])
        return [b.a("vpc_endpoint_type", "Gateway").a("route_table_ids", p["rts"])]
    if k == "default_sg":
        return [
            resource("aws_default_security_group", n).a("vpc_id", p["vpc"])
        ]  # no rules: this empties the default group
    if k == "flow_log":
        b = resource("aws_flow_log", n).a("vpc_id", p["vpc"]).a("traffic_type", "ALL")
        b.a("log_destination_type", "cloud-watch-logs").a("log_destination", Ref(p["log_group"].res, "arn"))
        return [b.a("iam_role_arn", p["role"]).a("max_aggregation_interval", 600)]
    return None


def _services(r: Resource):
    p, n, k = r.props, r.name, r.kind
    if k == "security_group":
        b = resource("aws_security_group", n).a("name", p["name"]).a("description", p["description"])
        b.a("vpc_id", p["vpc"])
        for x in p["ingress"]:
            blk = (
                Blk("ingress")
                .a("description", "from the client group")
                .a("from_port", x["port"])
                .a("to_port", x["port"])
            )
            b.b(blk.a("protocol", "tcp").a("security_groups", [x["source"]]))
        for x in p["egress"]:
            blk = Blk("egress").a("description", "outbound").a("from_port", x["port"]).a("to_port", x["port"])
            b.b(blk.a("protocol", "tcp").a("cidr_blocks", [x["cidr"]]))
        return [b]
    if k == "db_subnet_group":
        return [resource("aws_db_subnet_group", n).a("name", p["name"]).a("subnet_ids", p["subnets"])]
    if k == "db_param_group":
        b = resource("aws_db_parameter_group", n).a("name", p["name"]).a("family", p["family"])
        for key, value in p["params"].items():
            b.b(Blk("parameter").a("name", key).a("value", value).a("apply_method", "immediate"))
        return [b]
    if k == "db_instance":
        b = resource("aws_db_instance", n).a("identifier", p["name"]).a("engine", "postgres")
        b.a("engine_version", p["engine_version"]).a("instance_class", p["instance_class"])
        b.a("allocated_storage", p["storage_gb"]).a("storage_type", "gp3").a("storage_encrypted", True)
        b.a("kms_key_id", p["kms"]).a("db_name", p["db_name"]).a("username", "dbadmin")
        b.a("manage_master_user_password", True).a("db_subnet_group_name", p["subnet_group"])
        b.a("vpc_security_group_ids", [p["sg"]]).a("parameter_group_name", p["param_group"])
        b.a("publicly_accessible", False).a("backup_retention_period", p["backup_days"]).a("multi_az", p["multi_az"])
        b.a("deletion_protection", True).a("skip_final_snapshot", False).a(
            "final_snapshot_identifier", f"{p['name']}-final"
        )
        b.a("copy_tags_to_snapshot", True).a("auto_minor_version_upgrade", True)
        return [b.a("iam_database_authentication_enabled", True)]
    if k == "ecs_cluster":
        return [resource("aws_ecs_cluster", n).a("name", p["name"])]
    if k == "task_def":
        b = resource("aws_ecs_task_definition", n).a("family", p["family"]).a("cpu", str(p["cpu"]))
        b.a("memory", str(p["memory"])).a("network_mode", "awsvpc").a("requires_compatibilities", ["FARGATE"])
        b.a("execution_role_arn", p["exec_role"]).a("task_role_arn", p["task_role"])
        b.a("container_definitions", ("jsonencode", [camel_keys(container_def(p))]))
        return [b.a("depends_on", _depends([f"aws_cloudwatch_log_group.{x.res}" for x in p["after"]]))]
    if k == "ecs_service":
        b = resource("aws_ecs_service", n).a("name", p["name"]).a("cluster", p["cluster"])
        b.a("task_definition", p["task_def"]).a("desired_count", p["count"]).a("launch_type", "FARGATE")
        b.a("enable_execute_command", False)
        b.b(Blk("deployment_circuit_breaker").a("enable", True).a("rollback", True))
        net = Blk("network_configuration").a("subnets", p["subnets"]).a("security_groups", [p["sg"]])
        b.b(net.a("assign_public_ip", p["public_ip"]))
        return [b.a("depends_on", _depends([f"aws_cloudwatch_log_group.{x.res}" for x in p["after"]]))]
    if k == "trail":
        b = resource("aws_cloudtrail", n).a("name", p["name"]).a("s3_bucket_name", p["bucket"])
        b.a("is_multi_region_trail", p["multi_region"]).a("include_global_service_events", True)
        b.a("enable_log_file_validation", True).a("kms_key_id", p["kms"])
        if p["data_buckets"]:
            sel = Blk("event_selector").a("read_write_type", "All").a("include_management_events", True)
            sel.b(Blk("data_resource").a("type", "AWS::S3::Object").a("values", [x + "/" for x in p["data_buckets"]]))
            b.b(sel)
        return [b.a("depends_on", _depends([f"aws_s3_bucket_policy.{x.res}" for x in p["after"]]))]
    return None


def _lambda(r: Resource) -> list:
    p, n = r.props, r.name
    code = p["code"]
    b = resource("aws_lambda_function", n).a("function_name", p["name"]).a("role", p["role"])
    b.a("runtime", p["runtime"]).a("handler", p["handler"]).a("memory_size", p["memory"]).a("timeout", p["timeout"])
    out = []
    if "stub" in code:
        fname, text = code["stub"]
        arc = Blk("data", q("archive_file"), q(n)).a("type", "zip")
        arc.a("output_path", Raw('"${path.module}/' + p["name"] + '-stub.zip"'))
        arc.b(Blk("source").a("filename", fname).a("content", ("heredoc", text)))
        out.append(arc)
        b.a("filename", Raw(f"data.archive_file.{n}.output_path"))
        b.a("source_code_hash", Raw(f"data.archive_file.{n}.output_base64sha256"))
    else:
        b.a("s3_bucket", code["bucket"]).a("s3_key", code["key"])
    b.a("depends_on", Raw(f"[aws_cloudwatch_log_group.{p['log_group']}]"))
    return out + [b]


def _http_api(r: Resource) -> list:
    p, n = r.props, r.name
    api = resource("aws_apigatewayv2_api", n).a("name", p["name"]).a("protocol_type", "HTTP")
    api_id = Raw(f"aws_apigatewayv2_api.{n}.id")
    integ = resource("aws_apigatewayv2_integration", n).a("api_id", api_id).a("integration_type", "AWS_PROXY")
    integ.a("integration_uri", p["lambda"]).a("payload_format_version", "2.0")
    route = resource("aws_apigatewayv2_route", n).a("api_id", api_id).a("route_key", "$default")
    route.a("target", Raw(f'"integrations/${{aws_apigatewayv2_integration.{n}.id}}"'))
    route.a("authorization_type", p["auth"])
    stage = resource("aws_apigatewayv2_stage", n).a("api_id", api_id).a("name", "$default").a("auto_deploy", True)
    stage.b(Blk("default_route_settings").a("throttling_burst_limit", p["burst"]).a("throttling_rate_limit", p["rate"]))
    stage.b(Blk("access_log_settings").a("destination_arn", p["access_log"]).a("format", p["access_format"]))
    perm = resource("aws_lambda_permission", n).a("statement_id", "AllowHttpApiInvoke")
    perm.a("action", "lambda:InvokeFunction").a("function_name", p["lambda"]).a("principal", "apigateway.amazonaws.com")
    perm.a("source_arn", Join((Ref(n, "execution_arn"), "/*")))
    return [api, integ, route, stage, perm]


def _certificate(r: Resource) -> list:
    p, n = r.props, r.name
    cert = resource("aws_acm_certificate", n).a("provider", Raw("aws.us_east_1")).a("domain_name", p["domain"])
    if p["alternates"]:
        cert.a("subject_alternative_names", p["alternates"])
    cert.a("validation_method", "DNS").b(Blk("lifecycle").a("create_before_destroy", True))
    options = f"aws_acm_certificate.{n}.domain_validation_options"
    rec = resource("aws_route53_record", f"{n}_validation")
    rec.a(
        "for_each",
        Raw(
            f"{{\n    for o in {options} : o.domain_name => {{\n      name   = o.resource_record_name\n"
            f"      record = o.resource_record_value\n      type   = o.resource_record_type\n    }}\n  }}"
        ),
    )
    rec.a("allow_overwrite", True).a("zone_id", p["zone_id"]).a("name", Raw("each.value.name"))
    rec.a("records", Raw("[each.value.record]")).a("ttl", 60).a("type", Raw("each.value.type"))
    done = resource("aws_acm_certificate_validation", n).a("provider", Raw("aws.us_east_1"))
    done.a("certificate_arn", Raw(f"aws_acm_certificate.{n}.arn"))
    done.a("validation_record_fqdns", Raw(f"[for r in aws_route53_record.{n}_validation : r.fqdn]"))
    return [cert, rec, done]


def _distribution(r: Resource) -> list:
    p, n = r.props, r.name
    b = resource("aws_cloudfront_distribution", n).a("comment", p["comment"]).a("enabled", True)
    b.a("aliases", p["aliases"]).a("default_root_object", "index.html").a("http_version", "http2and3")
    b.a("is_ipv6_enabled", True).a("price_class", p["price_class"])
    b.b(Blk("origin").a("origin_id", "site").a("domain_name", p["origin"]).a("origin_access_control_id", p["oac"]))
    d = Blk("default_cache_behavior").a("target_origin_id", "site")
    d.a("viewer_protocol_policy", "redirect-to-https").a("allowed_methods", ["GET", "HEAD"])
    d.a("cached_methods", ["GET", "HEAD"]).a("compress", True).a("cache_policy_id", CACHING_OPTIMIZED)
    for event, fn in p["functions"]:
        d.b(Blk("function_association").a("event_type", event).a("function_arn", fn))
    b.b(d)
    if p["error_page"]:
        for code in (403, 404):
            b.b(
                Blk("custom_error_response")
                .a("error_code", code)
                .a("response_code", 404)
                .a("response_page_path", "/404.html")
                .a("error_caching_min_ttl", 60)
            )
    b.b(Blk("restrictions").b(Blk("geo_restriction").a("restriction_type", "none")))
    b.b(
        Blk("viewer_certificate")
        .a("acm_certificate_arn", p["cert"])
        .a("ssl_support_method", "sni-only")
        .a("minimum_protocol_version", "TLSv1.2_2021")
    )
    return [b]


def emit_terraform(plan, header: str) -> str:
    by_name = {r.name: r for r in plan.resources}
    cx = Ctx(by_name)
    blocks = []
    for r in plan.resources:
        blocks.extend(_emit(r, by_name))
    body = "\n".join(b.text(cx) for b in blocks)
    head = Blk("terraform").a("required_version", ">= 1.5")
    providers = Blk("required_providers").a("aws", {"source": "hashicorp/aws", "version": ">= 5.0, < 7.0"})
    if any(r.kind == "lambda" and "stub" in r.props["code"] for r in plan.resources):
        providers.a("archive", {"source": "hashicorp/archive", "version": ">= 2.4, < 3.0"})
    head.b(providers)
    parts = [head.text(cx)]
    if plan.us_east_1:
        parts.append(Blk("provider", q("aws")).a("alias", "us_east_1").a("region", "us-east-1").text(cx))
    if cx.uses_account:
        parts.append(Blk("data", q("aws_caller_identity"), q("current")).text(cx))
    if cx.uses_region:
        parts.append(Blk("data", q("aws_region"), q("current")).text(cx))
    if cx.uses_azs:
        parts.append(Blk("data", q("aws_availability_zones"), q("available")).a("state", "available").text(cx))
    return header + "\n" + "\n".join(parts) + "\n" + body
