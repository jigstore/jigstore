"""Timeline jig: tasks with start and end dates in; a Gantt chart or roadmap as SVG out.

Each task is a bar on a shared date axis; a task with only a date is a milestone (a diamond).
Groups become labelled bands, `progress` shades part of a bar, and `today` draws a marker.
Nothing depends on the clock: "today" is whatever date the spec gives.
"""

from __future__ import annotations

import datetime as _dt
import math

from ..chart.dates import EPOCH, parse
from ..chart.dates import ticks as date_ticks
from ..chart.render import (
    MAX_TEXT,
    Canvas,
    SpecError,
    _load,
    check_options,
    color,
    fit,
    n,
    on,
    text_w,
)

OPTIONS = frozenset("tasks from title subtitle today markers w theme palette colors font bg sort labels legend".split())
TASK_KEYS = frozenset("name task start end date group owner progress color".split())
MAX_TASKS = 300
ROW = 26


def _when(v, where, end=False) -> float:
    """ISO date -> days since 1970. An end date covers the whole day (or month) it names."""
    if not isinstance(v, str):
        raise SpecError(f'{where}: dates must be ISO text like "2026-03-05" or "2026-03", got {v!r}')
    t = parse(v)
    if t is None:
        raise SpecError(f'{where}: {v!r} is not a date; use "2026-03-05", "2026-03" or "2026-03-05T14:00"')
    if end:
        v = v.strip()
        if len(v) == 7:  # a month: to the start of the next one
            y, m = int(v[:4]), int(v[5:7])
            nxt = _dt.datetime(y + m // 12, m % 12 + 1, 1)
            return (nxt - EPOCH).total_seconds() / 86400
        if len(v) == 10:
            return t + 1
    return t


def _rows_from_file(s, base_dir):
    from ..table.render import _read_file

    cols, rows = _read_file(s.pop("from"), base_dir)
    if not isinstance(rows, list):
        raise SpecError('"from": the file has no rows')
    if rows and all(isinstance(r, dict) for r in rows):
        return [{str(k).strip().lower(): v for k, v in r.items()} for r in rows]
    if not cols:
        raise SpecError('"from": a CSV needs a header row like name,start,end,group,owner,progress')
    keys = [str(c).strip().lower() for c in cols]
    return [dict(zip(keys, r)) for r in rows if isinstance(r, list)]


def _tasks(s, base_dir):
    raw = _rows_from_file(s, base_dir) if "from" in s else s.get("tasks")
    if not isinstance(raw, list) or not raw:
        raise SpecError('give "tasks": [{"name": "Design", "start": "2026-01-05", "end": "2026-02-01"}, ...]')
    if len(raw) > MAX_TASKS:
        raise SpecError(f"too many tasks (max {MAX_TASKS}); split the timeline")
    out = []
    for i, t in enumerate(raw):
        where = f"task {i + 1}"
        if not isinstance(t, dict):
            raise SpecError(f'{where}: expected an object like {{"name": "Design", "start": "...", "end": "..."}}')
        if "from" not in s:
            check_options(t, TASK_KEYS, "timeline")
        t = {k: v for k, v in t.items() if v not in (None, "")}
        name = t.get("name", t.get("task"))
        if not isinstance(name, (str, int, float)) or isinstance(name, bool) or str(name) == "":
            raise SpecError(f'{where}: needs a "name"')
        name = str(name)[:MAX_TEXT]
        if "date" in t or ("start" in t and "end" not in t):
            at = _when(t.get("date", t.get("start")), f"{where} ({name})")
            start = end = at
            milestone = True
        elif "start" in t:
            start = _when(t["start"], f"{where} ({name})")
            end = _when(t["end"], f"{where} ({name})", end=True)
            if end < start:
                raise SpecError(f"{where} ({name}): end is before start")
            milestone = False
        else:
            raise SpecError(f'{where} ({name}): needs "start" and "end", or "date" for a milestone')
        prog = t.get("progress")
        if prog is not None:
            if isinstance(prog, str) and prog.strip().endswith("%"):
                prog = prog.strip()[:-1]
            try:
                prog = float(prog)
            except (TypeError, ValueError):
                raise SpecError(f"{where} ({name}): progress must be a number from 0 to 100") from None
            if not math.isfinite(prog) or not 0 <= prog <= 100:
                raise SpecError(f"{where} ({name}): progress must be a number from 0 to 100")
        col = color(t["color"], f"{where} color") if "color" in t else None
        group = str(t["group"])[:MAX_TEXT] if "group" in t else None
        owner = str(t["owner"])[:MAX_TEXT] if "owner" in t else None
        out.append(
            {
                "name": name,
                "start": start,
                "end": end,
                "milestone": milestone,
                "progress": prog,
                "color": col,
                "group": group,
                "owner": owner,
            }
        )
    return out


def render_timeline(spec, fmt="svg", base_dir=None) -> str:
    if fmt != "svg":
        raise SpecError(f"timeline output must be svg or png, got {fmt!r}")
    s = _load(spec)
    check_options(s, OPTIONS, "timeline")
    tasks = _tasks(s, base_dir)
    if s.get("sort") not in (None, "start", "none"):
        raise SpecError('"sort" must be "start" or "none"')
    groups = list(dict.fromkeys(t["group"] for t in tasks if t["group"] is not None))
    if s.get("sort") == "start":
        tasks.sort(key=lambda t: (t["start"], t["end"]))
    if groups:  # keep tasks together under their group, groups in first-seen order
        tasks.sort(key=lambda t: groups.index(t["group"]) if t["group"] in groups else len(groups))
    today = _when(s["today"], '"today"') if "today" in s else None
    markers = s.get("markers", [])
    if not isinstance(markers, list) or len(markers) > 20:
        raise SpecError('"markers" must be a list of up to 20 items like {"date": "2026-03-01", "label": "Freeze"}')
    marks = []
    for m in markers:
        if not isinstance(m, dict) or "date" not in m:
            raise SpecError('each marker needs a "date", like {"date": "2026-03-01", "label": "Freeze"}')
        check_options(m, {"date", "label"}, "timeline")
        marks.append((_when(m["date"], "marker"), str(m.get("label", ""))[:60]))
    labels = s.get("labels", "owner")
    if labels not in ("owner", "none", "dates"):
        raise SpecError('"labels" must be "owner", "dates" or "none"')

    rows = []  # ("group", name) or ("task", t)
    current = None
    for t in tasks:
        if t["group"] is not None and t["group"] != current:
            rows.append(("group", t["group"]))
        current = t["group"]
        rows.append(("task", t))

    s.setdefault("w", 900)
    canvas_keys = ("w", "theme", "palette", "colors", "font", "bg", "title", "subtitle")
    c = Canvas({k: v for k, v in s.items() if k in canvas_keys})
    th = c.th
    cols = c.colors(groups or [""])
    top = c.header()
    legend_on = groups and s.get("legend", "top") != "none" and len(groups) > 1
    if legend_on:
        top = c.legend(list(zip(groups, cols)), top)
    names = [r[1]["name"] for r in rows if r[0] == "task"] + [r[1] for r in rows if r[0] == "group"]
    left = min(max(text_w(x, 12) for x in names) + 28, c.W * 0.32)
    L, R = 16 + left, c.W - 20
    lo = min(t["start"] for t in tasks)
    hi = max(t["end"] for t in tasks)
    for v in [today] + [m[0] for m in marks]:
        if v is not None:
            lo, hi = min(lo, v), max(hi, v)
    pad = max((hi - lo) * 0.03, 0.5)
    lo, hi = lo - pad, hi + pad
    axis_y = top + 16
    T = axis_y + 10
    H = int(T + len(rows) * ROW + (34 if today is not None else 16))
    c.H = c.fullH = min(H, 8000)

    def x(v):
        return L + (v - lo) / (hi - lo) * (R - L)

    tks, tlabels = date_ticks(lo, hi, max(3, min(12, int((R - L) // 80))))
    for v, lab in zip(tks, tlabels):
        if lo <= v <= hi:
            xx = x(v)
            c.line(xx, T, xx, T + len(rows) * ROW, th["grid"])
            if L <= xx - text_w(lab, 11) / 2 and xx + text_w(lab, 11) / 2 <= c.W - 4:
                c.text(xx, axis_y, lab, 11, th["muted"], "middle")
    c.line(L, T, R, T, th["axis"])
    y = T
    for kind, item in rows:
        if kind == "group":
            gi = groups.index(item)
            c.rect(16, y + 4, R - 16, ROW - 8, cols[gi], ' fill-opacity=".10" rx="3"')
            c.text(24, y + ROW / 2 + 4, fit(item, 12, R - 40), 12, weight=600)
            y += ROW
            continue
        t = item
        base = t["color"] or (cols[groups.index(t["group"])] if t["group"] in groups else cols[0])
        c.text(24 if not groups else 32, y + ROW / 2 + 4, fit(t["name"], 12, left - (20 if groups else 12)), 12)
        cy = y + ROW / 2
        if t["milestone"]:
            mx, r = x(t["start"]), 7
            c.add(
                f'<path d="M{n(mx)} {n(cy - r)}L{n(mx + r)} {n(cy)}L{n(mx)} {n(cy + r)}L{n(mx - r)} {n(cy)}Z" '
                f'fill="{base}"/>'
            )
            after = mx + r + 6
        else:
            x0, x1 = x(t["start"]), max(x(t["end"]), x(t["start"]) + 2)
            bh = ROW - 10
            if t["progress"] is not None:
                c.rect(x0, cy - bh / 2, x1 - x0, bh, base, ' fill-opacity=".35" rx="3"')
                done = (x1 - x0) * t["progress"] / 100
                if done > 0.5:
                    c.rect(x0, cy - bh / 2, done, bh, base, ' rx="3"')
            else:
                c.rect(x0, cy - bh / 2, x1 - x0, bh, base, ' rx="3"')
            if t["progress"] is not None:
                pt = f"{t['progress']:.0f}%"
                if text_w(pt, 10) + 8 < x1 - x0:
                    inside = (x1 - x0) * t["progress"] / 100 >= text_w(pt, 10) + 8
                    fg = on(base) if inside else th["fg"]
                    c.text(x0 + 5, cy + 3.5, pt, 10, fg)
            after = x1 + 6
        note = None
        if labels == "owner" and t["owner"]:
            note = t["owner"]
        elif labels == "dates":
            note = _fmt_range(t)
        if note:
            need = text_w(note, 11)
            start_x = x(t["start"]) - (8 if t["milestone"] else 6)
            if c.W - after - 8 >= min(need, 60):
                c.text(after, cy + 4, fit(note, 11, c.W - after - 8), 11, th["muted"])
            elif start_x - L >= need:
                c.text(start_x, cy + 4, note, 11, th["muted"], "end")
            elif not t["milestone"] and after - 6 - x(t["start"]) >= need + 50:
                done = t["progress"] is not None and t["progress"] >= 100 or t["progress"] is None
                c.text(after - 12, cy + 4, note, 11, on(base) if done else th["fg"], "end")
        y += ROW
    for v, lab in marks:
        xx = x(v)
        c.add(
            f'<path d="M{n(xx)} {n(T)}V{n(T + len(rows) * ROW)}" stroke="{th["fg"]}" stroke-opacity=".5" '
            'stroke-dasharray="4 3"/>'
        )
        if lab:
            c.text(xx + 4, T + 12, fit(lab, 11, 120), 11, th["fg"])
    if today is not None:
        xx = x(today)
        red = th["down"]
        bottom = c.H - 22
        c.add(f'<path d="M{n(xx)} {n(T)}V{n(bottom)}" stroke="{red}" stroke-width="1.5"/>')
        c.text(xx, bottom + 14, "Today", 11, red, "middle", 600)
    return c.svg()


def _fmt_range(t) -> str:
    from ..chart.dates import MONTHS

    def d(v):
        dt = EPOCH + _dt.timedelta(days=v)
        return f"{MONTHS[dt.month - 1]} {dt.day}"

    if t["milestone"]:
        return d(t["start"])
    return f"{d(t['start'])} to {d(t['end'] - 1 if t['end'] - t['start'] >= 1 else t['end'])}"
