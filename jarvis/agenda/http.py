"""Piccolo client HTTP condiviso dalle fonti. Isolato qui per poterlo sostituire nei test."""

import asyncio
import json
import re

from .models import SourceError

MAX_BYTES = 12 * 1024 * 1024


class Response:
    __slots__ = ("status", "headers", "body")

    def __init__(self, status: int, headers: dict, body: bytes):
        self.status, self.headers, self.body = status, headers, body

    @property
    def text(self) -> str:
        charset = re.search(r"charset=([\w-]+)", str(self.headers.get("Content-Type", "")))
        try:
            return self.body.decode(charset.group(1) if charset else "utf-8", "replace")
        except LookupError:
            return self.body.decode("utf-8", "replace")

    def json(self):
        return json.loads(self.body)


class Http:
    def __init__(self):
        self._session = None

    def _client(self):
        import aiohttp

        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=None))
        return self._session

    async def request(self, method: str, url: str, *, headers=None, data=None, json_body=None, auth=None, timeout: float = 15) -> Response:
        import aiohttp

        try:
            async with self._client().request(
                method, url, headers=headers, data=data, json=json_body,
                auth=aiohttp.BasicAuth(*auth) if auth else None,
                timeout=aiohttp.ClientTimeout(total=timeout),
            ) as response:
                body = bytearray()
                async for chunk in response.content.iter_chunked(65536):
                    body += chunk
                    if len(body) > MAX_BYTES:
                        raise SourceError("La risposta del server è troppo grande.")
                return Response(response.status, dict(response.headers), bytes(body))
        except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
            raise SourceError(f"Connessione non riuscita ({type(exc).__name__}).") from exc

    def websocket(self, url: str):
        """Connessione WebSocket, da usare con «async with»."""
        return self._client().ws_connect(url, max_msg_size=MAX_BYTES)

    async def close(self):
        if self._session is not None and not self._session.closed:
            await self._session.close()
