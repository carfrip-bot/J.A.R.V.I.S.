"""Streaming delle risposte da Ollama (locale) o Gemini (cloud)."""

import json

import aiohttp

from .config import GEMINI_FALLBACKS, HISTORY_LIMIT, OLLAMA_BASE


class LLMError(RuntimeError):
    pass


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
        if getattr(exc, "code", None) in BUSY_CODES:
            raise LLMError("I server Gemini sono sovraccarichi o la quota è esaurita: riprovi tra poco.") from exc
        raise LLMError(f"Errore Gemini ({model}): {exc}") from exc


def stream_reply(settings, messages: list[dict], system_prompt: str, notify=None):
    if settings["provider"] == "ollama":
        return _stream_ollama(settings.model, messages, system_prompt)
    return _stream_gemini(settings.secret("gemini_api_key"), settings.model, messages, system_prompt, notify)


async def installed_ollama_models() -> list[str]:
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=1.5)) as session:
            async with session.get(f"{OLLAMA_BASE}/api/tags") as response:
                return [m["name"] for m in (await response.json()).get("models", [])]
    except Exception:
        return []
