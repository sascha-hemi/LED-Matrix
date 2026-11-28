"""Home-Assistant-Client: Zustände und Events über die WebSocket-API, Verlauf über REST."""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime, timedelta
from typing import Any

import aiohttp

from pixelwand.config.models import HomeAssistantConfig
from pixelwand.engine.state import StateCache

from .tls import build_client_ssl_context

log = logging.getLogger(__name__)

RECONNECT_DELAYS = (2, 5, 10, 30, 60)
HISTORY_INTERVAL = 600.0


class HomeAssistantClient:
    def __init__(
        self,
        config: HomeAssistantConfig,
        cache: StateCache,
        event_types: list[str] | None = None,
        history_entities: dict[str, float] | None = None,
    ) -> None:
        self._config = config
        self._cache = cache
        self._event_types = sorted({"pixelwand_notify", *(event_types or [])})
        self._history = history_entities or {}
        self._ssl = build_client_ssl_context(config.ca_file, config.verify_ssl)
        self.connected = False

    @property
    def _ws_url(self) -> str:
        base = self._config.url.rstrip("/")
        return base.replace("http", "ws", 1) + "/api/websocket"

    async def run(self) -> None:
        """Hält die Verbindung dauerhaft; verbindet nach Abbrüchen neu."""
        attempt = 0
        while True:
            try:
                await self._session()
                attempt = 0
            except asyncio.CancelledError:
                raise
            except (aiohttp.ClientError, OSError, TimeoutError, ConnectionError) as exc:
                log.warning("Home Assistant nicht erreichbar: %s", exc)
            except PermissionError as exc:
                log.error("Home Assistant lehnt die Anmeldung ab: %s", exc)
                attempt = len(RECONNECT_DELAYS) - 1
            finally:
                self.connected = False
            await asyncio.sleep(RECONNECT_DELAYS[min(attempt, len(RECONNECT_DELAYS) - 1)])
            attempt += 1

    async def _session(self) -> None:
        timeout = aiohttp.ClientTimeout(total=None, sock_connect=15)
        async with (
            aiohttp.ClientSession(timeout=timeout) as session,
            session.ws_connect(self._ws_url, ssl=self._ssl, heartbeat=30) as ws,
        ):
            hello = await ws.receive_json()
            if hello.get("type") == "auth_required":
                await ws.send_json({"type": "auth", "access_token": self._config.token})
                answer = await ws.receive_json()
                if answer.get("type") != "auth_ok":
                    raise PermissionError(answer.get("message", "Token ungültig"))
            await ws.send_json({"id": 1, "type": "get_states"})
            await ws.send_json({"id": 2, "type": "subscribe_events", "event_type": "state_changed"})
            for offset, event_type in enumerate(self._event_types):
                await ws.send_json({"id": 10 + offset, "type": "subscribe_events", "event_type": event_type})
            self.connected = True
            log.info("Mit Home Assistant verbunden")
            history_task = asyncio.create_task(self._history_loop(session))
            try:
                async for message in ws:
                    if message.type != aiohttp.WSMsgType.TEXT:
                        break
                    self._handle(message.json())
            finally:
                history_task.cancel()
        raise ConnectionError("Verbindung zu Home Assistant beendet")

    def _handle(self, message: dict[str, Any]) -> None:
        if message.get("type") == "result" and message.get("id") == 1 and message.get("success"):
            for entry in message.get("result") or []:
                self._cache.set(entry["entity_id"], entry.get("state", ""), entry.get("attributes"))
            return
        if message.get("type") != "event":
            return
        event = message.get("event", {})
        event_type = event.get("event_type")
        data = event.get("data") or {}
        if event_type == "state_changed":
            new_state = data.get("new_state")
            if new_state:
                self._cache.set(data["entity_id"], new_state.get("state", ""), new_state.get("attributes"))
        elif event_type:
            self._cache.fire_event(event_type, data)

    async def _history_loop(self, session: aiohttp.ClientSession) -> None:
        while self._history:
            try:
                await self._fetch_history(session)
            except (aiohttp.ClientError, TimeoutError, ValueError) as exc:
                log.warning("Verlauf aus Home Assistant nicht verfügbar: %s", exc)
            await asyncio.sleep(HISTORY_INTERVAL)

    async def _fetch_history(self, session: aiohttp.ClientSession) -> None:
        hours = max(self._history.values())
        start = (datetime.now(UTC) - timedelta(hours=hours)).isoformat()
        url = f"{self._config.url.rstrip('/')}/api/history/period/{start}"
        params = {
            "filter_entity_id": ",".join(sorted(self._history)),
            "minimal_response": "",
            "no_attributes": "",
        }
        headers = {"Authorization": f"Bearer {self._config.token}"}
        request_timeout = aiohttp.ClientTimeout(total=60)
        async with session.get(url, params=params, headers=headers, ssl=self._ssl, timeout=request_timeout) as response:
            response.raise_for_status()
            series = await response.json()
        for entries in series:
            if not entries:
                continue
            entity_id = entries[0].get("entity_id")
            samples: list[tuple[float, float]] = []
            for entry in entries:
                try:
                    stamp = datetime.fromisoformat(entry["last_changed"]).timestamp()
                    samples.append((stamp, float(entry["state"])))
                except (KeyError, ValueError):
                    continue
            if entity_id and samples:
                self._cache.backfill(entity_id, samples)
