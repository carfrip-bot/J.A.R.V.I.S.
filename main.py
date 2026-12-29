"""Avvia il server di J.A.R.V.I.S. e apre l'interfaccia nel browser."""

import argparse
import os
import shutil
import socket
import subprocess
import sys
import threading
import webbrowser
from pathlib import Path

from aiohttp import web

from jarvis.config import HOST, PORT
from jarvis.server import State, create_app


def find_app_browser() -> str | None:
    """Chrome o Edge: servono per il riconoscimento vocale e la finestra in modalità app."""
    # su Linux i comandi si chiamano google-chrome e microsoft-edge; Chromium non ha il riconoscimento vocale
    for name in ("chrome", "msedge", "google-chrome", "google-chrome-stable", "microsoft-edge", "microsoft-edge-stable"):
        if found := shutil.which(name):
            return found
    for base in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA"):
        for relative in ("Google/Chrome/Application/chrome.exe", "Microsoft/Edge/Application/msedge.exe"):
            candidate = Path(os.environ.get(base, "")) / relative
            if os.environ.get(base) and candidate.is_file():
                return str(candidate)
    return None


def open_ui(url: str):
    browser = find_app_browser()
    if browser:
        subprocess.Popen([browser, f"--app={url}", "--start-maximized"])
    else:
        webbrowser.open(url)


def port_is_free(port: int) -> bool:
    with socket.socket() as probe:
        try:
            probe.bind((HOST, port))
        except OSError:
            return False
    return True


def main():
    parser = argparse.ArgumentParser(description="J.A.R.V.I.S. HUD")
    parser.add_argument("--port", type=int, default=PORT)
    parser.add_argument("--no-browser", action="store_true", help="avvia solo il server")
    args = parser.parse_args()

    if not port_is_free(args.port):
        sys.exit(
            f"La porta {args.port} è già occupata: probabilmente J.A.R.V.I.S. è ancora in esecuzione. "
            "Chiudi l'altra finestra del terminale (o premi Ctrl+C lì) e riavvia, "
            "oppure usa: main.py --port 8766"
        )

    url = f"http://{HOST}:{args.port}/"
    print(f"J.A.R.V.I.S. HUD su {url}  (Ctrl+C per chiudere)")
    if not args.no_browser:
        threading.Timer(1.0, open_ui, [url]).start()
    state = State()
    state.exit_with_window = not args.no_browser
    web.run_app(create_app(state), host=HOST, port=args.port, print=None, shutdown_timeout=2)


if __name__ == "__main__":
    main()
