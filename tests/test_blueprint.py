import io
import json
import os
import re
import tempfile
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from jigstore import __version__, registry
from jigstore.blueprint import check
from jigstore.blueprint.cdk import CDK_MIN
from jigstore.blueprint.patterns import PATTERNS
from jigstore.blueprint.render import build, normalize, render_blueprint
from jigstore.chart.render import SpecError
from jigstore.cli import main
from jigstore.mcp import call_jig, serve
from jigstore.testing import check_jig

GOLDEN = Path(__file__).parent / "golden" / "blueprint"
SITE = {"domain": "example.com", "hosted_zone_id": "Z0123456789"}
OIDC = {
    "repo": "jigstore/site",
    "branch": "main",
    "actions": ["s3:PutObject", "cloudfront:CreateInvalidation"],
    "resources": ["arn:aws:s3:::my-site-bucket/*", "arn:aws:cloudfront::123456789012:distribution/E1ABCDEF"],
}
BUDGET = {"email": "me@example.com"}
DB = {"vpc_id": "vpc-0abc1234", "subnet_ids": ["subnet-0abc1234", "subnet-0abc5678"], "client_sg": "sg-0abc1234"}
SERVICE = {
    "vpc_id": "vpc-0abc1234",
    "subnet_ids": ["subnet-0abc1234", "subnet-0abc5678"],
    "image": "123456789012.dkr.ecr.us-east-1.amazonaws.com/web:1.0",
}
PAID = ("vpc-nat", "rds-postgres", "rds-postgres-cmk", "ecs-fargate-service", "ecs-fargate-service-full")
CASES = {
    "private-bucket": {"pattern": "private-bucket", "name": "assets"},
    "private-bucket-cmk": {"pattern": "private-bucket", "name": "assets", "params": {"encryption": "cmk"}},
    "static-site": {"pattern": "static-site", "name": "my-site", "params": {**SITE, "include_www": True}},
    "static-site-plain": {"pattern": "static-site", "name": "docs", "params": {**SITE, "clean_urls": False}},
    "sqs-with-dlq": {"pattern": "sqs-with-dlq", "name": "orders"},
    "sqs-with-dlq-cmk": {"pattern": "sqs-with-dlq", "name": "orders", "params": {"encryption": "cmk"}},
    "dynamodb-table": {
        "pattern": "dynamodb-table",
        "name": "orders",
        "params": {"range_key": "sk", "range_type": "N", "ttl_attribute": "expires"},
    },
    "dynamodb-table-cmk": {"pattern": "dynamodb-table", "name": "events", "params": {"encryption": "cmk"}},
    "sns-sqs-fanout": {"pattern": "sns-sqs-fanout", "name": "events", "params": {"queues": 3}},
    "sns-sqs-fanout-cmk": {"pattern": "sns-sqs-fanout", "name": "events", "params": {"queues": 1, "encryption": "cmk"}},
    "lambda-http-api": {"pattern": "lambda-http-api", "name": "hello"},
    "lambda-http-api-s3": {
        "pattern": "lambda-http-api",
        "name": "hello",
        "params": {"runtime": "nodejs22.x", "auth": "none", "s3_bucket": "my-code-bucket", "s3_key": "hello/v1.zip"},
    },
    "budget-alarm": {"pattern": "budget-alarm", "name": "monthly-cap", "params": BUDGET},
    "github-oidc-deploy-role": {"pattern": "github-oidc-deploy-role", "name": "site-deploy", "params": OIDC},
    "github-oidc-deploy-role-existing-provider": {
        "pattern": "github-oidc-deploy-role",
        "name": "site-deploy",
        "params": {**OIDC, "create_provider": False},
    },
    "vpc-private-subnets": {"pattern": "vpc-private-subnets", "name": "net"},
    "vpc-private-subnets-nat": {
        "pattern": "vpc-private-subnets",
        "name": "net",
        "params": {"nat_gateway": True, "azs": 3, "cidr": "10.20.0.0/16", "flow_log_retention_days": 90},
    },
    "rds-postgres": {"pattern": "rds-postgres", "name": "appdb", "params": DB},
    "rds-postgres-cmk": {
        "pattern": "rds-postgres",
        "name": "appdb",
        "params": {**DB, "encryption": "cmk", "multi_az": True, "engine_version": "17", "storage_gb": 100},
    },
    "ecs-fargate-service": {"pattern": "ecs-fargate-service", "name": "web", "params": SERVICE},
    "ecs-fargate-service-full": {
        "pattern": "ecs-fargate-service",
        "name": "web",
        "params": {
            **SERVICE,
            "size": "medium",
            "desired_count": 2,
            "allowed_source_sg": "sg-0abc9999",
            "ecr_repository_arn": "arn:aws:ecr:us-east-1:123456789012:repository/web",
            "task_actions": ["s3:GetObject"],
            "task_resources": ["arn:aws:s3:::data-bucket/*"],
            "readonly_root": False,
        },
    },
    "cloudtrail-baseline": {"pattern": "cloudtrail-baseline", "name": "audit"},
    "cloudtrail-baseline-cmk": {
        "pattern": "cloudtrail-baseline",
        "name": "audit",
        "params": {"encryption": "cmk", "multi_region": False, "data_event_buckets": ["arn:aws:s3:::my-data"]},
    },
}
REQUIRED = {
    "static-site": SITE,
    "budget-alarm": BUDGET,
    "github-oidc-deploy-role": OIDC,
    "rds-postgres": DB,
    "ecs-fargate-service": SERVICE,
}
INJECTIONS = [
    'x"}\nresource "aws_iam_user" "evil" {',
    "a${b}",
    "a%{if true}x%{endif}",
    "a`b`",
    "a\nb",
    'a"b',
    "a'b",
    "a\\b",
    "a\u2028b",
    "a\x00b",
    "abc\n",
    "../x",
    "é",
    "",
    "*",
]
NAME_ONLY = ["UPPER", "a--b", "a-", "-a"]  # fine as an attribute name, not as a resource name
COMPLIANCE = re.compile(r"complian|\bCIS\b|\bSOC\b|HIPAA|\bPCI\b|hardened|certified|guarantee", re.I)


def out(spec, fmt):
    return render_blueprint(spec, fmt)


def formats_for(spec):
    return ("tf", "yaml", "json", "ts")


def check_all(test, spec):
    """Render every format and run the structural checks. Returns the four texts."""
    tf = out({**spec, "target": "aws-terraform"}, "tf")
    yaml = out({**spec, "target": "aws-cfn"}, "yaml")
    js = out({**spec, "target": "aws-cfn"}, "json")
    ts = out({**spec, "target": "aws-cdk"}, "ts")
    check.check_hcl(tf)
    check.check_cdk(ts)
    check.check_cfn(json.loads(js))
    test.assertEqual(check.parse_yaml(yaml), json.loads(js), "the YAML and the JSON must hold the same template")
    return tf, yaml, js, ts


class Contract(unittest.TestCase):
    def test_kit(self):
        check_jig(registry.get("blueprint"), fuzz=300)

    def test_every_case_passes_the_structural_checks(self):
        for name, spec in CASES.items():
            with self.subTest(name):
                check_all(self, spec)

    def test_every_pattern_has_a_case(self):
        self.assertEqual({s["pattern"] for s in CASES.values()}, set(PATTERNS))

    def test_golden_files(self):
        update = os.environ.get("JIGSTORE_UPDATE_GOLDEN")
        GOLDEN.mkdir(parents=True, exist_ok=True)
        for name, spec in CASES.items():
            for fmt, target in (("tf", "aws-terraform"), ("yaml", "aws-cfn"), ("ts", "aws-cdk")):
                path = GOLDEN / f"{name}.{fmt}"
                # the version is masked so a release bump does not break the golden files
                text = out({**spec, "target": target}, fmt).replace(f"blueprint {__version__}", "blueprint VERSION")
                if update:
                    path.write_text(text, encoding="utf-8", newline="\n")
                with self.subTest(path.name):
                    self.assertEqual(
                        path.read_text(encoding="utf-8"), text, "run with JIGSTORE_UPDATE_GOLDEN=1 to refresh"
                    )

    def test_header_on_every_output(self):
        for name, spec in CASES.items():
            for text in check_all(self, spec):
                with self.subTest(name):
                    self.assertIn("Starting point. Review before you deploy.", text)
                    self.assertRegex(text, r"(#|//) Starting point") if text.startswith(("#", "//")) else None
                    self.assertIn("jigstore blueprint", text)
                    self.assertRegex(text, r"spec hash [0-9a-f]{12}")
                    self.assertRegex(text, r"(?i)cost\W+(free|low|paid)")
                    self.assertIsNone(COMPLIANCE.search(text))

    def test_deterministic_and_hash_follows_the_spec(self):
        a = out(CASES["sqs-with-dlq"], "tf")
        self.assertEqual(a, out(json.dumps(CASES["sqs-with-dlq"]), "tf"))
        b = out({**CASES["sqs-with-dlq"], "params": {"max_receive": 6}}, "tf")
        self.assertNotEqual(a.splitlines()[0], b.splitlines()[0])


class SecurityProperties(unittest.TestCase):
    """Asserted on the neutral model, so they hold for every output language."""

    def plan(self, name):
        n = normalize(CASES[name], "tf")
        return build(n)

    def test_buckets_are_private_with_tls_policy_and_encryption(self):
        for name in CASES:
            plan = self.plan(name)
            buckets = [r for r in plan.resources if r.kind == "bucket"]
            policies = [r for r in plan.resources if r.kind == "bucket_policy"]
            for b in buckets:
                with self.subTest(name):
                    mine = [p for p in policies if p.props["bucket"].res == b.name]
                    self.assertTrue(
                        any(
                            s["Sid"] == "TlsOnly" and s["Effect"] == "Deny" for p in mine for s in p.props["statements"]
                        )
                    )
        self.assertEqual(self.plan("static-site").cost, "low")

    def test_private_bucket_text_sets_the_properties(self):
        tf, yaml, js, ts = check_all(self, CASES["private-bucket"])
        for key in ("block_public_acls", "block_public_policy", "ignore_public_acls", "restrict_public_buckets"):
            self.assertRegex(tf, rf"{key}\s+= true")
        self.assertIn("BucketOwnerEnforced", tf)
        self.assertIn("AES256", tf)
        self.assertIn('"aws:SecureTransport" = "false"', tf)
        self.assertIn("prevent_destroy = true", tf)
        for line in (
            "blockPublicAccess: s3.BlockPublicAccess.BLOCK_ALL",
            "enforceSSL: true",
            "versioned: true",
            "s3.BucketEncryption.S3_MANAGED",
            "BUCKET_OWNER_ENFORCED",
            "cdk.RemovalPolicy.RETAIN",
        ):
            self.assertIn(line, ts)
        t = json.loads(js)["Resources"]["Bucket"]
        self.assertEqual(t["DeletionPolicy"], "Retain")

    def test_no_wildcards_outside_the_allowlist(self):
        for name in CASES:
            for r in self.plan(name).resources:
                for st in r.props.get("statements", []):
                    with self.subTest(f"{name} {r.name}"):
                        acts = st["Action"] if isinstance(st["Action"], list) else [st["Action"]]
                        self.assertNotIn("*", acts)
                        if r.kind != "kms_key":
                            if st["Action"] != ["ecr:GetAuthorizationToken"]:  # the one documented exception
                                self.assertNotEqual(st["Resource"], "*")
                                self.assertNotIn("*", st["Resource"] if isinstance(st["Resource"], list) else [])
                            if st["Effect"] == "Allow":
                                self.assertNotEqual(st.get("Principal"), "*")
                                self.assertFalse(any(a.endswith(":*") for a in acts))

    def test_check_plan_rejects_a_wildcard_and_a_missing_policy(self):
        from jigstore.blueprint.model import Plan, Ref, Resource, check_plan

        bucket = Resource("bucket", "b", {})
        allow = {"Effect": "Allow", "Principal": {"AWS": "x"}, "Action": "*", "Resource": "x"}
        for res in (
            [bucket],
            [Resource("bucket_policy", "p", {"bucket": Ref("b"), "statements": [allow]})],
            [Resource("queue_policy", "p", {"queue": Ref("zzz"), "statements": []})],
        ):
            with self.assertRaises(SpecError):
                check_plan(Plan(res, "free", [], [], ""))

    def test_cmk_flips_cost_to_low_and_adds_a_rotating_key(self):
        for name in ("private-bucket", "sqs-with-dlq", "dynamodb-table"):
            plain, cmk = CASES[name], {"pattern": name, "name": "xx", "params": {"encryption": "cmk"}}
            self.assertEqual(
                build(normalize({**plain, "params": {}}, "tf")).cost, "free" if name != "dynamodb-table" else "low"
            )
            plan = build(normalize(cmk, "tf"))
            self.assertEqual(plan.cost, "low")
            self.assertTrue(any("KMS" in d for d in plan.drivers))
            self.assertRegex(out(cmk, "tf"), r"enable_key_rotation\s+= true")
            self.assertTrue(
                json.loads(out({**cmk, "target": "aws-cfn"}, "json"))["Resources"]["Key"]["Properties"][
                    "EnableKeyRotation"
                ]
            )

    def test_dynamodb_without_pitr_is_free(self):
        spec = {"pattern": "dynamodb-table", "name": "tt", "params": {"pitr": False}}
        self.assertEqual(build(normalize(spec, "tf")).cost, "free")

    def test_known_traps(self):
        tf, _, js, _ = check_all(self, CASES["static-site"])
        cfn = json.loads(js)["Resources"]
        self.assertIn("provider                  = aws.us_east_1", tf)  # the certificate must live in us-east-1
        self.assertIn("depends_on = [aws_s3_bucket_public_access_block.site_bucket]", tf)
        self.assertIn("TLSv1.2_2021", tf)
        self.assertEqual(
            cfn["Dist"]["Properties"]["DistributionConfig"]["ViewerCertificate"]["MinimumProtocolVersion"],
            "TLSv1.2_2021",
        )
        self.assertEqual(cfn["Oac"]["Properties"]["OriginAccessControlConfig"]["SigningBehavior"], "always")
        self.assertEqual(
            cfn["Dist"]["Properties"]["DistributionConfig"]["Origins"][0]["S3OriginConfig"],
            {"OriginAccessIdentity": ""},
        )
        arn = cfn["SitePolicy"]["Properties"]["PolicyDocument"]["Statement"][0]["Condition"]["StringEquals"][
            "AWS:SourceArn"
        ]
        self.assertIn(
            {"Ref": "Dist"}, arn["Fn::Join"][1]
        )  # the distribution ARN comes from the distribution, not a guess
        self.assertEqual(len(cfn["Cert"]["Properties"]["DomainValidationOptions"]), 2)


class NewPatterns(unittest.TestCase):
    def test_cost_flags(self):
        want = {
            "sns-sqs-fanout": "free",
            "sns-sqs-fanout-cmk": "low",
            "lambda-http-api": "low",
            "budget-alarm": "free",
            "github-oidc-deploy-role": "free",
        }
        for name, flag in want.items():
            plan = build(normalize(CASES[name], "tf"))
            self.assertEqual(plan.cost, flag, name)
            self.assertTrue(plan.drivers, name)

    def test_fanout_has_a_dead_letter_queue_and_policy_per_queue(self):
        for n in (1, 3, 10):
            spec = {"pattern": "sns-sqs-fanout", "name": "ev", "params": {"queues": n}}
            plan = build(normalize(spec, "tf"))
            queues = [r for r in plan.resources if r.kind == "queue"]
            self.assertEqual(len(queues), 2 * n)
            self.assertEqual(len([r for r in plan.resources if r.kind == "subscription"]), n)
            self.assertEqual(len([q for q in queues if q.props["dead_letter"] is not None]), n)
            _, _, js, ts = check_all(self, spec)
            self.assertEqual(ts.count("addSubscription"), n)
            allow = json.loads(js)["Resources"]["Q1Policy"]["Properties"]["PolicyDocument"]["Statement"][0]
            self.assertEqual(allow["Condition"]["ArnEquals"]["aws:SourceArn"], {"Ref": "Topic"})

    def test_lambda_role_only_writes_its_own_logs(self):
        tf, _, js, ts = check_all(self, CASES["lambda-http-api"])
        role = json.loads(js)["Resources"]["Role"]["Properties"]
        self.assertEqual(len(role["Policies"]), 1)
        st = role["Policies"][0]["PolicyDocument"]["Statement"]
        self.assertEqual(len(st), 1)
        self.assertEqual(st[0]["Action"], ["logs:CreateLogStream", "logs:PutLogEvents"])
        self.assertEqual(st[0]["Resource"]["Fn::Join"][1][-3:], [":log-group:/aws/lambda/", "hello", ":*"])
        self.assertNotIn("AWSLambdaBasicExecutionRole", tf + js + ts)
        self.assertEqual(json.loads(js)["Resources"]["ApiRoute"]["Properties"]["AuthorizationType"], "AWS_IAM")
        self.assertIn("HttpIamAuthorizer", ts)
        self.assertIn("zip", tf)  # the inline stub is zipped by Terraform
        open_api = out({**CASES["lambda-http-api"], "params": {"auth": "none"}}, "ts")
        self.assertIn("anyone on the internet", open_api)
        self.assertNotIn("HttpIamAuthorizer", open_api)

    def test_lambda_s3_code(self):
        tf, _, js, ts = check_all(self, CASES["lambda-http-api-s3"])
        self.assertNotIn("archive_file", tf)
        self.assertEqual(json.loads(js)["Resources"]["Fn"]["Properties"]["Code"]["S3Key"], "hello/v1.zip")
        self.assertIn("Code.fromBucket", ts)

    def test_oidc_trust_is_pinned(self):
        tf, _, js, ts = check_all(self, CASES["github-oidc-deploy-role"])
        trust = json.loads(js)["Resources"]["Role"]["Properties"]["AssumeRolePolicyDocument"]["Statement"][0]
        eq = trust["Condition"]["StringEquals"]
        self.assertEqual(eq["token.actions.githubusercontent.com:sub"], "repo:jigstore/site:ref:refs/heads/main")
        self.assertEqual(eq["token.actions.githubusercontent.com:aud"], "sts.amazonaws.com")
        self.assertNotIn("StringLike", json.dumps(trust))
        self.assertIn("repo:jigstore/site:ref:refs/heads/main", tf + ts)
        perms = json.loads(js)["Resources"]["Role"]["Properties"]["Policies"][0]["PolicyDocument"]["Statement"][0]
        self.assertEqual(perms["Action"], OIDC["actions"])
        self.assertEqual(perms["Resource"], OIDC["resources"])
        existing = json.loads(out({**CASES["github-oidc-deploy-role-existing-provider"], "target": "aws-cfn"}, "json"))
        self.assertNotIn("Provider", existing["Resources"])

    def test_budget_has_two_email_alerts(self):
        _, _, js, ts = check_all(self, CASES["budget-alarm"])
        notes = json.loads(js)["Resources"]["Budget"]["Properties"]["NotificationsWithSubscribers"]
        self.assertEqual([n["Notification"]["NotificationType"] for n in notes], ["ACTUAL", "FORECASTED"])
        self.assertIn("me@example.com", ts)


def tpl(name, fmt="json"):
    return json.loads(out({**CASES[name], "target": "aws-cfn"}, fmt))["Resources"]


class NetworkAndData(unittest.TestCase):
    """Item C: vpc, rds, ecs and cloudtrail."""

    def kinds(self, name):
        return [r.kind for r in build(normalize(CASES[name], "tf")).resources]

    def test_cost_flags_and_paid_is_loud(self):
        want = {
            "vpc-private-subnets": "low",
            "vpc-private-subnets-nat": "paid",
            "rds-postgres": "paid",
            "ecs-fargate-service": "paid",
            "cloudtrail-baseline": "free",
            "cloudtrail-baseline-cmk": "paid",  # data events are billed
        }
        for name, flag in want.items():
            plan = build(normalize(CASES[name], "tf"))
            self.assertEqual(plan.cost, flag, name)
            texts = check_all(self, CASES[name])
            for text in texts:
                with self.subTest(name):
                    self.assertEqual("COST: paid" in text, flag == "paid")
            if flag == "paid":
                for text in texts:
                    self.assertRegex(text.split("\n", 4)[2], r"COST: paid\. .*Drivers: ")
                brief = registry.get("blueprint").brief(CASES[name], "tf").splitlines()
                self.assertEqual(len(brief), 3)
                self.assertTrue(brief[1].startswith("COST: paid ("), brief[1])
                self.assertNotRegex(" ".join(plan.drivers), r"\$|\d+ ?(USD|dollars)")
        nat = build(normalize(CASES["vpc-private-subnets-nat"], "tf"))
        self.assertTrue(any("NAT gateway" in d for d in nat.drivers))
        self.assertIn(
            "COST: paid", tpl("rds-postgres", "json") and out({**CASES["rds-postgres"], "target": "aws-cfn"}, "json")
        )

    def test_cli_and_mcp_say_paid(self):
        err = io.StringIO()
        with redirect_stderr(err), redirect_stdout(io.StringIO()):
            main(["blueprint", json.dumps(CASES["rds-postgres"])])
        self.assertIn("COST: paid", err.getvalue())
        with tempfile.TemporaryDirectory() as d:
            os.environ["JIGSTORE_OUT_DIR"] = d
            try:
                text = call_jig({"jig": "blueprint", "spec": CASES["ecs-fargate-service"]})[0]["text"]
            finally:
                del os.environ["JIGSTORE_OUT_DIR"]
        self.assertEqual(len(text.splitlines()), 4)
        self.assertIn("COST: paid", text.splitlines()[2])

    def test_vpc_defaults_have_no_internet_path(self):
        kinds = self.kinds("vpc-private-subnets")
        for gone in ("nat", "igw", "eip"):
            self.assertNotIn(gone, kinds)
        self.assertEqual(kinds.count("subnet"), 2)
        self.assertEqual(kinds.count("vpc_endpoint"), 2)
        self.assertEqual(kinds.count("default_sg"), 1)
        tf, _, js, ts = check_all(self, CASES["vpc-private-subnets"])
        self.assertNotIn("Nat", " ".join(tpl("vpc-private-subnets")))
        self.assertIn("natGateways: 0", ts)
        self.assertIn("restrictDefaultSecurityGroup: true", ts)
        self.assertIn("PRIVATE_ISOLATED", ts)
        self.assertRegex(tf, r'resource "aws_default_security_group" "default_sg" \{\n  vpc_id = aws_vpc.vpc.id\n\}')
        self.assertNotIn("0.0.0.0/0", tf + js + ts)
        res = tpl("vpc-private-subnets")
        self.assertEqual(res["FlowLogs"]["Properties"]["RetentionInDays"], 14)
        self.assertIn("KmsKeyId", res["FlowLogs"]["Properties"])
        self.assertIn("encryptionKey: key", ts)
        self.assertEqual(res["FlowLog"]["Properties"]["TrafficType"], "ALL")
        self.assertIn(
            "CloudFormation cannot empty the default security group", out(CASES["vpc-private-subnets"], "yaml")
        )

    def test_vpc_nat_is_opt_in_and_azs_are_bounded(self):
        kinds = self.kinds("vpc-private-subnets-nat")
        self.assertEqual((kinds.count("nat"), kinds.count("igw"), kinds.count("eip")), (1, 1, 1))
        self.assertEqual(kinds.count("subnet"), 4)  # three private and one public
        tf, _, js, ts = check_all(self, CASES["vpc-private-subnets-nat"])
        self.assertIn("natGateways: 1", ts)
        self.assertIn("10.20.240.0/24", tf)
        res = tpl("vpc-private-subnets-nat")
        self.assertEqual(res["PublicRoute"]["DependsOn"], "IgwAttachment")
        self.assertEqual(res["NatIp"]["DependsOn"], "IgwAttachment")
        for azs in (1, 4):
            with self.assertRaises(SpecError):
                out({"pattern": "vpc-private-subnets", "name": "nn", "params": {"azs": azs}}, "tf")
        for cidr in (
            "10.0.0.0/8",
            "192.168.0.0/16",
            "10.256.0.0/16",
            "10.0.0.0/24",
            "10.0.1.0/16",
            "10.0.0.0/16 ",
            "010.0.0.0/16",
        ):
            with self.subTest(cidr), self.assertRaises(SpecError):
                out({"pattern": "vpc-private-subnets", "name": "nn", "params": {"cidr": cidr}}, "tf")
        for cidr in ("10.0.0.0/16", "10.255.0.0/16", "10.7.0.0/16"):
            check.check_hcl(out({"pattern": "vpc-private-subnets", "name": "nn", "params": {"cidr": cidr}}, "tf"))

    def test_rds_is_private_encrypted_and_has_no_password(self):
        for name in ("rds-postgres", "rds-postgres-cmk"):
            tf, yaml, js, ts = check_all(self, CASES[name])
            db = tpl(name)["Db"]["Properties"]
            self.assertIs(db["PubliclyAccessible"], False)
            self.assertIs(db["StorageEncrypted"], True)
            self.assertIs(db["ManageMasterUserPassword"], True)
            self.assertIs(db["DeletionProtection"], True)
            self.assertGreaterEqual(db["BackupRetentionPeriod"], 1)
            self.assertEqual(tpl(name)["Params"]["Properties"]["Parameters"], {"rds.force_ssl": "1"})
            self.assertEqual(tpl(name)["Db"]["DeletionPolicy"], "Snapshot")
            for text in (tf, yaml, js, ts):
                self.assertNotRegex(text, r"(?<!manage_)(?<!Manage)(?<!manage)master_?user_?password")
                self.assertNotRegex(text, r"(?i)\bpassword\b\s*[=:]")
            self.assertIn("rds.force_ssl", tf)
            self.assertIn("manage_master_user_password", tf)
            self.assertIn("rds.CfnDBInstance", ts)
        self.assertNotIn("KmsKeyId", tpl("rds-postgres")["Db"]["Properties"])
        self.assertIn("KmsKeyId", tpl("rds-postgres-cmk")["Db"]["Properties"])
        self.assertEqual(tpl("rds-postgres-cmk")["Db"]["Properties"]["MultiAZ"], True)
        sg = tpl("rds-postgres")["DbSg"]["Properties"]
        self.assertEqual(sg["SecurityGroupIngress"][0]["SourceSecurityGroupId"], "sg-0abc1234")
        self.assertNotIn("CidrIp", sg["SecurityGroupIngress"][0])

    def test_rds_needs_its_network_params(self):
        base = {"pattern": "rds-postgres", "name": "dd"}
        bad = [
            {},
            {"vpc_id": "vpc-0abc1234"},
            {**DB, "subnet_ids": ["subnet-0abc1234"]},
            {**DB, "subnet_ids": ["subnet-0abc1234"] * 7},
            {**DB, "subnet_ids": "subnet-0abc1234"},
            {**DB, "vpc_id": "vpc-*"},
            {**DB, "client_sg": "0.0.0.0/0"},
            {**DB, "client_sg": "*"},
            {**DB, "instance_class": "db.x1.32xlarge"},
            {**DB, "storage_gb": 19},
            {**DB, "backup_retention_days": 0},
            {**DB, "backup_retention_days": 36},
            {**DB, "db_name": "1app"},
            {**DB, "publicly_accessible": True},
            {**DB, "password": "x"},
        ]
        for params in bad:
            with self.subTest(params=params), self.assertRaises(SpecError):
                out({**base, "params": params}, "tf")

    def test_ecs_is_private_with_a_small_task_role(self):
        tf, _, js, ts = check_all(self, CASES["ecs-fargate-service"])
        res = tpl("ecs-fargate-service")
        net = res["Service"]["Properties"]["NetworkConfiguration"]["AwsvpcConfiguration"]
        self.assertEqual(net["AssignPublicIp"], "DISABLED")
        self.assertIn("assign_public_ip = false", tf)
        task = res["TaskRole"]["Properties"]
        self.assertNotIn("Policies", task)  # no permissions at all by default
        self.assertEqual(
            res["ExecRole"]["Properties"]["Policies"][0]["PolicyDocument"]["Statement"][0]["Action"],
            ["logs:CreateLogStream", "logs:PutLogEvents"],
        )
        self.assertNotIn("SecurityGroupIngress", res["SvcSg"]["Properties"])
        self.assertEqual(res["SvcSg"]["Properties"]["SecurityGroupEgress"][0]["FromPort"], 443)
        self.assertEqual(res["Service"]["DependsOn"], ["TaskLogs"])
        cdef = res["Task"]["Properties"]["ContainerDefinitions"][0]
        self.assertIs(cdef["ReadonlyRootFilesystem"], True)
        self.assertEqual(cdef["LogConfiguration"]["LogDriver"], "awslogs")
        self.assertIn("readonlyRootFilesystem = true", tf)
        self.assertIn("ecs.CfnService", ts)

    def test_ecs_full_spec_and_the_one_wildcard_exception(self):
        tf, _, js, ts = check_all(self, CASES["ecs-fargate-service-full"])
        res = tpl("ecs-fargate-service-full")
        st = res["ExecRole"]["Properties"]["Policies"][0]["PolicyDocument"]["Statement"]
        stars = [x for x in st if x["Resource"] == "*"]
        self.assertEqual([x["Action"] for x in stars], [["ecr:GetAuthorizationToken"]])
        pull = [x for x in st if x["Sid"] == "PullOneImageRepository"][0]
        self.assertEqual(pull["Resource"], "arn:aws:ecr:us-east-1:123456789012:repository/web")
        self.assertEqual(
            res["TaskRole"]["Properties"]["Policies"][0]["PolicyDocument"]["Statement"][0]["Action"], ["s3:GetObject"]
        )
        self.assertEqual(res["SvcSg"]["Properties"]["SecurityGroupIngress"][0]["SourceSecurityGroupId"], "sg-0abc9999")
        self.assertEqual(res["Task"]["Properties"]["Cpu"], "512")
        for text in (tf, js, ts):
            self.assertNotIn("Resource = *", text)
        # a wildcard with any other action is still refused
        from jigstore.blueprint.model import Resource, check_statements

        for acts in (["ecr:GetAuthorizationToken", "ecr:BatchGetImage"], ["ecr:*"], ["s3:GetObject"]):
            bad = Resource(
                "iam_role", "r", {"statements": [{"Sid": "x", "Effect": "Allow", "Action": acts, "Resource": "*"}]}
            )
            with self.assertRaises(SpecError):
                check_statements(bad)

    def test_ecs_bad_params(self):
        base = {"pattern": "ecs-fargate-service", "name": "ww"}
        bad = [
            {},
            {**SERVICE, "image": "Nginx"},
            {**SERVICE, "image": "a..b"},
            {**SERVICE, "image": "x y"},
            {**SERVICE, "image": "repo/app:latest\n"},
            {**SERVICE, "container_port": 0},
            {**SERVICE, "container_port": 65536},
            {**SERVICE, "desired_count": 11},
            {**SERVICE, "size": "huge"},
            {**SERVICE, "subnet_ids": []},
            {**SERVICE, "allowed_source_sg": "0.0.0.0/0"},
            {**SERVICE, "task_actions": ["s3:GetObject"]},
            {**SERVICE, "task_resources": ["arn:aws:s3:::b/*"]},
            {**SERVICE, "task_actions": ["s3:*"], "task_resources": ["arn:aws:s3:::b/*"]},
            {**SERVICE, "task_actions": ["s3:GetObject"], "task_resources": ["*"]},
            {**SERVICE, "ecr_repository_arn": "*"},
            {**SERVICE, "ecr_repository_arn": "arn:aws:ecr:*:123456789012:repository/web"},
        ]
        for params in bad:
            with self.subTest(params=params), self.assertRaises(SpecError):
                out({**base, "params": params}, "tf")
        ok = out({**base, "params": {**SERVICE, "public_ip": True}}, "yaml")
        self.assertIn("ENABLED", ok)
        self.assertIn(
            "public IPv4", " ".join(build(normalize({**base, "params": {**SERVICE, "public_ip": True}}, "tf")).drivers)
        )

    def test_cloudtrail_bucket_policy_and_validation(self):
        tf, _, js, ts = check_all(self, CASES["cloudtrail-baseline"])
        res = tpl("cloudtrail-baseline")
        trail = res["Trail"]["Properties"]
        self.assertIs(trail["EnableLogFileValidation"], True)
        self.assertIs(trail["IsMultiRegionTrail"], True)
        self.assertNotIn("EventSelectors", trail)  # no data events by default
        self.assertEqual(res["Trail"]["DependsOn"], ["LogsPolicy"])
        allow = [x for x in res["LogsPolicy"]["Properties"]["PolicyDocument"]["Statement"] if x["Effect"] == "Allow"]
        self.assertEqual({x["Principal"]["Service"] for x in allow}, {"cloudtrail.amazonaws.com"})
        for x in allow:
            self.assertIn("aws:SourceArn", x["Condition"]["StringEquals"])
            self.assertNotIn("*", x["Action"])
        self.assertIn('":trail/", "audit"', json.dumps(allow[0]["Condition"]))
        self.assertRegex(tf, r"depends_on\s+= \[aws_s3_bucket_policy.logs_policy\]")
        self.assertIn("enable_log_file_validation", tf)
        self.assertEqual(ts.count("addToResourcePolicy"), 2)
        self.assertIn("trail.node.addDependency(logsBucket)", ts)
        self.assertEqual(res["LogsBucket"]["DeletionPolicy"], "Retain")

    def test_cloudtrail_cmk_and_data_events(self):
        tf, _, js, ts = check_all(self, CASES["cloudtrail-baseline-cmk"])
        res = tpl("cloudtrail-baseline-cmk")
        trail = res["Trail"]["Properties"]
        self.assertIs(trail["IsMultiRegionTrail"], False)
        sel = trail["EventSelectors"][0]
        self.assertEqual(sel["DataResources"][0]["Values"], ["arn:aws:s3:::my-data/"])
        self.assertIn("KMSKeyId", trail)
        sids = [x["Sid"] for x in res["Key"]["Properties"]["KeyPolicy"]["Statement"]]
        self.assertEqual(sids, ["AccountAdmin", "TrailEncrypts", "TrailDescribesKey"])
        plan = build(normalize(CASES["cloudtrail-baseline-cmk"], "tf"))
        self.assertTrue(any("data events" in d for d in plan.drivers))
        self.assertTrue(any("KMS" in d for d in plan.drivers))
        self.assertIn("data_resource", tf)
        self.assertIn("kmsKeyId: key.keyArn", ts)

    def test_cloudtrail_bad_params(self):
        base = {"pattern": "cloudtrail-baseline", "name": "tt"}
        for params in (
            {"data_event_buckets": []},
            {"data_event_buckets": ["*"]},
            {"data_event_buckets": ["arn:aws:s3:::"]},
            {"data_event_buckets": ["arn:aws:s3:::b/*"]},
            {"data_event_buckets": ["arn:aws:s3:::b"] * 11},
            {"multi_region": "yes"},
            {"encryption": "none"},
        ):
            with self.subTest(params=params), self.assertRaises(SpecError):
                out({**base, "params": params}, "tf")

    def test_oidc_header_warns_about_an_existing_provider(self):
        self.assertIn(
            "fails if the account already has the GitHub provider", out(CASES["github-oidc-deploy-role"], "tf")
        )
        self.assertNotIn(
            "already has the GitHub provider", out(CASES["github-oidc-deploy-role-existing-provider"], "tf")
        )

    def test_cdk_checker_catches_new_mistakes(self):
        db = out({**CASES["rds-postgres"], "target": "aws-cdk"}, "ts")
        trail = out({**CASES["cloudtrail-baseline"], "target": "aws-cdk"}, "ts")
        full = out({**CASES["ecs-fargate-service-full"], "target": "aws-cdk"}, "ts")
        check.check_cdk(full)
        for bad in (
            db.replace("publiclyAccessible: false", "publiclyAccessible: true"),
            db.replace("storageEncrypted: true", "storageEncrypted: false"),
            trail.replace("enableLogFileValidation: true", "enableLogFileValidation: false"),
            full.replace("actions: ['ecr:GetAuthorizationToken']", "actions: ['ecr:BatchGetImage']"),
        ):
            with self.assertRaises(AssertionError):
                check.check_cdk(bad)

    def test_cfn_and_hcl_checkers_catch_new_mistakes(self):
        good = json.loads(out({**CASES["rds-postgres"], "target": "aws-cfn"}, "json"))
        for mutate in (
            lambda t: t["Resources"]["Db"]["Properties"].update(PubliclyAccessible=True),
            lambda t: t["Resources"]["Db"]["Properties"].update(MasterUserPassword="x"),
            lambda t: t["Resources"]["Db"]["Properties"].update(DeletionProtection=False),
            lambda t: t["Resources"]["DbSg"]["Properties"]["SecurityGroupIngress"][0].update(CidrIp="0.0.0.0/0"),
            lambda t: t["Resources"]["Db"].update(DependsOn="Nowhere"),
        ):
            t = json.loads(json.dumps(good))
            mutate(t)
            with self.assertRaises(AssertionError):
                check.check_cfn(t)
        tf = out(CASES["rds-postgres"], "tf")
        for bad in (
            tf.replace("publicly_accessible", "publicly_accessible = true #"),
            tf.replace("storage_encrypted  ", "storage_encrypted_x"),
            tf.replace("security_groups = ", "cidr_blocks = ", 1)
            if False
            else tf.replace("ingress {", 'ingress {\n    cidr_blocks = ["0.0.0.0/0"]'),
        ):
            with self.assertRaises(AssertionError):
                check.check_hcl(bad)


class CdkOutput(unittest.TestCase):
    def test_header_and_shape(self):
        ts = out(CASES["private-bucket"], "ts")
        self.assertTrue(ts.startswith("// Generated by jigstore blueprint"))
        self.assertIn(f"aws-cdk-lib 2, version {CDK_MIN} or newer", ts)
        self.assertIn("lib/assets-stack.ts", ts)
        self.assertIn("export class AssetsStack extends cdk.Stack", ts)
        self.assertNotIn("new cdk.App", ts)

    def test_every_queue_and_topic_enforces_tls(self):
        for name in ("sqs-with-dlq", "sns-sqs-fanout", "dynamodb-table"):
            check.check_cdk(out({**CASES[name], "target": "aws-cdk"}, "ts"))

    def test_cdk_checker_catches_mistakes(self):
        good = out(CASES["private-bucket"], "ts")
        for bad in (
            good + "}",
            good.replace("s3.BlockPublicAccess.BLOCK_ALL", "s3.BlockPublicAccess.BLOCK_ACLS"),
            good.replace("enforceSSL: true", "enforceSSL: false"),
            good.replace("import * as s3 from 'aws-cdk-lib/aws-s3';\n", ""),
            good.replace("import { Construct } from 'constructs';\n", ""),
            good.replace("bucketName: ", "bucketName: 'a"),
        ):
            with self.assertRaises(AssertionError):
                check.check_cdk(bad)
        role = out({**CASES["github-oidc-deploy-role"], "target": "aws-cdk"}, "ts")
        for bad in (role.replace("'s3:PutObject'", "'*'", 1), role.replace("'arn:aws:s3:::my-site-bucket/*'", "'*'")):
            with self.assertRaises(AssertionError):
                check.check_cdk(bad)

    def test_text_in_template_literals_keeps_its_indent(self):
        ts = out(CASES["lambda-http-api"], "ts")
        self.assertIn("\n\ndef handler(event, context):\n    return {", ts)


class Inputs(unittest.TestCase):
    def test_name_rules(self):
        base = {"pattern": "sqs-with-dlq"}
        for ok in ("ab", "a" * 41, "a-b-c1"):
            out({**base, "name": ok}, "tf")
        for bad in ("a", "a" * 42, "A", "1a", "a_b", "a--b", "a-", None, 5, ["a"], {"a": 1}, True):
            with self.assertRaises(SpecError, msg=repr(bad)):
                out({**base, "name": bad}, "tf")

    def test_injection_in_every_string_is_refused(self):
        for pname, pat in PATTERNS.items():
            base = {"pattern": pname, "name": "ok", "params": dict(REQUIRED.get(pname, {}))}
            for payload in INJECTIONS + NAME_ONLY:
                for sub in (p.name for p in pat.params if p.kind == "list" and payload in INJECTIONS):
                    spec = json.loads(json.dumps(base))
                    spec["params"][sub] = [payload]
                    with self.subTest(pname, list=sub, payload=payload), self.assertRaises(SpecError):
                        out(spec, "ts")
                places = [("name", None)] + [("params", p.name) for p in pat.params if payload in INJECTIONS]
                for top, sub in places:
                    spec = json.loads(json.dumps(base))
                    if sub is None:
                        spec[top] = payload
                    else:
                        spec["params"][sub] = payload
                    for fmt in ("tf", "yaml", "json", "ts"):
                        with self.subTest(pname, top=top, sub=sub, payload=payload, fmt=fmt):
                            with self.assertRaises(SpecError):
                                out(spec, fmt)
                for spec in (
                    ()
                    if payload in NAME_ONLY
                    else (
                        {**base, "target": payload},
                        {**base, "pattern": payload},
                        {**base, payload: 1},
                        {**base, "params": {**base["params"], payload: 1}},
                    )
                ):
                    with self.subTest(pname, payload=payload):
                        with self.assertRaises(SpecError):
                            out(spec, "tf")

    def test_numbers_and_bools_are_bounded_and_typed(self):
        for pname, pat in PATTERNS.items():
            base = {"pattern": pname, "name": "ok", "params": dict(REQUIRED.get(pname, {}))}
            for p in pat.params:
                cases = {
                    "int": [
                        (p.lo - 1, False),
                        (p.hi + 1, False),
                        (p.lo, True),
                        (p.hi, True),
                        (True, False),
                        (1.5, False),
                        ("3", False),
                        (None, False),
                        (10**30, False),
                    ]
                }
                if p.kind == "intenum":
                    cases["intenum"] = [(c, True) for c in p.choices] + [
                        (max(p.choices) + 1, False),
                        (True, False),
                        ("7", False),
                        (None, False),
                    ]
                cases["bool"] = [(1, False), ("true", False), (None, False), (True, True), (False, True)]
                cases["enum"] = [(c, True) for c in p.choices] + [
                    ("nope", False),
                    (1, False),
                    (["S"], False),
                    ({}, False),
                ]
                for value, good in cases.get(p.kind, []):
                    spec = json.loads(json.dumps(base))
                    spec["params"][p.name] = value
                    with self.subTest(pname, param=p.name, value=value):
                        if good:
                            check.check_hcl(out(spec, "tf"))
                            check.check_cdk(out(spec, "ts"))
                        else:
                            with self.assertRaises(SpecError):
                                out(spec, "tf")

    def test_other_bad_shapes(self):
        bad = [
            {"pattern": "sqs-with-dlq", "name": "ok", "params": []},
            {"pattern": "sqs-with-dlq", "name": "ok", "params": "x"},
            {"pattern": "static-site", "name": "ok"},
            {"pattern": "static-site", "name": "ok", "params": {"domain": "example.com"}},
            {"pattern": "static-site", "name": "ok", "params": {**SITE, "domain": "Example.com"}},
            {"pattern": "static-site", "name": "ok", "params": {**SITE, "domain": "a.b" + "c" * 99 + ".com"}},
            {"pattern": "static-site", "name": "ok", "params": {**SITE, "hosted_zone_id": "z0123456789"}},
            {"pattern": "dynamodb-table", "name": "ok", "params": {"hash_key": "1a"}},
            {"pattern": "dynamodb-table", "name": "ok", "params": {"range_key": "pk"}},
            {"pattern": "nope", "name": "ok"},
            {"pattern": "budget-alarm", "name": "ok"},
            {"pattern": "budget-alarm", "name": "ok", "params": {"email": "not-an-address"}},
            {"pattern": "budget-alarm", "name": "ok", "params": {"email": "a@b.com\n"}},
            {"pattern": "github-oidc-deploy-role", "name": "ok"},
            {
                "pattern": "github-oidc-deploy-role",
                "name": "ok",
                "params": {k: v for k, v in OIDC.items() if k != "repo"},
            },
            {
                "pattern": "github-oidc-deploy-role",
                "name": "ok",
                "params": {k: v for k, v in OIDC.items() if k != "branch"},
            },
            {"pattern": "github-oidc-deploy-role", "name": "ok", "params": {**OIDC, "branch": "release/*"}},
            {"pattern": "github-oidc-deploy-role", "name": "ok", "params": {**OIDC, "branch": "*"}},
            {"pattern": "github-oidc-deploy-role", "name": "ok", "params": {**OIDC, "repo": "jigstore/*"}},
            {"pattern": "github-oidc-deploy-role", "name": "ok", "params": {**OIDC, "repo": "jigstore"}},
            {"pattern": "github-oidc-deploy-role", "name": "ok", "params": {**OIDC, "actions": []}},
            {"pattern": "github-oidc-deploy-role", "name": "ok", "params": {**OIDC, "actions": ["*"]}},
            {"pattern": "github-oidc-deploy-role", "name": "ok", "params": {**OIDC, "actions": ["s3:*"]}},
            {"pattern": "github-oidc-deploy-role", "name": "ok", "params": {**OIDC, "actions": ["s3:Get*"]}},
            {"pattern": "github-oidc-deploy-role", "name": "ok", "params": {**OIDC, "actions": "s3:PutObject"}},
            {"pattern": "github-oidc-deploy-role", "name": "ok", "params": {**OIDC, "actions": ["s3:PutObject"] * 21}},
            {"pattern": "github-oidc-deploy-role", "name": "ok", "params": {**OIDC, "resources": ["*"]}},
            {"pattern": "github-oidc-deploy-role", "name": "ok", "params": {**OIDC, "resources": ["arn:aws:s3:::*"]}},
            {
                "pattern": "github-oidc-deploy-role",
                "name": "ok",
                "params": {**OIDC, "resources": ["arn:aws:iam::*:role/x"]},
            },
            {"pattern": "github-oidc-deploy-role", "name": "ok", "params": {**OIDC, "resources": []}},
            {"pattern": "sns-sqs-fanout", "name": "ok", "params": {"queues": 11}},
            {"pattern": "sns-sqs-fanout", "name": "ok", "params": {"queues": 0}},
            {"pattern": "lambda-http-api", "name": "ok", "params": {"s3_bucket": "my-code-bucket"}},
            {"pattern": "lambda-http-api", "name": "ok", "params": {"handler": "app.main"}},
            {"pattern": "lambda-http-api", "name": "ok", "params": {"log_retention_days": 15}},
            {"pattern": "lambda-http-api", "name": "ok", "params": {"log_retention_days": True}},
            {"pattern": "lambda-http-api", "name": "ok", "params": {"log_retention_days": "14"}},
            {"name": "ok"},
            {"pattern": "private-bucket"},
            {"pattern": "private-bucket", "name": "ok", "target": "gcp"},
            {"pattern": "private-bucket", "name": "ok", "bogus": 1},
            [],
            "not json",
        ]
        for spec in bad:
            with self.subTest(spec=spec), self.assertRaises(SpecError):
                out(spec, "tf")

    def test_target_and_format_must_agree(self):
        spec = {"pattern": "private-bucket", "name": "ok"}
        with self.assertRaisesRegex(SpecError, "aws-cfn writes .yaml or .json"):
            out({**spec, "target": "aws-cfn"}, "tf")
        with self.assertRaisesRegex(SpecError, "aws-terraform writes .tf"):
            out({**spec, "target": "aws-terraform"}, "yaml")
        self.assertIn("AWSTemplateFormatVersion", out(spec, "yaml"))  # no target: the format picks it
        self.assertIn("export class OkStack extends cdk.Stack", out(spec, "ts"))  # no target: ts picks aws-cdk
        with self.assertRaisesRegex(SpecError, "aws-cdk writes .ts"):
            out({**spec, "target": "aws-cdk"}, "tf")
        with self.assertRaisesRegex(SpecError, "aws-terraform writes .tf"):
            out({**spec, "target": "aws-terraform"}, "ts")

    def test_largest_spec_is_quick(self):
        spec = {
            "pattern": "dynamodb-table",
            "name": "a" * 41,
            "params": {"hash_key": "h" * 64, "range_key": "r" * 64, "ttl_attribute": "t" * 64, "encryption": "cmk"},
        }
        start = time.perf_counter()
        check_all(self, spec)
        self.assertLess(time.perf_counter() - start, 1.0)


class Discovery(unittest.TestCase):
    def test_empty_spec_lists_patterns_and_params(self):
        jig = registry.get("blueprint")
        text = jig.listing({})
        self.assertLess(len(text), 1300)
        self.assertNotIn("max_receive", text)  # params come with {"pattern": ...}, not in the listing
        for name in PATTERNS:
            self.assertIn(name, text)
        self.assertIsNone(jig.listing({"pattern": "x"}))
        with self.assertRaisesRegex(SpecError, "private-bucket"):
            jig.render({}, "tf")

    def test_a_pattern_alone_lists_its_params(self):
        for name, pat in PATTERNS.items():
            with self.subTest(name), self.assertRaises(SpecError) as cm:
                out({"pattern": name}, "tf")
            for p in pat.params:
                self.assertIn(p.name, str(cm.exception))

    def test_missing_param_error_lists_that_patterns_params(self):
        with self.assertRaisesRegex(SpecError, r"hosted_zone_id\* a Route 53"):
            out({"pattern": "static-site", "name": "ok", "params": {"domain": "example.com"}}, "tf")
        with self.assertRaisesRegex(SpecError, 'did you mean "max_receive"'):
            out({"pattern": "sqs-with-dlq", "name": "ok", "params": {"max_recieve": 3}}, "tf")

    def test_usage_lists_names_only_and_is_small(self):
        usage = registry.get("blueprint").docs()
        self.assertLess(len(usage), 1200)
        self.assertIn("aws-cdk", usage)
        self.assertIn(CDK_MIN, usage)
        for name in PATTERNS:
            self.assertIn(name, usage)
        self.assertNotIn("hosted_zone_id", usage)


class Entrances(unittest.TestCase):
    """The same checks must hold on every path that reaches the renderer."""

    def run_mcp(self, args):
        with tempfile.TemporaryDirectory() as d:
            old = os.environ.get("JIGSTORE_OUT_DIR")
            os.environ["JIGSTORE_OUT_DIR"] = d
            try:
                return call_jig(args), d
            finally:
                if old is None:
                    del os.environ["JIGSTORE_OUT_DIR"]
                else:
                    os.environ["JIGSTORE_OUT_DIR"] = old

    def test_mcp_writes_a_file_and_replies_with_path_and_three_lines(self):
        for target, ext in (("aws-terraform", "tf"), ("aws-cfn", "yaml")):
            with tempfile.TemporaryDirectory() as d:
                os.environ["JIGSTORE_OUT_DIR"] = d
                try:
                    content = call_jig({"jig": "blueprint", "spec": {**CASES["sqs-with-dlq"], "target": target}})
                finally:
                    del os.environ["JIGSTORE_OUT_DIR"]
                lines = content[0]["text"].splitlines()
                self.assertEqual(len(lines), 4, lines)
                self.assertTrue(lines[0].endswith(f".{ext}"))
                self.assertTrue(os.path.isfile(lines[0]))
                self.assertLess(len(content[0]["text"]) - len(lines[0]), 400)

    def test_mcp_with_out_and_listing_and_errors(self):
        with tempfile.TemporaryDirectory() as d:
            os.environ["JIGSTORE_OUT_DIR"] = d
            try:
                content = call_jig({"jig": "blueprint", "spec": CASES["private-bucket"], "out": "x/bucket.yaml"})
                self.assertTrue(content[0]["text"].endswith("bucket.yaml\n" + content[0]["text"].split("\n", 1)[1]))
                check.check_cfn(check.parse_yaml(Path(d, "x", "bucket.yaml").read_text()))
                listing = call_jig({"jig": "blueprint", "spec": {}})
                self.assertIn("static-site", listing[0]["text"])
                from jigstore.mcp import ToolError

                with self.assertRaises(ToolError):
                    call_jig({"jig": "blueprint", "spec": {**CASES["private-bucket"], "name": 'x"}'}})
                with self.assertRaises(ToolError):
                    call_jig({"jig": "blueprint", "spec": CASES["private-bucket"], "out": "bucket.png"})
                self.assertEqual(os.listdir(d), ["x"])
            finally:
                del os.environ["JIGSTORE_OUT_DIR"]

    def test_mcp_over_the_wire_and_cli(self):
        msg = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": "jig", "arguments": {"jig": "blueprint", "spec": {}}},
        }
        o = io.StringIO()
        serve(io.StringIO(json.dumps(msg) + "\n"), o)
        self.assertIn("private-bucket", json.loads(o.getvalue())["result"]["content"][0]["text"])
        buf = io.StringIO()
        with redirect_stdout(buf):
            self.assertEqual(main(["blueprint", json.dumps(CASES["sqs-with-dlq"])]), 0)
        check.check_hcl(buf.getvalue())
        buf = io.StringIO()
        with redirect_stdout(buf):
            self.assertEqual(main(["blueprint", json.dumps({**CASES["sqs-with-dlq"], "target": "aws-cfn"})]), 0)
        check.check_cfn(check.parse_yaml(buf.getvalue()))
        err = io.StringIO()
        with redirect_stderr(err), redirect_stdout(io.StringIO()):
            self.assertEqual(main(["blueprint", json.dumps({**CASES["sqs-with-dlq"], "name": "a${b}"})]), 2)
        self.assertIn("error:", err.getvalue())

    def test_save_picks_the_format_from_the_extension(self):
        jig = registry.get("blueprint")
        with tempfile.TemporaryDirectory() as d:
            for ext in ("tf", "yaml", "json", "ts"):
                path = jig.save(CASES["dynamodb-table"], os.path.join(d, f"t.{ext}"))
                self.assertTrue(Path(path).read_text().strip())
            with self.assertRaises(SpecError):
                jig.save(CASES["dynamodb-table"], os.path.join(d, "t.png"))
        self.assertTrue(jig.default_name(CASES["sqs-with-dlq"]).endswith(".tf"))
        self.assertTrue(jig.default_name({**CASES["sqs-with-dlq"], "target": "aws-cfn"}).endswith(".yaml"))
        self.assertTrue(jig.default_name({**CASES["sqs-with-dlq"], "target": "aws-cdk"}).endswith(".ts"))
        self.assertTrue(jig.default_name(5).endswith(".tf"))


class Checkers(unittest.TestCase):
    """The structural checkers must fail on the mistakes they exist to catch."""

    def test_hcl_checker(self):
        good = out(CASES["private-bucket"], "tf")
        for bad in (
            good + "}",
            good.replace('"assets-', '"assets-', 1).replace("prevent_destroy = true", 'prevent_destroy = "true'),
            good.replace("aws_s3_bucket.bucket.id", "aws_s3_bucket.nope.id", 1),
            good.replace("block_public_acls       = true", "block_public_acls       = false"),
            good.replace("aws:SecureTransport", "aws:Other"),
            good + good,
        ):
            with self.assertRaises(AssertionError):
                check.check_hcl(bad)

    def test_cfn_checker(self):
        good = json.loads(out(CASES["private-bucket"], "json"))
        for mutate in (
            lambda t: t["Resources"]["Bucket"]["Properties"]["PublicAccessBlockConfiguration"].update(
                BlockPublicAcls=False
            ),
            lambda t: t["Resources"]["Policy"]["Properties"]["PolicyDocument"]["Statement"][0].update(Resource="*"),
            lambda t: t["Resources"]["Policy"]["Properties"]["PolicyDocument"]["Statement"][0].update(Action="*"),
            lambda t: t["Resources"]["Policy"]["Properties"].update(Bucket={"Ref": "Missing"}),
            lambda t: t["Resources"].pop("Policy"),
            lambda t: t["Resources"].update({"Bad-Id": t["Resources"]["Bucket"]}),
            lambda t: t["Resources"]["Bucket"].update(Type="AWS::IAM::User"),
        ):
            t = json.loads(json.dumps(good))
            mutate(t)
            with self.assertRaises(AssertionError):
                check.check_cfn(t)


if __name__ == "__main__":
    unittest.main()
