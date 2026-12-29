@echo off
setlocal
cd /d "%~dp0"

set "VENV_DIR=.jarvis_venv"
set "VENV_PY=%VENV_DIR%\Scripts\python.exe"
rem La libreria della voce non deve mandare dati d'uso a Microsoft.
set "ORT_DISABLE_TELEMETRY=1"

if not exist "%VENV_PY%" (
    echo [ERRORE] Ambiente virtuale "%VENV_DIR%" non trovato in "%~dp0".
    echo Crealo prima con: py -3.12 -m venv .jarvis_venv
    echo poi: .jarvis_venv\Scripts\python.exe -m pip install -r requirements.txt
    pause
    exit /b 1
)

"%VENV_PY%" -c "import aiohttp, psutil, supertonic, piper, google_auth_oauthlib, faster_whisper, cryptography, dateutil, tzdata" >nul 2>&1
if errorlevel 1 (
    echo Installo le dipendenze mancanti...
    "%VENV_PY%" -m pip install -r requirements.txt
)

echo Avvio J.A.R.V.I.S. HUD...
"%VENV_PY%" main.py %*
if errorlevel 1 (
    echo.
    echo [ERRORE] L'applicazione si e' chiusa con un codice di errore.
    pause
)
endlocal
