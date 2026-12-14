"""Tipi condivisi da tutte le fonti di posta e calendario."""

from dataclasses import dataclass, field
from datetime import datetime


class SourceError(RuntimeError):
    """Un account non risponde o rifiuta le credenziali. Il messaggio è pensato per essere letto all'utente."""


@dataclass(frozen=True)
class Event:
    title: str
    start: datetime  # sempre con fuso orario
    end: datetime
    all_day: bool = False
    location: str = ""
    source: str = ""


@dataclass(frozen=True)
class MailItem:
    sender: str
    subject: str
    received: datetime
    important: bool
    score: int = 0
    source: str = ""
    ref: str = ""  # identificativo nella casella (UID IMAP, id Graph): serve a leggerne il testo
    origin: object = field(default=None, compare=False, repr=False)  # la fonte che sa leggerlo


@dataclass(frozen=True)
class MailSummary:
    items: list  # mail importanti non lette, dalla più recente
    unread: int  # tutte le non lette recenti, esclusi newsletter e notifiche automatiche
    recent: list = field(default_factory=list)  # quelle stesse mail, per cercare per mittente o argomento
