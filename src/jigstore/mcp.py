"""Thin MCP server over stdio, with no dependencies.

Dual-era: answers the legacy `initialize` handshake (protocol 2025-11-25 and earlier)
and stateless per-request `_meta` requests (2026-07-28). Tool descriptions are kept short
because a client puts them in the model's context on every turn; the full spec format is
returned only when a call fails.
"""

from __future__ import annotations

import base64
import json
import os
import sys

from . import __version__

MODERN = ["2026-07-28"]
LEGACY = ["2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05"]
SERVER_INFO = {"name": "jigstore", "version": __version__}
PV = "io.modelcontextprotocol/protocolVersion"


def tool_schema(names, extra_props=None, description=None):
    """The single `jig` tool. One tool for every jig keeps the per-turn schema cost flat."""
    props = {"jig": {"type": "string", "enum": list(names)}, "spec": {"type": "object"}}
    props.update(extra_props or {"out": {"type": "string", "description": "file path; extension picks the format"}})
    props["view"] = {"type": "boolean", "description": "also return a PNG"}
    return {
        "name": "jig",
        "description": description
        or (
            "Make a chart, table, QR code, diagram, card, barcode, calendar or IaC file from a JSON spec. "
            "Returns a path or text. "
            'Example: {"jig":"chart","spec":{"data":{"A":1,"B":2}}}. '
            "Bad specs return the full format."
        ),
        "inputSchema": {"type": "object", "properties": props, "required": ["jig", "spec"]},
    }


def _tools():
    from .registry import jigs

    return [tool_schema(jigs())]


class RpcError(Exception):
    def __init__(self, code, message, data=None):
        super().__init__(message)
        self.code, self.message, self.data = code, message, data


class ToolError(Exception):
    """A tool failed in a way the model can fix; returned as isError content."""


def _usage(name="chart"):
    from .registry import get

    return get(name).docs()


def _base_dir():
    root = os.environ.get("JIGSTORE_OUT_DIR")
    return os.path.realpath(os.path.expanduser(root)) if root else os.getcwd()


def _out_path(out, base):
    """Resolve the output path. With JIGSTORE_OUT_DIR set, writes stay inside it."""
    path = os.path.realpath(os.path.join(base, os.path.expanduser(out)))
    if os.environ.get("JIGSTORE_OUT_DIR") and os.path.commonpath([base, path]) != base:
        raise ToolError(f"error: out must be inside {base}")
    return path


def preview(jig, spec, base_dir=None) -> list:
    """A PNG preview as MCP image content, or a note saying why there is none."""
    from .chart.png import to_png
    from .chart.render import SpecError

    if "svg" not in jig.formats:
        return []
    try:
        png = to_png(jig.svg(spec, base_dir), 1.0)
    except SpecError as e:
        return [{"type": "text", "text": f"(no preview: {e})"}]
    return [{"type": "image", "mimeType": "image/png", "data": base64.b64encode(png).decode()}]


def call_jig(args: dict, ctx: dict | None = None) -> list:
    """Run any registered jig. Text outputs come back inline; everything else is written to a file."""
    from .chart.render import SpecError
    from .registry import get, jigs

    name = args.get("jig")
    if name not in jigs():
        raise ToolError(f'error: "jig" must be one of: {", ".join(jigs())}')
    jig = get(name)
    spec = args.get("spec")
    base = _base_dir()
    try:
        if isinstance(spec, str):
            spec = json.loads(spec)
        out = args.get("out")
        note = jig.listing(spec) if jig.listing and not out else None
        if note:
            content = [{"type": "text", "text": note}]
        elif not out and jig.inline:
            content = [{"type": "text", "text": jig.render(spec, jig.inline, base)}]
        else:
            path = _out_path(out or jig.default_name(spec), base)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            jig.save(spec, path, base)
            text = path
            if jig.brief:
                text += "\n" + jig.brief(spec, os.path.splitext(path)[1].lstrip(".").lower() or jig.default)
            content = [{"type": "text", "text": text}]
        if args.get("view"):
            content += preview(jig, spec, base)
        return content
    except (SpecError, ValueError, OSError) as e:
        raise ToolError(f"error: {e}\n\n{jig.docs()}") from None


def call_chart(args: dict, ctx: dict | None = None) -> list:
    return call_jig({**args, "jig": "chart"}, ctx)


# "chart" stays callable for configs written before the single "jig" tool; it is not listed.
HANDLERS = {"jig": call_jig, "chart": call_chart}
# One line per built-in jig on when to use it. Sent once at connect time, not on every turn,
# so it can say more than the tool description, which has a 150 token budget.
WHEN = {
    "chart": "numbers to compare or trend: bar, line, pie, waterfall, funnel, heatmap and more, as SVG or PNG",
    "table": "rows of data with totals or money and percent formats; Markdown comes back inline",
    "qr": "a link, text or Wi-Fi login as a scannable QR code",
    "timeline": "tasks with dates: a project plan, Gantt chart or roadmap",
    "blueprint": (
        "Terraform, CloudFormation, CDK, Bicep: AWS patterns, or bucket and queue on AWS, Azure, GCP. "
        "Review before you deploy"
    ),
    "ics": "events or contacts as a calendar file (.ics) or vCard (.vcf) people import",
    "card": "a social card, OG image, certificate or report cover from a title and a few fields",
    "barcode": 'Code 128, EAN-13 or UPC-A barcode: {"type":"ean13","value":"..."}',
    "diagram": "a flowchart, pipeline or architecture diagram from nodes and edges; .drawio output is editable",
}


def _instructions() -> str:
    from .registry import BUILTIN

    lines = [f"- {j.name}: {WHEN.get(j.name, j.summary)}" for j in BUILTIN]
    return (
        "Call the jig tool with a short JSON spec instead of writing charts, tables or other files yourself. "
        "Pick the jig by what is needed:\n" + "\n".join(lines) + "\nA bad spec returns the full format to retry with."
    )


INSTRUCTIONS = _instructions()


class Toolset:
    """What a server exposes. The hosted service passes its own toolset to reuse this protocol code.

    Each handler is called as handler(arguments, ctx) and returns MCP content, or raises ToolError.
    `tools` may be a list or a function returning one, so jigs added later still show up.
    """

    def __init__(self, tools, handlers, server_info=None, instructions=INSTRUCTIONS):
        self.tools, self.handlers = tools, handlers
        self.server_info = server_info or SERVER_INFO
        self.instructions = instructions


LOCAL = Toolset(_tools, HANDLERS)
TOOLS = _tools()  # kept for code that imported it


def handle(msg: dict, state: dict, toolset: Toolset = LOCAL):
    """Return a response dict, or None for notifications. `state` is passed to handlers as ctx."""
    method, mid = msg.get("method"), msg.get("id")
    params = msg.get("params") or {}
    if mid is None:  # notification (initialized, cancelled, ...): nothing to send
        return None
    try:
        result = dispatch(method, params, state, toolset)
        return {"jsonrpc": "2.0", "id": mid, "result": result}
    except RpcError as e:
        err = {"code": e.code, "message": e.message}
        if e.data is not None:
            err["data"] = e.data
        return {"jsonrpc": "2.0", "id": mid, "error": err}


def dispatch(method, params, state, toolset: Toolset = LOCAL):
    ts = toolset
    meta = params.get("_meta") or {}
    version = meta.get(PV)
    modern = version is not None

    if method == "initialize":
        want = params.get("protocolVersion")
        state["legacy"] = want if want in LEGACY else LEGACY[0]
        return {
            "protocolVersion": state["legacy"],
            "capabilities": {"tools": {}},
            "serverInfo": ts.server_info,
            "instructions": ts.instructions,
        }
    if method == "ping":
        return {}
    if modern and version not in MODERN:
        raise RpcError(-32022, "Unsupported protocol version", {"supported": MODERN + LEGACY, "requested": version})

    def done(r):
        if modern or method == "server/discover":
            r["resultType"] = "complete"
            r.setdefault("_meta", {})["io.modelcontextprotocol/serverInfo"] = ts.server_info
        return r

    if method == "server/discover":
        return done(
            {
                "supportedVersions": MODERN + LEGACY,
                "capabilities": {"tools": {}},
                "instructions": ts.instructions,
                "ttlMs": 3600000,
                "cacheScope": "public",
            }
        )
    if method == "tools/list":
        r = {"tools": ts.tools() if callable(ts.tools) else ts.tools}
        if modern:
            r.update(ttlMs=3600000, cacheScope="public")
        return done(r)
    if method == "tools/call":
        name = params.get("name")
        fn = ts.handlers.get(name)
        if fn is None:
            raise RpcError(-32602, f"Unknown tool: {name}")
        try:
            return done({"content": fn(params.get("arguments") or {}, state), "isError": False})
        except ToolError as e:
            return done({"content": [{"type": "text", "text": str(e)}], "isError": True})
    raise RpcError(-32601, f"Method not found: {method}")


def serve(stdin=None, stdout=None) -> int:
    if stdin is None:
        sys.stdin.reconfigure(encoding="utf-8")
        sys.stdout.reconfigure(encoding="utf-8")
    stdin, stdout = stdin or sys.stdin, stdout or sys.stdout
    state: dict = {}
    for line in stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            resp = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}
        else:
            if isinstance(msg, list):  # JSON-RPC batch (legacy clients only)
                resp = [r for r in (handle(m, state) for m in msg) if r is not None] or None
            elif isinstance(msg, dict):
                resp = handle(msg, state)
            else:
                resp = {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid Request"}}
        if resp is not None:
            stdout.write(json.dumps(resp, separators=(",", ":")) + "\n")
            stdout.flush()
    return 0


def main() -> int:
    return serve()


if __name__ == "__main__":
    raise SystemExit(main())
