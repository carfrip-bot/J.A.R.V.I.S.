"""Frasi chiave che avviano uno script o una scena di Home Assistant («buonanotte», «vediamo un film»).

Gli script restano fuori dai comandi generici: partono solo quelli elencati nelle impostazioni, e solo se la frase è quella, per intero.
Così «buonanotte» dentro un altro discorso, o una frase che nega o rimanda, non avvia nulla.
"""

import re

from .language import norm

_ALLOWED = ("script.", "scene.")
_LEADING = re.compile(r"^(?:(?:jarvis|ok|okay|ehi|hey|senti|dai|allora|per favore|puoi|potresti)\b[ ,]*)+")
_TRAILING = re.compile(r"(?:[ ,]*\b(?:jarvis|per favore|grazie|a tutti|adesso|ora|in soggiorno|del soggiorno))+$")
_ARTICLES = re.compile(r"\b(?:il|lo|la|l|un|uno|una)\b")
_INFINITIVES = {"accendere": "accendi", "spegnere": "spegni"}


def _key(text: str) -> str:
    text = _TRAILING.sub("", _LEADING.sub("", norm(text).strip(" ,"))).strip(" ,")
    words = _ARTICLES.sub(" ", text.replace("buona notte", "buonanotte")).split()
    return " ".join(_INFINITIVES.get(w, w) for w in words if w != ",")


def parse_routines(text: str) -> dict[str, str]:
    """«frase, altra frase = script.nome; frase = scene.nome» → {frase normalizzata: entity_id}."""
    found = {}
    for rule in re.split(r"[;\n]", text or ""):
        phrases, _, entity_id = rule.partition("=")
        entity_id = entity_id.strip().lower()
        if not entity_id.startswith(_ALLOWED):
            continue
        for phrase in phrases.split(","):
            if _key(phrase):
                found[_key(phrase)] = entity_id
    return found


def match(prompt: str, rules: str) -> str | None:
    return parse_routines(rules).get(_key(prompt))
