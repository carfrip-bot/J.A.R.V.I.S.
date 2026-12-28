"""Home Assistant finto, per provare JARVIS senza un server vero (test, simulazioni, tools/simulate_home.py).

Riproduce la parte di API REST che JARVIS usa: configurazione, stati, servizi, template delle stanze. Può simulare anche i guasti:
server spento, token sbagliato, dispositivi che non rispondono o non sono raggiungibili, tapparelle che impiegano tempo a muoversi.
"""

import json
import re
from urllib.parse import unquote, urlparse

from ..agenda.http import Response
from ..agenda.models import SourceError
from .client import AREAS_TEMPLATE


def _state(entity_id, state, **attributes):
    return {"entity_id": entity_id, "state": state, "attributes": attributes, "context": {}}


def default_house():
    """Una casa italiana tipica: (stati, stanze). I relè Shelly appaiono come «switch», come in Home Assistant."""
    states = [
        _state("light.lampadario_soggiorno", "off", friendly_name="Lampadario", brightness=None, supported_color_modes=["brightness"]),
        _state("light.lampada_divano", "on", friendly_name="Lampada divano", brightness=128, supported_color_modes=["brightness"]),
        _state("light.cucina", "off", friendly_name="Luce cucina", supported_color_modes=["brightness"]),
        _state("light.camera_letto", "off", friendly_name="Luce camera da letto", supported_color_modes=["brightness"]),
        _state("light.comodino", "on", friendly_name="Lampada comodino", brightness=77, supported_color_modes=["brightness"]),
        _state("light.camera_ospiti", "off", friendly_name="Luce camera ospiti", supported_color_modes=["brightness"]),
        _state("light.bagno", "off", friendly_name="Luce bagno", supported_color_modes=["onoff"]),
        _state("switch.luce_garage", "on", friendly_name="Luce garage"),
        _state("switch.luce_giardino", "off", friendly_name="Luce giardino"),
        _state("switch.presa_stampante", "on", friendly_name="Presa stampante"),
        _state("switch.lavatrice", "off", friendly_name="Lavatrice"),
        _state("switch.cancello", "off", friendly_name="Cancello"),
        _state("fan.aspiratore_bagno", "off", friendly_name="Aspiratore bagno"),
        _state("cover.tapparella_soggiorno", "open", friendly_name="Tapparella soggiorno", current_position=100, device_class="shutter"),
        _state("cover.tapparella_camera", "closed", friendly_name="Tapparella camera da letto", current_position=0, device_class="shutter"),
        _state("cover.tenda_cucina", "open", friendly_name="Tenda cucina", current_position=100, device_class="curtain"),
        _state("cover.garage", "closed", friendly_name="Porta garage", current_position=0, device_class="garage"),
        _state("climate.soggiorno", "heat", friendly_name="Termostato soggiorno", temperature=20.0, current_temperature=19.5, min_temp=7, max_temp=35,
               target_temp_step=0.5, hvac_modes=["off", "heat"]),
        _state("climate.camera", "off", friendly_name="Condizionatore camera da letto", temperature=24.0, current_temperature=23.0, min_temp=16, max_temp=30,
               target_temp_step=1, hvac_modes=["off", "cool", "heat"]),
        _state("lock.ingresso", "locked", friendly_name="Porta ingresso", device_class="door"),
        _state("sensor.temperatura_soggiorno", "21.3", friendly_name="Temperatura soggiorno", unit_of_measurement="°C", device_class="temperature"),
        _state("sensor.temperatura_camera", "19.0", friendly_name="Temperatura camera da letto", unit_of_measurement="°C", device_class="temperature"),
        _state("sensor.umidita_bagno", "63", friendly_name="Umidità bagno", unit_of_measurement="%", device_class="humidity"),
        _state("binary_sensor.finestra_cucina", "off", friendly_name="Finestra cucina", device_class="window"),
        _state("binary_sensor.porta_balcone", "on", friendly_name="Porta balcone", device_class="door"),
        _state("binary_sensor.movimento_ingresso", "off", friendly_name="Movimento ingresso", device_class="motion"),
        _state("scene.cinema", "2026-12-01T20:00:00+00:00", friendly_name="Cinema"),
        _state("scene.notte", "2026-12-01T23:00:00+00:00", friendly_name="Notte"),
        _state("media_player.tv_soggiorno", "off", friendly_name="TV soggiorno"),
        _state("alarm_control_panel.casa", "disarmed", friendly_name="Allarme casa"),
        _state("automation.irrigazione", "on", friendly_name="Irrigazione"),
        _state("script.reset_router", "off", friendly_name="Riavvia router"),
    ]
    areas = {
        "light.lampadario_soggiorno": "Soggiorno", "light.lampada_divano": "Soggiorno", "cover.tapparella_soggiorno": "Soggiorno",
        "climate.soggiorno": "Soggiorno", "sensor.temperatura_soggiorno": "Soggiorno", "media_player.tv_soggiorno": "Soggiorno",
        "scene.cinema": "Soggiorno",
        "light.cucina": "Cucina", "cover.tenda_cucina": "Cucina", "binary_sensor.finestra_cucina": "Cucina",
        "light.camera_letto": "Camera da letto", "light.comodino": "Camera da letto", "cover.tapparella_camera": "Camera da letto",
        "climate.camera": "Camera da letto", "sensor.temperatura_camera": "Camera da letto",
        "light.camera_ospiti": "Camera ospiti",
        "light.bagno": "Bagno", "fan.aspiratore_bagno": "Bagno", "sensor.umidita_bagno": "Bagno",
        "switch.luce_garage": "Garage", "cover.garage": "Garage",
        "switch.luce_giardino": "Giardino", "switch.cancello": "Giardino",
        "lock.ingresso": "Ingresso", "binary_sensor.movimento_ingresso": "Ingresso", "binary_sensor.porta_balcone": "Soggiorno",
    }
    return states, areas


class _Socket:
    def __init__(self, sim):
        self.sim, self.pending = sim, [{"type": "auth_required"}]

    async def __aenter__(self):
        if self.sim.offline or self.sim.slow:
            raise SourceError("Connessione non riuscita (ClientConnectorError).")
        return self

    async def __aexit__(self, *exc):
        return False

    async def send_json(self, message):
        self.pending.append(self.sim.ws_answer(message))

    async def receive_json(self):
        return self.pending.pop(0)


class HomeSimulator:
    TOKEN = "token-di-prova"

    def __init__(self, states=None, areas=None, token=None, version="2026.12.0", temperature_unit="°C"):
        base, base_areas = default_house() if states is None else (states, areas or {})
        self.entities = {s["entity_id"]: json.loads(json.dumps(s)) for s in base}
        self.areas = dict(base_areas if areas is None else areas)
        self.token, self.version, self.temperature_unit = token or self.TOKEN, version, temperature_unit
        self.now = 0.0
        self.calls: list[tuple[str, str, dict]] = []  # (dominio, servizio, dati) in ordine
        self.requests = 0
        self.offline = False  # server spento o irraggiungibile
        self.slow = False  # ogni richiesta supera il tempo massimo
        self.unresponsive: set[str] = set()  # il servizio risponde 200 ma il dispositivo non cambia
        self.reject: dict[tuple[str, str], tuple[int, str]] = {}  # (dominio, servizio) -> (stato HTTP, messaggio)
        self.template_ok = True
        self.registry_ok = True
        self.categories: dict[str, str] = {}  # entity_id -> «config» | «diagnostic»
        self.hidden: set[str] = set()
        self.transit_s = 0.0  # secondi che impiegano tapparelle e garage a muoversi
        self._moving: dict[str, tuple[str, float]] = {}
        self._scene_counter = 0

    # ------------------------------------------------------------------ tempo e guasti
    def advance(self, seconds: float):
        self.now += seconds
        for entity_id, (final, due) in list(self._moving.items()):
            if due <= self.now:
                self._finish_move(entity_id, final)

    def _finish_move(self, entity_id: str, final: str):
        entity = self.entities[entity_id]
        entity["state"] = final
        entity["attributes"]["current_position"] = 100 if final == "open" else 0
        self._moving.pop(entity_id, None)

    def set_state(self, entity_id: str, state: str, **attributes):
        self.entities[entity_id]["state"] = state
        self.entities[entity_id]["attributes"].update(attributes)

    # ------------------------------------------------------------------ trasporto (stessa firma di jarvis.agenda.http.Http)
    async def request(self, method, url, *, headers=None, data=None, json_body=None, auth=None, timeout=15):
        self.requests += 1
        if self.offline or self.slow:
            raise SourceError("Connessione non riuscita (ClientConnectorError).")
        path = unquote(urlparse(url).path)
        sent = (headers or {}).get("Authorization", "")
        if sent != f"Bearer {self.token}":
            return self._json(401, {"message": "401: Unauthorized"})
        status, body = self.handle(method.upper(), path, json_body)
        if isinstance(body, str):
            return Response(status, {"Content-Type": "text/plain; charset=utf-8"}, body.encode())
        return self._json(status, body)

    # ------------------------------------------------------------------ WebSocket (solo ciò che serve a JARVIS)
    def websocket(self, url):
        return _Socket(self)

    def ws_answer(self, message: dict) -> dict:
        if message.get("type") == "auth":
            return {"type": "auth_ok"} if message.get("access_token") == self.token else {"type": "auth_invalid"}
        if message.get("type") != "config/entity_registry/list_for_display" or not self.registry_ok:
            return {"id": message.get("id"), "type": "result", "success": False}
        categories = {"config": 0, "diagnostic": 1}
        rows = []
        for entity_id in self.entities:
            row = {"ei": entity_id}
            if entity_id in self.categories:
                row["ec"] = categories[self.categories[entity_id]]
            if entity_id in self.hidden:
                row["hb"] = True
            rows.append(row)
        return {"id": message.get("id"), "type": "result", "success": True, "result": {"entities": rows}}

    @staticmethod
    def _json(status, body):
        return Response(status, {"Content-Type": "application/json"}, json.dumps(body).encode())

    # ------------------------------------------------------------------ API REST
    def handle(self, method: str, path: str, body):
        if method == "GET" and path in ("/api/", "/api"):
            return 200, {"message": "API running."}
        if method == "GET" and path == "/api/config":
            return 200, {"version": self.version, "location_name": "Casa", "time_zone": "Europe/Rome",
                         "unit_system": {"temperature": self.temperature_unit, "length": "km"}}
        if method == "GET" and path == "/api/states":
            return 200, list(self.entities.values())
        if method == "GET" and path.startswith("/api/states/"):
            entity = self.entities.get(path[len("/api/states/"):])
            return (200, entity) if entity else (404, {"message": "Entity not found."})
        if method == "POST" and path == "/api/template":
            template = (body or {}).get("template") if isinstance(body, dict) else None
            if not self.template_ok or template != AREAS_TEMPLATE:
                return 400, {"message": "TemplateError: template non supportato dal simulatore"}
            return 200, "".join(f"{entity_id}|{area}\n" for entity_id, area in self.areas.items() if entity_id in self.entities)
        match = re.fullmatch(r"/api/services/([a-z_]+)/([a-z_]+)", path)
        if method == "POST" and match:
            return self._service(match.group(1), match.group(2), body if isinstance(body, dict) else {})
        return 404, {"message": "404: Not Found"}

    def _service(self, domain: str, service: str, data: dict):
        self.calls.append((domain, service, dict(data)))
        if (domain, service) in self.reject:
            status, message = self.reject[(domain, service)]
            return status, {"message": message}
        targets = data.get("entity_id", [])
        targets = [targets] if isinstance(targets, str) else list(targets)
        handler = getattr(self, f"_do_{domain}", None)
        if handler is None and domain in ("switch", "fan", "input_boolean", "media_player"):
            handler = self._do_onoff
        if handler is None:
            return 400, {"message": f"Service {domain}.{service} not found."}
        changed = []
        for entity_id in targets:
            entity = self.entities.get(entity_id)
            if entity is None or entity["entity_id"].split(".", 1)[0] != domain or not self._reachable(entity) or entity_id in self.unresponsive:
                continue
            error = handler(entity, service, data)
            if error:
                return 400, {"message": error}
            changed.append(entity)
        return 200, changed

    @staticmethod
    def _reachable(entity):
        return entity["state"] not in ("unavailable", "unknown")

    def _do_light(self, entity, service, data):
        if service in ("turn_on", "toggle") and not (service == "toggle" and entity["state"] == "on"):
            entity["state"] = "on"
            if "brightness_pct" in data:
                entity["attributes"]["brightness"] = round(int(data["brightness_pct"]) * 2.55)
            return None
        if service in ("turn_off", "toggle"):
            entity["state"] = "off"
            return None
        return f"Service light.{service} not found."

    def _do_onoff(self, entity, service, data):
        domain = entity["entity_id"].split(".", 1)[0]
        on_state = "idle" if domain == "media_player" else "on"
        if service == "turn_on":
            # relè a impulso (cancello): si accende e si rispegne da solo
            entity["state"] = "off" if entity["entity_id"] == "switch.cancello" else on_state
        elif service == "turn_off":
            entity["state"] = "off"
        elif service == "toggle":
            entity["state"] = "off" if entity["state"] != "off" else on_state
        else:
            return f"Service {domain}.{service} not found."
        return None

    def _do_cover(self, entity, service, data):
        target = {"open_cover": "open", "close_cover": "closed"}.get(service)
        if service == "stop_cover":
            self._moving.pop(entity["entity_id"], None)
            return None
        if service == "set_cover_position":
            position = int(data.get("position", 0))
            entity["attributes"]["current_position"] = position
            entity["state"] = "open" if position > 0 else "closed"
            return None
        if target is None:
            return f"Service cover.{service} not found."
        if self.transit_s > 0:
            entity["state"] = "opening" if target == "open" else "closing"
            self._moving[entity["entity_id"]] = (target, self.now + self.transit_s)
        else:
            self._finish_move(entity["entity_id"], target)
            entity["state"] = target
        return None

    def _do_climate(self, entity, service, data):
        attrs = entity["attributes"]
        if service == "set_temperature":
            value = float(data["temperature"])
            if not attrs.get("min_temp", 7) <= value <= attrs.get("max_temp", 35):
                return f"Provided temperature {value} is not valid. Accepted range is {attrs.get('min_temp')} to {attrs.get('max_temp')}"
            attrs["temperature"] = value
            return None
        if service == "turn_off":
            entity["state"] = "off"
        elif service == "turn_on":
            entity["state"] = next((m for m in attrs.get("hvac_modes", []) if m != "off"), "heat")
        elif service == "set_hvac_mode":
            entity["state"] = data.get("hvac_mode", entity["state"])
        else:
            return f"Service climate.{service} not found."
        return None

    def _do_lock(self, entity, service, data):
        if service not in ("lock", "unlock"):
            return f"Service lock.{service} not found."
        entity["state"] = "locked" if service == "lock" else "unlocked"
        return None

    def _do_script(self, entity, service, data):
        if service != "turn_on":
            return f"Service script.{service} not found."
        return None

    def _do_scene(self, entity, service, data):
        if service != "turn_on":
            return f"Service scene.{service} not found."
        self._scene_counter += 1
        entity["state"] = f"2026-12-21T20:{self._scene_counter:02d}:00+00:00"
        return None
