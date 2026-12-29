"""Scarica e verifica i modelli locali voce e riconoscimento di JARVIS."""

import os

# ONNX Runtime (voce e riconoscimento) manda di suo dati d'uso a Microsoft: spento, e va fatto prima che si carichi.
os.environ.setdefault("ORT_DISABLE_TELEMETRY", "1")

from faster_whisper import WhisperModel
from supertonic import TTS


print("Scarico/carico Supertonic (circa 400 MB)...", flush=True)
TTS(auto_download=True)

print("Scarico/carico Whisper base (circa 145 MB)...", flush=True)
WhisperModel("base", device="cpu", compute_type="int8")

print("Scarico/carico Whisper small (circa 480 MB)...", flush=True)
WhisperModel("small", device="cpu", compute_type="int8")

print("Modelli locali voce e riconoscimento pronti.", flush=True)
