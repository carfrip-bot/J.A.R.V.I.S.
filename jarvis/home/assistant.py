"""La casa vista dal modello: che cosa gli si mostra e che cosa può scegliere.

Il modello capisce la richiesta e sceglie dispositivi, azione o routine; eseguire resta compito del codice, con le stesse
regole di sempre (dispositivi esclusi, conferma per cancelli e serrature, controllo dello stato dopo il comando).
"""

from .models import classify
from .routines import listing, match

# azione detta al modello -> verbo del risolutore
ACTIONS = {"accendi": "on", "spegni": "off", "apri": "open", "chiudi": "close", "alza": "raise", "abbassa": "lower",
           "ferma": "stop", "imposta": "set", "blocca": "lock", "sblocca": "unlock", "attiva": "scene"}
FILTERS = {"acceso": "on", "spento": "off", "aperto": "open", "chiuso": "closed", "tutto": "any"}
_KINDS = {"light": "luce", "cover": "tapparella o tenda", "gate": "cancello o garage", "climate": "clima", "lock": "serratura",
          "fan": "ventilatore", "switch": "presa o interruttore", "scene": "scena", "media": "TV o audio",
          "temperature": "temperatura", "humidity": "umidità", "opening": "porta o finestra", "motion": "movimento",
          "vacuum": "aspirapolvere (solo stato)", "alarm": "allarme (solo stato)"}
_RULES = (
    "\nCASA. Ragiona su che cosa vuole ottenere, anche se lo dice in modo indiretto («qui non ci vedo» è accendere una luce).\n"
    "- comanda_casa: accendere, spegnere, aprire, chiudere o regolare i dispositivi dell'elenco, solo quelli che la frase riguarda. "
    "Con «tutto» si intendono luci e apparecchi audio e video, non prese, serra o elettrodomestici che non ha nominato. "
    "La luminosità di una luce si cambia con «imposta» e la percentuale.\n"
    "- avvia_routine: quando quello che chiede corrisponde a una routine, anche con parole diverse. Per TV e soundbar usa le "
    "routine, se ci sono, e non i singoli dispositivi. Se una routine e una scena o delle luci ottengono la stessa cosa (luci "
    "calde, atmosfera, luci normali), avvia la routine.\n"
    "- stato_casa: domande su com'è la casa adesso.\n"
    "- chiedi_chiarimento: se non si capisce quale dispositivo o stanza intende.\n"
    "- Non comandare nulla se nega («non accendere»), racconta, chiede come si fa o ne parla soltanto.\n"
)


def _tool(name: str, description: str, properties: dict, required: tuple) -> dict:
    return {"type": "function", "function": {"name": name, "description": description,
            "parameters": {"type": "object", "properties": properties, "required": list(required)}}}


def toolbox(catalog, rules: str, startable: set) -> dict:
    """Strumenti e contesto per una frase. `calls` e `answered` li riempie chi interroga il modello."""
    devices, lines = {}, []
    for entity in catalog.entities:
        kind = classify(entity)
        if not kind or catalog.is_excluded(entity):
            continue
        code = f"d{len(devices) + 1}"
        devices[code] = entity.entity_id
        state = "" if kind == "scene" else f", {entity.state} {entity.attributes.get('unit_of_measurement', '')}".rstrip()
        lines.append(f"{code}: {' '.join(entity.name.split())}, {entity.area or 'stanza non indicata'}, {_KINDS.get(kind, kind)}{state}")

    routines, spoken, by_target = {}, [], {}
    for phrases, targets in listing(rules):
        if not any(target in startable for target in targets.split("+")):
            continue
        routines[phrases[0]] = targets
        by_target[targets] = phrases[0]
        spoken.append(f"- {phrases[0]}: detta anche " + ", ".join(f"«{p}»" for p in phrases))

    codes = {"type": "array", "items": {"type": "string"}, "description": "codici dei dispositivi presi dall'elenco, per esempio d3"}
    tools = [
        _tool("comanda_casa", "Comanda dispositivi di casa.", {
            "dispositivi": codes,
            "azione": {"type": "string", "enum": list(ACTIONS)},
            "valore": {"type": ["number", "null"], "description": "solo se serve: percentuale di luminosità o apertura, oppure gradi"},
        }, ("dispositivi", "azione")),
        _tool("stato_casa", "Legge lo stato di dispositivi e sensori. Per domande generali («che cosa è acceso?») indica tutti "
              "i dispositivi di quel tipo, anche quelli che nell'elenco risultano spenti, e il filtro.", {
            "dispositivi": codes, "filtro": {"type": ["string", "null"], "enum": [*FILTERS, None]},
        }, ("dispositivi",)),
        _tool("chiedi_chiarimento", "Fa una domanda breve all'utente, dandogli del lei.", {"domanda": {"type": "string"}}, ("domanda",)),
    ]
    context = _RULES
    if routines:
        tools.append(_tool("avvia_routine", "Avvia una routine di casa.", {"nome": {"type": "string", "enum": list(routines)}}, ("nome",)))
        lights = by_target.get(match("accendi le luci", rules))
        if lights:
            where = "né dove"
            if by_target.get(match("accendi le luci del soggiorno", rules)) == lights:
                where = "né dove, oppure in soggiorno (sala, salotto)"
            context += f"- Se chiede di accendere delle luci, o più luce, senza dire quali {where}, avvia la routine «{lights}».\n"
            # scritto anche accanto alla routine: i modelli più piccoli la scelgono solo così
            spoken = [f"{line}. Usala, invece di comanda_casa, per ogni richiesta di luce senza una lampada precisa {where}"
                      if line.startswith(f"- {lights}:") else line for line in spoken]
        context += "Routine:\n" + "\n".join(spoken) + "\n"
    context += "Dispositivi (codice: nome, stanza, tipo, stato):\n" + "\n".join(lines) + "\n"
    return {"tools": tools, "names": {t["function"]["name"] for t in tools}, "context": context,
            "devices": devices, "routines": routines, "calls": [], "answered": False}
