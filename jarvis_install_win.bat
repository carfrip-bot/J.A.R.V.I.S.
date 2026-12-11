@echo off
setlocal
cd /d "%~dp0"
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0install_windows.ps1"
if errorlevel 1 (
  echo.
  echo Installazione non completata. Leggi il messaggio qui sopra.
  pause
  exit /b 1
)
endlocal
