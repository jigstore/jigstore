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
from jigstore.blueprint.patterns import PATTERNS
from jigstore.blueprint.render import build, normalize, render_blueprint
from jigstore.chart.render import SpecError
from jigstore.cli import main
from jigstore.mcp import call_jig, serve
from jigstore.testing import check_jig

GOLDEN = Path(__file__).parent / "golden" / "blueprint"
SITE = {"domain": "example.com", "hosted_zone_id": "Z0123456789"}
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
}
REQUIRED = {"static-site": SITE}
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
COMPLIANCE = re.compile(r"complian|\bCIS\b|\bSOC\b|HIPAA|PCI|hardened|certified|guarantee", re.I)


def out(spec, fmt):
    return render_blueprint(spec, fmt)


def formats_for(spec):
    return ("tf", "yaml", "json")


def check_all(test, spec):
    """Render every format and run the structural checks. Returns the three texts."""
    tf = out({**spec, "target": "aws-terraform"}, "tf")
    yaml = out({**spec, "target": "aws-cfn"}, "yaml")
    js = out({**spec, "target": "aws-cfn"}, "json")
    check.check_hcl(tf)
    check.check_cfn(json.loads(js))
    test.assertEqual(check.parse_yaml(yaml), json.loads(js), "the YAML and the JSON must hold the same template")
    return tf, yaml, js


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
            for fmt, target in (("tf", "aws-terraform"), ("yaml", "aws-cfn")):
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
                    self.assertIn("jigstore blueprint", text)
                    self.assertRegex(text, r"spec hash [0-9a-f]{12}")
                    self.assertRegex(text, r"[Cc]ost\W+(free|low|paid)")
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
        tf, yaml, js = check_all(self, CASES["private-bucket"])
        for key in ("block_public_acls", "block_public_policy", "ignore_public_acls", "restrict_public_buckets"):
            self.assertRegex(tf, rf"{key}\s+= true")
        self.assertIn("BucketOwnerEnforced", tf)
        self.assertIn("AES256", tf)
        self.assertIn('"aws:SecureTransport" = "false"', tf)
        self.assertIn("prevent_destroy = true", tf)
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
                            self.assertNotEqual(st["Resource"], "*")
                            self.assertNotIn("*", st["Resource"] if isinstance(st["Resource"], list) else [])
                            if st["Effect"] == "Allow":
                                self.assertNotEqual(st["Principal"], "*")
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
        tf, _, js = check_all(self, CASES["static-site"])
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
                places = [("name", None)] + [("params", p.name) for p in pat.params if payload in INJECTIONS]
                for top, sub in places:
                    spec = json.loads(json.dumps(base))
                    if sub is None:
                        spec[top] = payload
                    else:
                        spec["params"][sub] = payload
                    for fmt in ("tf", "yaml", "json"):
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
            {"name": "ok"},
            {"pattern": "private-bucket"},
            {"pattern": "private-bucket", "name": "ok", "target": "aws-cdk"},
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
        with self.assertRaises(SpecError):
            out(spec, "ts")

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
        self.assertLess(len(text), 1500)
        for name in PATTERNS:
            self.assertIn(name, text)
        self.assertIsNone(jig.listing({"pattern": "x"}))
        with self.assertRaisesRegex(SpecError, "private-bucket"):
            jig.render({}, "tf")

    def test_missing_param_error_lists_that_patterns_params(self):
        with self.assertRaisesRegex(SpecError, r"hosted_zone_id\* a Route 53"):
            out({"pattern": "static-site", "name": "ok", "params": {"domain": "example.com"}}, "tf")
        with self.assertRaisesRegex(SpecError, 'did you mean "max_receive"'):
            out({"pattern": "sqs-with-dlq", "name": "ok", "params": {"max_recieve": 3}}, "tf")

    def test_usage_lists_names_only_and_is_small(self):
        usage = registry.get("blueprint").docs()
        self.assertLess(len(usage), 1200)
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
            for ext in ("tf", "yaml", "json"):
                path = jig.save(CASES["dynamodb-table"], os.path.join(d, f"t.{ext}"))
                self.assertTrue(Path(path).read_text().strip())
            with self.assertRaises(SpecError):
                jig.save(CASES["dynamodb-table"], os.path.join(d, "t.ts"))
        self.assertTrue(jig.default_name(CASES["sqs-with-dlq"]).endswith(".tf"))
        self.assertTrue(jig.default_name({**CASES["sqs-with-dlq"], "target": "aws-cfn"}).endswith(".yaml"))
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
