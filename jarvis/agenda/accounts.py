"""Account di posta e calendario. Le credenziali sono cifrate su disco con la stessa chiave maestra delle chiavi API."""

import ipaddress
import json
import re
import secrets
from urllib.parse import urlparse

from ..config import ACCOUNTS_FILE, KEY_FILE
from ..secrets_store import PREFIX, KeyStore

# kind -> (campi in chiaro, campi segreti, legge posta, legge calendario)
KINDS = {
    "imap": (("host", "port", "username", "ssl"), ("password",), True, False),
    "ics": ((), ("url",), False, True),  # l'indirizzo iCal segreto equivale a una password: va cifrato
    "caldav": (("url", "username"), ("password",), False, True),
    "google": (("client_id",), ("client_secret", "refresh_token"), True, True),
    "microsoft": (("client_id", "tenant"), ("refresh_token",), True, True),
}
MAX_TEXT = 300


class AccountError(ValueError):
    """Dati dell'account non validi. Il messaggio è mostrato all'utente."""


def _local_host(host: str) -> bool:
    host = host.lower()
    if host == "localhost" or host.endswith((".local", ".lan", ".home", ".internal")):
        return True
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return False
    return address.is_private or address.is_loopback


def _check_url(url: str, field: str, allow_webcal: bool) -> str:
    url = url.strip()
    if allow_webcal:
        url = re.sub(r"^webcal://", "https://", url, flags=re.I)
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise AccountError(f"{field}: serve un indirizzo che inizia con https://")
    if parsed.scheme == "http" and not _local_host(parsed.hostname):
        raise AccountError(f"{field}: gli indirizzi fuori dalla rete di casa devono usare https.")
    return url


class AccountStore:
    def __init__(self, path=ACCOUNTS_FILE, key_path=KEY_FILE):
        self.path, self.keys = path, KeyStore(key_path)
        self._items: list[dict] = []  # con i segreti in chiaro, solo in memoria
        self._locked: dict[tuple[str, str], str] = {}  # (id, campo) cifrati ma illeggibili: si conservano intatti
        if path.exists():
            self._load()

    # ------------------------------------------------------------------ persistenza
    def _aad(self, account_id: str, field: str) -> str:
        return f"account:{account_id}:{field}"

    def _load(self):
        try:
            stored = json.loads(self.path.read_text(encoding="utf-8")).get("accounts", [])
        except (OSError, ValueError, AttributeError):
            print(f"[agenda] {self.path.name} illeggibile: nessun account caricato.")
            return
        for raw in stored if isinstance(stored, list) else []:
            if not isinstance(raw, dict) or raw.get("kind") not in KINDS or not raw.get("id"):
                continue
            item = dict(raw)
            for field in KINDS[raw["kind"]][1]:
                value = item.get(field, "")
                if isinstance(value, str) and value.startswith(PREFIX):
                    try:
                        item[field] = self.keys.decrypt(self._aad(item["id"], field), value)
                    except ValueError as exc:
                        print(f"[agenda] {item.get('label', item['id'])}: {field} non leggibile ({exc}).")
                        self._locked[(item["id"], field)], item[field] = value, ""
            self._items.append(item)

    def _save(self):
        out = []
        for item in self._items:
            row = dict(item)
            for field in KINDS[item["kind"]][1]:
                value = row.get(field, "")
                row[field] = self.keys.encrypt(self._aad(item["id"], field), value) if value else self._locked.get((item["id"], field), "")
            out.append(row)
        self.path.write_text(json.dumps({"accounts": out}, indent=2, ensure_ascii=False), encoding="utf-8")

    # ------------------------------------------------------------------ lettura
    def all(self) -> list[dict]:
        return [dict(i) for i in self._items]

    def get(self, account_id: str) -> dict | None:
        return next((dict(i) for i in self._items if i["id"] == account_id), None)

    def public(self) -> list[dict]:
        """Per l'interfaccia: nessun segreto, solo se ci sono."""
        out = []
        for item in self._items:
            kind = item["kind"]
            row = {k: v for k, v in item.items() if k not in KINDS[kind][1]}
            for field in KINDS[kind][1]:
                row[f"has_{field}"] = bool(item.get(field))
            row.update(mail=KINDS[kind][2], calendar=KINDS[kind][3])
            out.append(row)
        return out

    # ------------------------------------------------------------------ scrittura
    def upsert(self, data: dict) -> dict:
        kind = data.get("kind")
        if kind not in KINDS:
            raise AccountError("Tipo di account sconosciuto.")
        plain, secret, _, _ = KINDS[kind]
        existing = self.get(str(data.get("id", ""))) if data.get("id") else None
        if existing and existing["kind"] != kind:
            raise AccountError("Il tipo di un account non si può cambiare.")
        item = existing or {"id": secrets.token_hex(4), "kind": kind, "enabled": True}
        label = str(data.get("label", item.get("label", ""))).strip()[:60]
        item["label"] = label or {"imap": "Posta", "ics": "Calendario", "caldav": "Calendario", "google": "Google Calendar e Gmail", "microsoft": "Microsoft"}[kind]
        if "enabled" in data:
            item["enabled"] = bool(data["enabled"])
        for field in plain:
            if field in data:
                item[field] = data[field]
        for field in secret:  # un segreto vuoto significa «lascia com'è»
            if str(data.get(field, "")).strip():
                item[field] = str(data[field]).strip()
                self._locked.pop((item["id"], field), None)
        self._validate(item)
        if not existing:
            self._items.append(item)
        else:
            self._items[[i["id"] for i in self._items].index(item["id"])] = item
        self._save()
        return item

    def _validate(self, item: dict):
        kind = item["kind"]
        for field in KINDS[kind][0] + KINDS[kind][1]:
            if isinstance(item.get(field), str):
                item[field] = item[field].strip()[:2000 if field == "url" else MAX_TEXT]
        if kind == "imap":
            if not item.get("host") or not item.get("username"):
                raise AccountError("Server e utente sono obbligatori.")
            try:
                item["port"] = int(item.get("port") or 993)
            except (TypeError, ValueError):
                raise AccountError("La porta deve essere un numero.") from None
            if not 1 <= item["port"] <= 65535:
                raise AccountError("La porta deve essere tra 1 e 65535.")
            item["ssl"] = bool(item.get("ssl", True))
            if not item.get("password"):
                raise AccountError("Manca la password (per Gmail e iCloud: la password per le app).")
        elif kind == "ics":
            item["url"] = _check_url(item.get("url", ""), "Indirizzo del calendario", allow_webcal=True)
        elif kind == "caldav":
            item["url"] = _check_url(item.get("url", ""), "Indirizzo CalDAV", allow_webcal=False)
            if not item.get("username") or not item.get("password"):
                raise AccountError("Utente e password sono obbligatori.")
        elif kind == "microsoft":
            if not re.fullmatch(r"[0-9a-fA-F-]{36}", item.get("client_id", "")):
                raise AccountError("L'ID applicazione è un codice di 36 caratteri (lo trovi su entra.microsoft.com, scheda Panoramica).")
            item["tenant"] = item.get("tenant") or "common"
            if not re.fullmatch(r"[\w.-]{1,100}", item["tenant"]):
                raise AccountError("Directory (tenant) non valida: lascia «common» se non sai cosa inserire.")
        elif kind == "google":
            if not re.fullmatch(r"[^\s]{10,300}", item.get("client_id", "")):
                raise AccountError("Il file OAuth non contiene un ID client Google valido.")
            if not item.get("client_secret"):
                raise AccountError("Il file OAuth non contiene il client secret.")

    def set_secret(self, account_id: str, field: str, value: str):
        for item in self._items:
            if item["id"] == account_id and field in KINDS[item["kind"]][1]:
                item[field] = value
                self._locked.pop((account_id, field), None)
                self._save()
                return

    def delete(self, account_id: str) -> bool:
        before = len(self._items)
        self._items = [i for i in self._items if i["id"] != account_id]
        self._locked = {k: v for k, v in self._locked.items() if k[0] != account_id}
        if len(self._items) != before:
            self._save()
        return len(self._items) != before
