"""Coordina gli account: legge calendari e posta in parallelo e prepara la risposta parlata."""

import asyncio
import time
from datetime import datetime, time as clock_time, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from dateutil import tz as dateutil_tz

from .accounts import KINDS
from .briefing import render_calendar, render_mail
from .http import Http
from .intent import detect
from .models import MailSummary, SourceError
from .sources import (
    CalDAVSource, GoogleAuth, GoogleSource, GraphSource, ICSSource, IMAPSource, MicrosoftAuth,
    ms_device_start, ms_device_wait, vip_list,
)

SOURCE_TIMEOUT_S = 25
CACHE_S = 45  # una domanda di seguito («e domani?») non rifà tutte le connessioni
NO_CALENDAR = "Non ho nessun calendario collegato: puoi aggiungerlo dalle impostazioni, sezione Posta e calendario."
NO_MAIL = "Non ho nessun account di posta collegato: puoi aggiungerlo dalle impostazioni, sezione Posta e calendario."
FAILED = "Non sono riuscito a controllare agenda e posta. Riprova tra poco."


class AgendaService:
    def __init__(self, accounts, settings, http=None, clock=None):
        self.accounts, self.settings, self.http = accounts, settings, http or Http()
        self.clock = clock or (lambda tz: datetime.now(tz))
        self._sources: dict[str, tuple[tuple, object]] = {}
        self._memo: dict[tuple, tuple[float, object]] = {}

    # ------------------------------------------------------------------ fonti
    def tz(self):
        name = self.settings["timezone"]
        if name:
            try:
                return ZoneInfo(name)
            except (ZoneInfoNotFoundError, ValueError, OSError):
                pass
        # Non datetime.now().astimezone(): darebbe lo scarto di oggi a tutte le date, sbagliando di un'ora oltre il cambio
        # d'ora legale. Su Windows tzwinlocal regge anche le date prima del 1970 (ricorrenze vecchie come i compleanni).
        return (getattr(dateutil_tz, "tzwinlocal", None) or dateutil_tz.tzlocal)()

    def now(self) -> datetime:
        return self.clock(self.tz())

    def _build(self, account: dict):
        tz = self.tz()
        signature = tuple(sorted((k, str(v)) for k, v in account.items())) + (str(tz),)
        cached = self._sources.get(account["id"])
        if cached and cached[0] == signature:
            return cached[1]
        kind, label = account["kind"], account["label"]
        if kind == "imap":
            source = IMAPSource(label, account["host"], int(account["port"]), account["username"], account["password"], bool(account.get("ssl", True)))
        elif kind == "ics":
            source = ICSSource(self.http, label, account["url"], tz)
        elif kind == "caldav":
            source = CalDAVSource(self.http, label, account["url"], account["username"], account["password"], tz)
        elif kind == "microsoft":
            save = lambda token, account_id=account["id"]: self.accounts.set_secret(account_id, "refresh_token", token)
            source = GraphSource(self.http, label, MicrosoftAuth(self.http, account["client_id"], account["tenant"], account.get("refresh_token", ""), save), tz)
        else:
            save = lambda token, account_id=account["id"]: self.accounts.set_secret(account_id, "refresh_token", token)
            auth = GoogleAuth(self.http, account["client_id"], account["client_secret"], account.get("refresh_token", ""), save)
            source = GoogleSource(self.http, label, auth, tz)
        self._sources[account["id"]] = (signature, source)
        return source

    def sources(self, capability: str) -> list:
        index = 3 if capability == "calendar" else 2
        return [self._build(a) for a in self.accounts.all() if a.get("enabled", True) and KINDS[a["kind"]][index]]

    def summary(self) -> dict:
        return {"calendars": len(self.sources("calendar")), "mail": len(self.sources("mail"))}

    async def close(self):
        close = getattr(self.http, "close", None)
        if close:
            await close()

    def writable_calendars(self) -> list:
        """CalDAV, Google Calendar OAuth e Microsoft Graph supportano la creazione di eventi."""
        return [source for source in self.sources("calendar") if callable(getattr(source, "create_event", None))]

    def writable_mail(self) -> list:
        """Restituisce le fonti che possono inviare messaggi, senza testare la rete."""
        return [source for source in self.sources("mail") if callable(getattr(source, "send_mail", None))]

    async def send_mail(self, to: str, subject: str, body: str, cc: str = "") -> str:
        sources = self.writable_mail()
        if not sources:
            raise SourceError("Non c'è un account collegato con permesso di invio. Collega Google OAuth con l'ambito gmail.send.")
        label = await asyncio.wait_for(sources[0].send_mail(to, subject, body, cc), SOURCE_TIMEOUT_S)
        self._memo.clear()
        return label

    async def create_event(self, event):
        sources = self.writable_calendars()
        if not sources:
            raise SourceError("Non c'è un calendario scrivibile collegato. Gli indirizzi iCal sono in sola lettura; collega CalDAV, Google OAuth o Microsoft.")
        source = sources[0]
        label = await asyncio.wait_for(source.create_event(event), SOURCE_TIMEOUT_S)
        self._memo.clear()
        return label

    async def _cached(self, key: tuple, factory):
        hit = self._memo.get(key)
        if hit and time.monotonic() - hit[0] < CACHE_S:
            return hit[1]
        value = await factory()
        self._memo[key] = (time.monotonic(), value)
        for old in sorted(self._memo, key=lambda k: self._memo[k][0])[:-64]:
            del self._memo[old]
        return value

    @staticmethod
    async def _gather(sources: list, call) -> list[tuple]:
        async def one(source):
            try:
                return source, await asyncio.wait_for(call(source), SOURCE_TIMEOUT_S), None
            except SourceError as exc:
                return source, None, str(exc)
            except asyncio.TimeoutError:
                return source, None, "non risponde."
            except Exception as exc:  # una fonte guasta non deve fermare le altre
                print(f"[agenda] {source.label}: {exc!r}")
                return source, None, f"errore imprevisto ({type(exc).__name__})."

        return list(await asyncio.gather(*(one(s) for s in sources)))

    # ------------------------------------------------------------------ dati
    async def calendar(self, start: datetime, end: datetime):
        events, errors = [], []
        sources = self.sources("calendar")
        for source, found, error in await self._gather(sources, lambda s: self._cached(("cal", id(s), start, end), lambda: s.events(start, end))):
            if error:
                errors.append((source.label, error))
            else:
                events += found
        events.sort(key=lambda e: (e.start, e.title))
        return events, errors, len(sources)

    async def mail(self, now: datetime):
        since, vips = now - timedelta(days=self.settings["mail_days"]), tuple(vip_list(self.settings["mail_vip"]))
        items, recent, unread, errors = [], [], 0, []
        sources = self.sources("mail")
        results = await self._gather(sources, lambda s: self._cached(("mail", id(s), since.date(), vips), lambda: s.mail(since, vips)))
        for source, summary, error in results:
            if error:
                errors.append((source.label, error))
            else:
                items += summary.items
                recent += summary.recent
                unread += summary.unread
        items.sort(key=lambda m: m.received, reverse=True)
        recent.sort(key=lambda m: m.received, reverse=True)
        return MailSummary(items, unread, recent), errors, len(sources)

    # ------------------------------------------------------------------ risposta
    async def _lines(self, intent) -> list[str]:
        tz = self.tz()
        now = self.clock(tz)
        lines, problems = [], []
        if intent.kind != "mail":
            if intent.kind == "next":
                start, end = now, now + timedelta(days=14)
            else:
                start = datetime.combine(intent.start, clock_time.min, tzinfo=tz)
                end = datetime.combine(intent.end + timedelta(days=1), clock_time.min, tzinfo=tz)
            events, errors, count = await self.calendar(start, end)
            problems += errors
            if not count:
                lines.append(NO_CALENDAR)
            elif len(errors) < count:  # se tutti i calendari hanno fallito, «nessun impegno» sarebbe falso
                lines += render_calendar(intent, events, now)
        if intent.kind == "mail" or intent.with_mail:
            summary, errors, count = await self.mail(now)
            problems += errors
            if not count:
                if intent.kind == "mail":
                    lines.append(NO_MAIL)
            elif len(errors) < count:
                lines += render_mail(summary.items, summary.unread)
        lines += [f"Account «{label}»: {reason}" for label, reason in problems]
        return lines

    def answer(self, text: str):
        """Flusso di testo per la risposta, o None se la richiesta non riguarda agenda e posta."""
        intent = detect(text, self.clock(self.tz()).date())
        return None if intent is None else self._stream(intent)

    async def _stream(self, intent):
        try:
            lines = await self._lines(intent)
        except Exception as exc:
            print(f"[agenda] {exc!r}")
            lines = [FAILED]
        for line in lines:
            yield line + "\n"

    # ------------------------------------------------------------------ account
    async def check(self, account_id: str) -> str:
        account = self.accounts.get(account_id)
        if account is None:
            raise SourceError("Account non trovato.")
        self._sources.pop(account_id, None)
        return await self._build(account).check(self.tz())

    async def ms_start(self, account_id: str) -> dict:
        account = self.accounts.get(account_id)
        if account is None or account["kind"] != "microsoft":
            raise SourceError("Account Microsoft non trovato.")
        return await ms_device_start(self.http, account["client_id"], account["tenant"])

    async def ms_finish(self, account_id: str, flow: dict):
        account = self.accounts.get(account_id)
        if account is None:
            raise SourceError("Account non trovato.")
        token = await ms_device_wait(self.http, account["client_id"], account["tenant"], flow)
        self.accounts.set_secret(account_id, "refresh_token", token)
        self._sources.pop(account_id, None)

    async def google_finish(self, account_id: str):
        account = self.accounts.get(account_id)
        if account is None or account["kind"] != "google":
            raise SourceError("Account Google Calendar non trovato.")
        from .google_oauth import google_desktop_authorize
        token = await asyncio.to_thread(google_desktop_authorize, account["client_id"], account["client_secret"])
        if not token:
            raise SourceError("Google non ha restituito un refresh token. Riprova e accetta tutte le autorizzazioni richieste.")
        self.accounts.set_secret(account_id, "refresh_token", token)
        self._sources.pop(account_id, None)
