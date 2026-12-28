"""Il giro completo nel server: frase, casa simulata, voce, cronologia privata, conferme. Esegui con: python -m unittest discover -s tests"""

import asyncio
import re
import unittest
from unittest import mock

from jarvis import server
from jarvis.home.service import HomeService
from jarvis.home.simulator import HomeSimulator, _state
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
        calls = list(self.sim.calls)
        for phrase in ("che ore sono", "spegni il computer", "raccontami una storia", "come si accende una luce led"):
            await self.say(phrase)
        self.assertEqual(self.sim.calls, calls)  # nessun comando mandato alla casa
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

        async def decide(prompt, history, pending_event=None, pending_email=None, web=None, home=None):
            if home and prompt.startswith("accendi"):  # come il modello vero: un comando per la casa non è il testo della mail
                code = re.search(r"^(d\d+): Luce cucina,", home["context"], re.M).group(1)
                home["calls"].append(("comanda_casa", {"dispositivi": [code], "azione": "accendi"}))
                home["answered"] = True
                return []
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

class HomeChosenByTheModelTests(unittest.IsolatedAsyncioTestCase):
    """Il modello (finto) sceglie, il codice esegue e controlla."""

    make_home, say = HomeTurnTests.make, HomeTurnTests.say

    def make(self, choices, **settings):
        self.make_home()
        self.sim.entities["script.buonanotte"] = _state("script.buonanotte", "off", friendly_name="Buonanotte")
        self.state.settings.update({"agenda_ai": "cloud", **settings}, save=False)
        del self.state.agent.reply  # torna l'agente vero
        self.asked = []

        async def chat(model, messages, tools=None, temperature=None):
            prompt, system = messages[-1]["content"], messages[0]["content"]
            self.asked.append((prompt, system))

            def code(name):
                return re.search(rf"^(d\d+): {name},", system, re.M).group(1)

            calls = choices[prompt](code) if prompt in choices else []
            yield {"content": "" if calls else "NO", "tool_calls": [{"function": {"name": n, "arguments": a}} for n, a in calls]}

        self.state.agent.cloud_chat = chat

    def device(self, name, action, **more):
        return lambda code: [("comanda_casa", {"dispositivi": [code(name)], "azione": action, **more})]

    async def test_an_indirect_request_is_understood_and_checked(self):
        self.make({"qui in cucina non ci vedo": self.device("Luce cucina", "accendi")})
        await self.say("qui in cucina non ci vedo")
        self.assertEqual(self.sim.entities["light.cucina"]["state"], "on")
        self.assertEqual(self.last, "Luce cucina accesa.")
        self.assertEqual(self.state.history[-2]["private"], "qui in cucina non ci vedo")
        self.assertEqual(self.cloud_seen, [])  # nessuna seconda chiamata: la risposta la compone il codice

    async def test_the_gate_still_wants_a_yes_and_the_yes_skips_the_model(self):
        self.make({"fammi entrare in garage": self.device("Porta garage", "apri")})
        await self.say("fammi entrare in garage")
        self.assertIn("Vuoi davvero aprire Porta garage?", self.last)
        self.assertEqual(self.sim.entities["cover.garage"]["state"], "closed")
        await self.say("sì")
        self.assertEqual(self.sim.entities["cover.garage"]["state"], "open")
        self.assertEqual(len(self.asked), 1)

    async def test_a_routine_can_be_asked_in_other_words_and_key_phrases_skip_the_model(self):
        self.make({"sono stanco, vado a dormire": lambda code: [("avvia_routine", {"nome": "buonanotte"})]})
        await self.say("sono stanco, vado a dormire")
        await self.say("buonanotte")
        self.assertEqual([c[2]["entity_id"] for c in self.sim.calls], ["script.buonanotte"] * 2)
        self.assertEqual([prompt for prompt, _ in self.asked], ["sono stanco, vado a dormire"])

    async def test_later_is_never_done_now_and_unknown_codes_do_nothing(self):
        self.make({"accendi la cucina tra un'ora": self.device("Luce cucina", "accendi"),
                   "accendi quella cosa": lambda code: [("comanda_casa", {"dispositivi": ["d999"], "azione": "accendi"})]})
        for prompt in ("accendi la cucina tra un'ora", "accendi quella cosa"):
            await self.say(prompt)
        self.assertEqual(self.sim.calls, [])

    async def test_excluded_devices_are_not_even_shown(self):
        self.make({}, home_exclude="luce cucina")
        await self.say("che differenza c'è tra un lago e uno stagno")
        self.assertNotIn("Luce cucina", self.asked[0][1])
        self.assertIn("Porta garage", self.asked[0][1])
        self.assertEqual(self.sim.calls, [])
        self.assertEqual(len(self.cloud_seen), 1)  # non riguarda la casa: risponde la chat

    async def test_what_is_on_is_checked_on_every_device_of_that_kind(self):
        self.make({"che luci sono accese?": lambda code: [
            ("stato_casa", {"dispositivi": [code("Luce cucina"), code("Lampadario Soggiorno")], "filtro": "acceso"})]})
        await self.say("che luci sono accese?")
        for name in ("Lampada divano", "Lampada comodino"):  # accese, ma il modello non le aveva indicate
            self.assertIn(name, self.last)
        self.assertEqual(self.sim.calls, [])

    def test_optional_fields_of_the_tools_accept_null(self):
        from jarvis.home import assistant
        self.make({})
        catalog = asyncio.run(self.state.home._catalog())
        tools = {t["function"]["name"]: t["function"]["parameters"]["properties"] for t in assistant.toolbox(catalog, "", set())["tools"]}
        self.assertIn("null", tools["comanda_casa"]["valore"]["type"])
        self.assertIn(None, tools["stato_casa"]["filtro"]["enum"])

    async def test_without_the_model_the_words_still_work(self):
        self.make({})

        async def down(*args, **kwargs):
            raise RuntimeError("giù")
            yield

        self.state.agent.cloud_chat = down
        await self.say("accendi la luce della cucina")
        self.assertEqual(self.sim.entities["light.cucina"]["state"], "on")


if __name__ == "__main__":
    unittest.main()
