"""Blueprint jig: {"pattern", "name", "target", "params"} in, Terraform, CloudFormation or CDK text out.

The spec is checked first (strict options, a name rule, per-param rules, no quote-like characters
anywhere). The pattern expands to a neutral plan, `check_plan` enforces the security rules on it,
then an emitter writes the text. Every output starts with a header: generator, version, pattern,
target, spec hash, "starting point, review before you deploy", cost flag and the defaults set.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass

from .. import __version__
from ..chart.render import SpecError, _load, check_options, suggest
from .cdk import CDK_MIN, emit_cdk
from .cfn import template, to_json, to_yaml
from .clouds import (
    AWS_TARGETS,
    CLOUD_TARGETS,
    KINDS,
    SCOPES,
    aws_plan,
    cloud_plan,
    emit_azure_tf,
    emit_bicep,
    emit_gcp_tf,
    resolve,
)
from .model import Plan, check_name, check_plan, scan_strings
from .patterns import PATTERNS
from .terraform import emit_terraform

OUTPUTS = ("tf", "yaml", "json", "ts", "bicep")
OPTIONS = frozenset("pattern resources name target params".split())
TARGETS = {
    "aws-terraform": ("tf",),
    "aws-cfn": ("yaml", "json"),
    "aws-cdk": ("ts",),
    "azure-bicep": ("bicep",),
    "azure-terraform": ("tf",),
    "gcp-terraform": ("tf",),
}
DEFAULT_TARGET = "aws-terraform"


DEFAULT_FOR = {"tf": "aws-terraform", "ts": "aws-cdk", "bicep": "azure-bicep"}


def _check_target(target, fmt: str) -> str:
    if not isinstance(target, str) or target not in TARGETS:
        raise SpecError(f'"target" must be one of: {", ".join(TARGETS)}{suggest(target, TARGETS)}')
    if fmt not in TARGETS[target]:
        want = " or ".join(f".{f}" for f in TARGETS[target])
        raise SpecError(f"target {target} writes {want}, not .{fmt}")
    return target


def _normalize_resources(s: dict, fmt: str) -> Norm:
    if "pattern" in s:
        raise SpecError('use "pattern" or "resources", not both')
    if fmt not in OUTPUTS:
        raise SpecError(f"blueprint output must be one of: {', '.join(OUTPUTS)}; got {fmt!r}")
    target = _check_target(s.get("target", DEFAULT_FOR.get(fmt, "aws-cfn")), fmt)
    name = check_name(s["name"]) if "name" in s else "resources"
    items, scope = resolve(s["resources"], target, s.get("params"))
    body = {
        "resources": [{"kind": k, "name": n, **p} for k, n, p in items],
        "name": name,
        "target": target,
        "params": scope,
    }
    digest = hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":")).encode()).hexdigest()[:12]
    return Norm("resources", name, target, fmt, scope, digest, items)


@dataclass
class Norm:
    pattern: str
    name: str
    target: str
    fmt: str
    params: dict
    digest: str
    items: list | None = None  # resources mode: (kind, name, params) per resource

    @property
    def label(self) -> str:
        if self.items is None:
            return f"Pattern {self.pattern}"
        return "Resources " + ", ".join(f"{k} {n}" for k, n, _ in self.items)


def listing() -> str:
    """Pattern names with their required params. A pattern's full param list comes with {"pattern": "<name>"}."""
    lines = ['blueprint: {"pattern": ..., "name": ..., "target": "aws-terraform|aws-cfn|aws-cdk", "params": {...}}']
    for p in PATTERNS.values():
        need = ", ".join(f"{x.name}*" for x in p.params if x.required)
        lines.append(f"{p.name}: {need}" if need else p.name)
    lines.append('Or {"resources": [{"kind": "bucket|queue", "name": ...}], "target": aws-*|azure-*|gcp-terraform}')
    lines.append(
        '* is required. All params: {"pattern": "<name>"}. Output goes to a file (-o x.tf, x.yaml, x.json or x.ts).'
    )
    return "\n".join(lines)


def resources_listing() -> str:
    """Help for resources mode, shown for {"resources": []}."""
    kinds = "\n".join(f"{k}: {p.line()}" for k, p in KINDS.items())
    return (
        'resources: {"resources": [{"kind": "bucket", "name": "assets"}, ...], "target": ..., "params": {...}}\n'
        f"{kinds}\n"
        "targets: aws-terraform, aws-cfn, aws-cdk (no params), azure-bicep (.bicep),\n"
        "azure-terraform, gcp-terraform (.tf)\n"
        f"azure params: {SCOPES['azure'].line()}\ngcp params: {SCOPES['gcp'].line()}\n"
        "Only bucket and queue exist on Azure and GCP. The target decides, not the .tf extension."
    )


def list_if_empty(spec):
    """The pattern list when the spec is empty (the MCP server and CLI show it inline), else None."""
    if isinstance(spec, str):
        try:
            spec = json.loads(spec)
        except ValueError:
            return None
    if isinstance(spec, dict) and spec == {"resources": []}:
        return resources_listing()
    return listing() if isinstance(spec, dict) and not spec else None


def format_for(spec) -> str:
    """The output format a spec asks for when none is given: from its target, else Terraform."""
    try:
        return {"aws-cfn": "yaml", "aws-cdk": "ts", "azure-bicep": "bicep"}.get(_load(spec).get("target"), "tf")
    except SpecError:
        return "tf"


def normalize(spec, fmt: str) -> Norm:
    s = _load(spec)
    scan_strings(s)
    if not s:
        raise SpecError("empty spec; " + listing())
    check_options(s, OPTIONS, "blueprint")
    if "resources" in s:
        return _normalize_resources(s, fmt)
    pat = s.get("pattern")
    if not isinstance(pat, str) or pat not in PATTERNS:
        shown = pat if isinstance(pat, str) else ""
        raise SpecError(f'"pattern" must be one of: {", ".join(PATTERNS)}{suggest(shown, PATTERNS)}')
    if fmt not in OUTPUTS:
        raise SpecError(f"blueprint output must be one of: {', '.join(OUTPUTS)}; got {fmt!r}")
    if "name" not in s:
        raise SpecError(f'"name" is required; {pat} takes: {PATTERNS[pat].line()}')
    name = check_name(s.get("name"))
    target = s.get("target")
    if target is None:
        target = DEFAULT_FOR.get(fmt, "aws-cfn")
    target = _check_target(target, fmt)
    if target not in AWS_TARGETS:
        raise SpecError(f'{target} is for {{"resources": [...]}}; patterns are AWS only')
    params = PATTERNS[pat].resolve(s.get("params"))
    body = {"pattern": pat, "name": name, "target": target, "params": params}
    digest = hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":")).encode()).hexdigest()[:12]
    return Norm(pat, name, target, fmt, params, digest)


def build(n: Norm) -> Plan:
    if n.items is not None and n.target not in AWS_TARGETS:
        return cloud_plan(n.target, n.items)
    plan = aws_plan(n.items) if n.items is not None else PATTERNS[n.pattern].build(n.name, n.params)
    check_plan(plan)
    return plan


def cost_line(plan: Plan) -> str:
    drivers = ", ".join(plan.drivers)
    if plan.cost == "paid":
        return f"COST: paid. This costs money for as long as it exists. Drivers: {drivers}."
    return f"Cost: {plan.cost}. Drivers: {drivers}."


def header_lines(n: Norm, plan: Plan) -> list:
    lines = [
        f"Generated by jigstore blueprint {__version__}. {n.label}, target {n.target}, spec hash {n.digest}.",
        "Starting point. Review before you deploy.",
        cost_line(plan),
        f"Secure defaults set: {', '.join(plan.defaults)}.",
        f"Check: {plan.review}.",
    ]
    if plan.us_east_1:
        lines.append(
            "The certificate uses the us-east-1 provider alias defined below."
            if n.target == "aws-terraform"
            else "Deploy this stack in us-east-1: CloudFront certificates must live there."
        )
    has = {r.kind for r in plan.resources}
    if "default_sg" in has and n.target == "aws-cfn":
        lines.append("CloudFormation cannot empty the default security group: remove its rules yourself.")
    if "vpc" in has and n.target == "aws-cdk":
        lines.append(
            "Set env (account, region) on the stack for 3 azs. A Lambda custom resource empties the default group."
        )
    if n.target == "aws-cdk":
        lines.append(
            f"For aws-cdk-lib 2, version {CDK_MIN} or newer. Save as lib/{n.name}-stack.ts. Not compiled by jigstore."
        )
    return lines


def _deploy_hint(n: Norm) -> list:
    if n.target == "azure-bicep":
        rg = n.params["resource_group"]
        return [f"Deploy: az deployment group create --resource-group {rg} --template-file <this file>."]
    if n.target == "azure-terraform":
        return ["Set ARM_SUBSCRIPTION_ID before you run terraform."]
    return ["Sign in with application default credentials before you run terraform."]


def brief(spec, fmt: str) -> str:
    """Three lines for the reply that follows the file path."""
    n = normalize(spec, fmt)
    plan = build(n)
    kinds = len({r.kind for r in plan.resources})
    drivers = ", ".join(plan.drivers)
    cost = (
        f"COST: paid ({drivers}). It costs money while it exists."
        if plan.cost == "paid"
        else f"cost: {plan.cost} ({drivers})"
    )
    label = n.pattern if n.items is None else "resources"
    what = f"{label} for {n.target}: {len(plan.resources)} resources of {kinds} kinds"
    return f"{what}\n{cost}\nreview before deploy: {plan.review}"


def render_blueprint(spec, fmt="tf", base_dir=None) -> str:
    n = normalize(spec, fmt)
    plan = build(n)
    lines = header_lines(n, plan)
    if n.target in CLOUD_TARGETS:
        lines += _deploy_hint(n)
        text = "\n".join(f"{'//' if n.fmt == 'bicep' else '#'} {ln}" for ln in lines) + "\n"
        emit = {"azure-bicep": emit_bicep, "azure-terraform": emit_azure_tf, "gcp-terraform": emit_gcp_tf}[n.target]
        return emit(plan, n.params, text)
    if n.fmt == "tf":
        return emit_terraform(plan, "\n".join(f"# {ln}" for ln in lines) + "\n")
    if n.fmt == "ts":
        return emit_cdk(plan, n.name, "\n".join(f"// {ln}" for ln in lines) + "\n")
    meta = {
        "Generator": f"jigstore blueprint {__version__}",
        "Pattern": n.pattern,
        "Target": n.target,
        "SpecHash": n.digest,
        "Cost": plan.cost,
        "CostDrivers": plan.drivers,
        "SecureDefaults": plan.defaults,
        "Check": plan.review,
    }
    desc = f"{lines[0]} {lines[1]}" + (f" {lines[2]}" if plan.cost == "paid" else "")
    t = template(plan, desc, meta)
    return to_json(t) if n.fmt == "json" else to_yaml(t, lines)
