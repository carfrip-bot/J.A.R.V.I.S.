"""Server web locale: file statici, API di configurazione e canale WebSocket per la conversazione."""

import asyncio
import base64
import contextlib
import time
from datetime import date

from aiohttp import WSMsgType, web
from aiohttp.web_runner import GracefulExit

from . import __version__
from .agenda.accounts import AccountError, AccountStore
from .agenda.agent import AgendaAgent
from .agenda.models import SourceError
from .home.models import HomeError
from .home.service import HomeService
from .agenda.service import AgendaService
from .config import GEMINI_MODELS, GROQ_MODELS, HISTORY_LIMIT, JARVIS_SYSTEM_PROMPT, OLLAMA_MODELS, WEB_DIR
from .llm import LLMError, LLMRouter, installed_ollama_models, transcribe_groq
from .memory import MemoryStore
from .settings import Settings
from .speech_text import SentenceChunker, clean_for_speech
from .telemetry import Telemetry
from .tts import TTSService
from .websearch import TOOL as WEB_TOOL, WebSearch
from .wake import MAX_BYTES, WakeDetector, parse_phrases

STATE = web.AppKey("state", object)
# Al posto di domande e risposte su agenda e posta: nei turni seguenti il modello della chat non ne vede il contenuto.
# Il testo vero resta nella cronologia sotto «private», per chi gestisce l'agenda e per il registro a schermo.
PRIVATE_QUESTION = "(Domanda dell'utente sulla sua agenda o posta.)"
PRIVATE_NOTE = "(Ho risposto su agenda o posta: il contenuto non è riportato nella conversazione.)"
# Domotica: chi c'è in casa, che cosa è aperto o acceso non va ai modelli cloud nei turni successivi.
PRIVATE_HOME_QUESTION = "(Comando o domanda dell'utente sulla casa.)"
PRIVATE_HOME_NOTE = "(Ho eseguito o riferito un comando per la casa: il dettaglio resta sul computer.)"
WINDOW_CLOSED_AFTER = 20  # secondi senza finestre collegate (un ricarico si ricollega in pochi secondi)
CSP = (
    "default-src 'self'; connect-src 'self'; style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data:; object-src 'none'; base-uri 'none'; frame-ancestors 'none'"
)


class State:
    def __init__(self, settings=None, memory=None):
        self.settings = settings or Settings()
        self.memory = memory or MemoryStore()
        self.tts = TTSService(self.settings, on_change=self.tts_changed)
        self.llm = LLMRouter(self.settings, on_change=self.llm_changed)
        self.accounts = AccountStore()
        self.agenda = AgendaService(self.accounts, self.settings)
        self.home = HomeService(self.settings)
        self.agent = AgendaAgent(self.agenda, self.settings, cloud_chat=self.llm.cloud_messages)
        self.web = WebSearch(self.settings, self.llm)
        self.ms_flows: dict[str, asyncio.Task] = {}
        self.google_flows: dict[str, asyncio.Task] = {}
        self.telemetry = Telemetry(self.settings)
        self.history: list[dict] = []
        self.clients: set[web.WebSocketResponse] = set()
        self.voice_status = "loading"
        self.turn_task: asyncio.Task | None = None
        self.wake = WakeDetector(self.cloud_transcribe)
        self.latest_speech: dict[web.WebSocketResponse, bytes] = {}  # l'ultimo spezzone ricevuto da ogni finestra
        self.tasks: set[asyncio.Task] = set()
        self.exit_with_window = False

    def info(self) -> dict:
        return {
            "type": "info",
            "version": __version__,
            "settings": self.settings.public(),
            "model": self.llm.status()["model"],
            "llm": self.llm.status(),
            "agenda": self.agenda.summary(),
            "home": {"enabled": self.home.enabled()},
            "memory_count": self.memory.count(),
            "voice_status": self.voice_status,
            "tts": self.tts.status(),
            "wake_status": self.wake.status if self.settings["wake_enabled"] else "off",
        }

    def llm_changed(self, message: str | None):
        """Un modello cloud è stato escluso o ripristinato: avvisa le finestre aperte."""
        if message:
            self.spawn(self.broadcast({"type": "notice", "message": message}))
        self.spawn(self.broadcast(self.info()))

    def tts_changed(self, message: str | None):
        """Cartesia sospesa, ripristinata o saldo aggiornato: avvisa le finestre aperte."""
        if message:
            self.spawn(self.broadcast({"type": "notice", "message": message}))
        self.spawn(self.broadcast(self.info()))

    def spawn(self, coroutine):
        task = asyncio.create_task(coroutine)
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)

    async def cloud_transcribe(self, pcm: bytes, hint: str) -> str | None:
        """Comando trascritto da Groq, solo con i modelli cloud. None: se ne occupa il PC."""
        key = self.settings.secret("groq_api_key")
        if self.settings["provider"] == "ollama" or not key:
            return None
        try:
            return await transcribe_groq(key, pcm, hint)
        except LLMError as exc:
            print(f"[wake] trascrizione sul PC: {exc}")
            return None

    async def load_wake(self):
        """Carica il modello della wake-word solo se la funzione è attiva."""
        if not self.settings["wake_enabled"]:
            return
        if self.wake.status != "ready":
            await self.wake.load()
            await self.broadcast(self.info())
        if self.wake.status == "ready":
            self.wake.load_command()

    async def hear(self, ws, pcm: bytes, over_reply: bool = False):
        if not self.settings["wake_enabled"] or self.wake.status != "ready":
            return
        phrases = parse_phrases(self.settings["wake_phrases"])
        try:
            # Sopra una risposta serve la frase intera: il solo nome potrebbe essere un resto della sua stessa voce.
            found = await self.wake.detect(pcm, phrases, name_alone=not over_reply)
            if found is None:
                return
            phrase, command = found
            follow_up = self.latest_speech.get(ws, pcm)
            # Solo il nome, ma intanto è arrivata un'altra frase: il comando è stato detto prima che il browser ascoltasse.
            if not command and follow_up is not pcm:
                command = await self.wake.dictate(follow_up, phrases)
        except Exception as exc:
            print(f"[wake] {exc}")
            return
        await send(ws, {"type": "wake", "phrase": phrase, "command": command})

    async def dictate(self, ws, pcm: bytes):
        """La frase che la pagina stava già registrando quando ha saputo di essere stata chiamata. Risponde sempre."""
        command = ""
        if self.settings["wake_enabled"] and self.wake.status == "ready":
            try:
                command = await self.wake.dictate(pcm, parse_phrases(self.settings["wake_phrases"]))
            except Exception as exc:
                print(f"[wake] {exc}")
        await send(ws, {"type": "heard", "command": command})

    async def broadcast(self, message: dict):
        for ws in list(self.clients):
            await send(ws, message)

    async def cancel_turn(self):
        task, self.turn_task = self.turn_task, None
        if task and not task.done():
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task


async def send(ws: web.WebSocketResponse, message: dict):
    if not ws.closed:
        with contextlib.suppress(ConnectionError):
            await ws.send_json(message)


# --------------------------------------------------------------------------- conversazione
async def speak(state: State, ws, turn: int, queue: asyncio.Queue, started: float):
    """Consuma le frasi in ordine e spedisce l'audio appena pronto."""
    seq, warned = 0, False
    while (text := await queue.get()) is not None:
        try:
            result = await state.tts.synthesize(text)
        except RuntimeError as exc:
            await send(ws, {"type": "error", "turn": turn, "message": str(exc)})
            return
        if result["warning"] and not warned:
            warned = True
            await send(ws, {"type": "notice", "message": f"Ripiego su {result['engine']}. {result['warning']}"})
        await send(ws, {
            "type": "audio",
            "turn": turn,
            "seq": seq,
            "text": text,
            "engine": result["engine"],
            "synth_ms": result["ms"],
            "since_start_ms": round((time.perf_counter() - started) * 1000),
            "data": base64.b64encode(result["audio"]).decode("ascii"),
        })
        seq += 1


async def _chain(*streams):
    for stream in streams:
        async for delta in stream:
            yield delta


async def run_turn(state: State, ws, turn: int, prompt: str, voice: bool):
    started = time.perf_counter()
    queue: asyncio.Queue = asyncio.Queue()
    speaker = None
    chunker = SentenceChunker()
    reply, private, home = "", False, None
    sources: list[dict] = []
    web = None
    try:
        state.history.append({"role": "user", "content": prompt})

        def notify(message: str):
            state.spawn(send(ws, {"type": "notice", "message": message}))

        try:
            # Agenda e posta hanno un percorso a parte: modello locale o cloud secondo la scelta dell'utente.
            previous = state.history[:-1]
            # La casa viene per prima: un comando («accendi la luce») o una conferma («sì») non devono finire altrove.
            # Fa eccezione il testo appena chiesto per una mail o un evento: può contenere qualsiasi parola e non è un ordine.
            # Conferme e frasi chiave partono subito; per il resto è il modello a scegliere che cosa fare.
            house = None
            if state.home.enabled() and not state.agent.awaits_text(previous):
                home = await state.home.reply(prompt, previous, notify, waiting=state.agent.has_pending(), commands=False)
                if home is None and (house := await state.home.toolbox()) is None:  # casa non leggibile: il parser lo dice
                    home = await state.home.reply(prompt, previous, notify, waiting=state.agent.has_pending())
            agenda = None
            # Una bozza in corso ha la precedenza sul notiziario («buone notizie» può essere il testo della mail).
            web_first = state.web.explicit(prompt) or (state.web.headlines(prompt) and not state.agent.has_pending())
            route = {"tool": WEB_TOOL} if state.web.enabled() else {}  # una scelta sola fra casa, posta, calendario e web
            if house:
                route["home"] = house
            if home is None and not web_first:
                if state.settings["agenda_enabled"]:
                    agenda = await state.agent.reply(prompt, previous, notify, route)
                elif house:
                    await state.agent.choose_only(prompt, previous, route, notify)
            if house and house["calls"]:
                home = await state.home.act(house, prompt)
                if home and agenda:  # «accendi la luce e dimmi che impegni ho»
                    home, agenda = _chain(home, agenda), None
            elif house and not house["answered"] and agenda is None and not web_first:  # modello assente: valgono le parole
                home = await state.home.reply(prompt, previous, notify, waiting=state.agent.has_pending())
            private = agenda is not None or home is not None
            # Con una bozza a metà la frase può esserne il testo: va al web solo se lo chiede o vuole le notizie.
            if not private and (state.web.direct(prompt) or not state.agent.has_pending()):
                web = await state.web.reply(prompt, previous, sources, notify, route.get("wanted"), route.get("query"))
            if private:
                state.history[-1] = {"role": "user", "content": PRIVATE_HOME_QUESTION if home is not None else PRIVATE_QUESTION, "private": prompt}
            else:
                state.memory.add_entry(prompt, role="user", backend=state.llm.status()["active"])
            await send(ws, state.info())
            recent_user_text = [
                message.get("content", "") for message in state.history[-HISTORY_LIMIT:]
                if message.get("role") == "user"
            ]
            system_prompt = state.memory.build_system_prompt(JARVIS_SYSTEM_PROMPT, exclude_texts=recent_user_text)
            # Senza la data il modello crede di essere all'epoca del suo addestramento e dà per attuali notizie vecchie.
            system_prompt += (
                f"\nOggi è {date.today().isoformat()}. Non presentare come attuali notizie, risultati o prezzi che ricordi "
                "a memoria: se non hai dati dal web, dillo."
            )
            # Un modello che «racconta» di aver acceso una luce che non ha toccato è peggio di uno che dice di non poterlo fare.
            system_prompt += (
                "\nIn queste risposte non comandi nessun dispositivo di casa: non dire mai di aver acceso, spento, aperto o chiuso qualcosa. "
                + ("Se te lo chiedono, suggerisci un comando preciso come «accendi la luce del soggiorno»."
                   if state.home.enabled() else "La domotica non è collegata: si collega dalle impostazioni.")
            )
            if voice:
                speaker = asyncio.create_task(speak(state, ws, turn, queue, started))
            async for delta in home or agenda or web or state.llm.stream(state.history, system_prompt, notify):
                if not reply:
                    elapsed = round((time.perf_counter() - started) * 1000)
                    await send(ws, {"type": "first_token", "turn": turn, "ms": elapsed})
                reply += delta
                await send(ws, {"type": "delta", "turn": turn, "text": delta})
                if voice:
                    for chunk in chunker.feed(delta):
                        queue.put_nowait(chunk)
        except LLMError as exc:
            await send(ws, {"type": "error", "turn": turn, "message": str(exc)})
        except Exception as exc:  # senza questo il client resterebbe in attesa per sempre
            await send(ws, {"type": "error", "turn": turn, "message": f"Errore imprevisto: {exc!r}"})

        if speaker:
            for chunk in chunker.flush():
                queue.put_nowait(chunk)
            queue.put_nowait(None)
            await speaker
        if sources:
            await send(ws, {"type": "sources", "turn": turn, "sources": sources})
        await send(ws, {"type": "done", "turn": turn})
    finally:
        if speaker and not speaker.done():
            speaker.cancel()
        if reply:
            note = PRIVATE_HOME_NOTE if home is not None else PRIVATE_NOTE
            entry = {"role": "assistant", "content": note, "private": reply} if private else {"role": "assistant", "content": reply}
            if web is not None:
                entry["web"] = True  # testo venuto da pagine web: non va al modello che ha gli strumenti
            state.history.append(entry)
        elif state.history and state.history[-1]["role"] == "user":
            state.history.pop()


async def say(state: State, ws, turn: int, text: str):
    """Legge un testo senza passare dal modello (prova voce)."""
    queue: asyncio.Queue = asyncio.Queue()
    chunker = SentenceChunker()
    for chunk in chunker.feed(clean_for_speech(text)) + chunker.flush():
        queue.put_nowait(chunk)
    queue.put_nowait(None)
    await speak(state, ws, turn, queue, time.perf_counter())
    await send(ws, {"type": "done", "turn": turn})


async def websocket(request: web.Request):
    state: State = request.app[STATE]
    ws = web.WebSocketResponse(heartbeat=30, max_msg_size=MAX_BYTES + 1024)
    await ws.prepare(request)
    state.clients.add(ws)
    await send(ws, state.info())
    shown = [{"role": m["role"], "content": m.get("private", m["content"])} for m in state.history]
    await send(ws, {"type": "history", "messages": shown})
    dictating = False  # il prossimo spezzone è un comando da trascrivere, non da controllare per la wake-word
    over_reply = False  # il prossimo spezzone è stato sentito mentre la pagina stava rispondendo
    try:
        async for message in ws:
            if message.type == WSMsgType.BINARY:  # spezzone di parlato
                if dictating:
                    dictating = False
                    state.spawn(state.dictate(ws, message.data))
                else:
                    state.latest_speech[ws] = message.data
                    state.spawn(state.hear(ws, message.data, over_reply))
                over_reply = False
                continue
            if message.type != WSMsgType.TEXT:
                continue
            try:
                data = message.json()
                kind, turn = data["type"], int(data.get("turn", 0))
                text = str(data.get("text", "")).strip()[:4000]
            except (ValueError, KeyError, TypeError, AttributeError):
                continue
            if kind == "dictate":
                dictating = True
            elif kind == "over":
                over_reply = True
            elif kind == "prompt" and text:
                await state.cancel_turn()
                state.turn_task = asyncio.create_task(run_turn(state, ws, turn, text, bool(data.get("voice", True))))
            elif kind == "say" and text:
                await state.cancel_turn()
                state.turn_task = asyncio.create_task(say(state, ws, turn, text))
            elif kind == "stop":
                await state.cancel_turn()
            elif kind == "reset":
                await state.cancel_turn()
                state.history.clear()
                await send(ws, {"type": "history", "messages": []})
    finally:
        state.clients.discard(ws)
        state.latest_speech.pop(ws, None)
    return ws


# --------------------------------------------------------------------------- API
async def get_settings(request: web.Request):
    state: State = request.app[STATE]
    local = await installed_ollama_models()
    return web.json_response({
        "settings": state.settings.public(),
        "models": {"groq": GROQ_MODELS, "ollama": local or OLLAMA_MODELS, "gemini": GEMINI_MODELS},
        "ollama_online": bool(local),
    })


async def post_settings(request: web.Request):
    state: State = request.app[STATE]
    if request.content_type != "application/json":
        raise web.HTTPUnsupportedMediaType()
    try:
        patch = await request.json()
    except ValueError:
        raise web.HTTPBadRequest()
    if not isinstance(patch, dict):
        raise web.HTTPBadRequest()
    state.settings.update(patch)
    for provider in ("groq", "gemini"):
        if patch.get(f"{provider}_api_key"):  # chiave nuova: può avere credito, si riprova subito
            state.llm.resume_provider(provider, f"Chiave {provider.title()} aggiornata: riprovo.")
    if patch.get("cartesia_api_key"):  # chiave nuova: può avere credito, si riprova subito
        state.tts.resume_cartesia("Chiave Cartesia aggiornata: riprovo con Cartesia.")
    if patch.get("cartesia_admin_key") or patch.get("cartesia_api_key"):
        state.spawn(state.tts.refresh_balance())
    state.spawn(state.load_wake())
    await state.broadcast(state.info())
    return web.json_response({"settings": state.settings.public()})


async def get_voices(request: web.Request):
    state: State = request.app[STATE]
    engine = request.query.get("engine", "supertonic")
    if engine not in ("supertonic", "piper", "cartesia"):
        raise web.HTTPBadRequest()
    try:
        voices, error = await state.tts.voices(engine), None
    except Exception as exc:
        voices, error = [], str(exc)
    return web.json_response({"voices": [{"id": i, "name": n} for i, n in voices], "error": error})


async def resume_llm(request: web.Request):
    """Riprova subito Groq e Gemini senza aspettare la fine dell'esclusione."""
    state: State = request.app[STATE]
    state.llm.resume("Riprovo con i modelli cloud.")
    return web.json_response({"llm": state.llm.status()})


async def resume_cartesia(request: web.Request):
    """Riattivazione manuale, per chi non ha la chiave admin con cui leggere il saldo."""
    state: State = request.app[STATE]
    state.tts.resume_cartesia("Cartesia riattivata.")
    state.spawn(state.tts.refresh_balance())
    return web.json_response({"tts": state.tts.status()})


async def get_accounts(request: web.Request):
    return web.json_response({"accounts": request.app[STATE].accounts.public()})


async def post_account(request: web.Request):
    state: State = request.app[STATE]
    if request.content_type != "application/json":
        raise web.HTTPUnsupportedMediaType()
    try:
        data = await request.json()
        data = data if isinstance(data, dict) else {}
        if data.get("kind") == "google" and isinstance(data.get("client_config"), dict):
            config = data.pop("client_config")
            desktop = config.get("installed")
            if not isinstance(desktop, dict):
                raise AccountError("Seleziona il file JSON OAuth di tipo App desktop scaricato da Google Cloud.")
            data["client_id"] = desktop.get("client_id", "")
            data["client_secret"] = desktop.get("client_secret", "")
        item = state.accounts.upsert(data)
    except ValueError as exc:  # JSON non valido o AccountError
        return web.json_response({"error": str(exc) if isinstance(exc, AccountError) else "Richiesta non valida."}, status=400)
    await state.broadcast(state.info())
    return web.json_response({"id": item["id"], "accounts": state.accounts.public()})


async def delete_account(request: web.Request):
    state: State = request.app[STATE]
    account_id = request.match_info["id"]
    if task := state.ms_flows.pop(account_id, None):
        task.cancel()
    if task := state.google_flows.pop(account_id, None):
        task.cancel()
    state.accounts.delete(account_id)
    await state.broadcast(state.info())
    return web.json_response({"accounts": state.accounts.public()})


async def test_home(request: web.Request):
    """Prova di connessione a Home Assistant con le impostazioni salvate."""
    try:
        return web.json_response({"ok": True, "message": await request.app[STATE].home.test()})
    except HomeError as exc:
        return web.json_response({"ok": False, "message": str(exc)})


async def test_account(request: web.Request):
    try:
        return web.json_response({"ok": True, "message": await request.app[STATE].agenda.check(request.match_info["id"])})
    except SourceError as exc:
        return web.json_response({"ok": False, "message": str(exc)})


async def connect_microsoft(request: web.Request):
    """Avvia il collegamento con codice sul dispositivo: l'utente conferma su microsoft.com/devicelogin."""
    state: State = request.app[STATE]
    account_id = request.match_info["id"]
    try:
        flow = await state.agenda.ms_start(account_id)
    except SourceError as exc:
        return web.json_response({"ok": False, "message": str(exc)})

    async def wait():
        try:
            await state.agenda.ms_finish(account_id, flow)
            message = "Account Microsoft collegato."
        except SourceError as exc:
            message = f"Collegamento Microsoft non riuscito: {exc}"
        await state.broadcast({"type": "notice", "message": message})
        await state.broadcast(state.info())

    if previous := state.ms_flows.pop(account_id, None):
        previous.cancel()
    state.ms_flows[account_id] = task = asyncio.create_task(wait())
    state.tasks.add(task)
    task.add_done_callback(state.tasks.discard)
    return web.json_response({
        "ok": True, "user_code": flow.get("user_code"), "verification_uri": flow.get("verification_uri"),
        "expires_in": flow.get("expires_in"),
    })


async def connect_google(request: web.Request):
    """Apre il flusso OAuth desktop e conserva il refresh token cifrato nell'account."""
    state: State = request.app[STATE]
    account_id = request.match_info["id"]
    account = state.accounts.get(account_id)
    if account is None or account["kind"] != "google":
        return web.json_response({"ok": False, "message": "Account Google OAuth non trovato."}, status=404)
    if account_id in state.google_flows and not state.google_flows[account_id].done():
        return web.json_response({"ok": False, "message": "Il collegamento Google è già in corso: completa la finestra del browser."})

    async def authorize():
        try:
            await state.agenda.google_finish(account_id)
            message = "Account Google collegato a Gmail e Calendar."
        except Exception as exc:
            message = f"Collegamento Google non riuscito: {exc}"
        finally:
            state.google_flows.pop(account_id, None)
        await state.broadcast({"type": "notice", "message": message})
        await state.broadcast(state.info())

    task = state.google_flows[account_id] = asyncio.create_task(authorize())
    state.tasks.add(task)
    task.add_done_callback(state.tasks.discard)
    return web.json_response({"ok": True, "message": "Si aprirà il browser per autorizzare Gmail e Calendar."})


async def get_memory(request: web.Request):
    return web.json_response({"entries": request.app[STATE].memory.facts[-200:]})


async def delete_memory(request: web.Request):
    state: State = request.app[STATE]
    state.memory.clear_all()
    await state.broadcast(state.info())
    return web.json_response({"ok": True})


async def index(_request: web.Request):
    return web.FileResponse(WEB_DIR / "index.html")


# --------------------------------------------------------------------------- app
@web.middleware
async def local_only(request: web.Request, handler):
    """Blocca altri siti aperti nel browser (CSRF, WebSocket cross-origin, DNS rebinding)."""
    port = request.transport.get_extra_info("sockname")[1]
    hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
    origin = request.headers.get("Origin")
    if request.host not in hosts or (origin and origin not in {f"http://{h}" for h in hosts}):
        raise web.HTTPForbidden()
    return await handler(request)


async def add_headers(_request, response):
    response.headers["Content-Security-Policy"] = CSP
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Cache-Control"] = "no-cache"


async def background(app: web.Application):
    state: State = app[STATE]

    async def warmup():
        try:
            await state.tts.warmup()
            state.voice_status = "ready"
        except Exception as exc:
            print(f"[tts] Supertonic non disponibile: {exc}")
            state.voice_status = "fallback"
        await state.broadcast(state.info())

    async def telemetry_loop():
        while True:
            if state.clients:
                try:
                    await state.broadcast({"type": "telemetry", **await state.telemetry.snapshot()})
                except Exception as exc:
                    print(f"[telemetria] {exc}")
            await asyncio.sleep(1)

    def stop_server():
        raise GracefulExit()

    async def watch_window():
        opened, alone = False, 0
        while state.exit_with_window:
            await asyncio.sleep(1)
            opened = opened or bool(state.clients)
            alone = 0 if state.clients or not opened else alone + 1
            if alone >= WINDOW_CLOSED_AFTER:
                print("Finestra chiusa: arresto J.A.R.V.I.S.")
                asyncio.get_running_loop().call_soon(stop_server)
                return

    jobs = [warmup(), telemetry_loop(), state.load_wake(), watch_window(), state.tts.monitor()]
    if state.settings["agenda_enabled"]:
        jobs.append(state.agent.warmup())
    if state.home.enabled():
        jobs.append(state.home.warmup())  # il catalogo dei dispositivi è pronto prima del primo comando
    tasks = [asyncio.create_task(c) for c in jobs]
    yield
    await state.cancel_turn()
    for task in tasks:
        task.cancel()
    await state.agenda.close()
    await state.home.close()
    await state.tts.close()
    state.wake.close()


async def close_clients(app: web.Application):
    for ws in list(app[STATE].clients):
        await ws.close()


def create_app(state: State | None = None) -> web.Application:
    app = web.Application(middlewares=[local_only], client_max_size=64 * 1024)
    app[STATE] = state or State()
    app.router.add_get("/", index)
    app.router.add_get("/ws", websocket)
    app.router.add_get("/api/settings", get_settings)
    app.router.add_post("/api/settings", post_settings)
    app.router.add_get("/api/voices", get_voices)
    app.router.add_post("/api/tts/cartesia/resume", resume_cartesia)
    app.router.add_post("/api/llm/resume", resume_llm)
    app.router.add_get("/api/accounts", get_accounts)
    app.router.add_post("/api/accounts", post_account)
    app.router.add_delete("/api/accounts/{id}", delete_account)
    app.router.add_post("/api/accounts/{id}/test", test_account)
    app.router.add_post("/api/home/test", test_home)
    app.router.add_post("/api/accounts/{id}/microsoft/connect", connect_microsoft)
    app.router.add_post("/api/accounts/{id}/google/connect", connect_google)
    app.router.add_get("/api/memory", get_memory)
    app.router.add_delete("/api/memory", delete_memory)
    app.router.add_static("/static", WEB_DIR)
    app.on_response_prepare.append(add_headers)
    app.on_shutdown.append(close_clients)
    app.cleanup_ctx.append(background)
    return app
