"""Instradamento delle frasi: chat generica, lettura diretta del parser o consultazione del modello.

Misura, su un corpus etichettato, quante volte JARVIS sceglie il percorso sbagliato. Gli errori pesano in modo diverso:
  - una frase generica letta come agenda (DIRECT) risponde con impegni mai chiesti: non deve succedere mai;
  - una richiesta su agenda o posta mandata alla chat resta senza risposta vera: solo i limiti dichiarati;
  - una frase generica che consulta il modello costa solo tempo: poche, e dichiarate.
"""

import unittest
from datetime import datetime
from zoneinfo import ZoneInfo

import routing_corpus as corpus
from jarvis.agenda.agent import AgendaAgent
from jarvis.agenda import intent

NOW = datetime(2026, 12, 14, 10, 0, tzinfo=ZoneInfo("Europe/Rome"))
PRIVATE = [{"role": "user", "content": "(domanda)", "private": "che impegni ho"}, {"role": "assistant", "content": "(risposta)", "private": "Oggi hai un impegno."}]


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

    def route(self, prompt, history=()):
        self.agent._private_at = __import__("time").monotonic()  # un seguito vale solo subito dopo una risposta privata
        if self.agent._direct_read(prompt):
            return "direct"
        return "consult" if self.agent._should_consult(prompt, list(history)) else "chat"

    def wrong(self, phrases, accepted, history=()):
        return [(p, self.route(p, history)) for p in phrases if self.route(p, history) not in accepted]

    def test_generic_phrases_never_read_the_calendar_by_mistake(self):
        self.assertEqual([p for p, r in self.wrong(corpus.CHAT, {"chat", "consult"}) if r == "direct"], [])

    def test_generic_phrases_rarely_cost_a_model_call(self):
        wasted = {p for p, r in self.wrong(corpus.CHAT, {"chat"})} - corpus.KNOWN_CHAT_TO_CONSULT
        self.assertEqual(wasted, set())

    def test_agenda_and_mail_requests_are_never_left_to_the_chat(self):
        missed = {p for p, r in self.wrong(corpus.AGENDA, {"direct", "consult"})} - corpus.KNOWN_AGENDA_TO_CHAT
        self.assertEqual(missed, set())

    def test_standard_requests_are_answered_by_the_parser_alone(self):
        self.assertEqual(self.wrong(corpus.DIRECT, {"direct"}), [])

    def test_writing_always_goes_through_the_model_never_the_reader(self):
        self.assertEqual(self.wrong(corpus.CONSULT, {"consult"}), [])

    def test_followups_stay_with_agenda_only_right_after_an_agenda_answer(self):
        self.assertEqual(self.wrong(corpus.FOLLOWUPS_AFTER_AGENDA, {"direct", "consult"}, PRIVATE), [])
        self.assertEqual(self.wrong(corpus.FOLLOWUPS_THAT_ARE_CHAT, {"chat"}, PRIVATE), [])
        # senza una risposta privata appena data, lo stesso «e domani?» è una frase come le altre
        self.agent._private_at = float("-inf")
        self.assertEqual(self.agent._should_consult("e venerdì", PRIVATE), False)

    def test_the_router_itself_is_cheap_even_on_pasted_text(self):
        import time

        text = "ho una mail da scrivere domani alle 9 per il cliente " * 400  # circa 20 000 caratteri
        started = time.perf_counter()
        for _ in range(5):
            self.route(text)
        self.assertLess((time.perf_counter() - started) / 5, 0.1)


if __name__ == "__main__":
    unittest.main()
