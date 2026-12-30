"""ics jig: events in, a calendar file (.ics) out. vCard (.vcf) contacts are the second format.

The rules a model gets wrong are fixed here: a duration is elapsed time (so an 8 hour event that
crosses a clock change ends at the right wall time), every zone gets a VTIMEZONE block, lines
fold at 75 octets, text is escaped, and every event has a UID and a DTSTAMP.

Time zone rules come from the standard library `zoneinfo`. Where the system has no tz data
(some Windows and slim container images) install the `tzdata` package.
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from ..chart.render import SpecError, _load, check_options, suggest

CAL_OPTIONS = frozenset("events name tz stamp".split())
EVENT_OPTIONS = frozenset("title start end minutes days tz location description url repeat remind uid".split())
REPEAT_OPTIONS = frozenset("freq interval count until days skip".split())
CONTACT_OPTIONS = frozenset("name given family org title phones emails address url note".split())
ADDRESS_OPTIONS = frozenset("type street city region zip country".split())
FREQS = ("daily", "weekly", "monthly", "yearly")
UTC = timezone.utc
MAX_ITEMS = 500
MAX_TEXT = 5000
MIN_YEAR, MAX_YEAR = 1970, 2100
DAY_RE = re.compile(r"^\d{4}-\d\d-\d\d$")
TIME_RE = re.compile(r"^\d{4}-\d\d-\d\dT\d\d:\d\d(:\d\d)?$")
BYDAY_RE = re.compile(r"^([+-]?[1-5])?(MO|TU|WE|TH|FR|SA|SU)$")
ZONE_RE = re.compile(r"^[A-Za-z0-9_+\-/]{1,64}$")
PHONE_RE = re.compile(r"^[0-9+\-.() ]{3,30}$")
EMAIL_RE = re.compile(r"^[^@\s;,:]+@[^@\s;,:]+\.[^@\s;,:]+$")
PHONE_TYPES = ("cell", "work", "home", "fax")


# ---------------------------------------------------------------- text rules


def fold(line: str) -> str:
    """Fold one content line at 75 octets (the leading space of a continuation counts)."""
    if len(line.encode("utf-8")) <= 75:
        return line
    out, cur, size, limit = [], "", 0, 75
    for ch in line:
        w = len(ch.encode("utf-8"))
        if size + w > limit:
            out.append(cur)
            cur, size, limit = "", 1, 75  # the continuation's leading space is one octet
        cur += ch
        size += w
    out.append(cur)
    return "\r\n ".join(out)


def esc(v: str) -> str:
    """Escape TEXT values: backslash, semicolon, comma and line breaks."""
    return v.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")


def text(v, what, required=False, limit=MAX_TEXT) -> str | None:
    if v is None and not required:
        return None
    if not isinstance(v, str) or (required and not v.strip()):
        raise SpecError(f'"{what}" must be {"non-empty " if required else ""}text')
    v = v.replace("\r\n", "\n").replace("\r", "\n")
    if len(v) > limit:
        raise SpecError(f'"{what}" is longer than {limit} characters')
    if any(ord(c) < 32 and c not in "\n\t" or ord(c) == 127 for c in v):
        raise SpecError(f'"{what}" has a control character')
    return v


def whole(v, what, lo, hi) -> int:
    if isinstance(v, bool) or not isinstance(v, int) or not lo <= v <= hi:
        raise SpecError(f'"{what}" must be a whole number from {lo} to {hi}')
    return v


def items(v, what):
    if not isinstance(v, list) or not v or len(v) > MAX_ITEMS:
        raise SpecError(f'"{what}" must be a list of 1 to {MAX_ITEMS} items')
    return v


def joined(lines) -> str:
    return "".join(fold(x) + "\r\n" for x in lines)


# ---------------------------------------------------------------- time rules


def zone_of(name, what="tz") -> ZoneInfo:
    if not isinstance(name, str) or not ZONE_RE.match(name):
        raise SpecError(f'"{what}" must be a time zone name like "Europe/Berlin" or "UTC"')
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError, OSError):
        raise SpecError(
            f'unknown time zone "{name}" (use a name like "America/New_York"; '
            "if the name is right, install the tzdata package)"
        ) from None


def _parse(v, what):
    """'2026-03-07' -> date, '2026-03-07T20:00' -> naive datetime."""
    if not isinstance(v, str) or not (DAY_RE.match(v) or TIME_RE.match(v)):
        raise SpecError(f'"{what}" must look like "2026-03-07" or "2026-03-07T20:00"')
    try:
        d = datetime.fromisoformat(v) if "T" in v else date.fromisoformat(v)
    except ValueError:
        raise SpecError(f'"{what}": {v!r} is not a real date or time') from None
    if not MIN_YEAR <= d.year <= MAX_YEAR:
        raise SpecError(f'"{what}": the year must be from {MIN_YEAR} to {MAX_YEAR}')
    return d


def _utc(naive: datetime, zone: ZoneInfo) -> datetime:
    return naive.replace(tzinfo=zone).astimezone(UTC)


def _clear(naive: datetime, zone: ZoneInfo, what) -> None:
    """A wall time must exist once. A clock change makes some wall times missing or doubled."""
    a = naive.replace(tzinfo=zone, fold=0)
    b = naive.replace(tzinfo=zone, fold=1)
    if a.utcoffset() != b.utcoffset():
        raise SpecError(
            f'"{what}": {naive.isoformat()} does not happen once in {zone.key} (clock change); pick another time'
        )


def _wall(naive: datetime) -> str:
    return naive.strftime("%Y%m%dT%H%M%S")


def _off(td: timedelta) -> str:
    s = int(td.total_seconds())
    sign = "+" if s >= 0 else "-"
    s = abs(s)
    return f"{sign}{s // 3600:02d}{s % 3600 // 60:02d}" + (f"{s % 60:02d}" if s % 60 else "")


def vtimezone(zone: ZoneInfo, y0: int, y1: int) -> list[str]:
    """A VTIMEZONE block with every offset change found from Jan 1 of y0 to Dec 31 of y1."""
    start, end = datetime(y0, 1, 1, tzinfo=UTC), datetime(y1 + 1, 1, 1, tzinfo=UTC)

    def at(t):
        return t.astimezone(zone)

    def kind(t):
        return "DAYLIGHT" if at(t).dst() else "STANDARD"

    first = at(start)
    obs = [(kind(start), first.replace(tzinfo=None), first.utcoffset(), first.utcoffset(), first.tzname())]
    t = start
    while t < end:
        nxt = t + timedelta(days=1)
        if at(nxt).utcoffset() != at(t).utcoffset():
            lo, hi = t, nxt
            while hi - lo > timedelta(seconds=1):
                mid = lo + (hi - lo) // 2
                lo, hi = (mid, hi) if at(mid).utcoffset() == at(lo).utcoffset() else (lo, mid)
            old, new = at(lo).utcoffset(), at(hi)
            obs.append((kind(hi), (hi + old).replace(tzinfo=None), old, new.utcoffset(), new.tzname()))
        t = nxt
    out = ["BEGIN:VTIMEZONE", f"TZID:{zone.key}"]
    for k, local, old, new, name in obs:
        out += [f"BEGIN:{k}", f"DTSTART:{_wall(local)}", f"TZOFFSETFROM:{_off(old)}", f"TZOFFSETTO:{_off(new)}"]
        if name and ZONE_RE.match(name):
            out.append(f"TZNAME:{name}")
        out.append(f"END:{k}")
    return out + ["END:VTIMEZONE"]


# ---------------------------------------------------------------- events


def _repeat(r, start, zone, allday):
    """-> (RRULE value, EXDATE lines, last date the series reaches or None)."""
    if not isinstance(r, dict):
        raise SpecError('"repeat" must look like {"freq": "weekly", "count": 10}')
    check_options(r, REPEAT_OPTIONS, "ics")
    freq = r.get("freq")
    if freq not in FREQS:
        raise SpecError(f'"repeat" freq must be one of: {", ".join(FREQS)}{suggest(freq, FREQS)}')
    parts = [f"FREQ={freq.upper()}"]
    if "interval" in r:
        parts.append(f"INTERVAL={whole(r['interval'], 'interval', 1, 366)}")
    if "count" in r and "until" in r:
        raise SpecError('give "count" or "until" in "repeat", not both')
    last = None
    if "count" in r:
        parts.append(f"COUNT={whole(r['count'], 'count', 1, 1000)}")
    if "until" in r:
        u = _parse(r["until"], "until")
        last = u.date() if isinstance(u, datetime) else u
        if last < (start.date() if isinstance(start, datetime) else start):
            raise SpecError('"until" is before the start')
        if allday:
            parts.append(f"UNTIL={last.strftime('%Y%m%d')}")
        else:
            end_local = u if isinstance(u, datetime) else datetime(u.year, u.month, u.day, 23, 59, 59)
            parts.append(f"UNTIL={_utc(end_local, zone).strftime('%Y%m%dT%H%M%SZ')}")
    if "days" in r:
        days = items(r["days"], "days")
        norm = []
        for d in days:
            m = BYDAY_RE.match(d.upper()) if isinstance(d, str) else None
            if not m or (m.group(1) and freq not in ("monthly", "yearly")):
                raise SpecError('"days" are like "MO" or "-1FR" (a number such as -1 or 2 only with monthly or yearly)')
            norm.append(d.upper().lstrip("+"))
        parts.append("BYDAY=" + ",".join(norm))
        if freq == "yearly" and any(x[0] in "+-123456789" for x in norm):
            parts.append(f"BYMONTH={start.month}")  # "last Friday" of the start month, not of the year
    ex = []
    if "skip" in r:
        for d in items(r["skip"], "skip"):
            day = _parse(d, "skip")
            if not isinstance(day, date) or isinstance(day, datetime):
                raise SpecError('"skip" dates look like "2026-05-29"')
            if day < (start.date() if isinstance(start, datetime) else start):
                raise SpecError(f'"skip" date {d} is before the start')
            if allday:
                ex.append(f"EXDATE;VALUE=DATE:{day.strftime('%Y%m%d')}")
            else:
                wall = datetime.combine(day, start.time())
                _clear(wall, zone, "skip")
                ex.append(f"EXDATE;TZID={zone.key}:{_wall(wall)}")
    return ";".join(parts), ex, last


def _event(e, i, cal_tz, stamp, years):
    where = f"events[{i}]"
    if not isinstance(e, dict):
        raise SpecError(f"{where} must be an object with a title and a start")
    check_options(e, EVENT_OPTIONS, "ics")
    title = text(e.get("title"), "title", True, 500)
    start = _parse(e.get("start"), "start")
    allday = not isinstance(start, datetime)
    lines = ["BEGIN:VEVENT", f"SUMMARY:{esc(title)}"]
    zone = None
    if allday:
        if "tz" in e or "minutes" in e:
            raise SpecError('an all day event (start like "2026-03-07") takes "end" or "days", not "tz" or "minutes"')
        if "end" in e and "days" in e:
            raise SpecError('give "end" or "days", not both')
        if "end" in e:
            last = _parse(e["end"], "end")
            if isinstance(last, datetime):
                raise SpecError('"end" of an all day event looks like "2026-03-09" (the last day, included)')
        else:
            last = start + timedelta(days=whole(e.get("days", 1), "days", 1, 366) - 1)
        if last < start:
            raise SpecError('"end" is before "start"')
        day_after = last + timedelta(days=1)
        lines += [f"DTSTART;VALUE=DATE:{start:%Y%m%d}", f"DTEND;VALUE=DATE:{day_after:%Y%m%d}"]
        span = [start, last]
    else:
        if "days" in e:
            raise SpecError('"days" is for all day events; use "minutes" or "end"')
        zone = zone_of(e.get("tz", cal_tz), "tz") if (e.get("tz") or cal_tz) else None
        if zone is None:
            raise SpecError(f'{where} needs a "tz" (here or at the top level), like "Europe/Berlin" or "UTC"')
        _clear(start, zone, "start")
        if ("end" in e) == ("minutes" in e):
            raise SpecError('give "end" (wall clock time) or "minutes" (elapsed time), one of them')
        if "end" in e:
            end_wall = _parse(e["end"], "end")
            if not isinstance(end_wall, datetime):
                raise SpecError('"end" needs a time like "2026-03-07T21:30"')
            _clear(end_wall, zone, "end")
            if _utc(end_wall, zone) <= _utc(start, zone):
                raise SpecError('"end" must be after "start"')
            end_line = _dt("DTEND", end_wall, zone)
        else:
            # "minutes" is elapsed time: add it to the real instant, then read the wall clock back.
            real = _utc(start, zone) + timedelta(minutes=whole(e["minutes"], "minutes", 1, 525600))
            end_wall = real.astimezone(zone).replace(tzinfo=None)
            a, b = end_wall.replace(tzinfo=zone, fold=0), end_wall.replace(tzinfo=zone, fold=1)
            # A wall time that is doubled by a clock change is ambiguous, so write that end in UTC.
            doubled = a.utcoffset() != b.utcoffset()
            end_line = f"DTEND:{real:%Y%m%dT%H%M%SZ}" if doubled else _dt("DTEND", end_wall, zone)
        lines += [_dt("DTSTART", start, zone), end_line]
        span = [start.date(), end_wall.date()]
    for key, name, limit in (("location", "LOCATION", 500), ("description", "DESCRIPTION", MAX_TEXT)):
        v = text(e.get(key), key, False, limit)
        if v:
            lines.append(f"{name}:{esc(v)}")
    if e.get("url") is not None:
        u = text(e["url"], "url", True, 2000)
        if not re.match(r"^https?://\S+$", u):
            raise SpecError('"url" must start with https:// or http:// and have no spaces')
        lines.append(f"URL:{u}")
    if "repeat" in e:
        rule, ex, last = _repeat(e["repeat"], start, zone, allday)
        lines.append(f"RRULE:{rule}")
        lines += ex
        if last:
            span.append(last)
        elif "COUNT=" not in rule:
            span.append(date(min(span[0].year + 10, MAX_YEAR), 12, 31))  # shortcut: see vtimezone note in USAGE
    if "remind" in e:
        m = whole(e["remind"], "remind", 0, 40320)
        lines += ["BEGIN:VALARM", "ACTION:DISPLAY", f"DESCRIPTION:{esc(title)}", f"TRIGGER:-PT{m}M", "END:VALARM"]
    uid = e.get("uid")
    if uid is None:
        uid = hashlib.sha256(json.dumps(e, sort_keys=True).encode()).hexdigest()[:24] + "@jigstore"
    elif text(uid, "uid", True, 255) != uid or not uid.isprintable() or " " in uid:
        raise SpecError('"uid" must be text with no spaces')
    lines[1:1] = [f"UID:{uid}", f"DTSTAMP:{stamp}"]
    lines.append("END:VEVENT")
    if zone is not None:
        lo, hi = years.get(zone.key, (9999, 0))
        years[zone.key] = (min(lo, span[0].year), max(hi, max(d.year for d in span) if span else lo))
    return uid, lines, (_utc(start, zone) if zone else None)


def _dt(name, wall, zone):
    if zone.key == "UTC":
        return f"{name}:{_utc(wall, zone).strftime('%Y%m%dT%H%M%SZ')}"
    return f"{name};TZID={zone.key}:{_wall(wall)}"


def render_ics(spec) -> str:
    s = _load(spec)
    if "contacts" in s and "events" not in s:
        raise SpecError("contacts need an output path ending in .vcf (a calendar .ics holds events)")
    check_options(s, CAL_OPTIONS, "ics")
    cal_tz = s.get("tz")
    if cal_tz is not None:
        zone_of(cal_tz)
    evs = items(s.get("events"), "events")
    stamp_in = s.get("stamp")
    if stamp_in is not None:
        st = _parse(stamp_in, "stamp")
        if not isinstance(st, datetime):
            raise SpecError('"stamp" looks like "2026-01-01T00:00" (UTC)')
        stamp = st.strftime("%Y%m%dT%H%M%SZ")
    else:
        stamp = None
    years: dict[str, tuple[int, int]] = {}
    built, seen, firsts = [], set(), []
    for i, e in enumerate(evs):
        uid, lines, first = _event(e, i, cal_tz, "@STAMP@", years)
        if uid in seen:
            raise SpecError(f'two events share the uid "{uid}"')
        seen.add(uid)
        built.append(lines)
        if first:
            firsts.append(first)
    if stamp is None:
        # Repeatable by default: the first start time stands in for "now". Set "stamp" to the real time to publish.
        stamp = min(firsts).strftime("%Y%m%dT%H%M%SZ") if firsts else "19700101T000000Z"
    out = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//jigstore//ics//EN", "CALSCALE:GREGORIAN"]
    name = text(s.get("name"), "name", False, 200)
    if name:
        out.append(f"X-WR-CALNAME:{esc(name)}")
    for key in sorted(years):
        if key != "UTC":
            lo, hi = years[key]
            out += vtimezone(zone_of(key), lo - 1, hi + 1)
    for lines in built:
        out += [x.replace("@STAMP@", stamp) for x in lines]
    out.append("END:VCALENDAR")
    return joined(out)


# ---------------------------------------------------------------- vCard


def _typed(v, what, kinds, check, label):
    out = []
    for x in items(v, what):
        kind = None
        if isinstance(x, dict):
            check_options(x, frozenset(("type", label)), "ics")
            kind, x = x.get("type"), x.get(label)
        if not isinstance(x, str) or not check.match(x.strip()):
            sample = "+1 555 0100" if label == "number" else "ann@example.com"
            raise SpecError(f'"{what}" entries are text like {sample}, or {{"type": "work", "{label}": "..."}}')
        if kind is not None and kind not in kinds:
            raise SpecError(f'"{what}" type must be one of: {", ".join(kinds)}')
        out.append((kind, x.strip()))
    return out


def _contact(c, i):
    if not isinstance(c, dict):
        raise SpecError(f"contacts[{i}] must be an object with a name")
    check_options(c, CONTACT_OPTIONS, "ics")
    name = text(c.get("name"), "name", True, 200)
    family, given = text(c.get("family"), "family", False, 100), text(c.get("given"), "given", False, 100)
    if family is None and given is None:
        given, _, family = name.rpartition(" ")  # shortcut: the last word is the family name; give both to override
        if not given:
            given, family = "", name
    lines = ["BEGIN:VCARD", "VERSION:3.0", f"FN:{esc(name)}", f"N:{esc(family or '')};{esc(given or '')};;;"]
    for key, tag in (("org", "ORG"), ("title", "TITLE"), ("note", "NOTE")):
        v = text(c.get(key), key, False, 1000)
        if v:
            lines.append(f"{tag}:{esc(v)}")
    for kind, v in _typed(c["phones"], "phones", PHONE_TYPES, PHONE_RE, "number") if "phones" in c else []:
        lines.append(f"TEL;TYPE={kind.upper()}:{v}" if kind else f"TEL:{v}")
    for kind, v in _typed(c["emails"], "emails", PHONE_TYPES[1:3], EMAIL_RE, "email") if "emails" in c else []:
        lines.append(f"EMAIL;TYPE=INTERNET,{kind.upper()}:{v}" if kind else f"EMAIL;TYPE=INTERNET:{v}")
    if "address" in c:
        a = c["address"]
        if not isinstance(a, dict) or not a:
            raise SpecError('"address" looks like {"street": "1 Main St", "city": "Pune", "country": "India"}')
        check_options(a, ADDRESS_OPTIONS, "ics")
        kind = a.get("type")
        if kind is not None and kind not in ("work", "home"):
            raise SpecError('"address" type must be "work" or "home"')
        f = [esc(text(a.get(k), k, False, 200) or "") for k in ("street", "city", "region", "zip", "country")]
        lines.append(f"ADR{';TYPE=' + kind.upper() if kind else ''}:;;" + ";".join(f))
    if c.get("url") is not None:
        u = text(c["url"], "url", True, 2000)
        if not re.match(r"^https?://\S+$", u):
            raise SpecError('"url" must start with https:// or http:// and have no spaces')
        lines.append(f"URL:{u}")
    return lines + ["END:VCARD"]


def render_vcf(spec) -> str:
    s = _load(spec)
    if "events" in s and "contacts" not in s:
        raise SpecError("events need an output path ending in .ics (a .vcf holds contacts)")
    check_options(s, frozenset(("contacts",)), "ics")
    out = []
    for i, c in enumerate(items(s.get("contacts"), "contacts")):
        out += _contact(c, i)
    return joined(out)


def render_calendar(spec, fmt="ics", base_dir=None) -> str:
    if fmt == "ics":
        return render_ics(spec)
    if fmt == "vcf":
        return render_vcf(spec)
    raise SpecError(f"ics output must be ics or vcf, got {fmt!r}")
