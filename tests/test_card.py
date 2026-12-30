import re
import unittest
import xml.etree.ElementTree as ET

from jigstore.card import PRESETS, SpecError, render_card
from jigstore.card.render import width
from jigstore.registry import Jig
from jigstore.testing import check_jig

JIG = Jig(
    name="card",
    summary="a title and a few fields -> a social card, OG image, certificate or report cover as SVG or PNG",
    render=lambda spec, fmt="svg", base_dir=None: render_card(spec, fmt, base_dir),
    formats=("svg",),
    default="svg",
    example={"title": "Ship faster", "subtitle": "Notes from the launch", "footer": "jigstore.dev"},
    package="jigstore.card",
    builtin=True,
)
NS = "{http://www.w3.org/2000/svg}"


def texts(svg):
    """(text, x, size, anchor, bold, serif) for every <text>, plus the canvas size."""
    root = ET.fromstring(svg)
    W, H = int(root.get("width")), int(root.get("height"))
    out = []
    for t in root.iter(NS + "text"):
        out.append(
            (
                t.text,
                float(t.get("x")),
                float(t.get("y")),
                float(t.get("font-size")),
                t.get("text-anchor", "start"),
                t.get("font-weight") == "700",
                t.get("font-family") is not None,
            )
        )
    return W, H, out


def assert_inside(tc, svg):
    """Every line's estimated box lies inside the canvas, and lines do not overlap vertically."""
    W, H, items = texts(svg)
    for t, x, y, size, anchor, bold, serif in items:
        w = width(t, size, bold, serif)
        x0 = x if anchor == "start" else x - w / 2 if anchor == "middle" else x - w
        tc.assertGreaterEqual(x0, 0, t)
        tc.assertLessEqual(x0 + w, W, t)
        tc.assertGreaterEqual(y - size, 0, t)
        tc.assertLessEqual(y + size * 0.25, H, t)
    return W, H


class Contract(unittest.TestCase):
    def test_check_jig(self):
        check_jig(JIG)


class Sizes(unittest.TestCase):
    def test_exact_preset_sizes(self):
        for name, (w, h) in PRESETS.items():
            svg = render_card({"title": "Hello", "size": name})
            self.assertIn(f'width="{w}" height="{h}" viewBox="0 0 {w} {h}"', svg, name)

    def test_defaults_per_kind(self):
        self.assertIn('width="1200" height="630"', render_card({"title": "A"}))
        self.assertIn('width="1123" height="794"', render_card({"kind": "certificate", "name": "A B"}))
        self.assertIn('width="794" height="1123"', render_card({"kind": "cover", "title": "A"}))

    def test_custom_size_and_bad_size(self):
        self.assertIn('width="640" height="360"', render_card({"title": "A", "size": "640x360"}))
        for bad in ("100x100", "9999x9999", "huge", 5):
            with self.assertRaises(SpecError):
                render_card({"title": "A", "size": bad})
        with self.assertRaises(SpecError) as cm:
            render_card({"title": "A", "size": "sqare"})
        self.assertIn("square", str(cm.exception))


class Fit(unittest.TestCase):
    def test_long_english_title_wraps_inside_the_canvas(self):
        title = (
            "How we cut our monthly infrastructure bill by sixty percent without changing a single line of "
            "application code"
        )
        self.assertGreater(len(title), 100)
        svg = render_card({"title": title + " or retiring anything", "subtitle": "Notes", "footer": "example.com"})
        _, _, items = texts(svg)
        self.assertGreaterEqual(len([i for i in items if i[3] > 40]), 3)  # several title lines
        assert_inside(self, svg)

    def test_long_hyphenated_name_breaks_after_hyphen_not_mid_word(self):
        name = "Alexandria Featherstonehaugh-Cholmondeley-Bartholomew III"
        svg = render_card({"kind": "certificate", "name": name, "course": "Safety", "date": "2026-01-01"})
        _, _, items = texts(svg)
        words = set(name.replace("-", "- ").split())
        for it in items:
            for w in (it[0] or "").replace("-", "- ").split():
                if w[:4] in ("Alex", "Feat", "Chol", "Bart", "III"):
                    self.assertIn(w, words)  # no word cut in the middle
        assert_inside(self, svg)

    def test_130_character_title_in_every_preset(self):
        title = " ".join(
            ["Distributed"] * 4 + ["systems", "fail", "in", "boring", "ways", "and", "we", "can", "plan", "for", "that"]
        )
        title = title[:130].rstrip()
        for name in PRESETS:
            assert_inside(self, render_card({"title": title, "size": name, "subtitle": "A short line"}))

    def test_devanagari_title(self):
        svg = render_card(
            {"title": "भारत में डिजिटल भुगतान का भविष्य और छोटे व्यापारियों के लिए नई संभावनाएँ", "subtitle": "एक विस्तृत रिपोर्ट"}
        )
        assert_inside(self, svg)

    def test_certificate_long_name_and_course(self):
        svg = render_card(
            {
                "kind": "certificate",
                "name": "Ana María Núñez-Östergaard",
                "course": "Advanced Distributed Systems Engineering with Cloud Native Observability and Incident Response Practice",
                "date": "2026-12-30",
                "issuer": "Jigstore Academy",
            }
        )
        self.assertIn("Ana María", svg)
        assert_inside(self, svg)

    def test_square_card_with_three_bullets(self):
        svg = render_card({"title": "Three things", "size": "square", "bullets": ["One", "Two", "Three"]})
        self.assertEqual(svg.count("<rect x"), 4)  # top bar plus one marker per bullet
        assert_inside(self, svg)

    def test_one_unbreakable_word_is_split_not_overflowed(self):
        assert_inside(self, render_card({"title": "A" * 150}))
        assert_inside(self, render_card({"title": "superlongwordwithoutspaces" * 6, "size": "640x360"}))

    def test_too_much_text_is_an_error_not_an_overflow(self):
        with self.assertRaises(SpecError) as cm:
            render_card({"title": "word " * 39, "subtitle": "s " * 140, "bullets": ["x " * 70] * 5, "size": "320x320"})
        self.assertIn("does not fit", str(cm.exception))

    def test_footer_too_long(self):
        with self.assertRaises(SpecError):
            render_card({"title": "A", "footer": "w" * 119, "size": "320x320"})


class Input(unittest.TestCase):
    def test_deterministic(self):
        spec = {"title": "Same", "bullets": ["a", "b"]}
        self.assertEqual(render_card(spec), render_card(dict(spec)))

    def test_valid_xml_with_hostile_text(self):
        svg = render_card({"title": "<script>alert(1)</script> & \x00 \u202e", "font": "Inter, sans-serif"})
        ET.fromstring(svg)
        self.assertNotIn("<script>", svg)
        self.assertNotIn("\u202e", svg)

    def test_required_and_unknown_fields(self):
        for bad in (
            {},
            {"title": ""},
            {"title": 5},
            {"kind": "certificate"},
            {"kind": "poster", "title": "A"},
            {"title": "A", "colour": "#fff"},
            {"title": "A", "name": "B"},
            {"title": "A", "color": "red"},
            {"title": "A", "theme": "neon"},
            {"title": "A", "font": "x;}<"},
            {"title": "A", "bullets": []},
            {"title": "A", "bullets": ["x"] * 6},
            {"title": "x" * 201},
        ):
            with self.subTest(bad):
                with self.assertRaises(SpecError):
                    render_card(bad)

    def test_unknown_option_suggests(self):
        with self.assertRaises(SpecError) as cm:
            render_card({"title": "A", "subtite": "x"})
        self.assertIn("subtitle", str(cm.exception))

    def test_low_contrast_accent_still_readable(self):
        svg = render_card({"title": "A", "kicker": "Hi", "color": "#ffffff"})
        self.assertRegex(svg, r'fill="#111827"[^>]*>HI<')

    def test_png_format_is_not_a_render_format(self):
        with self.assertRaises(SpecError):
            render_card({"title": "A"}, "png")

    def test_only_hex_colors(self):
        self.assertTrue(
            re.search(r'fill="#abc', render_card({"title": "A", "bg": "#abc"})) is None
        )  # expanded to 6 digits
        self.assertIn("#aabbcc", render_card({"title": "A", "bg": "#abc"}))


if __name__ == "__main__":
    unittest.main()
