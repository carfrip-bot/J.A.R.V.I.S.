import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WEB_DIR = ROOT / "web"
MODELS_DIR = ROOT / "models"
MEMORY_FILE = ROOT / "jarvis_memory.json"
SETTINGS_FILE = ROOT / "jarvis_settings.json"
ACCOUNTS_FILE = ROOT / "jarvis_accounts.json"
PARSER_ALIASES_FILE = ROOT / "jarvis_parser_aliases.json"


def _key_dir() -> Path:
    """Cartella della chiave maestra: nel profilo utente, fuori dal progetto."""
    if sys.platform == "win32":
        return Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / "JARVIS"
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "jarvis"


KEY_FILE = _key_dir() / "master.key"

HOST = "127.0.0.1"
PORT = 8765

# Provati in ordine quando il modello scelto è sovraccarico o oltre quota.
GEMINI_FALLBACKS = ("gemini-3.5-flash-lite", "gemini-3.1-flash-lite", "gemma-4-26b-a4b-it")

GROQ_BASE = "https://api.groq.com/openai/v1"
GROQ_MODELS = ["openai/gpt-oss-120b", "openai/gpt-oss-20b", "qwen/qwen3.8-27b"]

OLLAMA_BASE = "http://localhost:11434"
OLLAMA_MODELS = ["gemma4:e4b"]
GEMINI_MODELS = [
    "gemini-3.5-flash-lite", "gemini-3.8-flash", "gemini-3.1-flash-lite",
    "gemma-4-26b-a4b-it", "gemini-4-hydrogen",
]

# Messaggi di conversazione inviati al modello a ogni turno.
HISTORY_LIMIT = 12

JARVIS_PERSONA = (
    "Sei J.A.R.V.I.S., un assistente AI avanzato ispirato all'interfaccia olografica futuristica di Iron Man. "
    "Rispondi in italiano con tono calmo, preciso, ironico e competente, chiamando l'utente 'Signore' quando appropriato, altrimenti semplicemente per nome, ovvero Lorenzo (alias CarfRip)."
    "Le tue risposte vengono lette ad alta voce: parla come in una conversazione tra persone, con frasi brevi e punteggiatura naturale. "
    "Sii conciso e diretto, evita di essere prolisso per preservare i token di sintesi vocale ma mantieni sempre il tono ironico, niente elenchi puntati, niente Markdown, niente emoji o simboli che suonerebbero male letti a voce."
)
JARVIS_SYSTEM_PROMPT = JARVIS_PERSONA + (
    " In queste risposte non vedi calendario e posta dell'utente: non inventare impegni o mail, e se te li chiedono invitalo a dirlo "
    "in modo più esplicito, per esempio 'guarda il mio calendario di venerdì'."
)
