"""CloudFormation emitter: neutral resources to a template dict, then JSON or block YAML.

Intrinsic functions use the long form (`Ref`, `Fn::GetAtt`, `Fn::Join`), so the JSON and the
YAML hold the same data. The YAML writer is small on purpose: it writes only what this module
builds, with every string double-quoted (JSON quoting) except multi-line text.
"""

from __future__ import annotations

import json
import re

from ..chart.render import SpecError
from .model import Join, Pseudo, Ref, Resource

TYPES = {
    "kms_key": "AWS::KMS::Key",
    "bucket": "AWS::S3::Bucket",
    "bucket_policy": "AWS::S3::BucketPolicy",
    "queue": "AWS::SQS::Queue",
    "queue_policy": "AWS::SQS::QueuePolicy",
    "table": "AWS::DynamoDB::Table",
    "oac": "AWS::CloudFront::OriginAccessControl",
    "cf_function": "AWS::CloudFront::Function",
    "certificate": "AWS::CertificateManager::Certificate",
    "distribution": "AWS::CloudFront::Distribution",
    "dns_alias": "AWS::Route53::RecordSet",
    "topic": "AWS::SNS::Topic",
    "topic_policy": "AWS::SNS::TopicPolicy",
    "subscription": "AWS::SNS::Subscription",
    "log_group": "AWS::Logs::LogGroup",
    "iam_role": "AWS::IAM::Role",
    "oidc_provider": "AWS::IAM::OIDCProvider",
    "lambda": "AWS::Lambda::Function",
    "http_api": "AWS::ApiGatewayV2::Api",
    "budget": "AWS::Budgets::Budget",
}
GETATT = {
    ("kms_key", "arn"): "Arn",
    ("bucket", "arn"): "Arn",
    ("bucket", "regional_domain"): "RegionalDomainName",
    ("queue", "arn"): "Arn",
    ("table", "arn"): "Arn",
    ("oac", "id"): "Id",
    ("cf_function", "arn"): "FunctionMetadata.FunctionARN",
    ("distribution", "domain"): "DomainName",
    ("log_group", "arn"): "Arn",
    ("iam_role", "arn"): "Arn",
    ("lambda", "arn"): "Arn",
    ("oidc_provider", "arn"): "Arn",
}
REF_IDS = {("kms_key", "id"), ("bucket", "id"), ("queue", "id"), ("table", "id"), ("certificate", "arn")}
REF_IDS |= {("distribution", "id"), ("topic", "arn"), ("topic", "id"), ("iam_role", "id")}
CLOUDFRONT_ZONE = "Z2FDTNDATAQYW2"
CACHING_OPTIMIZED = "658327ea-f89d-4fab-a63d-7e88639e58f6"


def logical_id(name: str) -> str:
    return "".join(w.capitalize() for w in name.split("_"))


def conv(v, by_name):
    """Neutral value to template value."""
    if isinstance(v, Pseudo):
        return {"Ref": "AWS::Region" if v.what == "region" else "AWS::AccountId"}
    if isinstance(v, Ref):
        res = by_name[v.res]
        lid = logical_id(res.name)
        key = (res.kind, v.attr)
        if key in REF_IDS:
            return {"Ref": lid}
        if key in GETATT:
            return {"Fn::GetAtt": [lid, GETATT[key]]}
        if key == ("distribution", "arn"):
            parts = ["arn:aws:cloudfront::", {"Ref": "AWS::AccountId"}, ":distribution/", {"Ref": lid}]
            return {"Fn::Join": ["", parts]}
        raise SpecError(f"internal: no CloudFormation attribute for {res.kind}.{v.attr}")
    if isinstance(v, Join):
        return {"Fn::Join": ["", [conv(p, by_name) for p in v.parts]]}
    if isinstance(v, dict):
        return {k: conv(x, by_name) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [conv(x, by_name) for x in v]
    return v


def _policy(statements):
    return {"Version": "2012-10-17", "Statement": statements}


def _bucket(p) -> dict:
    default = {"SSEAlgorithm": "AES256"}
    enc = {"ServerSideEncryptionByDefault": default}
    if p["kms"] is not None:
        default.update(SSEAlgorithm="aws:kms", KMSMasterKeyID=p["kms"])
        enc["BucketKeyEnabled"] = True
    rule = {
        "Id": "tidy-up",
        "Status": "Enabled",
        "AbortIncompleteMultipartUpload": {"DaysAfterInitiation": 7},
    }
    if p["versioning"] and p["expire_days"]:
        rule["NoncurrentVersionExpiration"] = {"NoncurrentDays": p["expire_days"]}
    props = {
        "BucketName": p["name"],
        "BucketEncryption": {"ServerSideEncryptionConfiguration": [enc]},
        "PublicAccessBlockConfiguration": {
            "BlockPublicAcls": True,
            "BlockPublicPolicy": True,
            "IgnorePublicAcls": True,
            "RestrictPublicBuckets": True,
        },
        "OwnershipControls": {"Rules": [{"ObjectOwnership": "BucketOwnerEnforced"}]},
    }
    if p["versioning"]:
        props["VersioningConfiguration"] = {"Status": "Enabled"}
    props["LifecycleConfiguration"] = {"Rules": [rule]}
    return props


def _queue(p) -> dict:
    props = {
        "QueueName": p["name"],
        "MessageRetentionPeriod": p["retention"],
        "VisibilityTimeout": p["visibility"],
    }
    if p["kms"] is None:
        props["SqsManagedSseEnabled"] = True
    else:
        props["KmsMasterKeyId"] = p["kms"]
        props["KmsDataKeyReusePeriodSeconds"] = 300
    if p["dead_letter"] is not None:
        props["RedrivePolicy"] = {"deadLetterTargetArn": p["dead_letter"], "maxReceiveCount": p["max_receive"]}
    return props


def _table(p) -> dict:
    attrs = [{"AttributeName": p["hash_key"], "AttributeType": p["hash_type"]}]
    keys = [{"AttributeName": p["hash_key"], "KeyType": "HASH"}]
    if p["range_key"]:
        attrs.append({"AttributeName": p["range_key"], "AttributeType": p["range_type"]})
        keys.append({"AttributeName": p["range_key"], "KeyType": "RANGE"})
    sse = {"SSEEnabled": True, "SSEType": "KMS"}
    if p["kms"] is not None:
        sse["KMSMasterKeyId"] = p["kms"]
    props = {
        "TableName": p["name"],
        "BillingMode": "PAY_PER_REQUEST",
        "AttributeDefinitions": attrs,
        "KeySchema": keys,
        "PointInTimeRecoverySpecification": {"PointInTimeRecoveryEnabled": p["pitr"]},
        "SSESpecification": sse,
        "DeletionProtectionEnabled": p["deletion_protection"],
    }
    if p["ttl"]:
        props["TimeToLiveSpecification"] = {"AttributeName": p["ttl"], "Enabled": True}
    return props


def _certificate(p) -> dict:
    names = [p["domain"]] + list(p["alternates"])
    props = {"DomainName": p["domain"]}
    if p["alternates"]:
        props["SubjectAlternativeNames"] = list(p["alternates"])
    props["ValidationMethod"] = "DNS"
    props["DomainValidationOptions"] = [{"DomainName": d, "HostedZoneId": p["zone_id"]} for d in names]
    return props


def _distribution(p) -> dict:
    assoc = [{"EventType": e, "FunctionARN": f} for e, f in p["functions"]]
    behavior = {
        "TargetOriginId": "site",
        "ViewerProtocolPolicy": "redirect-to-https",
        "AllowedMethods": ["GET", "HEAD"],
        "CachedMethods": ["GET", "HEAD"],
        "Compress": True,
        "CachePolicyId": CACHING_OPTIMIZED,
    }
    if assoc:
        behavior["FunctionAssociations"] = assoc
    cfg = {
        "Comment": p["comment"],
        "Enabled": True,
        "Aliases": p["aliases"],
        "DefaultRootObject": "index.html",
        "HttpVersion": "http2and3",
        "IPV6Enabled": True,
        "PriceClass": p["price_class"],
        "ViewerCertificate": {
            "AcmCertificateArn": p["cert"],
            "SslSupportMethod": "sni-only",
            "MinimumProtocolVersion": "TLSv1.2_2021",
        },
        "Origins": [
            {
                "Id": "site",
                "DomainName": p["origin"],
                "OriginAccessControlId": p["oac"],
                "S3OriginConfig": {"OriginAccessIdentity": ""},
            }
        ],
        "DefaultCacheBehavior": behavior,
    }
    if p["error_page"]:
        cfg["CustomErrorResponses"] = [
            {"ErrorCode": c, "ResponseCode": 404, "ResponsePagePath": "/404.html", "ErrorCachingMinTTL": 60}
            for c in (403, 404)
        ]
    return {"DistributionConfig": cfg}


def _lambda(p) -> dict:
    code = p["code"]
    if "stub" in code:
        zip_file = {"ZipFile": code["stub"][1]}
    else:
        zip_file = {"S3Bucket": code["bucket"], "S3Key": code["key"]}
    return {
        "FunctionName": p["name"],
        "Role": p["role"],
        "Runtime": p["runtime"],
        "Handler": p["handler"],
        "MemorySize": p["memory"],
        "Timeout": p["timeout"],
        "Code": zip_file,
    }


def _http_api(r: Resource) -> dict:
    """The API plus its integration, route, stage and invoke permission: five template entries."""
    p, lid = r.props, logical_id(r.name)
    api = {"Ref": lid}
    arn = ["arn:aws:execute-api:", Pseudo("region"), ":", Pseudo(), ":", api, "/*"]
    return {
        "": {"Type": TYPES["http_api"], "Properties": {"Name": p["name"], "ProtocolType": "HTTP"}},
        "Integration": {
            "Type": "AWS::ApiGatewayV2::Integration",
            "Properties": {
                "ApiId": api,
                "IntegrationType": "AWS_PROXY",
                "IntegrationUri": p["lambda"],
                "PayloadFormatVersion": "2.0",
            },
        },
        "Route": {
            "Type": "AWS::ApiGatewayV2::Route",
            "Properties": {
                "ApiId": api,
                "RouteKey": "$default",
                "Target": {"Fn::Join": ["", ["integrations/", {"Ref": lid + "Integration"}]]},
                "AuthorizationType": p["auth"],
            },
        },
        "Stage": {
            "Type": "AWS::ApiGatewayV2::Stage",
            "Properties": {
                "ApiId": api,
                "StageName": "$default",
                "AutoDeploy": True,
                "DefaultRouteSettings": {"ThrottlingBurstLimit": p["burst"], "ThrottlingRateLimit": p["rate"]},
                "AccessLogSettings": {"DestinationArn": p["access_log"], "Format": p["access_format"]},
            },
        },
        "Permission": {
            "Type": "AWS::Lambda::Permission",
            "Properties": {
                "Action": "lambda:InvokeFunction",
                "FunctionName": p["lambda"],
                "Principal": "apigateway.amazonaws.com",
                "SourceArn": Join(tuple(arn)),
            },
        },
    }


def resource_entry(r: Resource) -> dict:
    p, k = r.props, r.kind
    entry: dict = {"Type": TYPES[k]}
    if k == "kms_key":
        props = {
            "Description": p["description"],
            "EnableKeyRotation": True,
            "PendingWindowInDays": 30,
            "KeyPolicy": _policy(p["statements"]),
        }
    elif k == "bucket":
        props = _bucket(p)
        if p["retain"]:
            entry.update(DeletionPolicy="Retain", UpdateReplacePolicy="Retain")
    elif k == "bucket_policy":
        props = {"Bucket": p["bucket"], "PolicyDocument": _policy(p["statements"])}
    elif k == "queue":
        props = _queue(p)
    elif k == "queue_policy":
        props = {"Queues": [p["queue"]], "PolicyDocument": _policy(p["statements"])}
    elif k == "table":
        props = _table(p)
        if p["deletion_protection"]:
            entry.update(DeletionPolicy="Retain", UpdateReplacePolicy="Retain")
    elif k == "oac":
        props = {
            "OriginAccessControlConfig": {
                "Name": p["name"],
                "OriginAccessControlOriginType": "s3",
                "SigningBehavior": "always",
                "SigningProtocol": "sigv4",
            }
        }
    elif k == "cf_function":
        props = {
            "Name": p["name"],
            "AutoPublish": True,
            "FunctionConfig": {"Comment": p["comment"], "Runtime": "cloudfront-js-2.0"},
            "FunctionCode": p["code"],
        }
    elif k == "certificate":
        props = _certificate(p)
    elif k == "distribution":
        props = _distribution(p)
    elif k == "dns_alias":
        props = {
            "HostedZoneId": p["zone_id"],
            "Name": p["name"],
            "Type": p["rtype"],
            "AliasTarget": {"DNSName": p["target"], "HostedZoneId": CLOUDFRONT_ZONE},
        }
    elif k == "topic":
        props = {"TopicName": p["name"], "KmsMasterKeyId": p["kms"]}
    elif k == "topic_policy":
        props = {"Topics": [p["topic"]], "PolicyDocument": _policy(p["statements"])}
    elif k == "subscription":
        props = {"TopicArn": p["topic"], "Protocol": "sqs", "Endpoint": p["queue"], "RawMessageDelivery": False}
    elif k == "log_group":
        props = {"LogGroupName": p["name"], "RetentionInDays": p["days"]}
    elif k == "iam_role":
        props = {
            "RoleName": p["name"],
            "MaxSessionDuration": 3600,
            "AssumeRolePolicyDocument": _policy(p["trust"]),
            "Policies": [{"PolicyName": p["policy_name"], "PolicyDocument": _policy(p["statements"])}],
        }
    elif k == "oidc_provider":
        props = {
            "Url": "https://" + p["host"],
            "ClientIdList": ["sts.amazonaws.com"],
            "ThumbprintList": [p["thumbprint"]],
        }
    elif k == "lambda":
        props = _lambda(p)
        entry["DependsOn"] = logical_id(p["log_group"])
    elif k == "http_api":
        return _http_api(r)
    elif k == "budget":
        props = {
            "Budget": {
                "BudgetName": p["name"],
                "BudgetType": "COST",
                "TimeUnit": "MONTHLY",
                "BudgetLimit": {"Amount": p["limit"], "Unit": "USD"},
            },
            "NotificationsWithSubscribers": [
                {
                    "Notification": {
                        "NotificationType": kind,
                        "ComparisonOperator": "GREATER_THAN",
                        "Threshold": pct,
                        "ThresholdType": "PERCENTAGE",
                    },
                    "Subscribers": [{"SubscriptionType": "EMAIL", "Address": p["email"]}],
                }
                for kind, pct in (("ACTUAL", 80), ("FORECASTED", 100))
            ],
        }
    else:
        raise SpecError(f"internal: no CloudFormation emitter for {k}")
    entry["Properties"] = props
    return {"": entry}


def template(plan, description: str, meta: dict) -> dict:
    by_name = {r.name: r for r in plan.resources}
    resources = {}
    for r in plan.resources:
        for suffix, entry in resource_entry(r).items():
            resources[logical_id(r.name) + suffix] = conv(entry, by_name)
    return {
        "AWSTemplateFormatVersion": "2010-09-09",
        "Description": description,
        "Metadata": {"Jigstore": meta},
        "Resources": resources,
    }


# ---------------------------------------------------------------- writers


def to_json(t: dict) -> str:
    return json.dumps(t, indent=2) + "\n"


_PLAIN_KEY = re.compile(r"[A-Za-z][A-Za-z0-9]*")


def _scalar(v) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, int):
        return str(v)
    return json.dumps(v)  # a JSON string is a valid YAML double-quoted string


def _key(k: str) -> str:
    return k if _PLAIN_KEY.fullmatch(k) else json.dumps(k)


def _lines(v, ind: int):
    """Yield (indent, text) for a nested value written as block YAML."""
    pad = "  " * ind
    if isinstance(v, dict):
        for k, x in v.items():
            yield from _entry(f"{pad}{_key(k)}:", x, ind)
    elif isinstance(v, list):
        for x in v:
            yield from _item(x, ind)
    else:
        yield f"{pad}{_scalar(v)}"


def _entry(prefix: str, x, ind: int):
    if isinstance(x, dict) and x:
        yield prefix
        yield from _lines(x, ind + 1)
    elif isinstance(x, list) and x:
        yield prefix
        yield from _lines(x, ind + 1)
    elif isinstance(x, dict):
        yield f"{prefix} {{}}"
    elif isinstance(x, list):
        yield f"{prefix} []"
    elif isinstance(x, str) and "\n" in x:
        yield prefix + (" |" if x.endswith("\n") else " |-")
        for ln in x.rstrip("\n").split("\n"):
            yield ("  " * (ind + 1) + ln) if ln else ""
    else:
        yield f"{prefix} {_scalar(x)}"


def _item(x, ind: int):
    pad = "  " * ind
    if isinstance(x, dict) and x:
        first = True
        for k, v in x.items():
            sub = list(_entry(f"{_key(k)}:", v, ind + 1))
            # the first key shares the "- " line; the rest line up under it
            for i, ln in enumerate(sub):
                if first and i == 0:
                    yield f"{pad}- {ln}"
                else:
                    yield (pad + "  " + ln) if i == 0 else ln
            first = False
    elif isinstance(x, (dict, list)):
        yield f"{pad}- {json.dumps(x)}"  # a list inside a list, or an empty one: JSON flow style
    else:
        yield f"{pad}- {_scalar(x)}"


def to_yaml(t: dict, header_lines: list) -> str:
    out = [f"# {ln}" for ln in header_lines]
    out.extend(_lines(t, 0))
    return "\n".join(out) + "\n"
