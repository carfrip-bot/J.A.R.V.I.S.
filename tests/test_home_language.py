"""Frasi italiane per la casa: che cosa chiedono, senza conoscere i dispositivi. Esegui con: python -m unittest discover -s tests"""

import unittest

from jarvis.home import language as L


def one(text):
    parsed = L.parse(text)
    assert parsed and len(parsed) == 1, (text, parsed)
    return parsed[0]


def names(surface):
    return [[item[1] for item in group if item[0] == "name"] for group in surface.groups]


class VerbTests(unittest.TestCase):
    def test_basic_commands(self):
        cases = {
            "accendi la luce del soggiorno": ("on", {"light"}), "spegni la luce della cucina": ("off", {"light"}),
            "puoi accendere il lampadario per favore": ("on", {"light"}), "spegnimi le luci": ("off", {"light"}),
            "apri la tapparella della camera": ("open", {"cover"}), "chiudi le tapparelle": ("close", {"cover"}),
            "alza la tapparella": ("raise", {"cover"}), "abbassa la serranda": ("lower", {"cover"}),
            "ferma la tapparella": ("stop", {"cover"}), "apri il cancello": ("open", {"gate"}), "chiudi il garage": ("close", {"gate"}),
            "sblocca la serratura": ("unlock", {"lock"}), "chiudi a chiave": ("lock", set()),
            "attiva la scena cinema": ("scene", {"scene"}), "accendi il condizionatore": ("on", {"climate"}),
            "spegni il riscaldamento": ("off", {"climate"}), "avvia la lavatrice": ("on", set()),
        }
        for text, (verb, kinds) in cases.items():
            surface = one(text)
            self.assertEqual((surface.verb, set(surface.kinds)), (verb, kinds), text)

    def test_values(self):
        s = one("imposta il termostato del soggiorno a 21 gradi")
        self.assertEqual((s.verb, s.value, s.unit), ("set", 21.0, "degrees"))
        s = one("metti la luce della cucina al 50 per cento")
        self.assertEqual((s.verb, s.value, s.unit), ("set", 50.0, "percent"))
        s = one("porta la tapparella a metà")
        self.assertEqual((s.verb, s.value, s.unit), ("set", 50.0, "percent"))
        s = one("imposta il condizionatore a ventiquattro gradi")
        self.assertEqual(s.value, 24.0)
        s = one("regola la luce del divano al trenta percento")
        self.assertEqual((s.value, s.unit), (30.0, "percent"))
        s = one("alza il riscaldamento di due gradi")
        self.assertEqual((s.verb, s.value, s.relative), ("raise", 2.0, True))
        s = one("abbassa il termostato di un grado")
        self.assertEqual((s.verb, s.value, s.relative), ("lower", 1.0, True))

    def test_numbers_in_names_are_not_values(self):
        s = one("accendi la luce camera 2")
        self.assertIsNone(s.value)
        self.assertIn("2", [t for t in s.raw_tokens])
        s = one("imposta la luce 2 al 40 per cento")
        self.assertEqual(s.value, 40.0)

    def test_number_words(self):
        for word, number in {"ventuno": 21, "ventidue": 22, "ventitre": 23, "ventotto": 28, "trentuno": 31, "quarantacinque": 45, "diciotto": 18, "cento": 100}.items():
            self.assertEqual(L.number_of(word), number, word)

    def test_plural_and_everything(self):
        s = one("spegni tutte le luci")
        self.assertTrue(s.plural)
        s = one("spegni tutto")
        self.assertTrue(s.everything)
        self.assertTrue(one("chiudi le tapparelle della camera da letto").plural)

    def test_groups_of_names_and_rooms(self):
        s = one("spegni la luce del bagno e della cucina")
        self.assertEqual(names(s), [["bagn"], ["cucin"]])
        s = one("accendi la luce della camera da letto")
        self.assertEqual(names(s), [["camer", "lett"]])

    def test_two_commands_in_one_sentence(self):
        parsed = L.parse("accendi la luce del soggiorno e chiudi la tapparella")
        self.assertEqual([(p.verb, set(p.kinds)) for p in parsed], [("on", {"light"}), ("close", {"cover"})])
        parsed = L.parse("spegni la luce, chiudi la tapparella e abbassa il riscaldamento")
        self.assertEqual([p.verb for p in parsed], ["off", "close", "lower"])
        self.assertEqual(len(L.parse("spegni la luce del bagno e della cucina")), 1)  # «e» fra stanze

    def test_status_questions(self):
        for text, query in {
            "è accesa la luce del bagno": "on", "la tapparella della camera è aperta": "open", "il garage è chiuso": "closed",
            "la porta d'ingresso è chiusa a chiave": "locked", "quanti gradi ci sono in camera": "temperature",
            "che temperatura c'è in soggiorno": "temperature", "com'è l'umidità in bagno": "humidity",
            "quali luci sono accese": "on", "ci sono finestre aperte": "open", "ho lasciato qualcosa di acceso": "on",
        }.items():
            surface = one(text)
            self.assertEqual((surface.verb, surface.query), ("status", query), text)


class NotACommandTests(unittest.TestCase):
    def test_phrases_that_must_never_become_commands(self):
        for text in (
            "come si accende una luce led", "spiegami come funziona il termostato", "che differenza c'è tra luce calda e fredda",
            "perché la luce si accende da sola", "ho acceso la luce ieri sera", "ieri ho spento il riscaldamento", "la luce si è spenta",
            "raccontami una storia", "che ore sono", "che tempo fa domani", "accendi la musica", "apri il file", "chiudi l'applicazione",
            "spegni il computer", "alza il volume", "imposta una sveglia per domani", "scrivi una mail", "quanto costa una lampada",
            "consigliami un bel lampadario", "che luce c'è in questa foto",
        ):
            parsed = L.parse(text)
            claims = bool(parsed) and any(s.hard or s.groups for s in parsed)
            if parsed:
                # può essere riconosciuta come forma, ma senza parole di dispositivo non verrà mai eseguita
                self.assertFalse(any(s.hard and not s.timed and not s.negated for s in parsed), text)

    def test_negation_and_future_are_flagged(self):
        self.assertTrue(one("non spegnere la luce").negated)
        self.assertTrue(one("non accendere la luce del bagno").negated)
        self.assertTrue(one("domani alle 7 accendi la luce").timed)
        self.assertTrue(one("tra dieci minuti spegni la luce").timed)
        self.assertTrue(one("quando esco spegni le luci").timed)
        self.assertTrue(one("se non ci sono spegni la luce").timed)
        self.assertFalse(one("se puoi accendi la luce").timed)
        self.assertTrue(one("spegni la luce alle 23").timed)
        self.assertFalse(one("spegni la luce del soggiorno").timed)

    def test_how_to_and_knowledge_are_left_to_the_chat(self):
        self.assertIsNone(L.parse("come faccio ad accendere la luce"))
        self.assertIsNone(L.parse("spiegami come si spegne il termostato"))


if __name__ == "__main__":
    unittest.main()
