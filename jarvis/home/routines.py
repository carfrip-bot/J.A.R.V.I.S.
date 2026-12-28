"""Frasi chiave che avviano uno script o una scena di Home Assistant («buonanotte», «vediamo un film»).

Gli script restano fuori dai comandi generici: partono solo quelli elencati nelle impostazioni, e solo se la frase è quella, per intero.
Così «buonanotte» dentro un altro discorso, o una frase che nega o rimanda, non avvia nulla.
Con «script.a + script.b» una frase ne avvia più d'uno, in ordine.
"""

import re

from .language import norm

_ALLOWED = ("script.", "scene.")
_LEADING = re.compile(r"^(?:(?:jarvis|ok|okay|ehi|hey|senti|dai|allora|per favore|puoi|potresti)\b[ ,]*)+")
_TRAILING = re.compile(r"(?:[ ,]*\b(?:jarvis|per favore|grazie|a tutti|adesso|ora))+$")
# La stanza si ignora solo per TV e soundbar, che stanno lì: «le luci del soggiorno» invece dice quali luci.
_THERE = re.compile(r"\b(tv|soundbar)\b(.*?) (?:in|del|nel) soggiorno$")
# Articoli e preposizioni non cambiano la frase: «accendi la luce della cucina» = «accendi luce cucina».
_SMALL_WORDS = re.compile(r"\b(?:il|lo|la|l|le|i|gli|un|uno|una|di|del|della|in|nella)\b")
_SAME_VERB = {"accendere": "accendi", "accendimi": "accendi", "spegnere": "spegni", "spegnimi": "spegni"}


def _key(text: str) -> str:
    text = _TRAILING.sub("", _LEADING.sub("", norm(text).strip(" ,"))).strip(" ,")
    text = _THERE.sub(r"\1\2", text)
    words = _SMALL_WORDS.sub(" ", text.replace("buona notte", "buonanotte")).split()
    return " ".join(_SAME_VERB.get(w, w) for w in words if w != ",")


def listing(text: str) -> list[tuple[list[str], str]]:
    """«frase, altra frase = script.nome; frase = scene.nome» → [([frasi come sono scritte], entity_id (o «a+b»))]."""
    found = []
    for rule in re.split(r"[;\n]", text or ""):
        phrases, _, entity_id = rule.partition("=")
        targets = [t.strip().lower() for t in entity_id.split("+")]
        if not all(t.startswith(_ALLOWED) for t in targets):
            continue
        spoken = [p.strip() for p in phrases.split(",") if _key(p)]
        if spoken:
            found.append((spoken, "+".join(targets)))
    return found


def parse_routines(text: str) -> dict[str, str]:
    """{frase normalizzata: entity_id (o «a+b»)}."""
    return {_key(phrase): targets for phrases, targets in listing(text) for phrase in phrases}


def match(prompt: str, rules: str) -> str | None:
    return parse_routines(rules).get(_key(prompt))
