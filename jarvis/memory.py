"""Memoria persistente globale (stesso formato JSON della versione precedente)."""

import json
import os
from datetime import datetime

from .config import MEMORY_FILE


class MemoryStore:
    def __init__(self, path=MEMORY_FILE):
        self.path = path
        self.facts: list[dict] = self._load()

    def _load(self) -> list[dict]:
        if not self.path.exists():
            return []
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            return data if isinstance(data, list) else []
        except (OSError, ValueError):
            # Conserva il file corrotto invece di sovrascriverlo al prossimo salvataggio.
            os.replace(self.path, self.path.with_suffix(".corrupt.json"))
            return []

    def save(self):
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.facts, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, self.path)

    def add_entry(self, text: str, role: str = "user", backend: str = "local"):
        cleaned = " ".join(text.split())
        if not cleaned:
            return
        if self.facts and self.facts[-1].get("text") == cleaned and self.facts[-1].get("role") == role:
            return
        self.facts.append({
            "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "role": role,
            "backend": backend,
            "text": cleaned,
        })
        self.save()

    def clear_all(self):
        self.facts.clear()
        self.save()

    def count(self) -> int:
        return len(self.facts)

    def build_system_prompt(self, base_prompt: str, max_items: int = 50, exclude_texts=None) -> str:
        excluded = {" ".join(str(text).split()) for text in (exclude_texts or []) if str(text).strip()}
        facts = [
            item for item in self.facts
            if " ".join(str(item.get("text", "")).split()) not in excluded
        ]
        if not facts:
            return base_prompt
        lines = "\n".join(
            f"- [{item.get('timestamp', '')}] {item.get('text', '')}" for item in facts[-max_items:]
        )
        return (
            f"{base_prompt}\n\n"
            "MEMORIA PERSISTENTE GLOBALE DELL'UTENTE (informazioni dette in questa o in precedenti sessioni; "
            "usale naturalmente per ricordare contesto, preferenze, nomi e progetti anche se la chat è stata azzerata):\n"
            f"{lines}"
        )
