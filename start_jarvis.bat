@echo off
setlocal
cd /d "%~dp0"

set "VENV_DIR=.jarvis_venv"
set "VENV_PY=%VENV_DIR%\Scripts\python.exe"

if not exist "%VENV_PY%" (
    echo [ERRORE] Ambiente virtuale "%VENV_DIR%" non trovato in "%~dp0".
    echo Crealo prima con: py -3.10 -m venv .jarvis_venv
    pause
    exit /b 1
)

echo Avvio J.A.R.V.I.S. HUD tramite %VENV_DIR%...
"%VENV_PY%" main.py
if errorlevel 1 (
    echo.
    echo [ERRORE] L'applicazione si e' chiusa con un codice di errore.
    pause
)
endlocal