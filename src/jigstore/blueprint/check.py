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
    AWS::CertificateManager::Certificate AWS::CloudFront::Distribution AWS::Route53::RecordSet""".split()
)
PSEUDO = {"AWS::AccountId", "AWS::Region", "AWS::StackName"}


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
    doc = props.get("PolicyDocument") or props.get("KeyPolicy") or {}
    return doc.get("Statement", [])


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
            rsrc = st["Resource"] if isinstance(st["Resource"], list) else [st["Resource"]]
            _need("*" not in acts, f"{lid}: Action *")
            if r["Type"] != "AWS::KMS::Key":
                _need("*" not in rsrc, f"{lid}: Resource *")
                _need(st["Principal"] != "*" or st["Effect"] == "Deny", f"{lid}: Allow for everyone")
                _need(all(not a.endswith(":*") for a in acts) or st["Effect"] == "Deny", f"{lid}: service wildcard")
            if st["Effect"] == "Deny" and st.get("Condition") == {"Bool": {"aws:SecureTransport": "false"}}:
                for key in ("Bucket", "Queues"):
                    for ref in [p[key]] if key in p and not isinstance(p[key], list) else p.get(key, []):
                        tls_for.add(ref["Ref"])
        if r["Type"] == "AWS::S3::Bucket":
            pab = p["PublicAccessBlockConfiguration"]
            _need(len(pab) == 4 and all(v is True for v in pab.values()), f"{lid}: public access not fully blocked")
            _need("BucketEncryption" in p, f"{lid}: no encryption")
        if r["Type"] == "AWS::SQS::Queue":
            _need(p.get("SqsManagedSseEnabled") or "KmsMasterKeyId" in p, f"{lid}: no encryption")
        if r["Type"] == "AWS::DynamoDB::Table":
            _need(p["SSESpecification"]["SSEEnabled"] is True, f"{lid}: no encryption")
    for lid, r in res.items():
        if r["Type"] in ("AWS::S3::Bucket", "AWS::SQS::Queue"):
            _need(lid in tls_for, f"{lid}: no TLS-only policy")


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
    for m in re.finditer(r'\b(Action|Resource)\s*=\s*(\[[^\]]*\]|"[^"]*")', code):
        if re.search(r'"\*"', m.group(2)) and _enclosing_type(code, m.start()) != "aws_kms_key":
            raise AssertionError("wildcard in a policy outside a KMS key")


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
