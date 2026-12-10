"""Lettura di calendari iCalendar (.ics): eventi singoli, giornate intere, fusi orari e ricorrenze.

Espande RRULE/RDATE nella finestra richiesta, rispetta EXDATE e le eccezioni (RECURRENCE-ID) e salta gli eventi annullati.
"""

import re
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from dateutil.rrule import rrulestr

from .models import Event

MAX_OCCURRENCES = 2000
WINDOWS_ZONES = {  # Outlook/Exchange usano questi nomi al posto di quelli IANA
    "W. Europe Standard Time": "Europe/Berlin",
    "Romance Standard Time": "Europe/Paris",
    "Central Europe Standard Time": "Europe/Budapest",
    "Central European Standard Time": "Europe/Warsaw",
    "GMT Standard Time": "Europe/London",
    "E. Europe Standard Time": "Europe/Chisinau",
    "FLE Standard Time": "Europe/Kiev",
    "Eastern Standard Time": "America/New_York",
    "Central Standard Time": "America/Chicago",
    "Mountain Standard Time": "America/Denver",
    "Pacific Standard Time": "America/Los_Angeles",
    "UTC": "UTC",
}
_DURATION = re.compile(r"([+-])?P(?:(\d+)W)?(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)?$")


def unfold(text: str) -> list[str]:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    return re.sub(r"\n[ \t]", "", text).split("\n")


def _split_unquoted(text: str, sep: str) -> list[str]:
    parts, current, quoted = [], [], False
    for ch in text:
        if ch == '"':
            quoted = not quoted
        if ch == sep and not quoted:
            parts.append("".join(current))
            current = []
        else:
            current.append(ch)
    parts.append("".join(current))
    return parts


def parse_line(line: str):
    quoted = False
    for index, ch in enumerate(line):
        if ch == '"':
            quoted = not quoted
        elif ch == ":" and not quoted:
            break
    else:
        return None
    name, *raw_params = _split_unquoted(line[:index], ";")
    params = {}
    for raw in raw_params:
        key, _, value = raw.partition("=")
        params[key.upper()] = value.strip('"')
    return name.strip().upper(), params, line[index + 1:]


def _unescape(value: str) -> str:
    return re.sub(r"\\([nN,;\\])", lambda m: "\n" if m.group(1) in "nN" else m.group(1), value).strip()


def _vevents(lines: list[str]) -> list[dict]:
    events, current, depth = [], None, 0
    for line in lines:
        parsed = parse_line(line)
        if not parsed:
            continue
        name, params, value = parsed
        if name == "BEGIN":
            if value.upper() == "VEVENT" and current is None:
                current, depth = {}, 0
            elif current is not None:
                depth += 1  # VALARM e simili: le loro proprietà non sono dell'evento
        elif name == "END":
            if current is not None:
                if depth:
                    depth -= 1
                elif value.upper() == "VEVENT":
                    events.append(current)
                    current = None
        elif current is not None and depth == 0:
            current.setdefault(name, []).append((params, value))
    return events


def _zone(tzid: str | None, default):
    if not tzid:
        return default
    tzid = WINDOWS_ZONES.get(tzid.strip().strip('"'), tzid.strip().strip('"'))
    parts = tzid.strip("/").split("/")
    for take in (len(parts), 2, 1):
        try:
            return ZoneInfo("/".join(parts[-take:]))
        except (ZoneInfoNotFoundError, ValueError, OSError):
            continue
    return default  # fuso sconosciuto: si assume quello locale


def _parse_dt(value: str, params: dict, default):
    """Restituisce una date (giornata intera) o un datetime con fuso."""
    value = value.strip()
    if params.get("VALUE", "").upper() == "DATE" or re.fullmatch(r"\d{8}", value):
        return datetime.strptime(value[:8], "%Y%m%d").date()
    match = re.fullmatch(r"(\d{8})T(\d{6})(Z?)", value)
    if not match:
        raise ValueError(f"data non valida: {value}")
    naive = datetime.strptime(match.group(1) + match.group(2), "%Y%m%d%H%M%S")
    if match.group(3):
        return naive.replace(tzinfo=timezone.utc)
    return naive.replace(tzinfo=_zone(params.get("TZID"), default))


def _parse_duration(value: str) -> timedelta | None:
    match = _DURATION.fullmatch(value.strip())
    if not match:
        return None
    sign, weeks, days, hours, minutes, seconds = match.groups()
    delta = timedelta(weeks=int(weeks or 0), days=int(days or 0), hours=int(hours or 0), minutes=int(minutes or 0), seconds=int(seconds or 0))
    return -delta if sign == "-" else delta


def _is_day(value) -> bool:
    return isinstance(value, date) and not isinstance(value, datetime)


def _first(props: dict, name: str):
    return props.get(name, [(None, "")])[0]


def _key(value):
    """Chiave confrontabile di un istante: data per le giornate intere, UTC per gli orari."""
    return value if _is_day(value) else value.astimezone(timezone.utc)


def _read(props: dict, tz) -> dict | None:
    if "DTSTART" not in props:
        return None
    params, raw = props["DTSTART"][0]
    try:
        start = _parse_dt(raw, params, tz)
    except ValueError:
        return None
    end = None
    if "DTEND" in props:
        try:
            end = _parse_dt(props["DTEND"][0][1], props["DTEND"][0][0], tz)
        except ValueError:
            end = None
    if end is not None and _is_day(start) == _is_day(end):
        duration = end - start
    elif "DURATION" in props and (parsed := _parse_duration(props["DURATION"][0][1])) is not None:
        duration = parsed
    else:
        duration = timedelta(days=1) if _is_day(start) else timedelta(0)
    if _is_day(start) and duration < timedelta(days=1):
        duration = timedelta(days=1)

    def times(name: str) -> list:
        found = []
        for p, value in props.get(name, []):
            for item in value.split(","):
                try:
                    found.append(_parse_dt(item, p, tz))
                except ValueError:
                    continue
        return found

    recurrence_id = None
    if "RECURRENCE-ID" in props:
        try:
            recurrence_id = _parse_dt(props["RECURRENCE-ID"][0][1], props["RECURRENCE-ID"][0][0], tz)
        except ValueError:
            pass
    return {
        "uid": _first(props, "UID")[1].strip(),
        "title": _unescape(_first(props, "SUMMARY")[1]) or "(senza titolo)",
        "location": _unescape(_first(props, "LOCATION")[1]),
        "cancelled": _first(props, "STATUS")[1].strip().upper() == "CANCELLED",
        "start": start,
        "duration": duration,
        "rrule": _first(props, "RRULE")[1].strip(),
        "exdates": {_key(v) for v in times("EXDATE")},
        "rdates": times("RDATE"),
        "recurrence_id": recurrence_id,
    }


def _fix_until(rule: str, start, tz) -> str:
    """dateutil vuole UNTIL in UTC se DTSTART ha il fuso, senza fuso altrimenti."""
    def fix(match):
        text = match.group(1)
        aware = not _is_day(start)
        if re.fullmatch(r"\d{8}", text):
            moment = datetime.strptime(text, "%Y%m%d").replace(hour=23, minute=59, second=59)
            moment = moment.replace(tzinfo=start.tzinfo if aware else None)
        else:
            utc = text.endswith("Z")
            moment = datetime.strptime(text.rstrip("Z"), "%Y%m%dT%H%M%S")
            moment = moment.replace(tzinfo=timezone.utc if utc else (start.tzinfo if aware else None))
        if aware:
            return "UNTIL=" + moment.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        if moment.tzinfo is not None:
            moment = moment.astimezone(tz).replace(tzinfo=None)
        return "UNTIL=" + moment.strftime("%Y%m%dT%H%M%S")

    return re.sub(r"UNTIL=([0-9TZ]+)", fix, rule)


def _occurrences(item: dict, window_start: datetime, window_end: datetime, tz):
    """Inizi delle occorrenze che possono toccare la finestra."""
    start, duration = item["start"], item["duration"]
    if _is_day(start):
        base = datetime.combine(start, time.min)
        lo = window_start.astimezone(tz).replace(tzinfo=None) - duration
        hi = window_end.astimezone(tz).replace(tzinfo=None)
        rdates = [datetime.combine(d, time.min) for d in item["rdates"] if _is_day(d)]
    else:
        base = start
        lo, hi = window_start - duration, window_end
        rdates = [d for d in item["rdates"] if not _is_day(d)]
    found = set(rdates)
    if item["rrule"]:
        try:
            rule = rrulestr(_fix_until(item["rrule"], start, tz), dtstart=base)
            for occurrence in rule.xafter(lo, count=MAX_OCCURRENCES, inc=True):
                if occurrence >= hi:
                    break
                found.add(occurrence)
        except (ValueError, TypeError, OverflowError):
            found.add(base)
    else:
        found.add(base)
    for occurrence in sorted(found):
        yield occurrence.date() if _is_day(start) else occurrence


def parse_events(text: str, start: datetime, end: datetime, tz, source: str = "") -> list[Event]:
    """Eventi del calendario che toccano [start, end), già espansi e ordinati."""
    items = [i for i in (_read(p, tz) for p in _vevents(unfold(text))) if i]
    overridden = {(i["uid"], _key(i["recurrence_id"])) for i in items if i["recurrence_id"] is not None and i["uid"]}
    result: dict[tuple, Event] = {}
    for item in items:
        if item["cancelled"]:
            continue
        for occurrence in _occurrences(item, start, end, tz):
            if (item["uid"], _key(occurrence)) in overridden and item["recurrence_id"] is None:
                continue  # sostituita da un'eccezione
            if _key(occurrence) in item["exdates"]:
                continue
            all_day = _is_day(occurrence)
            if all_day:
                first = datetime.combine(occurrence, time.min, tzinfo=tz)
                last = first + item["duration"]
            else:
                first = occurrence.astimezone(tz)
                last = first + item["duration"]
            touches = first < end and (last > start or (first == last and first >= start))
            if not touches:
                continue
            event = Event(item["title"], first, last, all_day, item["location"], source)
            result[(event.title, event.start, event.end)] = event
    return sorted(result.values(), key=lambda e: (e.start, e.title))
