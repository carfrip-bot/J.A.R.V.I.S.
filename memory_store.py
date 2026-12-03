import os
import json
from datetime import datetime
from config import MEMORY_FILE


class MemoryStore:
    """Gestisce la memoria persistente globale condivisa tra tutte le chat e i modelli."""

    def __init__(self, path: str = MEMORY_FILE):
        self.path = path
        self.facts: list[dict] = self._load()

    def _load(self) -> list[dict]:
        if not os.path.exists(self.path):
            return []
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                data = json.load(f)
                return data if isinstance(data, list) else []
        except Exception:
            return []

    def save(self):
        with open(self.path, "w", encoding="utf-8") as f:
            json.dump(self.facts, f, ensure_ascii=False, indent=2)

    def add_entry(self, text: str, role: str = "user", backend: str = "local"):
        cleaned = " ".join(text.strip().split())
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

    def format_archive_preview(self, limit: int = 30) -> str:
        if not self.facts:
            return "Nessun ricordo salvato in memoria."
        items = self.facts[-limit:]
        lines = []
        for idx, item in enumerate(items, start=max(1, len(self.facts) - len(items) + 1)):
            ts = item.get("timestamp", "")
            backend = item.get("backend", "")
            text = item.get("text", "")
            lines.append(f"{idx}. [{ts} | {backend}] {text}")
        return "\n".join(lines)

    def build_system_prompt(self, base_prompt: str, max_items: int = 50) -> str:
        if not self.facts:
            return base_prompt
        recent = self.facts[-max_items:]
        lines = "\n".join(
            f"- [{item.get('timestamp', '')}] {item.get('text', '')}"
            for item in recent
        )
        return (
            f"{base_prompt}\n\n"
            "MEMORIA PERSISTENTE GLOBALE DELL'UTENTE (informazioni dette in questa o in precedenti sessioni; "
            "usale naturalmente per ricordare contesto, preferenze, nomi e progetti anche se la chat è stata azzerata):\n"
            f"{lines}"
        )