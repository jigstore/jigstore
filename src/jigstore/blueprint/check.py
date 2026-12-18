"""Structural checks on blueprint output, in plain Python with no dependencies.

These are not a replacement for `terraform validate` or `cfn-lint` (CI runs those). They catch
the mistakes a generator can make by itself: broken quotes or braces, a reference to a resource
that is not there, a bucket without a public access block, a policy with a wildcard.

    check_cfn(template_dict)      raises AssertionError with the reason
    check_hcl(text)               the same for Terraform text
    parse_yaml(text)              reads the block YAML this package writes (nothing else)
"""

from __future__ import annotations

import json
import re

CFN_TYPES = frozenset(
    """AWS::KMS::Key AWS::S3::Bucket AWS::S3::BucketPolicy AWS::SQS::Queue AWS::SQS::QueuePolicy
    AWS::DynamoDB::Table AWS::CloudFront::OriginAccessControl AWS::CloudFront::Function
    AWS::CertificateManager::Certificate AWS::CloudFront::Distribution AWS::Route53::RecordSet
    AWS::SNS::Topic AWS::SNS::TopicPolicy AWS::SNS::Subscription AWS::Logs::LogGroup AWS::IAM::Role
    AWS::IAM::OIDCProvider AWS::Lambda::Function AWS::Lambda::Permission AWS::ApiGatewayV2::Api
    AWS::ApiGatewayV2::Integration AWS::ApiGatewayV2::Route AWS::ApiGatewayV2::Stage AWS::Budgets::Budget
    AWS::EC2::VPC AWS::EC2::Subnet AWS::EC2::RouteTable AWS::EC2::SubnetRouteTableAssociation
    AWS::EC2::InternetGateway AWS::EC2::VPCGatewayAttachment AWS::EC2::EIP AWS::EC2::NatGateway
    AWS::EC2::Route AWS::EC2::VPCEndpoint AWS::EC2::FlowLog AWS::EC2::SecurityGroup
    AWS::RDS::DBSubnetGroup AWS::RDS::DBParameterGroup AWS::RDS::DBInstance AWS::ECS::Cluster
    AWS::ECS::TaskDefinition AWS::ECS::Service AWS::CloudTrail::Trail""".split()
)
PSEUDO = {"AWS::AccountId", "AWS::Region", "AWS::StackName"}


ECR_LOGIN = ["ecr:GetAuthorizationToken"]  # the one action AWS gives no resource ARN, so Resource * is allowed


def _need(ok, msg):
    if not ok:
        raise AssertionError(msg)


# ---------------------------------------------------------------- YAML subset

_KEY = re.compile(r'^(?:"((?:[^"\\]|\\.)*)"|([A-Za-z0-9]+)):(?: (.*))?$')


def _scalar(s: str):
    s = s.strip()
    if s in ("true", "false"):
        return s == "true"
    if s[:1] in '"[{':
        return json.loads(s)
    return int(s)


def parse_yaml(text: str):
    raw = [ln for ln in text.split("\n")]
    pos = 0

    def ind(ln):
        return len(ln) - len(ln.lstrip(" "))

    def skip():
        nonlocal pos
        while pos < len(raw) and (not raw[pos].strip() or raw[pos].lstrip().startswith("#") and ind(raw[pos]) == 0):
            pos += 1

    def node(level):
        skip()
        _need(pos < len(raw), "yaml: ended early")
        return seq(level) if raw[pos].lstrip().startswith("- ") and ind(raw[pos]) == level else mapping(level)

    def seq(level):
        nonlocal pos
        out = []
        while True:
            skip()
            if pos >= len(raw) or ind(raw[pos]) != level or not raw[pos].lstrip().startswith("- "):
                return out
            body = raw[pos][level + 2 :]
            if _KEY.match(body) and not body.startswith(("[", "{")):
                raw[pos] = " " * (level + 2) + body
                out.append(mapping(level + 2))
            else:
                out.append(_scalar(body))
                pos += 1

    def mapping(level):
        nonlocal pos
        out = {}
        while True:
            skip()
            if pos >= len(raw) or ind(raw[pos]) != level:
                return out
            m = _KEY.match(raw[pos][level:])
            _need(m, f"yaml: cannot read line {pos + 1}: {raw[pos]!r}")
            key = json.loads(f'"{m.group(1)}"') if m.group(1) is not None else m.group(2)
            rest = m.group(3)
            pos += 1
            if rest is None:
                skip()
                out[key] = node(ind(raw[pos]))
            elif rest in ("|", "|-"):
                lines = []
                while pos < len(raw) and (not raw[pos].strip() or ind(raw[pos]) > level):
                    lines.append(raw[pos][level + 2 :] if raw[pos].strip() else "")
                    pos += 1
                out[key] = "\n".join(lines).rstrip("\n") + ("\n" if rest == "|" else "")
            else:
                out[key] = _scalar(rest)

    skip()
    return node(0)


# ---------------------------------------------------------------- CloudFormation


def _intrinsics(v, found):
    if isinstance(v, dict):
        if set(v) == {"Ref"}:
            found.append(("Ref", v["Ref"]))
        elif set(v) == {"Fn::GetAtt"}:
            found.append(("GetAtt", v["Fn::GetAtt"][0]))
        for x in v.values():
            _intrinsics(x, found)
    elif isinstance(v, list):
        for x in v:
            _intrinsics(x, found)


def _statements(props):
    docs = [props.get("PolicyDocument") or props.get("KeyPolicy") or {}]
    docs += [props["AssumeRolePolicyDocument"]] if "AssumeRolePolicyDocument" in props else []
    docs += [x["PolicyDocument"] for x in props.get("Policies", [])]
    return [st for d in docs for st in d.get("Statement", [])]


def check_cfn(t: dict) -> None:
    _need(json.loads(json.dumps(t)) == t, "template is not plain JSON data")
    res = t["Resources"]
    for lid, r in res.items():
        _need(re.fullmatch(r"[A-Za-z0-9]+", lid), f"logical ID {lid!r} must be alphanumeric")
        _need(r["Type"] in CFN_TYPES, f"{lid}: type {r['Type']} is not one this jig writes")
    found = []
    _intrinsics(res, found)
    for kind, target in found:
        _need(target in res or (kind == "Ref" and target in PSEUDO), f"{kind} to missing {target}")
    tls_for = set()
    for lid, r in res.items():
        p = r["Properties"]
        for st in _statements(p):
            acts = st["Action"] if isinstance(st["Action"], list) else [st["Action"]]
            rsrc = st.get("Resource", [])
            rsrc = rsrc if isinstance(rsrc, list) else [rsrc]
            _need("*" not in acts, f"{lid}: Action *")
            if r["Type"] != "AWS::KMS::Key":
                _need("*" not in rsrc or acts == ECR_LOGIN, f"{lid}: Resource *")
                _need(st.get("Principal") != "*" or st["Effect"] == "Deny", f"{lid}: Allow for everyone")
                _need(all(not a.endswith(":*") for a in acts) or st["Effect"] == "Deny", f"{lid}: service wildcard")
            if st["Effect"] == "Deny" and st.get("Condition") == {"Bool": {"aws:SecureTransport": "false"}}:
                for key in ("Bucket", "Queues", "Topics"):
                    for ref in [p[key]] if key in p and not isinstance(p[key], list) else p.get(key, []):
                        tls_for.add(ref["Ref"])
        if r["Type"] == "AWS::S3::Bucket":
            pab = p["PublicAccessBlockConfiguration"]
            _need(len(pab) == 4 and all(v is True for v in pab.values()), f"{lid}: public access not fully blocked")
            _need("BucketEncryption" in p, f"{lid}: no encryption")
        if r["Type"] == "AWS::SQS::Queue":
            _need(p.get("SqsManagedSseEnabled") or "KmsMasterKeyId" in p, f"{lid}: no encryption")
        if r["Type"] == "AWS::SNS::Topic":
            _need(p.get("KmsMasterKeyId"), f"{lid}: no encryption")
        if r["Type"] == "AWS::Lambda::Function":
            _need(r.get("DependsOn"), f"{lid}: no log group dependency")
        if r["Type"] == "AWS::IAM::Role":
            for st in _statements(p):
                if st["Effect"] == "Allow" and "Federated" in st.get("Principal", {}):
                    cond = st["Condition"]["StringEquals"]
                    sub = [v for k, v in cond.items() if k.endswith(":sub")]
                    _need(len(sub) == 1 and isinstance(sub[0], str) and "*" not in sub[0], f"{lid}: trust not pinned")
        if r["Type"] == "AWS::DynamoDB::Table":
            _need(p["SSESpecification"]["SSEEnabled"] is True, f"{lid}: no encryption")
        _check_network(lid, r, p)
    for lid, r in res.items():
        if r["Type"] in ("AWS::S3::Bucket", "AWS::SQS::Queue", "AWS::SNS::Topic"):
            _need(lid in tls_for, f"{lid}: no TLS-only policy")
        for dep in [r.get("DependsOn")] if isinstance(r.get("DependsOn"), str) else r.get("DependsOn", []):
            _need(dep in res, f"{lid}: DependsOn missing {dep}")


def _check_network(lid, r, p):
    """VPC, database, ECS and trail properties that must never be loosened."""
    kind = r["Type"]
    if kind == "AWS::EC2::Subnet":
        _need(p["MapPublicIpOnLaunch"] is False, f"{lid}: subnet hands out public IPs")
    if kind == "AWS::EC2::SecurityGroup":
        _need(
            all("CidrIp" not in x and "CidrIpv6" not in x for x in p.get("SecurityGroupIngress", [])),
            f"{lid}: ingress from a CIDR",
        )
    if kind == "AWS::RDS::DBInstance":
        _need(p["StorageEncrypted"] is True and p["PubliclyAccessible"] is False, f"{lid}: database is open or plain")
        _need(p["ManageMasterUserPassword"] is True and "MasterUserPassword" not in p, f"{lid}: password handling")
        _need(
            p["DeletionProtection"] is True and p["BackupRetentionPeriod"] >= 1,
            f"{lid}: no deletion protection or backups",
        )
    if kind == "AWS::CloudTrail::Trail":
        _need(p["EnableLogFileValidation"] is True and p["IsLogging"] is True, f"{lid}: trail is not validating")
    if kind == "AWS::ECS::Service":
        net = p["NetworkConfiguration"]["AwsvpcConfiguration"]
        _need(net["AssignPublicIp"] in ("ENABLED", "DISABLED") and p["LaunchType"] == "FARGATE", f"{lid}: network")


# ---------------------------------------------------------------- HCL

_HEREDOC = re.compile(r"<<-?(\w+)\n.*?\n[ \t]*\1\n", re.S)
_DECL = re.compile(r'^resource "(\w+)" "(\w+)" \{', re.M)
_REF = re.compile(r"(?<![\w.])(aws_[a-z0-9_]+)\.([a-z][a-z0-9_]*)\.([a-z_]+)")


def strip_hcl(text: str) -> str:
    text = _HEREDOC.sub('"heredoc"\n', text)
    return "\n".join(ln for ln in text.split("\n") if not ln.lstrip().startswith("#"))


def check_hcl(text: str) -> None:
    code = strip_hcl(text)
    stack, in_str, i = [], False, 0
    pairs = {")": "(", "]": "[", "}": "{"}
    while i < len(code):
        c = code[i]
        if in_str:
            if c == "\\":
                i += 1
            elif c == '"':
                in_str = False
            elif c == "\n":
                raise AssertionError("string runs past the end of the line")
        elif c == '"':
            in_str = True
        elif c in "([{":
            stack.append(c)
        elif c in ")]}":
            _need(stack and stack.pop() == pairs[c], f"unbalanced {c}")
        i += 1
    _need(not in_str and not stack, "unclosed string or bracket")
    decls = _DECL.findall(code)
    _need(len(decls) == len(set(decls)), "duplicate resource address")
    declared = set(decls)
    for rtype, name, _attr in _REF.findall(code):
        _need((rtype, name) in declared, f"reference to missing {rtype}.{name}")
    for rtype, name in decls:
        if rtype == "aws_s3_bucket":
            body = _block(code, "aws_s3_bucket_public_access_block", name)
            for key in ("block_public_acls", "block_public_policy", "ignore_public_acls", "restrict_public_buckets"):
                _need(re.search(rf"{key}\s*=\s*true", body), f"{name}: {key} is not true")
            _need(("aws_s3_bucket_server_side_encryption_configuration", name) in declared, f"{name}: no encryption")
            _need(
                "aws:SecureTransport" in _block(code, "aws_s3_bucket_policy", _policy_for(code, name)),
                f"{name}: no TLS-only policy",
            )
        if rtype == "aws_sqs_queue":
            body = _block(code, "aws_sqs_queue", name)
            _need("sqs_managed_sse_enabled" in body or "kms_master_key_id" in body, f"{name}: no encryption")
            policies = [n for t, n in decls if t == "aws_sqs_queue_policy"]
            ok = any(f"aws_sqs_queue.{name}.id" in _block(code, "aws_sqs_queue_policy", n) for n in policies)
            _need(ok, f"{name}: no TLS-only policy")
        if rtype == "aws_dynamodb_table":
            _need("server_side_encryption" in _block(code, rtype, name), f"{name}: no encryption")
        body = _block(code, rtype, name)
        if rtype == "aws_subnet":
            _need(re.search(r"map_public_ip_on_launch\s*=\s*false", body), f"{name}: subnet hands out public IPs")
        if rtype == "aws_security_group":
            _need(not re.search(r"ingress \{[^}]*cidr_blocks", body), f"{name}: ingress from a CIDR")
        if rtype == "aws_db_instance":
            for key, want in (
                ("storage_encrypted", "true"),
                ("publicly_accessible", "false"),
                ("manage_master_user_password", "true"),
                ("deletion_protection", "true"),
            ):
                _need(re.search(rf"\b{key}\s*=\s*{want}", body), f"{name}: {key} is not {want}")
            _need(not re.search(r"\bpassword\s*=", body), f"{name}: a password is written in the text")
        if rtype == "aws_cloudtrail":
            _need(re.search(r"enable_log_file_validation\s*=\s*true", body), f"{name}: no log file validation")
    for m in re.finditer(r'\b(Action|Resource)\s*=\s*(\[[^\]]*\]|"[^"]*")', code):
        if re.search(r'"\*"', m.group(2)) and _enclosing_type(code, m.start()) != "aws_kms_key":
            if not _is_ecr_login(code, m.start()):
                raise AssertionError("wildcard in a policy outside a KMS key")


def _is_ecr_login(code: str, pos: int) -> bool:
    """True when the statement around `pos` allows only ecr:GetAuthorizationToken."""
    text = code[code.rfind("{", 0, pos) : code.find("}", pos)]
    return re.findall(r'"[a-z0-9-]+:[A-Za-z*]+"', text) == ['"ecr:GetAuthorizationToken"']


def _policy_for(code: str, bucket: str) -> str:
    for m in re.finditer(r'^resource "aws_s3_bucket_policy" "(\w+)" \{', code, re.M):
        if f"aws_s3_bucket.{bucket}.id" in _block(code, "aws_s3_bucket_policy", m.group(1)):
            return m.group(1)
    raise AssertionError(f"{bucket}: no bucket policy")


def _block(code: str, rtype: str, name: str) -> str:
    m = re.search(rf'^resource "{rtype}" "{name}" \{{\n(.*?)^\}}\n', code, re.S | re.M)
    _need(m, f"missing {rtype}.{name}")
    return m.group(1)


def _enclosing_type(code: str, pos: int) -> str:
    starts = [m for m in re.finditer(r'^resource "(\w+)"', code[:pos], re.M)]
    return starts[-1].group(1) if starts else ""


# ---------------------------------------------------------------- CDK (TypeScript)

_IMPORT = re.compile(r"^import \* as (\w+) from '([^']+)';$", re.M)


def _ts_code(text: str) -> str:
    """The text with comment lines dropped and string contents blanked, so brackets can be counted."""
    return "\n".join(ln for ln in text.split("\n") if not ln.lstrip().startswith("//"))


def check_cdk(text: str) -> None:
    code = _ts_code(text)
    stack, mode, i = [], [], 0  # mode: stack of "'" or "`" while inside a string
    pairs = {")": "(", "]": "[", "}": "{"}
    while i < len(code):
        c = code[i]
        if mode and mode[-1] in "'`":
            q = mode[-1]
            if c == "\\":
                i += 1
            elif c == q:
                mode.pop()
            elif q == "`" and code.startswith("${", i):
                stack.append("${")
                mode.append("code")
                i += 1
            elif c == "\n" and q == "'":
                raise AssertionError("string runs past the end of the line")
        elif c in "'`":
            mode.append(c)
        elif c in "([{":
            stack.append(c)
        elif c in ")]}":
            top = stack.pop() if stack else None
            if c == "}" and top == "${":
                mode.pop()
            else:
                _need(top == pairs[c], f"unbalanced {c}")
        i += 1
    _need(not mode and not stack, "unclosed string or bracket")
    imports = dict(_IMPORT.findall(code))
    _need("cdk" in imports and "import { Construct } from 'constructs';" in code, "missing cdk or constructs import")
    for alias in set(re.findall(r"(?<![\w'./:-])([a-z][a-z0-9]*)\.[A-Za-z]", re.sub(r"'[^'\n]*'", "''", code))):
        if alias in ("cdk", "this", "props", "zone") or alias not in _CDK_ALIASES:
            continue
        _need(alias in imports, f"{alias} is used but not imported")
    for m in re.finditer(r"new s3\.Bucket\(", code):
        body = _call(code, m.end())
        _need("blockPublicAccess: s3.BlockPublicAccess.BLOCK_ALL" in body, "a Bucket lacks BLOCK_ALL")
        _need("enforceSSL: true" in body, "a Bucket lacks enforceSSL")
        _need("encryption:" in body, "a Bucket lacks encryption")
    for m in re.finditer(r"new (?:sqs\.Queue|sns\.Topic)\(", code):
        _need("enforceSSL: true" in _call(code, m.end()), "a Queue or Topic lacks enforceSSL")
    # the key policy of a KMS key and the ECR login statement may use Resource *
    keys = set(re.findall(r"const (\w+) = new kms\.Key\(", code))
    wild = code
    for m in list(re.finditer(r"(\w+)\.addToResourcePolicy\(|new iam\.PolicyStatement\(", code))[::-1]:
        body = _call(code, m.end())
        if (m.group(1) in keys) or re.search(r"actions: \['ecr:GetAuthorizationToken'\]", body):
            wild = wild.replace(body, "")
    for m in re.finditer(r"new rds\.CfnDBInstance\(", code):
        body = _call(code, m.end())
        for want in (
            "publiclyAccessible: false",
            "storageEncrypted: true",
            "manageMasterUserPassword: true",
            "deletionProtection: true",
        ):
            _need(want in body, f"a database lacks {want}")
        _need("masterUserPassword" not in body, "a database writes a password")
    for m in re.finditer(r"new cloudtrail\.CfnTrail\(", code):
        _need("enableLogFileValidation: true" in _call(code, m.end()), "a trail lacks log file validation")
    for m in re.finditer(r"\b(actions|resources)\s*:\s*\[([^\]]*)\]", wild):
        _need(not re.search(r"'\*'", m.group(2)), f"wildcard in {m.group(1)}")
        if m.group(1) == "actions":
            _need(not re.search(r":\*'", m.group(2)), "service wildcard in actions")


_CDK_ALIASES = frozenset(
    "acm apigwv2 authorizers integrations budgets cloudfront origins dynamodb iam kms lambda logs".split()
    + "route53 targets s3 sns subs sqs ec2 ecs rds cloudtrail".split()
)


def _call(code: str, start: int) -> str:
    """The text of a call from just after its `(` up to the matching `)`."""
    depth, i = 1, start
    while i < len(code) and depth:
        depth += {"(": 1, ")": -1}.get(code[i], 0)
        i += 1
    return code[start : i - 1]


# ---------------------------------------------------------------- Bicep, azurerm and google

_BICEP_RES = re.compile(r"^resource (\w+) '([^']+)' = \{\n(.*?)^\}\n", re.S | re.M)
_BICEP_TYPES = frozenset(
    """Microsoft.Storage/storageAccounts@2023-05-01 Microsoft.Storage/storageAccounts/blobServices@2023-05-01
    Microsoft.Storage/storageAccounts/blobServices/containers@2023-05-01
    Microsoft.Storage/storageAccounts/managementPolicies@2023-05-01
    Microsoft.ServiceBus/namespaces@2024-01-01 Microsoft.ServiceBus/namespaces/queues@2024-01-01""".split()
)


def check_bicep(text: str) -> None:
    """Balanced brackets and quotes, known resource types, parents that exist, and the security settings."""
    code = "\n".join(ln for ln in text.split("\n") if not ln.lstrip().startswith("//"))
    stack, in_str = [], False
    pairs = {")": "(", "]": "[", "}": "{"}
    for c in code:
        if in_str:
            if c == "'":
                in_str = False
            elif c == "\n":
                raise AssertionError("string runs past the end of the line")
        elif c == "'":
            in_str = True
        elif c in "([{":
            stack.append(c)
        elif c in ")]}":
            _need(stack and stack.pop() == pairs[c], f"unbalanced {c}")
    _need(not in_str and not stack, "unclosed string or bracket")
    found = _BICEP_RES.findall(code)
    syms = [s for s, _, _ in found]
    _need(found and len(syms) == len(set(syms)), "no resources or duplicate symbol")
    for sym, rtype, body in found:
        _need(rtype in _BICEP_TYPES, f"{sym}: unknown type {rtype}")
        for parent in re.findall(r"^  parent: (\w+)$", body, re.M):
            _need(parent in syms, f"{sym}: parent {parent} is missing")
        if rtype.startswith("Microsoft.Storage/storageAccounts@"):
            for line in (
                "supportsHttpsTrafficOnly: true",
                "minimumTlsVersion: 'TLS1_2'",
                "allowBlobPublicAccess: false",
                "allowSharedKeyAccess: false",
            ):
                _need(line in body, f"{sym}: missing {line}")
        if rtype.endswith("/containers@2023-05-01"):
            _need("publicAccess: 'None'" in body, f"{sym}: container is not private")
        if rtype.startswith("Microsoft.ServiceBus/namespaces@"):
            _need("minimumTlsVersion: '1.2'" in body and "disableLocalAuth: true" in body, f"{sym}: namespace is loose")
        if rtype.endswith("/queues@2024-01-01"):
            _need("deadLetteringOnMessageExpiration: true" in body, f"{sym}: no dead lettering")


_CLOUD_REF = re.compile(r"(?<![\w.])((?:azurerm|google)_[a-z0-9_]+)\.([a-z][a-z0-9_]*)\.([a-z_]+)")


def check_cloud_hcl(text: str) -> None:
    """The azurerm and google equivalent of check_hcl."""
    check_hcl(text)  # brackets, strings, duplicate addresses
    code = strip_hcl(text)
    declared = set(_DECL.findall(code))
    for rtype, name, _ in _CLOUD_REF.findall(code):
        _need((rtype, name) in declared, f"reference to missing {rtype}.{name}")
    need = {
        "azurerm_storage_account": (
            r"https_traffic_only_enabled\s*=\s*true",
            r'min_tls_version\s*=\s*"TLS1_2"',
            r"allow_nested_items_to_be_public\s*=\s*false",
            r"shared_access_key_enabled\s*=\s*false",
        ),
        "azurerm_storage_container": (r'container_access_type\s*=\s*"private"',),
        "azurerm_servicebus_namespace": (r'minimum_tls_version\s*=\s*"1.2"', r"local_auth_enabled\s*=\s*false"),
        "azurerm_servicebus_queue": (r"dead_lettering_on_message_expiration\s*=\s*true",),
        "google_storage_bucket": (
            r"uniform_bucket_level_access\s*=\s*true",
            r'public_access_prevention\s*=\s*"enforced"',
        ),
        "google_pubsub_subscription": (),
    }
    for rtype, name in declared:
        for rx in need.get(rtype, ()):
            _need(re.search(rx, _block(code, rtype, name)), f"{rtype}.{name}: missing {rx}")
    for rtype, name in declared:
        if rtype == "azurerm_storage_account":
            _need(("azurerm_storage_container", name) in declared, f"{name}: no container")
        if rtype == "google_pubsub_subscription" and not name.endswith("dlq_sub"):
            _need("dead_letter_policy" in _block(code, rtype, name), f"{name}: no dead letter policy")
