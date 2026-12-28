"""Domotica a voce: capisce la frase, trova i dispositivi in Home Assistant, esegue, controlla e risponde con onestà."""

import asyncio
import re
import time

from ..agenda.http import Http
from .client import HomeClient, entities_from_states
from .language import KIND_OF, STOP, TIMED, Surface, content_tokens, norm, parse, stem
from .models import CONTROL_DOMAINS, Action, Entity, HomeError, classify
from .resolver import Ask, Catalog, Plan, Refuse, check, parse_excluded, resolve
from .resolver import plan as make_plan
from .speech import NOUN_PLURAL, describe, join_names, matches_query, number, participle, plural_participle

CONFIRM_TTL_S = 60
CHOICE_TTL_S = 60
CONTEXT_TTL_S = 120
AREAS_TTL_S = 300
VERIFY_DELAYS = (0.2, 0.5, 1.0, 1.8)  # secondi di attesa prima di ogni controllo dello stato dopo un comando

_YES = re.compile(r"(?:si|certo|certamente|assolutamente|confermo|conferma|confermato|procedi|esegui|fallo|vai)(?: pure| grazie| per favore| confermo)?")
_NO = re.compile(r"(?:no|annulla|annullalo|lascia stare|lascia perdere|aspetta|fermo|stop|non farlo|non adesso|niente|lascia)(?: grazie| pure| stare)?")
_ALL = re.compile(r"(?:tutt\w+|entrambe|entrambi)(?: e due| quant\w*)?(?: grazie)?")
_ORDINALS = {"prima": 0, "primo": 0, "seconda": 1, "secondo": 1, "terza": 2, "terzo": 2, "quarta": 3, "quarto": 3, "ultima": -1, "ultimo": -1}
_FOLLOWUP = re.compile(r"^(?:e|anche|pure|poi|ora|adesso)\b")
STATUS_LIMIT = 12


async def _stream(lines):
    for line in lines:
        yield line + "\n"


def _clean(name: str) -> str:
    return " ".join(name.split())


class HomeService:
    def __init__(self, settings, http=None, clock=time.monotonic, sleep=asyncio.sleep):
        self.settings, self.http, self.clock, self.sleep = settings, http or Http(), clock, sleep
        self._client_key, self._client = None, None
        self._areas: dict[str, str] = {}
        self._unit, self._meta_at = "°C", float("-inf")
        self._cache: Catalog | None = None  # ultimo catalogo letto: serve a scartare senza rete le frasi che non nominano nulla di casa
        self._confirm = None  # {"plan", "question", "since"}
        self._choice = None  # {"ask", "since"}
        self._last = None  # {"surface", "at"}
        self._lock = asyncio.Lock()

    # ------------------------------------------------------------------ configurazione
    def enabled(self) -> bool:
        s = self.settings
        return bool(s["home_enabled"] and s["home_url"].strip() and s.secret("home_token"))

    def client(self) -> HomeClient:
        key = (self.settings["home_url"], self.settings.secret("home_token"))
        if self._client is None or key != self._client_key:
            self._client, self._client_key = HomeClient(self.http, *key), key
            self._meta_at = float("-inf")
        return self._client

    async def _catalog(self, force_meta: bool = False) -> Catalog:
        """Stati sempre freschi (una richiesta); stanze e unità di misura cambiano di rado e si rileggono ogni cinque minuti."""
        client = self.client()
        async with self._lock:
            if force_meta or self.clock() - self._meta_at > AREAS_TTL_S:
                self._areas = await client.areas()
                try:
                    self._unit = str((await client.config()).get("unit_system", {}).get("temperature") or "°C")
                except HomeError:
                    pass
                self._meta_at = self.clock()
            states = await client.states()
        self._cache = Catalog(entities_from_states(states, self._areas), self._unit, self.clock(), parse_excluded(self.settings["home_exclude"]))
        return self._cache

    async def close(self):
        close = getattr(self.http, "close", None)
        if close is not None:
            await close()

    async def warmup(self):
        if self.enabled():
            try:
                await self._catalog(force_meta=True)
            except HomeError as exc:
                print(f"[home] {exc}")

    async def test(self) -> str:
        """Prova di connessione per le impostazioni: dice che cosa vede e che cosa potrà comandare."""
        client = HomeClient(self.http, self.settings["home_url"], self.settings.secret("home_token"))
        version = str((await client.config()).get("version", "?"))
        self._client, self._client_key = None, None
        catalog = await self._catalog(force_meta=True)
        counts: dict[str, int] = {}
        for entity in catalog.entities:
            if entity.domain in CONTROL_DOMAINS and not catalog.is_excluded(entity) and classify(entity):
                counts[classify(entity)] = counts.get(classify(entity), 0) + 1
        names = {"light": "luci", "cover": "tapparelle e tende", "gate": "cancelli e garage", "climate": "climatizzatori", "lock": "serrature",
                 "fan": "ventilatori", "switch": "prese e interruttori", "scene": "scene", "media": "TV e lettori"}
        parts = [f"{counts[k]} {names[k]}" for k in names if counts.get(k)]
        if not parts:
            return f"Collegato a Home Assistant {version}, ma non trovo dispositivi che JARVIS possa comandare (luci, tapparelle, termostati…)."
        text = f"Collegato a Home Assistant {version}: posso comandare " + ", ".join(parts) + f" in {len(catalog.areas)} stanze."
        if not self._areas:
            text += " Non riesco a leggere le stanze: i comandi funzionano solo con il nome del dispositivo."
        return text

    # ------------------------------------------------------------------ scadenze e contesto
    def _expire(self):
        now = self.clock()
        if self._confirm and now - self._confirm["since"] > CONFIRM_TTL_S:
            self._confirm = None
        if self._choice and now - self._choice["since"] > CHOICE_TTL_S:
            self._choice = None
        if self._last and now - self._last["at"] > CONTEXT_TTL_S:
            self._last = None

    @staticmethod
    def _last_reply_is(history: list, text: str) -> bool:
        if not history or history[-1].get("role") != "assistant":
            return False
        shown = str(history[-1].get("private") or history[-1].get("content") or "")
        return shown.strip() == text.strip()

    # ------------------------------------------------------------------ ingresso
    async def reply(self, prompt: str, history: list, notify=None):
        """Flusso di testo per la risposta, o None se la frase non riguarda la casa."""
        if not self.enabled():
            return None
        self._expire()
        text = norm(prompt)
        if self._confirm is not None:
            handled = await self._handle_confirm(text, history)
            if handled is not None:
                return _stream(handled)
        surfaces = parse(prompt)
        if self._choice is not None and surfaces is None:  # una frase con un verbo è un comando nuovo, non una risposta
            handled = await self._handle_choice(text)
            if handled is not None:
                return _stream(handled)
        elif self._choice is not None:
            self._choice = None
        if surfaces is None:
            surfaces = self._followup(text)
            if surfaces is None:
                return None
        lines = await self._run_surfaces(surfaces)
        return _stream(lines) if lines else None

    def _followup(self, text: str):
        """«E in camera?» subito dopo un comando o una domanda: stesso verbo e stesso tipo, altra stanza o altro nome."""
        if self._last is None or not _FOLLOWUP.match(text) or re.search(r"\bnon\b", text) or TIMED.search(text):
            return None  # «e non in cucina», «poi domani…»: un seguito che nega o rimanda non esegue il verbo di prima
        tokens = content_tokens(text)
        if not tokens:
            return None
        last: Surface = self._last["surface"]
        kinds = {KIND_OF[t][0] for t in tokens if t in KIND_OF}
        names = tuple(("name", t, t) for t in tokens if t not in KIND_OF)
        if not names and not kinds:
            return None
        surface = Surface(
            verb=last.verb, kinds=frozenset(kinds or last.kinds), hard=False, plural=last.plural, value=last.value, unit=last.unit,
            relative=last.relative, groups=(names,) if names else (), query=last.query, text=text,
        )
        return [surface]

    # ------------------------------------------------------------------ conferme e scelte
    async def _handle_confirm(self, text: str, history: list):
        pending = self._confirm
        if _NO.fullmatch(text):
            self._confirm = None
            return ["Va bene, non faccio nulla."]
        if not _YES.fullmatch(text):
            return None  # un altro discorso: la conferma scade da sola
        if not self._last_reply_is(history, pending["question"]):
            return [pending["question"]]  # il «sì» non segue la domanda: si rilegge e si chiede di nuovo
        self._confirm = None
        try:
            catalog = await self._catalog()
        except HomeError as exc:
            return [str(exc)]
        plan: Plan = pending["plan"]
        fresh = [catalog.by_id[e.entity_id] for e in plan.targets if e.entity_id in catalog.by_id]
        if not fresh:
            return ["Quel dispositivo non risulta più in casa."]
        return await self._run_plan(Plan(plan.actions, fresh, plan.surface, plan.notes), catalog)

    async def _handle_choice(self, text: str):
        pending = self._choice
        ask: Ask = pending["ask"]
        if _NO.fullmatch(text) or re.search(r"\bnon\b", text) or TIMED.search(text):
            self._choice = None  # «non il lampadario», «quando torno»: una risposta che nega o rimanda non sceglie nulla
            return ["Va bene, non faccio nulla."]
        options = ask.options
        chosen = None
        if _ALL.fullmatch(text):
            chosen = list(options)
        else:
            ordinal = next((index for word, index in _ORDINALS.items() if re.search(rf"\b{word}\b", text)), None)
            if ordinal is not None and -len(options) <= ordinal < len(options):
                chosen = [options[ordinal]]
            else:
                tokens = set(content_tokens(text))
                if tokens:
                    scored = []
                    for entity in options:
                        full = {stem(w) for w in norm(entity.name).split() if w not in STOP} | {stem(w) for w in norm(entity.area).split() if w not in STOP}
                        if tokens <= full:
                            scored.append((len(tokens & full), entity))
                    if scored:
                        top = max(score for score, _ in scored)
                        winners = [e for score, e in scored if score == top]
                        chosen = winners if len(winners) == 1 else None
                        if chosen is None:
                            self._choice = {"ask": Ask(f"Ancora più di uno: {', '.join(e.name for e in winners)}. Quale?", winners, ask.surface), "since": self.clock()}
                            return [self._choice["ask"].question]
        if chosen is None:
            self._choice = None
            return None  # non risponde alla domanda: si tratta come una frase nuova
        self._choice = None
        try:
            catalog = await self._catalog()
        except HomeError as exc:
            return [str(exc)]
        fresh = [catalog.by_id[e.entity_id] for e in chosen if e.entity_id in catalog.by_id]
        outcome = make_plan(ask.surface, fresh, catalog, self.settings["home_sensitive"]) if fresh else Refuse("Quel dispositivo non risulta più in casa.")
        return await self._outcome(outcome, catalog, ask.surface)

    # ------------------------------------------------------------------ esecuzione
    async def _run_surfaces(self, surfaces: list[Surface]) -> list[str]:
        catalog = None
        lines: list[str] = []
        claimed = False
        for index, surface in enumerate(surfaces):
            hard = surface.hard
            if surface.negated:
                if hard:
                    lines.append("Va bene, non faccio nulla.")
                    claimed = True
                continue
            if surface.timed:
                if hard:
                    lines.append("Non so ancora programmare i comandi per più tardi: dimmelo quando vuoi che lo faccia.")
                    claimed = True
                continue
            if not hard and self._cache is not None and not self._names_something(surface):
                continue  # «spegni il computer»: nessun dispositivo di casa si chiama così, niente richieste a Home Assistant
            try:
                catalog = catalog or await self._catalog()
            except HomeError as exc:
                if hard:
                    return lines + [str(exc)]
                continue
            outcome = resolve(surface, catalog, self.settings["home_sensitive"])
            if outcome is None:
                continue
            claimed = True
            self._confirm = None  # un comando nuovo cancella una conferma rimasta in sospeso
            self._last = {"surface": surface, "at": self.clock()}
            text = await self._outcome(outcome, catalog, surface)
            lines.extend(text)
            if isinstance(outcome, Ask) or (isinstance(outcome, Plan) and any(a.sensitive for a in outcome.actions)):
                if index + 1 < len(surfaces):
                    lines.append("Per il resto ripeti il comando dopo.")
                break
        return lines if claimed else []

    def _names_something(self, surface: Surface) -> bool:
        """La frase nomina qualcosa che esiste in questa casa? (altrimenti non serve nemmeno chiedere a Home Assistant)."""
        from .resolver import KIND_CLASSES
        tokens = {item[1] for group in surface.groups for item in group if item[0] == "name"}
        if tokens and self._cache.has_name(tokens):
            return True
        classes = set().union(*(KIND_CLASSES.get(k, {k}) for k in surface.kinds)) if surface.kinds else set()
        if classes and self._cache.has_class(classes):
            return True
        # «ho lasciato qualcosa di acceso», «c'è qualcosa di aperto»: nessun nome, ma è comunque una domanda sulla casa
        return surface.verb == "status" and not surface.groups and surface.query in ("on", "off", "open", "closed", "locked", "unlocked")

    async def _outcome(self, outcome, catalog: Catalog, surface: Surface) -> list[str]:
        if outcome is None:
            return []
        if isinstance(outcome, Refuse):
            return [outcome.message]
        if isinstance(outcome, Ask):
            self._choice = {"ask": outcome, "since": self.clock()}
            self._confirm = None
            return [outcome.question]
        if surface.verb == "status":
            return self._status_lines(surface, outcome)
        sensitive = [a for a in outcome.actions if a.sensitive]
        if sensitive:
            question = self._confirm_question(sensitive[0], outcome.targets[0])
            self._confirm = {"plan": outcome, "question": question, "since": self.clock()}
            self._choice = None
            return [question]
        return await self._run_plan(outcome, catalog)

    @staticmethod
    def _confirm_question(action: Action, entity: Entity) -> str:
        name = _clean(entity.name)
        if action.expect == "pulse":
            return f"Vuoi inviare l'impulso a {name}? Aprirà o chiuderà in base a com'è ora. Dimmi «sì» per confermare."
        verb = {"open": "aprire", "close": "chiudere", "unlock": "sbloccare"}.get(action.verb, "azionare")
        return f"Vuoi davvero {verb} {name}? Dimmi «sì» per confermare."

    # ------------------------------------------------------------------ domande di stato
    def _status_lines(self, surface: Surface, found: Plan) -> list[str]:
        entities, query = found.targets, surface.query
        state_query = query in ("on", "off", "open", "closed", "locked", "unlocked")
        picked = [e for e in entities if matches_query(e, query)] if state_query else entities
        noun = {"on": "acceso", "off": "spento", "open": "aperto", "closed": "chiuso", "locked": "chiuso a chiave", "unlocked": "sbloccato"}.get(query, "")
        if not picked:
            if len(entities) == 1 and state_query and not surface.plural:
                return [describe(entities[0])]  # «è accesa la luce?»: si risponde com'è, non «nessuno»
            return [f"Nessun dispositivo risulta {noun}." if noun else "Non ho trovato nulla."]
        if state_query and (surface.plural or surface.everything or not surface.groups) and len(entities) > 1:
            names = [_clean(e.name) for e in picked]
            more = f" e altri {len(names) - STATUS_LIMIT}" if len(names) > STATUS_LIMIT else ""
            return [f"Risultano {plural_participle(query, picked)}: {join_names(names[:STATUS_LIMIT])}{more}."]
        limit = 4 if query in ("temperature", "humidity") else STATUS_LIMIT
        lines = [describe(e) for e in picked[:limit]]
        if len(picked) > limit:
            lines.append(f"E altri {len(picked) - limit}.")
        return lines

    # ------------------------------------------------------------------ comandi
    async def _run_plan(self, plan: Plan, catalog: Catalog) -> list[str]:
        client = self.client()
        before = {e.entity_id: e for e in plan.targets}
        reachable = [e for e in plan.targets if e.available]
        lines = list(plan.notes)
        unreachable = [e for e in plan.targets if not e.available]
        if not reachable:
            names = join_names([_clean(e.name) for e in unreachable])
            return lines + [f"{names} non {'è raggiungibile' if len(unreachable) == 1 else 'sono raggiungibili'}: risulta non disponibile."]
        sent: list[tuple[Action, list[str]]] = []
        errors: list[str] = []
        for action in plan.actions:
            ids = [i for i in action.entity_ids if before[i].available]
            if not ids:
                continue
            try:
                await client.call(action.domain, action.service, {"entity_id": ids if len(ids) > 1 else ids[0], **action.data})
                sent.append((action, ids))
            except HomeError as exc:
                errors.append(str(exc))
        results = await self._verify(sent, before)
        lines.extend(self._compose(plan, results, errors, unreachable))
        return lines

    async def _verify(self, sent, before) -> dict[str, tuple[str, Entity]]:
        """entity_id -> (esito, stato dopo). Si ricontrolla più volte: una tapparella o un climatizzatore ci mettono un attimo."""
        client = self.client()
        pending = {eid: action for action, ids in sent for eid in ids}
        results: dict[str, tuple[str, Entity]] = {}
        for delay in VERIFY_DELAYS:
            await self.sleep(delay)
            todo = [eid for eid in pending if results.get(eid, ("no", None))[0] == "no"]
            try:
                states = await asyncio.gather(*(client.state(eid) for eid in todo))
            except HomeError:
                break
            for eid, state in zip(todo, states):
                if state is None:
                    results[eid] = ("no", before[eid])
                    continue
                after = entities_from_states([state], {eid: before[eid].area})[0]
                results[eid] = (check(pending[eid], after, before[eid]), after)
            if all(results.get(eid, ("no", None))[0] in ("ok", "moving") for eid in pending):
                break
        for eid in pending:
            results.setdefault(eid, ("no", before[eid]))
        return results

    def _compose(self, plan: Plan, results, errors: list[str], unreachable: list[Entity]) -> list[str]:
        lines = []
        merged: dict[tuple, list] = {}  # le luci «light» e i relè usati come luci fanno due chiamate, ma una sola frase
        for action in plan.actions:
            rows = [(eid, *results[eid]) for eid in action.entity_ids if eid in results]
            good = [ent for _, status, ent in rows if status in ("ok", "moving")]
            if good:
                entry = merged.setdefault((action.expect, action.target, action.verb), [action, [], []])
                entry[1].extend(good)
                entry[2].extend(ent for _, status, ent in rows if status == "moving")
            for _, status, ent in rows:
                if status == "no":
                    lines.append(f"Ho inviato il comando, ma {_clean(ent.name)} risulta {self._state_words(ent)}: potrebbe non rispondere.")
        done = [self._done(action, entities, moving) for action, entities, moving in merged.values()]
        lines = done + lines
        lines.extend(errors)
        if unreachable:
            lines.append(f"Non raggiungibile: {join_names([_clean(e.name) for e in unreachable])}.")
        return lines or ["Non è successo nulla: controlla che Home Assistant risponda."]

    @staticmethod
    def _state_words(entity: Entity) -> str:
        if not entity.available:
            return "non disponibile"
        kind, state = classify(entity), entity.state
        if kind in ("light", "switch", "fan", "media"):
            return participle("off" if state in ("off", "standby") else "on", entity)
        if state in ("open", "closed", "locked", "unlocked"):
            return participle(state, entity)
        return f"in stato «{state}»"

    @staticmethod
    def _done(action: Action, entities: list[Entity], moving: list[Entity]) -> str:
        names = [_clean(e.name) for e in entities]
        single, entity = len(entities) == 1, entities[0]
        kind = classify(entity)
        if action.expect == "pulse":
            return f"Impulso inviato a {join_names(names)}."
        if action.expect == "scene":
            return f"Scena {names[0]} attivata." if single else f"Scene attivate: {join_names(names)}."
        if moving and single:
            return f"{names[0]}: si sta {'aprendo' if action.expect == 'open' else 'chiudendo'}."
        if action.expect in ("on", "off", "open", "closed", "locked", "unlocked"):
            word = participle(action.expect, entity if single else None, plural=not single, kind=kind)
            if single:
                return f"{names[0]} {word}."
            if len(names) <= 5:
                return f"{join_names(names)} {word}."
            return f"{len(names)} {NOUN_PLURAL.get(kind, 'dispositivi')} {word}."
        suffix = {"position": "al {n} per cento", "brightness": "al {n} per cento", "temperature": "impostato a {n} gradi"}.get(action.expect)
        if suffix:
            return f"{join_names(names)} {suffix.format(n=number(action.target))}."
        return f"{join_names(names)}: fatto."
