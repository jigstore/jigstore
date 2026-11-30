import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout

from jigstore import registry
from jigstore.chart.render import SpecError
from jigstore.cli import main
from jigstore.mcp import serve
from jigstore.testing import check_jig


def _echo(spec, fmt="txt", base_dir=None):
    if isinstance(spec, str):
        spec = json.loads(spec)
    if not isinstance(spec, dict) or not isinstance(spec.get("text"), str):
        raise SpecError('spec must be {"text": "..."}')
    if fmt == "svg":
        return f'<svg xmlns="http://www.w3.org/2000/svg"><text>{spec["text"].replace("<", "&lt;")}</text></svg>'
    return spec["text"] + "\n"


ECHO = registry.Jig(
    name="echo",
    summary="test jig",
    render=_echo,
    formats=("txt", "svg"),
    default="txt",
    example={"text": "hi"},
    usage='# echo\n\n`{"text": "..."}`\n',
)


def mcp(*msgs):
    out = io.StringIO()
    serve(io.StringIO("\n".join(json.dumps(m) for m in msgs) + "\n"), out)
    return [json.loads(line) for line in out.getvalue().splitlines()]


class Contract(unittest.TestCase):
    def test_every_builtin_jig_passes_the_kit(self):
        for jig in registry.jigs(plugins=False).values():
            with self.subTest(jig.name):
                check_jig(jig)

    def test_kit_catches_a_bad_jig(self):
        def crash(spec, fmt="svg", base_dir=None):
            if spec == registry.Jig.__name__:
                return "x"
            return spec["text"]  # TypeError/KeyError on junk instead of SpecError

        bad = registry.Jig("bad", "x", crash, ("txt",), "txt", {"text": "ok"}, usage="# bad\n")
        with self.assertRaises(AssertionError):
            check_jig(bad, fuzz=20)

    def test_png_comes_free_with_svg(self):
        self.assertEqual(ECHO.outputs, ("txt", "svg", "png"))
        self.assertEqual(ECHO.inline, "txt")


class Registered(unittest.TestCase):
    def setUp(self):
        registry.register(ECHO)

    def tearDown(self):
        registry.unregister("echo")

    def test_plugin_cannot_replace_builtin(self):
        with self.assertRaises(ValueError):
            registry.register(registry.Jig("chart", "x", _echo, ("txt",), "txt", {}))

    def test_cli_picks_it_up(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            self.assertEqual(main(["list"]), 0)
        self.assertIn("echo: test jig (plugin)", buf.getvalue())
        buf = io.StringIO()
        with redirect_stdout(buf):
            self.assertEqual(main(["echo", '{"text":"hello"}']), 0)
        self.assertEqual(buf.getvalue(), "hello\n")
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "e.svg")
            with redirect_stdout(io.StringIO()):
                self.assertEqual(main(["echo", '{"text":"hi"}', "-o", p]), 0)
            self.assertIn("<text>hi</text>", open(p).read())

    def test_mcp_picks_it_up(self):
        r = mcp(
            {"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
            {
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {"name": "jig", "arguments": {"jig": "echo", "spec": {"text": "yo"}}},
            },
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {"name": "jig", "arguments": {"jig": "echo", "spec": {}}},
            },
        )
        self.assertIn("echo", r[0]["result"]["tools"][0]["inputSchema"]["properties"]["jig"]["enum"])
        self.assertEqual(r[1]["result"]["content"][0]["text"], "yo\n")
        self.assertTrue(r[2]["result"]["isError"])
        self.assertIn("# echo", r[2]["result"]["content"][0]["text"])

    def test_builtin_only_view_hides_plugins(self):
        self.assertNotIn("echo", registry.jigs(plugins=False))
        self.assertIn("echo", registry.jigs())

    def test_unknown_jig(self):
        with self.assertRaises(SpecError):
            registry.get("nope")


if __name__ == "__main__":
    unittest.main()
