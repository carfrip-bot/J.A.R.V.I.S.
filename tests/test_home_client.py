"""Client Home Assistant e simulatore. Esegui con: python -m unittest discover -s tests"""

import unittest

from jarvis.home.client import AREAS_TEMPLATE, HomeClient, entities_from_states, normalize_url, parse_areas
from jarvis.home.models import HomeError, classify
from jarvis.home.simulator import HomeSimulator


class UrlTests(unittest.TestCase):
    def test_common_ways_of_typing_the_address(self):
        for text, expected in {
            "homeassistant.local:8123": "http://homeassistant.local:8123",
            "http://192.168.1.20:8123/": "http://192.168.1.20:8123",
            "  https://casa.example.org/api  ": "https://casa.example.org",
            "192.168.1.20": "http://192.168.1.20",
            "https://nabu.example.org/ha/": "https://nabu.example.org/ha",
        }.items():
            self.assertEqual(normalize_url(text), expected, text)

    def test_bad_addresses_are_explained(self):
        for text in ("", "ftp://casa", "http://utente:password@casa:8123"):
            with self.assertRaises(HomeError, msg=text):
                normalize_url(text)


class ClientTests(unittest.IsolatedAsyncioTestCase):
    def make(self, **kwargs):
        sim = HomeSimulator(**kwargs)
        return HomeClient(sim, "casa.local:8123", sim.token), sim

    async def test_reads_config_states_and_rooms(self):
        client, sim = self.make()
        self.assertEqual((await client.config())["version"], sim.version)
        entities = entities_from_states(await client.states(), await client.areas())
        by_id = {e.entity_id: e for e in entities}
        self.assertEqual(by_id["light.cucina"].name, "Luce cucina")
        self.assertEqual(by_id["light.cucina"].area, "Cucina")
        self.assertEqual(by_id["switch.lavatrice"].area, "")  # senza stanza
        self.assertEqual(classify(by_id["switch.luce_garage"]), "light")  # relè Shelly usato per una luce
        self.assertEqual(classify(by_id["switch.cancello"]), "gate")
        self.assertEqual(classify(by_id["cover.garage"]), "gate")
        self.assertEqual(classify(by_id["cover.tapparella_soggiorno"]), "cover")
        self.assertEqual(classify(by_id["sensor.temperatura_soggiorno"]), "temperature")
        self.assertEqual(classify(by_id["binary_sensor.finestra_cucina"]), "opening")
        self.assertEqual(classify(by_id["automation.irrigazione"]), "")  # non controllabile

    async def test_wrong_token_and_server_down_are_explained(self):
        sim = HomeSimulator()
        with self.assertRaisesRegex(HomeError, "token"):
            await HomeClient(sim, "casa.local", "sbagliato").config()
        sim.offline = True
        with self.assertRaisesRegex(HomeError, "non risponde"):
            await HomeClient(sim, "casa.local", sim.token).states()

    async def test_an_address_that_is_not_home_assistant_is_recognised(self):
        class Other:
            async def request(self, *a, **k):
                from jarvis.agenda.http import Response
                return Response(200, {}, b"<html>router</html>")

        with self.assertRaisesRegex(HomeError, "non sembra Home Assistant"):
            await HomeClient(Other(), "192.168.1.1", "x").config()

    async def test_missing_template_support_only_loses_the_rooms(self):
        client, sim = self.make()
        sim.template_ok = False
        self.assertEqual(await client.areas(), {})
        self.assertTrue(await client.states())

    async def test_service_errors_carry_the_reason(self):
        client, sim = self.make()
        sim.reject[("light", "turn_on")] = (400, "Entity is not supported")
        with self.assertRaisesRegex(HomeError, "Entity is not supported"):
            await client.call("light", "turn_on", {"entity_id": "light.cucina"})
        await client.call("light", "turn_off", {"entity_id": ["light.cucina", "light.bagno"]})  # elenco di entità in una chiamata
        self.assertEqual(sim.calls[-1], ("light", "turn_off", {"entity_id": ["light.cucina", "light.bagno"]}))

    async def test_state_of_unknown_entity_is_none(self):
        client, _ = self.make()
        self.assertIsNone(await client.state("light.non_esiste"))
        self.assertEqual((await client.state("light.cucina"))["state"], "off")

    def test_rooms_template_output_is_parsed_defensively(self):
        text = "light.a|Soggiorno\nbrutta riga\nsensor.b|Camera da letto\n\nswitch.c|\n|Vuota\n"
        self.assertEqual(parse_areas(text), {"light.a": "Soggiorno", "sensor.b": "Camera da letto"})
        self.assertIn("area_name(s.entity_id)", AREAS_TEMPLATE)


class RegistryOverRealWebSocketTests(unittest.IsolatedAsyncioTestCase):
    """Il trasporto vero (aiohttp) contro il finto Home Assistant: autenticazione e registro sulla WebSocket."""

    async def test_registry_is_read_and_a_wrong_token_is_not_fatal(self):
        import sys
        from pathlib import Path

        from aiohttp.test_utils import TestServer

        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
        from fake_home_assistant import make_app

        from jarvis.agenda.http import Http
        from jarvis.home.client import HomeClient
        from jarvis.home.simulator import HomeSimulator

        sim = HomeSimulator()
        sim.categories, sim.hidden = {"switch.lavatrice": "config"}, {"light.cucina"}
        server, http = TestServer(make_app(sim)), Http()
        await server.start_server()
        self.addAsyncCleanup(server.close)
        self.addAsyncCleanup(http.close)
        url = str(server.make_url("/"))
        self.assertEqual(await HomeClient(http, url, sim.token).auxiliary(), {"switch.lavatrice", "light.cucina"})
        self.assertIsNone(await HomeClient(http, url, "sbagliato").auxiliary())

if __name__ == "__main__":
    unittest.main()
