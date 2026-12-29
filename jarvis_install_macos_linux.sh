#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"
# ONNX Runtime (voce e riconoscimento) manda di suo dati d'uso a Microsoft: spento, e va fatto prima che si carichi.
export ORT_DISABLE_TELEMETRY=1

python_ok() {
  command -v "$1" >/dev/null 2>&1 || return 1
  "$1" -c 'import sys; raise SystemExit(0 if (3,10) <= sys.version_info[:2] < (3,14) else 1)' >/dev/null 2>&1
}

find_python() {
  for candidate in python3.12 python3.13 python3.11 python3.10 python3; do
    if python_ok "$candidate"; then command -v "$candidate"; return 0; fi
  done
  return 1
}

OS="$(uname -s)"
ARCH="$(uname -m)"
if [[ "$OS" == Darwin* ]]; then
  MACOS_VERSION="$(sw_vers -productVersion)"
  MACOS_MAJOR="${MACOS_VERSION%%.*}"
  if (( MACOS_MAJOR < 13 )); then
    echo "JARVIS richiede macOS 13 o successivo per le librerie neurali. Versione rilevata: $MACOS_VERSION."
    exit 1
  fi
fi
if [[ "$OS" == Linux* && "$ARCH" != "x86_64" && "$ARCH" != "aarch64" && "$ARCH" != "arm64" ]]; then
  echo "Architettura Linux non supportata dai pacchetti vocali nativi: $ARCH. Serve un sistema a 64 bit (x86_64 o ARM64)."
  exit 1
fi
PYTHON="$(find_python || true)"
if [[ -z "$PYTHON" ]]; then
  case "$OS" in
    Darwin)
      if ! command -v brew >/dev/null 2>&1; then
        echo "Python 3.10-3.13 e Homebrew non sono installati."
        echo "Installa Homebrew da https://brew.sh/ oppure Python 3.12 da https://www.python.org/downloads/macos/, poi rilancia questo script."
        read -r -p "Apro la pagina per installare Python? (S/N) " answer
        [[ "$answer" =~ ^([sS]|[sS][iI]|[yY]|[yY][eE][sS])$ ]] && open "https://www.python.org/downloads/macos/"
        exit 1
      fi
      echo "Python 3.10+ non trovato: installo Python 3.12 con Homebrew..."
      brew install python@3.12
      PYTHON="$(brew --prefix python@3.12)/bin/python3.12"
      ;;
    Linux*)
      if command -v apt-get >/dev/null 2>&1; then
        echo "Python/venv non trovato: installo Python e venv con apt..."
        SUDO=()
        [[ "$EUID" -eq 0 ]] || SUDO=(sudo)
        "${SUDO[@]}" apt-get update
        "${SUDO[@]}" apt-get install -y python3 python3-venv python3-pip
      elif command -v dnf >/dev/null 2>&1; then
        echo "Python/venv non trovato: installo Python con dnf..."
        SUDO=()
        [[ "$EUID" -eq 0 ]] || SUDO=(sudo)
        "${SUDO[@]}" dnf install -y python3 python3-pip
      elif command -v pacman >/dev/null 2>&1; then
        echo "Python/venv non trovato: installo Python con pacman..."
        SUDO=()
        [[ "$EUID" -eq 0 ]] || SUDO=(sudo)
        "${SUDO[@]}" pacman -S --needed --noconfirm python python-pip
      else
        echo "Distribuzione Linux o gestore pacchetti non riconosciuto."
        echo "Installa Python 3.10+ con il supporto venv e rilancia questo script."
        exit 1
      fi
      PYTHON="$(find_python || true)"
      ;;
    *)
      echo "Sistema operativo non supportato automaticamente: $OS"
      echo "Installa Python 3.10+ e rilancia questo script, oppure contatta chi gestisce questo PC."
      exit 1
      ;;
  esac
fi

if [[ -z "$PYTHON" && "$OS" == Linux* ]]; then
  if command -v apt-get >/dev/null 2>&1; then
    SUDO=()
    [[ "$EUID" -eq 0 ]] || SUDO=(sudo)
    echo "La distribuzione offre una versione Python più nuova del supporto di JARVIS: provo Python 3.13..."
    if ! "${SUDO[@]}" apt-get install -y python3.13 python3.13-venv; then
      echo "Python 3.13 non è disponibile nei repository configurati."
    fi
  elif command -v dnf >/dev/null 2>&1; then
    SUDO=()
    [[ "$EUID" -eq 0 ]] || SUDO=(sudo)
    echo "La distribuzione offre una versione Python più nuova del supporto di JARVIS: provo Python 3.13..."
    if ! "${SUDO[@]}" dnf install -y python3.13; then
      echo "Python 3.13 non è disponibile nei repository configurati."
    fi
  fi
  PYTHON="$(find_python || true)"
fi

if [[ -z "$PYTHON" ]] || ! python_ok "$PYTHON"; then
  echo "Non ho trovato Python da 3.10 a 3.13 dopo l'installazione. Questa versione è necessaria per i pacchetti nativi di JARVIS."
  exit 1
fi

VENV="$ROOT/.jarvis_venv"
if [[ -e "$VENV" && ! -x "$VENV/bin/python" ]]; then
  echo "Esiste .jarvis_venv ma non è un ambiente macOS/Linux valido. Rimuovi solo la cartella .jarvis_venv e rilancia l'installer."
  exit 1
fi
if [[ -x "$VENV/bin/python" ]] && ! python_ok "$VENV/bin/python"; then
  echo "L'ambiente .jarvis_venv esistente non è valido o usa una versione Python fuori dal supporto (3.10–3.13). Rimuovi solo la cartella .jarvis_venv e rilancia l'installer."
  exit 1
fi
# Senza pip è il resto di un tentativo fallito (su Debian/Ubuntu manca python3-venv): va completato, non tenuto.
if [[ ! -x "$VENV/bin/python" ]] || ! "$VENV/bin/python" -m pip --version >/dev/null 2>&1; then
  echo "Creo l'ambiente Python isolato..."
  if ! "$PYTHON" -m venv "$VENV"; then
    if [[ "$OS" == Linux* ]] && command -v apt-get >/dev/null 2>&1; then
      echo "Manca il modulo venv: installo python3-venv e riprovo..."
      SUDO=()
      [[ "$EUID" -eq 0 ]] || SUDO=(sudo)
      PY_VERSION="$("$PYTHON" -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}")')"
      # elenco dei pacchetti vuoto o vecchio: l'installazione fallirebbe (un deposito irraggiungibile non deve fermare tutto)
      "${SUDO[@]}" apt-get update || true
      if ! "${SUDO[@]}" apt-get install -y "python${PY_VERSION}-venv"; then
        "${SUDO[@]}" apt-get install -y python3-venv
      fi
      "$PYTHON" -m venv "$VENV"
    else
      echo "Impossibile creare l'ambiente venv con $PYTHON. Installa il pacchetto venv per questa distribuzione e rilancia."
      exit 1
    fi
  fi
fi

echo "Installo/verifico le dipendenze di JARVIS..."
"$VENV/bin/python" -m pip install --upgrade pip
"$VENV/bin/python" -m pip install -r "$ROOT/requirements.txt"
"$VENV/bin/python" -m pip check
"$VENV/bin/python" -c 'import aiohttp, psutil, supertonic, piper, faster_whisper, cryptography, dateutil, tzdata'

echo
echo "Installazione completata con $("$VENV/bin/python" --version)."
if [[ -f "$ROOT/models/it_IT-paola-medium.onnx" && -f "$ROOT/models/it_IT-paola-medium.onnx.json" ]]; then
  NEED_PIPER=0
  PIPER_LABEL="Piper Paola e Serena già incluse"
else
  NEED_PIPER=1
  PIPER_LABEL="Piper Paola circa 63 MB (se manca)"
fi
read -r -p "Scarico ora i modelli locali mancanti? Supertonic circa 400 MB + Whisper base e small circa 625 MB; $PIPER_LABEL (S/N) " answer
if [[ "$answer" =~ ^([sS]|[sS][iI]|[yY]|[yY][eE][sS])$ ]]; then
  if (( NEED_PIPER )); then
    "$VENV/bin/python" -m piper.download_voices --download-dir "$ROOT/models" it_IT-paola-medium
  fi
  "$VENV/bin/python" "$ROOT/tools/download_speech_models.py"
fi

cat <<'TESTO'

Chi deve capire le richieste su calendario e posta?
  1) Modello offline (Ollama + Gemma 4 E4B): calendario e mail non vengono inviati a modelli in cloud.
     Fa anche da ripiego per la chat se il cloud non risponde. Download di circa 6,6-9,5 GB oltre a Ollama;
     consigliata una GPU o un PC recente.
  2) Modelli in cloud (Groq o Gemini): più efficienti, adatti anche a PC poco potenti, nessun download.
     Serve la chiave API, da inserire in Impostazioni.
     ATTENZIONE: ogni tua frase, gli impegni e il testo delle mail lette vengono inviati ai server del
     fornitore, che può conservarli o usarli secondo le proprie condizioni.
  In entrambi i casi, con la voce Cartesia il testo letto ad alta voce passa dai suoi server.
TESTO
ai_choice=""
for _ in {1..5}; do
  read -r -p "Scelta (1 o 2): " ai_choice || break
  [[ "$ai_choice" == [12] ]] && break
done
case "$ai_choice" in
  1) "$VENV/bin/python" "$ROOT/tools/set_agenda_ai.py" local ;;
  2) "$VENV/bin/python" "$ROOT/tools/set_agenda_ai.py" cloud ;;
  *) echo "Nessuna scelta: resta il modello offline (senza scaricarlo ora). Puoi cambiare da Impostazioni." ;;
esac
if [[ "$ai_choice" == 1 ]]; then
  # l'installer di Ollama vuole curl e zstd, che un Ubuntu nuovo può non avere
  if command -v apt-get >/dev/null 2>&1 && { ! command -v curl >/dev/null 2>&1 || ! command -v zstd >/dev/null 2>&1; }; then
    SUDO=()
    [[ "$EUID" -eq 0 ]] || SUDO=(sudo)
    "${SUDO[@]}" apt-get update || true
    "${SUDO[@]}" apt-get install -y curl zstd
  fi
  if ! command -v curl >/dev/null 2>&1; then
    echo "Per installare Ollama serve curl, ma non è disponibile. Installa curl e rilancia l'installer."
    exit 1
  fi
  MODEL_DIR="${OLLAMA_MODELS:-$HOME/.ollama/models}"
  mkdir -p "$MODEL_DIR"
  FREE_KB="$(df -Pk "$MODEL_DIR" | awk 'NR==2 {print $4}')"
  if [[ "$FREE_KB" =~ ^[0-9]+$ ]] && (( FREE_KB < 12582912 )); then
    echo "Avviso: sul disco dei modelli Ollama restano circa $((FREE_KB / 1048576)) GB. Gemma può occuparne fino a circa 9,5 GB, oltre ai file temporanei."
  fi
  if ! command -v ollama >/dev/null 2>&1; then
    curl -fsSL https://ollama.com/install.sh | sh
    hash -r
  fi
  if ! command -v ollama >/dev/null 2>&1; then
    echo "Ollama non è stato trovato dopo l'installazione."
    exit 1
  fi
  if ! curl -fsS --max-time 2 http://127.0.0.1:11434/api/tags >/dev/null; then
    mkdir -p "$HOME/.ollama"
    nohup ollama serve >"$HOME/.ollama/jarvis-setup.log" 2>&1 &
    READY=0
    for _ in {1..20}; do
      if curl -fsS --max-time 2 http://127.0.0.1:11434/api/tags >/dev/null; then READY=1; break; fi
      sleep 1
    done
    if (( READY == 0 )); then
      echo "Ollama è installato ma il servizio non risponde. Apri Ollama o controlla ~/.ollama/jarvis-setup.log, poi rilancia: ollama pull gemma4:e4b"
      exit 1
    fi
  fi
  ollama pull gemma4:e4b
fi

read -r -p "Vuoi avviare JARVIS adesso? (S/N) " answer
if [[ "$answer" =~ ^([sS]|[sS][iI]|[yY]|[yY][eE][sS])$ ]]; then
  exec "$VENV/bin/python" "$ROOT/main.py"
fi
