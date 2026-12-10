"""Testo parlato dei riepiloghi: frasi brevi in italiano, pensate per essere lette ad alta voce."""

from datetime import date, datetime, timedelta

from .models import Event

WEEKDAYS = ["lunedì", "martedì", "mercoledì", "giovedì", "venerdì", "sabato", "domenica"]
MONTHS = ["gennaio", "febbraio", "marzo", "aprile", "maggio", "giugno", "luglio", "agosto", "settembre", "ottobre", "novembre", "dicembre"]
MAX_EVENTS_PER_DAY = 12
MAX_MAILS = 5
MAX_PLACE = 60


def spoken_time(moment: datetime) -> str:
    """"alle 9 e 30", "all'una", "a mezzogiorno": si legge bene con qualsiasi sintesi."""
    hour, minute = moment.hour, moment.minute
    if minute == 0 and hour == 0:
        return "a mezzanotte"
    if minute == 0 and hour == 12:
        return "a mezzogiorno"
    base = "all'una" if hour == 1 else f"alle {hour}"
    return base if minute == 0 else f"{base} e {minute}"


def day_name(day: date, today: date) -> str:
    named = f"{WEEKDAYS[day.weekday()]} {day.day} {MONTHS[day.month - 1]}"
    return {0: "oggi", 1: "domani", 2: "dopodomani", -1: "ieri"}.get((day - today).days, named)


def _count(n: int) -> str:
    return "un impegno" if n == 1 else f"{n} impegni"


def _place(event: Event) -> str:
    return f", {event.location}" if event.location and len(event.location) <= MAX_PLACE else ""


def _event_line(event: Event, now: datetime) -> str:
    if event.all_day:
        return f"Tutto il giorno: {event.title}{_place(event)}."
    if event.start <= now < event.end:
        return f"In corso, fino {spoken_time(event.end)}: {event.title}{_place(event)}."
    return f"{spoken_time(event.start).capitalize()}: {event.title}{_place(event)}."


def _touching(events: list[Event], day: date) -> list[Event]:
    return [e for e in events if e.start.date() <= day <= (e.end - timedelta(seconds=1)).date()]


def _day_lines(day: date, events: list[Event], now: datetime, today: date) -> list[str]:
    shown, passed = _touching(events, day), 0
    if day == today:  # gli impegni già finiti non servono più
        remaining = [e for e in shown if e.all_day or e.end > now]
        passed, shown = len(shown) - len(remaining), remaining
    label = day_name(day, today).capitalize()
    if not shown:
        return ["Per oggi non hai altri impegni."] if passed else [f"{label} non hai impegni in calendario."]
    head = f"Per oggi restano {_count(len(shown))}." if passed else f"{label} hai {_count(len(shown))}."
    lines = [head] + [_event_line(e, now) for e in shown[:MAX_EVENTS_PER_DAY]]
    if len(shown) > MAX_EVENTS_PER_DAY:
        lines.append(f"E altri {len(shown) - MAX_EVENTS_PER_DAY} impegni.")
    return lines


def render_calendar(intent, events: list[Event], now: datetime) -> list[str]:
    today = now.date()
    if intent.kind == "next":
        upcoming = [e for e in events if e.end > now and not e.all_day]
        if not upcoming:
            return ["Nei prossimi giorni non hai altri impegni in calendario."]
        first = upcoming[0]
        if first.start <= now:
            return [f"Hai un impegno in corso: {first.title}{_place(first)}, fino {spoken_time(first.end)}."]
        return [f"Il prossimo impegno è {day_name(first.start.date(), today)} {spoken_time(first.start)}: {first.title}{_place(first)}."]
    if intent.kind == "day":
        return _day_lines(intent.start, events, now, today)
    lines, busy, day = [], 0, intent.start
    while day <= intent.end:
        if (day_events := _touching(events, day)) :
            busy += len(day_events)
            lines += _day_lines(day, events, now, today)
        day += timedelta(days=1)
    return lines if busy else ["In questo periodo non hai impegni in calendario."]


def _who(sender: str) -> str:
    name = sender.strip().strip('"')
    return name.split("@")[0] if "@" in name and " " not in name else name


def render_mail(items: list, unread: int) -> list[str]:
    if not items:
        extra = f" Hai in tutto {unread} mail non lette, di poco conto." if unread else ""
        return ["Non ci sono mail importanti da leggere." + extra]
    n = len(items)
    lines = ["Hai una mail importante non letta." if n == 1 else f"Hai {n} mail importanti non lette."]
    for item in items[:MAX_MAILS]:
        subject = item.subject if len(item.subject) <= 80 else item.subject[:77].rstrip() + "…"
        lines.append(f"Da {_who(item.sender)}: {subject}.")
    if n > MAX_MAILS:
        lines.append(f"E altre {n - MAX_MAILS}.")
    return lines
