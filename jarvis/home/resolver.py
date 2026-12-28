"""Dalla frase alla casa: quali dispositivi, quale servizio, che cosa controllare dopo, che cosa dire.

Regole di sicurezza, tutte qui e tutte verificabili nei test:
  - ogni parola della frase deve essere spiegata dal nome, dalla stanza o dal tipo del dispositivo: se no, non si indovina;
  - se più dispositivi corrispondono, si chiede quale (mai si sceglie a caso);
  - «tutto» vale solo per le luci; cancelli, garage e serrature si comandano uno alla volta e con conferma;
  - allarmi, script, automazioni e telecamere non si comandano (fanno eccezione le routine autorizzate, in service.py).
"""

import re
from dataclasses import dataclass, field

from .language import KIND_OF, SPECIFIC_KINDS, STOP, Surface, norm, stem
from .models import CONTROL_DOMAINS, Action, Entity, classify

MAX_TARGETS = 80
MAX_OPTIONS = 4
_GENERIC = stem("luce")  # ogni lampada è una luce: avere «luce» nel nome non distingue un dispositivo dagli altri

# per un comando di ogni verbo: quali classi di dispositivo hanno senso
COMPAT = {
    "on": {"light", "switch", "fan", "media", "climate", "scene", "gate"},
    "off": {"light", "switch", "fan", "media", "climate"},
    "open": {"cover", "gate", "lock"}, "close": {"cover", "gate", "lock"}, "raise": {"cover", "gate", "climate"}, "lower": {"cover", "gate", "climate"},
    "stop": {"cover", "gate"}, "lock": {"lock", "cover", "gate"}, "unlock": {"lock"},
    "set": {"light", "cover", "climate"}, "scene": {"scene"},
}
# una parola di dispositivo può indicare più classi (una «porta» è una serratura o un sensore, un «cancello» un relè o una copertura)
KIND_CLASSES = {
    "light": {"light"}, "cover": {"cover"}, "gate": {"gate"}, "climate": {"climate"}, "lock": {"lock"}, "fan": {"fan"}, "switch": {"switch"},
    "scene": {"scene"}, "temperature": {"temperature", "climate"}, "humidity": {"humidity"}, "motion": {"motion"}, "media": {"media", "switch"},
    "vacuum": {"vacuum"}, "opening": {"opening", "lock", "cover", "gate"}, "alarm": {"alarm"},
}
# (singolare, plurale, femminile?) per «non trovo nessuna luce chiamata…»
NOUNS = {
    "light": ("luce", "luci", True), "cover": ("tapparella", "tapparelle", True), "gate": ("cancello o garage", "cancelli", False),
    "climate": ("termostato", "termostati", False), "lock": ("serratura", "serrature", True), "fan": ("ventilatore", "ventilatori", False),
    "switch": ("presa", "prese", True), "scene": ("scena", "scene", True), "media": ("dispositivo", "dispositivi", False),
    "opening": ("apertura", "aperture", True), "temperature": ("sensore", "sensori", False), "humidity": ("sensore", "sensori", False),
}


@dataclass
class Catalog:
    entities: list
    unit: str = "°C"
    fetched: float = 0.0
    excluded: tuple = ()
    _tokens: dict = field(default_factory=dict, repr=False)

    def __post_init__(self):
        self.by_id = {e.entity_id: e for e in self.entities}
        self.areas = sorted({e.area for e in self.entities if e.area})

    def kind(self, entity: Entity) -> str:
        return classify(entity)

    def is_excluded(self, entity: Entity) -> bool:
        name = norm(entity.name)
        return any(item == entity.entity_id.lower() or (item and item in name) for item in self.excluded)

    def tokens(self, entity: Entity) -> tuple[frozenset, frozenset]:
        """(parole del nome, parole della stanza), senza articoli e senza le parole che indicano il tipo di dispositivo."""
        if entity.entity_id not in self._tokens:
            def words(text):
                # tolte le parole che dicono solo il tipo («luce», «tapparella»); restano quelle che distinguono («garage», «porta»)
                return frozenset(
                    stem(w) for w in norm(text).split()
                    if w not in STOP and w != "," and (stem(w) not in KIND_OF or KIND_OF[stem(w)][0] in SPECIFIC_KINDS)
                )
            self._tokens[entity.entity_id] = (words(entity.name), words(entity.area))
        return self._tokens[entity.entity_id]

    def full_name(self, entity: Entity) -> frozenset:
        """Tutte le parole del nome, comprese quelle del tipo: «condizionatore» distingue il condizionatore dal termostato."""
        return frozenset(stem(w) for w in norm(entity.name).split() if w not in STOP and w != ",")

    def has_class(self, classes: set) -> bool:
        return any(classify(e) in classes for e in self.entities)

    def has_name(self, tokens: set) -> bool:
        """Qualche dispositivo o stanza contiene queste parole? (serve a riconoscere comandi senza parole di dispositivo)."""
        return any(tokens & (name | area) for name, area in (self.tokens(e) for e in self.entities))


def parse_excluded(text: str) -> tuple:
    return tuple(norm(item) if "." not in item else item.strip().lower() for item in re.split(r"[,;\n]", text or "") if item.strip())


@dataclass
class Ask:
    question: str
    options: list
    surface: Surface


@dataclass
class Refuse:
    message: str


@dataclass
class Plan:
    actions: list
    targets: list  # entità toccate, nell'ordine
    surface: Surface
    notes: list = field(default_factory=list)


def _phrase_tokens(group) -> set:
    names = {item[1] for item in group if item[0] == "name"}
    return names | {item[2] for item in group if item[0] == "kind" and item[1] in SPECIFIC_KINDS}


def _kind_stems(group) -> set:
    return {item[2] for item in group if item[0] == "kind"}


def _score(catalog: Catalog, entity: Entity, wanted_tokens: set, kind_stems: set = frozenset()):
    name, area = catalog.tokens(entity)
    known = name | area
    covered, uncovered = wanted_tokens & known, wanted_tokens - known
    score = 2 * len(covered) - 2 * len(uncovered) + 1.5 * len(kind_stems & catalog.full_name(entity))
    if name and name <= wanted_tokens:
        score += 1  # il nome del dispositivo è detto per intero
    if area and area <= wanted_tokens:
        score += 0.5
    return len(covered), len(uncovered), score


def _pool(catalog: Catalog, s: Surface) -> list:
    # Con una parola di dispositivo («scena», «cancello») si trova quel dispositivo e sarà il piano a dire se il verbo ha senso
    # («una scena non si spegne»). Senza, si guarda a ciò che il verbo può fare.
    allowed = None if (s.verb == "status" or s.kinds) else COMPAT.get(s.verb, set())
    classes = None
    if s.kinds:
        classes = set().union(*(KIND_CLASSES.get(k, {k}) for k in s.kinds))
    pool = []
    for entity in catalog.entities:
        kind = classify(entity)
        if not kind or catalog.is_excluded(entity):
            continue
        if s.verb != "status" and entity.domain not in CONTROL_DOMAINS:
            continue
        if classes is not None and kind not in classes:
            continue
        if allowed is not None and kind not in allowed:
            continue
        pool.append(entity)
    if s.everything and not s.kinds and s.verb in ("on", "off"):
        pool = [e for e in pool if classify(e) == "light"]  # «spegni tutto»: solo le luci, mai prese o elettrodomestici
    if s.verb == "status" and not s.kinds and not s.groups:
        pool = [e for e in pool if classify(e) in ("light", "switch", "fan", "media", "cover", "gate", "lock", "opening")]
    return pool


def _pick(catalog: Catalog, pool: list, group, plural: bool, many: bool):
    """(dispositivi trovati, ambigui?, parole non spiegate come le ha dette l'utente).

    `plural`: vanno bene più dispositivi; `many`: l'utente ne ha nominati più d'uno («le luci», «tutte»)."""
    wanted = _phrase_tokens(group)
    kind_stems = _kind_stems(group)
    spoken = {item[1]: item[-1] for item in group if item[0] == "name"} | {item[2]: item[-1] for item in group if item[0] == "kind"}
    if not wanted:
        specific = set() if many else kind_stems - {_GENERIC}
        narrowed = [e for e in pool if specific & catalog.full_name(e)] if specific else []
        if len(narrowed) == 1:
            pool = narrowed  # «il condizionatore»: uno solo ha quella parola nel nome
        return pool, (len(pool) > 1 and not plural), []
    scored = []
    for entity in pool:
        covered, uncovered, score = _score(catalog, entity, wanted, kind_stems)
        if covered >= 1 and uncovered == 0:
            scored.append((score, entity))
    if not scored:
        best_known = set().union(*(catalog.tokens(e)[0] | catalog.tokens(e)[1] for e in pool)) if pool else set()
        return [], False, [spoken.get(w, w) for w in sorted(wanted - best_known)]
    if plural:
        return [e for _, e in scored], False, []
    top = max(score for score, _ in scored)
    winners = [e for score, e in scored if score == top]
    return winners, len(winners) > 1, []


def _listing(entities: list) -> str:
    names = [e.name for e in entities]
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " o " + names[-1]


def resolve(s: Surface, catalog: Catalog, sensitive_mode: str = "confirm"):
    """Plan, Ask, Refuse oppure None (la frase non riguarda dispositivi di questa casa)."""
    if "alarm" in s.kinds and s.verb != "status":
        return Refuse("Per sicurezza non comando l'allarme a voce: usa l'app o il pannello.")
    pool = _pool(catalog, s)
    groups = s.groups or ((),)
    # Una domanda («quanti gradi ci sono in camera») risponde con tutto ciò che corrisponde: non serve scegliere.
    plural = s.plural or s.everything or s.verb == "status"
    found: list[Entity] = []
    picked = [_pick(catalog, pool, group, plural, s.plural or s.everything) for group in groups]
    for winners, _, missing in picked:
        if not winners:
            if not s.hard:
                return None  # nessuna parola di dispositivo sicura e nessun nome conosciuto: non è per la casa
            return Refuse(_not_found(s, missing, plural))
    for winners, ambiguous, _ in picked:
        if ambiguous:
            options = winners
            if len(options) > MAX_OPTIONS:
                rooms = sorted({e.area for e in options if e.area})
                if len(rooms) > 1:
                    return Ask(f"Ce ne sono {len(options)}: in quale stanza? {_listing_names(rooms)}.", options, s)
                return Ask(f"Ce ne sono {len(options)}: indica il nome del dispositivo.", options, s)
            return Ask(f"Quale intendi: {_listing(options)}?", options, s)
    for winners, _, _ in picked:
        found.extend(w for w in winners if w not in found)
    if not found:
        return None
    return plan(s, found, catalog, sensitive_mode)


def _listing_names(names: list) -> str:
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " o " + names[-1]


def _not_found(s: Surface, missing: list, plural: bool) -> str:
    """«Non trovo nessuna luce chiamata tavolo in casa.» (genere e numero giusti, parole come le ha dette l'utente)."""
    noun, fem = "dispositivo", False
    if len(s.kinds) == 1 and next(iter(s.kinds)) in NOUNS:
        singular, plural_form, fem = NOUNS[next(iter(s.kinds))]
        noun = plural_form if plural else singular
    spoken = " ".join(missing)
    if plural:
        return f"Non trovo {noun}{' chiamate ' + spoken if spoken else ''} in casa."
    word = ("nessuna " if fem else "nessun ") + noun
    called = (" chiamata " if fem else " chiamato ") + spoken if spoken else ""
    return f"Non trovo {word}{called} in casa."


# ---------------------------------------------------------------------------------------------- piani d'azione
def _celsius_to(unit: str, value: float) -> float:
    return round(value * 9 / 5 + 32, 1) if unit == "°F" else value


def plan(s: Surface, entities: list, catalog: Catalog, sensitive_mode: str):
    if s.verb == "status":
        return Plan([], list(entities), s)
    actions: dict[tuple, Action] = {}
    notes: list[str] = []
    targets: list[Entity] = []
    sensitive_found = False
    skipped, refusals = [], []
    for entity in entities[:MAX_TARGETS * 2]:
        result = _plan_one(s, entity, catalog)
        if isinstance(result, Refuse):
            if len(entities) == 1:
                return result
            skipped.append(entity.name)
            refusals.append(result.message)
            continue
        if result is None:
            continue
        if result.sensitive:
            sensitive_found = True
        key = (result.domain, result.service, tuple(sorted(result.data.items())), result.expect)
        if key in actions:
            actions[key].entity_ids.append(entity.entity_id)
        else:
            actions[key] = result
        targets.append(entity)
    if not targets:
        return Refuse(refusals[0]) if refusals else None
    if len(targets) > MAX_TARGETS:
        return Refuse(f"Sono troppi dispositivi ({len(targets)}): indica la stanza.")
    if sensitive_found and (len(targets) > 1 or s.plural or s.everything):
        return Refuse("Cancelli, garage e serrature li comando uno alla volta: dimmi quale.")
    if sensitive_found and sensitive_mode == "block":
        return Refuse("Per sicurezza i comandi a cancelli, garage e serrature sono disattivati nelle impostazioni.")
    if skipped:
        notes.append(f"Non ho potuto comandare: {', '.join(skipped)}.")
    return Plan(list(actions.values()), targets, s, notes)


def _plan_one(s: Surface, entity: Entity, catalog: Catalog):
    """Action per un dispositivo, Refuse con il motivo, oppure None se il verbo non ha senso per lui."""
    kind, verb, domain, name = classify(entity), s.verb, entity.domain, entity.name
    eid = [entity.entity_id]
    attrs = entity.attributes
    if kind == "light" or kind in ("switch", "fan", "media"):
        if verb in ("on", "off"):
            return Action(domain, f"turn_{verb}", eid, {}, verb, verb=verb)
        if verb == "set" and kind == "light":
            if s.unit == "degrees":
                return Refuse(f"{name} è una luce: la luminosità si dà in percentuale.")
            if s.value is None or not 0 <= s.value <= 100:
                return Refuse("La luminosità va da 0 a 100 per cento.")
            modes = attrs.get("supported_color_modes")
            if domain == "light" and modes is not None and set(modes) <= {"onoff"}:
                return Refuse(f"{name} si può solo accendere e spegnere.")
            if domain != "light":
                return Refuse(f"{name} è un relè: si può solo accendere e spegnere.")
            if s.value == 0:
                return Action("light", "turn_off", eid, {}, "off", verb="off")
            return Action("light", "turn_on", eid, {"brightness_pct": int(round(s.value))}, "brightness", target=s.value, verb="set")
        return None
    if kind == "scene":
        return Action("scene", "turn_on", eid, {}, "scene", verb="scene") if verb in ("on", "scene") else Refuse(f"{name} è una scena: si attiva, non si spegne.")
    if kind == "cover":
        if verb in ("open", "raise"):
            return Action("cover", "open_cover", eid, {}, "open", verb="open")
        if verb in ("close", "lower"):
            return Action("cover", "close_cover", eid, {}, "closed", verb="close")
        if verb in ("stop", "lock"):
            return Action("cover", "stop_cover", eid, {}, "any", verb="stop")
        if verb == "set":
            if s.unit == "degrees" or s.value is None or not 0 <= s.value <= 100:
                return Refuse("La posizione va da 0 a 100 per cento.")
            if "current_position" not in attrs:
                return Refuse(f"{name} non permette posizioni intermedie.")
            return Action("cover", "set_cover_position", eid, {"position": int(round(s.value))}, "position", target=s.value, verb="set")
        return None
    if kind == "gate":
        if verb in ("open", "close", "raise", "lower", "on"):
            word = "open" if verb in ("open", "raise", "on") else "close"
            if domain == "cover":
                service, expect = ("open_cover", "open") if word == "open" else ("close_cover", "closed")
                return Action("cover", service, eid, {}, expect, sensitive="gate", verb=word)
            return Action(domain, "turn_on", eid, {}, "pulse", sensitive="gate", verb=word)  # relè a impulso: apre e chiude con lo stesso impulso
        if verb == "stop" and domain == "cover":
            return Action("cover", "stop_cover", eid, {}, "any", verb="stop")
        if verb == "off":
            return Refuse(f"{name} si apre e si chiude, non si spegne.")
        return None
    if kind == "lock":
        if verb in ("open", "unlock"):
            return Action("lock", "unlock", eid, {}, "unlocked", sensitive="unlock", verb="unlock")
        if verb in ("close", "lock"):
            return Action("lock", "lock", eid, {}, "locked", verb="lock")
        return None
    if kind == "climate":
        if verb in ("on", "off"):
            return Action(domain, f"turn_{verb}", eid, {}, verb, verb=verb)
        if verb in ("set", "raise", "lower"):
            if s.unit == "percent":
                return Refuse(f"{name} si imposta in gradi.")
            current = attrs.get("temperature")
            if s.value is None:
                if verb == "set":
                    return Refuse("Dimmi a quanti gradi.")
                delta = 1.0
            else:
                delta = s.value
            if s.relative or (s.value is None and verb in ("raise", "lower")):
                if current is None:
                    return Refuse(f"{name} non ha una temperatura impostata da cui partire: dimmi a quanti gradi.")
                ha_target = float(current) + (delta if verb == "raise" else -delta)  # nelle unità di Home Assistant
            else:
                ha_target = _celsius_to(catalog.unit, float(s.value))
            low, high = float(attrs.get("min_temp", 5)), float(attrs.get("max_temp", 35))
            if not low <= ha_target <= high:
                return Refuse(f"{name} accetta da {_num(low)} a {_num(high)} gradi.")
            return Action(domain, "set_temperature", eid, {"temperature": ha_target}, "temperature", target=ha_target, verb="set")
        return None
    return None


def _num(value: float) -> str:
    text = f"{value:.1f}".rstrip("0").rstrip(".")
    return text.replace(".", ",")


# ---------------------------------------------------------------------------------------------- controllo dopo il comando
IN_TRANSIT = {"opening", "closing", "locking", "unlocking"}


def check(action: Action, entity: Entity, before: Entity | None) -> str:
    """«ok», «in corso» o «no» per un dispositivo dopo il comando."""
    state, attrs = entity.state, entity.attributes
    if not entity.available:
        return "no"
    expect = action.expect
    if expect == "on":
        if entity.domain == "media_player":
            return "ok" if state not in ("off", "standby") else "no"
        if entity.domain in ("climate", "water_heater"):
            return "ok" if state != "off" else "no"  # il modo di funzionamento ha tanti nomi: heat, cool, auto, eco…
        return "ok" if state == "on" else "no"
    if expect == "off":
        return "ok" if state in ("off", "standby") else "no"
    if expect == "open":
        return "ok" if state == "open" else ("moving" if state == "opening" else "no")
    if expect == "closed":
        return "ok" if state == "closed" else ("moving" if state == "closing" else "no")
    if expect == "locked":
        return "ok" if state == "locked" else ("moving" if state == "locking" else "no")
    if expect == "unlocked":
        return "ok" if state in ("unlocked", "open") else ("moving" if state == "unlocking" else "no")
    if expect == "position":
        position = attrs.get("current_position")
        if state in IN_TRANSIT:
            return "moving"
        return "ok" if position is not None and abs(float(position) - float(action.target)) <= 3 else "no"
    if expect == "temperature":
        target = attrs.get("temperature")
        return "ok" if target is not None and abs(float(target) - float(action.target)) < 0.26 else "no"
    if expect == "brightness":
        brightness = attrs.get("brightness")
        return "ok" if state == "on" and brightness is not None and abs(float(brightness) - round(float(action.target) * 2.55)) <= 4 else "no"
    if expect == "scene":
        return "ok" if before is None or entity.state != before.state else "no"
    return "ok"  # pulse, any: non c'è uno stato da confrontare
