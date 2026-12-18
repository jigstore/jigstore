import json
import os
import unittest
from pathlib import Path

from jigstore import __version__
from jigstore.blueprint import check
from jigstore.blueprint.clouds import aws_plan, check_cloud, cloud_plan
from jigstore.blueprint.patterns import PATTERNS
from jigstore.blueprint.render import (
    TARGETS,
    brief,
    build,
    format_for,
    list_if_empty,
    listing,
    normalize,
    render_blueprint,
)
from jigstore.chart.render import SpecError
from tests.test_blueprint import COMPLIANCE, INJECTIONS

GOLDEN = Path(__file__).parent / "golden" / "blueprint"
AZ = {"resource_group": "rg-app", "location": "westeurope"}
GCP = {"project": "my-proj-123", "location": "EU"}
PARAMS = {"azure-bicep": AZ, "azure-terraform": AZ, "gcp-terraform": GCP}
EXT = {"aws-terraform": "tf", "aws-cfn": "yaml", "aws-cdk": "ts", "azure-bicep": "bicep"}
EXT.update({"azure-terraform": "tf", "gcp-terraform": "tf"})
LISTS = {
    "both": [{"kind": "bucket", "name": "assets"}, {"kind": "queue", "name": "orders-api"}],
    "plain": [
        {"kind": "bucket", "name": "logs-archive", "versioning": False},
        {"kind": "queue", "name": "jobs", "max_receive": 10, "retention_days": 7, "visibility_timeout": 120},
    ],
    "queue": [{"kind": "queue", "name": "orders"}],
}
CLOUD_ONLY = ("azure-bicep", "azure-terraform", "gcp-terraform")


def spec(case, target, **over):
    s = {"resources": LISTS[case], "target": target, **over}
    if target in PARAMS and "params" not in over:
        s["params"] = dict(PARAMS[target])
        if case == "queue" and target == "gcp-terraform":
            s["params"] = {"project": "my-proj-123"}  # a queue alone needs no location
    return s


def out(s, target=None):
    return render_blueprint(s, EXT[target or s["target"]])


def check_text(test, target, text):
    if target == "azure-bicep":
        check.check_bicep(text)
    elif target in ("azure-terraform", "gcp-terraform"):
        check.check_cloud_hcl(text)
    elif target == "aws-terraform":
        check.check_hcl(text)
    elif target == "aws-cdk":
        check.check_cdk(text)
    else:
        check.check_cfn(check.parse_yaml(text))


class Outputs(unittest.TestCase):
    def test_every_case_and_target_passes_the_checks_and_has_a_header(self):
        for case in LISTS:
            for target in TARGETS:
                text = out(spec(case, target))
                with self.subTest(f"{case} {target}"):
                    check_text(self, target, text)
                    self.assertIn("Starting point. Review before you deploy.", text)
                    self.assertRegex(text, r"spec hash [0-9a-f]{12}")
                    self.assertRegex(text, r"(?i)cost\W+(free|low|paid)")
                    self.assertIsNone(COMPLIANCE.search(text))
                    self.assertNotIn("\u2014", text)

    def test_golden_files(self):
        update = os.environ.get("JIGSTORE_UPDATE_GOLDEN")
        for case in LISTS:
            for target in TARGETS:
                path = GOLDEN / f"resources-{case}-{target}.{EXT[target]}"
                text = out(spec(case, target)).replace(f"blueprint {__version__}", "blueprint VERSION")
                if update:
                    path.write_text(text, encoding="utf-8", newline="\n")
                with self.subTest(path.name):
                    self.assertEqual(path.read_text(encoding="utf-8"), text, "run with JIGSTORE_UPDATE_GOLDEN=1")

    def test_deterministic_and_the_hash_follows_the_spec(self):
        a = out(spec("both", "gcp-terraform"))
        self.assertEqual(a, out(json.dumps(spec("both", "gcp-terraform")), "gcp-terraform"))
        self.assertNotEqual(a.splitlines()[0], out(spec("plain", "gcp-terraform")).splitlines()[0])
        # the same list on two clouds is two different files
        self.assertNotEqual(
            out(spec("both", "azure-terraform")).splitlines()[0].split("spec hash")[1], a.split("hash")[1]
        )

    def test_aws_resources_equal_the_pattern_plans(self):
        for kind, pat, given in (("bucket", "private-bucket", {}), ("queue", "sqs-with-dlq", {"max_receive": 9})):
            plan = aws_plan([(kind, "x-y", {**self.defaults(kind), **given})])
            ref = PATTERNS[pat].build("x-y", PATTERNS[pat].resolve(given))
            self.assertEqual([r.kind for r in plan.resources], [r.kind for r in ref.resources])
            self.assertEqual([r.name for r in plan.resources], ["x_y_" + r.name for r in ref.resources])
            self.assertEqual((plan.cost, plan.drivers, plan.defaults), (ref.cost, ref.drivers, ref.defaults))
            for a, b in zip(plan.resources, ref.resources):
                if "statements" in b.props:
                    self.assertEqual(a.props["statements"][0]["Condition"], b.props["statements"][0]["Condition"])
                else:
                    self.assertEqual(
                        {k: v for k, v in a.props.items() if k != "dead_letter"},
                        {k: v for k, v in b.props.items() if k != "dead_letter"},
                    )

    def defaults(self, kind):
        from jigstore.blueprint.clouds import KINDS

        return KINDS[kind].resolve({})

    def test_adding_a_second_resource_keeps_the_first_names(self):
        one = out(spec("queue", "aws-terraform"))
        two = out({"resources": LISTS["queue"] + [{"kind": "bucket", "name": "files"}], "target": "aws-terraform"})
        for name in ("orders_dlq", "orders_main", "orders_main_policy"):
            self.assertIn(f'"{name}"', one)
            self.assertIn(f'"{name}"', two)


class SecurityDefaults(unittest.TestCase):
    """Asserted on the model, so they hold for both output languages of a cloud."""

    def plan(self, target, case="both"):
        n = normalize(spec(case, target), EXT[target])
        return build(n)

    def test_azure_model(self):
        plan = self.plan("azure-bicep")
        acct, ns = plan.resources
        self.assertEqual(acct.props["min_tls"], "1.2")
        self.assertTrue(acct.props["https_only"])
        self.assertFalse(acct.props["public_access"] or acct.props["shared_key"])
        self.assertGreaterEqual(acct.props["soft_delete_days"], 1)
        self.assertTrue(acct.props["versioning"])
        self.assertTrue(ns.props["dead_letter"])
        self.assertFalse(ns.props["local_auth"])
        self.assertEqual(plan.cost, "low")

    def test_gcp_model(self):
        b, q = self.plan("gcp-terraform").resources
        self.assertTrue(b.props["uniform_access"] and b.props["versioning"])
        self.assertEqual(b.props["public_prevention"], "enforced")
        self.assertTrue(q.props["dead_letter"])

    def test_text_sets_the_properties(self):
        bicep = out(spec("both", "azure-bicep"))
        for line in (
            "supportsHttpsTrafficOnly: true",
            "minimumTlsVersion: 'TLS1_2'",
            "allowBlobPublicAccess: false",
            "allowSharedKeyAccess: false",
            "isVersioningEnabled: true",
            "publicAccess: 'None'",
            "disableLocalAuth: true",
            "deadLetteringOnMessageExpiration: true",
        ):
            self.assertIn(line, bicep)
        tf = out(spec("both", "azure-terraform"))
        for line in ("shared_access_key_enabled       = false", 'min_tls_version                 = "TLS1_2"'):
            self.assertIn(line, tf)
        self.assertIn("local_auth_enabled  = false", tf)
        g = out(spec("both", "gcp-terraform"))
        for line in (
            "uniform_bucket_level_access = true",
            'public_access_prevention    = "enforced"',
            "dead_letter_policy",
        ):
            self.assertIn(line, g)
        self.assertEqual(g.count("expiration_policy"), 2)
        self.assertIn("roles/pubsub.publisher", g)
        self.assertNotIn("allUsers", g + bicep + tf)
        self.assertNotIn("roles/owner", g)

    def test_unversioned_bucket_has_no_version_rule(self):
        for t in CLOUD_ONLY:
            text = out(spec("plain", t))
            self.assertNotIn("expire-old-versions", text)
            self.assertNotIn("days_since_noncurrent_time", text)

    def test_check_cloud_rejects_a_loosened_default(self):
        for target, key, bad in (
            ("azure-bicep", "shared_key", True),
            ("azure-bicep", "min_tls", "1.0"),
            ("azure-bicep", "https_only", False),
            ("azure-bicep", "public_access", True),
            ("gcp-terraform", "uniform_access", False),
            ("gcp-terraform", "public_prevention", "inherited"),
        ):
            plan = self.plan(target)
            plan.resources[0].props[key] = bad
            with self.assertRaises(SpecError, msg=key):
                check_cloud(plan)
        plan = self.plan("azure-bicep")
        plan.resources[1].props["local_auth"] = True
        with self.assertRaises(SpecError):
            check_cloud(plan)

    def test_checkers_catch_a_mutated_file(self):
        bicep = out(spec("both", "azure-bicep"))
        for old, new in (
            ("allowBlobPublicAccess: false", "allowBlobPublicAccess: true"),
            ("minimumTlsVersion: 'TLS1_2'", "minimumTlsVersion: 'TLS1_0'"),
            ("parent: assetsBlob", "parent: nothing"),
            ("Microsoft.ServiceBus/namespaces@2024-01-01", "Microsoft.ServiceBus/other@2024-01-01"),
            ("    maxDeliveryCount: 5\n", "    maxDeliveryCount: 5\n  }\n"),
        ):
            with self.assertRaises(AssertionError, msg=old):
                check.check_bicep(bicep.replace(old, new, 1))
        tf = out(spec("both", "gcp-terraform"))
        for old, new in (
            ("uniform_bucket_level_access = true", "uniform_bucket_level_access = false"),
            ("google_pubsub_topic.orders_api_dlq.id", "google_pubsub_topic.nope.id"),
        ):
            with self.assertRaises(AssertionError, msg=old):
                check.check_cloud_hcl(tf.replace(old, new, 1))


class Rejections(unittest.TestCase):
    def bad(self, s, fmt="tf", text=""):
        with self.assertRaises(SpecError, msg=str(s)[:80]) as cm:
            render_blueprint(s, fmt)
        self.assertIn(text, str(cm.exception))

    def test_unsupported_and_mixed_specs(self):
        base = spec("queue", "gcp-terraform")
        self.bad({**base, "resources": [{"kind": "function", "name": "fn"}]}, text="bucket, queue")
        self.bad({**base, "pattern": "private-bucket", "name": "ab"}, text="not both")
        self.bad({"pattern": "private-bucket", "name": "ab", "target": "azure-bicep"}, "bicep", "AWS only")
        self.bad({**base, "resources": []}, text="1 to 10")
        self.bad({**base, "resources": [{"kind": "queue", "name": f"q{i}"} for i in range(11)]}, text="1 to 10")
        self.bad({**base, "resources": "x"}, text="list")
        self.bad({**base, "resources": ["x"]}, text="object")
        self.bad({**base, "resources": [{"name": "ab"}]}, text="kind")
        self.bad({**base, "resources": [{"kind": "queue"}]}, text="name")
        self.bad({**base, "resources": LISTS["both"][1:] * 2}, text="differ")

    def test_target_and_format_must_agree(self):
        self.bad(spec("both", "azure-bicep"), "tf", "writes .bicep")
        self.bad(spec("both", "azure-terraform"), "bicep", "writes .tf")
        self.bad(spec("both", "gcp-terraform"), "yaml", "writes .tf")
        self.bad(spec("both", "aws-cfn"), "bicep", "writes .yaml or .json")
        self.bad({**spec("both", "aws-cdk"), "target": "azure-cdk"}, "ts", "must be one of")
        self.bad({**spec("both", "gcp-terraform"), "target": "gcp-cdk"}, "ts", "must be one of")

    def test_cloud_inputs_are_required_and_checked(self):
        for target in CLOUD_ONLY:
            s = spec("both", target)
            self.bad({k: v for k, v in s.items() if k != "params"}, EXT[target], "required")
            for key in PARAMS[target]:
                if target == "gcp-terraform" and key == "location":
                    continue
                self.bad({**s, "params": {k: v for k, v in s["params"].items() if k != key}}, EXT[target], key)
            self.bad({**s, "params": {**s["params"], "extra": "x"}}, EXT[target], "unknown param")
        self.bad({**spec("both", "gcp-terraform"), "params": {"project": "my-proj-123"}}, text="location")
        render_blueprint({**spec("queue", "gcp-terraform"), "params": {"project": "my-proj-123"}}, "tf")
        self.bad({**spec("both", "aws-terraform"), "params": {"location": "x"}}, text="unknown param")

    def test_bad_values(self):
        for key, vals in (
            ("resource_group", ["", "a b", "a.", "x" * 91, "rg/x", "é"]),
            ("location", ["West Europe", "we", "UPPER", "a_b", "x" * 31]),
        ):
            for v in vals:
                self.bad(spec("both", "azure-terraform", params={**AZ, key: v}), "tf", key)
        for key, vals in (
            ("project", ["ab", "My-Proj", "1abc-def", "abc-", "x" * 31]),
            ("location", ["", "1x", "a_b"]),
        ):
            for v in vals:
                self.bad(spec("both", "gcp-terraform", params={**GCP, key: v}), "tf", key)
        for name in ("goog-data", "my-google-bucket"):
            self.bad({**spec("both", "gcp-terraform"), "resources": [{"kind": "queue", "name": name}]}, text="goog")
        # one name is fine on Azure, even though two hyphen variants collide
        self.bad(
            spec(
                "both", "azure-bicep", resources=[{"kind": "bucket", "name": "a-b"}, {"kind": "bucket", "name": "ab"}]
            ),
            "bicep",
            "hyphens",
        )

    def test_bounds(self):
        for kind, key, lo, hi in (
            ("bucket", "expire_old_versions_days", 0, 3650),
            ("queue", "max_receive", 5, 100),
            ("queue", "retention_days", 1, 7),
            ("queue", "visibility_timeout", 10, 300),
        ):
            for target in TARGETS:
                for v, ok in (
                    (lo, True),
                    (hi, True),
                    (lo - 1, False),
                    (hi + 1, False),
                    (True, False),
                    ("5", False),
                    (1.5, False),
                ):
                    s = spec("both", target, resources=[{"kind": kind, "name": "ab", key: v}])
                    with self.subTest(f"{target} {key} {v!r}"):
                        if ok:
                            check_text(self, target, out(s))
                        else:
                            self.bad(s, EXT[target], key)
        self.bad(
            spec("both", "gcp-terraform", resources=[{"kind": "bucket", "name": "ab", "versioning": "yes"}]),
            text="true or false",
        )
        self.bad(
            spec("both", "gcp-terraform", resources=[{"kind": "bucket", "name": "ab", "color": 1}]),
            text="unknown param",
        )

    def test_injection_fuzz(self):
        for target in TARGETS:
            for bad in INJECTIONS:
                fields = [("name", lambda v: {"resources": [{"kind": "bucket", "name": v}]})]
                fields.append(("top name", lambda v: {"name": v}))
                for key in PARAMS.get(target, {}):
                    fields.append((key, lambda v, key=key, target=target: {"params": {**PARAMS[target], key: v}}))
                for label, make in fields:
                    s = {**spec("both", target), **make(bad)}
                    with self.subTest(f"{target} {label} {bad!r}"):
                        try:
                            text = out(s)
                        except SpecError:
                            continue
                        self.fail(f"accepted: {text[:200]}")


class Discovery(unittest.TestCase):
    def test_listings(self):
        self.assertLessEqual(len(listing()), 1300)
        self.assertIn('"resources"', listing())
        text = list_if_empty({"resources": []})
        for word in ("bucket", "queue", "azure-bicep", "gcp-terraform", "resource_group", "project"):
            self.assertIn(word, text)
        self.assertLess(len(text), 1300)
        self.assertIsNone(list_if_empty({"resources": [{"kind": "queue", "name": "ab"}]}))

    def test_format_for_and_brief(self):
        self.assertEqual(format_for(spec("both", "azure-bicep")), "bicep")
        self.assertEqual(format_for(spec("both", "gcp-terraform")), "tf")
        self.assertEqual(format_for(spec("both", "aws-cdk")), "ts")
        lines = brief(spec("both", "gcp-terraform"), "tf").split("\n")
        self.assertEqual(len(lines), 3)
        self.assertTrue(lines[1].startswith("cost: low"))

    def test_target_decides_what_tf_means(self):
        a = out(spec("both", "azure-terraform"))
        g = out(spec("both", "gcp-terraform"))
        self.assertIn("azurerm", a)
        self.assertNotIn("google", a)
        self.assertIn("google", g)
        self.assertNotIn("azurerm", g)
        self.assertIn("aws_", out(spec("both", "aws-terraform")))

    def test_cloud_plans_are_pure_functions_of_the_list(self):
        n = normalize(spec("both", "azure-bicep"), "bicep")
        self.assertEqual(cloud_plan("azure-bicep", n.items).defaults, cloud_plan("azure-bicep", n.items).defaults)
