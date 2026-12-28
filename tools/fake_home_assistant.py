"""Un finto Home Assistant su HTTP, per provare JARVIS intero (interfaccia, impostazioni, voce) prima di installare quello vero.

    python tools/fake_home_assistant.py                 ascolta su http://127.0.0.1:8124
    python tools/fake_home_assistant.py --transito 6    le tapparelle impiegano 6 secondi a muoversi

In JARVIS: Impostazioni → Domotica → indirizzo http://127.0.0.1:8124, token «token-di-prova», poi «Salva e prova la connessione».
Ogni chiamata ai dispositivi viene stampata qui. Per tornare al Home Assistant vero basta cambiare indirizzo e token.
"""

import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from aiohttp import web  # noqa: E402

from jarvis.home.simulator import HomeSimulator  # noqa: E402


def make_app(sim: HomeSimulator) -> web.Application:
    clock = {"last": time.monotonic()}

    async def handler(request: web.Request):
        now = time.monotonic()
        sim.advance(now - clock["last"])  # il tempo della casa simulata è quello vero
        clock["last"] = now
        if request.headers.get("Authorization") != f"Bearer {sim.token}":
            return web.json_response({"message": "401: Unauthorized"}, status=401)
        body = None
        if request.can_read_body:
            try:
                body = await request.json()
            except ValueError:
                body = None
        before = len(sim.calls)
        status, payload = sim.handle(request.method, request.path, body)
        for domain, service, data in sim.calls[before:]:
            print(f"  → {domain}.{service} {data}")
        if isinstance(payload, str):
            return web.Response(status=status, text=payload, content_type="text/plain")
        return web.json_response(payload, status=status)

    async def socket(request: web.Request):
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        await ws.send_json({"type": "auth_required"})
        async for message in ws:
            await ws.send_json(sim.ws_answer(message.json()))
        return ws

    app = web.Application()
    app.router.add_get("/api/websocket", socket)
    app.router.add_route("*", "/{tail:.*}", handler)
    return app


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--port", type=int, default=8124)
    parser.add_argument("--transito", type=float, default=0.0, help="secondi che impiegano tapparelle e garage a muoversi")
    args = parser.parse_args()
    sim = HomeSimulator()
    sim.transit_s = args.transito
    print(f"Finto Home Assistant su http://127.0.0.1:{args.port} — token: {sim.token}")
    web.run_app(make_app(sim), host="127.0.0.1", port=args.port, print=None)


if __name__ == "__main__":
    main()
