import unittest

from jarvis.wake import match_wake, parse_phrases

PHRASES = parse_phrases("ciao jarvis, svegliati jarvis")


class WakeMatchTests(unittest.TestCase):
    def test_accepts_real_transcription_variants(self):
        # Trascrizioni effettivamente prodotte da whisper "base".
        for heard in ("Ciao Jarvis", "Ciao, Jervis!", "Ciao iarvis", "Ciao, darvi!", "svegliati Jarvis",
                      "Sveati Jarvis", "Sfeati Jarvis", "Ehi, ciao Jarvis."):
            with self.subTest(heard=heard):
                self.assertIsNotNone(match_wake(heard, PHRASES))

    def test_rejects_other_speech(self):
        for heard in ("Ciao Marco", "Svegliati Marco!", "Svegliati Mario", "Ciao Maria", "Ciao", "Jarvis",
                      "Già visto quel film", "Jarvis to' quel film", "Domani vado al mercato", ""):
            with self.subTest(heard=heard):
                self.assertIsNone(match_wake(heard, PHRASES))

    def test_returns_the_command_said_in_the_same_breath(self):
        self.assertEqual(match_wake("Ciao Jarvis, che ore sono?", PHRASES), ("ciao jarvis", "che ore sono?"))
        self.assertEqual(match_wake("Ciò i arvis che ore sono?", PHRASES), ("ciao jarvis", "che ore sono?"))
        self.assertEqual(match_wake("Ciao Jarvis, ecco", PHRASES), ("ciao jarvis", ""))

    def test_custom_phrases(self):
        phrases = parse_phrases(" Ok computer ,, ")
        self.assertEqual(phrases, ["Ok computer"])
        self.assertIsNotNone(match_wake("ok, computer", phrases))
        self.assertIsNone(match_wake("ciao jarvis", phrases))


if __name__ == "__main__":
    unittest.main()
