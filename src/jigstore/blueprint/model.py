"""The neutral resource model every pattern is written in and every emitter reads.

A pattern expands to a `Plan`: a list of `Resource` records with a neutral `kind` ("bucket",
"queue", ...) and neutral props. The Terraform and CloudFormation emitters translate each kind.
Nothing here knows about either output language.

`check_plan` runs on every render, before any text is written. A pattern that breaks the
IAM wildcard rule, or leaves a bucket or queue without a TLS-only policy, fails closed.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from ..chart.render import SpecError, suggest

NAME_RE = re.compile(r"[a-z][a-z0-9-]{1,40}")
BAD_CHARS = re.compile(r"[\"'`\\\x00-\x1f\x7f\x85\u2028\u2029]|\$\{|%\{")
COST_FLAGS = ("free", "low", "paid")


@dataclass(frozen=True)
class Ref:
    """An attribute of another resource in the plan: id, arn, domain, regional_domain."""

    res: str
    attr: str = "id"


@dataclass(frozen=True)
class Pseudo:
    """A value known only at deploy time: "account_id" or "region"."""

    what: str = "account_id"


@dataclass(frozen=True)
class Az:
    """The name of the Nth availability zone of the region (0, 1 or 2)."""

    index: int


@dataclass(frozen=True)
class Join:
    """Text made of literal strings, Refs and Pseudo values."""

    parts: tuple

    def __post_init__(self):  # a Join inside a Join is spliced in, so emitters see one flat list
        flat = tuple(y for x in self.parts for y in (x.parts if isinstance(x, Join) else (x,)))
        object.__setattr__(self, "parts", flat)


@dataclass
class Resource:
    kind: str
    name: str  # lower snake case, unique in the plan; becomes the Terraform name and CFN logical ID
    props: dict = field(default_factory=dict)


@dataclass
class Plan:
    resources: list
    cost: str
    drivers: list
    defaults: list  # the secure defaults this pattern set, printed in the header
    review: str  # one line: what the person must check before deploying
    us_east_1: bool = False  # needs a provider or stack in us-east-1 (CloudFront certificates)


def scan_strings(v, path="spec"):
    """Reject quotes, backticks, backslashes, ${ and %{, newlines and control characters anywhere."""
    if isinstance(v, str):
        if BAD_CHARS.search(v):
            raise SpecError(f"{path}: quotes, backticks, backslashes, ${{ %{{ and control characters are not allowed")
    elif isinstance(v, dict):
        for k, x in v.items():
            scan_strings(k, f"{path} key")
            scan_strings(x, f"{path}.{k}")
    elif isinstance(v, (list, tuple)):
        for i, x in enumerate(v):
            scan_strings(x, f"{path}[{i}]")


def tls_deny(service: str, *resources) -> dict:
    """The TLS-only statement: deny every request that does not use HTTPS."""
    return {
        "Sid": "TlsOnly",
        "Effect": "Deny",
        "Principal": "*",
        "Action": f"{service}:*",
        "Resource": list(resources),
        "Condition": {"Bool": {"aws:SecureTransport": "false"}},
    }


def account_root() -> Join:
    return Join(("arn:aws:iam::", Pseudo(), ":root"))


def _as_list(v):
    return v if isinstance(v, list) else [v]


def star_allowed(st: dict, res: Resource) -> bool:
    """`Resource *` is allowed in a KMS key policy and for ecr:GetAuthorizationToken, which AWS gives no ARN."""
    return res.kind == "kms_key" or _as_list(st.get("Action")) == ["ecr:GetAuthorizationToken"]


def check_statements(res: Resource) -> None:
    """The IAM wildcard rule from the blueprint contract (docs/decisions.md, 18 December 2026)."""
    for st in res.props.get("statements", []) + res.props.get("trust", []):
        where = f"{res.name} {st.get('Sid', '?')}"
        effect = st.get("Effect")
        for a in _as_list(st.get("Action")):
            if a == "*":
                raise SpecError(f"internal: {where} has Action *")
            if isinstance(a, str) and a.endswith(":*") and effect != "Deny" and res.kind != "kms_key":
                raise SpecError(f"internal: {where} allows a service wildcard {a}")
        for r in _as_list(st.get("Resource")):
            if r == "*" and not star_allowed(st, res):
                raise SpecError(f"internal: {where} has Resource *")
        if st.get("Principal") == "*" and effect != "Deny":
            raise SpecError(f"internal: {where} allows everyone")


def walk_refs(v):
    if isinstance(v, Ref):
        yield v
    elif isinstance(v, Join):
        for p in v.parts:
            yield from walk_refs(p)
    elif isinstance(v, dict):
        for x in v.values():
            yield from walk_refs(x)
    elif isinstance(v, (list, tuple)):
        for x in v:
            yield from walk_refs(x)


def has_tls_deny(res: Resource) -> bool:
    return any(
        s.get("Effect") == "Deny" and s.get("Condition") == {"Bool": {"aws:SecureTransport": "false"}}
        for s in res.props.get("statements", [])
    )


def check_plan(plan: Plan) -> None:
    names = [r.name for r in plan.resources]
    if len(set(names)) != len(names):
        raise SpecError("internal: duplicate resource names in the plan")
    if plan.cost not in COST_FLAGS:
        raise SpecError("internal: bad cost flag")
    known = set(names)
    for r in plan.resources:
        for ref in walk_refs(r.props):
            if ref.res not in known:
                raise SpecError(f"internal: {r.name} refers to missing resource {ref.res}")
        check_statements(r)
    pairs = (
        ("bucket", "bucket_policy", "bucket"),
        ("queue", "queue_policy", "queue"),
        ("topic", "topic_policy", "topic"),
    )
    for kind, policy_kind, key in pairs:
        covered = {r.props[key].res for r in plan.resources if r.kind == policy_kind and has_tls_deny(r)}
        for r in plan.resources:
            if r.kind == kind and r.name not in covered:
                raise SpecError(f"internal: {r.name} has no TLS-only policy")


# ---------------------------------------------------------------- params


@dataclass(frozen=True)
class P:
    """One pattern param. kind: bool, int, enum, intenum, str or list.

    A str param needs a full-match regex. A list param is 1..n strings (`lo`..`hi`), each matching the regex.
    """

    name: str
    kind: str
    default: object = None
    lo: int = 0
    hi: int = 0
    choices: tuple = ()
    regex: str = ""
    required: bool = False
    hint: str = ""

    def describe(self) -> str:
        if self.kind == "int":
            core = f"{self.lo}..{self.hi}"
        elif self.kind in ("enum", "intenum"):
            core = "|".join(str(c) for c in self.choices)
        elif self.kind == "list":
            core = f"list of {self.lo}..{self.hi} {self.hint or 'text'}"
        elif self.kind == "bool":
            core = "bool"
        else:
            core = self.hint or "text"
        if self.required:
            return f"{self.name}* {core}"
        d = str(self.default).lower() if isinstance(self.default, bool) else self.default
        return f"{self.name} {core}" + (f" ({d})" if d is not None else "")

    def check(self, v):
        w = f'param "{self.name}"'
        if self.kind == "bool":
            if not isinstance(v, bool):
                raise SpecError(f"{w} must be true or false")
        elif self.kind == "int":
            if isinstance(v, bool) or not isinstance(v, int) or not self.lo <= v <= self.hi:
                raise SpecError(f"{w} must be a whole number from {self.lo} to {self.hi}")
        elif self.kind == "enum":
            if not isinstance(v, str) or v not in self.choices:
                raise SpecError(f"{w} must be one of: {', '.join(self.choices)}")
        elif self.kind == "intenum":
            if isinstance(v, bool) or not isinstance(v, int) or v not in self.choices:
                raise SpecError(f"{w} must be one of: {', '.join(str(c) for c in self.choices)}")
        elif self.kind == "list":
            ok = isinstance(v, list) and self.lo <= len(v) <= self.hi
            if not ok or not all(isinstance(x, str) and re.fullmatch(self.regex, x) for x in v):
                raise SpecError(f"{w} must be a list of {self.lo} to {self.hi} items, each {self.hint or 'plain text'}")
        elif not isinstance(v, str) or not re.fullmatch(self.regex, v):
            raise SpecError(f"{w} must be {self.hint or 'plain text'}")
        return v


@dataclass(frozen=True)
class Pattern:
    name: str
    summary: str
    params: tuple
    build: object  # build(name, params) -> Plan

    def resolve(self, given) -> dict:
        if given is None:
            given = {}
        if not isinstance(given, dict):
            raise SpecError('"params" must be an object')
        known = {p.name: p for p in self.params}
        for k in given:
            if k not in known:
                raise SpecError(f'unknown param "{k}"{suggest(k, list(known))}; {self.name} takes: {self.line()}')
        out = {}
        for p in self.params:
            if p.name in given:
                out[p.name] = p.check(given[p.name])
            elif p.required:
                raise SpecError(f'param "{p.name}" is required; {self.name} takes: {self.line()}')
            else:
                out[p.name] = p.default
        return out

    def line(self) -> str:
        return ", ".join(p.describe() for p in self.params) or "no params"


def check_name(v) -> str:
    if not isinstance(v, str) or not NAME_RE.fullmatch(v) or "--" in v or v.endswith("-"):
        raise SpecError(
            '"name" must be 2 to 41 characters: a lowercase letter, then lowercase letters, digits or '
            "single hyphens, not ending in a hyphen"
        )
    return v
