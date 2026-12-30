"""The jig registry: one place that knows every jig, so the CLI, the MCP server and the hosted
service all pick up a new jig without new code.

A jig is a `Jig` record: a name, a one-line summary, its output formats and one function,
`render(spec, fmt, base_dir) -> str`, that returns SVG or text. PNG comes for free for any jig
that renders SVG.

Built-in jigs are listed in `BUILTIN`. Other packages add jigs through the `jigstore.jigs`
entry point group; each entry point names a `Jig` (or a function returning one):

    [project.entry-points."jigstore.jigs"]
    invoice = "jigstore_invoice:JIG"

The hosted service calls `jigs(plugins=False)` so it only ever runs reviewed, built-in code.
"""

from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Callable
from dataclasses import dataclass, field
from importlib import resources

from .chart.render import SpecError

IMAGE_FORMATS = ("svg", "png")
ENTRY_POINT_GROUP = "jigstore.jigs"


@dataclass(frozen=True)
class Jig:
    """Everything the CLI, MCP server and hosted service need to know about one jig.

    render(spec, fmt, base_dir) returns SVG (fmt "svg") or text. `spec` is a dict or a JSON
    string. `base_dir` is the folder a spec may read files from; None means reading files is
    not allowed (the hosted service always passes None). Bad input raises SpecError.
    """

    name: str
    summary: str
    render: Callable[..., str]
    formats: tuple[str, ...]  # what render() accepts, e.g. ("svg",) or ("md", "svg", "html", "csv")
    default: str  # format used when none is given
    example: dict  # a small valid spec: used in docs, tests and the MCP description
    usage: str | None = None  # USAGE.md text; read from the jig's package when None
    package: str | None = None  # where USAGE.md lives, e.g. "jigstore.chart"
    builtin: bool = field(default=False, compare=False)
    # For jigs whose text output is code: write it to a file, not into the reply.
    file_first: bool = False  # the MCP server writes a file even for a text default
    format_for: Callable[..., str] | None = None  # spec -> the format to use when none is given
    brief: Callable[..., str] | None = None  # (spec, fmt) -> a few lines to return after the path
    listing: Callable[..., str | None] | None = None  # spec -> help text to return instead of rendering
    example_by_format: dict = field(
        default_factory=dict, compare=False
    )  # format -> example, where one spec cannot fit all

    @property
    def outputs(self) -> tuple[str, ...]:
        """Every format a caller can ask for, PNG included when the jig renders SVG."""
        return self.formats + (("png",) if "svg" in self.formats and "png" not in self.formats else ())

    @property
    def text_formats(self) -> tuple[str, ...]:
        """Formats returned as text (Markdown, HTML, CSV...), not as an image file."""
        return tuple(f for f in self.formats if f not in IMAGE_FORMATS)

    @property
    def inline(self) -> str | None:
        """Default format when it is text: the MCP server returns it in the reply, not as a file."""
        return self.default if self.default in self.text_formats and not self.file_first else None

    def docs(self) -> str:
        if self.usage is not None:
            return self.usage
        pkg = self.package or f"jigstore.{self.name}"
        return resources.files(pkg).joinpath("USAGE.md").read_text(encoding="utf-8")

    def svg(self, spec, base_dir=None) -> str:
        if "svg" not in self.formats:
            raise SpecError(f"{self.name} has no image output")
        return self.render(spec, "svg", base_dir)

    def to_bytes(self, spec, fmt: str, base_dir=None, scale: float = 2.0) -> bytes:
        """Render to bytes in any output format, PNG included."""
        if fmt not in self.outputs:
            raise SpecError(f"{self.name} output must be one of: {', '.join(self.outputs)}; got {fmt!r}")
        if fmt == "png":
            from .chart.png import to_png

            return to_png(self.svg(spec, base_dir), scale)
        return self.render(spec, fmt, base_dir).encode("utf-8")

    def save(self, spec, path: str, base_dir=None, scale: float = 2.0) -> str:
        """Write to path; the extension picks the format. Returns the path."""
        ext = os.path.splitext(path)[1].lower().lstrip(".") or self.default
        if ext not in self.outputs:
            want = ", ".join(f".{f}" for f in self.outputs)
            raise SpecError(f"{self.name} output must end in {want}, got {path!r}")
        data = self.to_bytes(spec, ext, base_dir, scale)
        with open(path, "wb") as f:
            f.write(data)
        return path

    def default_name(self, spec) -> str:
        """A stable file name for a spec, e.g. chart-1a2b3c4d5e.svg."""
        body = spec if isinstance(spec, str) else json.dumps(spec, sort_keys=True, default=str)
        ext = self.format_for(spec) if self.format_for else self.default
        return f"{self.name}-{hashlib.sha256(body.encode()).hexdigest()[:10]}.{ext}"


def _chart_render(spec, fmt="svg", base_dir=None):
    from .chart.render import render

    if fmt != "svg":
        raise SpecError(f"chart output must be svg or png, got {fmt!r}")
    return render(spec, base_dir)


def _qr_render(spec, fmt="svg", base_dir=None):
    from .qr.render import render_qr

    return render_qr(spec, fmt, base_dir)


def _timeline_render(spec, fmt="svg", base_dir=None):
    from .timeline.render import render_timeline

    return render_timeline(spec, fmt, base_dir)


def _diagram_render(spec, fmt="svg", base_dir=None):
    from .diagram.render import render_diagram

    return render_diagram(spec, fmt, base_dir)


def _table_render(spec, fmt="md", base_dir=None):
    from .table.render import render_table

    return render_table(spec, fmt, base_dir)


def _ics_render(spec, fmt="ics", base_dir=None):
    from .ics.render import render_calendar

    return render_calendar(spec, fmt, base_dir)


def _card_render(spec, fmt="svg", base_dir=None):
    from .card.render import render_card

    return render_card(spec, fmt, base_dir)


def _barcode_render(spec, fmt="svg", base_dir=None):
    from .barcode.render import render_barcode

    return render_barcode(spec, fmt, base_dir)


def _blueprint_render(spec, fmt="tf", base_dir=None):
    from .blueprint.render import render_blueprint

    return render_blueprint(spec, fmt, base_dir)


def _blueprint_format_for(spec):
    from .blueprint.render import format_for

    return format_for(spec)


def _blueprint_brief(spec, fmt):
    from .blueprint.render import brief

    return brief(spec, fmt)


def _blueprint_listing(spec):
    from .blueprint.render import list_if_empty

    return list_if_empty(spec)


BUILTIN: tuple[Jig, ...] = (
    Jig(
        name="chart",
        summary="12 chart types (bar, line, pie, waterfall, funnel, heatmap...) from a JSON spec -> SVG or PNG",
        render=_chart_render,
        formats=("svg",),
        default="svg",
        example={"type": "bar", "data": {"N": 12, "S": 9}},
        package="jigstore.chart",
        builtin=True,
    ),
    Jig(
        name="table",
        summary="rows or a CSV/JSON file -> Markdown, SVG, PNG, HTML or CSV, with totals, formats and sorting",
        render=_table_render,
        formats=("md", "svg", "html", "csv"),
        default="md",
        example={"rows": [{"Region": "N", "Revenue": 12}, {"Region": "S", "Revenue": 9}]},
        package="jigstore.table",
        builtin=True,
    ),
    Jig(
        name="qr",
        summary="text, a URL or Wi-Fi details -> a scannable QR code as SVG or PNG",
        render=_qr_render,
        formats=("svg",),
        default="svg",
        example={"url": "https://jigstore.dev"},
        package="jigstore.qr",
        builtin=True,
    ),
    Jig(
        name="timeline",
        summary="tasks with start and end dates -> a Gantt chart or roadmap as SVG or PNG",
        render=_timeline_render,
        formats=("svg",),
        default="svg",
        example={"tasks": [{"name": "Design", "start": "2026-01-05", "end": "2026-01-30"}]},
        package="jigstore.timeline",
        builtin=True,
    ),
    Jig(
        name="diagram",
        summary="nodes and edges -> a flowchart or architecture diagram with automatic layout, as SVG, PNG or .drawio",
        render=_diagram_render,
        formats=("svg", "drawio"),
        default="svg",
        example={"edges": ["Start -> Check -> Done", ["Check", "Fix", "no"]]},
        package="jigstore.diagram",
        builtin=True,
    ),
    Jig(
        name="blueprint",
        summary="AWS patterns, or buckets and queues for AWS, Azure and GCP -> Terraform, CloudFormation, CDK or Bicep",
        render=_blueprint_render,
        formats=("tf", "yaml", "json", "ts", "bicep"),
        default="tf",
        example={"pattern": "sqs-with-dlq", "name": "orders"},
        example_by_format={
            "bicep": {
                "resources": [{"kind": "queue", "name": "orders"}],
                "target": "azure-bicep",
                "params": {"resource_group": "rg-app", "location": "westeurope"},
            }
        },
        package="jigstore.blueprint",
        builtin=True,
        file_first=True,
        format_for=_blueprint_format_for,
        brief=_blueprint_brief,
        listing=_blueprint_listing,
    ),
    Jig(
        name="ics",
        summary="events or contacts -> a calendar file (.ics) or vCard (.vcf) that Google, Apple and Outlook import",
        render=_ics_render,
        formats=("ics", "vcf"),
        default="ics",
        example={"events": [{"title": "Kickoff", "start": "2026-03-02T10:00", "minutes": 60, "tz": "Europe/Berlin"}]},
        example_by_format={"vcf": {"contacts": [{"name": "Ana Diaz", "phones": ["+1 555 0100"]}]}},
        package="jigstore.ics",
        builtin=True,
        file_first=True,
    ),
    Jig(
        name="card",
        summary="a title and a few fields -> a social card, OG image, certificate or report cover as SVG or PNG",
        render=_card_render,
        formats=("svg",),
        default="svg",
        example={"title": "Ship faster", "subtitle": "Notes from the launch", "footer": "jigstore.dev"},
        package="jigstore.card",
        builtin=True,
    ),
    Jig(
        name="barcode",
        summary="a type and a value -> a Code 128, EAN-13 or UPC-A barcode as SVG or PNG, check digit included",
        render=_barcode_render,
        formats=("svg",),
        default="svg",
        example={"type": "ean13", "value": "590123412345"},
        package="jigstore.barcode",
        builtin=True,
    ),
)

_cache: dict[bool, dict[str, Jig]] = {}
PLUGIN_ERRORS: dict[str, str] = {}  # entry point name -> why it failed to load


def _load_plugins() -> list[Jig]:
    from importlib.metadata import entry_points

    found = []
    for ep in entry_points(group=ENTRY_POINT_GROUP):
        try:
            obj = ep.load()
            jig = obj() if callable(obj) and not isinstance(obj, Jig) else obj
            if not isinstance(jig, Jig):
                raise TypeError(f"{ep.value} is not a jigstore Jig")
            found.append(jig)
        except Exception as e:  # a broken plugin must not break the CLI or the MCP server
            PLUGIN_ERRORS[ep.name] = f"{type(e).__name__}: {e}"
    return found


def jigs(plugins: bool = True) -> dict[str, Jig]:
    """All jigs by name, built-ins first. A plugin cannot replace a built-in jig."""
    if plugins not in _cache:
        out = {j.name: j for j in BUILTIN}
        if plugins:
            for j in _load_plugins():
                if j.name not in out and j.name.isidentifier():
                    out[j.name] = j
                elif j.name in out:
                    PLUGIN_ERRORS[j.name] = "name already taken by a built-in jig"
        _cache[plugins] = out
    return _cache[plugins]


def get(name: str, plugins: bool = True) -> Jig:
    all_ = jigs(plugins)
    if name not in all_:
        raise SpecError(f"unknown jig {name!r}; available: {', '.join(all_)}")
    return all_[name]


def register(jig: Jig) -> None:
    """Add a jig at run time (tests, notebooks). Packages should use the entry point instead."""
    for cache in _cache.values():
        if jig.name in cache and cache[jig.name].builtin:
            raise ValueError(f"{jig.name!r} is a built-in jig")
    _cache.setdefault(True, jigs(True))[jig.name] = jig


def unregister(name: str) -> None:
    cache = _cache.get(True, {})
    if name in cache and not cache[name].builtin:
        del cache[name]
