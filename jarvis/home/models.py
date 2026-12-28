"""Tipi e tabelle condivisi dalla domotica."""

import re
from dataclasses import dataclass, field


class HomeError(RuntimeError):
    """Home Assistant non risponde o rifiuta qualcosa. Il messaggio è pensato per essere letto all'utente."""


@dataclass(frozen=True)
class Entity:
    entity_id: str
    name: str
    area: str
    state: str
    attributes: dict = field(default_factory=dict, compare=False, hash=False)

    @property
    def domain(self) -> str:
        return self.entity_id.split(".", 1)[0]

    @property
    def device_class(self) -> str:
        return str(self.attributes.get("device_class") or "")

    @property
    def available(self) -> bool:
        return self.state not in ("unavailable", "unknown")


# Domini che JARVIS può comandare, e quelli che può soltanto leggere. Allarme, script, automazioni e telecamere restano fuori
# di proposito: disattivare un allarme a voce o lanciare uno script qualunque non è un comando da affidare a un microfono.
CONTROL_DOMAINS = {"light", "switch", "fan", "cover", "climate", "lock", "scene", "media_player", "input_boolean"}
READ_DOMAINS = CONTROL_DOMAINS | {"sensor", "binary_sensor", "alarm_control_panel", "vacuum", "water_heater", "humidifier"}

LIGHT_WORDS = ("luce", "luci", "lampada", "lampadario", "faretto", "faretti", "applique", "plafoniera", "abat jour", "abat-jour", "abatjour", "abajour", "bajour", "illuminazione")
GATE_WORDS = ("cancello", "cancelli", "garage", "basculante", "portone", "saracinesca")
FAN_WORDS = ("ventilatore", "ventola", "aspiratore", "estrattore")
COVER_WORDS = ("tapparella", "tapparelle", "serranda", "serrande", "persiana", "persiane", "tenda", "tende", "veneziana", "oscurante", "velux", "lucernario")

# Classi di dispositivo che usano il parser e il risolutore (diverse dal dominio di Home Assistant: un relè Shelly che accende una
# luce è un «switch» per Home Assistant ma per chi parla è una luce).
KINDS = ("light", "cover", "gate", "climate", "lock", "fan", "switch", "scene", "media", "temperature", "humidity", "opening", "motion", "vacuum", "alarm")


def _words(text: str) -> set[str]:
    return set(re.findall(r"[a-z0-9]+", text.lower()))


def _has_any(name: str, words: tuple[str, ...]) -> bool:
    lowered = name.lower()
    return any(re.search(rf"\b{re.escape(word)}\b", lowered) for word in words)


def classify(entity: Entity) -> str:
    """La classe con cui chi parla chiama questo dispositivo."""
    domain, dclass, name = entity.domain, entity.device_class, entity.name
    if domain == "light":
        return "light"
    if domain in ("switch", "input_boolean"):
        if _has_any(name, LIGHT_WORDS):
            return "light"
        if _has_any(name, GATE_WORDS):
            return "gate"  # relè a impulso: apre e chiude con lo stesso comando, lo stato non dice se è aperto
        if _has_any(name, FAN_WORDS):
            return "fan"
        return "switch"
    if domain == "cover":
        return "gate" if dclass in ("garage", "gate", "door") or _has_any(name, GATE_WORDS) else "cover"
    if domain == "climate" or domain == "water_heater":
        return "climate"
    if domain == "lock":
        return "lock"
    if domain == "fan":
        return "fan"
    if domain == "scene":
        return "scene"
    if domain == "media_player":
        return "media"
    if domain == "vacuum":
        return "vacuum"
    if domain == "alarm_control_panel":
        return "alarm"  # solo lettura
    if domain == "sensor":
        return {"temperature": "temperature", "humidity": "humidity"}.get(dclass, "")
    if domain == "binary_sensor":
        if dclass in ("door", "window", "opening", "garage_door"):
            return "opening"
        if dclass in ("motion", "occupancy", "presence"):
            return "motion"
    return ""


@dataclass
class Action:
    """Una chiamata a un servizio di Home Assistant e ciò che ci si aspetta dopo."""
    domain: str
    service: str
    entity_ids: list[str]
    data: dict = field(default_factory=dict)
    expect: str = ""  # on | off | open | closed | locked | unlocked | position | temperature | brightness | scene | pulse | any
    target: float | None = None
    sensitive: str = ""  # «» oppure il motivo per cui serve conferma: unlock, gate
    verb: str = ""
