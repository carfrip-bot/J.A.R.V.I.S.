"""Wake-word locale: whisper "base" trascrive i brevi spezzoni di parlato inviati dal browser.

La chiamata si riconosce solo sul PC. Con i modelli cloud, quello che è stato detto con il nome o subito dopo può
essere trascritto dal servizio remoto (`remote`); tutto il resto non esce. Le frasi sono libere: il confronto è sul testo, tollerante agli errori.
«base» basta per riconoscere il nome ma non per capire il resto: quello che viene detto dopo si ritrascrive con "small".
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
COMMAND_MODEL = "small"
MAX_PENDING = 2
# Aiuta la seconda trascrizione: senza, «small» storpia i comandi («spendi la sonba» per «spegni la soundbar»).
# Sono parole, non frasi intere, e «base» non le riceve: ascolta anche i rumori e non deve trovarci dei comandi.
COMMAND_WORDS = "accendi, spegni, soundbar, TV, bajour"
LONG_SEGMENT = SAMPLE_RATE * 5  # byte di 2,5 s: oltre, c'è probabilmente più del solo nome, anche se «base» non l'ha colto
NAME = "jarvis"  # detto chiaro basta anche senza il resto della frase, che «base» spesso storpia («Betty Jarvis»)
# Una parola sola dopo il nome vale come comando («buonanotte»), ma non un intercalare.
_FILLERS = {"ciao", "jarvis", "ecco", "allora", "signore", "pronto", "grazie", "senti", "scusa", "dimmi"}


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


def _command(words: list[str]) -> str:
    """Le parole dette dopo il nome, se sono un comando e non un rumore o un intercalare."""
    if len(words) == 1:
        word = _normalize(words[0])
        if len(word) < 4 or word in _FILLERS:
            return ""
    # «spegni, la soundbar»: la virgola dopo il verbo viene dall'elenco di parole suggerito al modello.
    return re.sub(r"^(accendi|spegni),", r"\1", " ".join(words), flags=re.IGNORECASE)


def match_wake(transcript: str, phrases: list[str], anywhere: bool = True, name_alone: bool = True) -> tuple[str, str] | None:
    """Cerca la chiamata. Ritorna (frase, eventuale comando che segue).

    All'inizio basta una somiglianza approssimativa. Con `anywhere` vale anche una frase ben riconosciuta più avanti
    (prima può esserci la TV o un discorso, senza pause) e il solo nome, se esatto, fra le prime quattro parole."""
    tokens = [(w, n) for w in transcript.split() if (n := _normalize(w))]

    def found(phrase: str, after: int) -> tuple[str, str]:
        return phrase, _command([w for w, _ in tokens[after:]])

    for skip in (0, 1):  # tollera un intercalare iniziale ("ehi, ciao Jarvis")
        for phrase in phrases:
            wanted = _words(phrase)
            for size in (len(wanted), len(wanted) + 1, len(wanted) - 1):
                window = tokens[skip : skip + size]
                if size < 1 or len(window) != size or not _similar([n for _, n in window], wanted):
                    continue
                return found(phrase, skip + size)
    if not anywhere:
        return None
    for i in range(len(tokens)):
        for phrase in phrases:
            wanted = _words(phrase)
            window = tokens[i : i + len(wanted)]
            # Una frase di una parola sola, cercata ovunque, scatterebbe di continuo.
            if len(wanted) > 1 and len(window) == len(wanted) and all(_ratio(n, w) >= 0.8 for (_, n), w in zip(window, wanted)):
                return found(phrase, i + len(wanted))
    for i, (_, heard) in enumerate(tokens[:4] if name_alone else []):
        for phrase in phrases:
            if heard == NAME and _words(phrase)[-1] == NAME:
                return found(phrase, i + 1)
    return None


def _hint(phrases: list[str], accurate: bool) -> str:
    # Per riconoscere la chiamata si suggerisce solo il nome, non l'intera frase: così il rumore non la "inventa".
    names = " ".join(dict.fromkeys(p.split()[-1].title() for p in phrases))
    return f"{names}, {COMMAND_WORDS}" if accurate else names


def _echoes(text: str, hint: str) -> bool:
    """Su un rumore il modello può ripetere il suggerimento: non è un comando."""
    words = _words(text)
    return len(words) >= 3 and set(words) <= set(_words(hint))


class WakeDetector:
    def __init__(self, remote=None):
        # `remote(pcm, suggerimento)`: trascrizione in cloud, oppure None se non va usata o non riesce.
        self.remote = remote
        self._model = None
        self._command_model = None
        self._command_loading = False
        self._lock = threading.Lock()
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="wake")
        self._command_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="command")
        self._pending = 0
        self.failed = False

    @property
    def status(self) -> str:
        return "ready" if self._model else "error" if self.failed else "loading"

    @staticmethod
    def _new_model(name: str, most_threads: int):
        import psutil
        from faster_whisper import WhisperModel

        threads = max(2, min(most_threads, (psutil.cpu_count(logical=False) or 4) // 2))
        return WhisperModel(name, device="cpu", compute_type="int8", cpu_threads=threads)

    def _load(self):
        with self._lock:
            if self._model is None:
                self._model = self._new_model(MODEL, 4)

    def _load_command(self):
        try:
            self._command_model = self._new_model(COMMAND_MODEL, 8)
        except Exception as exc:  # senza, i comandi si trascrivono con «base»
            print(f"[wake] modello {COMMAND_MODEL} non disponibile: {exc}")
        finally:
            self._command_loading = False

    def load_command(self):
        """Carica il modello preciso senza far aspettare nessuno: il primo scaricamento pesa centinaia di MB.
        Un thread «daemon», così chiudere JARVIS non resta in attesa della fine dello scaricamento."""
        if self._command_model is None and not self._command_loading:
            self._command_loading = True
            threading.Thread(target=self._load_command, daemon=True, name="command-model").start()

    def _transcribe(self, pcm: bytes, phrases: list[str], accurate: bool = False) -> str:
        import numpy as np

        self._load()
        audio = np.frombuffer(pcm, "<i2").astype(np.float32) / 32768
        model = (self._command_model or self._model) if accurate else self._model
        segments, _ = model.transcribe(
            audio, language="it", beam_size=5 if accurate else 1, condition_on_previous_text=False,
            without_timestamps=True, hotwords=_hint(phrases, accurate),
        )
        return " ".join(s.text.strip() for s in segments if s.no_speech_prob < 0.6 and s.avg_logprob > -1.2)

    async def _run(self, pcm: bytes, phrases: list[str], accurate: bool = False) -> str:
        pool = self._command_pool if accurate else self._pool
        return await asyncio.get_running_loop().run_in_executor(pool, self._transcribe, pcm, phrases, accurate)

    async def _precise(self, pcm: bytes, phrases: list[str]) -> str | None:
        """La trascrizione migliore di un comando: in cloud se si può, altrimenti «small» sul PC, se c'è."""
        if self.remote:
            hint = _hint(phrases, True)
            text = await self.remote(pcm, hint)
            if text is not None:
                return "" if _echoes(text, hint) else text
        return await self._run(pcm, phrases, accurate=True) if self._command_model else None

    async def load(self):
        try:
            await asyncio.get_running_loop().run_in_executor(self._pool, self._load)
            self.failed = False
        except Exception as exc:
            self.failed = True
            print(f"[wake] modello non disponibile: {exc}")

    @staticmethod
    def _valid(pcm: bytes) -> bool:
        return MIN_BYTES <= len(pcm) <= MAX_BYTES and len(pcm) % 2 == 0

    async def detect(self, pcm: bytes, phrases: list[str], name_alone: bool = True) -> tuple[str, str] | None:
        # In un ambiente rumoroso meglio scartare che accumulare ritardo.
        if not self._valid(pcm) or not phrases or self._pending >= MAX_PENDING:
            return None
        self._pending += 1
        try:
            text = await self._run(pcm, phrases)
        finally:
            self._pending -= 1
        found = match_wake(text, phrases, name_alone=name_alone)
        if found and (len(text.split()) > len(found[0].split()) or len(pcm) > LONG_SEGMENT):
            better = match_wake(await self._precise(pcm, phrases) or "", phrases, name_alone=name_alone)
            if better:
                return found[0], better[1]
        return found

    async def dictate(self, pcm: bytes, phrases: list[str]) -> str:
        """Trascrive la frase detta subito dopo il nome, quando il browser non era ancora in ascolto. «» se non è un comando."""
        if not self._valid(pcm):
            return ""
        text = await self._precise(pcm, phrases)
        if text is None:  # «small» non ancora pronto: si usa «base»
            text = await self._run(pcm, phrases, accurate=True)
        found = match_wake(text, phrases, anywhere=False)  # il nome ripetuto all'inizio non fa parte del comando
        return found[1] if found else _command(text.split())

    def close(self):
        self._pool.shutdown(wait=False, cancel_futures=True)
        self._command_pool.shutdown(wait=False, cancel_futures=True)
