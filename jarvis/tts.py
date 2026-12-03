"""Motori di sintesi vocale.

supertonic  rete neurale locale (Supertonic 3, solo CPU) - predefinito
piper       rete neurale locale leggerissima, usa i modelli in models/
cartesia    cloud opzionale, richiede una chiave API (piano gratuito limitato)
"""

import asyncio
import io
import threading
import time
import wave
from concurrent.futures import ThreadPoolExecutor

import aiohttp

from .config import MODELS_DIR

CARTESIA_URL = "https://api.cartesia.ai"
CARTESIA_VERSION = "2026-08-14"
CARTESIA_MODEL = "sonic-3.6"
SUPERTONIC_VOICES = [(f"M{i}", f"Maschile {i}") for i in range(1, 6)] + [
    (f"F{i}", f"Femminile {i}") for i in range(1, 6)
]


def _wav_bytes(pcm: bytes, sample_rate: int) -> bytes:
    out = io.BytesIO()
    with wave.open(out, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(sample_rate)
        wav.writeframes(pcm)
    return out.getvalue()


class SupertonicEngine:
    def __init__(self):
        self._tts = None
        self._styles = {}
        self._lock = threading.Lock()

    @property
    def loaded(self) -> bool:
        return self._tts is not None

    def load(self):
        with self._lock:
            if self._tts is None:
                import psutil
                from supertonic import TTS

                # Pochi thread: latenza quasi identica, consumi molto più bassi.
                threads = max(2, min(4, (psutil.cpu_count(logical=False) or 4) // 2))
                self._tts = TTS(auto_download=True, intra_op_num_threads=threads, inter_op_num_threads=1)

    def synth(self, text: str, voice: str, speed: float, quality: int) -> bytes:
        import numpy as np

        self.load()
        if voice not in self._styles:
            self._styles[voice] = self._tts.get_voice_style(voice_name=voice)
        wav, duration = self._tts.synthesize(
            text=text,
            voice_style=self._styles[voice],
            total_steps=quality,
            speed=speed,
            lang="it",
            silence_duration=0.15,
        )
        rate = self._tts.sample_rate
        samples = wav.reshape(-1)[: int(float(duration.reshape(-1)[0]) * rate)]
        pcm = (np.clip(samples, -1.0, 1.0) * 32767).astype("<i2").tobytes()
        return _wav_bytes(pcm, rate)


class PiperEngine:
    def __init__(self):
        self._voices = {}

    @staticmethod
    def voices() -> list[tuple[str, str]]:
        return [(p.stem, p.stem.split("-")[1].title()) for p in sorted(MODELS_DIR.glob("*.onnx"))]

    def synth(self, text: str, voice: str, speed: float, quality: int) -> bytes:
        from piper import PiperVoice, SynthesisConfig

        available = [v for v, _ in self.voices()]
        if not available:
            raise RuntimeError("Nessun modello Piper nella cartella models/.")
        if voice not in available:
            voice = available[0]
        if voice not in self._voices:
            self._voices[voice] = PiperVoice.load(str(MODELS_DIR / f"{voice}.onnx"))
        model = self._voices[voice]
        chunks = model.synthesize(text, syn_config=SynthesisConfig(length_scale=1.0 / speed))
        return _wav_bytes(b"".join(c.audio_int16_bytes for c in chunks), model.config.sample_rate)


class CartesiaEngine:
    def __init__(self):
        self._session: aiohttp.ClientSession | None = None
        self._voice_cache: dict[str, list[tuple[str, str]]] = {}

    def _http(self) -> aiohttp.ClientSession:
        # Sessione riusata: evita un nuovo handshake TLS a ogni frase.
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=20))
        return self._session

    @staticmethod
    def _headers(key: str) -> dict:
        return {"Authorization": f"Bearer {key}", "Cartesia-Version": CARTESIA_VERSION}

    async def voices(self, key: str) -> list[tuple[str, str]]:
        if key not in self._voice_cache:
            async with self._http().get(
                f"{CARTESIA_URL}/voices", params={"language": "it", "limit": "100"}, headers=self._headers(key)
            ) as response:
                await self._check(response)
                data = await response.json()
            self._voice_cache[key] = [(v["id"], v.get("name", v["id"])) for v in data.get("data", [])]
        return self._voice_cache[key]

    async def synth(self, text: str, voice: str, speed: float, key: str) -> bytes:
        if not voice:
            available = await self.voices(key)
            if not available:
                raise RuntimeError("Cartesia non ha restituito voci italiane.")
            voice = available[0][0]
        body = {
            "model_id": CARTESIA_MODEL,
            "transcript": text,
            "voice": {"id": voice},
            "language": "it",
            "output_format": {"container": "wav", "encoding": "pcm_s16le", "sample_rate": 44100},
            "generation_config": {"speed": speed},
        }
        async with self._http().post(f"{CARTESIA_URL}/tts/bytes", json=body, headers=self._headers(key)) as response:
            await self._check(response)
            return await response.read()

    @staticmethod
    async def _check(response: aiohttp.ClientResponse):
        if response.status >= 400:
            detail = (await response.text())[:160]
            raise RuntimeError(f"Cartesia HTTP {response.status}: {detail}")

    async def close(self):
        if self._session and not self._session.closed:
            await self._session.close()


class TTSService:
    def __init__(self, settings):
        self.settings = settings
        self.supertonic = SupertonicEngine()
        self.piper = PiperEngine()
        self.cartesia = CartesiaEngine()
        # Un solo thread: le sintesi locali restano in ordine e non si contendono la CPU.
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="tts")

    async def _run(self, fn, *args):
        return await asyncio.get_running_loop().run_in_executor(self._pool, fn, *args)

    async def warmup(self):
        """Carica il modello e fa una sintesi a vuoto, così la prima risposta non paga l'avvio."""
        await self._run(self.supertonic.synth, "Pronto.", self.settings["supertonic_voice"], 1.1, 5)

    async def _synth_with(self, engine: str, text: str) -> bytes:
        s = self.settings
        if engine == "cartesia":
            key = s.secret("cartesia_api_key")
            if not key:
                raise RuntimeError("Chiave API Cartesia mancante.")
            return await self.cartesia.synth(text, s["cartesia_voice"], s["speed"], key)
        backend = self.supertonic if engine == "supertonic" else self.piper
        return await self._run(backend.synth, text, s[f"{engine}_voice"], s["speed"], s["quality"])

    async def synthesize(self, text: str) -> dict:
        """Prova il motore scelto, poi ripiega sui motori locali."""
        chosen = self.settings["tts_engine"]
        order = [chosen] + [e for e in ("supertonic", "piper") if e != chosen]
        errors = []
        for engine in order:
            started = time.perf_counter()
            try:
                audio = await self._synth_with(engine, text)
            except Exception as exc:  # un motore guasto non deve ammutolire l'assistente
                errors.append(f"{engine}: {exc}")
                print(f"[tts] {errors[-1]}")
                continue
            return {
                "audio": audio,
                "engine": engine,
                "ms": round((time.perf_counter() - started) * 1000),
                "warning": errors[0] if errors else None,
            }
        raise RuntimeError("Nessun motore vocale disponibile. " + " | ".join(errors))

    async def voices(self, engine: str) -> list[tuple[str, str]]:
        if engine == "supertonic":
            return SUPERTONIC_VOICES
        if engine == "piper":
            return self.piper.voices()
        key = self.settings.secret("cartesia_api_key")
        return await self.cartesia.voices(key) if key else []

    async def close(self):
        await self.cartesia.close()
        self._pool.shutdown(wait=False, cancel_futures=True)
