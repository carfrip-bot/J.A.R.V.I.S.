import unittest
from unittest import mock

from google import genai
from google.genai import errors

from jarvis import llm


def rejection(message: str):
    return errors.ClientError(400, {"error": {"code": 400, "message": message, "status": "INVALID_ARGUMENT"}})


class FakeClient:
    """Rifiuta il livello MINIMAL come fanno alcuni modelli Gemini."""

    levels: list = []
    message = "Thinking level MINIMAL is not supported for this model."

    def __init__(self, api_key):
        self.aio = self
        self.models = self

    async def generate_content_stream(self, model, contents, config):
        level = config.thinking_config.thinking_level.value if config.thinking_config else None
        FakeClient.levels.append(level)
        if level == "MINIMAL":
            raise rejection(FakeClient.message)

        async def stream():
            yield mock.Mock(text="Operativo.")

        return stream()


class GeminiThinkingTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        llm._thinking_by_model.clear()
        FakeClient.levels = []
        FakeClient.message = "Thinking level MINIMAL is not supported for this model."

    async def ask(self):
        messages = [{"role": "user", "content": "ciao"}]
        with mock.patch.object(genai, "Client", FakeClient):
            return [t async for t in llm._stream_gemini("chiave", "modello", messages, "sys")]

    async def test_falls_back_and_remembers_the_accepted_level(self):
        self.assertEqual(await self.ask(), ["Operativo."])
        self.assertEqual(await self.ask(), ["Operativo."])
        self.assertEqual(FakeClient.levels, ["MINIMAL", "LOW", "LOW"])

    async def test_overloaded_model_falls_back_to_the_light_one(self):
        asked, notices = [], []

        class Busy(FakeClient):
            async def generate_content_stream(self, model, contents, config):
                asked.append(model)
                if model in ("modello", llm.GEMINI_FALLBACKS[0]):
                    raise errors.ServerError(503, {"error": {"code": 503, "message": "high demand"}})

                async def stream():
                    yield mock.Mock(text="Operativo.")

                return stream()

        messages = [{"role": "user", "content": "ciao"}]
        with mock.patch.object(genai, "Client", Busy):
            reply = [t async for t in llm._stream_gemini("chiave", "modello", messages, "sys", notices.append)]
        self.assertEqual(reply, ["Operativo."])
        self.assertEqual(asked, ["modello", *llm.GEMINI_FALLBACKS[:2]])
        self.assertEqual(len(notices), 2)

    async def test_other_errors_are_not_retried(self):
        FakeClient.message = "API key not valid."
        with self.assertRaises(llm.LLMError):
            await self.ask()
        self.assertEqual(FakeClient.levels, ["MINIMAL"])


if __name__ == "__main__":
    unittest.main()
