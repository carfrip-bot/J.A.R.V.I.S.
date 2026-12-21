"""Riconoscimento delle richieste su agenda e posta, in italiano, senza passare dal modello.

Serve a rispondere subito, anche offline, e a non mandare a un servizio esterno ciò che sta in calendario e posta.
Le frasi ambigue ("che devo fare") valgono solo se c'è un giorno ("che devo fare domani"), così una domanda
qualsiasi non viene scambiata per una richiesta di agenda.
"""

import hashlib
import json
import re
import unicodedata
from dataclasses import dataclass
from datetime import date, timedelta

from ..config import PARSER_ALIASES_FILE

MAX_WORDS = 30
WEEKDAYS = {"lunedi": 0, "martedi": 1, "mercoledi": 2, "giovedi": 3, "venerdi": 4, "sabato": 5, "domenica": 6}
MAX_LEARNED_ALIASES = 256
_ALIAS_CACHE = {}
_ALIAS_MTIME = -1
_ALIAS_FILLER = re.compile(r"^(?:(?:jarvis|e|invece|allora|poi|senti|per favore|mi dici|dimmi|mi puoi dire|potresti dirmi)\s+)+")
# Verbi che scrivono in calendario: una frase che li contiene non è mai una semplice lettura. Forme esplicite, perché «cre\w*»
# prenderebbe «credo» e «spost\w*» «mi sposto a Milano». Includono «metti», «segna», «ricordami», «pianifica».
MUTATION = re.compile(
    r"\b(aggiung\w+|inser(?:isc\w+|ire|imi)|cre(?:a|ami|are)|fiss(?:a|ami|are)|prenot(?:a|ami|are)|segn(?:a|ami|are)|"
    r"mett(?:i|imi|ere)|ricord(?:a|ami|armi)|registr(?:a|ami|are)|pianific(?:a|ami|are)|riserv(?:a|ami|are)|blocc(?:a|ami|are)|"
    r"spost(?:a|ami|are)|modific(?:a|ami|are)|cancell(?:a|ami|are)|elimin(?:a|ami|are)|annull(?:a|ami|are))\b"
)
_MUTATION = MUTATION
# Domande di conoscenza o consiglio: parlano di «agenda», «riunione», «appuntamento» ma non dei SUOI impegni.
KNOWLEDGE = re.compile(
    r"\b(cos e|cosa e|che cos e|cosa significa|che significa|significato|spiegami|spiega|spieghi|definizione|"
    r"come si (?:dice|scrive|organizza|fa|calcol\w+|chiama|prepara|usa)|"
    r"come (?:organizzo|organizzare|gestisco|gestire|preparo|preparare|scrivo|scrivere|funziona|funzionano|proteggo|proteggere|"
    r"configur\w+|impost\w+|blocc\w+|recuper\w+|cambi\w+|apro|aprire|uso|usare)|"
    r"consigli|consigliami|consigliare|suggeriment\w*|esempio di|esempi di|differenza|storici|storico|storia|traduci|"
    r"in (?:francese|inglese|spagnolo|tedesco))\b"
)
# Cose del mondo: «dimmi le notizie di oggi» nomina un giorno ma non chiede il calendario.
_WORLD = re.compile(r"\b(notizi\w*|notiziario|news|meteo|che tempo (?:fa|fara)|risultat\w*|quotazion\w*|classifica)\b")
_OWN = re.compile(r"\b(impegn\w*|agenda|calendario|appuntament\w*|riunion\w*|mail|email|posta|pec|gmail|messagg\w*|inbox)\b")
# Perché sia una richiesta (e non un'affermazione che nomina un'agenda): una domanda, un comando o un «ho».
REQUEST = re.compile(
    r"\b(che impegn\w*|che appuntament\w*|che riunion\w*|quali|quanti|quante|quando|a che ora|dimm\w*|mostr\w*|controll\w*|"
    r"com e|come sara|come va|"
    r"legg\w*|guard\w*|fammi|dammi|ho|abbiamo|c e|ci sono|cosa c e|che c e|cosa ho|che ho|devo fare|prossim\w*|riepilog\w*|"
    r"riassum\w*|verific\w*|apri|dici|sai|in calendario|in agenda|"
    r"(?:agenda|calendario|impegn\w*|appuntament\w*|riunion\w*)\s+(?:di|del|della|dei|per)\s+"
    r"(?:oggi|domani|dopodomani|stasera|lunedi|martedi|mercoledi|giovedi|venerdi|sabato|domenica|questa|prossim\w*|settimana|weekend|fine|mese))\b"
)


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


def _alias_digest(text: str) -> str | None:
    phrase = _ALIAS_FILLER.sub("", normalize(text)).strip()
    if not phrase or len(phrase.split()) > MAX_WORDS:
        return None
    return hashlib.sha256(phrase.encode("utf-8")).hexdigest()


def _learned_rules() -> dict:
    global _ALIAS_CACHE, _ALIAS_MTIME
    try:
        mtime = PARSER_ALIASES_FILE.stat().st_mtime_ns
    except OSError:
        _ALIAS_CACHE, _ALIAS_MTIME = {}, None
        return _ALIAS_CACHE
    if mtime == _ALIAS_MTIME:
        return _ALIAS_CACHE
    try:
        data = json.loads(PARSER_ALIASES_FILE.read_text(encoding="utf-8"))
        aliases = data.get("aliases", {}) if isinstance(data, dict) else {}
        _ALIAS_CACHE = {key: rule for key, rule in aliases.items() if isinstance(key, str) and isinstance(rule, str)}
        _ALIAS_MTIME = mtime
    except (OSError, ValueError, AttributeError):
        _ALIAS_CACHE, _ALIAS_MTIME = {}, mtime
    return _ALIAS_CACHE


def _period_windows(today: date) -> dict[str, tuple[date, date]]:
    next_month = today.replace(day=28) + timedelta(days=4)
    month_end = next_month.replace(day=1) - timedelta(days=1)
    next_month_start = month_end + timedelta(days=1)
    next_month_end = (next_month_start.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
    year_end = date(today.year, 12, 31)
    next_week = today + timedelta(days=7 - today.weekday())
    saturday = today + timedelta(days=(5 - today.weekday()) % 7)
    return {
        "today": (today, today),
        "tomorrow": (today + timedelta(days=1), today + timedelta(days=1)),
        "day_after_tomorrow": (today + timedelta(days=2), today + timedelta(days=2)),
        "week_remaining": (today, today + timedelta(days=6 - today.weekday())),
        "next_week": (next_week, next_week + timedelta(days=6)),
        "month_remaining": (today, month_end),
        "this_month": (today.replace(day=1), month_end),
        "next_month": (next_month_start, next_month_end),
        "next_30_days": (today, today + timedelta(days=30)),
        "year_remaining": (today, year_end),
        "year_last_week": (year_end - timedelta(days=6), year_end),
        "weekend": (saturday, saturday + timedelta(days=1)),
    }


def learn_alias(text: str, today: date, *, start: date | None = None, end: date | None = None, mail: bool = False) -> bool:
    """Memorizza un alias generico solo se corrisponde a un periodo dinamico noto."""
    if _MUTATION.search(normalize(text)):
        return False
    digest = _alias_digest(text)
    if digest is None:
        return False
    if mail:
        rule = "mail"
    else:
        if start is None or end is None:
            return False
        matches = [name for name, window in _period_windows(today).items() if window == (start, end)]
        if len(matches) != 1:
            return False  # intervalli assoluti o interpretazioni sovrapposte: niente regole ambigue
        rule = matches[0]
    aliases = dict(_learned_rules())
    aliases[digest] = rule
    if len(aliases) > MAX_LEARNED_ALIASES:
        aliases = dict(list(aliases.items())[-MAX_LEARNED_ALIASES:])
    try:
        temp = PARSER_ALIASES_FILE.with_suffix(".tmp")
        temp.write_text(json.dumps({"aliases": aliases}, indent=2), encoding="utf-8")
        temp.replace(PARSER_ALIASES_FILE)  # sostituzione atomica: un arresto a metà scrittura non lascia un file corrotto
        global _ALIAS_CACHE, _ALIAS_MTIME
        _ALIAS_CACHE, _ALIAS_MTIME = aliases, PARSER_ALIASES_FILE.stat().st_mtime_ns
        return True
    except OSError:
        return False


def _learned_intent(text: str, today: date) -> Intent | None:
    if _MUTATION.search(normalize(text)):
        return None
    digest = _alias_digest(text)
    rule = _learned_rules().get(digest) if digest else None
    if rule == "mail":
        return Intent("mail")
    window = _period_windows(today).get(rule)
    if window:
        first, last = window
        return Intent("day" if first == last else "range", first, last)
    return None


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
    if _has(text, r"\b(ultima settimana (dell anno|di quest anno|di questo anno|di dicembre)|ultimi sette giorni dell anno)\b"):
        year_end = date(today.year, 12, 31)
        return year_end - timedelta(days=6), year_end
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
    if not t or len(t.split()) > MAX_WORDS or (_WORLD.search(t) and not _OWN.search(t)):
        return None
    if learned := _learned_intent(text, today):
        return learned
    if KNOWLEDGE.search(t):
        return None  # «che differenza c'è tra mail e pec»: una domanda di conoscenza, non la sua posta

    mail_terms = _has(t, r"\b(mail|email|e mail|posta|pec|gmail|messagg\w*|inbox)\b")
    mail_action = _has(
        t,
        r"\b(controll\w*|guard\w*|legg\w*|mostr\w*|dimmi|riepilog\w*|riassum\w*|verific\w*|important\w*|nuov\w*|non lett\w*|da leggere|urgenti?|quante|c e|ci sono|in arriv\w*|ho mail|hai mail|che mail|quali mail)\b"
    )
    compose = _has(t, r"\b(scrivi|scrivimi|scrivere|scriva|invia|inviare|inviami|inviarla|manda|mandare|mandami|mandala|componi|comporre|redigi|redigere|rispondi|rispondere)\b")
    if mail_terms and mail_action and not compose:
        return Intent("mail")
    if _has(t, r"\b((?:qualcuno|nessuno|chi) mi (?:ha|hanno) scritto|e arrivata posta|sono arrivate mail)\b") and not compose:
        return Intent("mail")

    if _has(t, r"\b(prossimo|prossima) (impegno|appuntamento|riunione|evento)\b") or _has(t, r"\bcosa ho dopo\b|\bquando e il prossimo\b"):
        return Intent("next", today, today + timedelta(days=14))

    days = _day_words(t, today)
    strong = _has(t, r"\b(impegn\w*|agenda|calendario|appuntament\w*|riunion\w*)\b") or (
        _has(t, r"\bevent\w*\b") and _has(t, r"\b(miei|mio|ho|in agenda|in calendario)\b")
    ) or _has(
        t, r"\b(ultima settimana (dell anno|di quest anno|di questo anno|di dicembre)|ultimi sette giorni dell anno)\b"
    ) or (
        _has(t, r"\bgiornata\b") and _has(t, r"\b(mia|miei|controll\w*|riepilog\w*|riassum\w*|com e|come sara|come va|cosa c e|che c e)\b")
    )
    weak = days is not None and _has(
        t,
        r"\b(devo fare|cosa ho|che ho|ho qualcosa|cosa c e|che c e|cosa succed\w*|quali sono|quali eventi|dimmi|fammi vedere|il mio programma)\b",
    )
    if not (strong or weak):
        return None
    if strong and not weak and "?" not in text and not REQUEST.search(t):
        return None  # nomina un'agenda ma non la chiede («il mio impegno è migliorare», «l'impegno è importante»)

    first, last = days or (today, today)
    briefing = _has(t, r"\bgiornata\b|\bdevo fare\b|\bcosa ho\b|\bche ho\b")
    with_mail = briefing and first == last == today
    return Intent("day" if first == last else "range", first, last, with_mail)


day_span = _day_words  # (prima, ultima) data nominata dal testo, o None
