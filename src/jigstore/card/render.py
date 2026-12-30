"""Card jig: a title and a few fields in; a social card, OG image, certificate or report cover out.

A model can't see where its text lands, so a long title runs off the edge. This jig lays the text
out itself: it wraps each block to the box, shrinks the type step by step down to a floor, and
raises a clear error when the text still does not fit. Nothing is ever clipped or drawn outside
the canvas. Widths come from the same estimator the other jigs use (`chart.render.text_w`),
padded for bold type and for fonts wider than Helvetica.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from html import escape

from ..chart.render import FONT, SpecError, _load, _lum, check_options, n, suggest, text_w

PRESETS = {
    "og": (1200, 630),  # Open Graph and most link previews
    "linkedin": (1200, 627),
    "x": (1600, 900),  # X (Twitter) post image, 16:9
    "square": (1080, 1080),  # Instagram and feeds
    "story": (1080, 1920),  # stories and reels covers
    "a4-landscape": (1123, 794),  # certificates, 96 dpi
    "a4-portrait": (794, 1123),  # report covers, 96 dpi
}
KINDS = ("card", "certificate", "cover")
DEFAULT_SIZE = {"card": "og", "certificate": "a4-landscape", "cover": "a4-portrait"}
COMMON = {"kind", "size", "theme", "color", "bg", "font", "kicker", "title", "subtitle"}
KIND_OPTIONS = {
    "card": COMMON | {"bullets", "footer"},
    "certificate": COMMON | {"name", "course", "date", "issuer", "intro"},
    "cover": COMMON | {"bullets", "author", "date"},
}
OPTIONS = frozenset().union(*KIND_OPTIONS.values())
THEMES = {
    "light": {"bg": "#ffffff", "text": "#111827", "muted": "#4b5563", "color": "#1d4ed8"},
    "dark": {"bg": "#0f172a", "text": "#f8fafc", "muted": "#cbd5e1", "color": "#38bdf8"},
}
HEX = re.compile(r"^#([0-9a-fA-F]{3}|[0-9a-fA-F]{6})$")
SERIF = "Georgia,'Times New Roman',Times,serif"
MIN_PX = 12  # smallest type, in pixels
LINE = 1.3  # line height, in font sizes
MAX_LEN = {"title": 200, "subtitle": 300, "kicker": 80, "bullet": 160, "line": 120}
MAX_BULLETS = 5
INTRO = "This certificate is awarded to"
_BIDI = set("\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069\u200e\u200f")


# ---------------------------------------------------------------- measuring


def _char_w(ch: str) -> float:
    o = ord(ch)
    if unicodedata.category(ch)[0] == "M":
        return 0.0  # combining marks sit on the letter before them
    if 0x0900 <= o <= 0x0DFF:
        return 0.8  # Indic scripts: wider than Latin letters in system fonts
    if o >= 0x1F000 or 0x2600 <= o <= 0x27BF:
        return 1.2  # emoji
    return text_w(ch, 1)


def width(s: str, size: float, bold: bool = False, serif: bool = False) -> float:
    """Width in pixels, padded so a wider font than Helvetica still fits."""
    pad = (1.18 if bold else 1.10) + (0.04 if serif else 0)
    return sum(_char_w(ch) for ch in s) * size * pad


def clean(v, where: str, limit: int, required: bool = False) -> str | None:
    if v is None:
        if required:
            raise SpecError(f'"{where}" is required')
        return None
    if not isinstance(v, str):
        raise SpecError(f'"{where}" must be text')
    out = "".join(
        " " if ch.isspace() else ch
        for ch in v
        if ch not in _BIDI and (ch.isspace() or unicodedata.category(ch) != "Cc")
    )
    out = " ".join(out.split())
    if not out:
        if required:
            raise SpecError(f'"{where}" is required')
        return None
    if len(out) > limit:
        raise SpecError(f'"{where}" is {len(out)} characters; keep it to {limit} or fewer so it stays readable')
    return out


def _pieces(word: str) -> list[str]:
    """A word as pieces that may break apart: after each hyphen."""
    return [p for p in re.split(r"(?<=-)", word) if p]


def wrap(text: str, size: float, maxw: float, bold: bool, serif: bool) -> list[str]:
    """Greedy wrap on spaces and after hyphens. A piece wider than the box is split by character."""
    lines: list[str] = []
    cur = ""
    for word in text.split(" "):
        for idx, piece in enumerate(_pieces(word) or [""]):
            joiner = " " if idx == 0 and cur else ""
            trial = f"{cur}{joiner}{piece}"
            if width(trial, size, bold, serif) <= maxw:
                cur = trial
                continue
            if cur:
                lines.append(cur)
                cur = ""
            while piece and width(piece, size, bold, serif) > maxw:
                k = len(piece)
                while k > 1 and width(piece[:k], size, bold, serif) > maxw:
                    k -= 1
                lines.append(piece[:k])
                piece = piece[k:]
            cur = piece
    if cur:
        lines.append(cur)
    return lines


def _splits_word(b: Block, maxw: float) -> bool:
    """True when a piece of a word is wider than the line, so wrap() would cut it mid-word."""
    room = maxw - (b.size * 1.1 if b.bullet else 0)
    return any(width(p, b.size, b.bold, b.serif) > room for w in b.text.split(" ") for p in _pieces(w))


# ---------------------------------------------------------------- layout


@dataclass
class Block:
    role: str  # for error messages
    text: str
    base: float  # preferred size, px
    floor: float  # smallest size, px
    bold: bool = False
    serif: bool = False
    fill: str = "text"
    gap: float = 0.0  # space above, in font sizes
    bullet: bool = False
    size: float = 0.0
    lines: list[str] | None = None

    def __post_init__(self):
        self.floor = max(self.floor, MIN_PX)  # never smaller than readable, whatever the canvas
        self.base = max(self.base, self.floor)


def _lay(blocks: list[Block], scale: float, maxw: float) -> float:
    """Wrap every block at its size for this scale. Returns the total height."""
    total = 0.0
    for i, b in enumerate(blocks):
        b.size = max(b.floor, b.base * scale)
        indent = b.size * 1.1 if b.bullet else 0
        b.lines = wrap(b.text, b.size, maxw - indent, b.bold, b.serif)
        total += len(b.lines) * b.size * LINE + (b.gap * b.size if i else 0)
    return total


def fit_blocks(blocks: list[Block], maxw: float, maxh: float, where: str, W: int, H: int) -> None:
    """Shrink all blocks together (never below their floors) until they fit maxh. Else raise."""
    scale = 1.0
    while True:
        fits = _lay(blocks, scale, maxw) <= maxh
        cutting = any(b.size > b.floor and _splits_word(b, maxw) for b in blocks)
        if fits and not cutting:
            return
        if all(b.size <= b.floor for b in blocks):
            if fits:
                return
            break
        scale *= 0.96
    longest = max(blocks, key=lambda b: len(b.text) * b.size)
    raise SpecError(
        f"{where} text does not fit a {W}x{H} image even at the smallest type size "
        f'({longest.role} is {len(longest.text)} characters); shorten it, drop a field, or pick a larger "size"'
    )


def fit_line(text: str, base: float, floor: float, maxw: float, role: str, bold: bool = False, serif=False) -> float:
    """Largest size from base down to floor at which one line fits maxw. Else raise."""
    floor = max(floor, MIN_PX)
    size = max(base, floor)
    while width(text, size, bold, serif) > maxw:
        if size <= floor:
            raise SpecError(f'"{role}" is too long for one line ({len(text)} characters); shorten it')
        size = max(floor, size * 0.96)
    return size


def _contrast(a: str, b: str) -> float:
    la, lb = _lum(a), _lum(b)
    hi, lo = max(la, lb), min(la, lb)
    return (hi + 0.05) / (lo + 0.05)


def _hex(v, where):
    if not isinstance(v, str) or not HEX.match(v.strip()):
        raise SpecError(f'"{where}" must be a hex color like "#1d4ed8", got {v!r}')
    v = v.strip().lower()
    return "#" + "".join(c * 2 for c in v[1:]) if len(v) == 4 else v


def _size(s: dict, kind: str) -> tuple[int, int]:
    v = s.get("size", DEFAULT_SIZE[kind])
    if isinstance(v, str) and v in PRESETS:
        return PRESETS[v]
    m = re.fullmatch(r"(\d{3,4})x(\d{3,4})", v) if isinstance(v, str) else None
    if m and all(320 <= int(g) <= 4096 for g in m.groups()):
        return int(m.group(1)), int(m.group(2))
    near = suggest(v, PRESETS) if isinstance(v, str) else ""
    raise SpecError(f'"size" must be one of {", ".join(PRESETS)}, or WIDTHxHEIGHT from 320 to 4096{near}')


# ---------------------------------------------------------------- render


def render_card(spec, fmt="svg", base_dir=None) -> str:
    if fmt != "svg":
        raise SpecError(f"card output must be svg or png, got {fmt!r}")
    s = _load(spec)
    kind = s.get("kind", "card")
    if kind not in KINDS:
        raise SpecError(
            f'"kind" must be one of: {", ".join(KINDS)}{suggest(kind, KINDS) if isinstance(kind, str) else ""}'
        )
    check_options(s, OPTIONS, "card")
    for k in s:
        if k not in KIND_OPTIONS[kind]:
            raise SpecError(
                f'"{k}" is not used by a {kind}; it applies to: {", ".join(x for x in KINDS if k in KIND_OPTIONS[x])}'
            )
    W, H = _size(s, kind)
    u = (W * H) ** 0.5

    theme = s.get("theme", "light")
    if theme not in THEMES:
        raise SpecError(f'"theme" must be "light" or "dark", got {theme!r}')
    th = THEMES[theme]
    bg = _hex(s["bg"], "bg") if "bg" in s else th["bg"]
    accent = _hex(s["color"], "color") if "color" in s else th["color"]
    # Two text colors, picked for contrast with the background, so the card is always readable.
    text = th["text"] if _contrast(th["text"], bg) >= 4.5 else ("#111827" if _lum(bg) > 0.4 else "#f8fafc")
    muted = th["muted"] if _contrast(th["muted"], bg) >= 4.5 else text
    tint = accent if _contrast(accent, bg) >= 3 else text
    col = {"text": text, "muted": muted, "accent": tint}

    font = s.get("font")
    if font is not None and (not isinstance(font, str) or not re.fullmatch(r"[\w\s,'.-]{1,120}", font)):
        raise SpecError('"font" must be a CSS font-family list, like "Inter, sans-serif"')
    family = font or FONT + ",'Noto Sans Devanagari','Kohinoor Devanagari','Devanagari Sangam MN'"
    serif = SERIF if not font else font  # a chosen font is used everywhere

    kicker = clean(s.get("kicker"), "kicker", MAX_LEN["kicker"])
    subtitle = clean(s.get("subtitle"), "subtitle", MAX_LEN["subtitle"])
    body: list[Block] = []
    pinned: list[tuple[str, str]] = []  # footer items: (text, anchor)
    centered = kind == "certificate"

    def bullets():
        items = s.get("bullets")
        if items is None:
            return
        if not isinstance(items, list) or not items or len(items) > MAX_BULLETS:
            raise SpecError(f'"bullets" must be a list of 1 to {MAX_BULLETS} short lines')
        for i, t in enumerate(items):
            t = clean(t, f"bullets[{i}]", MAX_LEN["bullet"], required=True)
            body.append(Block("bullet", t, 0.036 * u, 0.02 * u, fill="text", gap=0.45 if i else 0.9, bullet=True))

    if kind == "certificate":
        title = clean(s.get("title", "Certificate of Completion"), "title", MAX_LEN["title"], True)
        name = clean(s.get("name"), "name", MAX_LEN["line"], True)
        course = clean(s.get("course"), "course", MAX_LEN["subtitle"])
        intro = clean(s.get("intro", INTRO), "intro", MAX_LEN["line"])
        body.append(Block("title", title, 0.05 * u, 0.028 * u, bold=True, serif=True))
        if intro:
            body.append(Block("intro", intro, 0.024 * u, 0.016 * u, fill="muted", gap=1.2))
        body.append(Block("name", name, 0.07 * u, 0.034 * u, bold=True, serif=True, fill="accent", gap=0.6))
        if course:
            body.append(Block("course", course, 0.03 * u, 0.018 * u, fill="text", gap=0.9))
        if subtitle:
            body.append(Block("subtitle", subtitle, 0.024 * u, 0.016 * u, fill="muted", gap=0.6))
        for key in ("date", "issuer"):
            v = clean(s.get(key), key, MAX_LEN["line"])
            if v:
                pinned.append((v, "start" if key == "date" else "end"))
    else:
        title = clean(s.get("title"), "title", MAX_LEN["title"], True)
        body.append(Block("title", title, 0.085 * u if kind == "cover" else 0.075 * u, 0.03 * u, bold=True))
        if subtitle:
            body.append(Block("subtitle", subtitle, 0.034 * u, 0.02 * u, fill="muted", gap=0.7))
        bullets()
        keys = ("footer",) if kind == "card" else ("author", "date")
        for key in keys:
            v = clean(s.get(key), key, MAX_LEN["line"])
            if v:
                pinned.append((v, "start" if key in ("footer", "author") else "end"))

    # Geometry. The text box sits inside a margin; the certificate also has a border inside it.
    m = round(0.07 * u)
    if kind == "certificate":
        m = round(0.09 * u)
    bx0, bx1 = m, W - m
    if kind == "cover":
        bx0 = m + round(0.03 * u)  # room for the accent bar
    boxw = bx1 - bx0
    top, bottom = m, H - m

    out = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}" role="img" '
        f'aria-label="{escape(title if kind != "certificate" else name, quote=True)}" '
        f'font-family="{escape(family, quote=True)}">',
        f'<rect width="{W}" height="{H}" fill="{bg}"/>',
    ]
    if kind == "card":
        bar = round(0.012 * u)
        out.append(f'<rect x="0" y="0" width="{W}" height="{bar}" fill="{accent}"/>')
    elif kind == "cover":
        out.append(
            f'<rect x="{m - round(0.004 * u)}" y="{m}" width="{round(0.012 * u)}"'
            f' height="{H - 2 * m}" fill="{accent}"/>'
        )
    else:
        o, i = round(0.03 * u), round(0.042 * u)
        out.append(
            f'<rect x="{o}" y="{o}" width="{W - 2 * o}"'
            f' height="{H - 2 * o}" fill="none" stroke="{accent}" stroke-width="{n(0.004 * u)}"/>'
        )
        out.append(
            f'<rect x="{i}" y="{i}" width="{W - 2 * i}"'
            f' height="{H - 2 * i}" fill="none" stroke="{accent}" stroke-width="{n(0.0015 * u)}"/>'
        )

    text_fam = f' font-family="{escape(serif, quote=True)}"'

    def put(x, y, t, size, fill, anchor="start", bold=False, ser=False):
        w = ' font-weight="700"' if bold else ""
        a = "" if anchor == "start" else f' text-anchor="{anchor}"'
        f = text_fam if ser else ""
        out.append(
            f'<text x="{n(x)}" y="{n(y)}" font-size="{n(size)}" fill="{fill}"{w}{a}{f}>{escape(t, quote=False)}</text>'
        )

    # Pinned rows: kicker at the top, footer items at the bottom.
    top_h = 0.0
    if kicker:
        ks = fit_line(
            kicker.upper() if kind != "certificate" else kicker, 0.022 * u, 0.014 * u, boxw, "kicker", bold=True
        )
        label = kicker.upper() if kind != "certificate" else kicker
        ky = top + ks * 1.0
        put(bx0 if not centered else W / 2, ky, label, ks, col["accent"], "middle" if centered else "start", bold=True)
        top_h = ks * LINE + 0.03 * u
    foot_h = 0.0
    if pinned:
        share = boxw * (0.46 if len(pinned) > 1 else 1.0)
        sizes = [fit_line(t, 0.022 * u, 0.014 * u, share, "footer") for t, _ in pinned]
        fs = min(sizes)
        foot_h = fs * LINE + 0.03 * u
        fy = bottom - fs * 0.3
        for t, anchor in pinned:
            x = bx0 if anchor == "start" else bx1
            put(x, fy, t, fs, col["muted"], anchor)
        if centered:
            ly = fy - fs * 1.2
            for _, anchor in pinned:
                x0, x1 = (bx0, bx0 + boxw * 0.3) if anchor == "start" else (bx1 - boxw * 0.3, bx1)
                out.append(
                    f'<line x1="{n(x0)}" y1="{n(ly)}" x2="{n(x1)}"'
                    f' y2="{n(ly)}" stroke="{muted}" stroke-width="{n(0.0015 * u)}"/>'
                )
            foot_h += fs * 1.2

    avail = (bottom - top) - top_h - foot_h
    if avail <= 0:
        raise SpecError(f'image is too small for these fields at {W}x{H}; use a larger "size"')
    fit_blocks(body, boxw, avail, kind, W, H)
    used = sum(len(b.lines) * b.size * LINE + (b.gap * b.size if i else 0) for i, b in enumerate(body))
    y = top + top_h + (avail - used) / 2 if kind != "cover" else top + top_h + max(0.0, (avail - used) * 0.35)
    for i, b in enumerate(body):
        if i:
            y += b.gap * b.size
        for j, line in enumerate(b.lines):
            base = y + b.size * 1.05
            if b.bullet:
                d = b.size * 0.34
                if j == 0:
                    out.append(
                        f'<rect x="{n(bx0)}" y="{n(base - b.size * 0.62)}"'
                        f' width="{n(d)}" height="{n(d)}" fill="{tint}"/>'
                    )
                put(bx0 + b.size * 1.1, base, line, b.size, col[b.fill])
            elif centered:
                put(W / 2, base, line, b.size, col[b.fill], "middle", b.bold, b.serif)
            else:
                put(bx0, base, line, b.size, col[b.fill], "start", b.bold, b.serif)
            y += b.size * LINE
    out.append("</svg>")
    return "".join(out)
