"""Parser iCalendar, riconoscimento delle frasi e testo parlato. Esegui con: python -m unittest discover -s tests"""

import os
import time
import unittest
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from jarvis.agenda.briefing import render_calendar, render_mail, spoken_time
from jarvis.agenda.ical import parse_events
from jarvis.agenda.intent import Intent, detect
from jarvis.agenda.service import AgendaService
from jarvis.agenda import intent
import tempfile
from pathlib import Path
from unittest import mock
from jarvis.agenda.models import Event, MailItem

ROME = ZoneInfo("Europe/Rome")


# I test non devono toccare gli alias veri del parser (jarvis_parser_aliases.json): prima li riempivano di frasi di prova
# e il risultato dipendeva da quante volte la suite era già stata eseguita.
_alias_dir = _alias_patch = None


def setUpModule():
    global _alias_dir, _alias_patch
    _alias_dir = tempfile.TemporaryDirectory()
    _alias_patch = mock.patch.object(intent, "PARSER_ALIASES_FILE", Path(_alias_dir.name) / "aliases.json")
    _alias_patch.start()
    intent._ALIAS_CACHE, intent._ALIAS_MTIME = {}, -1


def tearDownModule():
    _alias_patch.stop()
    _alias_dir.cleanup()
    intent._ALIAS_CACHE, intent._ALIAS_MTIME = {}, -1
WEDNESDAY = date(2026, 12, 9)


def window(day: date, days: int = 1):
    start = datetime(day.year, day.month, day.day, tzinfo=ROME)
    return start, start + timedelta(days=days)


def ics(*events: str) -> str:
    return "BEGIN:VCALENDAR\r\nVERSION:2.0\r\n" + "".join(f"BEGIN:VEVENT\r\n{e}\r\nEND:VEVENT\r\n" for e in events) + "END:VCALENDAR\r\n"


class ICalTests(unittest.TestCase):
    def parse(self, text, day=WEDNESDAY, days=1):
        start, end = window(day, days)
        return parse_events(text, start, end, ROME)

    def test_single_event_with_timezone_and_escapes(self):
        found = self.parse(ics("UID:1\r\nSUMMARY:Riunione\\, produzione\r\nLOCATION:Sala 2\r\nDTSTART;TZID=Europe/Rome:20261209T093000\r\nDTEND;TZID=Europe/Rome:20261209T103000"))
        self.assertEqual([(e.title, e.start.hour, e.start.minute, e.location) for e in found], [("Riunione, produzione", 9, 30, "Sala 2")])

    def test_utc_event_is_shown_in_local_time(self):
        found = self.parse(ics("UID:1\r\nSUMMARY:Call\r\nDTSTART:20261209T130000Z\r\nDTEND:20261209T140000Z"))
        self.assertEqual(found[0].start.hour, 14)  # Roma è UTC+1 a dicembre

    def test_all_day_event_covers_only_its_days(self):
        text = ics("UID:1\r\nSUMMARY:Ferie\r\nDTSTART;VALUE=DATE:20261209\r\nDTEND;VALUE=DATE:20261211")
        self.assertTrue(self.parse(text)[0].all_day)
        self.assertEqual(len(self.parse(text, date(2026, 12, 10))), 1)
        self.assertEqual(self.parse(text, date(2026, 12, 11)), [])  # DTEND esclusa

    def test_weekly_recurrence_with_exdate_and_cancelled_event(self):
        text = ics(
            "UID:w\r\nSUMMARY:Riunione settimanale\r\nDTSTART;TZID=Europe/Rome:20261104T090000\r\nDTEND;TZID=Europe/Rome:20261104T100000\r\nRRULE:FREQ=WEEKLY;BYDAY=WE\r\nEXDATE;TZID=Europe/Rome:20261216T090000",
            "UID:x\r\nSUMMARY:Annullato\r\nSTATUS:CANCELLED\r\nDTSTART;TZID=Europe/Rome:20261209T110000\r\nDTEND;TZID=Europe/Rome:20261209T120000",
        )
        self.assertEqual([e.title for e in self.parse(text)], ["Riunione settimanale"])
        self.assertEqual(self.parse(text, date(2026, 12, 16)), [])  # esclusa
        self.assertEqual(len(self.parse(text, date(2026, 12, 23))), 1)

    def test_recurrence_override_replaces_the_occurrence(self):
        text = ics(
            "UID:w\r\nSUMMARY:Sync\r\nDTSTART;TZID=Europe/Rome:20261202T090000\r\nDTEND;TZID=Europe/Rome:20261202T093000\r\nRRULE:FREQ=WEEKLY",
            "UID:w\r\nRECURRENCE-ID;TZID=Europe/Rome:20261209T090000\r\nSUMMARY:Sync spostata\r\nDTSTART;TZID=Europe/Rome:20261209T150000\r\nDTEND;TZID=Europe/Rome:20261209T153000",
        )
        found = self.parse(text)
        self.assertEqual([(e.title, e.start.hour) for e in found], [("Sync spostata", 15)])

    def test_until_in_utc_and_date_forms(self):
        for until in ("20261209T080000Z", "20261209", "20261209T090000"):
            text = ics(f"UID:u\r\nSUMMARY:Daily\r\nDTSTART;TZID=Europe/Rome:20261201T090000\r\nDTEND;TZID=Europe/Rome:20261201T091500\r\nRRULE:FREQ=DAILY;UNTIL={until}")
            self.assertGreaterEqual(len(self.parse(text, date(2026, 12, 8))), 1, until)
            self.assertEqual(self.parse(text, date(2026, 12, 12)), [], until)

    def test_outlook_windows_timezone_name_and_folded_lines(self):
        text = "BEGIN:VCALENDAR\r\nBEGIN:VEVENT\r\nUID:o\r\nSUMMARY:Titolo molto\r\n  lungo\r\nDTSTART;TZID=W. Europe Standard Time:20261209T170000\r\nDTEND;TZID=W. Europe Standard Time:20261209T180000\r\nBEGIN:VALARM\r\nTRIGGER:-PT15M\r\nEND:VALARM\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n"
        found = self.parse(text)
        self.assertEqual((found[0].title, found[0].start.hour), ("Titolo molto lungo", 17))

    def test_monthly_last_friday_and_duration(self):
        text = ics("UID:m\r\nSUMMARY:Chiusura mese\r\nDTSTART;TZID=Europe/Rome:20261030T160000\r\nDURATION:PT1H30M\r\nRRULE:FREQ=MONTHLY;BYDAY=-1FR")
        found = self.parse(text, date(2026, 12, 25))
        self.assertEqual((found[0].start.hour, found[0].end.minute), (16, 30))

    def test_event_in_progress_at_window_start_is_included(self):
        text = ics("UID:n\r\nSUMMARY:Notte\r\nDTSTART;TZID=Europe/Rome:20261208T220000\r\nDTEND;TZID=Europe/Rome:20261209T020000")
        self.assertEqual(len(self.parse(text)), 1)


@unittest.skipUnless(hasattr(time, "tzset"), "il fuso del processo si cambia solo su Linux e macOS")
class SystemTimezoneTests(unittest.TestCase):
    """Impostazione «timezone» vuota: vale il fuso del computer, con l'ora legale della data richiesta."""

    def setUp(self):
        patcher = mock.patch.dict(os.environ, {"TZ": "Europe/Rome"})
        patcher.start()
        self.addCleanup(time.tzset)  # eseguito dopo il ripristino di TZ
        self.addCleanup(patcher.stop)
        time.tzset()
        self.tz = AgendaService(None, {"timezone": ""}).tz()

    def test_offset_follows_the_requested_date(self):
        for day, hours in ((date(2027, 1, 10), 1), (date(2027, 4, 10), 2), (date(1960, 7, 1), 1)):
            expected = datetime(day.year, day.month, day.day, 10, tzinfo=ZoneInfo("Europe/Rome")).utcoffset()
            self.assertEqual(datetime(day.year, day.month, day.day, 10, tzinfo=self.tz).utcoffset(), expected, day)
            if day.year > 2000:
                self.assertEqual(expected, timedelta(hours=hours))

    def test_summer_event_read_from_utc_keeps_its_local_hour(self):
        ics = "BEGIN:VCALENDAR\nBEGIN:VEVENT\nSUMMARY:Consiglio\nDTSTART:20270410T080000Z\nDTEND:20270410T090000Z\nEND:VEVENT\nEND:VCALENDAR\n"
        start = datetime(2027, 4, 10, tzinfo=self.tz)
        event, = parse_events(ics, start, start + timedelta(days=1), self.tz)
        self.assertEqual((event.start.hour, event.end.hour), (10, 11))


class IntentTests(unittest.TestCase):
    def kind(self, text):
        found = detect(text, WEDNESDAY)
        return None if found is None else (found.kind, found.start, found.with_mail)

    def test_the_phrases_from_the_request(self):
        self.assertEqual(self.kind("controlla la mia giornata"), ("day", WEDNESDAY, True))
        self.assertEqual(self.kind("che impegni ho?"), ("day", WEDNESDAY, False))
        self.assertEqual(self.kind("che devo fare domani"), ("day", date(2026, 12, 10), False))

    def test_other_ways_of_asking(self):
        self.assertEqual(self.kind("Jarvis, che impegni ho dopodomani?")[1], date(2026, 12, 11))
        self.assertEqual(self.kind("cos'ho in agenda venerdì")[1], date(2026, 12, 11))
        self.assertEqual(detect("che impegni ho questa settimana", WEDNESDAY).kind, "range")
        self.assertEqual(detect("qual è il mio prossimo appuntamento", WEDNESDAY).kind, "next")
        self.assertEqual(self.kind("che devo fare oggi"), ("day", WEDNESDAY, True))

    def test_mail_requests(self):
        for phrase in ("controlla le mail importanti", "ho mail importanti?", "ci sono nuove email", "controlla la posta"):
            self.assertEqual(detect(phrase, WEDNESDAY).kind, "mail", phrase)

    def test_ordinary_requests_are_left_to_the_model(self):
        for phrase in ("che devo fare per una carbonara", "che programma c'è in tv stasera", "scrivi una mail a Marco",
                       "dimmi qualcosa sulla giornata mondiale dell'acqua", "che ore sono", "cosa ho dimenticato"):
            self.assertIsNone(detect(phrase, WEDNESDAY), phrase)

    def test_long_text_is_never_an_agenda_request(self):
        self.assertIsNone(detect("ti incollo un testo in cui si parla degli impegni " + "parola " * 40, WEDNESDAY))

    def test_same_weekday_means_next_week(self):
        self.assertEqual(detect("che impegni ho mercoledì", WEDNESDAY).start, date(2026, 12, 16))


class BriefingTests(unittest.TestCase):
    now = datetime(2026, 12, 9, 10, 0, tzinfo=ROME)

    def at(self, hour, minute=0, hours=1, title="X", all_day=False, location=""):
        start = datetime(2026, 12, 9, hour, minute, tzinfo=ROME)
        return Event(title, start, start + timedelta(hours=hours), all_day, location)

    def test_spoken_times(self):
        said = lambda h, m: spoken_time(datetime(2026, 12, 9, h, m, tzinfo=ROME))
        self.assertEqual([said(9, 30), said(1, 0), said(14, 0), said(12, 0), said(0, 0), said(13, 15)], ["alle 9 e 30", "all'una", "alle 14", "a mezzogiorno", "a mezzanotte", "alle 13 e 15"])

    def test_today_skips_finished_events_and_reports_the_rest(self):
        events = [self.at(8, title="Già fatta"), self.at(9, 30, 1, "In corso"), self.at(14, title="Chiamata", location="Zoom")]
        lines = render_calendar(Intent("day", WEDNESDAY, WEDNESDAY), events, self.now)
        self.assertEqual(lines[0], "Per oggi restano 2 impegni.")
        self.assertEqual(lines[1], "In corso, fino alle 10 e 30: In corso.")
        self.assertEqual(lines[2], "Alle 14: Chiamata, Zoom.")

    def test_empty_days(self):
        self.assertEqual(render_calendar(Intent("day", WEDNESDAY, WEDNESDAY), [], self.now), ["Oggi non hai impegni in calendario."])
        tomorrow = date(2026, 12, 10)
        self.assertEqual(render_calendar(Intent("day", tomorrow, tomorrow), [], self.now), ["Domani non hai impegni in calendario."])

    def test_all_day_and_next(self):
        lines = render_calendar(Intent("day", WEDNESDAY, WEDNESDAY), [self.at(0, 0, 24, "Compleanno di Luca", all_day=True)], self.now)
        self.assertEqual(lines, ["Oggi hai un impegno.", "Tutto il giorno: Compleanno di Luca."])
        nxt = render_calendar(Intent("next", WEDNESDAY, WEDNESDAY), [self.at(15, 30, title="Collaudo")], self.now)
        self.assertEqual(nxt, ["Il prossimo impegno è oggi alle 15 e 30: Collaudo."])

    def test_mail_summary(self):
        mail = lambda who, subject: MailItem(who, subject, self.now, True, 3)
        lines = render_mail([mail("Marco Bianchi", "Ordine 4471 urgente"), mail("anna@ditta.it", "Verbale")], 6)
        self.assertEqual(lines, ["Hai 2 mail importanti non lette.", "Da Marco Bianchi: Ordine 4471 urgente.", "Da anna: Verbale."])
        self.assertIn("5 mail non lette", render_mail([], 5)[0])


if __name__ == "__main__":
    unittest.main()
