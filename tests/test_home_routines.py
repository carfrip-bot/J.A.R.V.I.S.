"""Frasi chiave che avviano script («buonanotte», «vediamo un film»). Esegui con: python -m unittest discover -s tests"""

import unittest

from jarvis.home.routines import match
from jarvis.home.simulator import HomeSimulator, _state
from jarvis.settings import DEFAULTS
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
            ("accendi la televisione", "tv_accendi"), ("puoi spegnere la tv?", "tv_spegni"), ("spegni la TV in soggiorno", "tv_spegni"),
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
