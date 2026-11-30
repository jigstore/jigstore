"""Dates for time axes: parse ISO dates, and pick round, readable ticks.

Times are kept as days since 1970-01-01 (a float), so a time axis is a linear axis with
different tick rules. Everything is UTC and deterministic: no time zones, no locale.
"""

from __future__ import annotations

import datetime as _dt
import re

_ISO = re.compile(r"^(\d{4})-(\d{2})(?:-(\d{2})(?:[T ](\d{2}):(\d{2})(?::(\d{2}))?Z?)?)?$")
EPOCH = _dt.datetime(1970, 1, 1)
MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def parse(v) -> float | None:
    """'2026-03', '2026-03-05' or '2026-03-05T14:30' -> days since 1970. Anything else -> None."""
    if not isinstance(v, str):
        return None
    m = _ISO.match(v.strip())
    if not m:
        return None
    y, mo, d, hh, mm, ss = (int(g) if g else None for g in m.groups())
    try:
        t = _dt.datetime(y, mo, d or 1, hh or 0, mm or 0, ss or 0)
    except ValueError:
        return None
    return (t - EPOCH).total_seconds() / 86400


def all_dates(values) -> list[float] | None:
    if not values or len(values) < 2:
        return None
    out = [parse(v) for v in values]
    return None if any(t is None for t in out) else out


def _to_dt(days: float) -> _dt.datetime:
    return EPOCH + _dt.timedelta(days=days)


def _add_months(t: _dt.datetime, k: int) -> _dt.datetime:
    m = t.month - 1 + k
    return t.replace(year=t.year + m // 12, month=m % 12 + 1, day=1)


# (unit, step) candidates from finest to coarsest, with their rough length in days
_STEPS = [
    ("hour", 1, 1 / 24),
    ("hour", 3, 1 / 8),
    ("hour", 6, 1 / 4),
    ("hour", 12, 1 / 2),
    ("day", 1, 1),
    ("day", 2, 2),
    ("week", 1, 7),
    ("week", 2, 14),
    ("month", 1, 30.44),
    ("month", 3, 91.3),
    ("month", 6, 182.6),
    ("year", 1, 365.25),
    ("year", 2, 730.5),
    ("year", 5, 1826),
    ("year", 10, 3652),
    ("year", 25, 9131),
    ("year", 50, 18262),
    ("year", 100, 36525),
]


def ticks(lo: float, hi: float, count: int = 6) -> tuple[list[float], list[str]]:
    """Round ticks inside [lo, hi] (days since 1970) and their labels."""
    if hi <= lo:
        hi = lo + 1
    span = hi - lo
    unit, step, _ = next((u for u in _STEPS if span / u[2] <= count), _STEPS[-1])
    t0, t1 = _to_dt(lo), _to_dt(hi)
    if unit == "hour":
        t = t0.replace(minute=0, second=0, microsecond=0)
        t = t.replace(hour=t.hour - t.hour % step)
        inc = lambda x: x + _dt.timedelta(hours=step)  # noqa: E731
    elif unit in ("day", "week"):
        t = t0.replace(hour=0, minute=0, second=0, microsecond=0)
        if unit == "week":
            t -= _dt.timedelta(days=t.weekday())  # Mondays
        days = step * (7 if unit == "week" else 1)
        inc = lambda x: x + _dt.timedelta(days=days)  # noqa: E731
    elif unit == "month":
        t = t0.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        t = _add_months(t, -((t.month - 1) % step))
        inc = lambda x: _add_months(x, step)  # noqa: E731
    else:
        y = t0.year - t0.year % step
        t = _dt.datetime(y, 1, 1)
        inc = lambda x: x.replace(year=x.year + step)  # noqa: E731
    out = []
    while t <= t1 and len(out) < 60:
        d = (t - EPOCH).total_seconds() / 86400
        if d >= lo - 1e-9:
            out.append(t)
        try:
            t = inc(t)
        except (ValueError, OverflowError):
            break
    if not out:
        out = [t0]
    return [(t - EPOCH).total_seconds() / 86400 for t in out], _labels(out, unit)


def _labels(ts, unit) -> list[str]:
    labels, prev_year = [], None
    for t in ts:
        if unit == "year":
            s = str(t.year)
        elif unit == "month":
            s = MONTHS[t.month - 1] if t.year == prev_year else f"{MONTHS[t.month - 1]} {t.year}"
        elif unit in ("day", "week"):
            s = f"{MONTHS[t.month - 1]} {t.day}"
            if prev_year is None or t.year != prev_year:
                s += f", {t.year}" if len(ts) <= 4 else ""
        else:
            s = f"{t.hour:02d}:00" if prev_year is not None and t.hour else f"{MONTHS[t.month - 1]} {t.day}"
        prev_year = t.year
        labels.append(s)
    return labels


def short_labels(values) -> list[str] | None:
    """Readable category labels for ISO dates: '2026-01' -> 'Jan 2026', then 'Feb', 'Mar'...
    None when the values are not all dates."""
    if not values or not all(isinstance(v, str) and parse(v) is not None for v in values):
        return None
    out, prev = [], None
    for v in values:
        y, m = int(v[:4]), int(v[5:7])
        day = int(v[8:10]) if len(v) >= 10 else None
        if day is None:
            s = MONTHS[m - 1] if y == prev else f"{MONTHS[m - 1]} {y}"
        else:
            s = f"{MONTHS[m - 1]} {day}" + ("" if y == prev else f", {y}")
        prev = y
        out.append(s)
    return out
