"""Esegui con: .jarvis_venv\\Scripts\\python.exe -m unittest discover -s tests"""

import tempfile
import unittest
from pathlib import Path

from jarvis.settings import Settings
from jarvis.speech_text import MAX_CHUNK, SentenceChunker, clean_for_speech


def stream(text: str, size: int = 3) -> list[str]:
    chunker, chunks = SentenceChunker(), []
    for i in range(0, len(text), size):
        chunks += chunker.feed(text[i : i + size])
    return chunks + chunker.flush()


class SpeechTextTests(unittest.TestCase):
    def test_first_sentence_is_emitted_early(self):
        chunker = SentenceChunker()
        self.assertEqual(chunker.feed("Buonasera, Signore. Il resto"), ["Buonasera, Signore."])

    def test_decimals_abbreviations_and_acronym_are_not_split(self):
        text = "La versione 3.5 del Sig. Rossi e di J.A.R.V.I.S. funziona bene."
        self.assertEqual(stream(text), ["La versione 3.5 del Sig. Rossi e di Jarvis funziona bene."])

    def test_nothing_is_lost_and_chunks_are_bounded(self):
        text = "parola " * 120
        chunks = stream(text)
        self.assertEqual(" ".join(chunks).split(), text.split())
        self.assertTrue(all(len(c) <= MAX_CHUNK for c in chunks))

    def test_markdown_and_symbols_are_removed(self):
        self.assertEqual(clean_for_speech("**Certo** 🚀 <laugh>\n- [guida](http://x.y)"), "Certo guida")
        self.assertEqual(stream("***"), [])


class SettingsTests(unittest.TestCase):
    def test_invalid_values_are_ignored_and_secrets_are_not_exposed(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "s.json"
            path.write_text("{}", encoding="utf-8")
            settings = Settings(path, key_path=Path(folder) / "master.key")
            settings.update({"provider": "altro", "speed": 9, "quality": "x", "cartesia_api_key": "segreta"})
            self.assertEqual(settings["provider"], "groq")  # valore non valido ignorato: resta il predefinito
            self.assertEqual(settings["speed"], 1.5)
            self.assertEqual(settings["quality"], 8)
            self.assertNotIn("segreta", str(settings.public()))
            self.assertTrue(settings.public()["has_cartesia_api_key"])


if __name__ == "__main__":
    unittest.main()
