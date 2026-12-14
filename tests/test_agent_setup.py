import contextlib
import io
import json
import os
import tempfile
import unittest

from jigstore import cli
from jigstore.mcp import INSTRUCTIONS, WHEN, handle
from jigstore.registry import BUILTIN

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def run_cli(*argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = cli.main(list(argv))
    return code, out.getvalue(), err.getvalue()


class Prompt(unittest.TestCase):
    def test_prompt_prints_and_is_small(self):
        code, out, _ = run_cli("prompt")
        self.assertEqual(code, 0)
        for j in BUILTIN:
            self.assertIn(f"jigstore {j.name}" if j.name != "chart" else "jigstore chart", out)
        self.assertLess(len(out) // 4, 400)

    def test_docs_file_contains_the_prompt(self):
        _, out, _ = run_cli("prompt")
        with open(os.path.join(ROOT, "docs", "agent-prompt.md"), encoding="utf-8") as f:
            self.assertIn(out, f.read())


class Skill(unittest.TestCase):
    def test_skill_installs(self):
        with tempfile.TemporaryDirectory() as d:
            code, out, _ = run_cli("skill", "-o", d)
            path = os.path.join(d, "jigstore", "SKILL.md")
            self.assertEqual((code, out.strip()), (0, path))
            text = open(path, encoding="utf-8").read()
            self.assertTrue(text.startswith("---\nname: jigstore\ndescription: "))
            self.assertIn("jigstore chart", text)
            self.assertEqual(run_cli("skill", "-o", d)[0], 0)  # safe to run again

    def test_skill_error_is_clean(self):
        with tempfile.NamedTemporaryFile() as f:
            code, _, err = run_cli("skill", "-o", f.name)
        self.assertEqual(code, 2)
        self.assertTrue(err.startswith("error:"))

    def test_packaged(self):
        with open(os.path.join(ROOT, "pyproject.toml"), encoding="utf-8") as f:
            toml = f.read()
        self.assertIn('"PROMPT.md", "SKILL.md"', toml)


class Instructions(unittest.TestCase):
    def test_one_line_per_jig(self):
        for j in BUILTIN:
            self.assertIn(f"- {j.name}: {WHEN[j.name]}", INSTRUCTIONS)
        self.assertEqual(set(WHEN), {j.name for j in BUILTIN})

    def test_sent_on_initialize(self):
        r = handle({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}, {})
        self.assertEqual(r["result"]["instructions"], INSTRUCTIONS)
        self.assertLess(len(json.dumps(INSTRUCTIONS)) // 4, 300)


if __name__ == "__main__":
    unittest.main()
