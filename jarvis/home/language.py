"""Dalle frasi italiane ai comandi per la casa: verbo, tipo di dispositivo, valore, stanza o nome.

Qui non si sa nulla della casa: si capisce solo che cosa chiede la frase. Collegarla ai dispositivi veri tocca a resolver.py.
Il principio è che un comando parte solo se la frase è inequivocabilmente un comando: imperativo o infinito («accendi», «puoi
spegnere»), mai un racconto, una domanda di conoscenza, una negazione o qualcosa da fare più tardi.
"""

import re
import unicodedata
from dataclasses import dataclass, field

from ..agenda.intent import KNOWLEDGE

STOP = set(
    "il lo la l i gli le un uno una dei delle degli di del dello della dell a al allo alla ai agli alle da dal dalla dai dalle in nel nello nella nei "
    "nelle su sul sullo sulla sui sulle per con col coi tra fra e ed o ma che mi ti ci vi si ne li quella quello questa questo quel quei quelle "
    "favore piacere gentilmente cortesia grazie prego jarvis ok allora dai subito adesso ora ancora pure anche solo puoi potresti potrebbe puo "
    "vorrei voglio vuoi fammi fai fare farmi mia mio miei mie tuo tua casa stanza zona ambiente poi non modalita d".split()
)

# stem -> (classe, «dura»). Le parole dure bastano da sole a riconoscere un comando per la casa; le morbide
# (porta, tv, radio, modalità…) contano solo se in casa c'è davvero un dispositivo con quel nome.
_KINDS = {
    "light": ("luce luci lampada lampade lampadario lampadari faretto faretti applique plafoniera abatjour illuminazione", True),
    "cover": ("tapparella tapparelle serranda serrande persiana persiane tenda tende veneziana veneziane oscurante oscuranti velux lucernario avvolgibile", True),
    "gate": ("cancello cancelli garage basculante portone portoni saracinesca saracinesche", True),
    "climate": ("termostato termostati riscaldamento condizionatore condizionatori climatizzatore clima caldaia termosifone termosifoni", True),
    "lock": ("serratura serrature", True),
    "fan": ("ventilatore ventilatori ventola ventole aspiratore estrattore", True),
    "switch": ("presa prese interruttore interruttori", True),
    "scene": ("scena scene", True),
    "temperature": ("temperatura grado gradi", False),
    "humidity": ("umidita", False),
    "opening": ("finestra finestre porta porte balcone", False),
    "motion": ("movimento presenza", False),
    "media": ("tv televisore televisione stereo radio", False),
    "vacuum": ("aspirapolvere robot", False),
    "alarm": ("allarme antifurto", True),
}
# Parole che sono anche il nome di un dispositivo (il «garage» è un tipo di accesso ma anche «Luce garage»): contano come nome.
SPECIFIC_KINDS = {"gate", "opening", "media", "vacuum"}
_PLURAL_WORDS = set(
    "luci lampade lampadari faretti tapparelle serrande persiane tende veneziane oscuranti cancelli portoni saracinesche serrature ventilatori ventole "
    "prese interruttori scene finestre porte termostati condizionatori termosifoni caldaie".split()
)


# Parole delle domande e dei verbi di servizio: non sono mai il nome di un dispositivo o di una stanza.
_NOISE = re.compile(
    r"(?:acces|spent|apert|chius|bloccat|sbloccat|attivat|inserit|alzat|abbassat|quant|risult|controll|verific|guard|dimm|funzion)\w*|"
    r"quali|quale|qual|cosa|come|com|dove|qualcosa|qualcuno|sai|dire|se|ho|hai|ha|sono|sei|stanno|ce|c|era|erano|ancora|gia|lasciato|dimenticato|"
    r"stai|sta|stato|essere|ci|piu|meno|quasi|ormai|sempre|mai|va|vai|bene|per|favore"
)


def stem(token: str) -> str:
    """Toglie la vocale finale: luce/luci, tapparella/tapparelle, soggiorno/soggiorni diventano la stessa cosa."""
    return token[:-1] if len(token) > 3 and token[-1] in "aeio" else token


KIND_OF: dict[str, tuple[str, bool]] = {
    stem(word): (kind, hard) for kind, (words, hard) in _KINDS.items() for word in words.split()
}

_UNITS = {"uno": 1, "due": 2, "tre": 3, "quattro": 4, "cinque": 5, "sei": 6, "sette": 7, "otto": 8, "nove": 9}
_TEENS = {"dieci": 10, "undici": 11, "dodici": 12, "tredici": 13, "quattordici": 14, "quindici": 15, "sedici": 16, "diciassette": 17, "diciotto": 18, "diciannove": 19}
_TENS = {"venti": 20, "trenta": 30, "quaranta": 40, "cinquanta": 50, "sessanta": 60, "settanta": 70, "ottanta": 80, "novanta": 90}


def _number_words() -> dict[str, int]:
    words = {"zero": 0, "cento": 100, **_UNITS, **_TEENS, **_TENS}
    for tens_word, tens in _TENS.items():
        base = tens_word[:-1]  # vent, trent…
        for unit_word, unit in _UNITS.items():
            join = "" if unit in (1, 8) else ("i" if tens == 20 else "a")
            words[base + join + unit_word] = tens + unit
        words[base + "itre"] = tens + 3  # ventitré senza accento
    return words


NUMBER_WORDS = _number_words()
_NUM = r"(?:\d+(?:[.,]\d+)?|" + "|".join(sorted(NUMBER_WORDS, key=len, reverse=True)) + r"|mezzo|un|uno|meta)"


def number_of(token: str) -> float | None:
    token = token.replace(",", ".")
    if re.fullmatch(r"\d+(?:\.\d+)?", token):
        return float(token)
    if token in ("mezzo", "meta"):
        return 50.0 if token == "meta" else 0.5
    if token in ("un", "uno"):
        return 1.0
    return float(NUMBER_WORDS[token]) if token in NUMBER_WORDS else None


def norm(text: str) -> str:
    """Minuscolo, senza accenti né punteggiatura; virgole e punti e virgola restano come separatori."""
    text = (text or "").replace("%", " percento ").replace("°", " gradi ").replace("º", " gradi ")
    text = unicodedata.normalize("NFKD", text.lower())
    text = "".join(c for c in text if not unicodedata.combining(c))
    text = re.sub(r"[’'`´]", " ", text)
    text = re.sub(r"[;,]", " , ", text)
    text = re.sub(r"[^a-z0-9., ]+", " ", text)
    text = re.sub(r"(?<![0-9])[.,](?![0-9])", " , ", text)  # il punto o la virgola fra due cifre è decimale
    text = re.sub(r"\bper cento\b", "percento", text)
    text = re.sub(r"\baria condizionata\b", "condizionatore", text)
    text = re.sub(r"\bpompa di calore\b", "climatizzatore", text)
    # «abat-jour», «abajour», «bajour», «bagiù»…: il riconoscimento vocale la scrive ogni volta in modo diverso
    text = re.sub(r"\b(?:ab{1,2}at? ?(?:j|gi)o?ur|ba(?:j|gi)o?ur?)\b", "abatjour", text)
    text = re.sub(r"\b(?:televisione|televisore|televisori)\b", "tv", text)
    return " ".join(text.split())


# ---------------------------------------------------------------------------------------------- verbi
_VERB_PATTERNS = [
    ("scene", r"(?:attiv\w*|avvi\w*|lancia\w*|imposta\w*|metti\w*|accend\w*) (?:(?:la|lo|l|le) )?(?:scena|scene|modalita)\b"),
    ("lock", r"chiud\w* (?:a|con la) chiave\b|\bserr(?:a|are|ami|ala|alo)\b|\bblocc(?:a|are|ami|ala|alo)\b"),
    ("unlock", r"\bsblocc\w+"),
    ("stop", r"\bferma\w*|\bstoppa\w*"),
    ("on", r"\baccend\w+|\battiv(?:a|are|ami|ala|alo|ale)\b|\bazion\w+|\bavvi(?:a|are|ami|ala|alo|ale)\b"),
    ("off", r"\bspegn\w+|\bdisattiv\w+|\bspengi\b"),
    ("open", r"\bapr(?:i|ire|imi|ila|ilo|ile|imela|imelo)\b"),
    ("close", r"\bchiud(?:i|ere|imi|ila|ilo|ile|imela|imelo)\b"),
    ("raise", r"\balz(?:a|are|ami|ala|alo|ale)\b|\bsolleva\w*|\btira su\b"),
    ("lower", r"\babbass(?:a|are|ami|ala|alo|ale)\b|\bcala(?:re|mi|la|lo|le)?\b|\btira giu\b"),
    ("set", r"\bimposta\w*|\bsetta\w*|\bregola\w*|\bmett(?:i|ere|imi|ila|ilo|ile)\b|\bport(?:are|ami|ala|alo|ale)\b"),
]
_VERB_RES = [(verb, re.compile(pattern)) for verb, pattern in _VERB_PATTERNS]
_VERB_WORD = re.compile(
    r"accend\w+|attiv(?:a|are|ami|ala|alo|ale)|azion\w+|avvi(?:a|are|ami|ala|alo|ale)|spegn\w+|disattiv\w+|spengi|apr(?:i|ire|imi|ila|ilo|ile|imela|imelo)|"
    r"chiud\w*|alz(?:a|are|ami|ala|alo|ale)|solleva\w*|abbass(?:a|are|ami|ala|alo|ale)|cala|calare|calami|calala|calalo|calale|ferma\w*|stoppa\w*|sblocc\w+|"
    r"blocc(?:a|are|ami|ala|alo)|serr(?:a|are|ami|ala|alo)|imposta\w*|setta\w*|regola\w*|mett(?:i|ere|imi|ila|ilo|ile)|port(?:are|ami|ala|alo|ale)|"
    r"tira|su|giu|chiave"
)
_VERB_START = r"(?:accend|spegn|attiv|disattiv|azion|avvi|apr|chiud|alz|solleva|abbass|cala|ferma|stoppa|sblocc|blocc|serra|imposta|setta|regola|mett|port|tira)"
_SEGMENT = re.compile(rf"\s*,\s*(?={_VERB_START})|\s+(?:e poi|poi|ed|e|inoltre)\s+(?={_VERB_START})")

_TIMED = re.compile(
    r"\b(domani|dopodomani|stasera|stanotte|stamattina|domattina|ogni|quando|appena|finche|entro|prima di|dopo che|piu tardi|fra poco|tra poco|"
    r"(?:tra|fra) (?:\d+|un|una|due|tre|cinque|dieci|quindici|venti|trenta|mezz\w+|qualche)\b|alle? (?:ore )?\d+|alle ore|a mezzanotte|a mezzogiorno|"
    r"programma\w*|pianifica\w*|ricordami|timer|sveglia|se\b(?! puoi| potresti| riesci| e possibile))"
)
_HOWTO = re.compile(r"\b(come (?:si|faccio|posso|fare|mai|mai)|perche|differenza|conviene|meglio|tutorial|storia|inventat\w*|funziona|costa|consum\w*|significa)\b")
_NARRATIVE = re.compile(
    r"\bsi e\b|\bl ho\b|\b(?:ho|hai|ha|abbiamo|avete|hanno|aveva\w*|avevo|avevi)\s+(?:gia\s+|appena\s+|anche\s+)?"
    r"(?:acces\w*|spent\w*|apert\w*|chius\w*|bloccat\w*|sbloccat\w*|attivat\w*|disattivat\w*|alzat\w*|abbassat\w*)"
)
_STATE_WORD = r"(?:acces\w*|spent\w*|apert\w*|chius\w*|bloccat\w*|sbloccat\w*|attiv\w*|inserit\w*|in funzione|alzat\w*|abbassat\w*)"
_STATUS = [
    re.compile(rf"\b(?:e|sono|stanno|risulta|risultano)\s+(?:ancora\s+|gia\s+)?{_STATE_WORD}\b"),  # «era aperto» è un racconto, non una domanda
    re.compile(rf"\b{_STATE_WORD}\s+(?:la|il|lo|le|i|gli|l)\b"),
    re.compile(r"\b(?:quant\w+ grad\w*|che temperatura|qual e la temperatura|quale temperatura|qual e l umidita|com e l umidita|quanto e umido|che umidita)\b"),
    re.compile(r"\b(?:ho lasciato|ho dimenticato|c e|ci sono)\s+(?:qualcosa|qualcuno|ancora|dei|delle|degli|alcun\w*)\b"),
    re.compile(r"\b(?:quali|quante|quanti)\b"),
    re.compile(r"\b(?:controlla|verifica|dimmi|sai|guarda)\s+se\b"),
    re.compile(rf"\b(?:c e|ci sono)\b.*\b{_STATE_WORD}\b"),
]
_QUERY_WORD = {
    "on": re.compile(r"\bacces\w*|\bin funzione\b|\battiv\w*"), "off": re.compile(r"\bspent\w*"),
    "open": re.compile(r"\bapert\w*|\balzat\w*"), "closed": re.compile(r"\bchius\w*|\babbassat\w*"),
    "unlocked": re.compile(r"\bsbloccat\w*"), "locked": re.compile(r"\bbloccat\w*|\bchiusa a chiave\b"),
}


@dataclass
class Surface:
    """Che cosa chiede una frase (o una parte di frase), prima di conoscere la casa."""
    verb: str  # on off open close raise lower stop lock unlock set scene status
    kinds: frozenset = frozenset()
    hard: bool = False  # c'è almeno una parola di dispositivo che basta da sola a riconoscere la domanda
    plural: bool = False
    everything: bool = False  # «tutto», senza dire che cosa
    value: float | None = None
    unit: str = ""  # percent | degrees | ""
    relative: bool = False
    groups: tuple = ()  # nomi e stanze nominati, uno per gruppo: «bagno e cucina» = due gruppi
    negated: bool = False
    timed: bool = False
    query: str = ""  # per le domande: on off open closed locked unlocked | temperature humidity | any
    text: str = ""
    raw_tokens: tuple = field(default=(), repr=False)


def _find_value(text: str):
    """(numero, unità, relativo, testo senza il valore)."""
    relative = re.search(rf"\b(?:di|per)\s+({_NUM})\s+grad[oi]\b", text)
    if relative and number_of(relative.group(1)) is not None:
        return number_of(relative.group(1)), "degrees", True, text.replace(relative.group(0), " ")
    pattern = rf"\b(?:(?:a|al|allo|alla|su|sul|fino a|in)\s+)?({_NUM})(?:\s+(percento|gradi|grado))?\b"
    for match in re.finditer(pattern, text):
        unit = match.group(2) or ""
        has_prep = bool(re.match(r"(?:a|al|allo|alla|su|sul|fino a|in)\b", match.group(0)))
        if not (unit or (has_prep and re.search(r"\d|meta|mezzo|" + "|".join(NUMBER_WORDS), match.group(1)))):
            continue  # un numero senza «a», «al» o un'unità è parte di un nome («luce camera 2»)
        number = number_of(match.group(1))
        if number is None:
            continue
        unit = {"percento": "percent", "gradi": "degrees", "grado": "degrees"}.get(unit, "")
        if match.group(1) == "meta" and not unit:
            unit = "percent"
        return number, unit, False, text[:match.start()] + " " + text[match.end():]
    return None, "", False, text


def _tokens_of(text: str):
    return [t for t in text.split() if t]


def _surface(text: str) -> Surface | None:
    verbs, found_at = [], {}
    for verb, regex in _VERB_RES:
        match = regex.search(text)
        if match:
            verbs.append(verb)
            found_at[verb] = match.start()
    status = any(p.search(text) for p in _STATUS)
    leading = text.split()[:3]
    if "set" not in verbs and "porta" in leading and re.search(rf"\b(?:a|al|allo|alla|su|sul|fino a)\s+{_NUM}\b", text):
        verbs.append("set")
        found_at["set"] = text.find("porta")
        text = re.sub(r"\bporta\b", " ", text, count=1)
    if not verbs and not status:
        return None
    # più verbi nella stessa parte: contano il primo, tranne «metti la scena» (che contiene «metti») e «chiudi a chiave»
    ordered = sorted(verbs, key=lambda v: found_at[v])
    verb = ordered[0] if ordered else "status"
    if "scene" in verbs:
        verb = "scene"
    elif "lock" in verbs and "close" in verbs and re.search(r"chiud\w* (?:a|con la) chiave", text):
        verb = "lock"
    elif status and not (set(verbs) & {"on", "off", "open", "close", "raise", "lower", "stop", "lock", "unlock", "scene"}):
        verb = "status"
    elif status and re.search(r"\b(?:e|sono)\s+(?:ancora\s+|gia\s+)?" + _STATE_WORD + r"\b", text) and verb in ("on", "open", "close", "off"):
        verb = "status"  # «è accesa la luce» contiene «acces…» ma non è un ordine
    value, unit, relative, rest_text = _find_value(text)
    if verb == "set" and value is None and not status:
        return None
    tokens = _tokens_of(rest_text)
    negated = verb != "status" and "non" in tokens  # «non spegnere», «accendi la luce non la tv»: nel dubbio non si tocca nulla
    kinds, hard, plural, everything = set(), False, False, False
    groups, current = [], []
    for token in tokens:
        if token in ("e", "ed", ",", "poi"):
            if current:
                groups.append(tuple(current))
            current = []
            continue
        if token in ("tutto",):
            everything = True
            continue
        if token in ("tutte", "tutti", "ogni", "entrambe", "entrambi", "tutta"):
            plural = True
            continue
        if _VERB_WORD.fullmatch(token) or token in STOP or _NOISE.fullmatch(token):
            continue  # i numeri restano: «luce 2» è un nome (il valore «al 50» è già stato tolto)
        if token in _PLURAL_WORDS:
            plural = True
        stemmed = stem(token)
        if stemmed in KIND_OF:
            kind, is_hard = KIND_OF[stemmed]
            kinds.add(kind)
            hard = hard or is_hard
            current.append(("kind", kind, stemmed, token))
            continue
        current.append(("name", stemmed, token))
    if current:
        groups.append(tuple(current))
    if verb == "scene":
        kinds.add("scene")
    query = ""
    if verb == "status":
        if re.search(r"\bchius\w* a chiave\b", text):
            query = "locked"
        elif re.search(r"\b(?:non|senza) chius\w* a chiave\b", text):
            query = "unlocked"
        else:
            for name, regex in _QUERY_WORD.items():
                if regex.search(text):
                    query = name
                    break
        if "temperature" in kinds or re.search(r"quant\w+ grad|che temperatura|quale temperatura|qual e la temperatura", text):
            query = "temperature"
        elif "humidity" in kinds or re.search(r"umid", text):
            query = "humidity"
        query = query or "any"
    return Surface(
        verb=verb, kinds=frozenset(kinds), hard=hard, plural=plural, everything=everything, value=value, unit=unit, relative=relative,
        groups=tuple(tuple(item for item in group) for group in groups), negated=negated, timed=bool(_TIMED.search(text)), query=query,
        text=text, raw_tokens=tuple(tokens),
    )


def parse(text: str) -> list[Surface] | None:
    """Le parti della frase che sono comandi o domande per la casa; None se la frase non lo è."""
    cleaned = norm(text)
    if not cleaned or len(cleaned.split()) > 40:
        return None
    if KNOWLEDGE.search(cleaned) or _HOWTO.search(cleaned) or _NARRATIVE.search(cleaned):
        return None
    parts = [p.strip() for p in _SEGMENT.split(cleaned) if p and p.strip()]
    if len(parts) > 1 and any(_surface(p) is None for p in parts[1:]):
        parts = [cleaned]  # «e» dentro un elenco di stanze, non un secondo comando
    surfaces = [_surface(part) for part in parts]
    if not surfaces or any(s is None for s in surfaces):
        return None
    timed = any(s.timed for s in surfaces) or bool(_TIMED.search(cleaned))
    for surface in surfaces:
        surface.timed = timed
    return surfaces


def content_tokens(text: str) -> list[str]:
    """Le parole che nominano qualcosa (nome, stanza, tipo): senza articoli, verbi e parole di servizio."""
    return [stem(w) for w in norm(text).split() if w not in STOP and w != "," and not _VERB_WORD.fullmatch(w) and not _NOISE.fullmatch(w)]


# Richieste per posta, agenda, messaggi o promemoria: le parole di casa che contengono sono il loro contenuto, non un ordine.
_ELSEWHERE = re.compile(
    r"\b(?:e ?mail|mail|pec|gmail|posta|messaggi\w*|whatsapp|sms|agenda|calendario|appuntament\w*|event[oi]|promemoria|riunion[ei]|impegn[oi]|"
    r"scriv(?:i|ere|imi|igli|ile|ilo|ila|a|o)|scritt[oa]|rispond(?:i|ere|igli|ile)|rispost[oa]|"
    r"invi(?:a|are|ami|agli|ale|alo|ala)|manda(?:re|mi|gli|le|lo|la)?|inoltr(?:a|are|ami|ala|alo)|"
    r"ricord\w*|segna(?:mi|lo|la|re|rmi)?|annot(?:a|ami|alo|are)|appunt(?:a|ami|alo|are)|"
    r"digli|dille|diglielo|dire a|di a|chied(?:i|ere|igli|ile)|avvisa(?:lo|la|re|mi)?|avvert(?:i|ire|ilo|ila))\b"
)
# Una parola di dispositivo subito prima: «la luce della posta» è il nome di una luce, non la posta.
_PART_OF_A_NAME = re.compile(r"(\w+)(?:\s+(?:del|della|dello|dell|di|per la|per il|in|nel|nella|sulla|la|il|l))?\s*$")


def addressed_elsewhere(text: str) -> bool:
    """La frase chiede di scrivere, segnare o ricordare qualcosa? Conta solo se lo chiede prima di nominare un'azione sulla casa:
    in «scrivi a Marco di spegnere le luci» lo spegnimento è il messaggio."""
    cleaned = norm(text)
    marker = _ELSEWHERE.search(cleaned)
    if marker is None:
        return False
    before = cleaned[:marker.start()]
    if any(regex.search(before) for verb, regex in _VERB_RES if verb not in ("set", "scene")):
        return False
    if re.search(rf"\b{_STATE_WORD}\b", before):
        return False
    owner = _PART_OF_A_NAME.search(before)
    return not (owner and KIND_OF.get(stem(owner.group(1)), ("", False))[1])


TIMED = _TIMED  # riferimenti al futuro e condizioni: un ordine così non si esegue adesso
