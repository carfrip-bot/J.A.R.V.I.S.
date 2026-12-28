"""Frasi chiave che avviano script («buonanotte», «vediamo un film»). Esegui con: python -m unittest discover -s tests"""

import json
import unittest

from jarvis.home.routines import match
from jarvis.home.simulator import HomeSimulator, _state
from jarvis.settings import DEFAULTS, Settings
from test_home_service import HomeCase

RULES = DEFAULTS["home_routines"]


def house():
    sim = HomeSimulator()
    for name in ("buonanotte", "cinema", "tv_spegni"):
        entity = _state(f"script.{name}", "off", friendly_name=name)
        sim.entities[entity["entity_id"]] = entity
    return sim


class MatchTests(unittest.TestCase):
    def test_key_phrases(self):
        for phrase, script in [
            ("Buonanotte", "buonanotte"), ("buona notte Jarvis", "buonanotte"), ("Jarvis, vediamo un film!", "cinema"),
            ("accendi la televisione", "tv_accendi+script.soundbar_accendi"), ("puoi spegnere la tv?", "tv_spegni"),
            ("spegni la TV in soggiorno", "tv_spegni"),
        ]:
            self.assertEqual(match(phrase, RULES), f"script.{script}", phrase)

    def test_only_the_whole_phrase_counts(self):
        for phrase in ("non spegnere la tv", "domani vediamo un film", "scrivi a Marco buonanotte", "che film vediamo?",
                       "spegni la tv alle 23"):
            self.assertIsNone(match(phrase, RULES), phrase)

    def test_only_scripts_and_scenes(self):
        self.assertIsNone(match("apri tutto", "apri tutto = lock.ingresso"))


class RoutineTests(HomeCase):
    async def test_goodnight_starts_the_script(self):
        talk = self.build(house())
        self.assertEqual(await talk.say("buonanotte"), ["Ho avviato «buonanotte»."])
        self.assertEqual(self.last_call(), ("script", "turn_on", {"entity_id": "script.buonanotte"}))

    async def test_missing_script_leaves_the_phrase_alone(self):
        talk = self.build()
        self.assertIsNone(await talk.say("buonanotte"))
        self.assertEqual(await talk.say("attiva la scena cinema"), ["Scena Cinema attivata."])

    async def test_doubled_names_are_said_once(self):
        sim = HomeSimulator()
        sim.entities["switch.x"] = _state("switch.x", "off", friendly_name="Lampada studio Lampada studio")
        talk = self.build(sim)
        self.assertEqual(await talk.say("accendi la lampada studio"), ["Lampada studio accesa."])


SCENES = {"scene.soggiorno_luce_ambiente_cena": "Luce Ambiente Cena", "scene.cucina_luce_ambiente_cucina": "Luce Ambiente Cucina",
          "scene.soggiorno_luci_normali_sala": "Luci Normali Sala"}


def scenes_house():
    sim = house()
    for entity_id, name in SCENES.items():
        sim.entities[entity_id] = _state(entity_id, "2026-12-01T20:00:00+00:00", friendly_name=name)
    for name in ("luce_ambiente_cena", "luce_ambiente_film", "luce_soggiorno_normale"):
        sim.entities[f"script.{name}"] = _state(f"script.{name}", "off", friendly_name=name.replace("_", " ").title())
    entity = _state("script.soundbar_accendi", "off", friendly_name="Soundbar accendi")
    sim.entities["script.soundbar_accendi"] = entity
    sim.entities["script.tv_accendi"] = _state("script.tv_accendi", "off", friendly_name="TV accendi")
    return sim


class HouseRulesTests(HomeCase):
    async def started(self, phrase):
        talk = self.build(scenes_house())
        reply = await talk.say(phrase)
        return reply, [data["entity_id"] for _, _, data in self.sim.calls]

    async def test_tv_never_alone(self):
        reply, calls = await self.started("accendi la tv")
        self.assertEqual(calls, ["script.tv_accendi", "script.soundbar_accendi"])
        self.assertEqual(reply, ["Ho avviato «TV accendi» e «Soundbar accendi»."])

    async def test_dinner_and_kitchen(self):
        for phrase in ("mangiamo", "È ora di cena!", "luci più calde", "un po' di atmosfera"):
            self.assertEqual((await self.started(phrase))[1], ["script.luce_ambiente_cena"], phrase)
        for phrase in ("cucina", "accendi cucina", "accendi luce cucina", "accendi le luci della cucina", "accendi la luce in cucina"):
            self.assertEqual((await self.started(phrase))[1], ["scene.cucina_luce_ambiente_cucina"], phrase)

    async def test_some_lights_means_the_normal_scene(self):
        for phrase in ("luci", "accendi le luci", "puoi accendere le luci per favore", "accendimi le lampade",
                       "accendi un po' di luci", "accendi qualche luce", "accendi le luci del soggiorno"):
            self.assertEqual((await self.started(phrase))[1], ["script.luce_soggiorno_normale"], phrase)

    async def test_named_lights_stay_normal(self):
        for phrase in ("accendi tutte le luci", "accendi le luci in camera", "spegni le luci",
                       "spegni la luce della cucina"):
            calls = (await self.started(phrase))[1]
            self.assertFalse([c for c in calls if "scene." in str(c) or "script." in str(c)], phrase)
            self.assertTrue(calls, phrase)

    async def test_an_answer_to_a_question_is_not_a_key_phrase(self):
        talk = self.build(scenes_house())
        self.assertIn("?", (await talk.say("accendi la luce"))[0])
        await talk.say("cucina")
        self.assertEqual([c for c in self.sim.calls if c[0] == "scene"], [])

    async def test_bedtime(self):
        for phrase in ("letto", "andiamo a letto", "Andiamo a dormire, Jarvis"):
            sim = scenes_house()
            sim.entities["script.letto"] = _state("script.letto", "off", friendly_name="Letto")
            talk = self.build(sim)
            self.assertEqual(await talk.say(phrase), ["Ho avviato «Letto»."], phrase)
            self.assertEqual([data["entity_id"] for _, _, data in self.sim.calls], ["script.letto"], phrase)

    def test_old_saved_default_is_upgraded(self):
        from jarvis.settings import OLD_DEFAULTS
        self.build()
        for old in OLD_DEFAULTS["home_routines"]:
            self.settings.path.write_text(json.dumps({"home_routines": old}), encoding="utf-8")
            upgraded = Settings(self.settings.path, key_path=self.settings.path.with_name("master.key"))
            self.assertEqual(upgraded["home_routines"], DEFAULTS["home_routines"])
        for old in OLD_DEFAULTS["home_exclude"]:
            self.settings.path.write_text(json.dumps({"home_exclude": old}), encoding="utf-8")
            upgraded = Settings(self.settings.path, key_path=self.settings.path.with_name("master.key"))
            self.assertEqual(upgraded["home_exclude"], DEFAULTS["home_exclude"])


class AbatJourTests(HomeCase):
    """La presa si chiama «Bajour», ma chi trascrive scrive «abat jour»."""

    def bajour_house(self):
        sim = house()
        sim.entities["switch.bajour"] = _state("switch.bajour", "off", friendly_name="Bajour")
        return sim

    async def test_every_spelling_reaches_the_plug(self):
        for phrase in ("accendi la bajour", "accendi l'abat jour", "Accendi l'abat-jour.", "accendi l'abajur", "accendi la bagiù",
                       "accendi l'abbajour"):
            talk = self.build(self.bajour_house())
            await talk.say(phrase)
            self.assertEqual([data["entity_id"] for _, _, data in self.sim.calls], ["switch.bajour"], phrase)
