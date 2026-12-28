"""Comando detto insieme alla wake-word o subito dopo. Esegui con: python -m unittest discover -s tests"""

import types
import unittest
from unittest import mock

from jarvis import server
from jarvis.wake import LONG_SEGMENT, WakeDetector, match_wake, parse_phrases

PHRASES = parse_phrases("ciao jarvis")
SHORT, LONG = bytes(32000), bytes(LONG_SEGMENT + 2)


class Fake(WakeDetector):
    """Trascrizioni prestabilite al posto di whisper: (veloce, precisa)."""

    def __init__(self, fast: str, accurate: str = "", ready: bool = True):
        super().__init__()
        self.answers, self.asked = (fast, accurate), []
        self._command_model = object() if ready else None

    def _transcribe(self, pcm, phrases, accurate=False):
        self.asked.append(accurate)
        return self.answers[accurate]


class MatchTests(unittest.TestCase):
    def test_a_single_word_is_a_command(self):
        self.assertEqual(match_wake("Ciao Jarvis, buonanotte.", PHRASES), ("ciao jarvis", "buonanotte."))

    def test_fillers_are_not(self):
        for heard in ("Ciao Jarvis, ecco", "Ciao Jarvis, eh", "Ciao Jarvis, grazie"):
            self.assertEqual(match_wake(heard, PHRASES), ("ciao jarvis", ""), heard)


class HintTests(unittest.TestCase):
    def test_only_the_second_pass_knows_the_house_words(self):
        hints = []
        model = types.SimpleNamespace(transcribe=lambda audio, **options: (hints.append(options["hotwords"]), ([], None))[1])
        wake = WakeDetector()
        self.addCleanup(wake.close)
        wake._model = wake._command_model = model
        for accurate in (False, True):
            wake._transcribe(SHORT, PHRASES, accurate)
        self.assertEqual(hints[0], "Jarvis")
        self.assertIn("soundbar", hints[1])

    def test_the_comma_after_the_verb_is_dropped(self):
        self.assertEqual(match_wake("Ciao Jarvis, spegni, la soundbar.", PHRASES), ("ciao jarvis", "spegni la soundbar."))


class DetectTests(unittest.IsolatedAsyncioTestCase):
    async def detect(self, wake, pcm=SHORT):
        self.addCleanup(wake.close)
        return await wake.detect(pcm, PHRASES)

    async def test_command_is_transcribed_again_with_the_accurate_model(self):
        wake = Fake("ciao jarvis spendi la luna", "Ciao Jarvis, spegni la luce.")
        self.assertEqual(await self.detect(wake), ("ciao jarvis", "spegni la luce."))

    async def test_the_name_alone_stays_fast(self):
        wake = Fake("ciao jarvis")
        self.assertEqual(await self.detect(wake), ("ciao jarvis", ""))
        self.assertEqual(wake.asked, [False])

    async def test_long_audio_is_checked_even_if_only_the_name_was_heard(self):
        wake = Fake("ciao jarvis", "ciao jarvis buonanotte")
        self.assertEqual(await self.detect(wake, LONG), ("ciao jarvis", "buonanotte"))

    async def test_without_the_accurate_model_the_fast_text_is_used(self):
        wake = Fake("ciao jarvis spegni la luce", ready=False)
        self.assertEqual(await self.detect(wake), ("ciao jarvis", "spegni la luce"))
        self.assertEqual(wake.asked, [False])

    async def test_a_name_at_the_end_keeps_the_dictated_command(self):
        wake = Fake("", "accendi la TV, Jarvis")
        self.addCleanup(wake.close)
        self.assertEqual(await wake.dictate(SHORT, PHRASES), "accendi la TV, Jarvis")

    async def test_dictation(self):
        for heard, command in (("Buonanotte.", "Buonanotte."), ("Ciao Jarvis, vediamo un film", "vediamo un film"), ("Eh.", "")):
            wake = Fake("", heard)
            self.addCleanup(wake.close)
            self.assertEqual(await wake.dictate(SHORT, PHRASES), command, heard)


class FollowUpTests(unittest.IsolatedAsyncioTestCase):
    async def test_a_sentence_already_sent_is_the_command(self):
        first, second = bytes(32000), bytes(32002)
        wake = Fake("ciao jarvis", "accendi la tv")
        self.addCleanup(wake.close)
        ws, sent = object(), []

        async def send(_, message):
            sent.append(message)

        state = types.SimpleNamespace(settings={"wake_enabled": True, "wake_phrases": "ciao jarvis"}, wake=wake, latest_speech={ws: second})
        wake._model = object()
        with mock.patch.object(server, "send", send):
            await server.State.hear(state, ws, first)
        self.assertEqual(sent, [{"type": "wake", "phrase": "ciao jarvis", "command": "accendi la tv"}])


class CloudTests(unittest.IsolatedAsyncioTestCase):
    def make(self, fast, answer):
        sent = []

        async def remote(pcm, hint):
            sent.append(pcm)
            return answer

        wake = Fake(fast, "ciao jarvis dal pc")
        wake.remote = remote
        self.addCleanup(wake.close)
        return wake, sent

    async def test_only_a_recognised_call_with_something_more_leaves_the_pc(self):
        for heard in ("che bella giornata oggi", "ciao jarvis"):
            wake, sent = self.make(heard, "")
            await wake.detect(SHORT, PHRASES)
            self.assertEqual(sent, [], heard)
        wake, sent = self.make("ciao jarvis spendi la luna", "Ciao Jarvis, spegni la luce.")
        self.assertEqual(await wake.detect(SHORT, PHRASES), ("ciao jarvis", "spegni la luce."))
        self.assertEqual(len(sent), 1)

    async def test_the_pc_takes_over_when_the_cloud_is_unavailable(self):
        wake, _ = self.make("ciao jarvis spendi la luna", None)
        self.assertEqual(await wake.detect(SHORT, PHRASES), ("ciao jarvis", "dal pc"))

    async def test_the_hint_repeated_back_is_not_a_command(self):
        wake, _ = self.make("", "Jarvis, accendi, spegni, soundbar, TV, bajour.")
        self.assertEqual(await wake.dictate(SHORT, PHRASES), "")

    async def test_local_model_mode_sends_nothing(self):
        state = types.SimpleNamespace(settings=Settings({"provider": "ollama"}))
        with mock.patch.object(server, "transcribe_groq") as cloud:
            self.assertIsNone(await server.State.cloud_transcribe(state, SHORT, "Jarvis"))
        cloud.assert_not_called()


class Settings(dict):
    def secret(self, name):
        return "chiave"


class OverReplyTests(unittest.IsolatedAsyncioTestCase):
    async def test_only_the_segment_after_the_marker_needs_the_whole_phrase(self):
        wake = Fake("betty jarvis")
        wake._model = object()
        self.addCleanup(wake.close)
        sent = []

        async def send(_, message):
            sent.append(message)

        state = types.SimpleNamespace(settings={"wake_enabled": True, "wake_phrases": "ciao jarvis"}, wake=wake, latest_speech={})
        with mock.patch.object(server, "send", send):
            await server.State.hear(state, object(), SHORT, True)
            self.assertEqual(sent, [])
            await server.State.hear(state, object(), SHORT)
        self.assertEqual(sent, [{"type": "wake", "phrase": "ciao jarvis", "command": ""}])


if __name__ == "__main__":
    unittest.main()
