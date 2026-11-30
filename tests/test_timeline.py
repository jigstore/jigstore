import json
import os
import re
import tempfile
import unittest

from jigstore.chart.render import SpecError
from jigstore.timeline import render_timeline

HERE = os.path.dirname(__file__)
PLAN = json.load(open(os.path.join(HERE, "..", "examples", "timeline.json"), encoding="utf-8"))


def bars(svg):
    return [
        (float(x), float(w)) for x, w in re.findall(r'<rect x="([\d.]+)" y="[\d.]+" width="([\d.]+)" height="16"', svg)
    ]


class Timeline(unittest.TestCase):
    def test_example_renders_groups_milestone_today_and_markers(self):
        svg = render_timeline(PLAN)
        for text in ("Platform", "Jigs", "Marketing", "Today", "Code freeze", "Ankit", "45%"):
            self.assertIn(f">{text}<", svg)
        self.assertEqual(svg.count('Z" fill='), 1)  # one diamond for the milestone

    def test_bars_scale_with_duration_and_end_is_inclusive(self):
        svg = render_timeline(
            {
                "tasks": [
                    {"name": "a", "start": "2026-01-01", "end": "2026-01-01"},
                    {"name": "b", "start": "2026-01-01", "end": "2026-01-10"},
                ]
            }
        )
        (x1, w1), (x2, w2) = bars(svg)
        self.assertAlmostEqual(x1, x2, places=1)
        self.assertAlmostEqual(w2 / w1, 10, delta=0.2)

    def test_month_dates(self):
        svg = render_timeline({"tasks": [{"name": "q1", "start": "2026-01", "end": "2026-03"}], "labels": "dates"})
        self.assertIn("Jan 1 to Mar 31", svg)

    def test_from_csv(self):
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, "plan.csv"), "w") as f:
                f.write(
                    "Name,Start,End,Group,Owner,Progress\nBuild,2026-01-05,2026-01-20,Eng,Ana,50%\nShip,2026-01-22,,Eng,,\n"
                )
            svg = render_timeline({"from": "plan.csv"}, "svg", d)
            self.assertIn(">Build<", svg)
            self.assertIn(">Ana<", svg)
            with self.assertRaises(SpecError):
                render_timeline({"from": "plan.csv"})

    def test_deterministic(self):
        self.assertEqual(render_timeline(PLAN), render_timeline(PLAN))

    def test_errors(self):
        bad = [
            {},
            {"tasks": []},
            {"tasks": [{"start": "2026-01-01", "end": "2026-01-02"}]},
            {"tasks": [{"name": "x", "start": "2026-02-01", "end": "2026-01-01"}]},
            {"tasks": [{"name": "x", "start": "soon", "end": "2026-01-01"}]},
            {"tasks": [{"name": "x", "start": "2026-01-01", "ned": "2026-02-01"}]},
            {"tasks": [{"name": "x", "date": "2026-01-01", "progress": 150}]},
            {"tasks": [{"name": "x", "date": "2026-01-01"}], "today": "tomorrow"},
            {"tasks": [{"name": "x", "date": "2026-01-01"}], "labels": "all"},
            {"tasks": [{"name": "x", "date": "2026-01-01", "color": "url(#x)"}]},
            {"tasks": [{"name": "x"}]},
        ]
        for spec in bad:
            with self.subTest(spec=spec), self.assertRaises(SpecError):
                render_timeline(spec)


if __name__ == "__main__":
    unittest.main()
