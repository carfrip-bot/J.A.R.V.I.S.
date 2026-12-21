"""Misura quanto bene un modello Ollama capisce che cosa serve: agenda, posta, web o niente.

Uso:  python tools/measure_routing.py [modello]     (predefinito: quello nelle impostazioni)
Usa il corpus di tests/routing_corpus.py con account finti: non legge posta né calendario veri e non fa ricerche.
"""

import asyncio
import sys
import tempfile
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]

import routing_corpus as corpus  # noqa: E402
from jarvis.agenda import intent  # noqa: E402
from jarvis.agenda.agent import AgendaAgent  # noqa: E402
from jarvis.settings import Settings  # noqa: E402
from jarvis.websearch import TOOL, WebSearch  # noqa: E402

PRIVATE = [{"role": "user", "content": "(domanda)", "private": "che impegni ho"},
           {"role": "assistant", "content": "(risposta)", "private": "Oggi ha un impegno: dentista alle 18."}]


class FakeService:
    def now(self):
        return datetime(2026, 12, 14, 10, 0, tzinfo=ZoneInfo("Europe/Rome"))

    def summary(self):
        return {"calendars": 1, "mail": 1}

    def writable_calendars(self):
        return [1]

    def writable_mail(self):
        return [1]


async def main():
    model = sys.argv[1] if len(sys.argv) > 1 else Settings()["ollama_model"]
    intent.PARSER_ALIASES_FILE = Path(tempfile.mkdtemp()) / "aliases.json"  # gli alias veri non si toccano
    agent = AgendaAgent(FakeService(), {"agenda_ai": "local", "ollama_model": model})

    async def chosen(phrase, history):
        if WebSearch.explicit(phrase) or WebSearch.headlines(phrase):
            return "web"
        if agent._clear_read(phrase):
            return "agenda"
        route = {"tool": TOOL}
        if await agent.choose(phrase, history, route):
            return "agenda"
        return "web" if route["wanted"] or WebSearch.direct(phrase) else "chat"

    groups = [
        ("chiacchiere", corpus.CHAT, ("chat", "web"), []),
        ("web", corpus.WEB, ("web",), []),
        ("agenda e posta", corpus.AGENDA + corpus.DIRECT, ("agenda",), []),
        ("scrittura", corpus.CONSULT, ("agenda",), []),
        ("seguiti", corpus.FOLLOWUPS_AFTER_AGENDA, ("agenda",), PRIVATE),
        ("seguiti di chiacchiera", corpus.FOLLOWUPS_THAT_ARE_CHAT, ("chat", "web"), PRIVATE),
    ]
    print(f"Modello: {model}")
    for name, phrases, accepted, history in groups:
        wrong = []
        for phrase in phrases:
            if (route := await chosen(phrase, history)) not in accepted:
                wrong.append((phrase, route))
        print(f"\n{name}: {len(phrases) - len(wrong)}/{len(phrases)} corrette", flush=True)
        for phrase, route in wrong:
            print(f"    {phrase!r} -> {route}")


if __name__ == "__main__":
    asyncio.run(main())
