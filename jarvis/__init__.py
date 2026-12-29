"""J.A.R.V.I.S. HUD: server locale + interfaccia web."""

import os

# ONNX Runtime (voce e riconoscimento) manda di suo dati d'uso a Microsoft: spento, e va fatto prima che si carichi.
os.environ.setdefault("ORT_DISABLE_TELEMETRY", "1")

__version__ = "4.0"
