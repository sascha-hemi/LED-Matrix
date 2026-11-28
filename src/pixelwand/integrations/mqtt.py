"""MQTT-Anbindung mit Home-Assistant-Discovery. Verbindung über TLS mit x.509-Client-Zertifikat."""

from __future__ import annotations

import asyncio
import json
import logging
import ssl
from collections.abc import Callable
from pathlib import Path
from typing import Any

import aiomqtt

import pixelwand
from pixelwand.config.models import Config, MqttConfig
from pixelwand.core.player import Player
from pixelwand.engine.rules import parse_payload

from .tls import build_mqtt_ssl_context, certificate_expiry

log = logging.getLogger(__name__)

RECONNECT_DELAYS = (2, 5, 10, 30, 60)
STATE_INTERVAL = 2.0
FORCE_STATE_INTERVAL = 30.0
AUTO = "auto"


def cpu_temperature() -> float | None:
    try:
        return int(Path("/sys/class/thermal/thermal_zone0/temp").read_text()) / 1000.0
    except (OSError, ValueError):
        return None


def base_topic(config: MqttConfig) -> str:
    return f"pixelwand/{config.device_id}"


def build_discovery(config: Config) -> dict[str, dict[str, Any]]:
    """Discovery-Nachrichten: Topic → Payload."""
    mqtt = config.mqtt
    assert mqtt is not None
    base = base_topic(mqtt)
    device = {
        "identifiers": [f"pixelwand_{mqtt.device_id}"],
        "name": mqtt.device_name,
        "manufacturer": "Pixelwand",
        "model": "HUB75 LED-Matrix",
        "sw_version": pixelwand.__version__,
    }
    common = {
        "availability_topic": f"{base}/availability",
        "device": device,
    }
    state = f"{base}/state"
    max_power = len(config.display.panels or []) or (
        (config.display.layout.columns * config.display.layout.rows) if config.display.layout else 1
    )
    max_power = round(max_power * config.display.power.calibration.watts_per_panel_white)

    def entity(component: str, object_id: str, name: str, **fields: Any) -> tuple[str, dict[str, Any]]:
        topic = f"{mqtt.discovery_prefix}/{component}/{mqtt.device_id}/{object_id}/config"
        payload = {"name": name, "unique_id": f"pixelwand_{mqtt.device_id}_{object_id}", **common, **fields}
        return topic, payload

    def sensor(object_id: str, name: str, key: str, **fields: Any) -> tuple[str, dict[str, Any]]:
        template = f"{{{{ value_json.{key} }}}}"
        return entity("sensor", object_id, name, state_topic=state, value_template=template, **fields)

    entries = [
        entity(
            "light",
            "display",
            "Anzeige",
            schema="json",
            command_topic=f"{base}/set/light",
            state_topic=f"{base}/light",
            brightness=True,
            brightness_scale=100,
            icon="mdi:led-strip-variant",
        ),
        entity(
            "select",
            "playlist",
            "Playlist",
            command_topic=f"{base}/set/playlist",
            state_topic=state,
            value_template="{{ value_json.playlist_select }}",
            options=[AUTO, *config.playlists],
            icon="mdi:playlist-play",
        ),
        entity(
            "select",
            "scene",
            "Szene",
            command_topic=f"{base}/set/scene",
            state_topic=state,
            value_template="{{ value_json.scene_select }}",
            options=[AUTO, *config.scenes],
            icon="mdi:image-multiple",
        ),
        entity("button", "next", "Nächste Szene", command_topic=f"{base}/set/next", icon="mdi:skip-next"),
        entity(
            "text",
            "message",
            "Nachricht",
            command_topic=f"{base}/set/message",
            max=255,
            icon="mdi:message-text",
        ),
        entity(
            "number",
            "max_power",
            "Leistungslimit",
            command_topic=f"{base}/set/max_power",
            state_topic=state,
            value_template="{{ value_json.power_limit_watts }}",
            min=5,
            max=max_power,
            step=1,
            unit_of_measurement="W",
            device_class="power",
            entity_category="config",
            mode="box",
        ),
        entity(
            "switch",
            "power_limit",
            "Strombegrenzung",
            command_topic=f"{base}/set/power_limit",
            state_topic=state,
            value_template="{{ 'ON' if value_json.power_limit_enabled else 'OFF' }}",
            entity_category="config",
            icon="mdi:flash-alert",
        ),
        entity(
            "switch",
            "identify",
            "Panels identifizieren",
            command_topic=f"{base}/set/identify",
            state_topic=state,
            value_template="{{ 'ON' if value_json.identify else 'OFF' }}",
            entity_category="config",
            icon="mdi:numeric",
        ),
        sensor("current_scene", "Aktuelle Szene", "scene", icon="mdi:image"),
        sensor(
            "fps",
            "Bildrate",
            "fps",
            unit_of_measurement="fps",
            entity_category="diagnostic",
            state_class="measurement",
        ),
        sensor(
            "power",
            "Leistung",
            "power_watts",
            unit_of_measurement="W",
            device_class="power",
            state_class="measurement",
        ),
        sensor(
            "effective_brightness",
            "Wirksame Helligkeit",
            "effective_brightness",
            unit_of_measurement="%",
            entity_category="diagnostic",
            state_class="measurement",
        ),
        sensor(
            "cpu_temperature",
            "CPU-Temperatur",
            "cpu_temperature",
            unit_of_measurement="°C",
            device_class="temperature",
            entity_category="diagnostic",
            state_class="measurement",
        ),
        sensor(
            "certificate_expiry",
            "Zertifikat gültig bis",
            "certificate_expiry",
            device_class="timestamp",
            entity_category="diagnostic",
        ),
    ]
    for supply in config.display.power.supplies:
        slug = "".join(c if c.isalnum() else "_" for c in supply.name.lower())
        entries.append(
            entity(
                "number",
                f"{slug}_max_power",
                f"Leistungslimit {supply.name}",
                command_topic=f"{base}/set/supply_power/{supply.name}",
                state_topic=state,
                value_template=f"{{{{ value_json.power_supply_limits['{supply.name}'] }}}}",
                min=5,
                max=max_power,
                step=1,
                unit_of_measurement="W",
                device_class="power",
                entity_category="config",
                mode="box",
            )
        )
        entries.append(
            sensor(
                f"{slug}_power",
                f"Leistung {supply.name}",
                f"power_supplies['{supply.name}']",
                unit_of_measurement="W",
                device_class="power",
                state_class="measurement",
            )
        )
    return dict(entries)


class MqttBridge:
    def __init__(
        self,
        config: Config,
        get_player: Callable[[], Player],
        on_change: Callable[[], None],
        core: Any = None,
    ) -> None:
        """``core`` ist die Anwendung (liefert ``plugins`` und ``updates``); ohne sie gibt es keine Update-Entities."""
        assert config.mqtt is not None
        self._core = core
        self._announced_plugins: dict[str, str] = {}
        self._config = config
        self._mqtt = config.mqtt
        self._get_player = get_player
        self._on_change = on_change
        self._base = base_topic(config.mqtt)
        self.connected = False
        self._cert_mtime: float | None = None

    def _ssl_context(self) -> ssl.SSLContext | None:
        return build_mqtt_ssl_context(self._mqtt.tls) if self._mqtt.tls else None

    def _client(self) -> aiomqtt.Client:
        return aiomqtt.Client(
            hostname=self._mqtt.host,
            port=self._mqtt.port,
            identifier=self._mqtt.client_id or f"pixelwand-{self._mqtt.device_id}",
            username=self._mqtt.username,
            password=self._mqtt.password,
            tls_context=self._ssl_context(),
            will=aiomqtt.Will(f"{self._base}/availability", "offline", qos=1, retain=True),
            keepalive=30,
        )

    def _certificate_changed(self) -> bool:
        tls = self._mqtt.tls
        if tls is None or tls.cert_file is None:
            return False
        try:
            mtime = tls.cert_file.stat().st_mtime
        except OSError:
            return False
        changed = self._cert_mtime is not None and mtime != self._cert_mtime
        self._cert_mtime = mtime
        return changed

    async def run(self) -> None:
        """Hält die Verbindung; verbindet nach Abbrüchen und nach einem Zertifikatswechsel neu."""
        attempt = 0
        while True:
            try:
                self._certificate_changed()
                async with self._client() as client:
                    attempt = 0
                    await self._serve(client)
            except asyncio.CancelledError:
                raise
            except (aiomqtt.MqttError, ssl.SSLError, OSError) as exc:
                log.warning("MQTT-Verbindung zu %s:%d fehlgeschlagen: %s", self._mqtt.host, self._mqtt.port, exc)
            finally:
                self.connected = False
            await asyncio.sleep(RECONNECT_DELAYS[min(attempt, len(RECONNECT_DELAYS) - 1)])
            attempt += 1

    async def _announce(self, client: aiomqtt.Client) -> None:
        for topic, payload in build_discovery(self._config).items():
            await client.publish(topic, json.dumps(payload), qos=1, retain=True)
        await client.publish(f"{self._base}/availability", "online", qos=1, retain=True)
        self._announced_plugins = {}

    # --- Plugin-Updates als update-Entities ---------------------------------------

    def plugin_update_states(self) -> dict[str, dict[str, Any]]:
        """Je installiertem Store-Plugin: installierte und neueste Version."""
        if self._core is None:
            return {}
        updates = self._core.updates
        states: dict[str, dict[str, Any]] = {}
        for plugin_id, plugin in self._core.plugins.plugins.items():
            if plugin.bundled:
                continue
            info = updates.find(plugin_id)
            installed = plugin.manifest.plugin.version
            notes = ""
            if info is not None and info.new_permissions:
                notes = "Verlangt zusätzliche Berechtigungen, Installation nur über die Web-UI: " + "; ".join(
                    info.new_permissions
                )
            elif info is not None and info.failed:
                notes = "Diese Version wurde nach einem fehlgeschlagenen Healthcheck zurückgerollt."
            states[plugin_id] = {
                "installed_version": installed,
                "latest_version": info.latest if info is not None else installed,
                "title": plugin.manifest.plugin.name,
                "release_summary": notes,
                "in_progress": plugin_id in updates.in_progress,
            }
        return states

    def plugin_discovery(self, plugin_id: str, name: str) -> tuple[str, dict[str, Any]]:
        slug = "plugin_" + "".join(c if c.isalnum() else "_" for c in plugin_id.lower())
        topic = f"{self._mqtt.discovery_prefix}/update/{self._mqtt.device_id}/{slug}/config"
        payload = {
            "name": f"Plugin {name}",
            "unique_id": f"pixelwand_{self._mqtt.device_id}_{slug}",
            "state_topic": f"{self._base}/plugins/{slug}",
            "command_topic": f"{self._base}/set/plugin_update/{plugin_id}",
            "payload_install": "install",
            "availability_topic": f"{self._base}/availability",
            "entity_category": "config",
            "device": {"identifiers": [f"pixelwand_{self._mqtt.device_id}"]},
        }
        return topic, payload

    def self_update_discovery(self) -> tuple[str, dict[str, Any]]:
        """``update``-Entity für Pixelwand selbst."""
        topic = f"{self._mqtt.discovery_prefix}/update/{self._mqtt.device_id}/pixelwand/config"
        payload = {
            "name": "Pixelwand",
            "unique_id": f"pixelwand_{self._mqtt.device_id}_self_update",
            "state_topic": f"{self._base}/update",
            "command_topic": f"{self._base}/set/self_update",
            "payload_install": "install",
            "availability_topic": f"{self._base}/availability",
            "device_class": "firmware",
            "entity_category": "config",
            "device": {"identifiers": [f"pixelwand_{self._mqtt.device_id}"]},
        }
        return topic, payload

    def self_update_state(self) -> dict[str, Any] | None:
        """Versionsstand von pixelwand. ``None`` ohne Anwendung (dann gibt es die Entity nicht)."""
        if self._core is None:
            return None
        status = self._core.self_update.status()
        notes = status["notes"]
        result = status["last_result"]
        if not status["configured"]:
            notes = "Updates sind nicht eingerichtet (update.yaml fehlt)."
        elif status["error"]:
            notes = f"Prüfung fehlgeschlagen: {status['error']}"
        elif not status["supported"] and status["update_available"]:
            notes = status["reason"]
        elif result and not result["ok"] and result["version"] == status["latest"]:
            notes = f"Letzter Versuch: {result['message']}"
        return {
            "installed_version": status["installed"],
            "latest_version": status["latest"],
            "title": "Pixelwand",
            "release_summary": notes[:250],
            "in_progress": status["in_progress"],
        }

    async def _publish_plugins(self, client: aiomqtt.Client) -> None:
        own = self.self_update_state()
        if own is not None:
            topic, payload = self.self_update_discovery()
            encoded = json.dumps(own, sort_keys=True)
            if "" not in self._announced_plugins:
                await client.publish(topic, json.dumps(payload), qos=1, retain=True)
            if self._announced_plugins.get("") != encoded:
                await client.publish(payload["state_topic"], encoded, retain=True)
                self._announced_plugins[""] = encoded
        states = self.plugin_update_states()
        for plugin_id in set(self._announced_plugins) - set(states) - {""}:  # entfernte Plugins abmelden
            topic, payload = self.plugin_discovery(plugin_id, "")
            await client.publish(topic, "", qos=1, retain=True)
            await client.publish(payload["state_topic"], "", retain=True)
            del self._announced_plugins[plugin_id]
        for plugin_id, state in states.items():
            topic, payload = self.plugin_discovery(plugin_id, state["title"])
            encoded = json.dumps(state, sort_keys=True)
            if plugin_id not in self._announced_plugins:
                await client.publish(topic, json.dumps(payload), qos=1, retain=True)
            if self._announced_plugins.get(plugin_id) != encoded:
                await client.publish(payload["state_topic"], encoded, retain=True)
                self._announced_plugins[plugin_id] = encoded

    async def _serve(self, client: aiomqtt.Client) -> None:
        await self._announce(client)
        await client.subscribe(f"{self._base}/set/#", qos=1)
        await client.subscribe(f"{self._base}/notify", qos=1)
        await client.subscribe(f"{self._mqtt.discovery_prefix}/status")
        self.connected = True
        log.info("Mit MQTT-Broker %s:%d verbunden", self._mqtt.host, self._mqtt.port)
        publisher = asyncio.create_task(self._publish_loop(client))
        try:
            async for message in client.messages:
                topic = str(message.topic)
                payload = message.payload.decode("utf-8", "replace") if isinstance(message.payload, bytes) else ""
                if topic == f"{self._mqtt.discovery_prefix}/status":
                    if payload == "online":
                        await self._announce(client)
                    continue
                try:
                    self.handle(topic, payload)
                except (KeyError, ValueError, TypeError) as exc:
                    log.warning("MQTT-Befehl %s abgelehnt: %s", topic, exc)
        finally:
            publisher.cancel()

    def state_payload(self) -> dict[str, Any]:
        player = self._get_player()
        status = player.status()
        status["playlist_select"] = status["manual_playlist"] or AUTO
        status["scene_select"] = status["pinned"] or AUTO
        status["cpu_temperature"] = cpu_temperature()
        tls = self._mqtt.tls
        expiry = certificate_expiry(tls.cert_file) if tls and tls.cert_file else None
        status["certificate_expiry"] = expiry.isoformat() if expiry else None
        return status

    async def _publish_loop(self, client: aiomqtt.Client) -> None:
        last: tuple[str, str] | None = None
        since_forced = 0.0
        while True:
            player = self._get_player()
            state = json.dumps(self.state_payload(), sort_keys=True)
            light = json.dumps({"state": "ON" if player.power_on else "OFF", "brightness": player.brightness})
            stable = json.dumps({k: v for k, v in json.loads(state).items() if k not in ("fps", "render_ms")})
            if last != (stable, light) or since_forced >= FORCE_STATE_INTERVAL:
                await client.publish(f"{self._base}/state", state, retain=True)
                await client.publish(f"{self._base}/light", light, retain=True)
                last = (stable, light)
                since_forced = 0.0
            await self._publish_plugins(client)
            if self._certificate_changed():
                log.info("Client-Zertifikat wurde ersetzt, MQTT-Verbindung wird neu aufgebaut")
                raise aiomqtt.MqttError("Zertifikat geändert")
            await asyncio.sleep(STATE_INTERVAL)
            since_forced += STATE_INTERVAL

    def handle(self, topic: str, payload: str) -> None:
        """Führt einen Befehl aus. Löst bei ungültigen Angaben ``KeyError``/``ValueError`` aus."""
        player = self._get_player()
        if topic == f"{self._base}/notify":
            player.notify(parse_payload(payload))
            return
        command = topic.removeprefix(f"{self._base}/set/")
        text = payload.strip()
        if command == "light":
            data = json.loads(text) if text.startswith("{") else {"state": text}
            if "brightness" in data:
                player.set_brightness(int(data["brightness"]))
            if "state" in data:
                player.set_power(str(data["state"]).upper() == "ON")
        elif command == "playlist":
            player.set_playlist(None if text == AUTO else text)
        elif command == "scene":
            if text == AUTO:
                player.unpin()
            else:
                player.show(text)
        elif command == "next":
            player.next()
        elif command == "message":
            player.notify({"text": text})
        elif command == "max_power":
            player.power.max_watts = max(1.0, float(text))
        elif command == "power_limit":
            player.power.enabled = text.upper() == "ON"
        elif command == "identify":
            player.identify = text.upper() == "ON"
        elif command == "self_update":
            if self._core is None or text != "install":
                raise KeyError(f"Unbekannter Befehl: {command}")
            if not self._core.self_update.status()["update_available"]:
                raise KeyError("Für Pixelwand liegt kein Update vor")
            self._core.request_self_update()
            return
        elif command.startswith("plugin_update/"):
            if self._core is None or text != "install":
                raise KeyError(f"Unbekannter Befehl: {command}")
            plugin_id = command.split("/", 1)[1]
            if self._core.updates.find(plugin_id) is None:
                raise KeyError(f"Für {plugin_id} liegt kein Update vor")
            self._core.updates.request(plugin_id)
            return
        elif command.startswith("supply_power/"):
            name = command.split("/", 1)[1]
            if name not in player.power.supply_limits:
                raise KeyError(f"Unbekanntes Netzteil: {name}")
            player.power.supply_limits[name] = max(1.0, float(text))
        else:
            raise KeyError(f"Unbekannter Befehl: {command}")
        self._on_change()


async def test_connection(config: MqttConfig, timeout: float = 10.0) -> list[str]:
    """Verbindet sich, sendet eine Testnachricht auf das eigene Topic und wartet auf deren Empfang."""
    lines = []
    context = build_mqtt_ssl_context(config.tls) if config.tls else None
    lines.append(
        "TLS: "
        + (
            "aktiv, Client-Zertifikat geladen"
            if config.tls and config.tls.cert_file
            else "aktiv"
            if config.tls
            else "AUS (unverschlüsselt)"
        )
    )
    topic = f"{base_topic(config)}/selftest"
    async with asyncio.timeout(timeout):
        async with aiomqtt.Client(
            hostname=config.host,
            port=config.port,
            identifier=(config.client_id or f"pixelwand-{config.device_id}") + "-test",
            username=config.username,
            password=config.password,
            tls_context=context,
        ) as client:
            lines.append(f"Verbindung zu {config.host}:{config.port}: ok (Zertifikatskette und Hostname geprüft)")
            await client.subscribe(topic, qos=1)
            await client.publish(topic, "ping", qos=1)
            async for message in client.messages:
                if str(message.topic) == topic:
                    lines.append(f"Schreiben und Lesen auf {topic}: ok")
                    break
    return lines
