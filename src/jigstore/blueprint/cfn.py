"""CloudFormation emitter: neutral resources to a template dict, then JSON or block YAML.

Intrinsic functions use the long form (`Ref`, `Fn::GetAtt`, `Fn::Join`), so the JSON and the
YAML hold the same data. The YAML writer is small on purpose: it writes only what this module
builds, with every string double-quoted (JSON quoting) except multi-line text.
"""

from __future__ import annotations

import json
import re

from ..chart.render import SpecError
from .model import Az, Join, Pseudo, Ref, Resource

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
    "vpc": "AWS::EC2::VPC",
    "subnet": "AWS::EC2::Subnet",
    "route_table": "AWS::EC2::RouteTable",
    "rt_assoc": "AWS::EC2::SubnetRouteTableAssociation",
    "igw": "AWS::EC2::InternetGateway",
    "eip": "AWS::EC2::EIP",
    "nat": "AWS::EC2::NatGateway",
    "route": "AWS::EC2::Route",
    "vpc_endpoint": "AWS::EC2::VPCEndpoint",
    "flow_log": "AWS::EC2::FlowLog",
    "security_group": "AWS::EC2::SecurityGroup",
    "db_subnet_group": "AWS::RDS::DBSubnetGroup",
    "db_param_group": "AWS::RDS::DBParameterGroup",
    "db_instance": "AWS::RDS::DBInstance",
    "ecs_cluster": "AWS::ECS::Cluster",
    "task_def": "AWS::ECS::TaskDefinition",
    "ecs_service": "AWS::ECS::Service",
    "trail": "AWS::CloudTrail::Trail",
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
    ("eip", "alloc"): "AllocationId",
}
REF_IDS = {("kms_key", "id"), ("bucket", "id"), ("queue", "id"), ("table", "id"), ("certificate", "arn")}
REF_IDS |= {("distribution", "id"), ("topic", "arn"), ("topic", "id"), ("iam_role", "id")}
REF_IDS |= {("vpc", "id"), ("subnet", "id"), ("route_table", "id"), ("igw", "id"), ("nat", "id")}
REF_IDS |= {("security_group", "id"), ("db_subnet_group", "name"), ("db_param_group", "name")}
REF_IDS |= {("ecs_cluster", "id"), ("task_def", "arn"), ("log_group", "id"), ("bucket", "id")}
CLOUDFRONT_ZONE = "Z2FDTNDATAQYW2"
CACHING_OPTIMIZED = "658327ea-f89d-4fab-a63d-7e88639e58f6"


def logical_id(name: str) -> str:
    return "".join(w.capitalize() for w in name.split("_"))


def conv(v, by_name):
    """Neutral value to template value."""
    if isinstance(v, Pseudo):
        return {"Ref": "AWS::Region" if v.what == "region" else "AWS::AccountId"}
    if isinstance(v, Az):
        return {"Fn::Select": [v.index, {"Fn::GetAZs": ""}]}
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


def tags(name: str) -> list:
    return [{"Key": "Name", "Value": name}]


def camel_keys(v):
    """CloudFormation names (PascalCase, acronyms in capitals) to the lowerCamelCase of the CDK and ECS API."""
    if isinstance(v, dict):
        return {(_camel(k) if k[:1].isupper() else k): camel_keys(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [camel_keys(x) for x in v]
    return v


def _camel(key: str) -> str:
    words = re.findall(r"[A-Z]+(?![a-z])|[A-Z]?[a-z0-9]+", key)
    return words[0].lower() + "".join(w.capitalize() for w in words[1:])


def container_def(p) -> dict:
    return {
        "Name": p["container"],
        "Image": p["image"],
        "Essential": True,
        "ReadonlyRootFilesystem": p["readonly_root"],
        "PortMappings": [{"ContainerPort": p["port"], "Protocol": "tcp"}],
        "LogConfiguration": {
            "LogDriver": "awslogs",
            "Options": {
                "awslogs-group": p["log_group"],
                "awslogs-region": Pseudo("region"),
                "awslogs-stream-prefix": p["container"],
            },
        },
    }


def _rules(rules, source_key: str) -> list:
    return [
        {
            "IpProtocol": "tcp",
            "FromPort": x["port"],
            "ToPort": x["port"],
            source_key: x["source" if "source" in x else "cidr"],
        }
        for x in rules
    ]


def _security_group(p) -> dict:
    props = {"GroupName": p["name"], "GroupDescription": p["description"], "VpcId": p["vpc"]}
    if p["ingress"]:
        props["SecurityGroupIngress"] = _rules(p["ingress"], "SourceSecurityGroupId")
    # without a rule CloudFormation keeps the allow-all outbound default; this one rule is the "no outbound" form
    props["SecurityGroupEgress"] = (
        _rules(p["egress"], "CidrIp")
        if p["egress"]
        else [{"IpProtocol": "-1", "CidrIp": "127.0.0.1/32", "Description": "no outbound traffic"}]
    )
    return props


def _db_instance(p) -> dict:
    props = {
        "DBInstanceIdentifier": p["name"],
        "Engine": "postgres",
        "EngineVersion": p["engine_version"],
        "DBInstanceClass": p["instance_class"],
        "AllocatedStorage": str(p["storage_gb"]),
        "StorageType": "gp3",
        "StorageEncrypted": True,
        "DBName": p["db_name"],
        "MasterUsername": "dbadmin",
        "ManageMasterUserPassword": True,
        "DBSubnetGroupName": p["subnet_group"],
        "VPCSecurityGroups": [p["sg"]],
        "DBParameterGroupName": p["param_group"],
        "PubliclyAccessible": False,
        "BackupRetentionPeriod": p["backup_days"],
        "MultiAZ": p["multi_az"],
        "DeletionProtection": True,
        "CopyTagsToSnapshot": True,
        "AutoMinorVersionUpgrade": True,
        "EnableIAMDatabaseAuthentication": True,
    }
    if p["kms"] is not None:
        props["KmsKeyId"] = p["kms"]
    return props


def _task_def(p) -> dict:
    return {
        "Family": p["family"],
        "Cpu": str(p["cpu"]),
        "Memory": str(p["memory"]),
        "NetworkMode": "awsvpc",
        "RequiresCompatibilities": ["FARGATE"],
        "ExecutionRoleArn": p["exec_role"],
        "TaskRoleArn": p["task_role"],
        "ContainerDefinitions": [container_def(p)],
    }


def _ecs_service(p) -> dict:
    return {
        "ServiceName": p["name"],
        "Cluster": p["cluster"],
        "TaskDefinition": p["task_def"],
        "DesiredCount": p["count"],
        "LaunchType": "FARGATE",
        "EnableExecuteCommand": False,
        "DeploymentConfiguration": {"DeploymentCircuitBreaker": {"Enable": True, "Rollback": True}},
        "NetworkConfiguration": {
            "AwsvpcConfiguration": {
                "AssignPublicIp": "ENABLED" if p["public_ip"] else "DISABLED",
                "SecurityGroups": [p["sg"]],
                "Subnets": p["subnets"],
            }
        },
    }


def _trail(p) -> dict:
    props = {
        "TrailName": p["name"],
        "S3BucketName": p["bucket"],
        "IsLogging": True,
        "IsMultiRegionTrail": p["multi_region"],
        "IncludeGlobalServiceEvents": True,
        "EnableLogFileValidation": True,
    }
    if p["kms"] is not None:
        props["KMSKeyId"] = p["kms"]
    if p["data_buckets"]:
        data = {"Type": "AWS::S3::Object", "Values": [b + "/" for b in p["data_buckets"]]}
        props["EventSelectors"] = [{"ReadWriteType": "All", "IncludeManagementEvents": True, "DataResources": [data]}]
    return props


def after(p) -> list:
    """Logical IDs for `DependsOn`, from the neutral `after` list."""
    return [logical_id(x.res) for x in p.get("after") or []]


def _network(r: Resource):
    """Entries for the VPC kinds, or None when `r` is not one."""
    p, k = r.props, r.kind
    name = p.get("name", "")
    if k == "vpc":
        return {
            "": {
                "Type": TYPES[k],
                "Properties": {
                    "CidrBlock": p["cidr"],
                    "EnableDnsSupport": True,
                    "EnableDnsHostnames": True,
                    "Tags": tags(name),
                },
            }
        }
    if k == "subnet":
        props = {
            "VpcId": p["vpc"],
            "CidrBlock": p["cidr"],
            "AvailabilityZone": p["az"],
            "MapPublicIpOnLaunch": False,
            "Tags": tags(name),
        }
        return {"": {"Type": TYPES[k], "Properties": props}}
    if k == "route_table":
        return {"": {"Type": TYPES[k], "Properties": {"VpcId": p["vpc"], "Tags": tags(name)}}}
    if k == "rt_assoc":
        return {"": {"Type": TYPES[k], "Properties": {"SubnetId": p["subnet"], "RouteTableId": p["rt"]}}}
    if k == "igw":
        attach = {"VpcId": p["vpc"], "InternetGatewayId": Ref(r.name)}
        return {
            "": {"Type": TYPES[k], "Properties": {"Tags": tags(name)}},
            "Attachment": {"Type": "AWS::EC2::VPCGatewayAttachment", "Properties": attach},
        }
    if k in ("eip", "nat", "route"):
        entry = {"Type": TYPES[k]}
        if k == "eip":
            entry["Properties"] = {"Domain": "vpc", "Tags": tags(name)}
        elif k == "nat":
            entry["Properties"] = {"AllocationId": p["eip"], "SubnetId": p["subnet"], "Tags": tags(name)}
        else:
            via = {"igw": "GatewayId", "nat": "NatGatewayId"}[p["via"]]
            entry["Properties"] = {"RouteTableId": p["rt"], "DestinationCidrBlock": p["dest"], via: p["target"]}
        gate = p["after"] if k != "route" else (p["target"] if p["via"] == "igw" else None)
        if gate is not None:
            entry["DependsOn"] = logical_id(gate.res) + "Attachment"
        return {"": entry}
    if k == "vpc_endpoint":
        props = {
            "VpcId": p["vpc"],
            "ServiceName": p["service"],
            "VpcEndpointType": "Gateway",
            "RouteTableIds": p["rts"],
        }
        return {"": {"Type": TYPES[k], "Properties": props}}
    if k == "default_sg":
        return {}  # CloudFormation has no resource that edits the default security group; the header says so
    if k == "flow_log":
        props = {
            "ResourceId": p["vpc"],
            "ResourceType": "VPC",
            "TrafficType": "ALL",
            "LogDestinationType": "cloud-watch-logs",
            "LogGroupName": p["log_group"],
            "DeliverLogsPermissionArn": p["role"],
            "MaxAggregationInterval": 600,
        }
        return {"": {"Type": TYPES[k], "Properties": props}}
    return None


def resource_entry(r: Resource) -> dict:
    net = _network(r)
    if net is not None:
        return net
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
        if p.get("kms") is not None:
            props["KmsKeyId"] = p["kms"]
    elif k == "iam_role":
        props = {
            "RoleName": p["name"],
            "MaxSessionDuration": 3600,
            "AssumeRolePolicyDocument": _policy(p["trust"]),
        }
        if p["statements"]:
            props["Policies"] = [{"PolicyName": p["policy_name"], "PolicyDocument": _policy(p["statements"])}]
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
    elif k in ("security_group", "db_subnet_group", "db_param_group", "db_instance", "ecs_cluster"):
        props = {
            "security_group": _security_group,
            "db_subnet_group": lambda p: {
                "DBSubnetGroupName": p["name"],
                "DBSubnetGroupDescription": "Private subnets for the database",
                "SubnetIds": p["subnets"],
            },
            "db_param_group": lambda p: {
                "DBParameterGroupName": p["name"],
                "Description": "Requires TLS",
                "Family": p["family"],
                "Parameters": p["params"],
            },
            "db_instance": _db_instance,
            "ecs_cluster": lambda p: {"ClusterName": p["name"]},
        }[k](p)
        if k == "db_instance":
            entry.update(DeletionPolicy="Snapshot", UpdateReplacePolicy="Snapshot")
    elif k in ("task_def", "ecs_service", "trail"):
        props = {"task_def": _task_def, "ecs_service": _ecs_service, "trail": _trail}[k](p)
        if after(p):
            entry["DependsOn"] = after(p)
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
