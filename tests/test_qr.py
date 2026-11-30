"""QR jig. The decode tests need zxing-cpp and numpy (installed in the qr-decode CI job);
the structure tests run everywhere."""

import random
import unittest

from jigstore.chart.render import SpecError
from jigstore.qr import payload, render_qr
from jigstore.qr.encode import ECLS, capacity, encode

try:
    import numpy as np
    import zxingcpp
except ImportError:  # pragma: no cover - optional
    zxingcpp = None


def image(m, scale=4, quiet=4):
    n = len(m)
    a = np.full(((n + 2 * quiet) * scale,) * 2, 255, np.uint8)
    for y, row in enumerate(m):
        for x, v in enumerate(row):
            if v:
                a[(y + quiet) * scale : (y + quiet + 1) * scale, (x + quiet) * scale : (x + quiet + 1) * scale] = 0
    return a


def decode(m):
    r = zxingcpp.read_barcodes(image(m, 3 if len(m) > 117 else 4))
    return r[0].text if r else None


class Structure(unittest.TestCase):
    def test_sizes_and_finders(self):
        for ver, n in ((1, 10), (2, 20), (7, 140), (40, 2900)):
            m = encode(b"a" * min(n, capacity(ver, "L")), "L", boost=False)
            self.assertEqual(len(m), 4 * ver + 17)
            for x0, y0 in ((0, 0), (len(m) - 7, 0), (0, len(m) - 7)):
                ring = [m[y0][x0 + i] for i in range(7)]
                self.assertEqual(ring, [True] * 7)
                self.assertFalse(m[y0 + 1][x0 + 1])
                self.assertTrue(m[y0 + 3][x0 + 3])

    def test_capacity_table(self):
        self.assertEqual(capacity(1, "L"), 17)
        self.assertEqual(capacity(1, "H"), 7)
        self.assertEqual(capacity(40, "L"), 2953)
        self.assertEqual(capacity(40, "H"), 1273)

    def test_level_is_raised_for_free(self):
        self.assertEqual(len(encode(b"hi", "L")), 21)

    def test_deterministic(self):
        self.assertEqual(render_qr({"text": "same"}), render_qr({"text": "same"}))


@unittest.skipIf(zxingcpp is None, "zxing-cpp not installed")
class Decodes(unittest.TestCase):
    def test_every_version_and_level(self):
        rng = random.Random(7)
        chars = "abcdefghijklmnopqrstuvwxyz0123456789 :/.-_?=&"
        for ver in range(1, 41):
            for ecl in ECLS:
                lo = capacity(ver - 1, ecl) + 1 if ver > 1 else 1
                text = "".join(rng.choice(chars) for _ in range(rng.randint(lo, capacity(ver, ecl))))
                with self.subTest(ver=ver, ecl=ecl):
                    m = encode(text.encode(), ecl, boost=False)
                    self.assertEqual(len(m), 4 * ver + 17)
                    self.assertEqual(decode(m), text)

    def test_unicode_and_wifi(self):
        for t in ("héllo wörld ✓ 日本", payload({"wifi": {"ssid": "A;B", "password": "p:w"}})):
            self.assertEqual(decode(encode(t.encode())), t)


class Spec(unittest.TestCase):
    def test_wifi_escapes_special_characters(self):
        self.assertEqual(
            payload({"wifi": {"ssid": 'Office; "2F"', "password": "a\\b:c", "hidden": True}}),
            'WIFI:T:WPA;S:Office\\; \\"2F\\";P:a\\\\b\\:c;H:true;;',
        )
        self.assertEqual(payload({"wifi": {"ssid": "Guest"}}), "WIFI:T:nopass;S:Guest;;")

    def test_label_and_options(self):
        svg = render_qr({"url": "https://jigstore.dev", "label": "<scan>", "size": 300, "bg": "none"})
        self.assertIn("&lt;scan&gt;", svg)
        self.assertNotIn("<rect", svg)
        self.assertIn('width="300"', svg)

    def test_errors(self):
        bad = [
            {},
            {"text": "a", "url": "https://a"},
            {"url": "jigstore.dev"},
            {"text": ""},
            {"text": "a", "ec": "X"},
            {"text": "a", "color": "#eee"},
            {"text": "a", "colour": "#000"},
            {"wifi": {"ssid": "x", "type": "WPA"}},
            {"wifi": {"ssid": "x", "pass": "y"}},
            {"text": "a" * 3000},
            {"text": "a", "size": 10},
        ]
        for spec in bad:
            with self.subTest(spec=spec), self.assertRaises(SpecError):
                render_qr(spec)


if __name__ == "__main__":
    unittest.main()
