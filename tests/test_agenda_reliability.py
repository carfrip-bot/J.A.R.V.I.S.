"""Affidabilità dell'agente: bozze, scadenze, percorso veloce e frasi che non devono essere scambiate. Esegui con: python -m unittest discover -s tests"""

import time
import unittest
from unittest import mock

from jarvis.agenda import agent as agent_module
from jarvis.agenda.agent import AgendaAgent
from jarvis.agenda.models import Event
from jarvis.llm import LLMError
from test_agenda_agent import FakeChat, FakeService, at, call, drain, say, temp_settings

DRAFT_CALL = call("prepara_email", destinatario="luca@example.com", oggetto="Riunione", testo="Confermo la riunione di domani.")


def shown(preview):
    """La cronologia come la vede il server dopo una bozza mostrata."""
    return [{"role": "user", "content": "x", "private": "scrivi a luca"}, {"role": "assistant", "content": "nota", "private": preview}]


class DraftTests(unittest.IsolatedAsyncioTestCase):
    def make(self, *replies):
        settings, _ = temp_settings(self)
        chat = FakeChat(*replies)
        agent = AgendaAgent(FakeService(settings), settings, chat=chat)
        agent.service.writable_mail = lambda: [object()]
        self.sent = []

        async def send_mail(*args):
            self.sent.append(args)
            return "Google"

        agent.service.send_mail = send_mail
        return agent, chat

    async def draft(self, agent):
        return await drain(await agent.reply("scrivi una mail a luca@example.com per confermare la riunione", []))

    async def test_an_incomplete_draft_can_never_be_sent_by_saying_yes(self):
        agent, _ = self.make([call("prepara_email", destinatario="luca@example.com", oggetto="", testo="")])
        question = await drain(await agent.reply("scrivi una mail a luca@example.com", []))
        self.assertIn("oggetto", question)
        again = await drain(await agent.reply("ok", shown(question)))  # «ok» a una domanda, non a una bozza
        self.assertEqual(self.sent, [])
        self.assertIn("oggetto", again)

    async def test_a_yes_that_does_not_follow_the_draft_asks_again_instead_of_sending(self):
        agent, _ = self.make([DRAFT_CALL])
        preview = await self.draft(agent)
        elsewhere = shown(preview) + [{"role": "user", "content": "x", "private": ""}, {"role": "assistant", "content": "Alle tre.", }]
        again = await drain(await agent.reply("sì", elsewhere))  # dopo la bozza si è parlato d'altro
        self.assertEqual(self.sent, [])
        self.assertIn("Vuoi che la invii?", again)
        await drain(await agent.reply("sì", shown(again)))  # riletta la bozza, la conferma vale
        self.assertEqual(len(self.sent), 1)

    async def test_a_forgotten_draft_expires(self):
        agent, _ = self.make([DRAFT_CALL])
        preview = await self.draft(agent)
        with mock.patch.object(agent_module.time, "monotonic", return_value=time.monotonic() + agent_module.PENDING_TTL_S + 5):
            await agent.reply("ciao", [])  # primo turno dopo la scadenza
            self.assertIsNone(agent._pending_email)
            self.assertIsNone(await agent.reply("sì", shown(preview)))  # nessuna bozza: è una frase come le altre
        self.assertEqual(self.sent, [])

    async def test_an_unrelated_question_is_not_hijacked_by_the_pending_draft(self):
        agent, chat = self.make([DRAFT_CALL], [say("NO")])
        preview = await self.draft(agent)
        self.assertIsNone(await agent.reply("che tempo fa domani?", shown(preview)))  # risponde la chat
        self.assertIsNotNone(agent._pending_email)  # la bozza resta, fino alla scadenza
        await drain(await agent.reply("sì", shown(preview)))
        self.assertEqual(len(self.sent), 1)

    async def test_no_discards_and_a_model_failure_does_not_trap_the_user(self):
        agent, _ = self.make([DRAFT_CALL], LLMError("spento"))
        preview = await self.draft(agent)
        self.assertIsNone(await agent.reply("raccontami una storia", shown(preview)))  # modello giù: la chat risponde
        self.assertIn("scartato", await drain(await agent.reply("no", shown(preview))))
        self.assertIsNone(agent._pending_email)
        self.assertEqual(self.sent, [])

    async def test_writing_a_text_is_not_a_send_request(self):
        settings, _ = temp_settings(self)
        # nessun account può inviare; il modello propone comunque un invio, che va scartato
        agent = AgendaAgent(FakeService(settings), settings, chat=FakeChat(*[[DRAFT_CALL]] * 3))
        for phrase in ("scrivimi un'email di dimissioni", "scrivi una mail di presentazione per un lavoro", "componi un messaggio di auguri"):
            self.assertIsNone(await agent.reply(phrase, []), phrase)
        refused = await drain(await agent.reply("scrivi una mail a luca@example.com per dirgli che arrivo", []))
        self.assertIn("Google OAuth", refused)  # qui l'invio è chiaro: si spiega perché non si può


class FastPathTests(unittest.IsolatedAsyncioTestCase):
    def make(self, *replies, **data):
        settings, _ = temp_settings(self)
        chat = FakeChat(*replies)
        return AgendaAgent(FakeService(settings, **data), settings, chat=chat), chat

    async def test_a_named_day_is_understood_by_the_model(self):
        agent, chat = self.make([call("leggi_calendario", da="2026-12-17", a="2026-12-17")], [say("Sì, dopo le 16.")],
                                events=[Event("Riunione", at(17, 15), at(17, 16))])
        answer = await drain(await agent.reply("sono libero giovedì pomeriggio?", []))
        self.assertEqual(answer.strip(), "Sì, dopo le 16.")
        self.assertEqual(len(chat.requests), 2)
        self.assertIn("Riunione", chat.requests[1][0][1]["content"])

    async def test_unclear_period_still_asks_the_model_to_choose(self):
        agent, chat = self.make([call("leggi_calendario", cerca="dentista")], [say("Il 22.")], events=[Event("Dentista", at(22, 9), at(22, 10))])
        await drain(await agent.reply("quando è il mio dentista", []))
        self.assertEqual(len(chat.requests), 2)

    async def test_with_the_model_down_the_fast_path_falls_back_to_the_plain_lines(self):
        agent, chat = self.make(LLMError("spento"), events=[Event("Riunione", at(17, 15), at(17, 16))])
        first = await drain(await agent.reply("sono libero giovedì?", []))
        self.assertIn("Riunione", first)  # i dati si leggono comunque
        second = await drain(await agent.reply("sono libero giovedì?", []))
        self.assertIn("Riunione", second)
        self.assertEqual(len(chat.requests), 1)  # il modello fermo non viene richiamato a ogni frase

    async def test_calendar_writes_are_never_read_back_as_the_day_list(self):
        agent, chat = self.make([call("proponi_evento", titolo="Cena", data="2026-12-19", ora_inizio="20:00")])
        agent.service.writable_calendars = lambda: [object()]
        for phrase in ("metti in agenda la cena con anna sabato alle 20", "segna il medico lunedì alle 9", "ricordami domani alle 8 di chiamare il notaio"):
            self.assertFalse(agent._direct_read(phrase), phrase)
            self.assertEqual(agent._fast_calls(phrase), None, phrase)

    async def test_availability_questions_do_not_teach_the_parser_a_plain_day_list(self):
        from jarvis.agenda import intent

        agent, _ = self.make([say("Sì.")], events=[])
        await drain(await agent.reply("sono libero domani?", []))
        self.assertIsNone(intent.detect("sono libero domani?", at(14, 10).date()))  # la prossima volta risponde ancora il modello

    async def test_generic_phrases_with_agenda_words_are_left_to_the_chat(self):
        agent, _ = self.make(*[[say("NO")]] * 5)
        for phrase in ("spiegami cos'è un'agenda digitale", "come si organizza una riunione efficace", "che differenza c'è tra mail e pec",
                       "chi ha scritto la divina commedia", "il mio impegno è migliorare"):
            self.assertIsNone(await agent.reply(phrase, []), phrase)


if __name__ == "__main__":
    unittest.main()
