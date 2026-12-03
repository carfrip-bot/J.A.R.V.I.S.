"""Impostazioni persistenti. Le chiavi API restano sul server: il browser sa solo se esistono."""

import json
import os
import sys

from .config import GEMINI_MODELS, OLLAMA_MODELS, SETTINGS_FILE

DEFAULTS = {
    "provider": "ollama",
    "ollama_model": OLLAMA_MODELS[0],
    "gemini_model": GEMINI_MODELS[0],
    "tts_engine": "supertonic",
    "supertonic_voice": "M1",
    "piper_voice": "it_IT-paola-medium",
    "cartesia_voice": "",
    "speed": 1.1,
    "quality": 8,
    "city": "",
    "wake_enabled": True,
    "wake_phrases": "ciao jarvis, svegliati jarvis",
    "gemini_api_key": "",
    "cartesia_api_key": "",
}
SECRETS = {"gemini_api_key": "GEMINI_API_KEY", "cartesia_api_key": "CARTESIA_API_KEY"}
CHOICES = {
    "provider": {"ollama", "gemini"},
    "tts_engine": {"supertonic", "piper", "cartesia"},
    "quality": {5, 8, 12},
}


def _legacy_qt_settings() -> dict:
    """Recupera le preferenze salvate dalla vecchia interfaccia PySide6 (registro di Windows)."""
    if sys.platform != "win32":
        return {}
    import winreg

    found = {}
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\MyChatbotStudio\HybridChat") as key:
            for name in ("provider", "ollama_model", "gemini_model", "gemini_api_key"):
                try:
                    value, _ = winreg.QueryValueEx(key, name)
                except OSError:
                    continue
                if isinstance(value, str) and value.strip():
                    found[name] = value.strip()
    except OSError:
        pass
    return found


class Settings:
    def __init__(self, path=SETTINGS_FILE):
        self.path = path
        self.data = dict(DEFAULTS)
        if path.exists():
            try:
                stored = json.loads(path.read_text(encoding="utf-8"))
                self.data.update({k: v for k, v in stored.items() if k in DEFAULTS})
            except (OSError, ValueError, AttributeError):
                print(f"[settings] {path.name} illeggibile, uso i valori predefiniti.")
        else:
            self.update(_legacy_qt_settings(), save=False)

    def __getitem__(self, name):
        return self.data[name]

    def secret(self, name: str) -> str:
        return self.data[name] or os.environ.get(SECRETS[name], "").strip()

    @property
    def model(self) -> str:
        return self.data[f"{self.data['provider']}_model"]

    def update(self, patch: dict, save: bool = True):
        for name, value in patch.items():
            if name not in DEFAULTS:
                continue
            kind = type(DEFAULTS[name])
            if kind is bool and not isinstance(value, bool):
                continue
            try:
                value = kind(value)
            except (TypeError, ValueError):
                continue
            if kind is str:
                value = value.strip()
            if name in CHOICES and value not in CHOICES[name]:
                continue
            if name == "speed":
                value = min(1.5, max(0.8, value))
            if name == "wake_phrases":
                value = value[:200]
            if (name.endswith("_model") or name == "wake_phrases") and not value.strip(" ,"):
                continue
            self.data[name] = value
        if save:
            self.path.write_text(json.dumps(self.data, indent=2, ensure_ascii=False), encoding="utf-8")

    def public(self) -> dict:
        out = {k: v for k, v in self.data.items() if k not in SECRETS}
        for name in SECRETS:
            out[f"has_{name}"] = bool(self.secret(name))
        return out
