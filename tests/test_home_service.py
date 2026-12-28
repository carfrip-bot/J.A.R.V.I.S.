"""Domotica a voce contro Home Assistant simulato: comandi, ambiguità, conferme, guasti. Esegui con: python -m unittest discover -s tests"""

import tempfile
import unittest
from pathlib import Path

from jarvis.home.models import HomeError
from jarvis.home.service import CONFIRM_TTL_S, CONTEXT_TTL_S, HomeService
from jarvis.home.simulator import HomeSimulator, _state
from jarvis.settings import Settings


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


class Talk:
    """Una conversazione come la vede il server: la risposta della casa resta nella cronologia, che serve alle conferme."""

    def __init__(self, service):
        self.service, self.history = service, []

    async def say(self, text):
        stream = await self.service.reply(text, list(self.history))
        if stream is None:
            return None
        reply = "".join([part async for part in stream])
        self.history += [{"role": "user", "content": "(domanda)", "private": text}, {"role": "assistant", "content": "(nota)", "private": reply}]
        return reply.strip().split("\n")


class HomeCase(unittest.IsolatedAsyncioTestCase):
    def build(self, sim=None, **settings):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name) / "s.json"
        path.write_text("{}", encoding="utf-8")
        self.sim = sim or HomeSimulator()
        values = {"home_enabled": True, "home_url": "casa.local:8123", "home_token": self.sim.token, **settings}
        self.settings = Settings(path, key_path=Path(folder.name) / "master.key")
        self.settings.update(values, save=False)
        self.clock = Clock()

        async def sleep(seconds):
            self.sim.advance(seconds)
            self.clock.t += seconds

        self.service = HomeService(self.settings, http=self.sim, clock=self.clock, sleep=sleep)
        self.talk = Talk(self.service)
        return self.talk

    def state(self, entity_id):
        return self.sim.entities[entity_id]["state"]

    def last_call(self):
        return self.sim.calls[-1]


class CommandTests(HomeCase):
    async def test_light_on_and_off(self):
        talk = self.build()
        self.assertEqual(await talk.say("accendi la luce della cucina"), ["Luce cucina accesa."])
        self.assertEqual(self.last_call(), ("light", "turn_on", {"entity_id": "light.cucina"}))
        self.assertEqual(await talk.say("spegni la luce della cucina"), ["Luce cucina spenta."])
        self.assertEqual(self.state("light.cucina"), "off")

    async def test_a_shelly_relay_used_as_a_light_is_a_light(self):
        talk = self.build()
        self.assertEqual(await talk.say("spegni la luce del garage"), ["Luce garage spenta."])
        self.assertEqual(self.last_call()[:2], ("switch", "turn_off"))

    async def test_several_lights_in_one_room_ask_which(self):
        talk = self.build()
        self.assertEqual(await talk.say("accendi la luce del soggiorno"), ["Quale intendi: Lampadario o Lampada divano?"])
        self.assertEqual(self.sim.calls, [])  # nessuna scelta a caso
        self.assertEqual(await talk.say("il lampadario"), ["Lampadario acceso."])
        self.assertEqual(self.state("light.lampadario_soggiorno"), "on")

    async def test_answer_all_of_them(self):
        talk = self.build()
        await talk.say("spegni la luce del soggiorno")
        self.assertEqual(await talk.say("tutte e due"), ["Lampadario e Lampada divano spente."])
        self.assertEqual(self.state("light.lampada_divano"), "off")

    async def test_ordinal_answer(self):
        talk = self.build()
        await talk.say("spegni la luce del soggiorno")
        self.assertEqual(await talk.say("la seconda"), ["Lampada divano spenta."])

    async def test_an_answer_that_denies_or_postpones_chooses_nothing(self):
        talk = self.build()
        await talk.say("spegni la luce del soggiorno")
        self.assertEqual(await talk.say("non il lampadario"), ["Va bene, non faccio nulla."])
        await talk.say("spegni la luce del soggiorno")
        self.assertEqual(await talk.say("il lampadario domani"), ["Va bene, non faccio nulla."])
        self.assertEqual(self.sim.calls, [])

    async def test_cancelling_a_question(self):
        talk = self.build()
        await talk.say("spegni la luce del soggiorno")
        self.assertEqual(await talk.say("lascia stare"), ["Va bene, non faccio nulla."])
        self.assertEqual(self.sim.calls, [])

    async def test_an_unrelated_reply_to_the_question_is_a_new_sentence(self):
        talk = self.build()
        await talk.say("spegni la luce del soggiorno")
        self.assertIsNone(await talk.say("che ore sono"))
        self.assertIsNone(self.service._choice)

    async def test_plural_commands_use_one_call_for_a_room(self):
        talk = self.build()
        reply = await talk.say("spegni le luci della camera da letto")
        self.assertEqual(self.last_call(), ("light", "turn_off", {"entity_id": ["light.camera_letto", "light.comodino"]}))
        self.assertEqual(len(reply), 1)
        self.assertEqual(self.state("light.comodino"), "off")
        self.assertNotIn("light.camera_ospiti", self.last_call()[2]["entity_id"])

    async def test_lights_and_relays_used_as_lights_are_one_sentence(self):
        talk = self.build()
        self.assertEqual(await talk.say("spegni tutte le luci"), ["9 luci spente."])
        self.assertEqual({call[0] for call in self.sim.calls}, {"light", "switch"})

    async def test_all_lights_and_everything_only_touch_lights(self):
        talk = self.build()
        await talk.say("spegni tutto")
        domains = {call[0] for call in self.sim.calls}
        self.assertEqual(domains, {"light", "switch"})  # le luci Shelly sono relè, ma «presa stampante» e «lavatrice» no
        touched = {i for call in self.sim.calls for i in (call[2]["entity_id"] if isinstance(call[2]["entity_id"], list) else [call[2]["entity_id"]])}
        self.assertNotIn("switch.presa_stampante", touched)
        self.assertNotIn("switch.lavatrice", touched)
        self.assertNotIn("switch.cancello", touched)
        self.assertEqual(self.state("switch.presa_stampante"), "on")

    async def test_covers(self):
        talk = self.build()
        self.assertEqual(await talk.say("chiudi la tapparella del soggiorno"), ["Tapparella soggiorno chiusa."])
        self.assertEqual(await talk.say("apri la tapparella della camera da letto"), ["Tapparella camera da letto aperta."])
        self.assertEqual(await talk.say("porta la tapparella del soggiorno al 30 per cento"), ["Tapparella soggiorno al 30 per cento."])
        self.assertEqual(self.sim.entities["cover.tapparella_soggiorno"]["attributes"]["current_position"], 30)

    async def test_a_slow_cover_is_reported_as_moving_not_as_done(self):
        self.build()
        self.sim.transit_s = 20
        reply = await self.talk.say("chiudi la tapparella del soggiorno")
        self.assertEqual(reply, ["Tapparella soggiorno: si sta chiudendo."])

    async def test_climate(self):
        talk = self.build()
        self.assertEqual(await talk.say("imposta il termostato del soggiorno a 21 gradi"), ["Termostato soggiorno impostato a 21 gradi."])
        self.assertEqual(self.last_call()[2]["temperature"], 21.0)
        self.assertEqual(await talk.say("alza il termostato del soggiorno di due gradi"), ["Termostato soggiorno impostato a 23 gradi."])
        self.assertEqual(await talk.say("abbassa il termostato del soggiorno"), ["Termostato soggiorno impostato a 22 gradi."])
        self.assertEqual(await talk.say("alza il riscaldamento"), ["Quale intendi: Termostato soggiorno o Condizionatore camera da letto?"])  # due climatizzatori: si chiede
        self.assertEqual(await talk.say("accendi il condizionatore della camera da letto"), ["Condizionatore camera da letto acceso."])
        self.assertEqual(self.state("climate.camera"), "cool")

    async def test_temperature_outside_the_accepted_range_is_not_sent(self):
        talk = self.build()
        self.assertEqual(await talk.say("imposta il condizionatore a 40 gradi"), ["Condizionatore camera da letto accetta da 16 a 30 gradi."])
        self.assertEqual(self.sim.calls, [])

    async def test_fahrenheit_installations_get_converted_values(self):
        talk = self.build(HomeSimulator(temperature_unit="°F"))
        for entity in ("climate.soggiorno",):
            self.sim.entities[entity]["attributes"].update(min_temp=45, max_temp=95, temperature=68.0)
        await talk.say("imposta il termostato del soggiorno a 21 gradi")
        self.assertEqual(self.last_call()[2]["temperature"], 69.8)

    async def test_brightness(self):
        talk = self.build()
        self.assertEqual(await talk.say("metti la luce della cucina al 50 per cento"), ["Luce cucina al 50 per cento."])
        self.assertEqual(self.last_call()[2], {"entity_id": "light.cucina", "brightness_pct": 50})
        self.assertEqual(await talk.say("imposta la luce del bagno al 50 per cento"), ["Luce bagno si può solo accendere e spegnere."])
        self.assertEqual(await talk.say("imposta la luce del garage al 50 per cento"), ["Luce garage è un relè: si può solo accendere e spegnere."])
        self.assertEqual(await talk.say("imposta la luce della cucina al 150 per cento"), ["La luminosità va da 0 a 100 per cento."])

    async def test_scenes(self):
        talk = self.build()
        self.assertEqual(await talk.say("attiva la scena cinema"), ["Scena Cinema attivata."])
        self.assertEqual(await talk.say("metti la modalità notte"), ["Scena Notte attivata."])
        self.assertEqual(await talk.say("spegni la scena cinema"), ["Cinema è una scena: si attiva, non si spegne."])

    async def test_two_commands_in_one_sentence(self):
        talk = self.build()
        reply = await talk.say("accendi la luce della cucina e chiudi la tapparella del soggiorno")
        self.assertEqual(reply, ["Luce cucina accesa.", "Tapparella soggiorno chiusa."])

    async def test_name_only_devices(self):
        talk = self.build()
        self.assertEqual(await talk.say("avvia la lavatrice"), ["Lavatrice accesa."])
        self.assertEqual(await talk.say("accendi la tv del soggiorno"), ["TV soggiorno accesa."])
        self.assertEqual(self.state("media_player.tv_soggiorno"), "idle")


class NumberedNamesTests(HomeCase):
    def numbered(self):
        from jarvis.home.simulator import _state
        states = [_state(f"light.faretto_{n}", "off", friendly_name=f"Faretto {n}", supported_color_modes=["brightness"]) for n in (1, 2, 3)]
        return HomeSimulator(states, {f"light.faretto_{n}": "Sala" for n in (1, 2, 3)})

    async def test_a_number_in_a_name_picks_that_device(self):
        talk = self.build(self.numbered())
        self.assertEqual(await talk.say("accendi il faretto 2"), ["Faretto 2 acceso."])
        self.assertEqual(self.last_call()[2], {"entity_id": "light.faretto_2"})
        self.assertEqual(await talk.say("accendi il faretto"), ["Quale intendi: Faretto 1, Faretto 2 o Faretto 3?"])
        self.assertEqual(await talk.say("il 3"), ["Faretto 3 acceso."])

    async def test_the_value_is_not_confused_with_the_number_in_the_name(self):
        talk = self.build(self.numbered())
        self.assertEqual(await talk.say("imposta il faretto 2 al 40 per cento"), ["Faretto 2 al 40 per cento."])
        self.assertEqual(self.last_call()[2], {"entity_id": "light.faretto_2", "brightness_pct": 40})


class SafetyTests(HomeCase):
    async def test_gates_and_garage_need_a_spoken_confirmation(self):
        talk = self.build()
        self.assertEqual(await talk.say("apri il garage"), ["Vuoi davvero aprire Porta garage? Dimmi «sì» per confermare."])
        self.assertEqual(self.sim.calls, [])
        self.assertEqual(await talk.say("sì"), ["Porta garage aperta."])
        self.assertEqual(self.last_call()[:2], ("cover", "open_cover"))

    async def test_no_cancels_and_the_door_stays_as_it_was(self):
        talk = self.build()
        await talk.say("sblocca la porta d'ingresso")
        self.assertEqual(await talk.say("no"), ["Va bene, non faccio nulla."])
        self.assertEqual(self.state("lock.ingresso"), "locked")
        self.assertIsNone(await talk.say("sì"))  # più nulla da confermare

    async def test_a_yes_that_does_not_follow_the_question_does_not_execute(self):
        talk = self.build()
        await talk.say("apri il garage")
        talk.history += [{"role": "user", "content": "x", "private": "che ore sono"}, {"role": "assistant", "content": "Le tre."}]
        reply = await talk.say("sì")
        self.assertEqual(reply, ["Vuoi davvero aprire Porta garage? Dimmi «sì» per confermare."])
        self.assertEqual(self.sim.calls, [])
        self.assertEqual(await talk.say("sì"), ["Porta garage aperta."])  # riletta la domanda, ora vale

    async def test_a_confirmation_expires(self):
        talk = self.build()
        await talk.say("apri il garage")
        self.clock.t += CONFIRM_TTL_S + 1
        self.assertIsNone(await talk.say("sì"))
        self.assertEqual(self.sim.calls, [])

    async def test_a_new_command_replaces_a_pending_confirmation(self):
        talk = self.build()
        await talk.say("apri il garage")
        await talk.say("accendi la luce della cucina")
        self.assertIsNone(await talk.say("sì"))
        self.assertEqual(self.state("cover.garage"), "closed")

    async def test_unlocking_asks_but_locking_does_not(self):
        talk = self.build()
        self.assertEqual(await talk.say("chiudi la porta d'ingresso a chiave"), ["Porta ingresso chiusa a chiave."])
        self.sim.set_state("lock.ingresso", "unlocked")
        self.assertEqual(await talk.say("blocca la serratura"), ["Porta ingresso chiusa a chiave."])
        self.assertEqual(await talk.say("sblocca la porta d'ingresso"), ["Vuoi davvero sbloccare Porta ingresso? Dimmi «sì» per confermare."])
        self.assertEqual(await talk.say("confermo"), ["Porta ingresso sbloccata."])

    async def test_gate_relay_sends_a_pulse_and_does_not_claim_it_opened(self):
        talk = self.build()
        question = (await talk.say("apri il cancello"))[0]
        self.assertIn("impulso", question)
        self.assertEqual(await talk.say("sì"), ["Impulso inviato a Cancello."])
        self.assertEqual(self.last_call()[:2], ("switch", "turn_on"))
        self.assertEqual(await talk.say("spegni il cancello"), ["Cancello si apre e si chiude, non si spegne."])

    async def test_sensitive_devices_one_at_a_time(self):
        talk = self.build()
        self.assertEqual(await talk.say("apri il cancello e il garage"), ["Cancelli, garage e serrature li comando uno alla volta: dimmi quale."])
        self.assertEqual(self.sim.calls, [])

    async def test_blocking_mode_never_asks(self):
        talk = self.build(home_sensitive="block")
        self.assertEqual(await talk.say("apri il garage"), ["Per sicurezza i comandi a cancelli, garage e serrature sono disattivati nelle impostazioni."])
        self.assertEqual(self.sim.calls, [])

    async def test_the_alarm_is_never_commanded(self):
        talk = self.build()
        self.assertEqual(await talk.say("disattiva l'allarme"), ["Per sicurezza non comando l'allarme a voce: usa l'app o il pannello."])
        self.assertEqual(self.sim.calls, [])
        self.assertEqual(await talk.say("com'è l'allarme, è inserito?"), ["Allarme casa: disinserito."])

    async def test_scripts_and_automations_are_not_touched(self):
        talk = self.build()
        self.assertIsNone(await talk.say("accendi l'irrigazione"))
        self.assertIsNone(await talk.say("avvia riavvia router"))
        self.assertEqual(self.sim.calls, [])

    async def test_excluded_devices_are_invisible(self):
        talk = self.build(home_exclude="lavatrice, light.comodino")
        self.assertIsNone(await talk.say("avvia la lavatrice"))
        await talk.say("spegni le luci della camera da letto")
        self.assertEqual(self.last_call()[2]["entity_id"], "light.camera_letto")

    async def test_negations_and_the_future_do_nothing(self):
        talk = self.build()
        self.assertEqual(await talk.say("non spegnere la luce della cucina"), ["Va bene, non faccio nulla."])
        self.assertEqual(await talk.say("domani alle 7 accendi la luce della cucina"), ["Non so ancora programmare i comandi per più tardi: dimmelo quando vuoi che lo faccia."])
        self.assertEqual(await talk.say("quando esco spegni tutte le luci"), ["Non so ancora programmare i comandi per più tardi: dimmelo quando vuoi che lo faccia."])
        self.assertEqual(self.sim.calls, [])

    async def test_unknown_things_are_not_guessed(self):
        talk = self.build()
        self.assertEqual(await talk.say("accendi la luce del tavolo"), ["Non trovo nessuna luce chiamata tavolo in casa."])
        self.assertEqual(await talk.say("accendi le luci del tavolo"), ["Non trovo luci chiamate tavolo in casa."])
        self.assertEqual(await talk.say("accendi la luce del soggiorno e del tavolo"), ["Non trovo nessuna luce chiamata tavolo in casa."])
        self.assertEqual(self.sim.calls, [])


class HonestyTests(HomeCase):
    async def test_a_device_that_ignores_the_command_is_not_reported_as_done(self):
        talk = self.build()
        self.sim.unresponsive.add("light.cucina")
        self.assertEqual(await talk.say("accendi la luce della cucina"), ["Ho inviato il comando, ma Luce cucina risulta spenta: potrebbe non rispondere."])

    async def test_one_failing_device_among_several(self):
        talk = self.build()
        self.sim.unresponsive.add("light.comodino")
        reply = await talk.say("spegni le luci della camera da letto")
        self.assertIn("Luce camera da letto spenta.", reply)
        self.assertTrue(any("Lampada comodino risulta accesa" in line for line in reply))

    async def test_unreachable_devices_are_reported_without_sending(self):
        talk = self.build()
        self.sim.set_state("light.cucina", "unavailable")
        self.assertEqual(await talk.say("accendi la luce della cucina"), ["Luce cucina non è raggiungibile: risulta non disponibile."])
        self.assertEqual(self.sim.calls, [])

    async def test_home_assistant_refusing_the_command(self):
        talk = self.build()
        self.sim.reject[("light", "turn_on")] = (400, "Entity is not supported")
        reply = await talk.say("accendi la luce della cucina")
        self.assertIn("Entity is not supported", reply[0])

    async def test_server_down_wrong_token_and_nothing_to_do_with_the_house(self):
        talk = self.build()
        self.sim.offline = True
        self.assertIn("non risponde", (await talk.say("accendi la luce della cucina"))[0])
        self.assertIsNone(await talk.say("avvia la lavatrice"))  # nessuna parola di dispositivo e catalogo non letto: non si dice nulla
        self.sim.offline = False
        self.sim.token = "cambiato"
        reply = await talk.say("accendi la luce della cucina")
        self.assertIn("token", reply[0])

    async def test_phrases_that_are_not_about_the_house_cost_nothing(self):
        talk = self.build()
        await talk.say("accendi la luce della cucina")  # il catalogo è già noto
        requests = self.sim.requests
        for phrase in ("accendi la musica", "spegni il computer", "apri il file", "chiudi l'applicazione", "che ore sono", "alza il volume",
                       "imposta una sveglia per domani", "raccontami una barzelletta", "come si accende una luce led", "ieri ho spento la luce"):
            self.assertIsNone(await talk.say(phrase), phrase)
        self.assertEqual(self.sim.requests, requests)  # nemmeno una richiesta a Home Assistant

    async def test_disabled_or_unconfigured(self):
        talk = self.build(home_enabled=False)
        self.assertIsNone(await talk.say("accendi la luce della cucina"))
        talk = self.build(home_url="")
        self.assertIsNone(await talk.say("accendi la luce della cucina"))
        self.assertEqual(self.sim.requests, 0)

    async def test_without_room_information_names_still_work(self):
        talk = self.build()
        self.sim.template_ok = False
        self.assertEqual(await talk.say("accendi la luce cucina"), ["Luce cucina accesa."])
        self.assertEqual(await talk.say("accendi la luce del soggiorno"), ["Non trovo nessuna luce chiamata soggiorno in casa."])


class StatusTests(HomeCase):
    async def test_single_device_state(self):
        talk = self.build()
        self.assertEqual(await talk.say("è accesa la luce della cucina?"), ["Luce cucina: spenta."])
        self.assertEqual(await talk.say("la tapparella della camera da letto è aperta"), ["Tapparella camera da letto: chiusa."])
        self.assertEqual(await talk.say("la porta d'ingresso è chiusa a chiave?"), ["Porta ingresso: chiusa a chiave."])
        self.assertEqual(await talk.say("il garage è aperto"), ["Porta garage: chiusa."])
        self.assertEqual(await talk.say("è aperto il cancello"), ["Cancello: è comandato con un impulso, non so dire se è aperto o chiuso."])

    async def test_lists(self):
        talk = self.build()
        self.assertEqual(await talk.say("quali luci sono accese?"), ["Risultano accese: Lampada divano, Lampada comodino e Luce garage."])
        self.assertEqual(await talk.say("ci sono porte aperte"), ["Risultano aperte: Porta balcone."])
        self.assertEqual(await talk.say("ci sono finestre aperte"), ["Nessun dispositivo risulta aperto."])
        self.assertEqual(await talk.say("ho lasciato qualcosa di acceso"), ["Risultano accese: Lampada divano, Lampada comodino, Luce garage e Presa stampante."])
        self.assertEqual(await talk.say("quali tapparelle sono chiuse"), ["Risultano chiuse: Tapparella camera da letto."])

    async def test_temperature_and_humidity(self):
        talk = self.build()
        reply = await talk.say("quanti gradi ci sono in soggiorno")
        self.assertIn("Temperatura soggiorno: 21,3 gradi.", reply)
        self.assertTrue(any(line.startswith("Termostato soggiorno: impostato a 20 gradi; ora ci sono 19,5 gradi") for line in reply))
        self.assertEqual(await talk.say("com'è l'umidità in bagno"), ["Umidità bagno: 63 per cento."])

    async def test_state_questions_never_send_commands(self):
        talk = self.build()
        for phrase in ("è accesa la luce della cucina", "quali luci sono accese", "la tapparella del soggiorno è aperta", "il garage è chiuso"):
            await talk.say(phrase)
        self.assertEqual(self.sim.calls, [])


class FollowUpTests(HomeCase):
    async def test_and_in_the_kitchen(self):
        talk = self.build()
        self.assertEqual(await talk.say("accendi la luce della cucina"), ["Luce cucina accesa."])
        self.assertEqual(await talk.say("e in bagno"), ["Luce bagno accesa."])
        self.assertEqual(self.last_call()[:2], ("light", "turn_on"))

    async def test_followup_for_a_question(self):
        talk = self.build()
        await talk.say("quanti gradi ci sono in soggiorno")
        reply = await talk.say("e in camera da letto")
        self.assertTrue(any("Temperatura camera da letto: 19 gradi." in line for line in reply))

    async def test_a_followup_that_denies_or_postpones_does_nothing(self):
        talk = self.build()
        await talk.say("accendi la luce della cucina")
        self.sim.calls.clear()
        self.assertIsNone(await talk.say("e non in bagno"))
        self.assertIsNone(await talk.say("poi domani in bagno"))
        self.assertEqual(self.sim.calls, [])

    async def test_followup_expires_and_never_claims_unknown_words(self):
        talk = self.build()
        await talk.say("accendi la luce della cucina")
        self.assertIsNone(await talk.say("e domani?"))
        self.assertIsNone(await talk.say("e venerdì"))
        self.clock.t += CONTEXT_TTL_S + 1
        self.assertIsNone(await talk.say("e in bagno"))


class ConnectionTests(HomeCase):
    async def test_test_button_reports_what_it_sees(self):
        self.build()
        text = await self.service.test()
        self.assertIn("Collegato a Home Assistant 2026.12.0", text)
        self.assertIn("9 luci", text)  # sette luci + due relè usati come luci
        self.assertIn("cancelli e garage", text)
        self.assertIn("scene", text)
        self.assertIn("stanze", text)

    async def test_test_button_errors_are_readable(self):
        self.build()
        self.sim.token = "altro"
        with self.assertRaisesRegex(HomeError, "token"):
            await self.service.test()
        self.sim.token = HomeSimulator.TOKEN
        self.sim.template_ok = False
        self.assertIn("non riesco a leggere le stanze", (await self.service.test()).lower())

    async def test_a_changed_token_or_address_is_picked_up_without_restart(self):
        talk = self.build()
        await talk.say("accendi la luce della cucina")
        self.settings.update({"home_token": "sbagliato"}, save=False)
        self.assertIn("token", (await talk.say("accendi la luce della cucina"))[0])
        self.settings.update({"home_token": self.sim.token}, save=False)
        self.assertEqual(await talk.say("spegni la luce della cucina"), ["Luce cucina spenta."])


class OtherRequestsTests(HomeCase):
    """Posta, agenda e promemoria nominano cose di casa senza chiedere di comandarle."""

    async def test_messages_events_and_reminders_are_left_to_the_agenda(self):
        talk = self.build()
        for phrase in ("scrivi una mail a Marco e digli di spegnere le luci della cucina prima di uscire",
                       "scrivi a Marco di accendere la luce della cucina", "scrivi una mail al tecnico: deve venire ad aprire il cancello",
                       "manda un messaggio ad Anna, chiudi la tapparella", "dille di spegnere tutto", "chiedi a Marco di accendere il riscaldamento",
                       "ricordami domani di accendere il riscaldamento", "devo ricordarmi di chiudere il garage",
                       "segna in calendario: controllare la caldaia", "metti in agenda spegnere il riscaldamento",
                       "c'è una mail che parla del cancello aperto?", "il cancello è rotto, scrivi a Marco"):
            self.assertIsNone(await talk.say(phrase), phrase)
        self.assertEqual(self.sim.calls, [])

    async def test_a_device_named_like_one_of_those_words_still_works(self):
        from jarvis.home.simulator import _state
        states = [_state("light.posta", "off", friendly_name="Luce posta"), _state("light.scrivania", "off", friendly_name="Lampada scrivania")]
        talk = self.build(HomeSimulator(states, {}))
        self.assertEqual(await talk.say("accendi la luce della posta"), ["Luce posta accesa."])
        self.assertEqual(await talk.say("è accesa la luce della posta?"), ["Luce posta: accesa."])
        self.assertEqual(await talk.say("accendi la lampada della scrivania"), ["Lampada scrivania accesa."])


class PendingQuestionTests(HomeCase):
    async def test_one_yes_is_enough_after_a_double_command(self):
        talk = self.build()
        reply = await talk.say("accendi la luce della cucina e apri il cancello")
        self.assertEqual(reply[0], "Luce cucina accesa.")
        self.assertIn("Dimmi «sì»", reply[1])
        self.assertEqual(await talk.say("sì"), ["Impulso inviato a Cancello."])

    async def test_a_yes_meant_for_the_agenda_drops_the_gate_question(self):
        talk = self.build()
        await talk.say("apri il cancello")
        talk.history += [{"role": "user", "content": "x", "private": "scrivi a Marco"},
                         {"role": "assistant", "content": "n", "private": "Bozza email pronta."}]
        self.assertIsNone(await self.service.reply("sì", talk.history, waiting=True))
        self.assertIsNone(await self.service.reply("sì", talk.history))  # la conferma del cancello è decaduta
        self.assertEqual(self.sim.calls, [])

    async def test_a_question_is_answered_only_right_after_it(self):
        talk = self.build()
        await talk.say("spegni la luce del soggiorno")
        self.assertIsNone(await talk.say("leggi la prima mail"))
        await talk.say("spegni la luce del soggiorno")
        self.assertIsNone(await talk.say("qual è il primo numero primo"))
        await talk.say("spegni la luce del soggiorno")
        self.assertIsNone(await talk.say("qual è la prima?"))
        await talk.say("spegni la luce del soggiorno")
        talk.history += [{"role": "user", "content": "x"}, {"role": "assistant", "content": "Le tre."}]
        self.assertIsNone(await talk.say("la seconda"))
        self.assertEqual(self.sim.calls, [])


class ChoiceWordingTests(HomeCase):
    async def test_an_ordinal_with_a_few_words_around_still_chooses(self):
        for answer in ("intendo la seconda", "no, l'ultima", "la seconda lampada, grazie"):
            talk = self.build()
            await talk.say("spegni la luce del soggiorno")
            self.assertEqual(await talk.say(answer), ["Lampada divano spenta."], answer)


class RoutineTests(HomeCase):
    def build_routines(self, allowed="accendi la televisione"):
        talk = self.build()
        for entity_id, name in (("script.tv", "Accendi la televisione"), ("script.notte", "Buonanotte")):
            self.sim.entities[entity_id] = _state(entity_id, "off", friendly_name=name)
        self.settings.update({"home_routines": allowed}, save=False)
        return talk

    def started(self):
        return [c[2]["entity_id"] for c in self.sim.calls if c[:2] == ("script", "turn_on")]

    async def test_the_name_starts_the_script_and_nothing_else(self):
        for phrase in ("accendi la televisione", "Jarvis, accendi la tv per favore", "avvia la routine accendi la televisione"):
            talk = self.build_routines()
            self.assertEqual(await talk.say(phrase), ["Ho avviato la routine «Accendi la televisione»."], phrase)
            self.assertEqual(self.started(), ["script.tv"], phrase)
            self.assertEqual(len(self.sim.calls), 1, phrase)

    async def test_only_the_exact_name_counts(self):
        talk = self.build_routines("accendi la televisione, buonanotte")
        for phrase in ("non accendi la televisione", "accendi la televisione domani alle 8", "scrivi a Marco: buonanotte",
                       "accendi la tv della camera", "com'è la televisione", "buonanotte a tutti"):
            await talk.say(phrase)
            self.assertEqual(self.started(), [], phrase)

    async def test_an_unlisted_script_is_never_started(self):
        talk = self.build_routines()
        self.assertIsNone(await talk.say("buonanotte"))
        self.assertEqual(self.started(), [])

    async def test_a_name_that_matches_no_script_is_reported(self):
        talk = self.build_routines("cinema, buonanotte")
        self.assertIn("Non trovo la routine «cinema»", (await talk.say("cinema"))[0])
        report = await self.service.test()
        self.assertIn("1 routine", report)
        self.assertIn("«cinema»", report)
        self.assertEqual(self.started(), [])


class AuxiliaryEntityTests(HomeCase):
    def house(self):
        from jarvis.home.simulator import _state, default_house
        states, areas = default_house()
        states += [_state("switch.cucina_blocco", "off", friendly_name="Luce cucina blocco bambini"),
                   _state("switch.cucina_rele", "off", friendly_name="Luce cucina relè"),
                   _state("sensor.cucina_interna", "58", friendly_name="Luce cucina temperatura", device_class="temperature")]
        areas |= {"switch.cucina_blocco": "Cucina", "switch.cucina_rele": "Cucina", "sensor.cucina_interna": "Cucina"}
        sim = HomeSimulator(states, areas)
        sim.categories = {"switch.cucina_blocco": "config", "sensor.cucina_interna": "diagnostic"}
        sim.hidden = {"switch.cucina_rele"}
        return sim

    async def test_settings_diagnostics_and_hidden_entities_are_not_devices(self):
        talk = self.build(self.house())
        self.assertEqual(await talk.say("accendi le luci della cucina"), ["Luce cucina accesa."])
        self.assertNotIn("58", str(await talk.say("quanti gradi ci sono in cucina")))  # la temperatura interna del relè non è la stanza
        await talk.say("spegni tutto")
        self.assertNotIn("cucina_blocco", str(self.sim.calls))
        self.assertNotIn("cucina_rele", str(self.sim.calls))

    async def test_without_the_registry_the_house_still_works_and_the_test_button_says_so(self):
        talk = self.build()
        self.sim.registry_ok = False
        self.assertEqual(await talk.say("accendi la luce della cucina"), ["Luce cucina accesa."])
        self.assertIn("Dispositivi da non toccare", await self.service.test())
        self.sim.registry_ok = True
        self.assertNotIn("Dispositivi da non toccare", await self.service.test())

if __name__ == "__main__":
    unittest.main()
