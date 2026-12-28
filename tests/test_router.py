"""Catena LLM Groq -> Gemini -> Ollama. Esegui con: python -m unittest discover -s tests"""

import asyncio
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from jarvis import llm
from jarvis.llm import LLMError, LLMRouter
from jarvis.settings import Settings

MESSAGES = [{"role": "user", "content": "ciao"}]


def provider(name, calls, texts=("Pronto.",), error=None, error_after=None, hang=False):
    async def run(*args):
        calls.append(name)
        if error and error_after is None:
            raise error
        if hang:
            await asyncio.sleep(10)
        for index, text in enumerate(texts):
            yield text
            if error is not None and error_after == index:
                raise error

    return run


class RouterTests(unittest.IsolatedAsyncioTestCase):
    def make(self, groq=None, gemini=None, ollama=None, keys=("groq", "gemini"), **patch):
        env = mock.patch.dict(os.environ, {"GROQ_API_KEY": "", "GEMINI_API_KEY": ""})
        env.start()
        self.addCleanup(env.stop)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name) / "s.json"
        path.write_text("{}", encoding="utf-8")
        settings = Settings(path, key_path=Path(folder.name) / "master.key")
        settings.update({**{f"{k}_api_key": "chiave" for k in keys}, "groq_model": "g-mod", "gemini_model": "m-mod", **patch})
        self.calls, self.messages, self.notices = [], [], []
        for name, error in (("groq", groq), ("gemini", gemini), ("ollama", ollama)):
            patcher = mock.patch.object(llm, f"_stream_{name}", provider(name, self.calls, error=error))
            patcher.start()
            self.addCleanup(patcher.stop)
        return LLMRouter(settings, on_change=self.messages.append)

    async def ask(self, router):
        return [t async for t in router.stream(MESSAGES, "sys", self.notices.append)]

    async def test_groq_is_primary_when_available(self):
        router = self.make()
        self.assertEqual(await self.ask(router), ["Pronto."])
        self.assertEqual(self.calls, ["groq"])

    async def test_missing_groq_key_goes_straight_to_gemini_without_noise(self):
        router = self.make(keys=("gemini",))
        await self.ask(router)
        self.assertEqual(self.calls, ["gemini"])
        self.assertEqual(self.notices, [])
        self.assertTrue(router.status()["fallback"])

    async def test_groq_failure_falls_back_to_gemini_then_skips_groq_next_time(self):
        router = self.make(groq=LLMError("Groq HTTP 503: overload", 503))
        await self.ask(router)
        await self.ask(router)
        self.assertEqual(self.calls, ["groq", "gemini", "gemini"])  # il secondo turno non perde tempo con Groq
        self.assertEqual(len(self.notices), 1)
        self.assertEqual(router.status()["cooling"]["groq"]["reason"], "busy")

    async def test_chain_ends_on_the_local_model(self):
        router = self.make(groq=LLMError("x", 429), gemini=LLMError("y", 429))
        await self.ask(router)
        self.assertEqual(self.calls, ["groq", "gemini", "ollama"])

    async def test_all_failing_reports_every_error(self):
        router = self.make(groq=LLMError("a"), gemini=LLMError("b"), ollama=LLMError("c"))
        with self.assertRaises(LLMError) as ctx:
            await self.ask(router)
        for text in ("a", "b", "c"):
            self.assertIn(text, str(ctx.exception))

    async def test_credit_or_key_errors_wait_longer_than_overload(self):
        router = self.make(groq=LLMError("Groq HTTP 403", 403))
        await self.ask(router)
        cooling = router.status()["cooling"]["groq"]
        self.assertEqual(cooling["reason"], "account")
        self.assertGreater(cooling["seconds"], llm.COOLDOWN_BUSY_S)

    async def test_failure_after_first_text_is_not_stitched_to_another_model(self):
        router = self.make()
        with mock.patch.object(llm, "_stream_groq", provider("groq", self.calls, texts=("Uno.", "Due."), error=LLMError("caduta"), error_after=0)):
            seen = []
            with self.assertRaises(LLMError):
                async for text in router.stream(MESSAGES, "sys"):
                    seen.append(text)
        self.assertEqual(seen, ["Uno."])
        self.assertEqual(self.calls, ["groq"])  # niente risposta doppia da Gemini

    async def test_slow_first_text_triggers_fallback(self):
        router = self.make()
        with mock.patch.object(llm, "_stream_groq", provider("groq", self.calls, hang=True)), mock.patch.dict(llm.FIRST_TEXT_TIMEOUT_S, {"groq": 0.05}):
            self.assertEqual(await self.ask(router), ["Pronto."])
        self.assertEqual(self.calls, ["groq", "gemini"])

    async def test_empty_reply_triggers_fallback(self):
        router = self.make()
        with mock.patch.object(llm, "_stream_groq", provider("groq", self.calls, texts=())):
            await self.ask(router)
        self.assertEqual(self.calls, ["groq", "gemini"])

    async def test_explicit_gemini_never_calls_groq(self):
        router = self.make(provider="gemini")
        await self.ask(router)
        self.assertEqual(self.calls, ["gemini"])

    async def test_resume_and_automatic_recovery(self):
        router = self.make(groq=LLMError("x", 503))
        await self.ask(router)
        router.resume("Riprovo.")
        await self.ask(router)
        self.assertEqual(self.calls, ["groq", "gemini", "groq", "gemini"])  # Groq ritentato, ancora giù
        self.calls.clear()
        with mock.patch.object(llm, "_stream_groq", provider("groq", self.calls)):
            router._until["groq"] = (0, "busy")  # esclusione scaduta
            await self.ask(router)
        self.assertEqual(self.calls, ["groq"])
        self.assertIn("Groq è di nuovo disponibile.", self.messages)
        self.assertEqual(router.status()["cooling"], {})

    async def test_each_provider_keeps_its_own_model(self):
        router = self.make(groq=LLMError("x", 503))
        seen = []

        def spy(name):
            async def run(*args):
                seen.append((name, args[1] if name != "ollama" else args[0]))
                yield "ok"
            return run

        with mock.patch.object(llm, "_stream_groq", spy("groq")), mock.patch.object(llm, "_stream_gemini", spy("gemini")):
            await self.ask(router)
        self.assertEqual(seen, [("groq", "g-mod")])
        self.assertEqual((router.settings["groq_model"], router.settings["gemini_model"]), ("g-mod", "m-mod"))


async def lines(*items):
    for item in items:
        yield item


class GroqModelFallbackTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        llm._groq_busy_until.clear()
        self.addCleanup(llm._groq_busy_until.clear)
        self.asked = []

    async def ask(self, errors, model="openai/gpt-oss-120b"):
        async def stream(api_key, current, *args, **kwargs):
            self.asked.append(current)
            if current in errors:
                raise errors[current]
            yield current

        with mock.patch.object(llm, "_stream_groq_model", stream):
            return [item async for item in llm._stream_groq("chiave", model, [], "sys")]

    async def test_over_quota_model_hands_over_to_the_next_one_and_is_skipped_for_a_while(self):
        busy = {"openai/gpt-oss-120b": LLMError("Groq HTTP 429", 429, "40")}
        self.assertEqual(await self.ask(busy), ["openai/gpt-oss-20b"])
        self.assertEqual(await self.ask(busy), ["openai/gpt-oss-20b"])
        self.assertEqual(self.asked, ["openai/gpt-oss-120b", "openai/gpt-oss-20b", "openai/gpt-oss-20b"])

    async def test_rejected_key_is_not_retried_on_other_models(self):
        with self.assertRaises(LLMError):
            await self.ask({"openai/gpt-oss-120b": LLMError("Groq HTTP 401", 401)})
        self.assertEqual(self.asked, ["openai/gpt-oss-120b"])

    async def test_all_over_quota_reports_the_quota_error(self):
        busy = {model: LLMError(model, 429) for model in llm.GROQ_MODELS}
        with self.assertRaises(LLMError) as raised:
            await self.ask(busy)
        self.assertEqual(raised.exception.status, 429)
        self.assertEqual(self.asked, llm.GROQ_MODELS)


class GroqStreamParsingTests(unittest.IsolatedAsyncioTestCase):
    async def test_only_answer_text_is_extracted(self):
        stream = lines(
            b": keep-alive\n",
            b'data: {"choices":[{"delta":{"role":"assistant"}}]}\n',
            b'data: {"choices":[{"delta":{"reasoning":"penso"}}]}\n',
            b'data: {"choices":[{"delta":{"content":"Buon"}}]}\n',
            b'data: {"choices":[{"delta":{"content":"giorno."}}]}\n',
            b'data: {"choices":[],"usage":{}}\n',
            b"data: [DONE]\n",
            b'data: {"choices":[{"delta":{"content":"MAI"}}]}\n',
        )
        self.assertEqual([t async for t in llm._sse_text(stream)], ["Buon", "giorno."])

    async def test_failed_event_raises(self):
        stream = lines(b'data: {"error":{"message":"quota esaurita"}}\n')
        with self.assertRaises(LLMError) as ctx:
            [t async for t in llm._sse_text(stream)]
        self.assertIn("quota esaurita", str(ctx.exception))

    async def test_error_body_formats(self):
        self.assertEqual(llm._error_text('{"error":"credito finito"}'), "credito finito")
        self.assertEqual(llm._error_text('{"error":{"message":"modello assente"}}'), "modello assente")
        self.assertEqual(llm._error_text("non json"), "non json")


if __name__ == "__main__":
    unittest.main()
