"""Cifratura delle chiavi API. Esegui con: python -m unittest discover -s tests"""

import base64
import json
import tempfile
import unittest
from pathlib import Path

from jarvis.secrets_store import KEY_BYTES, PREFIX
from jarvis.settings import Settings


class SecretsEncryptionTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.path, self.key = self.folder / "s.json", self.folder / "keys" / "master.key"

    def open(self, key=None):
        return Settings(self.path, key_path=key or self.key)

    def stored(self) -> dict:
        return json.loads(self.path.read_text(encoding="utf-8"))

    def test_keys_are_encrypted_on_disk_and_read_back(self):
        self.path.write_text("{}", encoding="utf-8")
        settings = self.open()
        settings.update({"cartesia_api_key": "sk_car_segreta", "gemini_api_key": "gem_segreta", "city": "Macerata"})
        raw = self.path.read_text(encoding="utf-8")
        self.assertNotIn("sk_car_segreta", raw)
        self.assertNotIn("gem_segreta", raw)
        self.assertTrue(self.stored()["cartesia_api_key"].startswith(PREFIX))
        self.assertEqual(self.stored()["city"], "Macerata")  # il resto resta leggibile
        again = self.open()
        self.assertEqual(again.secret("cartesia_api_key"), "sk_car_segreta")
        self.assertEqual(again.secret("gemini_api_key"), "gem_segreta")
        self.assertNotIn("sk_car_segreta", str(again.public()))

    def test_master_key_is_256_bit_and_nonces_are_fresh(self):
        self.path.write_text("{}", encoding="utf-8")
        settings = self.open()
        settings.update({"cartesia_api_key": "uguale"})
        first = self.stored()["cartesia_api_key"]
        settings.update({"cartesia_api_key": "uguale"})
        self.assertNotEqual(first, self.stored()["cartesia_api_key"])
        self.assertEqual(len(base64.b64decode(self.key.read_text(encoding="ascii"))), KEY_BYTES)

    def test_plaintext_file_from_before_is_migrated(self):
        self.path.write_text(json.dumps({"cartesia_api_key": "vecchia_in_chiaro", "city": "Roma"}), encoding="utf-8")
        settings = self.open()
        self.assertEqual(settings.secret("cartesia_api_key"), "vecchia_in_chiaro")
        self.assertNotIn("vecchia_in_chiaro", self.path.read_text(encoding="utf-8"))
        self.assertEqual(self.open().secret("cartesia_api_key"), "vecchia_in_chiaro")

    def test_lost_master_key_keeps_ciphertext_and_does_not_invent_a_new_key(self):
        self.path.write_text("{}", encoding="utf-8")
        self.open().update({"cartesia_api_key": "segreta"})
        sealed = self.stored()["cartesia_api_key"]
        other = self.folder / "altra" / "master.key"
        settings = self.open(key=other)
        self.assertEqual(settings.secret("cartesia_api_key"), "")
        self.assertFalse(other.exists())
        settings.update({"city": "Ancona"})  # salvare altro non deve distruggere la chiave cifrata
        self.assertEqual(self.stored()["cartesia_api_key"], sealed)
        self.assertEqual(self.open().secret("cartesia_api_key"), "segreta")

    def test_ciphertext_moved_to_another_field_is_rejected(self):
        self.path.write_text("{}", encoding="utf-8")
        self.open().update({"cartesia_api_key": "segreta"})
        data = self.stored()
        data["gemini_api_key"] = data["cartesia_api_key"]
        self.path.write_text(json.dumps(data), encoding="utf-8")
        self.assertEqual(self.open().secret("gemini_api_key"), "")


if __name__ == "__main__":
    unittest.main()
