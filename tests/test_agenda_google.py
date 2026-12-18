"""Fonte Google: tentativi, calendari selezionati, corpo mail senza allegati. Esegui con: python -m unittest discover -s tests"""

import base64
import json
import unittest
from datetime import datetime, timedelta
from unittest import mock
from zoneinfo import ZoneInfo

from jarvis.agenda import sources
from jarvis.agenda.http import Response
from jarvis.agenda.models import SourceError

ROME = ZoneInfo("Europe/Rome")
NOW = datetime(2026, 12, 9, 8, 0, tzinfo=ROME)
CAL = f"{sources.GOOGLE_API}"


def b64(text: str) -> str:
    return base64.urlsafe_b64encode(text.encode()).decode().rstrip("=")


class ScriptedHttp:
    """Risponde in sequenza o da una funzione, e ricorda le richieste."""

    def __init__(self, handler):
        self.handler, self.calls = handler, []

    async def request(self, method, url, **kwargs):
        self.calls.append((method, url, kwargs))
        status, body, *headers = self.handler(method, url, len(self.calls))
        return Response(status, headers[0] if headers else {}, body if isinstance(body, bytes) else json.dumps(body).encode())


def source(handler):
    http = ScriptedHttp(handler)
    auth = sources.GoogleAuth(http, "cid", "secret", "refresh", lambda token: None)
    auth._access, auth._expires = "AT", 9e99
    return sources.GoogleSource(http, "Google", auth, ROME), http


class GoogleTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        patcher = mock.patch.object(sources, "_google_sleep", mock.AsyncMock())
        self.sleep = patcher.start()
        self.addCleanup(patcher.stop)

    async def test_rate_limits_are_retried_a_few_times_then_reported_plainly(self):
        answers = iter([(429, b"", {"Retry-After": "2"}), (403, {"error": {"errors": [{"reason": "rateLimitExceeded"}]}}), (200, {"items": []})])
        src, http = source(lambda m, u, n: next(answers))
        self.assertEqual(await src.calendars(), [])
        self.assertEqual(len(http.calls), 3)
        self.assertEqual([c.args[0] for c in self.sleep.call_args_list], [2, 1.8])  # Retry-After rispettato, poi la pausa normale

        src, http = source(lambda m, u, n: (429, b""))
        with self.assertRaisesRegex(SourceError, "rallentare"):
            await src.calendars()
        self.assertEqual(len(http.calls), 3)  # una chiamata e due tentativi, non all'infinito

    async def test_a_real_permission_error_is_not_retried(self):
        src, http = source(lambda m, u, n: (403, {"error": {"errors": [{"reason": "insufficientPermissions"}]}}))
        with self.assertRaisesRegex(SourceError, "rifiutato"):
            await src.calendars()
        self.assertEqual(len(http.calls), 1)

    async def test_sending_is_never_retried(self):
        src, http = source(lambda m, u, n: (503, b""))
        with self.assertRaises(SourceError):
            await src.send_mail("a@example.com", "Oggetto", "Testo")
        self.assertEqual(len(http.calls), 1)  # un secondo tentativo potrebbe spedire due volte la stessa mail

    async def test_only_the_calendars_the_user_sees_are_read(self):
        def handler(method, url, n):
            if "/users/me/calendarList" in url:
                return 200, {"items": [
                    {"id": "primary@example.com", "primary": True, "accessRole": "owner"},
                    {"id": "lavoro", "accessRole": "writer", "selected": True},
                    {"id": "festivita", "accessRole": "reader"},  # deselezionato in Google Calendar
                    {"id": "libero", "accessRole": "freeBusyReader", "selected": True},
                ]}
            return 200, {"items": []}

        src, _ = source(handler)
        self.assertEqual([c["id"] for c in await src.calendars()], ["primary@example.com", "lavoro"])

    async def test_working_location_entries_and_cancelled_events_are_not_appointments(self):
        def handler(method, url, n):
            if "/users/me/calendarList" in url:
                return 200, {"items": [{"id": "p", "primary": True, "accessRole": "owner"}]}
            return 200, {"items": [
                {"summary": "Ufficio", "eventType": "workingLocation", "start": {"date": "2026-12-09"}, "end": {"date": "2026-12-10"}},
                {"summary": "Annullata", "status": "cancelled", "start": {"dateTime": "2026-12-09T10:00:00+01:00"}, "end": {"dateTime": "2026-12-09T11:00:00+01:00"}},
                {"summary": "Collaudo", "start": {"dateTime": "2026-12-09T14:00:00+01:00"}, "end": {"dateTime": "2026-12-09T15:00:00+01:00"}},
            ]}

        src, http = source(handler)
        found = await src.events(NOW, NOW + timedelta(days=1))
        self.assertEqual([e.title for e in found], ["Collaudo"])
        events_url = next(c[1] for c in http.calls if "/events" in c[1])
        self.assertIn("fields=", events_url)  # risposta parziale: solo i campi che servono

    async def test_mail_body_comes_from_text_parts_and_never_from_attachments(self):
        payload = {"mimeType": "multipart/mixed", "parts": [
            {"mimeType": "multipart/alternative", "parts": [
                {"mimeType": "text/html", "body": {"data": b64("<p>Versione <b>html</b></p>")}},
                {"mimeType": "text/plain", "headers": [{"name": "Content-Type", "value": 'text/plain; charset="iso-8859-1"'}], "body": {"data": base64.urlsafe_b64encode("Perché sì.".encode("latin-1")).decode()}},
            ]},
            {"mimeType": "application/pdf", "filename": "grosso.pdf", "body": {"attachmentId": "x", "size": 20_000_000}},
        ]}
        self.assertEqual(sources._payload_text(payload), "Perché sì.")
        html_only = {"mimeType": "text/html", "body": {"data": b64("<div>Solo <i>html</i></div>")}}
        self.assertEqual(sources._payload_text(html_only), "Solo html")
        self.assertEqual(sources._payload_text({"mimeType": "application/pdf", "filename": "a.pdf", "body": {"data": b64("x")}}), "")

        src, http = source(lambda m, u, n: (200, {"payload": html_only}))
        self.assertEqual(await src.body("m1"), "Solo html")
        self.assertIn("format=full", http.calls[0][1])  # mai format=raw: porterebbe con sé gli allegati

    async def test_mail_listing_asks_google_only_for_the_fields_it_uses(self):
        def handler(method, url, n):
            if url.startswith(f"{sources.GMAIL_API}/users/me/messages?"):
                return 200, {"messages": [{"id": "m1"}]}
            return 200, {"internalDate": "1796800000000", "labelIds": ["UNREAD"], "payload": {"headers": [{"name": "From", "value": "Anna <a@example.com>"}, {"name": "Subject", "value": "Ciao"}]}}

        src, http = source(handler)
        await src.mail(NOW - timedelta(days=30000), [])
        self.assertTrue(all("fields=" in call[1] for call in http.calls))


if __name__ == "__main__":
    unittest.main()
