"""Chart and table options added in 0.3: file input for charts, date axes, second y axis,
log scale, Indian number format, strict options, and table groups, rules and wrapping."""

import os
import re
import tempfile
import unittest

from jigstore.chart.dates import parse, short_labels, ticks
from jigstore.chart.render import SpecError, fmt, group, render
from jigstore.table import render_table

CSV = "Month,Revenue,Margin\n2026-01,1240000,18.5\n2026-02,1310000,19.2\n2026-03,1180000,16.8\n"


class Numbers(unittest.TestCase):
    def test_indian_grouping_and_units(self):
        self.assertEqual(group("1234567.5", "indian"), "12,34,567.5")
        self.assertEqual(group("-123", "indian"), "-123")
        self.assertEqual(fmt(1240000, system="indian"), "12.4L")
        self.assertEqual(fmt(12345678, system="indian"), "1.23Cr")
        self.assertEqual(fmt(123456, compact=False, system="indian", pre="₹"), "₹1,23,456")
        self.assertEqual(fmt(1240000), "1.24M")

    def test_chart_and_table_use_it(self):
        svg = render({"data": {"a": 1240000, "b": 905000}, "numbers": "indian"})
        self.assertIn("12.4L", svg)
        md = render_table({"numbers": "indian", "rows": [{"R": 1240000}], "columns": [{"key": "R", "format": "money"}]})
        self.assertIn("$12.40L", md)
        with self.assertRaises(SpecError):
            render({"data": {"a": 1}, "numbers": "roman"})


class StrictOptions(unittest.TestCase):
    def test_unknown_option_suggests_the_right_one(self):
        with self.assertRaisesRegex(SpecError, 'unknown option "colour"; did you mean "colors"'):
            render({"data": {"a": 1}, "colour": "red"})
        with self.assertRaisesRegex(SpecError, 'did you mean "columns"'):
            render_table({"rows": [{"a": 1}], "colums": ["a"]})
        with self.assertRaisesRegex(SpecError, 'did you mean "format"'):
            render_table({"rows": [{"a": 1}], "columns": [{"key": "a", "fromat": "money"}]})

    def test_unknown_type_suggests(self):
        with self.assertRaisesRegex(SpecError, 'did you mean "bar"'):
            render({"type": "bars", "data": {"a": 1}})

    def test_private_keys_are_allowed(self):
        render({"data": {"a": 1}, "_note": "for me", "$schema": "x"})


class FromFile(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        with open(os.path.join(self.d.name, "sales.csv"), "w") as f:
            f.write(CSV)

    def tearDown(self):
        self.d.cleanup()

    def test_columns_become_series(self):
        svg = render({"type": "line", "from": "sales.csv", "x": "Month", "y": ["Revenue", "Margin"]}, self.d.name)
        self.assertIn("Revenue", svg)
        self.assertIn("Margin", svg)

    def test_defaults_to_first_column_and_numeric_columns(self):
        svg = render({"type": "bar", "from": "sales.csv", "y": "Revenue"}, self.d.name)
        self.assertIn("Jan 2026", svg)

    def test_bad_column_suggests(self):
        with self.assertRaisesRegex(SpecError, 'did you mean "Revenue"'):
            render({"from": "sales.csv", "y": "Revenu"}, self.d.name)

    def test_refused_without_base_dir(self):
        with self.assertRaisesRegex(SpecError, "only the CLI"):
            render({"from": "sales.csv"})

    def test_scatter_and_histogram(self):
        render({"type": "scatter", "from": "sales.csv", "x": "Revenue", "y": "Margin"}, self.d.name)
        render({"type": "histogram", "from": "sales.csv", "y": "Margin"}, self.d.name)

    def test_cannot_escape_base_dir(self):
        with self.assertRaises(SpecError):
            render({"from": "../x.csv"}, self.d.name)


class Dates(unittest.TestCase):
    def test_parse(self):
        self.assertEqual(parse("1970-01-02"), 1.0)
        self.assertIsNone(parse("2026-13-01"))
        self.assertIsNone(parse("Q1"))

    def test_ticks_pick_round_units(self):
        lo, hi = parse("2026-01-03"), parse("2026-04-02")
        _, labels = ticks(lo, hi, 6)
        self.assertEqual(labels[:2], ["Feb 2026", "Mar"])
        _, labels = ticks(parse("2020-01-01"), parse("2026-01-01"), 8)
        self.assertIn("2024", labels)

    def test_line_spaces_points_by_time(self):
        svg = render({"type": "line", "x": ["2026-01-01", "2026-01-02", "2026-03-01"], "series": {"a": [1, 2, 3]}})
        xs = [float(m) for m in re.findall(r'<circle cx="([\d.]+)"', svg)]
        self.assertGreater(xs[2] - xs[1], 10 * (xs[1] - xs[0]))
        cat = render(
            {
                "type": "line",
                "xtype": "category",
                "x": ["2026-01-01", "2026-01-02", "2026-03-01"],
                "series": {"a": [1, 2, 3]},
            }
        )
        xs = [float(m) for m in re.findall(r'<circle cx="([\d.]+)"', cat)]
        self.assertAlmostEqual(xs[2] - xs[1], xs[1] - xs[0], places=1)

    def test_short_labels(self):
        self.assertEqual(short_labels(["2026-11", "2026-12", "2027-01"]), ["Nov 2026", "Dec", "Jan 2027"])
        self.assertIsNone(short_labels(["2026-11", "x"]))


class SecondAxis(unittest.TestCase):
    SPEC = {"type": "bar", "x": ["A", "B"], "series": {"Revenue": [100, 120], "Margin": [12, 18]}, "y2": "Margin"}

    def test_bar_with_line_on_right_axis(self):
        svg = render(dict(self.SPEC, y2suffix="%"))
        self.assertIn(">20%<", svg)
        self.assertIn('stroke-linejoin="round"', svg)

    def test_line_y2_is_dashed(self):
        svg = render(dict(self.SPEC, type="line"))
        self.assertIn('stroke-dasharray="6 4"', svg)

    def test_errors(self):
        with self.assertRaisesRegex(SpecError, 'did you mean "Margin"'):
            render(dict(self.SPEC, y2="Margn"))
        with self.assertRaises(SpecError):
            render(dict(self.SPEC, y2=["Revenue", "Margin"]))
        with self.assertRaises(SpecError):
            render(dict(self.SPEC, type="hbar"))


class LogScale(unittest.TestCase):
    def test_powers_of_ten(self):
        svg = render({"type": "line", "scale": "log", "data": {"a": 12, "b": 5200, "c": 1200000}})
        for t in (">10<", ">1K<", ">100K<", ">1M<"):
            self.assertIn(t, svg)

    def test_needs_positive_values(self):
        with self.assertRaisesRegex(SpecError, "above 0"):
            render({"type": "bar", "scale": "log", "data": {"a": 0, "b": 5}})
        with self.assertRaises(SpecError):
            render({"type": "area", "scale": "log", "data": {"a": 1, "b": 5}})
        with self.assertRaises(SpecError):
            render({"scale": "loud", "data": {"a": 1}})

    def test_bar_and_scatter(self):
        render({"type": "bar", "scale": "log", "data": {"a": 3, "b": 30000}})
        render({"type": "scatter", "scale": "log", "data": [[1, 3], [2, 3000]]})


class TableGroups(unittest.TestCase):
    ROWS = [
        {"Region": "North", "City": "Delhi", "Revenue": 100},
        {"Region": "South", "City": "Chennai", "Revenue": 50},
        {"Region": "North", "City": "Jaipur", "Revenue": 20},
    ]

    def test_subtotals_after_each_group(self):
        md = render_table({"rows": self.ROWS, "group": "Region", "total": {"Region": "Total", "Revenue": "sum"}})
        lines = md.strip().splitlines()[2:]
        self.assertEqual(
            [ln.split("|")[1].strip() for ln in lines],
            ["North", "North", "**North total**", "South", "**South total**", "**Total**"],
        )
        self.assertIn("**120**", md)

    def test_default_sums_numeric_columns(self):
        md = render_table({"rows": self.ROWS, "group": "Region"})
        self.assertIn("**120**", md)
        for out in ("svg", "html", "csv"):
            render_table({"rows": self.ROWS, "group": "Region"}, out)

    def test_bad_group(self):
        with self.assertRaises(SpecError):
            render_table({"rows": self.ROWS, "group": "Nope"})


class TableRules(unittest.TestCase):
    def test_rules_color_cells(self):
        spec = {
            "rows": [{"m": -3}, {"m": 25}, {"m": 5}],
            "columns": [{"key": "m", "rules": [{"below": 0, "color": "#dc2626"}, {"above": 20, "bg": "#dcfce7"}]}],
        }
        html = render_table(spec, "html")
        self.assertIn("color:#dc2626", html)
        self.assertIn("background:#dcfce7", html)
        self.assertEqual(html.count("#dc2626"), 1)

    def test_bad_rules(self):
        for rules in ([{"color": "red"}], [{"below": "x", "color": "red"}], [{"below": 0, "color": "url(x)"}], "x"):
            with self.subTest(rules=rules), self.assertRaises(SpecError):
                render_table({"rows": [{"m": 1}], "columns": [{"key": "m", "rules": rules}]})


class TableWrap(unittest.TestCase):
    def test_long_text_wraps_in_images(self):
        long = "Two enterprise deals closed in the last week of the quarter"
        svg = render_table({"rows": [{"Note": long}], "columns": [{"key": "Note", "wrap": True, "width": 200}]}, "svg")
        self.assertGreater(svg.count("<text"), 2)
        self.assertNotIn("…", svg)
        cut = render_table({"rows": [{"Note": long}], "columns": [{"key": "Note", "width": 200}]}, "svg")
        self.assertIn("…", cut)


if __name__ == "__main__":
    unittest.main()
