"""Barcode jig. The decode tests need zxing-cpp and numpy (installed in the barcode-decode CI job);
the structure tests run everywhere."""

import random
import re
import unittest

from jigstore.barcode import check_digit, code128, render_barcode
from jigstore.barcode.encode import CODE128, code128_values
from jigstore.chart.render import SpecError
from jigstore.registry import Jig
from jigstore.testing import check_jig

try:
    import numpy as np
    import zxingcpp
except ImportError:  # pragma: no cover - optional
    zxingcpp = None


def _render(spec, fmt="svg", base_dir=None):
    return render_barcode(spec, fmt, base_dir)


JIG = Jig(
    name="barcode",
    summary="a type and a value -> a Code 128, EAN-13 or UPC-A barcode as SVG or PNG",
    render=_render,
    formats=("svg",),
    default="svg",
    example={"type": "ean13", "value": "590123412345"},
    package="jigstore.barcode",
)


def bars(svg):
    """(left edge px of the first bar, width px, list of (x, w) bars in modules, module px)."""
    scale = int(re.search(r"scale\((\d+) 1\)", svg).group(1))
    width = int(re.search(r'<svg[^>]* width="(\d+)"', svg).group(1))
    found = [(int(x), int(w)) for x, w in re.findall(r"M(\d+) 0h(\d+)v", svg)]
    return found[0][0] * scale, width, found, scale


def image(svg):
    """Rasterize the bars of an SVG made by this jig into a grey image (white page, black bars)."""
    _, width, found, scale = bars(svg)
    height = int(re.search(r'<svg[^>]* height="(\d+)"', svg).group(1))
    a = np.full((height, width), 255, np.uint8)
    for x, w, h in ((int(x), int(w), int(h)) for x, w, h in re.findall(r"M(\d+) 0h(\d+)v(\d+)", svg)):
        a[:h, x * scale : (x + w) * scale] = 0
    return a


def decode(svg):
    r = zxingcpp.read_barcodes(image(svg))
    return (r[0].format.name, r[0].bytes.decode("latin-1")) if r else None


class CheckDigits(unittest.TestCase):
    def test_known_numbers(self):
        self.assertEqual(check_digit("590123412345"), 7)  # EAN-13 5901234123457
        self.assertEqual(check_digit("978020137962"), 4)  # ISBN 9780201379624
        self.assertEqual(check_digit("03600029145"), 2)  # UPC-A 036000291452
        self.assertEqual(check_digit("00000000000"), 0)

    def test_added_and_verified(self):
        a = render_barcode({"type": "ean13", "value": "590123412345"})
        b = render_barcode({"type": "ean13", "value": "5901234123457"})
        self.assertEqual(a, b)
        self.assertIn(">7<", a)

    def test_wrong_check_digit(self):
        with self.assertRaisesRegex(SpecError, "should end in 7"):
            render_barcode({"type": "ean13", "value": "5901234123458"})
        with self.assertRaisesRegex(SpecError, "should end in 2"):
            render_barcode({"type": "upca", "value": "036000291453"})


class BadInput(unittest.TestCase):
    def test_accent_in_code128(self):
        with self.assertRaisesRegex(SpecError, "Code 128 holds ASCII characters only.*U\\+00E9"):
            render_barcode({"type": "code128", "value": "Caf\u00e9"})

    def test_digits_only_and_length(self):
        for v in ("59012341234A", "5901234", "59012341234567", "\u0665" * 12):
            with self.assertRaises(SpecError):
                render_barcode({"type": "ean13", "value": v})
        with self.assertRaisesRegex(SpecError, "numbers lose leading zeros"):
            render_barcode({"type": "upca", "value": 36000291452})

    def test_type_and_options(self):
        with self.assertRaisesRegex(SpecError, 'did you mean "ean13"'):
            render_barcode({"type": "ean-14", "value": "1"})
        with self.assertRaisesRegex(SpecError, "unknown option"):
            render_barcode({"type": "ean13", "value": "590123412345", "colour": "red"})
        with self.assertRaises(SpecError):
            render_barcode({"type": "code128", "value": "x" * 121})
        with self.assertRaises(SpecError):
            render_barcode({"type": "code128", "value": "x", "color": "#cccccc", "bg": "#ffffff"})


class Code128Sets(unittest.TestCase):
    def test_shortest_encoding(self):
        # (value, expected symbol count including start and check)
        for text, count in (
            ("Hello", 7),  # start B, 5 characters, check
            ("123456", 5),  # start C, 3 pairs, check
            ("12345", 6),  # start C, 2 pairs, code B, 5, check
            ("ab12345678", 9),  # start B, a, b, code C, 4 pairs, check
            ("\x01a", 5),  # start A, SOH, shift or switch to B, a, check
        ):
            _, values = code128(text)
            self.assertEqual(len(values), count, text)

    def test_matches_exhaustive_search(self):
        """Compare with a plain top-down search that tries every legal move."""
        from functools import lru_cache

        def best(text):
            @lru_cache(None)
            def go(i, cur):  # fewest symbols to finish text[i:] while in set cur
                if i == len(text):
                    return 0
                opts = []
                for new in "ABC":
                    if new != cur:
                        opts.append(1 + go2(i, new))
                opts.append(go2(i, cur))
                return min(opts)

            @lru_cache(None)
            def go2(i, cur):  # encode something at i in set cur without switching first
                opts = []
                o = ord(text[i])
                if cur == "C":
                    if text[i : i + 2].isdigit() and len(text[i : i + 2]) == 2:
                        opts.append(1 + go(i + 2, "C"))
                else:
                    in_cur = o < 96 if cur == "A" else o >= 32
                    opts.append((1 if in_cur else 2) + go(i + 1, cur))
                return min(opts) if opts else 10**6

            return 1 + min(go(0, s) for s in "ABC")

        rng = random.Random(3)
        for _ in range(300):
            t = "".join(rng.choice("0123456789ab\x01\x7f") for _ in range(rng.randrange(1, 14)))
            self.assertEqual(len(code128_values(t)), best(t), repr(t))

    def test_starts(self):
        self.assertEqual(code128_values("1234")[0], 105)
        self.assertEqual(code128_values("abc")[0], 104)
        self.assertEqual(code128_values("\x00ABC")[0], 103)

    def test_check_character(self):
        # check = (start + sum of position * value) mod 103, worked from the table
        _, values = code128("PJJ123C")
        total = values[0] + sum(i * v for i, v in enumerate(values[1:-1], 1))
        self.assertEqual(values[-1], total % 103)
        self.assertEqual(values[-1], 54)

    def test_patterns_are_11_modules_and_stop_is_13(self):
        for p in CODE128:
            self.assertEqual(sum(map(int, p)), 11)
            self.assertEqual(len(p), 6)
        self.assertEqual(len(set(CODE128)), 106)
        w, _ = code128("A")
        self.assertEqual(sum(w), 11 * 3 + 13)


class Layout(unittest.TestCase):
    def test_quiet_zones(self):
        for spec, left, right in (
            ({"type": "code128", "value": "Hello"}, 10, 10),
            ({"type": "ean13", "value": "590123412345"}, 11, 7),
            ({"type": "upca", "value": "03600029145"}, 9, 9),
        ):
            svg = render_barcode(dict(spec, module=3))
            first, width, found, scale = bars(svg)
            self.assertEqual(first, left * 3, spec)
            last = found[-1][0] + found[-1][1]
            self.assertEqual(width, (last + right) * 3, spec)

    def test_symbol_widths(self):
        for spec, modules in (
            ({"type": "ean13", "value": "590123412345"}, 95),
            ({"type": "upca", "value": "03600029145"}, 95),
            ({"type": "code128", "value": "Hello"}, 11 * 7 + 13),
        ):
            _, width, found, _ = bars(render_barcode(dict(spec, module=1)))
            self.assertEqual(found[-1][0] + found[-1][1] - found[0][0], modules)

    def test_human_readable_text(self):
        svg = render_barcode({"type": "ean13", "value": "5901234123457"})
        digits = "".join(re.findall(r">(\d)</text>", svg))
        self.assertEqual(digits, "5901234123457")
        svg = render_barcode({"type": "upca", "value": "03600029145"})
        self.assertEqual("".join(re.findall(r">(\d)</text>", svg)), "036000291452")
        svg = render_barcode({"type": "code128", "value": "Order #42 <x>"})
        self.assertIn(">Order #42 &lt;x&gt;</text>", svg)
        self.assertNotIn("<text", render_barcode({"type": "ean13", "value": "590123412345", "text": False}))

    def test_aliases_and_transparent(self):
        self.assertEqual(
            render_barcode({"type": "EAN-13", "value": "590123412345"}),
            render_barcode({"type": "ean13", "value": "590123412345"}),
        )
        self.assertNotIn("<rect", render_barcode({"type": "upca", "value": "03600029145", "bg": "none"}))


class Contract(unittest.TestCase):
    def test_check_jig(self):
        check_jig(JIG)

    def test_png(self):
        try:
            data = JIG.to_bytes(JIG.example, "png")
        except (ImportError, SpecError, RuntimeError):  # pragma: no cover - resvg is optional
            self.skipTest("PNG needs the optional resvg path")
        self.assertTrue(data.startswith(b"\x89PNG"))


@unittest.skipUnless(zxingcpp, "needs zxing-cpp and numpy")
class Decode(unittest.TestCase):
    def test_ean13(self):
        rng = random.Random(7)
        for _ in range(60):
            v = "".join(rng.choice("0123456789") for _ in range(12))
            self.assertEqual(decode(render_barcode({"type": "ean13", "value": v})), ("EAN13", v + str(check_digit(v))))

    def test_upca(self):
        rng = random.Random(8)
        for _ in range(60):
            v = "".join(rng.choice("0123456789") for _ in range(11))
            got = decode(render_barcode({"type": "upca", "value": v}))
            self.assertEqual(got, ("EAN13", "0" + v + str(check_digit(v))))  # same bars as EAN-13 with a leading 0

    def test_every_digit_and_parity(self):
        for lead in "0123456789":
            v = lead + "01234567890"
            full = v + str(check_digit(v))
            self.assertEqual(decode(render_barcode({"type": "ean13", "value": v}))[1], full)

    def test_code128_hard_cases(self):
        cases = [
            "Hello",
            "1234567890",
            "12345",
            "20260101-INV-0042",
            "ab12345678cd",
            "x" + "9" * 20,
            "A\x01b",
            "~",
            "\x7f",
        ]
        cases += ["a" * 80, " ", "00", "0", "1a2b3c", "12\t34"]
        for v in cases:
            self.assertEqual(decode(render_barcode({"type": "code128", "value": v})), ("Code128", v), repr(v))

    def test_code128_random_ascii(self):
        rng = random.Random(9)
        alphabets = ["0123456789", "0123456789abcXYZ", "".join(map(chr, range(0, 128)))]
        for i in range(300):
            alpha = alphabets[i % 3]
            v = "".join(rng.choice(alpha) for _ in range(rng.randrange(1, 40)))
            self.assertEqual(
                decode(render_barcode({"type": "code128", "value": v, "text": False})), ("Code128", v), repr(v)
            )

    def test_scales(self):
        for mod in (1, 2, 5):
            svg = render_barcode({"type": "code128", "value": "Hello 123", "module": mod, "height": 40})
            self.assertEqual(decode(svg), ("Code128", "Hello 123"))


if __name__ == "__main__":
    unittest.main()
