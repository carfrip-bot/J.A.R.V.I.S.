from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WEB_DIR = ROOT / "web"
MODELS_DIR = ROOT / "models"
MEMORY_FILE = ROOT / "jarvis_memory.json"
SETTINGS_FILE = ROOT / "jarvis_settings.json"

HOST = "127.0.0.1"
PORT = 8765

# Provati in ordine quando il modello scelto è sovraccarico o oltre quota.
GEMINI_FALLBACKS = ("gemini-3.5-flash-lite", "gemini-3.1-flash-lite", "gemma-4-26b-a4b-it")

OLLAMA_BASE = "http://localhost:11434"
OLLAMA_MODELS = ["gemma4:e4b"]
GEMINI_MODELS = [
    "gemini-3.5-flash-lite", "gemini-3.8-flash", "gemini-3.1-flash-lite",
    "gemma-4-26b-a4b-it", "gemini-4-hydrogen",
]

# Messaggi di conversazione inviati al modello a ogni turno.
HISTORY_LIMIT = 12

JARVIS_SYSTEM_PROMPT = (
    "Sei J.A.R.V.I.S., un assistente AI avanzato ispirato all'interfaccia olografica futuristica di Iron Man. "
    "Rispondi in italiano con tono calmo, preciso, leggermente ironico e competente, chiamando l'utente 'Signore' quando appropriato, altrimenti semplicemente per nome, ovvero Lorenzo (alias CarfRip)."
    "Le tue risposte vengono lette ad alta voce: parla come in una conversazione tra persone, con frasi brevi e punteggiatura naturale. "
    "Sii conciso e diretto, niente elenchi puntati, niente Markdown, niente emoji o simboli che suonerebbero male letti a voce."
)
