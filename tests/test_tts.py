"""Fallback Cartesia -> Supertonic. Esegui con: python -m unittest discover -s tests"""

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from jarvis.settings import Settings
from jarvis.tts import RESUME_MIN_CREDITS, CartesiaError, TTSService

QUOTA = CartesiaError(402, "quota_exceeded", "crediti finiti")


class FakeCartesia:
    def __init__(self, error=None, credits=0):
        self.error, self.credits, self.calls = error, credits, []

    async def synth(self, text, voice, speed, key):
        self.calls.append(voice)
        if self.error:
            raise self.error
        return b"cartesia"

    async def balance(self, admin_key):
        return self.credits

    async def voices(self, key):
        return []

    async def close(self):
        pass


class FakeLocal:
    def __init__(self, name):
        self.name, self.calls = name, []

    def synth(self, text, voice, speed, quality):
        self.calls.append(voice)
        return self.name.encode()


class TTSFallbackTests(unittest.IsolatedAsyncioTestCase):
    def make(self, error=None, credits=0, **patch):
        self.env = mock.patch.dict(os.environ, {"CARTESIA_API_KEY": "", "CARTESIA_ADMIN_API_KEY": ""})
        self.env.start()
        self.addCleanup(self.env.stop)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name) / "s.json"
        path.write_text("{}", encoding="utf-8")
        settings = Settings(path, key_path=Path(folder.name) / "master.key")
        settings.update({"cartesia_voice": "voce-cartesia", "supertonic_voice": "F2", **patch})
        self.messages = []
        service = TTSService(settings, on_change=self.messages.append)
        service.cartesia = FakeCartesia(error, credits)
        service.supertonic, service.piper = FakeLocal("supertonic"), FakeLocal("piper")
        self.addCleanup(service._pool.shutdown)
        return service

    async def test_auto_uses_cartesia_when_key_is_present(self):
        service = self.make(cartesia_api_key="k")
        result = await service.synthesize("Buonasera.")
        self.assertEqual(result["engine"], "cartesia")
        self.assertEqual(service.cartesia.calls, ["voce-cartesia"])

    async def test_auto_without_key_uses_supertonic(self):
        service = self.make()
        self.assertEqual((await service.synthesize("Buonasera."))["engine"], "supertonic")
        self.assertEqual(service.cartesia.calls, [])

    async def test_out_of_credits_falls_back_keeping_each_engines_voice(self):
        service = self.make(QUOTA, cartesia_api_key="k")
        first = await service.synthesize("Prima frase.")
        second = await service.synthesize("Seconda frase.")
        self.assertEqual([first["engine"], second["engine"]], ["supertonic", "supertonic"])
        self.assertEqual(service.supertonic.calls, ["F2", "F2"])  # mai la voce di Cartesia
        self.assertEqual(len(service.cartesia.calls), 1)  # dopo il primo errore non si riprova a ogni frase
        self.assertEqual(service.status()["cartesia"], "quota")
        self.assertEqual(len([m for m in self.messages if m]), 1)  # un solo avviso
        for name, value in {"tts_engine": "auto", "cartesia_voice": "voce-cartesia", "supertonic_voice": "F2"}.items():
            self.assertEqual(service.settings[name], value)

    async def test_manual_resume_tries_cartesia_again(self):
        service = self.make(QUOTA, cartesia_api_key="k")
        await service.synthesize("Uno.")
        service.cartesia.error = None
        service.resume_cartesia("Riattivata.")
        self.assertEqual((await service.synthesize("Due."))["engine"], "cartesia")

    async def test_balance_restores_cartesia_only_when_credit_is_back(self):
        service = self.make(QUOTA, cartesia_api_key="k", cartesia_admin_key="admin")
        await service.synthesize("Uno.")
        service.cartesia.credits = RESUME_MIN_CREDITS - 1
        await service.refresh_balance()
        self.assertEqual(service.status()["cartesia"], "quota")
        service.cartesia.credits, service.cartesia.error = 20000, None
        await service.refresh_balance()
        self.assertEqual(service.status()["cartesia"], "ready")
        self.assertEqual((await service.synthesize("Due."))["engine"], "cartesia")

    async def test_without_admin_key_balance_is_not_read(self):
        service = self.make(QUOTA, cartesia_api_key="k")
        self.assertIsNone(await service.refresh_balance())
        self.assertFalse(service.status()["monitored"])

    async def test_network_error_uses_short_cooldown_not_suspension(self):
        service = self.make(RuntimeError("timeout"), cartesia_api_key="k")
        await service.synthesize("Uno.")
        await service.synthesize("Due.")
        self.assertEqual(len(service.cartesia.calls), 1)
        self.assertEqual(service.status()["cartesia"], "cooldown")

    async def test_concurrency_limit_falls_back_only_for_that_sentence(self):
        service = self.make(CartesiaError(429, "concurrency_limited", "troppe richieste"), cartesia_api_key="k")
        self.assertEqual((await service.synthesize("Uno."))["engine"], "supertonic")
        service.cartesia.error = None
        self.assertEqual((await service.synthesize("Due."))["engine"], "cartesia")

    async def test_rejected_key_suspends_until_key_changes(self):
        service = self.make(CartesiaError(401, None, "non autorizzato"), cartesia_api_key="k")
        await service.synthesize("Uno.")
        self.assertEqual(service.status()["cartesia"], "auth")

    async def test_explicit_supertonic_never_calls_cartesia(self):
        service = self.make(cartesia_api_key="k", tts_engine="supertonic")
        self.assertEqual((await service.synthesize("Uno."))["engine"], "supertonic")
        self.assertEqual(service.cartesia.calls, [])


if __name__ == "__main__":
    unittest.main()
