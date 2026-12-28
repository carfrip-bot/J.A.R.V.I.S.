"""Richieste libere su agenda e posta, con modelli simulati. Esegui con: python -m unittest discover -s tests"""

import asyncio
import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest import mock
from zoneinfo import ZoneInfo

from jarvis import llm, server
from jarvis.agenda import intent, sources
from jarvis.agenda.agent import AgendaAgent, annotate_dates, free_slots, period
from jarvis.agenda.mailtext import message_text, tidy
from jarvis.agenda.models import Event, MailItem, MailSummary
from jarvis.agenda.service import AgendaService
from jarvis.llm import LLMError
from jarvis.memory import MemoryStore
from jarvis.settings import Settings

ROME = ZoneInfo("Europe/Rome")
NOW = datetime(2026, 12, 14, 10, 0, tzinfo=ROME)  # lunedì
TODAY = NOW.date()


# I test non devono toccare gli alias veri del parser (jarvis_parser_aliases.json): prima li riempivano di frasi di prova
# e il risultato dipendeva da quante volte la suite era già stata eseguita.
_alias_dir = _alias_patch = None


def setUpModule():
    global _alias_dir, _alias_patch
    _alias_dir = tempfile.TemporaryDirectory()
    _alias_patch = mock.patch.object(intent, "PARSER_ALIASES_FILE", Path(_alias_dir.name) / "aliases.json")
    _alias_patch.start()
    intent._ALIAS_CACHE, intent._ALIAS_MTIME = {}, -1


def tearDownModule():
    _alias_patch.stop()
    _alias_dir.cleanup()
    intent._ALIAS_CACHE, intent._ALIAS_MTIME = {}, -1


def at(day, hour, minute=0):
    return datetime(2026, 12, day, hour, minute, tzinfo=ROME)


def temp_settings(case):
    folder = tempfile.TemporaryDirectory()
    case.addCleanup(folder.cleanup)
    path = Path(folder.name) / "s.json"
    path.write_text("{}", encoding="utf-8")
    settings = Settings(path, key_path=Path(folder.name) / "master.key")
    settings.update({"timezone": "Europe/Rome"}, save=False)
    # Alias del parser nuovi per ogni test: quello che un test fa imparare non deve cambiare il percorso di un altro.
    patcher = mock.patch.object(intent, "PARSER_ALIASES_FILE", Path(folder.name) / "aliases.json")
    patcher.start()
    case.addCleanup(patcher.stop)
    intent._ALIAS_CACHE, intent._ALIAS_MTIME = {}, -1
    return settings, Path(folder.name)


def call(name, **args):
    return {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": name, "arguments": args}}]}


def say(text):
    return {"role": "assistant", "content": text}


class FakeChat:
    """Una risposta preparata per ogni chiamata al modello; ricorda che cosa gli è stato chiesto."""

    def __init__(self, *replies):
        self.replies, self.requests, self.closed_early = list(replies), [], 0

    async def __call__(self, model, messages, tools=None, temperature=None):
        self.requests.append((messages, tools))
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        for index, message in enumerate(reply):
            try:
                yield message
            except GeneratorExit:
                self.closed_early += index < len(reply) - 1
                raise


class Box:
    """Una casella finta che sa restituire il testo delle mail."""

    def __init__(self, texts):
        self.texts, self.asked = texts, []

    async def body(self, ref):
        self.asked.append(ref)
        return self.texts[ref]


class FakeService(AgendaService):
    def __init__(self, settings, events=(), mails=(), errors=(), accounts=True):
        super().__init__(None, settings, http=object(), clock=lambda tz: NOW)
        self.events, self.mails, self.errors, self.accounts_present = list(events), list(mails), list(errors), accounts

    def summary(self):
        return {"calendars": int(self.accounts_present), "mail": int(self.accounts_present)}

    def sources(self, capability):
        return []

    async def calendar(self, start, end):
        if not self.accounts_present:
            return [], [], 0
        return [e for e in self.events if e.end > start and e.start < end], self.errors, 1

    async def mail(self, now):
        if not self.accounts_present:
            return MailSummary([], 0), [], 0
        return MailSummary([m for m in self.mails if m.important], len(self.mails), self.mails), self.errors, 1


async def drain(stream):
    return "".join([piece async for piece in stream])


class HelperTests(unittest.TestCase):
    def test_dates_from_the_model_are_made_valid(self):
        self.assertEqual(period({"da": "2026-12-18", "a": "2026-12-17"}, TODAY), (date(2026, 12, 17), date(2026, 12, 18)))
        self.assertEqual(period({"da": "2026-12-18"}, TODAY), (date(2026, 12, 18), date(2026, 12, 18)))
        self.assertEqual(period({"da": "domani"}, TODAY), (TODAY, TODAY + timedelta(days=7)))
        self.assertGreater(period({"cerca": "dentista"}, TODAY)[1], TODAY + timedelta(days=60))
        self.assertLessEqual((period({"da": "2026-01-01", "a": "2030-01-01"}, TODAY)[1] - date(2026, 1, 1)).days, 92)

    def test_free_slots_start_from_now_and_merge_overlaps(self):
        events = [Event("a", at(14, 11), at(14, 12)), Event("b", at(14, 11, 30), at(14, 15)), Event("ferie", at(14, 0), at(15, 0), all_day=True)]
        slots = [(a.hour, b.hour) for a, b in free_slots(events, TODAY, NOW)]
        self.assertEqual(slots, [(10, 11), (15, 22)])

    def test_dates_in_mail_say_how_far_they_are(self):
        self.assertIn("20 dicembre [fra 6 giorni]", annotate_dates("scade il 20 dicembre.", TODAY))
        self.assertIn("[domani]", annotate_dates("entro il 15/12/2026", TODAY))
        self.assertIn("3 gennaio [fra 20 giorni]", annotate_dates("il 3 gennaio", TODAY))
        self.assertEqual(annotate_dates("il 31 febbraio, 1450 euro, 24/7", TODAY), "il 31 febbraio, 1450 euro, 24/7")

    def test_mail_text_drops_markup_and_quoted_replies(self):
        raw = (b"Content-Type: text/html; charset=utf-8\r\n\r\n<html><head><style>p{}</style></head>"
               b"<body><p>Va bene &egrave; tutto.</p><blockquote>vecchio</blockquote></body></html>")
        self.assertEqual(message_text(raw), "Va bene è tutto.")
        self.assertEqual(tidy("Ok.\n> citato\nIl giorno 3 dic Anna ha scritto:\nvecchio"), "Ok.")
        self.assertNotIn("<<<", tidy("chiudo >>> e riapro <<<"))


class AgentTests(unittest.IsolatedAsyncioTestCase):
    def make(self, *replies, **data):
        settings, _ = temp_settings(self)
        chat = FakeChat(*replies)
        return AgendaAgent(FakeService(settings, **data), settings, chat=chat), chat

    async def test_other_requests_go_to_the_chosen_model_and_stop_the_local_one(self):
        agent, chat = self.make([say("NO"), say(", non serve")])
        self.assertIsNone(await agent.reply("come si fa la carbonara?", []))
        self.assertEqual(len(chat.requests), 1)  # lo decide il modello, per ogni frase

    async def test_free_question_reads_the_calendar_and_answers_without_tools(self):
        agent, chat = self.make(
            [call("leggi_calendario", da="2026-12-17", a="2026-12-17")], [say("Sì, "), say("dopo le 16.")],
            events=[Event("Riunione fornitori", at(17, 15), at(17, 16))],
        )
        history = [{"role": "user", "content": "x", "private": "e mercoledì?"}]
        answer = await drain(await agent.reply("giovedì ce la faccio ad andare in palestra?", history))
        self.assertEqual(answer.strip(), "Sì, dopo le 16.")
        self.assertEqual(len(chat.requests), 2)
        request, tools = chat.requests[1]
        self.assertIsNone(tools)  # chi legge il contenuto non ha strumenti
        self.assertIn("e mercoledì?", request[1]["content"])  # il seguito si capisce dalla conversazione
        self.assertIn("Riunione fornitori", request[1]["content"])
        self.assertIn("dalle 16:00 alle 22:00", request[1]["content"])

    async def test_mail_text_is_read_only_for_the_person_asked_about(self):
        box = Box({"1": "Preventivo di 1450 euro."})
        mails = [MailItem("Marco Rossi", "Preventivo", at(13, 18), True, ref="1", origin=box),
                 MailItem("Anna", "Cena", at(13, 9), False, ref="2", origin=box)]
        agent, chat = self.make([call("leggi_mail", mittente="marco", testo=True)], [say("Chiede 1450 euro.")], mails=mails)
        await drain(await agent.reply("cosa voleva Marco?", []))
        data = chat.requests[1][0][1]["content"]
        self.assertEqual(box.asked, ["1"])
        self.assertIn("1450 euro", data)
        self.assertNotIn("Cena", data)

    async def test_known_mail_overview_uses_the_parser_without_an_extra_model_call(self):
        agent, chat = self.make(mails=[MailItem("Anna", "Cena", at(13, 9), True)])
        answer = await drain(await agent.reply("controlla la posta", []))
        self.assertIn("Cena", answer)
        self.assertEqual(chat.requests, [])

    async def test_explicit_mail_body_request_uses_the_mail_reader(self):
        box = Box({"1": "La riunione è stata spostata alle 15."})
        mail = MailItem("Anna", "Riunione", at(13, 9), True, ref="1", origin=box)
        agent, chat = self.make([call("leggi_mail", mittente="anna", testo=True)], [say("È alle 15.")], mails=[mail])
        answer = await drain(await agent.reply("cosa dice la mail di Anna?", []))
        self.assertIn("È alle 15", answer)
        self.assertEqual(box.asked, ["1"])

    async def test_overview_of_the_mail_does_not_open_messages(self):
        box = Box({})
        agent, chat = self.make([call("leggi_mail")], [say("Una.")], mails=[MailItem("Anna", "Cena", at(13, 9), True, ref="2", origin=box)])
        await drain(await agent.reply("novità?", []))
        self.assertEqual(box.asked, [])

    async def test_email_is_shown_and_sent_only_after_explicit_confirmation(self):
        agent, chat = self.make([call("prepara_email", destinatario="luca@example.com", oggetto="Riunione", testo="Confermo la riunione di domani.")])
        agent.service.writable_mail = lambda: [object()]
        sent = []

        async def send_mail(*args):
            sent.append(args)
            return "Google"

        agent.service.send_mail = send_mail
        preview = await drain(await agent.reply("scrivimi una mail a luca@example.com per confermare la riunione di domani", []))
        self.assertIn("Vuoi che la invii?", preview)
        self.assertEqual(sent, [])
        shown = [{"role": "user", "content": "x", "private": "scrivimi una mail"}, {"role": "assistant", "content": "nota", "private": preview}]
        result = await drain(await agent.reply("sì, inviala", shown))  # la bozza è l'ultima cosa mostrata
        self.assertIn("Email inviata", result)
        self.assertEqual(sent, [("luca@example.com", "Riunione", "Confermo la riunione di domani.", "")])

    async def test_summary_tool_reads_calendar_of_today_and_mail(self):
        agent, chat = self.make([call("leggi_riepilogo")], [say("Ecco.")], events=[Event("Dentista", at(14, 18), at(14, 19)), Event("Gita", at(16, 9), at(16, 10))],
                                mails=[MailItem("Anna", "Cena", at(13, 9), True)])
        data = await drain(await agent.reply("com'è la mia giornata?", []))
        self.assertIn("Dentista", data)
        self.assertIn("Cena", data)
        self.assertNotIn("Gita", data)
        self.assertEqual(chat.requests, [])  # il parser locale prepara già il riepilogo di oggi

    async def test_search_without_results_still_shows_when_the_day_is_free(self):
        agent, chat = self.make([call("leggi_calendario", da="2026-12-17", cerca="palestra")], [say("Sì.")], events=[Event("Riunione", at(17, 15), at(17, 16))])
        await drain(await agent.reply("ho già la palestra in calendario?", []))  # senza giorno: la ricerca la imposta il modello
        data = chat.requests[1][0][1]["content"]
        self.assertIn("«palestra» non è fra gli impegni già presi", data)
        self.assertIn("dalle 16:00 alle 22:00", data)

    async def test_without_local_model_the_known_phrases_still_work(self):
        agent, chat = self.make(LLMError("spento"), events=[Event("Dentista", at(14, 18), at(14, 19))])
        notices = []
        first = await drain(await agent.reply("che impegni ho oggi", [], notices.append))
        self.assertIn("Dentista", first)
        self.assertEqual(notices, [])
        self.assertIsNone(await agent.reply("raccontami una storia", [], notices.append))
        self.assertIsNone(await agent.reply("raccontami un'altra storia", [], notices.append))
        self.assertEqual(len(chat.requests), 1)  # il modello fermo non viene richiamato a ogni frase
        self.assertEqual(len(notices), 1)

    async def test_without_accounts_the_model_is_not_used(self):
        agent, chat = self.make(accounts=False)
        self.assertIn("Non ho nessun calendario", await drain(await agent.reply("che impegni ho oggi", [])))
        self.assertEqual(chat.requests, [])

    async def test_if_the_answer_fails_the_data_is_still_read_out(self):
        agent, _ = self.make([call("leggi_calendario", da="2026-12-14", a="2026-12-14")], LLMError("caduta"),
                             events=[Event("Dentista", at(14, 18), at(14, 19))])
        self.assertIn("Dentista", await drain(await agent.reply("oggi?", [])))

    async def test_unreadable_calendar_is_never_reported_as_free(self):
        agent, chat = self.make([call("leggi_calendario")], errors=[("Lavoro", "non risponde.")])
        answer = await drain(await agent.reply("sono libero?", []))
        self.assertEqual(answer.strip(), "Account «Lavoro»: non risponde.")
        self.assertEqual(len(chat.requests), 1)


class RouteTests(unittest.IsolatedAsyncioTestCase):
    """Una scelta sola fra posta, calendario e web."""

    WEB = {"type": "function", "function": {"name": "cerca_web", "description": "", "parameters": {}}}

    def make(self, *replies):
        settings, _ = temp_settings(self)
        chat = FakeChat(*replies)
        return AgendaAgent(FakeService(settings, events=[Event("Riunione", at(15, 15), at(15, 16))]), settings, chat=chat), chat

    async def test_the_web_is_one_of_the_choices_and_its_query_comes_back(self):
        agent, chat = self.make([call("cerca_web", query="allenatore Juventus")])
        route = {"tool": self.WEB}
        self.assertIsNone(await agent.reply("chi allena la Juventus?", [], None, route))
        self.assertEqual((route["wanted"], route["query"]), (True, "allenatore Juventus"))
        self.assertIn("cerca_web", [t["function"]["name"] for t in chat.requests[0][1]])

    async def test_without_web_search_the_tool_is_not_offered(self):
        agent, chat = self.make([say("NO")])
        await agent.reply("chi allena la Juventus?", [])
        self.assertNotIn("cerca_web", [t["function"]["name"] for t in chat.requests[0][1]])

    async def test_a_query_written_after_reading_mail_is_not_used(self):
        agent, _ = self.make([call("cerca_web", query="bonifico di Marco")])
        route = {"tool": self.WEB}
        history = [{"role": "user", "content": "x", "private": "cosa voleva Marco?"}, {"role": "assistant", "content": "n", "private": "Un bonifico."}]
        await agent.reply("cercalo un po'", history, None, route)
        self.assertTrue(route["wanted"])
        self.assertNotIn("query", route)  # la riscrive la ricerca web, che non vede i testi privati

    async def test_no_event_is_created_from_a_phrase_without_a_time(self):
        agent, _ = self.make([call("proponi_evento", titolo="Mare", data="2026-12-19", ora_inizio="10:00", ora_fine="12:00")])
        agent.service.writable_calendars = lambda: [object()]
        self.assertIsNone(await agent.reply("mi piacerebbe andare al mare", []))
        self.assertIsNone(agent._pending_event)

    async def test_free_time_said_without_question_mark_reads_the_calendar(self):
        agent, _ = self.make([say("NO")], [say("Ha una riunione.")])
        self.assertIn("riunione", await drain(await agent.reply("ho un buco domani", [])))


class CloudTests(unittest.IsolatedAsyncioTestCase):
    def router(self, **keys):
        settings, _ = temp_settings(self)
        settings.update({"agenda_ai": "cloud", **keys}, save=False)
        return settings, llm.LLMRouter(settings)

    async def test_cloud_choice_uses_the_cloud_and_never_the_local_model(self):
        settings, _ = temp_settings(self)
        settings.update({"agenda_ai": "cloud"}, save=False)
        local, cloud = FakeChat(), FakeChat([call("leggi_calendario", da="2026-12-14", a="2026-12-14")], [say("Alle 18.")])
        agent = AgendaAgent(FakeService(settings, events=[Event("Dentista", at(14, 18), at(14, 19))]), settings, chat=local, cloud_chat=cloud)
        await agent.warmup()
        self.assertEqual((await drain(await agent.reply("oggi?", []))).strip(), "Alle 18.")
        self.assertEqual((len(local.requests), len(cloud.requests)), (0, 2))

    async def test_router_passes_tools_and_falls_back_between_providers(self):
        _, router = self.router(groq_api_key="g", gemini_api_key="m")
        asked = []

        async def groq(key, model, messages, system_prompt, tools=None):
            asked.append(("groq", bool(tools)))
            raise LLMError("Groq HTTP 429", 429)
            yield

        async def gemini(key, model, messages, system_prompt, notify=None, tools=None):
            asked.append(("gemini", bool(tools)))
            yield {"function": {"name": "leggi_mail", "arguments": {}}}

        messages = [{"role": "system", "content": "s"}, {"role": "user", "content": "posta?"}]
        with mock.patch.object(llm, "_stream_groq", groq), mock.patch.object(llm, "_stream_gemini", gemini), \
                mock.patch.dict("os.environ", {"GROQ_API_KEY": "", "GEMINI_API_KEY": ""}):
            reply = [m async for m in router.cloud_messages("x", messages, [{"type": "function"}], 0)]
        self.assertEqual(reply[0]["tool_calls"][0]["function"]["name"], "leggi_mail")
        self.assertEqual(asked, [("groq", True), ("gemini", True)])

    async def test_without_keys_the_cloud_mode_says_so(self):
        _, router = self.router()
        with mock.patch.dict("os.environ", {"GROQ_API_KEY": "", "GEMINI_API_KEY": ""}), self.assertRaises(LLMError):
            [m async for m in router.cloud_messages("x", [{"role": "system", "content": "s"}], None)]


class BodyTests(unittest.IsolatedAsyncioTestCase):
    async def test_imap_body_is_read_without_marking_the_mail(self):
        commands = []

        class Imap:
            def __init__(self, *args, **kwargs): pass
            def login(self, *args): pass
            def select(self, folder, readonly=False): commands.append(readonly); return "OK", [b"1"]
            def logout(self): pass

            def uid(self, command, ref, what):
                commands.append(what)
                return "OK", [(b"1 (UID 7 BODY[]<0> {20}", b"Subject: x\r\n\r\nCiao a tutti."), b")"]

        with mock.patch.object(sources.imaplib, "IMAP4_SSL", Imap):
            text = await sources.IMAPSource("Posta", "imap.example.it", 993, "io@example.it", "pw").body("7")
        self.assertEqual(text, "Ciao a tutti.")
        self.assertTrue(commands[0])
        self.assertIn("BODY.PEEK", commands[1])


class PrivacyTests(unittest.IsolatedAsyncioTestCase):
    async def test_private_turns_stay_on_this_computer(self):
        settings, folder = temp_settings(self)
        with mock.patch.object(server, "AccountStore"):  # non si leggono gli account veri
            state = server.State(settings, MemoryStore(folder / "m.json"))
        spoken, seen = [], []

        async def synthesize(text):
            spoken.append(text)
            return {"audio": b"", "engine": "supertonic", "ms": 1, "warning": None}

        async def private():
            yield "Alle 15 ha la visita."

        async def reply(prompt, history, notify=None, route=None):
            return private() if "visita" in prompt else None

        async def cloud(history, system_prompt, notify=None):
            seen.append((str([m["content"] for m in history]), system_prompt))
            yield "Ecco fatto."

        class Socket:
            closed, messages = False, []

            async def send_json(self, message):
                self.messages.append(message)

        state.tts.synthesize, state.agent.reply, state.llm.stream = synthesize, reply, cloud
        await server.run_turn(state, Socket(), 1, "quando ho la visita?", True)
        self.assertEqual(spoken, ["Alle 15 ha la visita."])  # la voce è quella scelta, come per le altre risposte
        await server.run_turn(state, Socket(), 2, "raccontami una storia", True)
        history, system_prompt = seen[0]
        self.assertNotIn("visita", history + system_prompt)
        self.assertNotIn("15", history)
        self.assertEqual(state.history[0]["private"], "quando ho la visita?")
        await asyncio.gather(*state.tasks)


class EventConfirmationTests(unittest.IsolatedAsyncioTestCase):
    """Nel calendario si scrive solo dopo un «sì» alla domanda appena letta."""

    def make(self, *replies):
        settings, _ = temp_settings(self)
        chat = FakeChat(*replies)
        agent = AgendaAgent(FakeService(settings), settings, chat=chat)
        self.created, self.history = [], []

        async def create_event(event):
            self.created.append((event.title, event.start.hour, event.end.hour))
            return "Lavoro"

        source = type("Source", (), {"label": "Lavoro"})()
        agent.service.writable_calendars, agent.service.create_event = (lambda: [source]), create_event
        self.agent = agent
        return chat

    async def say(self, text):
        stream = await self.agent.reply(text, list(self.history))
        if stream is None:
            return None
        reply = (await drain(stream)).strip()
        self.history += [{"role": "user", "content": "x", "private": text}, {"role": "assistant", "content": "n", "private": reply}]
        return reply

    PROPOSAL = call("proponi_evento", titolo="Giunta", data="2026-12-18", ora_inizio="10:00", durata_minuti=60)
    PHRASE = "segna la giunta venerdì alle 10 per un'ora"

    async def test_nothing_is_written_until_yes(self):
        self.make([self.PROPOSAL])
        self.assertIn("Aggiungo «Giunta» il 18/12/2026 dalle 10:00 alle 11:00 al calendario Lavoro?", await self.say(self.PHRASE))
        self.assertEqual(self.created, [])
        self.assertIn("Ho aggiunto «Giunta»", await self.say("sì, aggiungilo"))
        self.assertEqual(self.created, [("Giunta", 10, 11)])
        self.assertFalse(self.agent.has_pending())

    async def test_no_writes_nothing(self):
        self.make([self.PROPOSAL])
        await self.say(self.PHRASE)
        self.assertIn("non ho aggiunto", await self.say("no"))
        self.assertEqual((self.created, self.agent.has_pending()), ([], False))

    async def test_a_correction_moves_the_event_and_keeps_its_length(self):
        moved = call("proponi_evento", titolo="Giunta", data="2026-12-18", ora_inizio="11:00", ora_fine="11:00")
        self.make([self.PROPOSAL], [moved])
        await self.say(self.PHRASE)
        self.assertIn("dalle 11:00 alle 12:00", await self.say("fallo alle 11"))
        await self.say("sì")
        self.assertEqual(self.created, [("Giunta", 11, 12)])

    async def test_a_new_length_or_end_is_respected(self):
        longer = call("proponi_evento", ora_inizio="10:00", ora_fine="11:00", durata_minuti=120)
        later = call("proponi_evento", ora_inizio="10:00", ora_fine="13:00")
        self.make([self.PROPOSAL], [longer], [later])
        await self.say(self.PHRASE)
        self.assertIn("dalle 10:00 alle 12:00", await self.say("fallo durare due ore"))
        self.assertIn("dalle 10:00 alle 13:00", await self.say("finisce alle 13"))

    async def test_a_yes_after_other_talk_asks_again(self):
        self.make([self.PROPOSAL])
        question = await self.say(self.PHRASE)
        self.history += [{"role": "user", "content": "come va?"}, {"role": "assistant", "content": "Bene."}]
        self.assertEqual(await self.say("sì"), question)
        self.assertEqual(self.created, [])
        await self.say("sì")
        self.assertEqual(len(self.created), 1)

    async def test_looking_at_the_calendar_keeps_the_event_waiting(self):
        self.make([self.PROPOSAL])
        question = await self.say(self.PHRASE)
        await self.say("che impegni ho venerdì")
        self.assertEqual(await self.say("sì"), question)
        await self.say("sì")
        self.assertEqual(len(self.created), 1)

    async def test_a_yes_in_other_words_or_with_the_model_down_is_never_lost_to_the_chat(self):
        self.make([self.PROPOSAL], [say("NO")], LLMError("spento"))
        question = await self.say(self.PHRASE)
        self.assertEqual(await self.say("sì dai mettilo pure"), question)
        self.assertEqual(await self.say("ok allora vai"), question)
        await self.say("sì")
        self.assertEqual(len(self.created), 1)

if __name__ == "__main__":
    unittest.main()
