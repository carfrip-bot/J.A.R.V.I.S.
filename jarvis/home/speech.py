"""Le frasi con cui JARVIS risponde ai comandi e alle domande sulla casa. Brevi, in italiano, adatte alla lettura ad alta voce."""

import re
import unicodedata

from .models import Entity, classify

FEMININE = set(
    "luce lampada tapparella serranda persiana tenda veneziana finestra porta serratura presa scena lavatrice lavastoviglie caldaia stufa ventola "
    "saracinesca plafoniera striscia cappa asciugatrice tv televisione radio stampante umidita temperatura".split()
)
_PARTICIPLES = {
    "on": ("acceso", "accesa", "accesi", "accese"), "off": ("spento", "spenta", "spenti", "spente"),
    "open": ("aperto", "aperta", "aperti", "aperte"), "closed": ("chiuso", "chiusa", "chiusi", "chiuse"),
    "locked": ("chiuso a chiave", "chiusa a chiave", "chiusi a chiave", "chiuse a chiave"),
    "unlocked": ("sbloccato", "sbloccata", "sbloccati", "sbloccate"), "stopped": ("fermato", "fermata", "fermati", "fermate"),
}
NOUN_PLURAL = {
    "light": "luci", "cover": "tapparelle", "gate": "accessi", "climate": "termostati", "lock": "serrature", "fan": "ventilatori", "switch": "prese",
    "media": "dispositivi", "scene": "scene", "opening": "aperture",
}
_FEMININE_KINDS = {"light", "cover", "lock", "switch", "scene", "opening"}


def feminine(entity: Entity) -> bool:
    """Genere della prima parola del nome: lampadario (m), lampada (f), luce (f), garage (m), aspiratore (m). Nel dubbio, quello del tipo."""
    words = entity.name.lower().split()
    first = re.sub(r"[^a-z]", "", unicodedata.normalize("NFKD", words[0]).encode("ascii", "ignore").decode()) if words else ""
    if first in FEMININE:
        return True
    if first == "garage" or first.endswith(("tore", "one")):
        return False
    if first.endswith("a"):
        return True
    if first.endswith(("o", "i")):
        return False
    return classify(entity) in _FEMININE_KINDS


def participle(word: str, entity: Entity | None = None, plural: bool = False, kind: str = "") -> str:
    forms = _PARTICIPLES[word]
    fem = feminine(entity) if entity is not None else kind in _FEMININE_KINDS
    return forms[(3 if fem else 2) if plural else (1 if fem else 0)]


def number(value: float) -> str:
    text = f"{value:.1f}".rstrip("0").rstrip(".")
    return text.replace(".", ",")


def unit_words(unit: str) -> str:
    return {"°C": "gradi", "°F": "gradi Fahrenheit", "%": "per cento", "W": "watt", "kW": "kilowatt", "lx": "lux", "ppm": "ppm"}.get(unit, unit)


def join_names(names: list) -> str:
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " e " + names[-1]


def describe(entity: Entity) -> str:
    """Come sta un dispositivo, in una frase."""
    kind, state, attrs, name = classify(entity), entity.state, entity.attributes, entity.name
    if state in ("unavailable", "unknown"):
        return f"{name}: non è raggiungibile."
    if kind in ("light", "switch", "fan", "media") and state not in ("on", "off", "idle", "playing", "paused", "standby", "buffering"):
        return f"{name}: stato {state}."
    if kind in ("light", "switch", "fan", "media"):
        is_on = state not in ("off", "standby")
        text = participle("on" if is_on else "off", entity)
        brightness = attrs.get("brightness")
        if kind == "light" and is_on and brightness is not None and entity.domain == "light":
            text += f" al {round(float(brightness) / 2.55)} per cento"
        return f"{name}: {text}."
    if kind in ("cover", "gate") and entity.domain == "cover":
        position = attrs.get("current_position")
        if state in ("opening", "closing"):
            return f"{name}: si sta {'aprendo' if state == 'opening' else 'chiudendo'}."
        if state == "open" and position is not None and 0 < float(position) < 100:
            return f"{name}: {participle('open', entity)} al {round(float(position))} per cento."
        if state in ("open", "closed"):
            return f"{name}: {participle(state, entity)}."
        return f"{name}: stato {state}."
    if kind == "gate":
        return f"{name}: è comandato con un impulso, non so dire se è aperto o chiuso."
    if kind == "lock":
        words = {"locked": "chiusa a chiave", "unlocked": "non chiusa a chiave", "open": "aperta", "jammed": "inceppata",
                 "locking": "in chiusura", "unlocking": "in apertura"}
        return f"{name}: {words.get(state, state)}."
    if kind == "climate":
        target, current = attrs.get("temperature"), attrs.get("current_temperature")
        unit = unit_words(attrs.get("temperature_unit") or "°C")
        if state == "off":
            text = "spento"
        else:
            text = f"impostato a {number(float(target))} gradi" if target is not None else "acceso"
        if current is not None:
            text += f"; ora ci sono {number(float(current))} gradi"
        return f"{name}: {text}."
    if kind in ("temperature", "humidity"):
        try:
            value = number(float(state))
        except ValueError:
            return f"{name}: {state}."
        return f"{name}: {value} {unit_words(str(attrs.get('unit_of_measurement') or ('%' if kind == 'humidity' else '°C')))}."
    if kind == "opening":
        word = "open" if state == "on" else "closed"
        return f"{name}: {participle(word, entity)}."
    if kind == "alarm":
        words = {"disarmed": "disinserito", "armed_home": "inserito in casa", "armed_away": "inserito fuori casa", "armed_night": "inserito per la notte",
                 "armed_vacation": "inserito per le vacanze", "armed_custom_bypass": "inserito", "arming": "in inserimento", "pending": "in attesa",
                 "triggered": "scattato"}
        return f"{name}: {words.get(state, state)}."
    if kind == "motion":
        return f"{name}: {'rilevato movimento' if state == 'on' else 'nessun movimento'}."
    return f"{name}: {state}."


def matches_query(entity: Entity, query: str) -> bool:
    """Per le domande «quali luci sono accese»: il dispositivo è nello stato chiesto?"""
    kind, state = classify(entity), entity.state
    if query in ("any", "temperature", "humidity"):
        return True
    if kind in ("light", "switch", "fan", "media"):
        return (state not in ("off", "standby", "unavailable", "unknown")) if query == "on" else (state == "off" if query == "off" else False)
    if kind in ("cover", "gate"):
        return (state in ("open", "opening")) if query == "open" else (state in ("closed", "closing") if query == "closed" else False)
    if kind == "opening":
        return (state == "on") if query == "open" else (state == "off" if query == "closed" else False)
    if kind == "lock":
        return (state in ("locked", "locking")) if query in ("locked", "closed") else (state in ("unlocked", "open", "unlocking") if query in ("unlocked", "open") else False)
    return False


def plural_participle(query: str, entities: list) -> str:
    """«Risultano accese» per le luci, «aperti» per un gruppo misto."""
    word = {"on": "on", "off": "off", "open": "open", "closed": "closed", "locked": "locked", "unlocked": "unlocked"}[query]
    all_feminine = all(feminine(e) for e in entities)
    return _PARTICIPLES[word][3 if all_feminine else 2]
