"""Che cosa JARVIS decide da solo, senza modello, su un corpus etichettato.

Il resto lo capisce il modello: la sua precisione si misura con tools/measure_routing.py. Qui si controlla che il parser
non risponda con agenda o posta a frasi che non le chiedono, e che le richieste inequivocabili restino immediate.
"""

import unittest
from datetime import datetime
from zoneinfo import ZoneInfo

import routing_corpus as corpus
from jarvis.agenda.agent import AgendaAgent
from jarvis.agenda import agent as agent_module, intent

NOW = datetime(2026, 12, 14, 10, 0, tzinfo=ZoneInfo("Europe/Rome"))


class FakeService:
    def now(self):
        return NOW

    def summary(self):
        return {"calendars": 1, "mail": 1}


class RoutingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import tempfile
        from pathlib import Path
        from unittest import mock

        cls._dir = tempfile.TemporaryDirectory()
        cls._patch = mock.patch.object(intent, "PARSER_ALIASES_FILE", Path(cls._dir.name) / "aliases.json")
        cls._patch.start()
        intent._ALIAS_CACHE, intent._ALIAS_MTIME = {}, -1
        cls.agent = AgendaAgent(FakeService(), {"agenda_ai": "local", "ollama_model": "x"})

    @classmethod
    def tearDownClass(cls):
        cls._patch.stop()
        cls._dir.cleanup()
        intent._ALIAS_CACHE, intent._ALIAS_MTIME = {}, -1

    def read_by_parser(self, phrases):
        return [p for p in phrases if self.agent._clear_read(p)]

    def test_generic_phrases_never_read_the_calendar_by_mistake(self):
        self.assertEqual(self.read_by_parser(corpus.CHAT + corpus.FOLLOWUPS_THAT_ARE_CHAT), [])

    def test_writing_is_never_taken_for_a_reading(self):
        self.assertEqual(self.read_by_parser(corpus.CONSULT), [])

    def test_standard_requests_that_name_calendar_or_mail_need_no_model(self):
        named = [p for p in corpus.DIRECT if agent_module._OWN_TERMS.search(intent.normalize(p))]
        self.assertGreater(len(named), 20)
        self.assertEqual([p for p in named if not self.agent._clear_read(p)], [])

    def test_world_requests_are_left_to_the_model(self):
        for phrase in ("dimmi le notizie di oggi", "dimmi il meteo di domani", "cosa ho mangiato oggi"):
            self.assertFalse(self.agent._clear_read(phrase), phrase)

    def test_the_router_itself_is_cheap_even_on_pasted_text(self):
        import time

        text = "ho una mail da scrivere domani alle 9 per il cliente " * 400  # circa 20 000 caratteri
        started = time.perf_counter()
        for _ in range(5):
            self.agent._clear_read(text)
        self.assertLess((time.perf_counter() - started) / 5, 0.1)


if __name__ == "__main__":
    unittest.main()
