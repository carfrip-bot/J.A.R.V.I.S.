"""Fonti, account e servizio di posta e calendario, senza rete. Esegui con: python -m unittest discover -s tests"""

import asyncio
import base64
import json
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from email import message_from_bytes
from pathlib import Path
from unittest import mock
from zoneinfo import ZoneInfo

from jarvis.agenda import sources
from jarvis.agenda.accounts import AccountError, AccountStore
from jarvis.agenda.http import Response
from jarvis.agenda.models import MailItem, MailSummary, SourceError
from jarvis.agenda.service import NO_CALENDAR, AgendaService
from jarvis.settings import Settings

ROME = ZoneInfo("Europe/Rome")
NOW = datetime(2026, 12, 9, 8, 0, tzinfo=ROME)


class FakeHttp:
    """Risponde da un dizionario {(metodo, url): (stato, corpo)} e ricorda le richieste."""

    def __init__(self, routes=None):
        self.routes, self.calls = routes or {}, []

    async def request(self, method, url, **kwargs):
        self.calls.append((method, url, kwargs))
        route = self.routes.get((method, url))
        if route is None:
            return Response(404, {}, b"")
        status, body = route[0], route[1]
        return Response(status, {}, body if isinstance(body, bytes) else body.encode())


def ics(title="Riunione", hour=9, day="20261209"):
    return (f"BEGIN:VCALENDAR\r\nBEGIN:VEVENT\r\nUID:{title}\r\nSUMMARY:{title}\r\n"
            f"DTSTART;TZID=Europe/Rome:{day}T{hour:02d}0000\r\nDTEND;TZID=Europe/Rome:{day}T{hour + 1:02d}0000\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n")


def header(**fields) -> bytes:
    base = {"From": "Marco Bianchi <marco@ditta.it>", "To": "io@mail.it", "Subject": "Ordine", "Date": "Wed, 09 Dec 2026 07:30:00 +0100"}
    base.update(fields)
    return ("".join(f"{k}: {v}\r\n" for k, v in base.items()) + "\r\n").encode()


class MailScoringTests(unittest.TestCase):
    def item(self, raw, meta=b"1 (UID 1 FLAGS ()", vips=()):
        return sources.mail_from_headers(meta + b")", raw, "io@mail.it", vips, "Posta")

    def test_what_makes_a_mail_important(self):
        self.assertTrue(self.item(header(), b"1 (UID 1 FLAGS (\\Flagged)").important)  # con la stella
        self.assertTrue(self.item(header(Importance="high")).important)
        self.assertTrue(self.item(header(**{"X-Priority": "1 (Highest)"})).important)
        self.assertTrue(self.item(header(), vips=["ditta.it"]).important)  # mittente VIP (anche solo il dominio)
        self.assertTrue(self.item(header(**{"In-Reply-To": "<a@b>"})).important)  # risposta a te: diretta + conversazione
        self.assertFalse(self.item(header()).important)  # una mail qualunque: non basta

    def test_newsletters_and_automatic_mail_never_count(self):
        for raw in (header(**{"List-Unsubscribe": "<mailto:x@y>"}), header(Precedence="bulk"), header(**{"Auto-Submitted": "auto-generated"}), header(From="Shop <no-reply@shop.it>")):
            found = self.item(raw, b"1 (UID 1 FLAGS (\\Flagged)")
            self.assertFalse(found.important)
            self.assertEqual(found.score, -5)

    def test_fetch_parsing_handles_flags_after_the_literal_and_decodes_headers(self):
        data = [
            (b"1 (UID 11 FLAGS (\\Seen) BODY[HEADER.FIELDS (FROM)] {100}", header(Subject="=?utf-8?q?Verbale_di_collaudo_=C3=A8_pronto?=")),
            b")",
            (b"2 (UID 12 BODY[HEADER.FIELDS (FROM)] {100}", header(Importance="high")),
            b" FLAGS (\\Flagged))",
        ]
        parsed = sources.parse_fetch(data)
        self.assertEqual(len(parsed), 2)
        self.assertEqual(self.item(parsed[0][1], parsed[0][0]).subject, "Verbale di collaudo è pronto")
        self.assertIn(b"\\Flagged", parsed[1][0])


class FakeIMAP:
    last = None

    def __init__(self, host, port, timeout=None):
        FakeIMAP.last, self.commands, self.selected = self, [], None
        self.headers = {b"21": header(**{"X-Priority": "1"}), b"22": header(From="Offerte <newsletter@shop.it>", **{"List-Unsubscribe": "<x>"})}

    def login(self, user, password): self.commands.append(("login", user))
    def select(self, folder, readonly=False): self.selected = (folder, readonly); return "OK", [b"2"]
    def logout(self): self.commands.append(("logout",))

    def uid(self, command, *args):
        self.commands.append((command, args))
        if command == "SEARCH":
            return "OK", [b"21 22"]
        return "OK", [(b"21 (UID 21 FLAGS ()", self.headers[b"21"]), b")", (b"22 (UID 22 FLAGS ()", self.headers[b"22"]), b")"]


class IMAPTests(unittest.IsolatedAsyncioTestCase):
    async def test_reads_without_touching_the_mailbox(self):
        source = sources.IMAPSource("Gmail", "imap.gmail.com", 993, "io@mail.it", "pw")
        with mock.patch.object(sources.imaplib, "IMAP4_SSL", FakeIMAP):
            summary = await source.mail(datetime.now(timezone.utc) - timedelta(days=3650), [])
        client = FakeIMAP.last
        self.assertEqual(client.selected, ("INBOX", True))  # sola lettura: nulla viene segnato come letto
        search = next(c for c in client.commands if c[0] == "SEARCH")
        self.assertEqual(search[1][1:3], ("UNSEEN", "SINCE"))
        self.assertIn("BODY.PEEK", next(c for c in client.commands if c[0] == "FETCH")[1][1])
        self.assertEqual((len(summary.items), summary.unread), (1, 1))  # la newsletter non conta nemmeno come non letta
        self.assertIn(("logout",), client.commands)

    async def test_microsoft_hosts_get_a_clear_message(self):
        with self.assertRaisesRegex(SourceError, "Microsoft"):
            await sources.IMAPSource("Outlook", "outlook.office365.com", 993, "a@b.it", "pw").mail(NOW, [])


class GoogleGmailTests(unittest.IsolatedAsyncioTestCase):
    def test_oauth_requests_only_the_calendar_and_gmail_permissions_needed(self):
        self.assertEqual(set(sources.GOOGLE_SCOPES), {
            "https://www.googleapis.com/auth/calendar.events",
            "https://www.googleapis.com/auth/calendar.calendarlist.readonly",
            "https://www.googleapis.com/auth/gmail.readonly",
            "https://www.googleapis.com/auth/gmail.send",
        })
        self.assertTrue(sources.GoogleSource.has_mail and sources.GoogleSource.has_calendar)

    async def test_unread_mail_body_and_confirmed_send_api_payload(self):
        raw = b"From: Anna <anna@example.com>\r\nTo: me@example.com\r\nSubject: Preventivo\r\nContent-Type: text/plain; charset=utf-8\r\n\r\nImporto 42 euro.\r\n"
        encoded = base64.urlsafe_b64encode(raw).decode().rstrip("=")
        encoded_text = base64.urlsafe_b64encode("Importo 42 euro.\r\n".encode()).decode().rstrip("=")

        class Http(FakeHttp):
            async def request(self, method, url, **kwargs):
                self.calls.append((method, url, kwargs))
                if method == "GET" and url.startswith(f"{sources.GMAIL_API}/users/me/messages?"):
                    return Response(200, {}, json.dumps({"messages": [{"id": "m1"}, {"id": "m2"}]}).encode())
                if method == "GET" and url.startswith(f"{sources.GMAIL_API}/users/me/messages/m1?format=metadata"):
                    data = {"internalDate": "1796800000000", "labelIds": ["UNREAD", "STARRED"], "payload": {"headers": [
                        {"name": "From", "value": "Anna <anna@example.com>"}, {"name": "Subject", "value": "Preventivo"},
                    ]}}
                    return Response(200, {}, json.dumps(data).encode())
                if method == "GET" and url.startswith(f"{sources.GMAIL_API}/users/me/messages/m2?format=metadata"):
                    data = {"internalDate": "1796800000000", "labelIds": ["UNREAD"], "payload": {"headers": [
                        {"name": "From", "value": "Shop <news@shop.example>"}, {"name": "Subject", "value": "Promo"},
                        {"name": "List-Unsubscribe", "value": "<mailto:unsubscribe@shop.example>"},
                    ]}}
                    return Response(200, {}, json.dumps(data).encode())
                if method == "GET" and "/m1?format=full" in url:
                    return Response(200, {}, json.dumps({"payload": {"mimeType": "multipart/mixed", "parts": [
                        {"mimeType": "text/plain", "headers": [{"name": "Content-Type", "value": "text/plain; charset=utf-8"}], "body": {"data": encoded_text}},
                        {"mimeType": "application/pdf", "filename": "preventivo.pdf", "body": {"attachmentId": "a1", "size": 9000000}},
                    ]}}).encode())
                if method == "POST" and url.endswith("/users/me/messages/send"):
                    self.sent = kwargs["json_body"]
                    return Response(200, {}, b'{"id":"sent-1"}')
                return Response(404, {}, b"")

        http, saved = Http(), []
        auth = sources.GoogleAuth(http, "cid", "secret", "refresh", saved.append)
        auth._access, auth._expires = "AT", 9e99
        source = sources.GoogleSource(http, "Google", auth, ROME)
        summary = await source.mail(NOW - timedelta(days=7), [])
        self.assertEqual((summary.unread, [m.subject for m in summary.items]), (1, ["Preventivo"]))
        self.assertEqual(await source.body("m1"), "Importo 42 euro.")
        await source.send_mail("dest@example.com", "Riepilogo", "Buongiorno.", "cc@example.com")
        decoded = base64.urlsafe_b64decode(http.sent["raw"] + "=" * (-len(http.sent["raw"]) % 4))
        parsed = message_from_bytes(decoded)
        self.assertEqual((parsed["To"], parsed["Cc"], parsed["Subject"]), ("dest@example.com", "cc@example.com", "Riepilogo"))
        self.assertIn("Buongiorno", parsed.get_payload(decode=True).decode())
        self.assertEqual(http.calls[-1][2]["headers"]["Authorization"], "Bearer AT")


ICLOUD = "https://caldav.icloud.com"
HOME = "https://p01-caldav.icloud.com:443/123/calendars/"


def dav(*responses: str) -> str:
    return '<d:multistatus xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav">' + "".join(responses) + "</d:multistatus>"


def dav_response(href, props):
    return f"<d:response><d:href>{href}</d:href><d:propstat><d:prop>{props}</d:prop><d:status>HTTP/1.1 200 OK</d:status></d:propstat></d:response>"


class CalDAVTests(unittest.IsolatedAsyncioTestCase):
    def routes(self):
        calendar = '<d:resourcetype><d:collection/><c:calendar/></d:resourcetype><c:supported-calendar-component-set><c:comp name="VEVENT"/></c:supported-calendar-component-set>'
        tasks = '<d:resourcetype><d:collection/><c:calendar/></d:resourcetype><c:supported-calendar-component-set><c:comp name="VTODO"/></c:supported-calendar-component-set>'
        return {
            ("PROPFIND", ICLOUD): (207, dav(dav_response("/", "<d:current-user-principal><d:href>/123/principal/</d:href></d:current-user-principal>"))),
            ("PROPFIND", f"{ICLOUD}/123/principal/"): (207, dav(dav_response("/123/principal/", f"<c:calendar-home-set><d:href>{HOME}</d:href></c:calendar-home-set>"))),
            ("PROPFIND", HOME): (207, dav(
                dav_response("/123/calendars/", "<d:resourcetype><d:collection/></d:resourcetype>"),
                dav_response("/123/calendars/home/", calendar), dav_response("/123/calendars/tasks/", tasks),
                dav_response("/123/calendars/inbox/", "<d:resourcetype><d:collection/><c:schedule-inbox/></d:resourcetype>"),
            )),
            ("REPORT", f"{HOME}home/"): (207, dav(dav_response("/123/calendars/home/e1.ics", f"<c:calendar-data>{ics('Collaudo', 15)}</c:calendar-data>"))),
        }

    async def test_discovers_event_calendars_and_reads_events(self):
        http = FakeHttp(self.routes())
        source = sources.CalDAVSource(http, "iCloud", ICLOUD, "io@icloud.com", "pw", ROME)
        found = await source.events(NOW, NOW + timedelta(days=1))
        self.assertEqual([(e.title, e.start.hour, e.source) for e in found], [("Collaudo", 15, "iCloud")])
        self.assertEqual(await source.calendars(), [f"{HOME}home/"])  # niente liste di attività né posta in arrivo
        self.assertTrue(all(call[2].get("auth") == ("io@icloud.com", "pw") for call in http.calls))
        report = next(c for c in http.calls if c[0] == "REPORT")
        self.assertIn(b"20261209T070000Z", report[2]["data"])  # finestra in UTC

    async def test_wrong_password_is_explained(self):
        source = sources.CalDAVSource(FakeHttp({("PROPFIND", ICLOUD): (401, "")}), "iCloud", ICLOUD, "u", "p", ROME)
        with self.assertRaisesRegex(SourceError, "password"):
            await source.events(NOW, NOW + timedelta(days=1))


GRAPH_CAL = json.dumps({"value": [
    {"subject": "Riunione", "start": {"dateTime": "2026-12-09T08:30:00.0000000"}, "end": {"dateTime": "2026-12-09T09:30:00.0000000"}, "isAllDay": False, "location": {"displayName": "Sala 2"}},
    {"subject": "Annullata", "start": {"dateTime": "2026-12-09T10:00:00.0000000"}, "end": {"dateTime": "2026-12-09T11:00:00.0000000"}, "isCancelled": True},
    {"subject": "Ferie", "start": {"dateTime": "2026-12-08T23:00:00.0000000"}, "end": {"dateTime": "2026-12-09T23:00:00.0000000"}, "isAllDay": True},
]})
GRAPH_MAIL = json.dumps({"value": [
    {"subject": "Ordine urgente", "from": {"emailAddress": {"name": "Marco", "address": "m@d.it"}}, "receivedDateTime": "2026-12-09T06:00:00Z", "isRead": False, "importance": "high"},
    {"subject": "Già letta", "from": {"emailAddress": {"name": "Anna", "address": "a@d.it"}}, "receivedDateTime": "2026-12-09T05:00:00Z", "isRead": True, "importance": "high"},
    {"subject": "Promo", "from": {"emailAddress": {"name": "Shop", "address": "no-reply@shop.it"}}, "receivedDateTime": "2026-12-09T05:00:00Z", "isRead": False, "flag": {"flagStatus": "flagged"}},
    {"subject": "RE: verbale", "from": {"emailAddress": {"name": "Luca", "address": "l@d.it"}}, "receivedDateTime": "2026-12-08T17:00:00Z", "isRead": False, "inferenceClassification": "focused"},
    {"subject": "Vecchia", "from": {"emailAddress": {"name": "Z", "address": "z@d.it"}}, "receivedDateTime": "2026-10-01T17:00:00Z", "isRead": False, "importance": "high"},
]})
TOKEN_URL = f"{sources.AUTHORITY}/common/oauth2/v2.0/token"


class GraphTests(unittest.IsolatedAsyncioTestCase):
    def source(self, extra=None):
        saved = []
        http = FakeHttp({
            ("POST", TOKEN_URL): (200, json.dumps({"access_token": "AT", "refresh_token": "NUOVO", "expires_in": 3600})),
            **{("GET", url): (200, body) for url, body in (extra or {}).items()},
        })
        auth = sources.MicrosoftAuth(http, "cid", "common", "VECCHIO", saved.append)
        return sources.GraphSource(http, "Outlook", auth, ROME), http, saved

    async def test_calendar_and_rotating_refresh_token(self):
        probe, _, _ = self.source()
        cal_url = None
        source, http, saved = self.source()
        http.routes = {**http.routes}
        original = http.request

        async def route(method, url, **kw):
            if "/me/calendarView" in url:
                http.calls.append((method, url, kw))
                return Response(200, {}, GRAPH_CAL.encode())
            return await original(method, url, **kw)

        http.request = route
        found = await source.events(NOW, NOW + timedelta(days=1))
        self.assertEqual([(e.title, e.all_day, e.start.hour) for e in found], [("Ferie", True, 0), ("Riunione", False, 9)])  # annullata esclusa, UTC -> Roma
        self.assertEqual(found[1].location, "Sala 2")
        self.assertEqual(saved, ["NUOVO"])  # il refresh token nuovo viene conservato
        call = next(c for c in http.calls if "/me/calendarView" in c[1])
        self.assertEqual(call[2]["headers"]["Authorization"], "Bearer AT")

    async def test_mail_scoring_and_filters(self):
        source, http, _ = self.source()
        original = http.request

        async def route(method, url, **kw):
            if "/me/mailFolders/inbox/messages" in url:
                return Response(200, {}, GRAPH_MAIL.encode())
            return await original(method, url, **kw)

        http.request = route
        summary = await source.mail(NOW - timedelta(days=7), [])
        self.assertEqual([m.subject for m in summary.items], ["Ordine urgente", "RE: verbale"])  # urgente + risposta in posta «focused»
        self.assertEqual(summary.unread, 2)  # niente lette, niente automatiche, niente vecchie

    async def test_revoked_login_asks_to_reconnect(self):
        http = FakeHttp({("POST", TOKEN_URL): (400, json.dumps({"error": "invalid_grant"}))})
        auth = sources.MicrosoftAuth(http, "cid", "common", "R", lambda t: None)
        with self.assertRaisesRegex(SourceError, "ricollega"):
            await auth.token()

    async def test_device_flow_waits_for_confirmation(self):
        answers = iter([
            (400, json.dumps({"error": "authorization_pending"})),
            (400, json.dumps({"error": "slow_down"})),
            (200, json.dumps({"access_token": "A", "refresh_token": "R1"})),
        ])
        waits = []

        class Http(FakeHttp):
            async def request(self, method, url, **kw):
                status, body = next(answers)
                return Response(status, {}, body.encode())

        async def sleep(seconds):
            waits.append(seconds)

        token = await sources.ms_device_wait(Http(), "cid", "common", {"device_code": "D", "interval": 5, "expires_in": 900}, sleep=sleep)
        self.assertEqual((token, waits), ("R1", [5, 5, 10]))  # dopo slow_down l'attesa si allunga

    async def test_declined_login(self):
        class Http(FakeHttp):
            async def request(self, *a, **k):
                return Response(400, {}, json.dumps({"error": "authorization_declined"}).encode())

        with self.assertRaisesRegex(SourceError, "rifiutato"):
            await sources.ms_device_wait(Http(), "cid", "common", {"device_code": "D", "interval": 1}, sleep=lambda s: asyncio.sleep(0))


class AccountTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path, self.key = Path(folder.name) / "accounts.json", Path(folder.name) / "k" / "master.key"

    def store(self):
        return AccountStore(self.path, self.key)

    def test_credentials_are_encrypted_and_never_exposed(self):
        store = self.store()
        item = store.upsert({"kind": "imap", "label": "Gmail", "host": "imap.gmail.com", "username": "io@gmail.com", "password": "segretissima"})
        self.assertNotIn("segretissima", self.path.read_text(encoding="utf-8"))
        self.assertEqual(self.store().get(item["id"])["password"], "segretissima")
        public = store.public()[0]
        self.assertTrue(public["has_password"])
        self.assertNotIn("segretissima", json.dumps(public))
        self.assertEqual((public["mail"], public["calendar"]), (True, False))

    def test_secret_ics_address_is_encrypted_too(self):
        self.store().upsert({"kind": "ics", "label": "Google", "url": "https://calendar.google.com/calendar/ical/x/private-TOKEN123/basic.ics"})
        self.assertNotIn("TOKEN123", self.path.read_text(encoding="utf-8"))

    def test_editing_without_retyping_the_password_keeps_it(self):
        store = self.store()
        item = store.upsert({"kind": "imap", "label": "A", "host": "h.it", "username": "u", "password": "pw"})
        store.upsert({"id": item["id"], "kind": "imap", "label": "B", "host": "h.it", "username": "u", "password": ""})
        self.assertEqual((self.store().get(item["id"])["label"], self.store().get(item["id"])["password"]), ("B", "pw"))

    def test_validation_messages(self):
        store = self.store()
        bad = [
            {"kind": "boh"},
            {"kind": "imap", "host": "h.it", "username": "u"},  # manca la password
            {"kind": "imap", "host": "h.it", "username": "u", "password": "p", "port": "abc"},
            {"kind": "ics", "url": "http://example.com/a.ics"},  # http fuori dalla rete di casa
            {"kind": "caldav", "url": "https://x.it", "username": "u"},
            {"kind": "microsoft", "client_id": "non-un-guid"},
        ]
        for data in bad:
            with self.assertRaises(AccountError, msg=data):
                store.upsert(data)
        store.upsert({"kind": "caldav", "url": "http://192.168.1.10/remote.php/dav", "username": "u", "password": "p"})  # Nextcloud in casa: http ok
        store.upsert({"kind": "ics", "url": "webcal://example.com/a.ics"})
        self.assertEqual(len(store.all()), 2)

    def test_lost_master_key_keeps_the_encrypted_credentials(self):
        item = self.store().upsert({"kind": "imap", "label": "A", "host": "h.it", "username": "u", "password": "pw"})
        sealed = json.loads(self.path.read_text())["accounts"][0]["password"]
        other = AccountStore(self.path, self.key.parent / "altra.key")
        self.assertEqual(other.get(item["id"])["password"], "")
        with self.assertRaises(AccountError):  # senza chiave la password va reinserita: non si finge che ci sia
            other.upsert({"id": item["id"], "kind": "imap", "label": "Rinominato", "host": "h.it", "username": "u", "password": ""})
        other.upsert({"kind": "ics", "url": "https://x.it/a.ics"})  # aggiungere altro non distrugge ciò che non si legge
        self.assertEqual(json.loads(self.path.read_text())["accounts"][0]["password"], sealed)
        other.upsert({"id": item["id"], "kind": "imap", "label": "Rinominato", "host": "h.it", "username": "u", "password": "nuova"})
        self.assertEqual(AccountStore(self.path, self.key.parent / "altra.key").get(item["id"])["password"], "nuova")

    def test_delete(self):
        store = self.store()
        item = store.upsert({"kind": "ics", "url": "https://x.it/a.ics"})
        self.assertTrue(store.delete(item["id"]))
        self.assertEqual(self.store().all(), [])


class ServiceTests(unittest.IsolatedAsyncioTestCase):
    def make(self, routes=None, accounts=()):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        (root / "s.json").write_text("{}", encoding="utf-8")
        settings = Settings(root / "s.json", key_path=root / "master.key")
        settings.update({"timezone": "Europe/Rome"})
        store = AccountStore(root / "a.json", root / "master.key")
        for data in accounts:
            store.upsert(data)
        self.http = FakeHttp(routes)
        return AgendaService(store, settings, http=self.http, clock=lambda tz: NOW)

    async def ask(self, service, text):
        stream = service.answer(text)
        return None if stream is None else "".join([line async for line in stream]).strip().split("\n")

    async def test_full_day_briefing_from_calendar_and_mail(self):
        ics_url = "https://example.com/work.ics"
        service = self.make({("GET", ics_url): (200, ics("Riunione produzione", 9) + ics("Chiamata", 14))},
                            [{"kind": "ics", "label": "Lavoro", "url": ics_url}, {"kind": "imap", "label": "Posta", "host": "imap.x.it", "username": "u", "password": "p"}])
        mail = MailSummary([MailItem("Marco", "Ordine urgente", NOW, True, 3)], 4)
        with mock.patch.object(sources.IMAPSource, "_fetch", return_value=mail):
            lines = await self.ask(service, "controlla la mia giornata")
        self.assertEqual(lines[0], "Oggi hai 2 impegni.")
        self.assertIn("Alle 9: Riunione produzione.", lines)
        self.assertIn("Hai una mail importante non letta.", lines)
        self.assertIn("Da Marco: Ordine urgente.", lines)

    async def test_calendar_question_does_not_touch_the_mailbox(self):
        ics_url = "https://example.com/work.ics"
        service = self.make({("GET", ics_url): (200, ics("Collaudo", 15, "20261210"))},
                            [{"kind": "ics", "label": "Lavoro", "url": ics_url}, {"kind": "imap", "label": "Posta", "host": "imap.x.it", "username": "u", "password": "p"}])
        with mock.patch.object(sources.IMAPSource, "_fetch", side_effect=AssertionError("posta letta senza motivo")):
            lines = await self.ask(service, "che devo fare domani")
        self.assertEqual(lines, ["Domani hai un impegno.", "Alle 15: Collaudo."])

    async def test_failing_account_is_reported_and_not_mistaken_for_an_empty_day(self):
        service = self.make({}, [{"kind": "ics", "label": "Lavoro", "url": "https://example.com/gone.ics"}])  # 404
        lines = await self.ask(service, "che impegni ho")
        self.assertEqual(len(lines), 1)
        self.assertTrue(lines[0].startswith("Account «Lavoro»:"))

    async def test_one_failing_account_does_not_hide_the_others(self):
        ok = "https://example.com/ok.ics"
        service = self.make({("GET", ok): (200, ics("Collaudo", 15))},
                            [{"kind": "ics", "label": "Lavoro", "url": ok}, {"kind": "ics", "label": "Rotto", "url": "https://example.com/gone.ics"}])
        lines = await self.ask(service, "che impegni ho oggi")
        self.assertIn("Alle 15: Collaudo.", lines)
        self.assertTrue(any(line.startswith("Account «Rotto»") for line in lines))

    async def test_no_accounts_explains_how_to_add_one(self):
        service = self.make()
        self.assertEqual(await self.ask(service, "che impegni ho"), [NO_CALENDAR])
        self.assertIn("posta", (await self.ask(service, "controlla le mail importanti"))[0])

    async def test_other_requests_are_left_to_the_model(self):
        self.assertIsNone(self.make().answer("raccontami una barzelletta"))

    async def test_repeated_question_is_served_from_cache(self):
        url = "https://example.com/a.ics"
        service = self.make({("GET", url): (200, ics())}, [{"kind": "ics", "label": "A", "url": url}])
        await self.ask(service, "che impegni ho")
        await self.ask(service, "che impegni ho")
        self.assertEqual(len([c for c in self.http.calls if c[0] == "GET"]), 1)

    async def test_disabled_account_is_skipped(self):
        url = "https://example.com/a.ics"
        service = self.make({("GET", url): (200, ics())}, [{"kind": "ics", "label": "A", "url": url, "enabled": False}])
        self.assertEqual(await self.ask(service, "che impegni ho"), [NO_CALENDAR])


if __name__ == "__main__":
    unittest.main()
