"""Preparazione del testo per la sintesi: pulizia e spezzettamento a frasi durante lo streaming."""

import re

# Primo pezzo corto per far partire subito la voce; i successivi più lunghi per un'intonazione migliore.
FIRST_MIN, FIRST_COMMA_MIN = 12, 45
NEXT_MIN, MAX_CHUNK = 60, 220
ABBREVIATIONS = {"sig", "dott", "prof", "ing", "avv", "dr", "es", "art", "n"}


def clean_for_speech(text: str) -> str:
    text = re.sub(r"```.*?(```|$)", " ", text, flags=re.S)
    text = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"https?://\S+", " ", text)
    text = re.sub(r"J\.A\.R\.V\.I\.S\.?", "Jarvis", text)
    text = re.sub(r"<[^>]*>", " ", text)
    text = re.sub(r"(?m)^\s*(?:[-•*]|\d+[.)])\s+", "", text)
    text = re.sub(r"[*#`_~|>]", "", text)
    text = re.sub(r"[\U0001F000-\U0001FAFF☀-➿️]", "", text)
    return " ".join(text.split())


class SentenceChunker:
    def __init__(self):
        self.buffer = ""
        self.emitted = 0

    def feed(self, delta: str) -> list[str]:
        self.buffer += delta
        chunks = []
        while (cut := self._find_cut()) is not None:
            chunk, self.buffer = self.buffer[:cut].strip(), self.buffer[cut:].lstrip()
            self._push(chunks, chunk)
        return chunks

    def flush(self) -> list[str]:
        chunks: list[str] = []
        chunk, self.buffer = self.buffer.strip(), ""
        self._push(chunks, chunk)
        return chunks

    def _push(self, chunks: list[str], raw: str):
        cleaned = clean_for_speech(raw)
        if any(c.isalnum() for c in cleaned):
            chunks.append(cleaned)
            self.emitted += 1

    def _find_cut(self) -> int | None:
        minimum = FIRST_MIN if self.emitted == 0 else NEXT_MIN
        # Una fine frase vale solo se seguita da spazio: così "3.5" non viene spezzato.
        for match in re.finditer(r"[.!?…]+[\"»”')]*(?=\s)|\n", self.buffer):
            end = match.end()
            if end < minimum:
                continue
            if match.group().startswith("."):
                word = re.search(r"(\w+)$", self.buffer[: match.start()])
                if word and (len(word.group(1)) == 1 or word.group(1).lower() in ABBREVIATIONS):
                    continue
            return end
        if self.emitted == 0:
            for match in re.finditer(r"[,;:](?=\s)", self.buffer):
                if match.end() >= FIRST_COMMA_MIN:
                    return match.end()
        if len(self.buffer) > MAX_CHUNK:
            head = self.buffer[:MAX_CHUNK]
            pause = max(head.rfind(", "), head.rfind("; "), head.rfind(": "))
            if pause >= NEXT_MIN:
                return pause + 1
            space = head.rfind(" ")
            return space if space > 0 else MAX_CHUNK
        return None
