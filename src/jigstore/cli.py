"""Command line entry point. Output is kept to one short line so it costs the agent few tokens.

Every registered jig gets a subcommand: `jigstore <jig> '<spec>' [-o out.ext]`.
"""

from __future__ import annotations

import argparse
import os
import sys

from . import __version__


def _read_spec(arg: str) -> str:
    if arg == "-":
        return sys.stdin.read()
    if arg.startswith("@"):
        with open(arg[1:], encoding="utf-8") as f:
            return f.read()
    return arg


def agent_file(name: str) -> str:
    from importlib import resources

    return resources.files("jigstore").joinpath(name).read_text(encoding="utf-8")


def install_skill(folder: str) -> str:
    """Write the Agent Skill to <folder>/jigstore/SKILL.md and return that path."""
    d = os.path.join(folder, "jigstore")
    os.makedirs(d, exist_ok=True)
    path = os.path.join(d, "SKILL.md")
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(agent_file("SKILL.md"))
    return path


def _say_brief(j, spec, fmt) -> None:
    """On stderr, the jig's short summary (for blueprint: what, cost, review) so a paid cost is never missed."""
    if j.brief:
        print(j.brief(spec, fmt), file=sys.stderr)


def main(argv=None) -> int:
    from .registry import PLUGIN_ERRORS, jigs

    all_jigs = jigs()
    ap = argparse.ArgumentParser(prog="jigstore", description="Deterministic tools for AI agents.")
    ap.add_argument("--version", action="version", version=f"jigstore {__version__}")
    sub = ap.add_subparsers(dest="cmd")
    sub.add_parser("list", help="list jigs, one line each")
    sub.add_parser("mcp", help="run the MCP server on stdio")
    d = sub.add_parser("docs", help="print a jig's compact usage")
    d.add_argument("tool", choices=sorted(all_jigs))
    sub.add_parser("prompt", help="print the prompt to give an agent that uses jigstore")
    k = sub.add_parser("skill", help="install the jigstore Agent Skill into a skills folder")
    k.add_argument("-o", "--out", default=".claude/skills", help="skills folder (default .claude/skills)")
    for j in all_jigs.values():
        p = sub.add_parser(j.name, help=j.summary.split(" -> ")[0])
        p.add_argument("spec", help="JSON string, @file.json, or - for stdin")
        exts = "/".join(f".{f}" for f in j.outputs)
        if j.inline or j.file_first:
            help_out = f"output {exts}; default prints {j.inline or j.default}"
            default = None
        else:
            help_out = f"output {exts} path, or - to print {j.default}"
            default = f"{j.name}.{j.default}"
        p.add_argument("-o", "--out", default=default, help=help_out)
        p.add_argument("--scale", type=float, default=2.0, help="PNG pixel scale (default 2)")
    a = ap.parse_args(argv)
    for stream in (sys.stdin, sys.stdout):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")

    if a.cmd == "list":
        for k, j in all_jigs.items():
            print(f"{k}: {j.summary}" + ("" if j.builtin else " (plugin)"))
        for k, err in PLUGIN_ERRORS.items():
            print(f"{k}: failed to load ({err})", file=sys.stderr)
        return 0
    if a.cmd == "mcp":
        from .mcp import serve

        return serve()
    if a.cmd == "prompt":
        print(agent_file("PROMPT.md"), end="")
        return 0
    if a.cmd == "skill":
        try:
            print(install_skill(a.out))
        except OSError as e:
            print(f"error: {e}", file=sys.stderr)
            return 2
        return 0
    if a.cmd == "docs":
        print(all_jigs[a.tool].docs(), end="")
        return 0
    if a.cmd in all_jigs:
        from .chart.render import SpecError

        j = all_jigs[a.cmd]
        try:
            spec = _read_spec(a.spec)
            if a.out in (None, "-"):
                note = j.listing(spec) if j.listing else None
                if note:
                    print(note)
                    return 0
                fmt = j.inline or (j.format_for(spec) if j.format_for else j.default)
                sys.stdout.write(j.render(spec, fmt, os.getcwd()).rstrip("\n") + "\n")
                _say_brief(j, spec, fmt)
            else:
                print(j.save(spec, a.out, os.getcwd(), a.scale))
                _say_brief(j, spec, os.path.splitext(a.out)[1].lstrip(".").lower() or j.default)
        except (SpecError, OSError) as e:
            print(f"error: {e}", file=sys.stderr)
            return 2
        return 0
    ap.print_help()
    return 1
