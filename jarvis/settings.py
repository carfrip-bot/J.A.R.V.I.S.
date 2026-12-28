"""Impostazioni persistenti. Le chiavi API restano sul server, cifrate su disco: il browser sa solo se esistono."""

import json
import os
import sys
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .config import GEMINI_MODELS, GROQ_MODELS, KEY_FILE, OLLAMA_MODELS, SETTINGS_FILE
from .secrets_store import PREFIX, KeyStore

DEFAULTS = {
    "provider": "groq",  # primo anello della catena Groq -> Gemini -> Ollama
    "groq_model": GROQ_MODELS[0],
    "ollama_model": OLLAMA_MODELS[0],
    "gemini_model": GEMINI_MODELS[0],
    "tts_engine": "auto",
    "supertonic_voice": "M1",
    "piper_voice": "it_IT-paola-medium",
    "cartesia_voice": "",
    "speed": 1.1,
    "quality": 8,
    "city": "",
    "wake_enabled": True,
    "wake_phrases": "ciao jarvis, svegliati jarvis",
    "agenda_enabled": True,  # «che impegni ho», «controlla le mail importanti»: risposte dagli account collegati
    "agenda_ai": "local",  # chi capisce le richieste su agenda e posta: "local" (Ollama) o "cloud" (Groq/Gemini)
    "web_search_enabled": True,  # attiva solo se c'è anche la chiave Tavily
    "mail_vip": "",  # mittenti sempre importanti: indirizzi, domini o nomi separati da virgola
    "mail_days": 7,  # le mail non lette più vecchie non si contano
    "timezone": "",  # vuoto = fuso del computer
    "home_enabled": False,  # domotica a voce tramite Home Assistant
    "home_url": "",  # es. http://homeassistant.local:8123
    "home_sensitive": "confirm",  # cancelli, garage e serrature: «confirm» chiede conferma a voce, «block» li disattiva
    # dispositivi che JARVIS non deve toccare: nomi o entity_id separati da virgola. Di partenza: le memorie di stato di TV e
    # soundbar (cambiarle non invia alcun segnale), lettori comandati solo dagli script, prese del PC e del mobile TV.
    "home_exclude": (
        "input_boolean.tv_accesa, input_boolean.soundbar_accesa, media_player.soggiorno_lg_soundbar, "
        "media_player.soggiorno_renderer_tv, switch.studio_pc_presa, switch.1000a53abc_power, "
        # scene Tuya del soggiorno, sostituite dagli script che comandano anche la lampada divano
        "scene.soggiorno_luce_ambiente_cena, scene.soggiorno_luce_ambiente_film, scene.soggiorno_luci_normali_sala, "
        "scene.soggiorno_luce_normale_sala, scene.soggiorno_luci_calde_sala"
    ),
    # frasi chiave: «frase, altra frase = script.nome; …». Valgono solo se lo script o la scena esiste in Home Assistant.
    "home_routines": (
        "buonanotte = script.buonanotte; "
        "andiamo a letto, andiamo a dormire, letto = script.letto; "
        "vediamo un film, guardiamo un film, modalita cinema, attiva cinema, attiva la scena cinema = script.cinema; "
        "accendi la tv = script.tv_accendi + script.soundbar_accendi; spegni la tv = script.tv_spegni; "
        "accendi la soundbar = script.soundbar_accendi; spegni la soundbar = script.soundbar_spegni; "
        "luci calde, luci più calde, un po' di atmosfera, atmosfera, mangiamo, è ora di cena, luce ambiente cena = script.luce_ambiente_cena; "
        "luce ambiente film, luce viola, luce da film = script.luce_ambiente_film; "
        "cucina, accendi cucina, accendi luce cucina, accendi luci cucina = scene.cucina_luce_ambiente_cucina; "
        "luci, accendi le luci, accendi le luci del soggiorno, accendi le luci in sala, luci normali, luce soggiorno normale"
        " = script.luce_soggiorno_normale"
    ),
    "groq_api_key": "",
    "gemini_api_key": "",
    "cartesia_api_key": "",
    "cartesia_admin_key": "",
    "tavily_api_key": "",
    "home_token": "",
}
# Valori predefiniti di versioni precedenti: il file li salva per intero, quindi chi non li ha modificati passa a quelli nuovi.
OLD_DEFAULTS = {
    "home_routines": (
        "buonanotte = script.buonanotte; "
        "vediamo un film, guardiamo un film, modalita cinema, attiva cinema, attiva la scena cinema = script.cinema; "
        "accendi la tv = script.tv_accendi; spegni la tv = script.tv_spegni; "
        "accendi la soundbar = script.soundbar_accendi; spegni la soundbar = script.soundbar_spegni",
        "buonanotte = script.buonanotte; "
        "vediamo un film, guardiamo un film, modalita cinema, attiva cinema, attiva la scena cinema = script.cinema; "
        "accendi la tv = script.tv_accendi + script.soundbar_accendi; spegni la tv = script.tv_spegni; "
        "accendi la soundbar = script.soundbar_accendi; spegni la soundbar = script.soundbar_spegni; "
        "mangiamo, è ora di cena = scene.soggiorno_luce_ambiente_cena; "
        "cucina, accendi cucina, accendi luce cucina, accendi luci cucina = scene.cucina_luce_ambiente_cucina; "
        "luci, accendi le luci = scene.soggiorno_luci_normali_sala",
    ),
    "home_exclude": (
        "input_boolean.tv_accesa, input_boolean.soundbar_accesa, media_player.soggiorno_lg_soundbar, "
        "media_player.soggiorno_renderer_tv, switch.studio_pc_presa, switch.1000a53abc_power",
    ),
}
SECRETS = {
    "groq_api_key": "GROQ_API_KEY",
    "gemini_api_key": "GEMINI_API_KEY",
    "cartesia_api_key": "CARTESIA_API_KEY",
    "cartesia_admin_key": "CARTESIA_ADMIN_API_KEY",  # facoltativa: serve solo a leggere il saldo crediti
    "tavily_api_key": "TAVILY_API_KEY",  # ricerca sul web
    "home_token": "HOME_ASSISTANT_TOKEN",  # token di accesso a lunga durata di Home Assistant
}
CHOICES = {
    "provider": {"groq", "gemini", "ollama"},
    "tts_engine": {"auto", "supertonic", "piper", "cartesia"},
    "quality": {5, 8, 12},
    "agenda_ai": {"local", "cloud"},
    "home_sensitive": {"confirm", "block"},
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
    def __init__(self, path=SETTINGS_FILE, key_path=KEY_FILE):
        self.path = path
        self.keys = KeyStore(key_path)
        self.data = dict(DEFAULTS)
        # Chiavi cifrate che non si riescono a leggere (chiave maestra assente o diversa): restano nel file così come sono.
        self._locked: dict[str, str] = {}
        if path.exists():
            try:
                stored = json.loads(path.read_text(encoding="utf-8"))
                self.data.update({k: v for k, v in stored.items() if k in DEFAULTS})
                for name, old in OLD_DEFAULTS.items():
                    if self.data[name] in old:
                        self.data[name] = DEFAULTS[name]
                if self.data["provider"] not in CHOICES["provider"]:  # es. file della versione con xAI
                    self.data["provider"] = DEFAULTS["provider"]
            except (OSError, ValueError, AttributeError):
                print(f"[settings] {path.name} illeggibile, uso i valori predefiniti.")
            self._unlock_secrets()
        else:
            self.update(_legacy_qt_settings(), save=False)

    def _unlock_secrets(self):
        legacy = False
        for name in SECRETS:
            value = self.data.get(name)
            if not isinstance(value, str) or not value:
                self.data[name] = ""
            elif value.startswith(PREFIX):
                try:
                    self.data[name] = self.keys.decrypt(name, value)
                except ValueError as exc:
                    print(f"[settings] {name} non leggibile ({exc}): reinseriscila dalle impostazioni.")
                    self._locked[name], self.data[name] = value, ""
            else:
                legacy = True  # file creato prima della cifratura: si riscrive subito cifrato
        if legacy:
            self._save()

    def _save(self):
        out = dict(self.data)
        for name in SECRETS:
            out[name] = self.keys.encrypt(name, out[name]) if out[name] else self._locked.get(name, "")
        self.path.write_text(json.dumps(out, indent=2, ensure_ascii=False), encoding="utf-8")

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
            if name in ("mail_vip", "home_exclude"):
                value = value[:500]
            if name == "home_routines":
                value = value[:2000]
            if name == "home_url":
                value = value[:200]
            if name == "mail_days":
                value = min(30, max(1, value))
            if name == "timezone" and value:
                try:
                    ZoneInfo(value)
                except (ZoneInfoNotFoundError, ValueError, OSError):
                    continue
            if (name.endswith("_model") or name == "wake_phrases") and not value.strip(" ,"):
                continue
            self.data[name] = value
            if name in SECRETS:
                self._locked.pop(name, None)
        if save:
            self._save()

    def public(self) -> dict:
        out = {k: v for k, v in self.data.items() if k not in SECRETS}
        for name in SECRETS:
            out[f"has_{name}"] = bool(self.secret(name))
        return out
