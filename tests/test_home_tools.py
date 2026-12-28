"""Lo strumento di simulazione da terminale funziona come promesso. Esegui con: python -m unittest discover -s tests"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import simulate_home  # noqa: E402


class SimulateHomeTests(unittest.IsolatedAsyncioTestCase):
    async def test_a_scripted_conversation(self):
        out = []
        sim = await simulate_home.run(
            ["accendi la luce della cucina", "apri il garage", "sì", "che ore sono", ":guasto light.bagno", "accendi la luce del bagno", ":casa", ":esci"],
            out=out.append,
        )
        self.assertIn("Luce cucina accesa.", out)
        self.assertIn("Vuoi davvero aprire Porta garage? Dimmi «sì» per confermare.", out)
        self.assertIn("Porta garage aperta.", out)
        self.assertIn("(non riguarda la casa: risponderebbe la chat)", out)
        self.assertTrue(any("potrebbe non rispondere" in line for line in out))
        self.assertEqual(sim.entities["cover.garage"]["state"], "open")

    async def test_slow_covers_and_offline_server(self):
        out = []
        await simulate_home.run(["chiudi la tapparella del soggiorno", ":offline", "accendi la luce della cucina"], out=out.append, transit=20)
        self.assertIn("Tapparella soggiorno: si sta chiudendo.", out)
        self.assertTrue(any("non risponde" in line for line in out))


class FakeServerTests(unittest.TestCase):
    def test_the_http_wrapper_compiles_and_exposes_an_app_factory(self):
        source = (Path(__file__).resolve().parents[1] / "tools" / "fake_home_assistant.py").read_text(encoding="utf-8")
        compile(source, "fake_home_assistant.py", "exec")
        self.assertIn("def make_app(", source)


if __name__ == "__main__":
    unittest.main()
