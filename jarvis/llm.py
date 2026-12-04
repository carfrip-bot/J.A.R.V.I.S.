"""Streaming delle risposte: Grok (cloud), Gemini (cloud) e Ollama (locale), in catena.

Si parte dal modello scelto e si scende: Grok -> Gemini -> Ollama. Un modello senza chiave API viene saltato;
uno che fallisce prima di emettere testo (errore, sovraccarico, nessuna risposta in tempo) lascia il posto al
successivo e viene escluso per un po', così i turni seguenti non pagano ogni volta il tentativo a vuoto.
Ogni modello usa sempre la propria impostazione: ripiegare non cambia nulla di ciò che l'utente ha scelto.
"""

import asyncio
import contextlib
import json
import time

import aiohttp

from .config import GEMINI_FALLBACKS, GROK_BASE, HISTORY_LIMIT, OLLAMA_BASE


class LLMError(RuntimeError):
    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


def _window(messages: list[dict]) -> list[dict]:
    recent = messages[-HISTORY_LIMIT:]
    while recent and recent[0]["role"] != "user":
        recent = recent[1:]
    return recent


async def _stream_ollama(model: str, messages: list[dict], system_prompt: str):
    payload = {
        "model": model,
        "messages": [{"role": "system", "content": system_prompt}] + _window(messages),
        "stream": True,
        "think": False,
        "keep_alive": "30m",
    }
    timeout = aiohttp.ClientTimeout(total=None, sock_connect=5, sock_read=120)
    try:
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.post(f"{OLLAMA_BASE}/api/chat", json=payload) as response:
                if response.status >= 400:
                    raise LLMError(f"Ollama HTTP {response.status}: {(await response.text())[:200]}")
                async for line in response.content:
                    if not line.strip():
                        continue
                    chunk = json.loads(line)
                    if error := chunk.get("error"):
                        raise LLMError(f"Ollama: {error}")
                    if content := chunk.get("message", {}).get("content"):
                        yield content
                    if chunk.get("done"):
                        break
    except aiohttp.ClientError as exc:
        raise LLMError(
            f"Impossibile connettersi a Ollama. Avvialo e verifica che il modello '{model}' sia scaricato. ({exc})"
        ) from exc


# Dal più rapido al più compatibile: non tutti i modelli accettano il ragionamento minimo.
THINKING_LEVELS = ("MINIMAL", "LOW", None)
BUSY_CODES = {429, 500, 503, 504}
_thinking_by_model: dict[str, int] = {}  # livello già accettato da ciascun modello


def _rejects_thinking(exc: Exception) -> bool:
    return getattr(exc, "code", None) == 400 and "thinking" in str(exc).lower()


async def _stream_gemini(api_key: str, model: str, messages: list[dict], system_prompt: str, notify=None):
    if not api_key:
        raise LLMError("Chiave API Gemini mancante: inseriscila nelle impostazioni.")
    try:
        from google import genai
        from google.genai import types
    except ImportError as exc:
        raise LLMError("Pacchetto 'google-genai' non installato.") from exc

    contents = [
        types.Content(
            role="model" if m["role"] == "assistant" else "user",
            parts=[types.Part.from_text(text=m["content"])],
        )
        for m in _window(messages)
        if m["content"]
    ]
    def config(level: str | None):
        # Il ragionamento consuma token di uscita: oltre il livello minimo serve più margine.
        options = {"system_instruction": system_prompt, "max_output_tokens": 512 if level == "MINIMAL" else 2048}
        if level:
            options["thinking_config"] = types.ThinkingConfig(thinking_level=level)
        return types.GenerateContentConfig(**options)

    # Se il modello scelto è sovraccarico (o oltre quota) si provano i ripieghi, solo per questa risposta.
    candidates = list(dict.fromkeys((model, *GEMINI_FALLBACKS)))
    replied = False
    try:
        client = genai.Client(api_key=api_key)
        for position, current in enumerate(candidates):
            index = _thinking_by_model.get(current, 0)
            while True:
                try:
                    stream = await client.aio.models.generate_content_stream(
                        model=current, contents=contents, config=config(THINKING_LEVELS[index])
                    )
                    async for chunk in stream:
                        if text := getattr(chunk, "text", None):
                            replied = True
                            yield text
                    return
                except Exception as exc:
                    if replied:
                        raise
                    if index + 1 < len(THINKING_LEVELS) and _rejects_thinking(exc):
                        index += 1
                        _thinking_by_model[current] = index
                        continue
                    if current == candidates[-1] or getattr(exc, "code", None) not in BUSY_CODES:
                        raise
                    if notify:
                        notify(f"{current} è sovraccarico: provo con {candidates[position + 1]}.")
                    break
    except Exception as exc:
        status = getattr(exc, "code", None)
        if status in BUSY_CODES:
            raise LLMError("I server Gemini sono sovraccarichi o la quota è esaurita: riprovi tra poco.", status) from exc
        raise LLMError(f"Errore Gemini ({model}): {exc}", status) from exc


# ---------------------------------------------------------------------------------------- Grok (xAI)
_grok_without_reasoning: set[str] = set()  # modelli che rifiutano il parametro di ragionamento


def _error_text(raw: str) -> str:
    try:
        body = json.loads(raw)
    except ValueError:
        return raw[:200]
    error = body.get("error", body) if isinstance(body, dict) else body
    if isinstance(error, dict):
        error = error.get("message") or error
    return str(error)[:200]


async def _sse_text(lines):
    """Estrae il testo da un flusso SSE della Responses API di xAI (ignora i tanti eventi di ragionamento)."""
    async for raw in lines:
        line = (raw.decode("utf-8", "replace") if isinstance(raw, bytes) else raw).strip()
        if not line.startswith("data:"):
            continue
        data = line[5:].strip()
        if not data or data == "[DONE]":
            continue
        try:
            event = json.loads(data)
        except ValueError:
            continue
        kind = event.get("type", "")
        if kind == "response.output_text.delta":
            if text := event.get("delta"):
                yield text
        elif kind in ("response.failed", "error"):
            detail = event.get("error") or (event.get("response") or {}).get("error") or event
            raise LLMError(f"Grok: {_error_text(json.dumps(detail))}")
        elif kind == "response.completed":
            return


async def _stream_grok(api_key: str, model: str, messages: list[dict], system_prompt: str):
    if not api_key:
        raise LLMError("Chiave API Grok mancante: inseriscila nelle impostazioni.", 401)
    history = [{"role": m["role"], "content": m["content"]} for m in _window(messages) if m["content"]]
    headers = {"Authorization": f"Bearer {api_key}", "Accept": "text/event-stream"}
    # sock_read: gli eventi di ragionamento tengono viva la connessione, il limite sul primo testo lo mette il router.
    timeout = aiohttp.ClientTimeout(total=None, sock_connect=5, sock_read=60)
    for attempt in range(2):
        payload = {
            "model": model,
            "input": [{"role": "system", "content": system_prompt}] + history,
            "stream": True,
            "store": False,
            "max_output_tokens": 2048,  # il ragionamento consuma token di uscita
        }
        if model not in _grok_without_reasoning:
            payload["reasoning"] = {"effort": "low"}  # all'impostazione predefinita (high) il primo testo arriva troppo tardi per la voce
        try:
            # read_bufsize alto: gli eventi finali possono portare il ragionamento cifrato su una riga molto lunga.
            async with aiohttp.ClientSession(timeout=timeout, read_bufsize=2**20) as session:
                async with session.post(f"{GROK_BASE}/responses", json=payload, headers=headers) as response:
                    if response.status >= 400:
                        detail = _error_text(await response.text())
                        if attempt == 0 and response.status == 400 and "reasoning" in payload and "reasoning" in detail.lower():
                            _grok_without_reasoning.add(model)  # modello senza ragionamento regolabile: si riprova senza
                            continue
                        raise LLMError(f"Grok HTTP {response.status}: {detail}", response.status)
                    async for text in _sse_text(response.content):
                        yield text
                    return
        except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
            raise LLMError(f"Impossibile raggiungere Grok: {exc}") from exc


# ---------------------------------------------------------------------------------------- catena
CHAIN = ("grok", "gemini", "ollama")
LABELS = {"grok": "Grok", "gemini": "Gemini", "ollama": "il modello locale"}
FIRST_TEXT_TIMEOUT_S = {"grok": 20, "gemini": 25, "ollama": 120}
COOLDOWN_BUSY_S = 60  # sovraccarico, rete, 5xx, 429
COOLDOWN_ACCOUNT_S = 600  # chiave rifiutata, credito finito, permessi: finché non cambia qualcosa si riprova di rado


class LLMRouter:
    def __init__(self, settings, on_change=None):
        self.settings = settings
        # Stato dei modelli cloud solo in memoria, mai nelle impostazioni: le scelte dell'utente non cambiano.
        self._until: dict[str, tuple[float, str]] = {}  # modello -> (fino a quando, "busy" | "account")
        self._recovering: set[str] = set()
        self._on_change = on_change or (lambda message: None)

    # ---------------------------------------------------------------- stato
    def _configured(self) -> list[str]:
        chain = CHAIN[CHAIN.index(self.settings["provider"]):]
        return [p for p in chain if p == "ollama" or self.settings.secret(f"{p}_api_key")]

    def _cooling(self, provider: str) -> bool:
        entry = self._until.get(provider)
        return bool(entry) and time.monotonic() < entry[0]

    def order(self) -> list[str]:
        configured = self._configured()
        return [p for p in configured if not self._cooling(p)] or configured

    def status(self) -> dict:
        order, now = self.order(), time.monotonic()
        return {
            "active": order[0],
            "model": self.settings[f"{order[0]}_model"],
            "fallback": order[0] != self.settings["provider"],
            "cooling": {p: {"reason": r, "seconds": round(t - now)} for p, (t, r) in self._until.items() if t > now},
        }

    def resume(self, message: str | None = None):
        """Riprova subito i modelli cloud (a mano, o dopo aver ricaricato il credito)."""
        had = bool(self._until)
        self._until.clear()
        self._on_change(message if had else None)

    def resume_provider(self, provider: str, message: str | None = None):
        had = self._until.pop(provider, None) is not None
        self._on_change(message if had else None)

    def _failed(self, provider: str, exc: Exception):
        if provider == "ollama":  # ultimo ripiego: si riprova sempre
            return
        account = getattr(exc, "status", None) in (401, 402, 403, 404)
        seconds = COOLDOWN_ACCOUNT_S if account else COOLDOWN_BUSY_S
        self._until[provider] = (time.monotonic() + seconds, "account" if account else "busy")
        self._recovering.add(provider)
        self._on_change(None)

    def _succeeded(self, provider: str):
        self._until.pop(provider, None)
        if provider in self._recovering:
            self._recovering.discard(provider)
            self._on_change(f"{LABELS[provider]} è di nuovo disponibile.")

    # ---------------------------------------------------------------- risposta
    def _open(self, provider: str, messages: list[dict], system_prompt: str, notify):
        s = self.settings
        if provider == "grok":
            return _stream_grok(s.secret("grok_api_key"), s["grok_model"], messages, system_prompt)
        if provider == "gemini":
            return _stream_gemini(s.secret("gemini_api_key"), s["gemini_model"], messages, system_prompt, notify)
        return _stream_ollama(s["ollama_model"], messages, system_prompt)

    @staticmethod
    async def _first_text(stream, provider: str) -> str:
        seconds = FIRST_TEXT_TIMEOUT_S[provider]
        try:
            return await asyncio.wait_for(stream.__anext__(), seconds)
        except StopAsyncIteration:
            raise LLMError(f"{LABELS[provider]} ha risposto senza testo.") from None
        except asyncio.TimeoutError:
            raise LLMError(f"{LABELS[provider]} non risponde (oltre {seconds} s).") from None

    async def stream(self, messages: list[dict], system_prompt: str, notify=None):
        order, errors = self.order(), []
        for position, provider in enumerate(order):
            stream, started = self._open(provider, messages, system_prompt, notify), False
            try:
                first = await self._first_text(stream, provider)
                started = True
                yield first
                async for text in stream:
                    yield text
            except Exception as exc:
                if started:  # una risposta già iniziata non si può ricucire con un altro modello
                    raise
                with contextlib.suppress(Exception):
                    await stream.aclose()
                errors.append(f"{LABELS[provider]}: {exc}")
                print(f"[llm] {errors[-1]}")
                self._failed(provider, exc)
                if notify and position + 1 < len(order):
                    notify(f"{LABELS[provider]} non disponibile: passo a {LABELS[order[position + 1]]}. {str(exc)[:110]}")
                continue
            self._succeeded(provider)
            return
        raise LLMError("Nessun modello disponibile. " + " | ".join(errors))


async def installed_ollama_models() -> list[str]:
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=1.5)) as session:
            async with session.get(f"{OLLAMA_BASE}/api/tags") as response:
                return [m["name"] for m in (await response.json()).get("models", [])]
    except Exception:
        return []
