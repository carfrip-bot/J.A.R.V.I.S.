"""Riconoscimento delle richieste su agenda e posta, in italiano, senza passare dal modello.

Serve a rispondere subito, anche offline, e a non mandare a un servizio esterno ciò che sta in calendario e posta.
Le frasi ambigue ("che devo fare") valgono solo se c'è un giorno ("che devo fare domani"), così una domanda
qualsiasi non viene scambiata per una richiesta di agenda.
"""

import re
import unicodedata
from dataclasses import dataclass
from datetime import date, timedelta

MAX_WORDS = 30
WEEKDAYS = {"lunedi": 0, "martedi": 1, "mercoledi": 2, "giovedi": 3, "venerdi": 4, "sabato": 5, "domenica": 6}


@dataclass(frozen=True)
class Intent:
    kind: str  # "day" | "range" | "next" | "mail"
    start: date | None = None
    end: date | None = None  # inclusa
    with_mail: bool = False


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFKD", text.lower())
    text = "".join(c for c in text if not unicodedata.combining(c))
    text = re.sub(r"[’'`´]", " ", text)
    text = re.sub(r"[^a-z0-9 ]+", " ", text)
    return " ".join(text.split())


def _has(text: str, pattern: str) -> bool:
    return re.search(pattern, text) is not None


def _day_words(text: str, today: date):
    """(prima, ultima) data richiesta, o None se il testo non nomina un giorno."""
    if _has(text, r"\bdopodomani\b"):
        d = today + timedelta(days=2)
        return d, d
    if _has(text, r"\bdomani\b"):
        d = today + timedelta(days=1)
        return d, d
    if _has(text, r"\bieri\b"):
        d = today - timedelta(days=1)
        return d, d
    if _has(text, r"\b(prossima settimana|settimana prossima|settimana che viene)\b"):
        monday = today + timedelta(days=7 - today.weekday())
        return monday, monday + timedelta(days=6)
    if _has(text, r"\b(questa settimana|nella settimana|della settimana)\b"):
        return today, today + timedelta(days=6 - today.weekday())
    if _has(
        text,
        r"\b(fine mese|fine del mese|fine di questo mese|fine di sto mese|termine del mese|resto del mese|resto di questo mese|resto di sto mese|restante mese|restante parte del mese|entro fine mese|entro la fine del mese|da qui a fine mese|da qui alla fine del mese|da oggi a fine mese|da oggi fino alla fine del mese|da adesso a fine mese|fino a fine mese|fino alla fine del mese|fino al termine del mese|per il resto del mese|per tutto questo mese|per questo mese|questo mese|nel mese corrente)\b",
    ):
        next_month = today.replace(day=28) + timedelta(days=4)
        last_day = next_month.replace(day=1) - timedelta(days=1)
        return today, last_day
    if _has(text, r"\b(prossimo mese|nei prossimi 30 giorni|prossime 4 settimane)\b"):
        return today, today + timedelta(days=30)
    if _has(text, r"\b(weekend|fine settimana)\b"):
        saturday = today + timedelta(days=(5 - today.weekday()) % 7)
        return saturday, saturday + timedelta(days=1)
    for name, number in WEEKDAYS.items():
        if _has(text, rf"\b{name}\b"):
            d = today + timedelta(days=(number - today.weekday()) % 7 or 7)
            return d, d
    if _has(text, r"\b(oggi|stamattina|stasera|stanotte|questa mattina|questo pomeriggio|nel pomeriggio)\b"):
        return today, today
    return None


def detect(text: str, today: date) -> Intent | None:
    t = normalize(text)
    if not t or len(t.split()) > MAX_WORDS:
        return None

    mail_terms = _has(t, r"\b(mail|email|e mail|posta|pec|gmail|messagg\w*|inbox)\b")
    mail_action = _has(
        t,
        r"\b(controll\w*|guard\w*|legg\w*|mostr\w*|dimmi|riepilog\w*|riassum\w*|verific\w*|cerc\w*|trov\w*|import\w*|important\w*|nuov\w*|ultim\w*|non lett\w*|da leggere|ricevut\w*|arrivat\w*|in arriv\w*|urgenti?|quante|c e|ci sono|ho|hanno scritto|mi hanno scritto|che mail|quali mail)\b"
    )
    compose = _has(t, r"\b(scrivi|scrivere|invia|inviare|manda|mandare|componi|comporre|redigi)\b")
    if mail_terms and mail_action and not compose:
        return Intent("mail")
    if _has(t, r"\b(hanno scritto|mi ha scritto|mi hanno scritto|e arrivata posta|sono arrivate mail|ho ricevuto una mail)\b") and not compose:
        return Intent("mail")

    if _has(t, r"\b(prossimo|prossima) (impegno|appuntamento|riunione|evento)\b") or _has(t, r"\bcosa ho dopo\b|\bquando e il prossimo\b"):
        return Intent("next", today, today + timedelta(days=14))

    days = _day_words(t, today)
    strong = _has(t, r"\b(impegn\w*|agenda|calendario|appuntament\w*|riunion\w*|event\w*)\b") or (
        _has(t, r"\bgiornata\b") and _has(t, r"\b(mia|miei|controll\w*|riepilog\w*|riassum\w*|com e|come sara|come va|cosa c e|che c e)\b")
    )
    weak = days is not None and _has(
        t,
        r"\b(devo fare|cosa ho|che ho|ho qualcosa|cosa c e|che c e|cosa succed\w*|quali sono|quali eventi|dimmi|fammi vedere|il mio programma)\b",
    )
    if not (strong or weak):
        return None

    first, last = days or (today, today)
    briefing = _has(t, r"\bgiornata\b|\bdevo fare\b|\bcosa ho\b|\bche ho\b")
    with_mail = briefing and first == last == today
    return Intent("day" if first == last else "range", first, last, with_mail)
