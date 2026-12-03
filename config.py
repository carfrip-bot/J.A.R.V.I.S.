OLLAMA_URL = "http://localhost:11434/api/chat"

OLLAMA_MODELS = ["gemma4:e4b"]
GEMINI_MODELS = [
    "gemini-3.8-flash",
    "gemini-3.5-flash-lite",
    "gemini-4-hydrogen",
]

DEFAULT_OLLAMA_MODEL = OLLAMA_MODELS[0]
DEFAULT_GEMINI_MODEL = GEMINI_MODELS[0]

TTS_VOICES = [
    ("Voce: Diego (J.A.R.V.I.S.)", "it-IT-DiegoNeural"),
    ("Voce: Giuseppe (Calda)", "it-IT-GiuseppeNeural"),
    ("Voce: Isabella (F.R.I.D.A.Y.)", "it-IT-IsabellaNeural"),
    ("Voce: Elsa (Neutra)", "it-IT-ElsaNeural"),
]
TTS_VOICES_BY_ENGINE = {
    "auto": TTS_VOICES,
    "edge": TTS_VOICES,
    "piper": [("Voce: Paola (Piper, italiano)", "it_IT-paola-medium")],
    "pyttsx3": [("Voce: Italiana (Windows)", "it-IT")],
}
DEFAULT_TTS_VOICE = "it-IT-DiegoNeural"

TTS_ENGINES = [
    ("Auto (Edge -> Offline)", "auto"),
    ("Edge-TTS (Neurale online)", "edge"),
    ("Piper (Neurale locale)", "piper"),
    ("Offline (pyttsx3)", "pyttsx3"),
]
DEFAULT_TTS_ENGINE = "auto"

MEMORY_FILE = "jarvis_memory.json"

JARVIS_SYSTEM_PROMPT = (
    "Sei J.A.R.V.I.S., un assistente AI avanzato ispirato a un'interfaccia olografica futuristica. "
    "Rispondi in italiano con tono calmo, preciso, leggermente ironico e competente, chiamando l'utente 'Signore' quando appropriato. "
    "Le tue risposte verranno lette ad alta voce da un sintetizzatore vocale: sii conciso, diretto, evita elenchi puntati lunghi, "
    "asterischi Markdown o simboli inutili che suonerebbero male se letti a voce."
)
