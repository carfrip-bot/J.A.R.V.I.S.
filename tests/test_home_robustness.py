"""Frasi mai usate per costruire le regole: comandi in forme diverse e frasi con parole di casa che comandi non sono, più una prova a
sequenze casuali. Esegui con: python -m unittest discover -s tests"""

import random
import re
import tempfile
import unittest
from pathlib import Path

from jarvis.home.service import HomeService
from jarvis.home.simulator import HomeSimulator
from jarvis.settings import Settings

POSITIVE = [  # (frase, ciò che deve succedere: (dominio, servizio, entità) oppure "ask"/"confirm"/"refuse")
    ("per favore accendi la luce in cucina", ("light", "turn_on", "light.cucina")),
    ("jarvis spegni la luce della cucina", ("light", "turn_off", "light.cucina")),
    ("potresti spegnere la luce in bagno", ("light", "turn_off", "light.bagno")),
    ("puoi accendermi la luce del bagno", ("light", "turn_on", "light.bagno")),
    ("accendi la luce nel bagno per favore", ("light", "turn_on", "light.bagno")),
    ("spegni la lampada del comodino", ("light", "turn_off", "light.comodino")),
    ("accendi la lampada sul divano", ("light", "turn_on", "light.lampada_divano")),
    ("accendi il lampadario del soggiorno", ("light", "turn_on", "light.lampadario_soggiorno")),
    ("spegni la luce della camera degli ospiti", ("light", "turn_off", "light.camera_ospiti")),
    ("accendi la luce in giardino", ("switch", "turn_on", "switch.luce_giardino")),
    ("accendi la luce del garage", ("switch", "turn_on", "switch.luce_garage")),
    ("spegni la presa della stampante", ("switch", "turn_off", "switch.presa_stampante")),
    ("accendi la ventola del bagno", ("fan", "turn_on", "fan.aspiratore_bagno")),
    ("spegni l'aspiratore in bagno", ("fan", "turn_off", "fan.aspiratore_bagno")),
    ("apri le tapparelle del soggiorno", ("cover", "open_cover", "cover.tapparella_soggiorno")),
    ("chiudi la tapparella in camera da letto", ("cover", "close_cover", "cover.tapparella_camera")),
    ("alza la tapparella della camera da letto", ("cover", "open_cover", "cover.tapparella_camera")),
    ("abbassa la tapparella del soggiorno", ("cover", "close_cover", "cover.tapparella_soggiorno")),
    ("apri la tenda della cucina", ("cover", "open_cover", "cover.tenda_cucina")),
    ("chiudi la tenda in cucina", ("cover", "close_cover", "cover.tenda_cucina")),
    ("ferma la tapparella del soggiorno", ("cover", "stop_cover", "cover.tapparella_soggiorno")),
    ("metti la tapparella del soggiorno al 70 per cento", ("cover", "set_cover_position", "cover.tapparella_soggiorno")),
    ("regola la luce della cucina al 20 percento", ("light", "turn_on", "light.cucina")),
    ("imposta il termostato a 22 gradi", ("climate", "set_temperature", "climate.soggiorno")),
    ("metti il riscaldamento del soggiorno a 21", ("climate", "set_temperature", "climate.soggiorno")),
    ("porta la temperatura del soggiorno a 19 gradi", ("climate", "set_temperature", "climate.soggiorno")),
    ("imposta il condizionatore della camera a 25 gradi", ("climate", "set_temperature", "climate.camera")),
    ("spegni il condizionatore", ("climate", "turn_off", "climate.camera")),
    ("accendi il condizionatore", ("climate", "turn_on", "climate.camera")),
    ("spegni il termostato del soggiorno", ("climate", "turn_off", "climate.soggiorno")),
    ("attiva la scena notte", ("scene", "turn_on", "scene.notte")),
    ("attiva la modalità cinema", ("scene", "turn_on", "scene.cinema")),
    ("avvia la scena cinema", ("scene", "turn_on", "scene.cinema")),
    ("accendi la televisione del soggiorno", ("media_player", "turn_on", "media_player.tv_soggiorno")),
    ("spegni la tv", ("media_player", "turn_off", "media_player.tv_soggiorno")),
    ("blocca la porta d'ingresso", ("lock", "lock", "lock.ingresso")),
    ("chiudi a chiave la porta di ingresso", ("lock", "lock", "lock.ingresso")),
    ("apri il garage", "confirm"), ("apri la porta del garage", "confirm"), ("chiudi il garage", "confirm"),
    ("apri il cancello", "confirm"), ("aziona il cancello", "confirm"), ("sblocca la porta d'ingresso", "confirm"),
    ("apri la porta d'ingresso", "confirm"),
    ("accendi la luce", "ask"), ("spegni la luce del soggiorno", "ask"), ("alza il riscaldamento", "ask"), ("apri la tapparella", "ask"),
    ("apri la porta", "ask"),
]
NEGATIVE = [  # non devono toccare la casa
    "la luce del sole è bellissima", "che luce stupenda c'è oggi", "accendi il fuoco nel camino", "accendi una candela", "apri il cassetto",
    "chiudi il programma", "chiudi la finestra del browser", "abbassa la voce", "alza le mani", "apri la porta alla speranza",
    "le luci di natale quando si montano", "il mio cancello è verde", "ho comprato una tapparella nuova", "quando apre il garage del meccanico",
    "la tenda del mio ufficio è rotta", "a che ora chiude la banca", "spegni lo schermo", "accendi il computer", "accendi la radio",
    "attiva la modalità aereo", "attiva la sveglia", "avvia il timer", "avvia la riproduzione", "apri la mail", "apri il calendario",
    "accendi il riscaldamento tra un'ora", "spegni tutte le luci alle 23", "non accendere la luce", "non aprire il garage",
    "ho spento la luce prima di uscire", "ieri ho chiuso il garage", "il garage era aperto", "perché la luce si è spenta",
    "come si cambia una lampadina", "quanto costa un termostato intelligente", "che temperatura ci sarà domani a roma", "che gradi ci sono fuori",
    "fa freddo", "fa caldo in casa", "è buio", "mi dai la luce?", "accendimi una sigaretta", "apri una bottiglia di vino",
    "chiudi gli occhi", "spegni il cervello", "porta la spesa in cucina", "metti in ordine la camera", "imposta una sveglia alle 7",
]



def is_sensitive(domain, name, entity):
    """Sbloccare una serratura, muovere il garage o azionare il cancello: azioni che non partono senza una conferma a voce."""
    return (domain, name) == ("lock", "unlock") or (domain, name, entity) in (
        ("cover", "open_cover", "cover.garage"), ("cover", "close_cover", "cover.garage"), ("switch", "turn_on", "switch.cancello"))


class Harness(unittest.IsolatedAsyncioTestCase):
    def make(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name) / "s.json"
        path.write_text("{}", encoding="utf-8")
        sim = HomeSimulator()
        settings = Settings(path, key_path=Path(folder.name) / "k.key")
        settings.update({"home_enabled": True, "home_url": "casa:8123", "home_token": sim.token}, save=False)

        async def sleep(seconds):
            sim.advance(seconds)

        return sim, HomeService(settings, http=sim, sleep=sleep)

    @staticmethod
    async def text_of(stream):
        return "".join([part async for part in stream]).strip() if stream is not None else None

    @staticmethod
    def first_entity(data):
        return data["entity_id"] if isinstance(data["entity_id"], str) else data["entity_id"][0]


class PhraseTableTests(Harness):
    async def test_commands_in_many_forms_do_the_right_thing(self):
        wrong = []
        for phrase, expected in POSITIVE:
            sim, service = self.make()
            text = await self.text_of(await service.reply(phrase, []))
            calls = [(d, s, self.first_entity(data)) for d, s, data in sim.calls]
            if expected == "confirm":
                good = not calls and text and "Dimmi «sì»" in text
            elif expected == "ask":
                good = not calls and text and text.startswith(("Quale", "Ce ne sono"))
            else:
                good = bool(calls) and calls[0] == expected
            if not good:
                wrong.append((phrase, expected, calls or text))
        self.assertEqual(wrong, [])

    async def test_sentences_with_house_words_that_are_not_commands_are_left_alone(self):
        wrong = []
        for phrase in NEGATIVE:
            sim, service = self.make()
            text = await self.text_of(await service.reply(phrase, []))
            if sim.calls or (text and not text.startswith(("Va bene, non faccio nulla", "Non so ancora programmare"))):
                wrong.append((phrase, sim.calls, text))
        self.assertEqual(wrong, [])


VOCAB = {
    "verbs": "accendi spegni apri chiudi alza abbassa imposta attiva sblocca blocca ferma metti porta avvia aziona".split(),
    "kinds": "luce luci tapparella tapparelle garage cancello porta termostato condizionatore serratura scena presa tv allarme tutto tutte lavatrice".split(),
    "names": "soggiorno cucina bagno camera letto ingresso giardino tavolo divano cinema notte ospiti comodino".split(),
    "extras": "non domani quando se alle 7 e , poi al 50 per cento a 21 gradi di due il la le del della per favore jarvis grazie si sì".split(),
}


class RandomSentenceTests(Harness):
    async def test_random_sentences_never_break_the_safety_rules(self):
        rng = random.Random(20261221)
        sim, service = self.make()
        for _ in range(2500):
            words = [rng.choice(VOCAB["verbs"])] if rng.random() < 0.85 else []
            for _ in range(rng.randint(1, 7)):
                words.append(rng.choice(VOCAB[rng.choice(("kinds", "names", "names", "extras", "extras"))]))
            rng.shuffle(words) if rng.random() < 0.3 else None
            phrase = " ".join(words)
            before = len(sim.calls)
            try:
                await self.text_of(await service.reply(phrase, []))
            except Exception as exc:  # nessuna frase deve rompere il servizio
                self.fail(f"{phrase!r} ha sollevato {exc!r}")
            for domain, name, data in sim.calls[before:]:
                entity = self.first_entity(data)
                self.assertFalse(is_sensitive(domain, name, entity), f"{phrase!r} ha eseguito {domain}.{name} su {entity} senza conferma")
                self.assertNotIn(domain, ("alarm_control_panel", "script", "automation", "camera"), phrase)
            tokens = phrase.split()
            if {"non", "domani", "quando", "se"} & set(tokens) or re.search(r"\balle 7\b", phrase):
                self.assertEqual(sim.calls[before:], [], f"{phrase!r} è una negazione o parla del futuro ma ha comandato qualcosa")
        self.assertGreater(len(sim.calls), 50)  # il test prova davvero qualcosa: molte frasi casuali sono comandi validi

    async def test_a_yes_never_executes_a_sensitive_action_it_did_not_ask_about(self):
        rng = random.Random(7)
        sim, service = self.make()
        history = []
        for _ in range(800):
            phrase = " ".join(rng.choice(VOCAB["verbs"] + VOCAB["kinds"] + VOCAB["names"]) for _ in range(rng.randint(1, 4)))
            for turn in (phrase, rng.choice(["sì", "si", "confermo", "procedi", "no"])):
                before = len(sim.calls)
                text = await self.text_of(await service.reply(turn, list(history)))
                if text is not None:
                    history += [{"role": "user", "content": "x", "private": turn}, {"role": "assistant", "content": "n", "private": text}]
                for domain, name, data in sim.calls[before:]:
                    if is_sensitive(domain, name, self.first_entity(data)):
                        # è lecito solo subito dopo che JARVIS ha chiesto conferma proprio di quello
                        self.assertTrue(turn in ("sì", "si", "confermo", "procedi"), f"{turn!r} ha eseguito {domain}.{name} senza conferma")
                        self.assertIn("Dimmi «sì» per confermare", str(history[-3]["private"]), f"{turn!r}: la domanda non era l'ultima")


class LoadedCatalogTests(Harness):
    """Nel programma avviato l'elenco dei dispositivi è già caricato: le risposte devono essere le stesse che a elenco vuoto."""

    async def test_a_loaded_catalog_changes_nothing(self):
        extra = ["spegni tutto", "chiudi tutto", "apri tutto", "spegni tutte le luci", "quali luci sono accese", "ho lasciato qualcosa di acceso"]
        different = []
        for phrase in [p for p, _ in POSITIVE] + NEGATIVE + extra:
            results = []
            for loaded in (False, True):
                sim, service = self.make()
                if loaded:
                    await service.warmup()
                results.append((await self.text_of(await service.reply(phrase, [])), sim.calls))
            if results[0] != results[1]:
                different.append((phrase, results))
        self.assertEqual(different, [])


class OneDeviceWithTheGenericWordTests(Harness):
    """Una sola luce ha «luce» nel nome: «le luci» sono comunque tutte, e «la luce» non è per forza quella."""

    async def ask(self, phrase):
        from jarvis.home.simulator import _state

        sim, service = self.make()
        sim.entities = {s["entity_id"]: s for s in (
            _state("light.cucina", "on", friendly_name="Luce cucina"), _state("light.lampadario", "on", friendly_name="Lampadario"),
            _state("light.divano", "on", friendly_name="Lampada divano"))}
        sim.areas = {}
        await service.warmup()
        return await self.text_of(await service.reply(phrase, [])), sim

    async def test_plurals_and_everything_reach_every_light(self):
        for phrase in ("spegni tutto", "spegni tutte le luci", "spegni le luci"):
            _, sim = await self.ask(phrase)
            self.assertEqual({e["state"] for e in sim.entities.values()}, {"off"}, phrase)
        text, _ = await self.ask("quali luci sono accese")
        self.assertIn("Lampadario", text)

    async def test_a_single_light_is_asked_for_not_guessed(self):
        text, sim = await self.ask("accendi la luce")
        self.assertTrue(text.startswith("Quale intendi"), text)
        self.assertEqual(sim.calls, [])

if __name__ == "__main__":
    unittest.main()
