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
        for heard in ("Ciao Marco", "Svegliati Marco!", "Svegliati Mario", "Ciao Maria", "Ciao", "Gervasi arriva domani",
                      "Già visto quel film", "Domani vado al mercato", "Passiamo ora alle previsioni del tempo",
                      "Ieri sera ho visto Jarvis in un film", ""):
            with self.subTest(heard=heard):
                self.assertIsNone(match_wake(heard, PHRASES))

    def test_returns_the_command_said_in_the_same_breath(self):
        self.assertEqual(match_wake("Ciao Jarvis, che ore sono?", PHRASES), ("ciao jarvis", "che ore sono?"))
        self.assertEqual(match_wake("Ciò i arvis che ore sono?", PHRASES), ("ciao jarvis", "che ore sono?"))
        self.assertEqual(match_wake("Ciao Jarvis, ecco", PHRASES), ("ciao jarvis", ""))

    def test_phrase_after_other_speech(self):
        heard = "Passiamo ora alle previsioni del tempo per il fine settimana. Ciao Jarvis, spegni la TV"
        self.assertEqual(match_wake(heard, PHRASES), ("ciao jarvis", "spegni la TV"))
        self.assertIsNone(match_wake(heard, PHRASES, anywhere=False))

    def test_the_name_alone_is_enough_when_the_greeting_is_garbled(self):
        for heard in ("Jarvis", "Betty Jarvis", "Servi Jarvis", "Sbella di Jarvis", "Sve a ti, Jarvis."):
            with self.subTest(heard=heard):
                self.assertEqual(match_wake(heard, PHRASES), ("ciao jarvis", ""))
        self.assertEqual(match_wake("Betty Jarvis, che ore sono?", PHRASES), ("ciao jarvis", "che ore sono?"))

    def test_over_a_reply_the_whole_phrase_is_needed(self):
        self.assertIsNone(match_wake("Betty Jarvis", PHRASES, name_alone=False))
        self.assertEqual(match_wake("Ciao Jarvis, basta così", PHRASES, name_alone=False), ("ciao jarvis", "basta così"))

    def test_custom_phrases(self):
        phrases = parse_phrases(" Ok computer ,, ")
        self.assertEqual(phrases, ["Ok computer"])
        self.assertIsNotNone(match_wake("ok, computer", phrases))
        self.assertIsNone(match_wake("ciao jarvis", phrases))


if __name__ == "__main__":
    unittest.main()
