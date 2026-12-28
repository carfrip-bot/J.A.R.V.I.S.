"""Streaming delle risposte: Groq (cloud), Gemini (cloud) e Ollama (locale), in catena.

Si parte dal modello scelto e si scende: Groq -> Gemini -> Ollama. Un modello senza chiave API viene saltato;
uno che fallisce prima di emettere testo (errore, sovraccarico, nessuna risposta in tempo) lascia il posto al
successivo e viene escluso per un po', così i turni seguenti non pagano ogni volta il tentativo a vuoto.
Ogni modello usa sempre la propria impostazione: ripiegare non cambia nulla di ciò che l'utente ha scelto.
"""

import asyncio
import contextlib
import io
import json
import time
import wave

import aiohttp

from .config import GEMINI_FALLBACKS, GROQ_BASE, GROQ_MODELS, HISTORY_LIMIT, OLLAMA_BASE


class LLMError(RuntimeError):
    def __init__(self, message: str, status: int | None = None, retry_after: str | None = None):
        super().__init__(message)
        self.status = status
        try:
            self.retry_after = float(retry_after)  # secondi indicati dal fornitore
        except (TypeError, ValueError):
            self.retry_after = 30.0


def _window(messages: list[dict]) -> list[dict]:
    recent = messages[-HISTORY_LIMIT:]
    while recent and recent[0]["role"] != "user":
        recent = recent[1:]
    return recent


async def ollama_messages(model: str, messages: list[dict], tools: list | None = None, temperature: float | None = None):
    """Messaggi in streaming da Ollama, con le eventuali chiamate a strumenti. Chiudere il generatore ferma il modello."""
    payload = {"model": model, "messages": messages, "stream": True, "think": False, "keep_alive": "30m"}
    if tools:
        payload["tools"] = tools
    if temperature is not None:
        payload["options"] = {"temperature": temperature}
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
                    if message := chunk.get("message"):
                        yield message
                    if chunk.get("done"):
                        break
    except aiohttp.ClientError as exc:
        raise LLMError(
            f"Impossibile connettersi a Ollama. Avvialo e verifica che il modello '{model}' sia scaricato. ({exc})"
        ) from exc


async def _stream_ollama(model: str, messages: list[dict], system_prompt: str):
    history = [{"role": m["role"], "content": m["content"]} for m in _window(messages)]
    async with contextlib.aclosing(ollama_messages(model, [{"role": "system", "content": system_prompt}] + history)) as stream:
        async for message in stream:
            if content := message.get("content"):
                yield content


# Dal più rapido al più compatibile: non tutti i modelli accettano il ragionamento minimo.
THINKING_LEVELS = ("MINIMAL", "LOW", None)
BUSY_CODES = {429, 500, 503, 504}
_thinking_by_model: dict[str, int] = {}  # livello già accettato da ciascun modello


def _rejects_thinking(exc: Exception) -> bool:
    return getattr(exc, "code", None) == 400 and "thinking" in str(exc).lower()


async def _stream_gemini(api_key: str, model: str, messages: list[dict], system_prompt: str, notify=None, tools=None):
    """Testo in streaming; con `tools` anche le chiamate agli strumenti, nel formato di Ollama."""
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
        if tools:
            declarations = [
                types.FunctionDeclaration(name=f["name"], description=f["description"], parameters_json_schema=f["parameters"])
                for f in (tool["function"] for tool in tools)
            ]
            options["tools"] = [types.Tool(function_declarations=declarations)]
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
                        if tools and (calls := chunk.function_calls):
                            replied = True
                            for call in calls:
                                yield {"function": {"name": call.name, "arguments": dict(call.args or {})}}
                        elif text := getattr(chunk, "text", None):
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


# ---------------------------------------------------------------------------------------- Groq
_groq_without_reasoning: set[str] = set()  # modelli che rifiutano i parametri di ragionamento


def _reasoning_options(model: str) -> dict:
    """Ragionamento al minimo e mai nel testo: la risposta va letta ad alta voce."""
    if model.startswith("openai/gpt-oss"):
        return {"reasoning_effort": "low", "include_reasoning": False}
    if model.startswith("qwen/"):
        return {"reasoning_effort": "none"}
    return {}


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
    """Estrae il testo da un flusso SSE «chat completions» (il campo del ragionamento viene ignorato)."""
    async for raw in lines:
        line = (raw.decode("utf-8", "replace") if isinstance(raw, bytes) else raw).strip()
        if not line.startswith("data:"):
            continue
        data = line[5:].strip()
        if data == "[DONE]":
            return
        try:
            event = json.loads(data)
        except ValueError:
            continue
        if event.get("error"):
            raise LLMError(f"Groq: {_error_text(data)}")
        for choice in event.get("choices") or []:
            if text := (choice.get("delta") or {}).get("content"):
                yield text


_groq_busy_until: dict[str, float] = {}  # modelli Groq oltre quota, fino a quando


async def _stream_groq(api_key: str, model: str, messages: list[dict], system_prompt: str, tools=None):
    """Il modello scelto e, se è oltre quota o sovraccarico, gli altri di Groq: ognuno ha i suoi limiti e risponde
    molto prima del ripiego su un altro fornitore. La scelta dell'utente non cambia."""
    candidates = list(dict.fromkeys((model, *GROQ_MODELS)))
    ready = [m for m in candidates if time.monotonic() >= _groq_busy_until.get(m, 0)] or candidates
    failure = None
    for current in ready:
        replied = False
        try:
            async with contextlib.aclosing(_stream_groq_model(api_key, current, messages, system_prompt, tools)) as stream:
                async for item in stream:
                    replied = True
                    yield item
            return
        except LLMError as exc:
            # Chiave rifiutata, rete o risposta già iniziata: cambiare modello non serve.
            if replied or (current == model and exc.status not in BUSY_CODES):
                raise
            if exc.status in BUSY_CODES:
                _groq_busy_until[current] = time.monotonic() + exc.retry_after
            failure = failure or exc
            print(f"[llm] Groq, {current}: {exc}")
    raise failure


async def _stream_groq_model(api_key: str, model: str, messages: list[dict], system_prompt: str, tools=None):
    """Testo in streaming; con `tools` (senza streaming) solo le chiamate agli strumenti."""
    if not api_key:
        raise LLMError("Chiave API Groq mancante: inseriscila nelle impostazioni.", 401)
    history = [{"role": m["role"], "content": m["content"]} for m in _window(messages) if m["content"]]
    headers = {"Authorization": f"Bearer {api_key}", "Accept": "text/event-stream"}
    timeout = aiohttp.ClientTimeout(total=None, sock_connect=5, sock_read=60)
    for attempt in range(2):
        payload = {
            "model": model,
            "messages": [{"role": "system", "content": system_prompt}] + history,
            "stream": True,
            "max_completion_tokens": 1024,  # comprende il ragionamento
        }
        options = {} if model in _groq_without_reasoning else _reasoning_options(model)
        payload.update(options)
        if tools:
            payload.update(tools=tools, tool_choice="auto", temperature=0, stream=False)
        try:
            async with aiohttp.ClientSession(timeout=timeout, read_bufsize=2**20) as session:
                async with session.post(f"{GROQ_BASE}/chat/completions", json=payload, headers=headers) as response:
                    if response.status >= 400:
                        detail = _error_text(await response.text())
                        if attempt == 0 and response.status == 400 and options and "reasoning" in detail.lower():
                            _groq_without_reasoning.add(model)  # parametro non accettato: si riprova senza
                            continue
                        raise LLMError(f"Groq HTTP {response.status}: {detail}", response.status, response.headers.get("retry-after"))
                    if tools:
                        choices = (await response.json()).get("choices") or [{}]
                        for call in (choices[0].get("message") or {}).get("tool_calls") or []:
                            yield {"function": call.get("function") or {}}
                        return
                    async for text in _sse_text(response.content):
                        yield text
                    return
        except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
            raise LLMError(f"Impossibile raggiungere Groq: {exc}") from exc


STT_MODEL = "whisper-large-v3-turbo"
STT_TIMEOUT_S = 4  # oltre, fa prima il PC


async def transcribe_groq(api_key: str, pcm: bytes, hint: str) -> str:
    """Trascrive PCM16 mono a 16 kHz. `hint` sono parole suggerite al modello, come i nomi di casa."""
    if time.monotonic() < _groq_busy_until.get(STT_MODEL, 0):
        raise LLMError("Groq: trascrizione oltre quota", 429)
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(16000)
        audio.writeframes(pcm)
    form = aiohttp.FormData({
        "model": STT_MODEL, "language": "it", "prompt": hint, "temperature": "0", "response_format": "verbose_json",
    })
    form.add_field("file", buffer.getvalue(), filename="comando.wav", content_type="audio/wav")
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=STT_TIMEOUT_S)) as session:
            async with session.post(f"{GROQ_BASE}/audio/transcriptions", data=form,
                                    headers={"Authorization": f"Bearer {api_key}"}) as response:
                if response.status >= 400:
                    error = LLMError(f"Groq HTTP {response.status}: {_error_text(await response.text())}",
                                     response.status, response.headers.get("retry-after"))
                    if error.status in BUSY_CODES:
                        _groq_busy_until[STT_MODEL] = time.monotonic() + error.retry_after
                    raise error
                body = await response.json()
    except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as exc:
        raise LLMError(f"Impossibile raggiungere Groq: {exc!r}") from exc
    segments = body.get("segments")
    if segments is None:
        return str(body.get("text", "")).strip()
    return " ".join(str(s.get("text", "")).strip() for s in segments
                    if s.get("no_speech_prob", 0) < 0.6 and s.get("avg_logprob", 0) > -1.2)


# ---------------------------------------------------------------------------------------- catena
CHAIN = ("groq", "gemini", "ollama")
LABELS = {"groq": "Groq", "gemini": "Gemini", "ollama": "il modello locale"}
FIRST_TEXT_TIMEOUT_S = {"groq": 20, "gemini": 25, "ollama": 120}
TOOL_TIMEOUT_S = 12  # per fornitore: la scelta dello strumento è breve e precede ogni risposta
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

    # ---------------------------------------------------------------- agenda e posta in cloud
    def _cloud_order(self) -> list[str]:
        names = ("gemini", "groq") if self.settings["provider"] == "gemini" else ("groq", "gemini")
        configured = [p for p in names if self.settings.secret(f"{p}_api_key")]
        return [p for p in configured if not self._cooling(p)] or configured

    async def cloud_messages(self, model: str, messages: list[dict], tools: list | None = None, temperature: float | None = None):
        """Come ollama_messages, ma sui modelli cloud con una chiave. `model` si ignora: ognuno usa il suo."""
        system_prompt, history = messages[0]["content"], messages[1:]
        errors = []
        for provider in self._cloud_order():
            stream, started = self._open(provider, history, system_prompt, None, tools), False
            try:
                if tools:
                    async def collect():
                        return [call async for call in stream if isinstance(call, dict)]

                    calls = await asyncio.wait_for(collect(), TOOL_TIMEOUT_S)
                    yield {"content": "", "tool_calls": calls}
                else:
                    first = await self._first_text(stream, provider)
                    started = True
                    yield {"content": first}
                    async for text in stream:
                        yield {"content": text}
            except Exception as exc:
                if started:
                    raise
                with contextlib.suppress(Exception):
                    await stream.aclose()
                errors.append(f"{LABELS[provider]}: {str(exc) or type(exc).__name__}")
                print(f"[llm] {errors[-1]}")
                if getattr(exc, "status", None) != 400:  # una richiesta rifiutata non deve escludere il modello dalla chat
                    self._failed(provider, exc)
                continue
            self._succeeded(provider)
            return
        raise LLMError(" | ".join(errors) or "Nessuna chiave API Groq o Gemini per la modalità cloud.")

    # ---------------------------------------------------------------- risposta
    def _open(self, provider: str, messages: list[dict], system_prompt: str, notify, tools=None):
        s = self.settings
        if provider == "groq":
            return _stream_groq(s.secret("groq_api_key"), s["groq_model"], messages, system_prompt, tools)
        if provider == "gemini":
            return _stream_gemini(s.secret("gemini_api_key"), s["gemini_model"], messages, system_prompt, notify, tools)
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
