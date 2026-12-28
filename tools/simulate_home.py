"""Prova la domotica di JARVIS contro una casa simulata, da terminale: nessun server, nessuna rete, nessun dispositivo vero.

    python tools/simulate_home.py                    conversazione libera
    python tools/simulate_home.py --transito 6       le tapparelle impiegano 6 secondi a muoversi

Scrivi le frasi come le diresti a voce («accendi la luce della cucina», «apri il garage», «quali luci sono accese»).
Comandi speciali:  :casa  stato dei dispositivi   :guasto ID  il dispositivo non risponde   :ripara ID   :offline   :online   :esci
"""

import argparse
import asyncio
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from jarvis.home.service import HomeService  # noqa: E402
from jarvis.home.simulator import HomeSimulator  # noqa: E402
from jarvis.settings import Settings  # noqa: E402


def house(sim: HomeSimulator) -> str:
    rows = []
    for entity_id, entity in sim.entities.items():
        if entity_id.split(".")[0] in ("light", "switch", "fan", "cover", "climate", "lock", "scene", "media_player", "alarm_control_panel"):
            rows.append(f"  {entity_id:<34} {entity['state']:<12} {entity['attributes'].get('friendly_name', '')}")
    return "\n".join(rows)


async def run(lines, out=print, transit: float = 0.0):
    """`lines`: iteratore di frasi (uno per turno). Restituisce la casa simulata, per i controlli finali."""
    folder = tempfile.mkdtemp()
    path = Path(folder) / "settings.json"
    path.write_text("{}", encoding="utf-8")
    sim = HomeSimulator()
    sim.transit_s = transit
    settings = Settings(path, key_path=Path(folder) / "master.key")
    settings.update({"home_enabled": True, "home_url": "casa-simulata:8123", "home_token": sim.token}, save=False)

    async def sleep(seconds):  # il tempo della casa simulata scorre senza attese vere
        sim.advance(seconds)

    service = HomeService(settings, http=sim, sleep=sleep)
    history = []
    out("Casa simulata pronta. Scrivi una frase (:casa per vedere i dispositivi, :esci per uscire).")
    for line in lines:
        line = line.strip()
        if not line:
            continue
        if line == ":esci":
            break
        if line == ":casa":
            out(house(sim))
        elif line.startswith(":guasto "):
            sim.unresponsive.add(line.split(maxsplit=1)[1])
            out("ok: il dispositivo ora non risponde ai comandi.")
        elif line.startswith(":ripara "):
            sim.unresponsive.discard(line.split(maxsplit=1)[1])
            out("ok.")
        elif line in (":offline", ":online"):
            sim.offline = line == ":offline"
            out("Home Assistant " + ("spento." if sim.offline else "acceso."))
        else:
            stream = await service.reply(line, list(history))
            if stream is None:
                out("(non riguarda la casa: risponderebbe la chat)")
                continue
            reply = "".join([part async for part in stream]).strip()
            history += [{"role": "user", "content": "x", "private": line}, {"role": "assistant", "content": "n", "private": reply}]
            out(reply)
    await service.close() if hasattr(service.http, "close") else None
    return sim


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--transito", type=float, default=0.0, help="secondi che impiegano tapparelle e garage a muoversi")
    args = parser.parse_args()

    def lines():
        while True:
            try:
                yield input("tu> ")
            except EOFError:
                return

    asyncio.run(run(lines(), out=lambda text: print(f"JARVIS> {text}"), transit=args.transito))


if __name__ == "__main__":
    main()
