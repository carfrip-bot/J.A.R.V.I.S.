"""Il giro completo nel server: frase, casa simulata, voce, cronologia privata, conferme. Esegui con: python -m unittest discover -s tests"""

import asyncio
import unittest
from unittest import mock

from jarvis import server
from jarvis.home.service import HomeService
from jarvis.home.simulator import HomeSimulator
from jarvis.memory import MemoryStore
from test_agenda_agent import temp_settings


class Socket:
    closed = False

    def __init__(self):
        self.messages = []

    async def send_json(self, message):
        self.messages.append(message)


class HomeTurnTests(unittest.IsolatedAsyncioTestCase):
    def make(self):
        settings, folder = temp_settings(self)
        self.sim = HomeSimulator()
        settings.update({"home_enabled": True, "home_url": "casa.local:8123", "home_token": self.sim.token}, save=False)
        with mock.patch.object(server, "AccountStore"):
            self.state = server.State(settings, MemoryStore(folder / "m.json"))

        async def sleep(seconds):
            self.sim.advance(seconds)

        self.state.home = HomeService(settings, http=self.sim, sleep=sleep)
        self.spoken, self.cloud_seen = [], []

        async def synthesize(text):
            self.spoken.append(text.strip())
            return {"audio": b"", "engine": "supertonic", "ms": 1, "warning": None}

        async def chat(history, system_prompt, notify=None):
            self.cloud_seen.append((str([m["content"] for m in history]), system_prompt))
            yield "Ecco fatto."

        async def nothing(prompt, history, notify=None, route=None):
            return None

        self.state.tts.synthesize, self.state.llm.stream, self.state.agent.reply = synthesize, chat, nothing
        self.turn = 0

    async def say(self, text):
        self.turn += 1
        start = len(self.spoken)
        await server.run_turn(self.state, Socket(), self.turn, text, True)
        await asyncio.gather(*self.state.tasks)
        self.last = " ".join(self.spoken[start:])  # la voce legge una frase alla volta: qui si rimette insieme

    async def test_a_command_is_executed_spoken_and_kept_out_of_the_cloud(self):
        self.make()
        await self.say("accendi la luce della cucina")
        self.assertEqual(self.sim.entities["light.cucina"]["state"], "on")
        self.assertEqual(self.last, "Luce cucina accesa.")
        self.assertEqual(self.cloud_seen, [])  # nessun modello è stato interpellato
        self.assertEqual(self.state.history[-2]["private"], "accendi la luce della cucina")
        self.assertNotIn("cucina", str(self.state.history[-1]["content"]))  # nella cronologia dei modelli resta solo una nota
        await self.say("raccontami una storia")
        history, system_prompt = self.cloud_seen[0]
        self.assertNotIn("cucina", history)
        self.assertIn("non dire mai di aver acceso", system_prompt)  # il modello non deve millantare azioni mai fatte
        self.assertIn("accendi la luce del soggiorno", system_prompt)

    async def test_the_confirmation_works_through_the_real_history(self):
        self.make()
        await self.say("apri il garage")
        self.assertEqual(self.last, "Vuoi davvero aprire Porta garage? Dimmi «sì» per confermare.")
        self.assertEqual(self.sim.entities["cover.garage"]["state"], "closed")
        await self.say("sì")
        self.assertEqual(self.sim.entities["cover.garage"]["state"], "open")
        self.assertEqual(self.last, "Porta garage aperta.")

    async def test_a_yes_after_other_talk_does_not_open_anything(self):
        self.make()
        await self.say("apri il garage")
        await self.say("raccontami una storia")
        await self.say("sì")
        self.assertEqual(self.sim.entities["cover.garage"]["state"], "closed")
        self.assertEqual(self.last, "Vuoi davvero aprire Porta garage? Dimmi «sì» per confermare.")

    async def test_ordinary_talk_does_not_touch_home_assistant(self):
        self.make()
        await self.say("accendi la luce della cucina")
        requests = self.sim.requests
        for phrase in ("che ore sono", "spegni il computer", "raccontami una storia", "come si accende una luce led"):
            await self.say(phrase)
        self.assertEqual(self.sim.requests, requests)
        self.assertEqual(len(self.cloud_seen), 4)

    async def test_disabled_home_leaves_the_chat_alone(self):
        self.make()
        self.state.settings.update({"home_enabled": False}, save=False)
        await self.say("accendi la luce della cucina")
        self.assertEqual(self.sim.entities["light.cucina"]["state"], "off")
        self.assertEqual(len(self.cloud_seen), 1)
        self.assertIn("La domotica non è collegata", self.cloud_seen[0][1])


class HomeAndAgendaTests(unittest.IsolatedAsyncioTestCase):
    """Casa e posta nella stessa conversazione, con l'agente vero: ogni «sì» e ogni testo vanno a chi li ha chiesti."""

    make_home, say = HomeTurnTests.make, HomeTurnTests.say

    def make(self):
        self.make_home()
        agent, self.sent = self.state.agent, []
        del agent.reply  # torna l'agente vero

        async def decide(prompt, history, pending_event=None, pending_email=None, web=None):
            if prompt.startswith("scrivi"):
                return [("prepara_email", {"destinatario": "anna@example.com"})]
            return [("prepara_email", {"oggetto": "Avviso", "testo": prompt})] if pending_email else []

        async def send_mail(to, subject, body, cc=""):
            self.sent.append(body)
            return "posta"

        agent.decide, agent.service.send_mail = decide, send_mail
        agent.service.writable_mail = lambda: [object()]
        agent._has_accounts = lambda: True

    async def test_yes_sends_the_mail_and_never_opens_the_gate(self):
        self.make()
        await self.say("apri il cancello")
        await self.say("scrivi a anna@example.com")
        await self.say("spegni le luci prima di uscire")  # è il testo appena chiesto, non un ordine
        await self.say("sì")
        await self.say("sì")
        self.assertEqual(self.sent, ["spegni le luci prima di uscire"])
        self.assertNotIn("switch", [call[0] for call in self.sim.calls])
        self.assertEqual(self.sim.calls, [])

    async def test_home_commands_work_again_once_the_text_has_been_given(self):
        self.make()
        await self.say("scrivi a anna@example.com")
        await self.say("arrivo alle otto")
        await self.say("accendi la luce della cucina")
        self.assertEqual(self.sim.entities["light.cucina"]["state"], "on")

if __name__ == "__main__":
    unittest.main()
