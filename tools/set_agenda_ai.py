"""Salva la scelta fatta durante l'installazione: chi capisce le richieste su agenda e posta (local o cloud)."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from jarvis.settings import CHOICES, Settings

if len(sys.argv) != 2 or sys.argv[1] not in CHOICES["agenda_ai"]:
    sys.exit("Uso: set_agenda_ai.py local|cloud")
Settings().update({"agenda_ai": sys.argv[1]})
print("Scelta salvata: si può cambiare da Impostazioni.")
