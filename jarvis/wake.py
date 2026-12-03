"""Wake-word locale: whisper "base" trascrive i brevi spezzoni di parlato inviati dal browser.

L'audio non lascia il PC. Le frasi sono libere: il confronto è sul testo, tollerante agli errori.
"""

import asyncio
import re
import threading
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from difflib import SequenceMatcher

SAMPLE_RATE = 16000
MIN_BYTES, MAX_BYTES = int(SAMPLE_RATE * 0.3) * 2, SAMPLE_RATE * 10 * 2
MODEL = "base"
MAX_PENDING = 2


def parse_phrases(text: str) -> list[str]:
    return [p.strip() for p in text.split(",") if _words(p)]


def _normalize(word: str) -> str:
    plain = unicodedata.normalize("NFKD", word.lower()).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]", "", plain)


def _words(text: str) -> list[str]:
    return [n for w in text.split() if (n := _normalize(w))]


def _ratio(a: str, b: str) -> float:
    return SequenceMatcher(None, a, b).ratio()


def _similar(heard: list[str], wanted: list[str]) -> bool:
    name = wanted[-1]
    if len(heard) == len(wanted):
        scores = [_ratio(h, w) for h, w in zip(heard, wanted)]
        # L'ultima parola (di solito il nome) deve reggere da sola: "Mario" non è "Jarvis".
        if min(scores) >= 0.6 and scores[-1] >= 0.65 and sum(scores) / len(scores) >= 0.75:
            return True
    # Parole unite o spezzate dalla trascrizione ("ciò i arvis").
    joined = "".join(heard)
    return _ratio(joined, "".join(wanted)) >= 0.82 and _ratio(joined[-len(name):], name) >= 0.65


def match_wake(transcript: str, phrases: list[str]) -> tuple[str, str] | None:
    """Cerca una frase di attivazione all'inizio. Ritorna (frase, eventuale comando che segue)."""
    tokens = [(w, n) for w in transcript.split() if (n := _normalize(w))]
    for skip in (0, 1):  # tollera un intercalare iniziale ("ehi, ciao Jarvis")
        for phrase in phrases:
            wanted = _words(phrase)
            for size in (len(wanted), len(wanted) + 1, len(wanted) - 1):
                window = tokens[skip : skip + size]
                if size < 1 or len(window) != size or not _similar([n for _, n in window], wanted):
                    continue
                rest = [w for w, _ in tokens[skip + size :]]
                return phrase, " ".join(rest) if len(rest) >= 2 else ""
    return None


class WakeDetector:
    def __init__(self):
        self._model = None
        self._lock = threading.Lock()
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="wake")
        self._pending = 0
        self.failed = False

    @property
    def status(self) -> str:
        return "ready" if self._model else "error" if self.failed else "loading"

    def _load(self):
        with self._lock:
            if self._model is None:
                import psutil
                from faster_whisper import WhisperModel

                threads = max(2, min(4, (psutil.cpu_count(logical=False) or 4) // 2))
                self._model = WhisperModel(MODEL, device="cpu", compute_type="int8", cpu_threads=threads)

    def _transcribe(self, pcm: bytes, phrases: list[str]) -> str:
        import numpy as np

        self._load()
        audio = np.frombuffer(pcm, "<i2").astype(np.float32) / 32768
        # Suggerisce solo il nome, non l'intera frase: così il rumore non la "inventa".
        names = " ".join(dict.fromkeys(p.split()[-1].title() for p in phrases))
        segments, _ = self._model.transcribe(
            audio, language="it", beam_size=1, condition_on_previous_text=False,
            without_timestamps=True, hotwords=names,
        )
        return " ".join(s.text.strip() for s in segments if s.no_speech_prob < 0.6 and s.avg_logprob > -1.2)

    async def load(self):
        try:
            await asyncio.get_running_loop().run_in_executor(self._pool, self._load)
            self.failed = False
        except Exception as exc:
            self.failed = True
            print(f"[wake] modello non disponibile: {exc}")

    async def detect(self, pcm: bytes, phrases: list[str]) -> tuple[str, str] | None:
        valid = MIN_BYTES <= len(pcm) <= MAX_BYTES and len(pcm) % 2 == 0
        # In un ambiente rumoroso meglio scartare che accumulare ritardo.
        if not valid or not phrases or self._pending >= MAX_PENDING:
            return None
        self._pending += 1
        try:
            text = await asyncio.get_running_loop().run_in_executor(self._pool, self._transcribe, pcm, phrases)
        finally:
            self._pending -= 1
        return match_wake(text, phrases)

    def close(self):
        self._pool.shutdown(wait=False, cancel_futures=True)
