"""The shared test kit every jig must pass, built-in or plugin.

    from jigstore.testing import check_jig
    check_jig(MY_JIG)          # raises AssertionError with the reason on failure

It checks the contract in CONTRIBUTING.md: the example renders in every format, the same spec
always gives the same bytes, bad input raises SpecError (never another exception), USAGE.md
stays under about 300 tokens, and rendering never opens a network connection.
"""

from __future__ import annotations

import random
import socket

from .chart.render import SpecError
from .registry import Jig

USAGE_LIMIT = 1200  # characters, about 300 tokens

JUNK = [
    None,
    0,
    -1,
    1e308,
    float("nan"),
    "",
    "x",
    "{",
    "[]",
    [],
    {},
    [1, 2],
    {"": None},
    {"type": None},
    {"data": "x"},
    {"rows": 5},
    {"x": [None]},
    {"a": {"b": {"c": [{}]}}},
    "\x00",
    "<script>alert(1)</script>",
    {"title": "<b>" * 50},
    {"data": {"a": float("inf")}},
]


KEYS = [
    "type",
    "data",
    "rows",
    "x",
    "y",
    "series",
    "title",
    "items",
    "text",
    "from",
    "w",
    "y2",
    "scale",
    "numbers",
    "xtype",
    "group",
    "columns",
    "rules",
    "wrap",
    "stack",
    "total",
    "start",
    "end",
    "tasks",
    "size",
    "label",
]


def _junk(rng: random.Random, depth=0):
    pick = rng.randrange(9 if depth < 3 else 6)
    if pick == 0:
        return rng.choice([None, True, False])
    if pick == 1:
        return rng.choice([0, -1, 7, 10**12, 3.5, -1e9, float("nan")])
    if pick == 2:
        return rng.choice(["", "a", "<x>", "Q1", "2026-01-01", "#fff", "money", "bar", "\u202e"])
    if pick in (3, 4, 5):
        return rng.choice(JUNK)
    if pick in (6, 7):
        return {rng.choice(KEYS): _junk(rng, depth + 1) for _ in range(rng.randrange(1, 4))}
    return [_junk(rng, depth + 1) for _ in range(rng.randrange(0, 4))]


def _require(ok, message):
    # Not `assert`: the kit must still check under python -O.
    if not ok:
        raise AssertionError(message)


class _NoNetwork:
    def __enter__(self):
        self._orig = socket.socket.connect, socket.create_connection

        def refuse(*a, **k):
            raise AssertionError("a jig opened a network connection")

        socket.socket.connect, socket.create_connection = refuse, refuse
        return self

    def __exit__(self, *exc):
        socket.socket.connect, socket.create_connection = self._orig


def check_jig(jig: Jig, fuzz: int = 300, seed: int = 1234) -> None:
    _require(jig.name.isidentifier(), f"jig name {jig.name!r} must be a plain identifier")
    _require(jig.default in jig.formats, f"default format {jig.default!r} is not in formats")
    _require(len(jig.summary) <= 140, "summary must be one short line")
    docs = jig.docs()
    _require(docs.strip(), "USAGE.md is empty")
    _require(len(docs) < USAGE_LIMIT, f"USAGE.md is {len(docs)} characters; keep it under {USAGE_LIMIT}")
    with _NoNetwork():
        for fmt in jig.formats:
            ex = jig.example_by_format.get(fmt, jig.example)
            a, b = jig.render(ex, fmt, None), jig.render(ex, fmt, None)
            _require(isinstance(a, str) and a, f"{fmt}: render must return non-empty text")
            _require(a == b, f"{fmt}: the same spec gave different output")
            if fmt == "svg":
                _require(a.lstrip().startswith("<svg"), "svg output must start with <svg")
        rng = random.Random(seed)  # noqa: S311 - fuzzing, not security
        for i in range(fuzz):
            spec = JUNK[i] if i < len(JUNK) else _junk(rng)
            for fmt in jig.formats:
                try:
                    jig.render(spec, fmt, None)
                except SpecError:
                    pass
                except Exception as e:  # noqa: BLE001 - this is the check
                    raise AssertionError(f"{fmt}: {spec!r} raised {type(e).__name__}: {e}") from None
