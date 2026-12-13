"""Diagram jig: nodes and edges in; a flowchart or boxes-and-arrows architecture diagram out.

Layout is automatic and deterministic (a layered layout, in pure Python):
  1. break cycles (back edges are reversed for layout, then drawn the right way round)
  2. put each node in a layer by its longest path from a start node
  3. add placeholder points where an edge skips layers, so it routes around nodes
  4. order each layer to reduce crossings (barycenter sweeps), keeping each group together
  5. place nodes along each layer as close to their neighbours as spacing allows (exact
     least squares with ordering constraints, by pool-adjacent-violators)

Output is SVG, or a `.drawio` file with the same positions so a person can open the result in
draw.io and edit it. The jig never decides content: the agent gives the nodes and edges.
"""

from __future__ import annotations

from html import escape

from ..chart.render import (
    MAX_TEXT,
    Canvas,
    SpecError,
    _load,
    _mix,
    check_options,
    color,
    fit,
    n,
    on,
    suggest,
    text_w,
)

OPTIONS = frozenset("nodes edges groups direction title subtitle theme palette colors font bg".split())
NODE_KEYS = frozenset("id label shape color group".split())
EDGE_KEYS = frozenset("from to label dashed".split())
SHAPES = ("box", "round", "pill", "diamond", "circle", "db")
SHAPE_ALIASES = {
    "rect": "box", "rectangle": "box", "rounded": "round", "terminal": "pill", "start": "pill",
    "end": "pill", "decision": "diamond", "rhombus": "diamond", "ellipse": "circle",
    "database": "db", "cylinder": "db", "store": "db",
}  # fmt: skip
MAX_NODES = 150
MAX_EDGES = 300
MAX_GROUPS = 30
MAX_DUMMIES = 2000  # placeholder points on long edges; bounds layout time
FONT = 13
LINE = 17
GAP = 36  # between nodes in a layer
DUMMY_GAP = 14
LAYER_GAP = 64
GPAD = 22  # group box padding around its nodes
BAND_GAP = 20  # between a group box and whatever is beside it
GTOP = 24  # room for the group label
MARGIN = 16
MAX_SIZE = 4000


# ---------------------------------------------------------------- spec


def _wrap(label: str, maxw: float = 170) -> list[str]:
    lines, cur = [], ""
    for word in label.split():
        trial = f"{cur} {word}" if cur else word
        if text_w(trial, FONT) <= maxw or not cur:
            cur = trial
        else:
            lines.append(cur)
            cur = word
    if cur:
        lines.append(cur)
    lines = lines or [""]
    if len(lines) > 3:
        lines = lines[:2] + [" ".join(lines[2:])]
    return [fit(x, FONT, maxw) for x in lines]


def _size(shape: str, lines: list[str]) -> tuple[float, float]:
    tw = max(text_w(x, FONT) for x in lines)
    th = LINE * len(lines)
    if shape == "diamond":
        return max(tw * 1.5 + 36, 110), max(th * 1.6 + 28, 64)
    if shape == "circle":
        d = max(tw + 28, th + 28, 56)
        return d, d
    w, h = max(tw + 28, 96), max(th + 18, 40)
    if shape == "pill":
        w += h / 2
    if shape == "db":
        h += 12
    return w, h


def _ident(v, where) -> str:
    if isinstance(v, bool) or not isinstance(v, (str, int, float)) or str(v).strip() == "":
        raise SpecError(f'{where}: a node is named by text, like "API"; got {v!r}')
    return str(v).strip()[:MAX_TEXT]


def _parse(s):
    nodes: dict[str, dict] = {}

    def add(nid, where, **kw):
        if nid not in nodes:
            if len(nodes) >= MAX_NODES:
                raise SpecError(f"too many nodes (max {MAX_NODES}); split the diagram")
            nodes[nid] = {"id": nid, "label": nid, "shape": "box", "color": None, "group": None}
        node = nodes[nid]
        for k, v in kw.items():
            if v is not None:
                node[k] = v
        return node

    raw_nodes = s.get("nodes", [])
    if not isinstance(raw_nodes, list):
        raise SpecError('"nodes" must be a list, like ["API", {"id": "db", "label": "Postgres", "shape": "db"}]')
    for i, v in enumerate(raw_nodes):
        where = f"node {i + 1}"
        if isinstance(v, dict):
            check_options(v, NODE_KEYS, "diagram")
            nid = _ident(v.get("id", v.get("label")), where)
            shape = v.get("shape")
            if shape is not None:
                shape = SHAPE_ALIASES.get(str(shape).lower(), str(shape).lower())
                if shape not in SHAPES:
                    raise SpecError(
                        f"{where}: unknown shape {v['shape']!r}{suggest(shape, SHAPES)}; use {', '.join(SHAPES)}"
                    )
            label = v.get("label")
            if label is not None and (isinstance(label, (dict, list, bool))):
                raise SpecError(f"{where}: label must be text")
            add(
                nid,
                where,
                label=str(label)[:MAX_TEXT] if label is not None else None,
                shape=shape,
                color=color(v["color"], f"{where} color") if "color" in v else None,
                group=_ident(v["group"], f"{where} group") if "group" in v else None,
            )
        else:
            add(_ident(v, where), where)

    raw_edges = s.get("edges", [])
    if not isinstance(raw_edges, list):
        raise SpecError('"edges" must be a list, like [["API", "DB"], ["A", "B", "yes"], "A -> B -> C"]')
    edges = []
    for i, e in enumerate(raw_edges):
        where = f"edge {i + 1}"
        label, dashed = None, False
        if isinstance(e, str):
            parts = [p.strip() for p in e.split("->")]
            if len(parts) < 2 or any(not p for p in parts):
                raise SpecError(f'{where}: a text edge looks like "A -> B" or "A -> B -> C"; got {e!r}')
            pairs = list(zip(parts, parts[1:]))
        elif isinstance(e, list) and len(e) in (2, 3):
            pairs = [(e[0], e[1])]
            label = e[2] if len(e) == 3 else None
        elif isinstance(e, dict):
            check_options(e, EDGE_KEYS, "diagram")
            if "from" not in e or "to" not in e:
                raise SpecError(f'{where}: needs "from" and "to"')
            pairs = [(e["from"], e["to"])]
            label, dashed = e.get("label"), e.get("dashed", False) is True
        else:
            raise SpecError(f'{where}: use ["A", "B"], ["A", "B", "label"], "A -> B" or {{"from": "A", "to": "B"}}')
        if label is not None and isinstance(label, (dict, list, bool)):
            raise SpecError(f"{where}: label must be text")
        for a, b in pairs:
            if len(edges) >= MAX_EDGES:
                raise SpecError(f"too many edges (max {MAX_EDGES}); split the diagram")
            a, b = add(_ident(a, where), where)["id"], add(_ident(b, where), where)["id"]
            edges.append(
                {"a": a, "b": b, "label": str(label)[:80] if label not in (None, "") else None, "dashed": dashed}
            )

    groups = s.get("groups", {})
    if not isinstance(groups, dict) or len(groups) > MAX_GROUPS:
        raise SpecError(f'"groups" must be an object of up to {MAX_GROUPS} groups, like {{"AWS": ["API", "DB"]}}')
    for g, members in groups.items():
        g = _ident(g, "group")
        if not isinstance(members, list):
            raise SpecError(f'group {g!r}: list its nodes, like {{"{g}": ["API", "DB"]}}')
        for m in members:
            add(_ident(m, f"group {g}"), f"group {g}", group=g)
    if not nodes:
        raise SpecError('give "nodes" or "edges", like {"edges": ["Start -> Check -> Done"]}')
    if len({nd["group"] for nd in nodes.values() if nd["group"]}) > MAX_GROUPS:
        raise SpecError(f"too many groups (max {MAX_GROUPS})")
    return list(nodes.values()), edges


# ---------------------------------------------------------------- layout


def _pav(desired: list[float], seps: list[float]) -> list[float]:
    """Positions closest to `desired` (least squares) with x[i+1] - x[i] >= seps[i]."""
    off = [0.0]
    for sp in seps:
        off.append(off[-1] + sp)
    target = [d - o for d, o in zip(desired, off)]
    blocks: list[list[float]] = []  # [sum, count]
    for t in target:
        blocks.append([t, 1.0])
        while len(blocks) > 1 and blocks[-2][0] / blocks[-2][1] > blocks[-1][0] / blocks[-1][1]:
            s2, c2 = blocks.pop()
            blocks[-1][0] += s2
            blocks[-1][1] += c2
    out = []
    for total, cnt in blocks:
        out += [total / cnt] * int(cnt)
    return [y + o for y, o in zip(out, off)]


def _crossings(order_a, order_b, links) -> int:
    pa = {v: i for i, v in enumerate(order_a)}
    pb = {v: i for i, v in enumerate(order_b)}
    seg = sorted((pa[u], pb[v]) for u, v in links if u in pa and v in pb)
    count = 0
    for i in range(len(seg)):
        for j in range(i + 1, len(seg)):
            if seg[i][0] < seg[j][0] and seg[i][1] > seg[j][1]:
                count += 1
    return count


def layout(nodes, edges, direction="down"):
    """Positions in pixels: node centers, group boxes and edge waypoints. Pure function."""
    across = direction == "right"
    N = len(nodes)
    idx = {nd["id"]: i for i, nd in enumerate(nodes)}
    for nd in nodes:
        nd["lines"] = _wrap(nd["label"])
        nd["w"], nd["h"] = _size(nd["shape"], nd["lines"])
    main = [nd["w"] if across else nd["h"] for nd in nodes]
    cross = [nd["h"] if across else nd["w"] for nd in nodes]
    group = [nd["group"] for nd in nodes]

    # 1. cycles: iterative DFS in node order; an edge back to a node on the stack is reversed.
    out_adj: list[list[int]] = [[] for _ in range(N)]
    for e in edges:
        if e["a"] != e["b"]:
            out_adj[idx[e["a"]]].append(idx[e["b"]])
    state = [0] * N  # 0 new, 1 on stack, 2 done
    back = set()
    for root in range(N):
        if state[root]:
            continue
        stack = [(root, 0)]
        state[root] = 1
        while stack:
            u, k = stack[-1]
            if k < len(out_adj[u]):
                stack[-1] = (u, k + 1)
                v = out_adj[u][k]
                if state[v] == 1:
                    back.add((u, v))
                elif state[v] == 0:
                    state[v] = 1
                    stack.append((v, 0))
            else:
                state[u] = 2
                stack.pop()
    dag = []
    for e in edges:
        u, v = idx[e["a"]], idx[e["b"]]
        if u == v:
            continue
        dag.append((v, u) if (u, v) in back else (u, v))
    links = sorted(set(dag))

    # 2. layers by longest path, then pull start nodes down next to what they feed.
    preds: list[list[int]] = [[] for _ in range(N)]
    succs: list[list[int]] = [[] for _ in range(N)]
    for u, v in links:
        succs[u].append(v)
        preds[v].append(u)
    indeg = [len(p) for p in preds]
    queue = [i for i in range(N) if indeg[i] == 0]
    topo = []
    while queue:
        u = queue.pop(0)
        topo.append(u)
        for v in succs[u]:
            indeg[v] -= 1
            if indeg[v] == 0:
                queue.append(v)
    layer = [0] * N
    for u in topo:
        for v in succs[u]:
            layer[v] = max(layer[v], layer[u] + 1)
    for u in reversed(topo):
        if not preds[u] and succs[u]:
            layer[u] = min(layer[v] for v in succs[u]) - 1
    lo = min(layer)
    layer = [x - lo for x in layer]

    # 3. placeholder points on edges that skip layers.
    if sum(layer[v] - layer[u] - 1 for u, v in links) > MAX_DUMMIES:
        raise SpecError("too many edges skip several layers; split the diagram or link nearer steps")
    chains: dict[tuple[int, int], list[int]] = {}
    for u, v in links:
        chain = [u]
        for lay in range(layer[u] + 1, layer[v]):
            chain.append(len(main))
            main.append(0.0)
            cross.append(8.0)
            group.append(group[u] if group[u] is not None and group[u] == group[v] else None)
            layer.append(lay)
        chain.append(v)
        chains[(u, v)] = chain
    total = len(main)
    dummy = [i >= N for i in range(total)]
    up = [[] for _ in range(total)]
    down = [[] for _ in range(total)]
    for chain in chains.values():
        for a, b in zip(chain, chain[1:]):
            down[a].append(b)
            up[b].append(a)
    nl = max(layer) + 1
    layers = [[i for i in range(total) if layer[i] == k] for k in range(nl)]
    seg_links = [(a, b) for ch in chains.values() for a, b in zip(ch, ch[1:])]

    group_order = list(dict.fromkeys(g for g in group[:N] if g is not None))

    def cluster(order, key):
        blocks: dict[object, list[int]] = {}
        for v in order:
            blocks.setdefault(("g", group[v]) if group[v] is not None else ("n", v), []).append(v)
        ranked = sorted(blocks.values(), key=lambda b: (sum(key[v] for v in b) / len(b), b[0]))
        return [v for b in ranked for v in b]

    # 4. order layers: barycenter sweeps, groups kept together; keep the best ordering seen.
    def total_crossings(ls):
        return sum(_crossings(ls[k], ls[k + 1], seg_links) for k in range(len(ls) - 1))

    best, best_x = [list(x) for x in layers], total_crossings(layers)
    for it in range(12):
        rng = range(1, nl) if it % 2 == 0 else range(nl - 2, -1, -1)
        for k in rng:
            ref = layers[k - 1] if it % 2 == 0 else layers[k + 1]
            pos = {v: i for i, v in enumerate(ref)}
            mine = {v: i for i, v in enumerate(layers[k])}
            bary = {}
            for v in layers[k]:
                nb = [pos[u] for u in (up[v] if it % 2 == 0 else down[v]) if u in pos]
                bary[v] = sum(nb) / len(nb) if nb else mine[v] * len(ref) / max(len(layers[k]), 1)
            layers[k] = cluster(sorted(layers[k], key=lambda v: (bary[v], mine[v])), bary)
        cx = total_crossings(layers)
        if cx < best_x:
            best, best_x = [list(x) for x in layers], cx
    layers = best

    # Bands: each group gets its own stretch of the cross axis, and nodes outside a group go in
    # the gaps between groups (by where they sit relative to each group). A node can then never
    # land inside a group it is not in, and two groups never overlap.
    rel = {}
    for order in layers:
        for i, v in enumerate(order):
            rel[v] = (i + 0.5) / len(order)
    means = {
        g: sum(rel[v] for v in range(total) if group[v] == g) / sum(1 for v in range(total) if group[v] == g)
        for g in group_order
    }
    ranked_groups = sorted(group_order, key=lambda g: (means[g], group_order.index(g)))
    gpos = {g: i for i, g in enumerate(ranked_groups)}
    region = [
        2 * gpos[group[v]] + 1 if group[v] is not None else 2 * sum(means[g] < rel[v] for g in ranked_groups)
        for v in range(total)
    ]
    layers = [sorted(order, key=lambda v: (region[v], order.index(v))) for order in layers]

    # 5. positions across each layer.
    def seps(order):
        out = []
        for a, b in zip(order, order[1:]):
            gap = DUMMY_GAP if dummy[a] or dummy[b] else GAP
            if group[a] != group[b]:
                gap += (GPAD if group[a] is not None else 0) + (GPAD if group[b] is not None else 0) + 8
            out.append((cross[a] + cross[b]) / 2 + gap)
        return out

    x = [0.0] * total
    layer_seps = [seps(order) for order in layers]
    for order, sp in zip(layers, layer_seps):
        acc = 0.0
        for i, v in enumerate(order):
            if i:
                acc += sp[i - 1]
            x[v] = acc
    for it in range(8):
        rng = range(nl) if it % 2 == 0 else range(nl - 1, -1, -1)
        for k in rng:
            order = layers[k]
            desired = []
            for v in order:
                nb = up[v] + down[v]
                desired.append(sum(x[u] for u in nb) / len(nb) if nb else x[v])
            for v, nx in zip(order, _pav(desired, layer_seps[k])):
                x[v] = nx

    # Keep group boxes clear of each other and of nodes outside them, but only where they share
    # layers: groups in different layers may line up. Everything moves right, so this settles.
    members = {g: [v for v in range(N) if group[v] == g] for g in group_order}
    span = {g: (min(layer[v] for v in m), max(layer[v] for v in m)) for g, m in members.items()}

    def extent(g):
        m = members[g]
        return min(x[v] - cross[v] / 2 for v in m) - GPAD, max(x[v] + cross[v] / 2 for v in m) + GPAD

    def shift(vs, by):
        for v in vs:
            x[v] += by

    for _ in range(200):
        moved = False
        for order, sp in zip(layers, layer_seps):
            for i in range(1, len(order)):
                need = x[order[i - 1]] + sp[i - 1]
                if x[order[i]] < need - 1e-6:
                    x[order[i]] = need
                    moved = True
        for g in group_order:
            lo, hi = span[g]
            g0, g1 = extent(g)
            for v in range(N):
                if group[v] == g or not lo <= layer[v] <= hi:
                    continue
                if group[v] is None:
                    left, right = x[v] - cross[v] / 2, x[v] + cross[v] / 2
                else:
                    left, right = extent(group[v])
                if right <= g0 - BAND_GAP + 1e-6 or left >= g1 + BAND_GAP - 1e-6:
                    continue
                if region[v] > region[members[g][0]]:
                    shift(members[group[v]] if group[v] is not None else [v], g1 + BAND_GAP - left)
                else:
                    shift(members[g], right + BAND_GAP - g0)
                moved = True
                g0, g1 = extent(g)
        if not moved:
            break

    # Along the layers.
    thick = [max([main[v] for v in order if not dummy[v]] or [8.0]) for order in layers]
    labelled = any(e["label"] for e in edges)
    gap_main = LAYER_GAP + (14 if labelled else 0) + (GTOP if group_order else 0)
    start, acc = [], 0.0
    for t in thick:
        start.append(acc)
        acc += t + gap_main
    y = [start[layer[v]] + thick[layer[v]] / 2 for v in range(total)]

    def pt(v):
        return (y[v], x[v]) if across else (x[v], y[v])

    centers = [pt(v) for v in range(total)]
    boxes = {}
    for g in group_order:
        mem = [v for v in range(N) if group[v] == g]
        x0 = min(centers[v][0] - nodes[v]["w"] / 2 for v in mem) - GPAD
        x1 = max(centers[v][0] + nodes[v]["w"] / 2 for v in mem) + GPAD
        y0 = min(centers[v][1] - nodes[v]["h"] / 2 for v in mem) - GPAD - GTOP + 8
        y1 = max(centers[v][1] + nodes[v]["h"] / 2 for v in mem) + GPAD
        boxes[g] = [x0, y0, x1, y1]

    # Shift everything to the top left margin.
    pts = [centers[v] for v in range(N, total)]
    loops = [v for e in edges if e["a"] == e["b"] for v in [idx[e["a"]]]]
    lefts = [centers[v][0] - nodes[v]["w"] / 2 for v in range(N)] + [b[0] for b in boxes.values()] + [p[0] for p in pts]
    tops = [centers[v][1] - nodes[v]["h"] / 2 for v in range(N)] + [b[1] for b in boxes.values()] + [p[1] for p in pts]
    dx, dy = MARGIN - min(lefts), MARGIN - min(tops)
    centers = [(cx + dx, cy + dy) for cx, cy in centers]
    for b in boxes.values():
        b[0] += dx
        b[2] += dx
        b[1] += dy
        b[3] += dy
    pts = [centers[v] for v in range(N, total)]
    rights = [centers[v][0] + nodes[v]["w"] / 2 for v in range(N)] + [b[2] for b in boxes.values()]
    rights += [p[0] + 8 for p in pts] + [centers[v][0] + nodes[v]["w"] / 2 + 44 for v in loops]
    bottoms = [centers[v][1] + nodes[v]["h"] / 2 for v in range(N)] + [b[3] for b in boxes.values()]
    bottoms += [p[1] + 8 for p in pts] + [centers[v][1] + 40 for v in loops]
    width, height = max(rights) + MARGIN, max(bottoms) + MARGIN

    routes = []
    for e in edges:
        u, v = idx[e["a"]], idx[e["b"]]
        if u == v:
            routes.append({"self": u})
            continue
        rev = (u, v) in back
        chain = chains[(v, u) if rev else (u, v)]
        if rev:
            chain = list(reversed(chain))
        routes.append({"chain": chain})
    return {
        "centers": centers,
        "boxes": boxes,
        "routes": routes,
        "width": width,
        "height": height,
        "across": across,
        "layer": layer,
    }


# ---------------------------------------------------------------- SVG


def _tint(bg, col, t):
    """bg mixed toward col; falls back to bg when either is not a plain hex color."""
    try:
        return _mix(bg, col, t)
    except SpecError:
        return bg


def _ports(nodes, lay, routes):
    """Spread the ends of several edges along a node's side instead of stacking them."""
    across, C = lay["across"], lay["centers"]
    ends: dict[tuple[int, str], list[tuple[float, int, int]]] = {}
    for ri, r in enumerate(routes):
        if "chain" not in r:
            continue
        ch = r["chain"]
        a, b = ch[0], ch[-1]
        side_a = "lo" if lay["layer"][ch[1]] < lay["layer"][a] else "hi"
        side_b = "lo" if lay["layer"][ch[-2]] < lay["layer"][b] else "hi"
        k = 1 if across else 0
        ends.setdefault((a, side_a), []).append((C[ch[1]][k], ri, 0))
        ends.setdefault((b, side_b), []).append((C[ch[-2]][k], ri, -1))
    pos: dict[tuple[int, int], tuple[float, float]] = {}
    for (v, side), items in ends.items():
        items.sort()
        nd = nodes[v]
        cx, cy = C[v]
        span = 0.0 if nd["shape"] in ("diamond", "circle") else (nd["h"] if across else nd["w"]) * 0.6
        for i, (_, ri, which) in enumerate(items):
            off = 0.0 if len(items) == 1 else -span / 2 + span * i / (len(items) - 1)
            half = (nd["w"] if across else nd["h"]) / 2
            edge = half if side == "hi" else -half
            pos[(ri, which)] = (cx + edge, cy + off) if across else (cx + off, cy + edge)
    return pos


def _path(points, across) -> str:
    d = f"M{n(points[0][0])} {n(points[0][1])}"
    for (x0, y0), (x1, y1) in zip(points, points[1:]):
        if across:
            mx = (x0 + x1) / 2
            d += f"C{n(mx)} {n(y0)} {n(mx)} {n(y1)} {n(x1)} {n(y1)}"
        else:
            my = (y0 + y1) / 2
            d += f"C{n(x0)} {n(my)} {n(x1)} {n(my)} {n(x1)} {n(y1)}"
    return d


def _shape(c, nd, cx, cy, fill, stroke):
    w, h = nd["w"], nd["h"]
    x0, y0 = cx - w / 2, cy - h / 2
    st = f' fill="{fill}" stroke="{stroke}" stroke-width="1.2"'
    sh = nd["shape"]
    if sh == "diamond":
        c.add(f'<path d="M{n(cx)} {n(y0)}L{n(x0 + w)} {n(cy)}L{n(cx)} {n(y0 + h)}L{n(x0)} {n(cy)}Z"{st}/>')
    elif sh == "circle":
        c.add(f'<circle cx="{n(cx)}" cy="{n(cy)}" r="{n(w / 2)}"{st}/>')
    elif sh == "db":
        r = 6
        c.add(
            f'<path d="M{n(x0)} {n(y0 + r)}A{n(w / 2)} {r} 0 0 1 {n(x0 + w)} {n(y0 + r)}V{n(y0 + h - r)}'
            f'A{n(w / 2)} {r} 0 0 1 {n(x0)} {n(y0 + h - r)}Z"{st}/>'
        )
        c.add(
            f'<path d="M{n(x0)} {n(y0 + r)}A{n(w / 2)} {r} 0 0 0 {n(x0 + w)} {n(y0 + r)}" '
            f'fill="none" stroke="{stroke}" stroke-width="1.2"/>'
        )
    else:
        rx = {"box": 4, "round": 12, "pill": h / 2}[sh]
        c.add(f'<rect x="{n(x0)}" y="{n(y0)}" width="{n(w)}" height="{n(h)}" rx="{n(rx)}"{st}/>')


def _style(c, nd):
    th = c.th
    if nd["color"]:
        return nd["color"], nd["color"], on(nd["color"])
    fill = _tint(th["bg"], th["hi"], 0.08)
    return fill, th["axis"], th["fg"]


def _svg(s, nodes, edges, lay) -> str:
    probe = Canvas(
        {k: v for k, v in s.items() if k in ("theme", "palette", "colors", "font", "bg", "title", "subtitle")}
        | {"w": 640, "h": 400}
    )
    top = probe.header()
    W = int(max(lay["width"], 160, text_w(s.get("title", ""), 16) + 32 if s.get("title") else 0) + 0.999)
    H = int(lay["height"] + top - MARGIN + 0.999)
    if W > MAX_SIZE or H > MAX_SIZE:
        raise SpecError(f'diagram is {W}x{H}px, larger than {MAX_SIZE}px; try "direction": "right" or split it')
    c = Canvas(
        {k: v for k, v in s.items() if k in ("theme", "palette", "colors", "font", "bg", "title", "subtitle")}
        | {"w": W, "h": max(H, 120)}
    )
    c.header()
    th = c.th
    oy = top - MARGIN
    C = [(x, y + oy) for x, y in lay["centers"]]
    lay = {**lay, "centers": C}
    gnames = list(lay["boxes"])
    gcols = c.colors(gnames)
    muted = th["muted"]
    c.add(
        f'<defs><marker id="a" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="8" markerHeight="8" '
        f'markerUnits="userSpaceOnUse" orient="auto"><path d="M0 1L10 5L0 9Z" fill="{muted}"/></marker></defs>'
    )
    for g, col in zip(gnames, gcols):
        x0, y0, x1, y1 = lay["boxes"][g]
        y0, y1 = y0 + oy, y1 + oy
        fill = _tint(th["bg"], col, 0.07)
        c.add(
            f'<rect x="{n(x0)}" y="{n(y0)}" width="{n(x1 - x0)}" height="{n(y1 - y0)}" rx="8" '
            f'fill="{fill}" stroke="{col}" stroke-opacity=".55"/>'
        )
        c.text(x0 + 10, y0 + 17, fit(g, 12, x1 - x0 - 20), 12, col if th["bg"] == "#0f172a" else th["fg"], weight=600)
    ports = _ports(nodes, lay, lay["routes"])
    labels = []
    for ri, (e, r) in enumerate(zip(edges, lay["routes"])):
        dash = ' stroke-dasharray="5 4"' if e["dashed"] else ""
        if "self" in r:
            nd = nodes[r["self"]]
            cx, cy = C[r["self"]]
            x0, y0 = cx + nd["w"] / 2, cy - 8
            d = f"M{n(x0)} {n(y0)}C{n(x0 + 40)} {n(y0 - 26)} {n(x0 + 40)} {n(y0 + 42)} {n(x0)} {n(y0 + 16)}"
            c.add(f'<path d="{d}" fill="none" stroke="{muted}" stroke-width="1.5"{dash} marker-end="url(#a)"/>')
            if e["label"]:
                labels.append((x0 + 34, cy, e["label"]))
            continue
        ch = r["chain"]
        pts = [ports[(ri, 0)]] + [C[v] for v in ch[1:-1]] + [ports[(ri, -1)]]
        c.add(
            f'<path d="{_path(pts, lay["across"])}" fill="none" stroke="{muted}" stroke-width="1.5"{dash} '
            'marker-end="url(#a)"/>'
        )
        if e["label"]:
            k = (len(pts) - 1) // 2
            (x0, y0), (x1, y1) = pts[k], pts[k + 1]
            labels.append(((x0 + x1) / 2, (y0 + y1) / 2, e["label"]))
    for nd, (cx, cy) in zip(nodes, C):
        fill, stroke, fg = _style(c, nd)
        _shape(c, nd, cx, cy, fill, stroke)
        first = cy - (len(nd["lines"]) - 1) * LINE / 2 + 4.5 + (3 if nd["shape"] == "db" else 0)
        for i, line in enumerate(nd["lines"]):
            c.text(cx, first + i * LINE, line, FONT, fg, "middle")
    for lx, ly, text in labels:
        text = fit(text, 11, 160)
        tw = text_w(text, 11)
        bg = c.bg if c.bg != "none" else th["bg"]
        c.rect(lx - tw / 2 - 4, ly - 9, tw + 8, 17, bg, ' rx="3"')
        c.text(lx, ly + 4, text, 11, muted, "middle")
    return c.svg()


# ---------------------------------------------------------------- draw.io


def _drawio(s, nodes, edges, lay) -> str:
    """An uncompressed .drawio file with the same layout. Labels are plain text (html=0), so a
    label can never become markup in the editor."""
    dark = s.get("theme") == "dark"
    probe = Canvas({k: v for k, v in s.items() if k in ("theme", "palette", "colors", "bg")})
    th = probe.th
    gnames = list(lay["boxes"])
    gcols = probe.colors(gnames)
    gid = {g: f"g{i + 1}" for i, g in enumerate(gnames)}
    out = []

    def cell(attrs, geo=None, edge=False):
        a = " ".join(f'{k}="{escape(str(v), quote=True)}"' for k, v in attrs.items())
        if edge:
            out.append(f'<mxCell {a} edge="1"><mxGeometry relative="1" as="geometry"/></mxCell>')
        else:
            x, y, w, h = geo
            out.append(
                f'<mxCell {a} vertex="1"><mxGeometry x="{n(x)}" y="{n(y)}" width="{n(w)}" height="{n(h)}" '
                'as="geometry"/></mxCell>'
            )

    for g, col in zip(gnames, gcols):
        x0, y0, x1, y1 = lay["boxes"][g]
        fill = _tint(th["bg"], col, 0.07)
        style = (
            f"rounded=1;arcSize=4;html=0;whiteSpace=wrap;container=1;collapsible=0;verticalAlign=top;align=left;"
            f"spacingLeft=8;fontStyle=1;fillColor={fill};strokeColor={col};fontColor={th['fg']};"
        )
        cell({"id": gid[g], "value": g, "style": style, "parent": "1"}, (x0, y0, x1 - x0, y1 - y0))
    base = {
        "box": "rounded=0;",
        "round": "rounded=1;arcSize=20;",
        "pill": "rounded=1;arcSize=50;",
        "diamond": "rhombus;",
        "circle": "ellipse;aspect=fixed;",
        "db": "shape=cylinder3;boundedLbl=1;size=8;",
    }
    for i, (nd, (cx, cy)) in enumerate(zip(nodes, lay["centers"])):
        fill, stroke, fg = (
            (nd["color"], nd["color"], on(nd["color"]))
            if nd["color"]
            else (_tint(th["bg"], th["hi"], 0.08), th["axis"], th["fg"])
        )
        style = (
            f"{base[nd['shape']]}html=0;whiteSpace=wrap;fillColor={fill};strokeColor={stroke};"
            f"fontColor={fg};fontSize=13;"
        )
        x, y = cx - nd["w"] / 2, cy - nd["h"] / 2
        parent = "1"
        if nd["group"] in gid:
            parent = gid[nd["group"]]
            bx, by = lay["boxes"][nd["group"]][:2]
            x, y = x - bx, y - by
        cell({"id": f"n{i + 1}", "value": nd["label"], "style": style, "parent": parent}, (x, y, nd["w"], nd["h"]))
    ids = {nd["id"]: f"n{i + 1}" for i, nd in enumerate(nodes)}
    for i, e in enumerate(edges):
        style = (
            "edgeStyle=orthogonalEdgeStyle;rounded=1;orthogonalLoop=1;html=0;endArrow=block;endFill=1;"
            f"strokeColor={th['muted']};fontColor={th['muted']};fontSize=11;" + ("dashed=1;" if e["dashed"] else "")
        )
        cell(
            {
                "id": f"e{i + 1}",
                "value": e["label"] or "",
                "style": style,
                "parent": "1",
                "source": ids[e["a"]],
                "target": ids[e["b"]],
            },
            edge=True,
        )
    title = escape(str(s.get("title", "Diagram"))[:MAX_TEXT], quote=True)
    bg = "" if not dark else f' background="{th["bg"]}"'
    return (
        f'<mxfile host="jigstore"><diagram id="jigstore" name="{title}"><mxGraphModel dx="0" dy="0" grid="1" '
        f'gridSize="10" guides="1" tooltips="1" connect="1" arrows="1" fold="1" page="0" pageScale="1" '
        f'pageWidth="{n(lay["width"])}" pageHeight="{n(lay["height"])}" math="0" shadow="0"{bg}><root>'
        '<mxCell id="0"/><mxCell id="1" parent="0"/>' + "".join(out) + "</root></mxGraphModel></diagram></mxfile>\n"
    )


# ---------------------------------------------------------------- entry point


def render_diagram(spec, fmt="svg", base_dir=None) -> str:
    if fmt not in ("svg", "drawio"):
        raise SpecError(f"diagram output must be svg, png or drawio, got {fmt!r}")
    s = _load(spec)
    check_options(s, OPTIONS, "diagram")
    direction = s.get("direction", "down")
    if direction not in ("down", "right"):
        raise SpecError('"direction" must be "down" or "right"')
    Canvas({k: v for k, v in s.items() if k in ("theme", "palette", "colors", "font", "bg")})  # validate early
    nodes, edges = _parse(s)
    lay = layout(nodes, edges, direction)
    return _svg(s, nodes, edges, lay) if fmt == "svg" else _drawio(s, nodes, edges, lay)
