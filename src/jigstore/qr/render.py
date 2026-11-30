"""QR jig: text, a URL or Wi-Fi details in; a scannable QR code as SVG (or PNG) out.

A model can't draw a valid QR code: the error correction has to be computed. This jig
encodes it with the pure Python encoder in encode.py.
"""

from __future__ import annotations

from html import escape

from ..chart.render import FONT, SpecError, _load, _lum, check_options, color, fit, n, opt_num
from .encode import ECLS, QRError, encode

OPTIONS = frozenset("text url wifi ec size margin color bg label font".split())
WIFI_KEYS = frozenset("ssid password type hidden".split())


def _wifi_escape(v: str) -> str:
    for ch in ("\\", ";", ",", ":", '"'):
        v = v.replace(ch, "\\" + ch)
    return v


def payload(s: dict) -> str:
    """The text that goes into the code."""
    given = [k for k in ("text", "url", "wifi") if k in s]
    if len(given) != 1:
        raise SpecError('give exactly one of "text", "url" or "wifi"')
    k = given[0]
    if k == "wifi":
        w = s["wifi"]
        if not isinstance(w, dict) or not isinstance(w.get("ssid"), str) or not w["ssid"]:
            raise SpecError('"wifi" must look like {"ssid": "Office", "password": "...", "type": "WPA"}')
        check_options(w, WIFI_KEYS, "qr")
        kind = w.get("type", "WPA" if w.get("password") else "nopass")
        if kind not in ("WPA", "WEP", "nopass"):
            raise SpecError('"wifi" type must be "WPA", "WEP" or "nopass"')
        pw = w.get("password", "")
        if not isinstance(pw, str):
            raise SpecError('"wifi" password must be text')
        if kind != "nopass" and not pw:
            raise SpecError(f'"wifi" type {kind} needs a "password"')
        out = f"WIFI:T:{kind};S:{_wifi_escape(w['ssid'])};"
        if kind != "nopass":
            out += f"P:{_wifi_escape(pw)};"
        if w.get("hidden") is True:
            out += "H:true;"
        return out + ";"
    v = s[k]
    if not isinstance(v, str) or not v:
        raise SpecError(f'"{k}" must be non-empty text')
    if k == "url" and not v.lower().startswith(("http://", "https://", "mailto:", "tel:")):
        raise SpecError('"url" must start with https://, http://, mailto: or tel: (use "text" for anything else)')
    return v


def render_qr(spec, fmt="svg", base_dir=None) -> str:
    if fmt != "svg":
        raise SpecError(f"qr output must be svg or png, got {fmt!r}")
    s = _load(spec)
    check_options(s, OPTIONS, "qr")
    data = payload(s).encode("utf-8")
    ec = s.get("ec", "M")
    if ec not in ECLS:
        raise SpecError(f'"ec" must be one of {", ".join(ECLS)} (more is harder to damage, but denser)')
    try:
        m = encode(data, ec)
    except QRError as e:
        raise SpecError(str(e)) from None
    size = opt_num(s, "size", 256, 64, 4000, True)
    margin = opt_num(s, "margin", 4, 0, 16, True)
    fg = color(s.get("color", "#000000"), '"color"')
    bg = s.get("bg", "#ffffff")
    bg = bg if bg == "none" else color(bg, '"bg"')
    if bg != "none" and _lum(fg) >= _lum(bg) * 0.6:
        raise SpecError('"color" must be much darker than "bg", or phones may fail to scan it')
    font = s.get("font")
    safe = isinstance(font, str) and len(font) <= 120 and all(ch.isalnum() or ch in " ,'.-_" for ch in font)
    if font is not None and not safe:
        raise SpecError('"font" must be a CSS font-family list, like "Inter, sans-serif"')
    label = s.get("label")
    if label is not None and not isinstance(label, str):
        raise SpecError('"label" must be text')
    cells = len(m) + 2 * margin
    k = size / cells
    labelh = 0
    if label:
        fs = max(11, min(20, size // 14))
        labelh = int(fs * 2)
    H = size + labelh
    runs = []
    for y, row in enumerate(m):
        x = 0
        while x < len(row):
            if row[x]:
                start = x
                while x < len(row) and row[x]:
                    x += 1
                runs.append(f"M{start + margin} {y + margin}h{x - start}v1h-{x - start}z")
            else:
                x += 1
    out = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{size}" height="{H}" viewBox="0 0 {size} {H}" role="img" '
        f'aria-label="QR code">'
    ]
    if bg != "none":
        out.append(f'<rect width="100%" height="100%" fill="{bg}"/>')
    out.append(
        f'<path transform="scale({n(k) if k != int(k) else int(k)})" d="{"".join(runs)}" fill="{fg}" '
        'shape-rendering="crispEdges"/>'
    )
    if label:
        t = fit(label, fs, size - 16)
        out.append(
            f'<text x="{n(size / 2)}" y="{n(size + labelh * 0.62)}" text-anchor="middle" font-size="{fs}" '
            f'font-family="{escape(font or FONT, quote=False)}" fill="{fg}">{escape(t)}</text>'
        )
    out.append("</svg>")
    return "".join(out)
