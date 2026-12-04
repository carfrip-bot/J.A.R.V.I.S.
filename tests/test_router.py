"""Catena LLM Grok -> Gemini -> Ollama. Esegui con: python -m unittest discover -s tests"""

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
    def make(self, grok=None, gemini=None, ollama=None, keys=("grok", "gemini"), **patch):
        env = mock.patch.dict(os.environ, {"XAI_API_KEY": "", "GEMINI_API_KEY": ""})
        env.start()
        self.addCleanup(env.stop)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name) / "s.json"
        path.write_text("{}", encoding="utf-8")
        settings = Settings(path, key_path=Path(folder.name) / "master.key")
        settings.update({**{f"{k}_api_key": "chiave" for k in keys}, "grok_model": "g-mod", "gemini_model": "m-mod", **patch})
        self.calls, self.messages, self.notices = [], [], []
        for name, error in (("grok", grok), ("gemini", gemini), ("ollama", ollama)):
            patcher = mock.patch.object(llm, f"_stream_{name}", provider(name, self.calls, error=error))
            patcher.start()
            self.addCleanup(patcher.stop)
        return LLMRouter(settings, on_change=self.messages.append)

    async def ask(self, router):
        return [t async for t in router.stream(MESSAGES, "sys", self.notices.append)]

    async def test_grok_is_primary_when_available(self):
        router = self.make()
        self.assertEqual(await self.ask(router), ["Pronto."])
        self.assertEqual(self.calls, ["grok"])

    async def test_missing_grok_key_goes_straight_to_gemini_without_noise(self):
        router = self.make(keys=("gemini",))
        await self.ask(router)
        self.assertEqual(self.calls, ["gemini"])
        self.assertEqual(self.notices, [])
        self.assertTrue(router.status()["fallback"])

    async def test_grok_failure_falls_back_to_gemini_then_skips_grok_next_time(self):
        router = self.make(grok=LLMError("Grok HTTP 503: overload", 503))
        await self.ask(router)
        await self.ask(router)
        self.assertEqual(self.calls, ["grok", "gemini", "gemini"])  # il secondo turno non perde tempo con Grok
        self.assertEqual(len(self.notices), 1)
        self.assertEqual(router.status()["cooling"]["grok"]["reason"], "busy")

    async def test_chain_ends_on_the_local_model(self):
        router = self.make(grok=LLMError("x", 429), gemini=LLMError("y", 429))
        await self.ask(router)
        self.assertEqual(self.calls, ["grok", "gemini", "ollama"])

    async def test_all_failing_reports_every_error(self):
        router = self.make(grok=LLMError("a"), gemini=LLMError("b"), ollama=LLMError("c"))
        with self.assertRaises(LLMError) as ctx:
            await self.ask(router)
        for text in ("a", "b", "c"):
            self.assertIn(text, str(ctx.exception))

    async def test_credit_or_key_errors_wait_longer_than_overload(self):
        router = self.make(grok=LLMError("Grok HTTP 403", 403))
        await self.ask(router)
        cooling = router.status()["cooling"]["grok"]
        self.assertEqual(cooling["reason"], "account")
        self.assertGreater(cooling["seconds"], llm.COOLDOWN_BUSY_S)

    async def test_failure_after_first_text_is_not_stitched_to_another_model(self):
        router = self.make()
        with mock.patch.object(llm, "_stream_grok", provider("grok", self.calls, texts=("Uno.", "Due."), error=LLMError("caduta"), error_after=0)):
            seen = []
            with self.assertRaises(LLMError):
                async for text in router.stream(MESSAGES, "sys"):
                    seen.append(text)
        self.assertEqual(seen, ["Uno."])
        self.assertEqual(self.calls, ["grok"])  # niente risposta doppia da Gemini

    async def test_slow_first_text_triggers_fallback(self):
        router = self.make()
        with mock.patch.object(llm, "_stream_grok", provider("grok", self.calls, hang=True)), mock.patch.dict(llm.FIRST_TEXT_TIMEOUT_S, {"grok": 0.05}):
            self.assertEqual(await self.ask(router), ["Pronto."])
        self.assertEqual(self.calls, ["grok", "gemini"])

    async def test_empty_reply_triggers_fallback(self):
        router = self.make()
        with mock.patch.object(llm, "_stream_grok", provider("grok", self.calls, texts=())):
            await self.ask(router)
        self.assertEqual(self.calls, ["grok", "gemini"])

    async def test_explicit_gemini_never_calls_grok(self):
        router = self.make(provider="gemini")
        await self.ask(router)
        self.assertEqual(self.calls, ["gemini"])

    async def test_resume_and_automatic_recovery(self):
        router = self.make(grok=LLMError("x", 503))
        await self.ask(router)
        router.resume("Riprovo.")
        await self.ask(router)
        self.assertEqual(self.calls, ["grok", "gemini", "grok", "gemini"])  # Grok ritentato, ancora giù
        self.calls.clear()
        with mock.patch.object(llm, "_stream_grok", provider("grok", self.calls)):
            router._until["grok"] = (0, "busy")  # esclusione scaduta
            await self.ask(router)
        self.assertEqual(self.calls, ["grok"])
        self.assertIn("Grok è di nuovo disponibile.", self.messages)
        self.assertEqual(router.status()["cooling"], {})

    async def test_each_provider_keeps_its_own_model(self):
        router = self.make(grok=LLMError("x", 503))
        seen = []

        def spy(name):
            async def run(*args):
                seen.append((name, args[1] if name != "ollama" else args[0]))
                yield "ok"
            return run

        with mock.patch.object(llm, "_stream_grok", spy("grok")), mock.patch.object(llm, "_stream_gemini", spy("gemini")):
            await self.ask(router)
        self.assertEqual(seen, [("grok", "g-mod")])
        self.assertEqual((router.settings["grok_model"], router.settings["gemini_model"]), ("g-mod", "m-mod"))


async def lines(*items):
    for item in items:
        yield item


class GrokStreamParsingTests(unittest.IsolatedAsyncioTestCase):
    async def test_only_answer_text_is_extracted(self):
        stream = lines(
            b"event: response.created\n",
            b'data: {"type":"response.created"}\n',
            b'data: {"type":"response.reasoning_summary_text.delta","delta":"penso"}\n',
            b'data: {"type":"response.output_text.delta","delta":"Buon"}\n',
            b'data: {"type":"response.output_text.delta","delta":"giorno."}\n',
            b'data: {"type":"response.completed","response":{"x":"' + b"a" * 200_000 + b'"}}\n',  # riga enorme (ragionamento cifrato)
            b'data: {"type":"response.output_text.delta","delta":"MAI"}\n',
        )
        self.assertEqual([t async for t in llm._sse_text(stream)], ["Buon", "giorno."])

    async def test_failed_event_raises(self):
        stream = lines(b'data: {"type":"response.failed","response":{"error":{"message":"quota esaurita"}}}\n')
        with self.assertRaises(LLMError) as ctx:
            [t async for t in llm._sse_text(stream)]
        self.assertIn("quota esaurita", str(ctx.exception))

    async def test_error_body_formats(self):
        self.assertEqual(llm._error_text('{"error":"credito finito"}'), "credito finito")
        self.assertEqual(llm._error_text('{"error":{"message":"modello assente"}}'), "modello assente")
        self.assertEqual(llm._error_text("non json"), "non json")


if __name__ == "__main__":
    unittest.main()
