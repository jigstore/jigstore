import json
import os
import random
import unittest
import xml.etree.ElementTree as ET

from jigstore.chart.render import SpecError
from jigstore.diagram import layout, render_diagram
from jigstore.diagram.render import _parse

HERE = os.path.dirname(__file__)
EXAMPLES = json.load(open(os.path.join(HERE, "..", "examples", "diagrams.json"), encoding="utf-8"))


def boxes(spec):
    s = dict(spec)
    nodes, edges = _parse(s)
    lay = layout(nodes, edges, s.get("direction", "down"))
    rects = [
        (nd["id"], cx - nd["w"] / 2, cy - nd["h"] / 2, cx + nd["w"] / 2, cy + nd["h"] / 2, nd["group"])
        for nd, (cx, cy) in zip(nodes, lay["centers"])
    ]
    return rects, lay


def overlap(a, b, pad=0.0):
    return a[1] < b[3] - pad and b[1] < a[3] - pad and a[2] < b[4] - pad and b[2] < a[4] - pad


class Diagram(unittest.TestCase):
    def test_examples_render_and_parse(self):
        for name, spec in EXAMPLES.items():
            svg = render_diagram(spec)
            ET.fromstring(svg)
            self.assertEqual(svg, render_diagram(spec), name)
            for nd in _parse(dict(spec))[0]:
                self.assertIn(nd["label"].split()[0], svg)

    def test_nodes_never_overlap_and_groups_hold_their_nodes(self):
        for name, spec in EXAMPLES.items():
            rects, lay = boxes(spec)
            for i, a in enumerate(rects):
                for b in rects[i + 1 :]:
                    self.assertFalse(overlap(a, b), f"{name}: {a[0]} overlaps {b[0]}")
            for g, (x0, y0, x1, y1) in lay["boxes"].items():
                for r in rects:
                    inside = x0 <= r[1] and r[3] <= x1 and y0 <= r[2] and r[4] <= y1
                    if r[5] == g:
                        self.assertTrue(inside, f"{name}: {r[0]} outside its group {g}")
                    else:
                        self.assertFalse(overlap(r, (g, x0, y0, x1, y1)), f"{name}: {r[0]} inside group {g}")

    def test_layers_follow_edges_and_cycles_still_lay_out(self):
        rects, lay = boxes({"edges": ["A -> B -> C", "C -> A"]})
        ys = {r[0]: r[2] for r in rects}
        self.assertLess(ys["A"], ys["B"])
        self.assertLess(ys["B"], ys["C"])

    def test_direction_right_runs_left_to_right(self):
        rects, _ = boxes({"edges": ["A -> B -> C"], "direction": "right"})
        xs = {r[0]: r[1] for r in rects}
        self.assertLess(xs["A"], xs["B"])
        self.assertLess(xs["B"], xs["C"])

    def test_edge_forms_and_labels(self):
        svg = render_diagram(
            {
                "edges": [
                    "A -> B",
                    ["B", "C", "yes"],
                    {"from": "C", "to": "A", "label": "retry", "dashed": True},
                    ["C", "C"],
                ]
            }
        )
        self.assertIn(">yes<", svg)
        self.assertIn(">retry<", svg)
        self.assertIn('stroke-dasharray="5 4"', svg)
        self.assertEqual(svg.count('marker-end="url(#a)"'), 4)

    def test_shapes_and_aliases(self):
        spec = {"nodes": [{"id": s, "shape": s} for s in ("box", "round", "pill", "decision", "circle", "database")]}
        svg = render_diagram(spec)
        self.assertIn("<circle", svg)
        self.assertIn("A", svg)
        with self.assertRaisesRegex(SpecError, 'did you mean "diamond"'):
            render_diagram({"nodes": [{"id": "x", "shape": "diamonds"}]})

    def test_text_is_escaped_everywhere(self):
        spec = {"edges": [["<b>x</b>", 'a"&b', "<i>"]], "title": "<script>"}
        svg = render_diagram(spec)
        ET.fromstring(svg)
        self.assertNotIn("<b>", svg)
        self.assertNotIn("<script>", svg)
        dio = render_diagram(spec, "drawio")
        root = ET.fromstring(dio)
        values = [c.get("value") for c in root.iter("mxCell") if c.get("value")]
        self.assertIn("<b>x</b>", values)  # the text survives, as text
        for c in root.iter("mxCell"):
            if c.get("style"):
                self.assertIn("html=0", c.get("style"))

    def test_drawio_has_every_node_edge_and_group(self):
        spec = EXAMPLES["architecture"]
        root = ET.fromstring(render_diagram(spec, "drawio"))
        cells = list(root.iter("mxCell"))
        nodes, edges = _parse(dict(spec))
        self.assertEqual(sum(c.get("vertex") == "1" for c in cells), len(nodes) + len(spec["groups"]))
        self.assertEqual(sum(c.get("edge") == "1" for c in cells), len(edges))
        ids = {c.get("id") for c in cells}
        for c in cells:
            if c.get("edge") == "1":
                self.assertIn(c.get("source"), ids)
                self.assertIn(c.get("target"), ids)
        grouped = [c for c in cells if c.get("parent", "").startswith("g")]
        self.assertTrue(grouped)

    def test_errors_say_how_to_fix(self):
        cases = [
            ({}, "nodes"),
            ({"edges": ["A ->"]}, "A -> B"),
            ({"edges": [["A"]]}, "from"),
            ({"edges": [5]}, "A"),
            ({"nodes": [{"id": "a", "colour": "red"}]}, 'did you mean "color"'),
            ({"edges": ["a -> b"], "direction": "up"}, "direction"),
            ({"groups": {"g": "a"}}, "list its nodes"),
            ({"nodes": [str(i) for i in range(200)]}, "too many nodes"),
            ({"edges": ["a -> b"], "flow": 1}, "unknown option"),
            ({"nodes": [{"id": "a", "color": "url(x)"}]}, "not a color"),
        ]
        for spec, msg in cases:
            with self.assertRaisesRegex(SpecError, msg):
                render_diagram(spec)
        with self.assertRaisesRegex(SpecError, "png or drawio"):
            render_diagram({"edges": ["a -> b"]}, "md")

    def test_random_graphs_lay_out_without_overlaps(self):
        r = random.Random(7)
        for i in range(150):
            n = r.randint(1, 25)
            names = [f"node {k}" + (" with a longer label" if r.random() < 0.2 else "") for k in range(n)]
            edges = [[r.choice(names), r.choice(names)] for _ in range(r.randint(0, n * 2))]
            groups = {}
            if r.random() < 0.6 and n > 3:
                pick = r.sample(names, n)
                a = r.randint(1, n // 2)
                groups = {"G1": pick[:a], "G2": pick[a : a + r.randint(1, max(1, n // 3))]}
            spec = {"edges": edges, "nodes": names, "groups": groups, "direction": r.choice(["down", "right"])}
            try:
                svg = render_diagram(spec)
            except SpecError:
                continue
            ET.fromstring(svg)
            rects, lay = boxes(spec)
            for a_i, a in enumerate(rects):
                for b in rects[a_i + 1 :]:
                    self.assertFalse(overlap(a, b), f"case {i}: {a[0]} overlaps {b[0]}")
            for g, box in lay["boxes"].items():
                for rr in rects:
                    if rr[5] != g:
                        self.assertFalse(overlap(rr, (g, *box)), f"case {i}: {rr[0]} inside group {g}")
            gb = list(lay["boxes"].values())
            if len(gb) == 2:
                self.assertFalse(overlap(("a", *gb[0]), ("b", *gb[1])), f"case {i}: groups overlap")


if __name__ == "__main__":
    unittest.main()
