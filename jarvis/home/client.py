"""Client di Home Assistant con token di accesso a lunga durata.

API REST per stati, servizi, configurazione e un template per le stanze (l'API REST non dice in che stanza sta un'entità, ma il
motore di template sì). Una sola domanda sulla WebSocket, per sapere quali entità sono impostazioni, diagnostica o nascoste.
"""

import asyncio
import re
from urllib.parse import quote, urlparse

from ..agenda.models import SourceError
from .models import Entity, HomeError

# Una riga «entity_id|Stanza» per ogni entità che sta in una stanza.
AREAS_TEMPLATE = "{% for s in states %}{% set a = area_name(s.entity_id) %}{% if a %}{{ s.entity_id }}|{{ a }}\n{% endif %}{% endfor %}"


def normalize_url(text: str) -> str:
    """«homeassistant.local:8123», «http://192.168.1.20:8123/» e simili diventano l'indirizzo di base dell'API."""
    value = (text or "").strip()
    if not value:
        raise HomeError("Manca l'indirizzo di Home Assistant.")
    if not re.match(r"^[a-z][a-z0-9+.-]*://", value, re.I):
        value = "http://" + value
    parsed = urlparse(value)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise HomeError("L'indirizzo di Home Assistant deve iniziare con http:// o https://.")
    if parsed.username or parsed.password:
        raise HomeError("L'indirizzo di Home Assistant non deve contenere utente e password: il token si inserisce a parte.")
    base = f"{parsed.scheme}://{parsed.netloc}{parsed.path}".rstrip("/")
    return re.sub(r"/api$", "", base)


def entities_from_states(states: list[dict], areas: dict[str, str]) -> list[Entity]:
    found = []
    for item in states:
        entity_id = str(item.get("entity_id") or "")
        if "." not in entity_id:
            continue
        attributes = item.get("attributes") if isinstance(item.get("attributes"), dict) else {}
        name = str(attributes.get("friendly_name") or "").strip() or entity_id.split(".", 1)[1].replace("_", " ")
        words = name.split()
        half = len(words) // 2
        # Tuya ed eWeLink ripetono spesso il nome («Lampada Lampada»): si dice una volta sola.
        if half and len(words) == 2 * half and [w.lower() for w in words[:half]] == [w.lower() for w in words[half:]]:
            name = " ".join(words[:half])
        found.append(Entity(entity_id, name, areas.get(entity_id, ""), str(item.get("state", "")), attributes))
    return found


def parse_areas(text: str) -> dict[str, str]:
    areas = {}
    for line in text.splitlines():
        entity_id, sep, area = line.partition("|")
        if sep and "." in entity_id.strip() and area.strip():
            areas[entity_id.strip()] = area.strip()
    return areas


class HomeClient:
    def __init__(self, http, url: str, token: str):
        self.http, self.base, self.token = http, normalize_url(url), (token or "").strip()
        if not self.token:
            raise HomeError("Manca il token di Home Assistant (Profilo → Sicurezza → Token di accesso a lunga durata).")

    async def _call(self, method: str, path: str, body=None, timeout: float = 10):
        headers = {"Authorization": f"Bearer {self.token}", "Content-Type": "application/json"}
        try:
            response = await self.http.request(method, f"{self.base}{path}", headers=headers, json_body=body, timeout=timeout)
        except SourceError:
            raise HomeError(f"Home Assistant non risponde all'indirizzo {self.base}.") from None
        if response.status == 401:
            raise HomeError("Home Assistant ha rifiutato il token: creane uno nuovo (Profilo → Sicurezza → Token di accesso a lunga durata).")
        return response

    @staticmethod
    def _detail(response) -> str:
        try:
            body = response.json()
            text = body.get("message") if isinstance(body, dict) else str(body)
        except ValueError:
            text = response.text
        return " ".join(str(text or "").split())[:140]

    async def config(self) -> dict:
        response = await self._call("GET", "/api/config")
        if response.status >= 400:
            raise HomeError(f"Home Assistant ha risposto con l'errore {response.status}.")
        try:
            body = response.json()
        except ValueError:
            raise HomeError("L'indirizzo risponde, ma non sembra Home Assistant.") from None
        if not isinstance(body, dict) or "version" not in body:
            raise HomeError("L'indirizzo risponde, ma non sembra Home Assistant.")
        return body

    async def states(self) -> list[dict]:
        response = await self._call("GET", "/api/states")
        if response.status >= 400:
            raise HomeError(f"Home Assistant ha risposto con l'errore {response.status}.")
        try:
            body = response.json()
        except ValueError:
            raise HomeError("Risposta di Home Assistant non valida.") from None
        if not isinstance(body, list):
            raise HomeError("Risposta di Home Assistant non valida.")
        return body

    async def state(self, entity_id: str) -> dict | None:
        response = await self._call("GET", f"/api/states/{quote(entity_id, safe='.')}")
        if response.status == 404:
            return None
        if response.status >= 400:
            raise HomeError(f"Home Assistant ha risposto con l'errore {response.status}.")
        try:
            body = response.json()
        except ValueError:
            return None
        return body if isinstance(body, dict) else None

    async def areas(self) -> dict[str, str]:
        """entity_id → stanza. Se il template non funziona (versioni vecchie) si va avanti senza stanze."""
        try:
            response = await self._call("POST", "/api/template", {"template": AREAS_TEMPLATE})
        except HomeError:
            return {}
        return parse_areas(response.text) if response.status == 200 else {}

    async def auxiliary(self) -> set[str] | None:
        """Le entità che Home Assistant tiene in disparte: impostazioni e diagnostica dei dispositivi (blocco bambini, LED,
        temperatura interna di un relè) ed entità nascoste. None se non si riesce a leggerlo. Non serve essere amministratore."""
        async def ask():
            async with self.http.websocket("ws" + self.base[4:] + "/api/websocket") as socket:
                await socket.receive_json()  # auth_required
                await socket.send_json({"type": "auth", "access_token": self.token})
                if (await socket.receive_json()).get("type") != "auth_ok":
                    return None
                await socket.send_json({"id": 1, "type": "config/entity_registry/list_for_display"})
                answer = await socket.receive_json()
                if not answer.get("success"):
                    return None
                # «ec» c'è solo per le impostazioni e la diagnostica, «hb» per le entità nascoste
                return {str(e["ei"]) for e in answer["result"]["entities"] if "ec" in e or e.get("hb")}

        try:
            return await asyncio.wait_for(ask(), 10)
        except Exception as exc:  # senza il registro si va avanti: è un di più
            print(f"[home] registro delle entità non letto ({type(exc).__name__})")
            return None

    async def call(self, domain: str, service: str, data: dict) -> None:
        response = await self._call("POST", f"/api/services/{quote(domain)}/{quote(service)}", data, timeout=15)
        if response.status >= 400:
            raise HomeError(f"Home Assistant ha rifiutato il comando ({response.status}): {self._detail(response)}")
