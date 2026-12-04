"""Cifratura delle chiavi API: AES-256-GCM con chiave maestra casuale da 256 bit.

La chiave maestra sta in un file fuori dalla cartella del progetto (profilo utente), così una copia, uno zip
o un commit del progetto non la portano con sé. Ogni valore ha un nonce proprio e il nome del campo come dato
autenticato: un testo cifrato spostato su un altro campo non viene accettato.

Protegge da file di impostazioni condivisi per errore, backup e repository. Non protegge da un programma che gira
con il tuo stesso utente su questo PC: quello può leggere anche la chiave maestra.
"""

import base64
import os
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

PREFIX = "enc:v1:"
KEY_BYTES = 32  # AES-256
NONCE_BYTES = 12


class KeyStore:
    def __init__(self, path):
        self.path = Path(path)
        self._aes: AESGCM | None = None

    def _create(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        try:
            fd = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)  # mai sovrascrivere una chiave esistente
        except FileExistsError:
            return
        with os.fdopen(fd, "w", encoding="ascii") as handle:
            handle.write(base64.b64encode(os.urandom(KEY_BYTES)).decode("ascii"))

    def _cipher(self, create: bool) -> AESGCM:
        if self._aes is None:
            if not self.path.exists():
                if not create:
                    raise ValueError(f"chiave maestra non trovata in {self.path}")
                self._create()
            try:
                raw = base64.b64decode(self.path.read_text(encoding="ascii").strip(), validate=True)
            except OSError as exc:
                raise ValueError(f"chiave maestra illeggibile: {exc}") from None
            if len(raw) != KEY_BYTES:
                raise ValueError(f"chiave maestra non valida in {self.path}")
            self._aes = AESGCM(raw)
        return self._aes

    def encrypt(self, name: str, plaintext: str) -> str:
        nonce = os.urandom(NONCE_BYTES)
        sealed = self._cipher(create=True).encrypt(nonce, plaintext.encode("utf-8"), name.encode("utf-8"))
        return PREFIX + base64.b64encode(nonce + sealed).decode("ascii")

    def decrypt(self, name: str, token: str) -> str:
        try:
            blob = base64.b64decode(token[len(PREFIX):], validate=True)
            return self._cipher(create=False).decrypt(blob[:NONCE_BYTES], blob[NONCE_BYTES:], name.encode("utf-8")).decode("utf-8")
        except InvalidTag:
            raise ValueError("decifratura fallita: chiave maestra diversa o dato alterato") from None
