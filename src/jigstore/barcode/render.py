"""Barcode jig: a type and a value in; a Code 128, EAN-13 or UPC-A barcode as SVG (or PNG) out.

A model can't draw a valid barcode: the check digit and the bar patterns have to be computed.
This jig encodes them with the tables in encode.py.
"""

from __future__ import annotations

from html import escape

from ..chart.render import FONT, SpecError, _load, _lum, check_options, color, fit, n, opt_num, suggest
from .encode import code128, digits_with_check, ean13, upca

OPTIONS = frozenset("type value module height color bg text font".split())
TYPES = ("code128", "ean13", "upca")
# Quiet zones in modules, from the GS1 General Specifications: Table 5-11 (EAN-13 11 left and 7
# right, UPC-A 9 and 9) and section 5.4.4.2 (GS1-128, which is Code 128: 10 and 10).
QUIET = {"code128": (10, 10), "ean13": (11, 7), "upca": (9, 9)}
MAX_TEXT = 60  # characters of readable text kept under a Code 128 symbol


def _readable(value: str) -> str:
    """Control characters cannot be printed, so show a dot in their place."""
    return "".join(c if 32 <= ord(c) < 127 else "\u00b7" for c in value)


def _kind(s: dict) -> str:
    t = s.get("type")
    if t is None:
        raise SpecError('give "type": "code128", "ean13" or "upca"')
    key = t.lower().replace("-", "").replace("_", "").replace(" ", "") if isinstance(t, str) else None
    if key in ("ean", "ean13", "gtin13"):
        key = "ean13"
    elif key in ("upc", "upca"):
        key = "upca"
    if key not in TYPES:
        raise SpecError(f'"type" must be one of {", ".join(TYPES)}; got {t!r}{suggest(t, TYPES)}')
    return key


def render_barcode(spec, fmt="svg", base_dir=None) -> str:
    if fmt != "svg":
        raise SpecError(f"barcode output must be svg or png, got {fmt!r}")
    s = _load(spec)
    check_options(s, OPTIONS, "barcode")
    kind = _kind(s)
    if "value" not in s:
        raise SpecError('give "value": the text or digits to encode')
    v = s["value"]
    if kind == "code128":
        if not isinstance(v, str) or not v:
            raise SpecError('"value" must be non-empty text')
        widths, _ = code128(v)
        shown = v
    elif kind == "ean13":
        shown = digits_with_check(v, 13, "EAN-13")
        widths = ean13(shown)
    else:
        shown = digits_with_check(v, 12, "UPC-A")
        widths = upca(shown)
    mod = opt_num(s, "module", 2, 1, 10, True)
    fg = color(s.get("color", "#000000"), '"color"')
    bg = s.get("bg", "#ffffff")
    bg = bg if bg == "none" else color(bg, '"bg"')
    if bg != "none" and _lum(fg) >= _lum(bg) * 0.6:
        raise SpecError('"color" must be much darker than "bg", or scanners may fail to read it')
    show_text = s.get("text", True)
    if not isinstance(show_text, bool):
        raise SpecError('"text" must be true or false')
    font = s.get("font")
    safe = isinstance(font, str) and len(font) <= 120 and all(ch.isalnum() or ch in " ,'.-_" for ch in font)
    if font is not None and not safe:
        raise SpecError('"font" must be a CSS font-family list, like "Inter, sans-serif"')
    height = opt_num(s, "height", 60, 20, 600, True)

    lq, rq = QUIET[kind]
    total = lq + sum(widths) + rq
    W = total * mod
    fs = max(10, min(24, mod * 5))
    texth = int(fs * 1.5) if show_text else 0
    guard = int(fs * 0.7) if kind != "code128" and show_text else 0  # guard bars reach into the text
    H = height + texth + guard
    # Bars: odd entries of widths are bars; walk once and write each as a rectangle in the path.
    bars = []
    x = lq
    for i, w in enumerate(widths):
        if i % 2 == 0:
            bars.append((x, w))
        x += w
    long_at: set[int] = set()
    if kind != "code128":
        # Guard bars (start, centre, end) reach into the text line. UPC-A does the same for the
        # first and last digit, which are printed outside the bars.
        end = lq + sum(widths)
        marks = [(lq, 3), (end - 3, 3), (lq + 45, 5)]
        if kind == "upca":
            marks += [(lq + 3, 7), (end - 10, 7)]
        for a, w in marks:
            long_at.update(range(a, a + w))
    path = []
    for bx, bw in bars:
        x0 = bx
        for m in range(bx, bx + bw + 1):
            if m == bx + bw or (m in long_at) != (x0 in long_at):
                if m > x0:
                    h = height + guard if x0 in long_at else height
                    path.append(f"M{x0} 0h{m - x0}v{h}h-{m - x0}z")
                x0 = m
    out = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}" role="img" '
        f'aria-label="{escape(kind)} barcode {escape(_readable(shown), quote=True)}">'
    ]
    if bg != "none":
        out.append(f'<rect width="100%" height="100%" fill="{bg}"/>')
    out.append(f'<path transform="scale({mod} 1)" d="{"".join(path)}" fill="{fg}" shape-rendering="crispEdges"/>')
    if show_text:
        fam = escape(font or FONT, quote=False)
        base = f'font-size="{fs}" font-family="{fam}" fill="{fg}"'

        def put(cx, ch, anchor="middle"):
            out.append(f'<text x="{n(cx * mod)}" y="{n(ty)}" text-anchor="{anchor}" {base}>{escape(ch)}</text>')

        if kind == "code128":
            ty = height + fs * 1.15
            t = fit(_readable(shown[:MAX_TEXT] + ("\u2026" if len(shown) > MAX_TEXT else "")), fs, W - 8)
            put(total / 2, t)
        else:
            ty = height + guard + fs * 1.1
            if kind == "ean13":
                put(lq - 4, shown[0], "end")
                digits = [(lq + 3 + 7 * i + 3.5, shown[1 + i]) for i in range(6)]
                digits += [(lq + 50 + 7 * i + 3.5, shown[7 + i]) for i in range(6)]
            else:  # the number system digit and the check digit sit outside the bars
                put(lq - 4, shown[0], "end")
                digits = [(lq + 3 + 7 * (i + 1) + 3.5, shown[1 + i]) for i in range(5)]
                digits += [(lq + 50 + 7 * i + 3.5, shown[6 + i]) for i in range(5)]
            for cx, ch in digits:
                put(cx, ch)
            if kind == "upca":
                put(lq + 95 + 4, shown[11], "start")
    out.append("</svg>")
    return "".join(out)
