"""Fonti di posta e calendario. La posta è in sola lettura; alcuni calendari consentono di creare eventi.

imap       posta di qualsiasi provider (Gmail con password per le app, iCloud, Fastmail, Aruba, ...)
ics        calendario da indirizzo iCal (anche l'indirizzo segreto di Google Calendar o quello pubblicato da Outlook.com)
caldav     calendari CalDAV (iCloud, Fastmail, Nextcloud, ...)
microsoft  posta e calendario Outlook/Microsoft 365 tramite Microsoft Graph (Microsoft ha chiuso IMAP con password)
"""

import asyncio
import base64
import binascii
import contextlib
import email
import imaplib
import re
import socket
import ssl
import time
import uuid
import xml.etree.ElementTree as ET
from dataclasses import replace
from datetime import date, datetime, time as clock_time, timedelta, timezone
from email.header import decode_header, make_header
from email.message import EmailMessage
from email.policy import SMTP as smtp_policy
from email.policy import default as email_policy
from email.utils import getaddresses, parseaddr, parsedate_to_datetime
from urllib.parse import quote, urlencode, urljoin

from .ical import parse_events
from .mailtext import message_text, strip_html, tidy
from .models import Event, MailItem, MailSummary, SourceError

MIN_IMPORTANT_SCORE = 2
MAX_MESSAGES = 60
BODY_BYTES = 256 * 1024  # il testo sta all'inizio: gli allegati non vengono scaricati per intero
BULK_SENDER = re.compile(r"(^|[._-])(no-?reply|do-?not-?reply|donotreply|newsletter|notifications?|mailer-daemon|bounce|alerts?|marketing|promo\w*)($|[._-])", re.I)
MONTHS_EN = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
MICROSOFT_MAIL_HOSTS = ("outlook.com", "office365.com", "hotmail.com", "live.com", "outlook.it", "hotmail.it")


def vip_list(text: str) -> list[str]:
    return [v.strip().lower() for v in re.split(r"[,;\n]", text or "") if v.strip()]


def score_mail(*, name: str, address: str, flagged=False, high=False, bulk=False, reply=False, direct=False, focused=False, vips=()) -> int:
    """Più alto = più importante. Le newsletter e le notifiche automatiche valgono sempre meno di zero."""
    if bulk or BULK_SENDER.search(address.split("@")[0]):
        return -5
    who = f"{name} {address}".lower()
    return 3 * flagged + 3 * high + 3 * any(v in who for v in vips) + reply + direct + focused


def _summary(found: list[MailItem], since: datetime) -> MailSummary:
    recent = [m for m in found if m.received >= since and m.score > -5]
    important = sorted((m for m in recent if m.important), key=lambda m: m.received, reverse=True)
    return MailSummary(important, len(recent), sorted(recent, key=lambda m: m.received, reverse=True))


# ----------------------------------------------------------------------------------------------- IMAP
def parse_fetch(data) -> list[tuple[bytes, bytes]]:
    """(metadati, intestazioni) per ogni messaggio, qualunque sia l'ordine in cui il server mette FLAGS."""
    messages: list[list] = []
    for part in data or []:
        if isinstance(part, tuple):
            messages.append([part[0], part[1], b""])
        elif isinstance(part, bytes) and messages:
            messages[-1][2] += part
    return [(meta + b" " + tail, headers) for meta, headers, tail in messages]


HEADER_FIELDS = "FROM TO SUBJECT DATE IMPORTANCE X-PRIORITY LIST-UNSUBSCRIBE PRECEDENCE AUTO-SUBMITTED IN-REPLY-TO"


def mail_from_headers(meta: bytes, raw: bytes, me: str, vips, source: str) -> MailItem:
    headers = email.message_from_bytes(raw, policy=email_policy)
    name, address = parseaddr(str(headers.get("From", "")))
    flags = re.search(rb"FLAGS \(([^)]*)\)", meta)
    flagged = bool(flags) and b"\\flagged" in flags.group(1).lower()
    auto = str(headers.get("Auto-Submitted", "no")).strip().lower() not in ("", "no")
    bulk = bool(headers.get("List-Unsubscribe")) or str(headers.get("Precedence", "")).strip().lower() in ("bulk", "list", "junk") or auto
    high = str(headers.get("Importance", "")).strip().lower() == "high" or str(headers.get("X-Priority", "")).strip()[:1] in ("1", "2")
    recipients = [a.lower() for _, a in getaddresses([str(headers.get("To", ""))])]
    score = score_mail(
        name=name, address=address, flagged=flagged, high=high, bulk=bulk, vips=vips,
        reply=bool(headers.get("In-Reply-To")), direct=bool(me) and me in recipients,
    )
    try:
        received = parsedate_to_datetime(str(headers.get("Date", "")))
        if received.tzinfo is None:
            received = received.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        received = datetime.now(timezone.utc)
    subject = " ".join(str(headers.get("Subject", "")).split()) or "(senza oggetto)"
    uid = re.search(rb"UID (\d+)", meta)
    return MailItem(
        name or address or "mittente sconosciuto", subject, received, score >= MIN_IMPORTANT_SCORE, score, source,
        uid.group(1).decode() if uid else "",
    )


class IMAPSource:
    has_mail, has_calendar = True, False

    def __init__(self, label: str, host: str, port: int, username: str, password: str, ssl_on: bool = True):
        self.label, self.host, self.port, self.username, self.password, self.ssl_on = label, host, port, username, password, ssl_on

    @contextlib.contextmanager
    def _inbox(self):
        """La posta in arrivo aperta in sola lettura, con gli errori tradotti per l'utente."""
        if self.host.lower().endswith(MICROSOFT_MAIL_HOSTS):
            raise SourceError("Microsoft non accetta più la password per IMAP: collega l'account scegliendo «Microsoft».")
        client = None
        try:
            client = (imaplib.IMAP4_SSL if self.ssl_on else imaplib.IMAP4)(self.host, self.port, timeout=15)
            try:
                client.login(self.username.strip(), self.password.replace(" ", ""))
            except imaplib.IMAP4.error as exc:
                # Gmail often returns useful codes such as AUTHENTICATIONFAILED or
                # [ALERT] Application-specific password required. Keep the server
                # diagnostic, but never include the supplied credentials.
                detail = " ".join(str(part) for part in exc.args).strip()
                if len(detail) > 240:
                    detail = detail[:237] + "..."
                hint = f"Dettaglio Gmail/IMAP: {detail}" if detail else "Il server ha rifiutato il login."
                raise SourceError(
                    f"{hint} Controlla che l'utente sia l'indirizzo Gmail completo, "
                    "che la password sia una password per le app e che IMAP sia attivo."
                ) from None
            if client.select("INBOX", readonly=True)[0] != "OK":  # sola lettura: le mail restano «non lette»
                raise SourceError("Non riesco ad aprire la posta in arrivo.")
            yield client
        except imaplib.IMAP4.error as exc:
            detail = " ".join(str(part) for part in exc.args).strip()
            if len(detail) > 240:
                detail = detail[:237] + "..."
            raise SourceError(f"Errore IMAP: {detail or 'comando rifiutato dal server.'}") from None
        except (OSError, ssl.SSLError, socket.timeout):
            raise SourceError("Il server di posta non risponde.") from None
        finally:
            if client is not None:
                try:
                    client.logout()
                except Exception:
                    pass

    def _fetch(self, since: datetime, vips) -> MailSummary:
        with self._inbox() as client:
            day = f"{since.day:02d}-{MONTHS_EN[since.month - 1]}-{since.year}"
            uids = (client.uid("SEARCH", None, "UNSEEN", "SINCE", day)[1][0] or b"").split()[-MAX_MESSAGES:]
            if not uids:
                return MailSummary([], 0)
            reply = client.uid("FETCH", b",".join(uids).decode(), f"(FLAGS BODY.PEEK[HEADER.FIELDS ({HEADER_FIELDS})])")[1]
            me = self.username.lower() if "@" in self.username else ""
            found = []
            for meta, raw in parse_fetch(reply):
                try:
                    found.append(replace(mail_from_headers(meta, raw, me, vips, self.label), origin=self))
                except Exception:  # un'intestazione illeggibile non deve nascondere le altre
                    continue
            return _summary(found, since)

    def _body(self, uid: str) -> str:
        with self._inbox() as client:
            reply = client.uid("FETCH", uid, f"(BODY.PEEK[]<0.{BODY_BYTES}>)")[1]  # PEEK: resta «non letta»
            return message_text(next((part[1] for part in reply or [] if isinstance(part, tuple)), b""))

    async def mail(self, since: datetime, vips) -> MailSummary:
        return await asyncio.to_thread(self._fetch, since, vips)

    async def body(self, ref: str) -> str:
        return await asyncio.to_thread(self._body, ref)

    async def check(self, tz) -> str:
        summary = await self.mail(datetime.now(tz) - timedelta(days=7), [])
        return f"Accesso riuscito: {summary.unread} mail non lette negli ultimi 7 giorni."


# ----------------------------------------------------------------------------------------------- ICS
class ICSSource:
    has_mail, has_calendar = False, True

    def __init__(self, http, label: str, url: str, tz):
        self.http, self.label, self.url, self.tz = http, label, url, tz

    async def events(self, start: datetime, end: datetime) -> list[Event]:
        url = re.sub(r"^webcals?://", "https://", self.url.strip(), flags=re.I)
        response = await self.http.request("GET", url, headers={"Accept": "text/calendar"})
        if response.status in (401, 403, 404, 410):
            raise SourceError("L'indirizzo del calendario non è più valido: rigeneralo e aggiornalo nelle impostazioni.")
        if response.status >= 400:
            raise SourceError(f"Il calendario ha risposto con l'errore {response.status}.")
        text = response.text
        if "BEGIN:VCALENDAR" not in text:
            raise SourceError("L'indirizzo non è un calendario iCalendar (.ics).")
        return await asyncio.to_thread(parse_events, text, start, end, self.tz, self.label)

    async def check(self, tz) -> str:
        now = datetime.now(tz)
        found = await self.events(now, now + timedelta(days=30))
        return f"Calendario letto: {len(found)} eventi nei prossimi 30 giorni."


# ----------------------------------------------------------------------------------------------- CalDAV
_PROPFIND = (
    b'<?xml version="1.0" encoding="utf-8"?><d:propfind xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav"><d:prop>'
    b"<d:resourcetype/><d:displayname/><d:current-user-principal/><c:calendar-home-set/><c:supported-calendar-component-set/>"
    b"</d:prop></d:propfind>"
)
_DAV, _CAL = "{DAV:}", "{urn:ietf:params:xml:ns:caldav}"


def parse_multistatus(body: bytes) -> list[dict]:
    try:
        root = ET.fromstring(body)
    except ET.ParseError:
        raise SourceError("Risposta CalDAV non valida.") from None
    entries = []
    for response in root.iter(f"{_DAV}response"):
        entry = {"href": (response.findtext(f"{_DAV}href") or "").strip(), "calendar": False, "components": set(), "home": None, "principal": None}
        for stat in response.findall(f"{_DAV}propstat"):
            if " 200 " not in f" {stat.findtext(f'{_DAV}status') or ''} ":
                continue
            prop = stat.find(f"{_DAV}prop")
            if prop is None:
                continue
            kind = prop.find(f"{_DAV}resourcetype")
            entry["calendar"] = entry["calendar"] or (kind is not None and kind.find(f"{_CAL}calendar") is not None)
            entry["components"] |= {c.get("name", "").upper() for c in prop.iter(f"{_CAL}comp")}
            entry["home"] = entry["home"] or (prop.findtext(f"{_CAL}calendar-home-set/{_DAV}href") or "").strip() or None
            entry["principal"] = entry["principal"] or (prop.findtext(f"{_DAV}current-user-principal/{_DAV}href") or "").strip() or None
        entries.append(entry)
    return entries


def _report(start: datetime, end: datetime) -> bytes:
    fmt = lambda d: d.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    return (
        '<?xml version="1.0" encoding="utf-8"?><c:calendar-query xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav">'
        "<d:prop><c:calendar-data/></d:prop><c:filter><c:comp-filter name=\"VCALENDAR\"><c:comp-filter name=\"VEVENT\">"
        f'<c:time-range start="{fmt(start)}" end="{fmt(end)}"/></c:comp-filter></c:comp-filter></c:filter></c:calendar-query>'
    ).encode()


class CalDAVSource:
    has_mail, has_calendar = False, True

    def __init__(self, http, label: str, url: str, username: str, password: str, tz):
        self.http, self.label, self.url, self.auth, self.tz = http, label, url.strip(), (username, password), tz
        self._calendars: list[str] | None = None

    async def _dav(self, method: str, url: str, body: bytes, depth: int):
        response = await self.http.request(
            method, url, data=body, auth=self.auth, headers={"Depth": str(depth), "Content-Type": "application/xml; charset=utf-8"}
        )
        if response.status == 401:
            raise SourceError("Il server CalDAV ha rifiutato utente o password (per iCloud serve una password specifica per le app).")
        if response.status >= 400:
            raise SourceError(f"Il server CalDAV ha risposto con l'errore {response.status}.")
        return response

    async def calendars(self) -> list[str]:
        if self._calendars is not None:
            return self._calendars
        first = (parse_multistatus((await self._dav("PROPFIND", self.url, _PROPFIND, 0)).body) or [{}])[0]
        if first.get("calendar"):
            found = [self.url]
        else:
            home = first.get("home")
            if not home and first.get("principal"):
                principal = urljoin(self.url, first["principal"])
                home = ((parse_multistatus((await self._dav("PROPFIND", principal, _PROPFIND, 0)).body) or [{}])[0]).get("home")
            if not home:
                raise SourceError("A questo indirizzo CalDAV non trovo i calendari.")
            home_url = urljoin(self.url, home)
            listing = parse_multistatus((await self._dav("PROPFIND", home_url, _PROPFIND, 1)).body)
            found = [urljoin(home_url, e["href"]) for e in listing if e["calendar"] and (not e["components"] or "VEVENT" in e["components"])]
        self._calendars = found
        return found

    async def events(self, start: datetime, end: datetime) -> list[Event]:
        found: dict[tuple, Event] = {}
        for url in await self.calendars():
            body = (await self._dav("REPORT", url, _report(start, end), 1)).body
            try:
                root = ET.fromstring(body)
            except ET.ParseError:
                raise SourceError("Risposta CalDAV non valida.") from None
            for data in root.iter(f"{_CAL}calendar-data"):
                if data.text:
                    for event in await asyncio.to_thread(parse_events, data.text, start, end, self.tz, self.label):
                        found[(event.title, event.start, event.end)] = event
        return sorted(found.values(), key=lambda e: (e.start, e.title))

    async def create_event(self, event: Event) -> str:
        """Inserisce un evento nel primo calendario CalDAV che accetta VEVENT."""
        calendars = await self.calendars()
        if not calendars:
            raise SourceError("Non trovo un calendario CalDAV scrivibile.")
        def esc(value):
            return str(value).replace("\\", "\\\\").replace(";", r"\;").replace(",", r"\,").replace("\n", r"\n")
        uid = f"{uuid.uuid4()}@jarvis.local"
        start = event.start.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        end = event.end.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//JARVIS//Calendar Event//IT", "BEGIN:VEVENT",
                 f"UID:{uid}", f"DTSTAMP:{stamp}", f"DTSTART:{start}", f"DTEND:{end}", f"SUMMARY:{esc(event.title)}"]
        if event.location:
            lines.append(f"LOCATION:{esc(event.location)}")
        lines += ["END:VEVENT", "END:VCALENDAR", ""]
        body = "\r\n".join(lines).encode("utf-8")
        url = urljoin(calendars[0].rstrip("/") + "/", f"{uid}.ics")
        response = await self.http.request("PUT", url, data=body, auth=self.auth,
            headers={"Content-Type": "text/calendar; charset=utf-8", "If-None-Match": "*"})
        if response.status == 401:
            raise SourceError("Il server CalDAV ha rifiutato utente o password.")
        if response.status not in (201, 204):
            raise SourceError(f"Il server CalDAV non ha creato l'evento (HTTP {response.status}).")
        return self.label

    async def check(self, tz) -> str:
        now = datetime.now(tz)
        count = len(await self.events(now, now + timedelta(days=7)))
        return f"Collegato: {len(await self.calendars())} calendari, {count} eventi nei prossimi 7 giorni."


# ------------------------------------------------------------------------------------------------ Google Calendar
GOOGLE_API = "https://www.googleapis.com/calendar/v3"
GMAIL_API = "https://gmail.googleapis.com/gmail/v1"
GOOGLE_TOKEN = "https://oauth2.googleapis.com/token"
GOOGLE_SCOPES = (
    "https://www.googleapis.com/auth/calendar.events",
    "https://www.googleapis.com/auth/calendar.calendarlist.readonly",
    "https://www.googleapis.com/auth/gmail.readonly",
    "https://www.googleapis.com/auth/gmail.send",
)


GOOGLE_RETRY_STATUSES = {429, 500, 502, 503, 504}
GOOGLE_RETRY_DELAYS = (0.6, 1.8)  # secondi: due tentativi in più, poi si riferisce l'errore
_google_sleep = asyncio.sleep  # sostituibile nei test


def _rate_limited(response) -> bool:
    """Google segnala i limiti di frequenza anche con 403 (rateLimitExceeded, userRateLimitExceeded)."""
    return response.status == 403 and any(word in response.text for word in ("rateLimitExceeded", "userRateLimitExceeded", "quotaExceeded"))


async def _google_request(http, method: str, url: str, headers: dict):
    """GET con pochi tentativi se Google chiede di rallentare. Mai per gli invii: una ripetizione manderebbe due volte."""
    for attempt in range(len(GOOGLE_RETRY_DELAYS) + 1):
        response = await http.request(method, url, headers=headers)
        if (response.status not in GOOGLE_RETRY_STATUSES and not _rate_limited(response)) or attempt == len(GOOGLE_RETRY_DELAYS):
            return response
        delay = GOOGLE_RETRY_DELAYS[attempt]
        wait = next((str(v) for k, v in response.headers.items() if str(k).lower() == "retry-after"), "")
        if wait.isdigit():
            delay = min(max(delay, int(wait)), 5)
        await _google_sleep(delay)


def _payload_text(payload: dict) -> str:
    """Il testo leggibile di un messaggio Gmail in formato «full»: le parti di testo, mai gli allegati."""
    plain, html = [], []

    def walk(part: dict):
        mime = str(part.get("mimeType", "")).lower()
        data = (part.get("body") or {}).get("data")
        if mime.startswith("multipart/") or part.get("parts"):
            for child in part.get("parts") or []:
                walk(child)
        elif data and not part.get("filename") and mime in ("text/plain", "text/html"):
            charset = "utf-8"
            for header in part.get("headers") or []:
                if str(header.get("name", "")).lower() == "content-type":
                    found = re.search(r"charset=\"?([\w-]+)", str(header.get("value", "")))
                    charset = found.group(1) if found else charset
            try:
                raw = base64.urlsafe_b64decode(data + "=" * (-len(data) % 4))
                (plain if mime == "text/plain" else html).append(raw.decode(charset, "replace"))
            except (ValueError, binascii.Error, LookupError):
                pass

    walk(payload or {})
    return tidy("\n".join(plain) if plain else strip_html("\n".join(html)))


def _google_json(response) -> dict:
    try:
        body = response.json()
        return body if isinstance(body, dict) else {}
    except ValueError:
        return {}


class GoogleAuth:
    def __init__(self, http, client_id: str, client_secret: str, refresh_token: str, save_token):
        self.http, self.client_id, self.client_secret = http, client_id, client_secret
        self.refresh_token, self._save = refresh_token, save_token
        self._access, self._expires, self._lock = "", 0.0, asyncio.Lock()

    async def token(self) -> str:
        async with self._lock:
            if self._access and time.monotonic() < self._expires - 60:
                return self._access
            if not self.refresh_token:
                raise SourceError("L'account Google non è ancora collegato: premi «Collega» nelle impostazioni.")
            response = await self.http.request("POST", GOOGLE_TOKEN, data={
                "client_id": self.client_id, "client_secret": self.client_secret,
                "refresh_token": self.refresh_token, "grant_type": "refresh_token",
            })
            body = _google_json(response)
            if "access_token" not in body:
                if body.get("error") in ("invalid_grant", "unauthorized_client"):
                    raise SourceError("L'accesso Google è scaduto o è stato revocato: premi «Ricollega» nelle impostazioni.")
                detail = str(body.get("error_description") or body.get("error") or "")
                raise SourceError(f"Google non ha rinnovato l'accesso{': ' + detail[:140] if detail else '.'}")
            self._access = body["access_token"]
            self._expires = time.monotonic() + int(body.get("expires_in", 3600))
            if body.get("refresh_token") and body["refresh_token"] != self.refresh_token:
                self.refresh_token = body["refresh_token"]
                self._save(self.refresh_token)
            return self._access


class GoogleSource:
    has_mail, has_calendar = True, True

    def __init__(self, http, label: str, auth: GoogleAuth, tz):
        self.http, self.label, self.auth, self.tz = http, label, auth, tz
        self._calendar_cache: list[dict] | None = None
        self._calendar_cache_until = 0.0

    async def _get(self, path: str, params: dict) -> dict:
        token = await self.auth.token()
        url = f"{GOOGLE_API}{path}?{urlencode(params, quote_via=quote, safe='$,/:')}"
        response = await _google_request(self.http, "GET", url, {"Authorization": f"Bearer {token}"})
        if response.status in (401, 403):
            raise SourceError("Google ha rifiutato la richiesta: controlla che Google Calendar API sia attiva e ricollega l'account.")
        if response.status == 429 or _rate_limited(response):
            raise SourceError("Google Calendar chiede di rallentare: riprova fra poco.")
        if response.status >= 400:
            raise SourceError(f"Google Calendar ha risposto con l'errore {response.status}.")
        return _google_json(response)

    async def _gmail_get(self, path: str, params: dict) -> dict:
        token = await self.auth.token()
        url = f"{GMAIL_API}{path}?{urlencode(params, doseq=True, quote_via=quote, safe='$,/:')}"
        response = await _google_request(self.http, "GET", url, {"Authorization": f"Bearer {token}"})
        if response.status == 429 or _rate_limited(response):
            raise SourceError("Gmail chiede di rallentare: riprova fra poco.")
        if response.status in (401, 403):
            raise SourceError("Google ha rifiutato l'accesso a Gmail: verifica Gmail API e gli ambiti gmail.readonly/gmail.send, poi premi «Ricollega».")
        if response.status >= 400:
            raise SourceError(f"Gmail ha risposto con l'errore {response.status}.")
        return _google_json(response)

    @staticmethod
    def _mail_headers(data: dict) -> dict[str, str]:
        found = {}
        for item in (data.get("payload") or {}).get("headers", []):
            name = str(item.get("name", "")).lower()
            if name:
                try:
                    found[name] = str(make_header(decode_header(str(item.get("value", "")))))
                except (LookupError, UnicodeError, ValueError):
                    found[name] = str(item.get("value", ""))
        return found

    async def mail(self, since: datetime, vips) -> MailSummary:
        # Gmail search runs server-side; only unread Inbox messages in the requested date range are fetched.
        query = f"in:inbox is:unread after:{(since - timedelta(days=1)).strftime('%Y/%m/%d')}"
        listing = await self._gmail_get("/users/me/messages", {"q": query, "maxResults": MAX_MESSAGES, "fields": "messages/id"})
        refs = [row.get("id") for row in listing.get("messages", []) if row.get("id")]
        limit = asyncio.Semaphore(8)

        async def metadata(ref):
            async with limit:
                data = await self._gmail_get(f"/users/me/messages/{quote(ref, safe='')}", {
                    "format": "metadata",
                    "metadataHeaders": ["From", "To", "Subject", "Date", "Importance", "X-Priority", "List-Unsubscribe", "Precedence", "Auto-Submitted", "In-Reply-To"],
                    "fields": "id,internalDate,labelIds,payload/headers",
                })
            headers = self._mail_headers(data)
            name, address = parseaddr(headers.get("from", ""))
            subject = " ".join((headers.get("subject") or "").split()) or "(senza oggetto)"
            labels = set(data.get("labelIds") or [])
            high = "IMPORTANT" in labels or headers.get("importance", "").lower() == "high" or headers.get("x-priority", "")[:1] in ("1", "2")
            bulk = bool(headers.get("list-unsubscribe")) or headers.get("precedence", "").lower() in ("bulk", "list", "junk") or headers.get("auto-submitted", "no").lower() not in ("", "no")
            score = score_mail(
                name=name, address=address, flagged="STARRED" in labels, high=high, bulk=bulk,
                reply=bool(headers.get("in-reply-to")), vips=vips,
            )
            try:
                received = datetime.fromtimestamp(int(data.get("internalDate", "0")) / 1000, timezone.utc)
            except (TypeError, ValueError, OSError):
                try:
                    received = parsedate_to_datetime(headers.get("date", ""))
                    if received.tzinfo is None:
                        received = received.replace(tzinfo=timezone.utc)
                except (TypeError, ValueError, OverflowError):
                    received = datetime.now(timezone.utc)
            return MailItem(name or address or "mittente sconosciuto", subject, received,
                            score >= MIN_IMPORTANT_SCORE, score, self.label, ref, self)

        results = await asyncio.gather(*(metadata(ref) for ref in refs), return_exceptions=True)
        found = []
        for result in results:
            if isinstance(result, BaseException):
                # The user may delete a message between list and metadata retrieval; skip that race only.
                if isinstance(result, SourceError) and "404" in str(result):
                    continue
                raise result
            found.append(result)
        return _summary(found, since)

    async def body(self, ref: str) -> str:
        # «full» e non «raw»: con raw si scaricava l'intero messaggio, allegati compresi (fino a 25 MB, oltre il limite di lettura).
        data = await self._gmail_get(f"/users/me/messages/{quote(ref, safe='')}", {"format": "full"})
        return _payload_text(data.get("payload") or {}) or "(testo non leggibile)"

    async def send_mail(self, to: str, subject: str, body: str, cc: str = "") -> str:
        message = EmailMessage()
        message["To"] = to
        if cc:
            message["Cc"] = cc
        message["Subject"] = subject
        message.set_content(body)
        raw = base64.urlsafe_b64encode(message.as_bytes(policy=smtp_policy)).decode("ascii").rstrip("=")
        token = await self.auth.token()
        response = await self.http.request(
            "POST", f"{GMAIL_API}/users/me/messages/send", json_body={"raw": raw},
            headers={"Authorization": f"Bearer {token}"},
        )
        if response.status in (401, 403):
            raise SourceError("Google ha rifiutato l'invio Gmail: verifica l'ambito gmail.send e premi «Ricollega».")
        if response.status >= 400:
            raise SourceError(f"Gmail non ha inviato il messaggio (HTTP {response.status}).")
        return self.label

    async def calendars(self) -> list[dict]:
        if self._calendar_cache is not None and time.monotonic() < self._calendar_cache_until:
            return list(self._calendar_cache)
        found, page = [], None
        while True:
            params = {"maxResults": 250}
            if page:
                params["pageToken"] = page
            data = await self._get("/users/me/calendarList", params)
            # Come in Google Calendar: i calendari deselezionati (festività, compleanni nascosti…) non compaiono nei riepiloghi.
            found.extend(item for item in data.get("items", [])
                         if item.get("accessRole") in ("owner", "writer", "reader") and (item.get("selected") or item.get("primary")))
            page = data.get("nextPageToken")
            if not page:
                self._calendar_cache = found
                self._calendar_cache_until = time.monotonic() + 300
                return list(found)

    async def _calendar_events(self, calendar: dict, start: datetime, end: datetime) -> list[Event]:
        calendar_id = quote(calendar.get("id", ""), safe="")
        if not calendar_id:
            return []
        found, page = [], None
        while True:
            params = {
                "timeMin": start.astimezone(timezone.utc).isoformat().replace("+00:00", "Z"),
                "timeMax": end.astimezone(timezone.utc).isoformat().replace("+00:00", "Z"),
                "singleEvents": "true", "orderBy": "startTime", "maxResults": 250,
                "fields": "items(status,summary,location,start,end,eventType),nextPageToken",
            }
            if page:
                params["pageToken"] = page
            data = await self._get(f"/calendars/{calendar_id}/events", params)
            for item in data.get("items", []):
                if item.get("status") == "cancelled" or item.get("eventType") == "workingLocation":
                    continue  # «Ufficio» / «Da casa» di Google non è un impegno
                first, last = item.get("start", {}), item.get("end", {})
                all_day = "date" in first
                if all_day:
                    first_at = datetime.combine(date.fromisoformat(first["date"]), clock_time.min, self.tz)
                    last_at = datetime.combine(date.fromisoformat(last["date"]), clock_time.min, self.tz)
                else:
                    first_at = datetime.fromisoformat(first["dateTime"].replace("Z", "+00:00")).astimezone(self.tz)
                    last_at = datetime.fromisoformat(last["dateTime"].replace("Z", "+00:00")).astimezone(self.tz)
                found.append(Event(item.get("summary") or "(senza titolo)", first_at, last_at, all_day,
                                   (item.get("location") or "")[:200], self.label))
            page = data.get("nextPageToken")
            if not page:
                return found

    async def events(self, start: datetime, end: datetime) -> list[Event]:
        calendars = await self.calendars()
        limit = asyncio.Semaphore(8)

        async def read(calendar):
            async with limit:
                return await self._calendar_events(calendar, start, end)

        groups = await asyncio.gather(*(read(calendar) for calendar in calendars))
        found = [event for group in groups for event in group]
        return sorted(found, key=lambda event: (event.start, event.title))

    async def create_event(self, event: Event) -> str:
        token = await self.auth.token()
        body = {
            "summary": event.title,
            "start": {"dateTime": event.start.isoformat()},
            "end": {"dateTime": event.end.isoformat()},
        }
        if event.location:
            body["location"] = event.location
        response = await self.http.request(
            "POST", f"{GOOGLE_API}/calendars/primary/events", json_body=body,
            headers={"Authorization": f"Bearer {token}"},
        )
        if response.status in (401, 403):
            raise SourceError("Google ha rifiutato la creazione: ricollega l'account e accetta l'accesso al calendario.")
        if response.status >= 400:
            raise SourceError(f"Google Calendar non ha creato l'evento (HTTP {response.status}).")
        return self.label

    async def check(self, tz) -> str:
        now = datetime.now(tz)
        calendars = await self.calendars()
        count = len(await self.events(now, now + timedelta(days=7)))
        profile = await self._gmail_get("/users/me/profile", {})
        address = str(profile.get("emailAddress") or "Gmail")
        return f"Collegato: {len(calendars)} calendari, {count} eventi nei prossimi 7 giorni e Gmail attivo per {address}."


# ----------------------------------------------------------------------------------------------- Microsoft Graph
AUTHORITY = "https://login.microsoftonline.com"
GRAPH = "https://graph.microsoft.com/v1.0"
MS_SCOPE = "offline_access Mail.Read Calendars.ReadWrite"
DEVICE_GRANT = "urn:ietf:params:oauth:grant-type:device_code"
_REPLY_PREFIX = re.compile(r"^(re|r|rif|i|aw)\s*:", re.I)


def _ms_json(response) -> dict:
    try:
        body = response.json()
        return body if isinstance(body, dict) else {}
    except ValueError:
        return {}


def _ms_reason(body: dict, fallback: str) -> str:
    detail = str(body.get("error_description") or body.get("error") or "").split("\r")[0].split("\n")[0]
    return f"{fallback}: {detail[:160]}" if detail else fallback


async def ms_device_start(http, client_id: str, tenant: str) -> dict:
    response = await http.request("POST", f"{AUTHORITY}/{tenant}/oauth2/v2.0/devicecode", data={"client_id": client_id, "scope": MS_SCOPE})
    body = _ms_json(response)
    if response.status >= 400 or "device_code" not in body:
        raise SourceError(_ms_reason(body, "Microsoft ha rifiutato la richiesta di collegamento (controlla l'ID applicazione)"))
    return body


async def ms_device_wait(http, client_id: str, tenant: str, flow: dict, sleep=asyncio.sleep) -> str:
    """Attende che l'utente confermi su microsoft.com/devicelogin; restituisce il refresh token."""
    interval, deadline = int(flow.get("interval", 5)), time.monotonic() + int(flow.get("expires_in", 900))
    while time.monotonic() < deadline:
        await sleep(interval)
        response = await http.request(
            "POST", f"{AUTHORITY}/{tenant}/oauth2/v2.0/token",
            data={"grant_type": DEVICE_GRANT, "client_id": client_id, "device_code": flow["device_code"]},
        )
        body = _ms_json(response)
        if body.get("refresh_token"):
            return body["refresh_token"]
        error = body.get("error")
        if error == "authorization_pending":
            continue
        if error == "slow_down":
            interval += 5
            continue
        if error == "authorization_declined":
            raise SourceError("Hai rifiutato l'accesso su Microsoft.")
        raise SourceError(_ms_reason(body, "Collegamento Microsoft non riuscito"))
    raise SourceError("Tempo scaduto: l'accesso su Microsoft non è stato confermato.")


class MicrosoftAuth:
    def __init__(self, http, client_id: str, tenant: str, refresh_token: str, save_token):
        self.http, self.client_id, self.tenant, self.refresh_token, self._save = http, client_id, tenant, refresh_token, save_token
        self._access, self._expires, self._lock = "", 0.0, asyncio.Lock()

    async def token(self) -> str:
        async with self._lock:
            if self._access and time.monotonic() < self._expires - 60:
                return self._access
            if not self.refresh_token:
                raise SourceError("Account Microsoft non ancora collegato: premi «Collega» nelle impostazioni.")
            response = await self.http.request(
                "POST", f"{AUTHORITY}/{self.tenant}/oauth2/v2.0/token",
                data={"grant_type": "refresh_token", "client_id": self.client_id, "refresh_token": self.refresh_token, "scope": MS_SCOPE},
            )
            body = _ms_json(response)
            if "access_token" not in body:
                if body.get("error") in ("invalid_grant", "interaction_required"):
                    raise SourceError("L'accesso Microsoft è scaduto o è stato revocato: ricollega l'account dalle impostazioni.")
                raise SourceError(_ms_reason(body, "Accesso Microsoft non riuscito"))
            self._access, self._expires = body["access_token"], time.monotonic() + int(body.get("expires_in", 3600))
            if body.get("refresh_token") and body["refresh_token"] != self.refresh_token:
                self.refresh_token = body["refresh_token"]  # il refresh token ruota: va conservato quello nuovo
                self._save(self.refresh_token)
            return self._access


def _graph_time(text: str) -> datetime:
    text = re.sub(r"(\.\d{6})\d+", r"\1", text.rstrip("Z"))
    return datetime.fromisoformat(text).replace(tzinfo=timezone.utc)


class GraphSource:
    has_mail, has_calendar = True, True

    def __init__(self, http, label: str, auth: MicrosoftAuth, tz):
        self.http, self.label, self.auth, self.tz = http, label, auth, tz

    async def _get(self, path: str, params: dict, prefer: str = 'outlook.timezone="UTC"') -> dict:
        token = await self.auth.token()
        url = f"{GRAPH}{path}?{urlencode(params, quote_via=quote, safe='$,/:')}"
        response = await self.http.request("GET", url, headers={"Authorization": f"Bearer {token}", "Prefer": prefer})
        if response.status in (401, 403):
            raise SourceError("Microsoft ha rifiutato la richiesta: mancano i permessi (Mail.Read, Calendars.ReadWrite) o l'accesso è scaduto.")
        if response.status >= 400:
            raise SourceError(f"Microsoft ha risposto con l'errore {response.status}.")
        return _ms_json(response)

    async def events(self, start: datetime, end: datetime) -> list[Event]:
        iso = lambda d: d.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        data = await self._get("/me/calendarView", {
            "startDateTime": iso(start), "endDateTime": iso(end), "$top": "100", "$orderby": "start/dateTime",
            "$select": "subject,start,end,isAllDay,isCancelled,location",
        })
        found = []
        for item in data.get("value", []):
            if item.get("isCancelled"):
                continue
            first, last = _graph_time(item["start"]["dateTime"]).astimezone(self.tz), _graph_time(item["end"]["dateTime"]).astimezone(self.tz)
            found.append(Event(item.get("subject") or "(senza titolo)", first, last, bool(item.get("isAllDay")), (item.get("location") or {}).get("displayName") or "", self.label))
        return sorted(found, key=lambda e: (e.start, e.title))

    async def create_event(self, event: Event) -> str:
        token = await self.auth.token()
        body = {"subject": event.title,
                "start": {"dateTime": event.start.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S"), "timeZone": "UTC"},
                "end": {"dateTime": event.end.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S"), "timeZone": "UTC"}}
        if event.location:
            body["location"] = {"displayName": event.location}
        response = await self.http.request("POST", f"{GRAPH}/me/events", json_body=body,
            headers={"Authorization": f"Bearer {token}"})
        if response.status in (401, 403):
            raise SourceError("Microsoft ha rifiutato la creazione: ricollega l'account e accetta Calendars.ReadWrite.")
        if response.status >= 400:
            raise SourceError(f"Microsoft non ha creato l'evento (HTTP {response.status}).")
        return self.label

    async def mail(self, since: datetime, vips) -> MailSummary:
        data = await self._get("/me/mailFolders/inbox/messages", {
            "$top": "50", "$orderby": "receivedDateTime desc",
            "$select": "subject,from,receivedDateTime,isRead,importance,flag,inferenceClassification",
        })
        found = []
        for item in data.get("value", []):
            if item.get("isRead"):
                continue
            sender = (item.get("from") or {}).get("emailAddress") or {}
            name, address = sender.get("name") or "", sender.get("address") or ""
            subject = item.get("subject") or "(senza oggetto)"
            score = score_mail(
                name=name, address=address, vips=vips, high=item.get("importance") == "high",
                flagged=(item.get("flag") or {}).get("flagStatus") == "flagged",
                focused=item.get("inferenceClassification") == "focused", reply=bool(_REPLY_PREFIX.match(subject)),
            )
            found.append(MailItem(
                name or address or "mittente sconosciuto", " ".join(subject.split()), _graph_time(item["receivedDateTime"]),
                score >= MIN_IMPORTANT_SCORE, score, self.label, item.get("id") or "", self,
            ))
        return _summary(found, since)

    async def body(self, ref: str) -> str:
        data = await self._get(f"/me/messages/{quote(ref, safe='')}", {"$select": "body"}, 'outlook.body-content-type="text"')
        return tidy((data.get("body") or {}).get("content") or "")

    async def check(self, tz) -> str:
        now = datetime.now(tz)
        events = await self.events(now, now + timedelta(days=7))
        summary = await self.mail(now - timedelta(days=7), [])
        return f"Collegato: {len(events)} eventi nei prossimi 7 giorni, {summary.unread} mail non lette."
