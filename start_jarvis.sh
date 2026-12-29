#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
VENV_PY="$ROOT/.jarvis_venv/bin/python"
export ORT_DISABLE_TELEMETRY=1  # la libreria della voce non deve mandare dati d'uso a Microsoft

if [[ ! -x "$VENV_PY" ]]; then
  echo "Ambiente JARVIS non trovato. Installa prima con: bash jarvis_install_macos_linux.sh"
  exit 1
fi

if ! "$VENV_PY" -c 'import aiohttp, psutil, supertonic, piper, google_auth_oauthlib, faster_whisper, cryptography, dateutil, tzdata' >/dev/null 2>&1; then
  echo "Installo le dipendenze mancanti..."
  "$VENV_PY" -m pip install -r "$ROOT/requirements.txt"
  "$VENV_PY" -m pip check
fi

cd "$ROOT"
exec "$VENV_PY" "$ROOT/main.py" "$@"
