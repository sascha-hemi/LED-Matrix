from __future__ import annotations

import asyncio
import json
import ssl
from pathlib import Path

import pytest

from conftest import make_config
from pixelwand.config.models import MqttTls
from pixelwand.core.player import Player
from pixelwand.integrations import pki
from pixelwand.integrations.mqtt import MqttBridge, build_discovery
from pixelwand.integrations.tls import build_mqtt_ssl_context, certificate_expiry, certificate_subject

MQTT = {"host": "broker.test", "device_id": "wohnzimmer", "allow_insecure": True}


def make_pki(tmp_path: Path) -> dict[str, Path]:
    """Eigene CA, Broker-Zertifikat für localhost und Client-Zertifikat."""
    ca, device, broker = tmp_path / "ca", tmp_path / "device", tmp_path / "broker"
    pki.create_ca(ca)
    pki.create_key_and_csr(device, "pixelwand-wohnzimmer")
    pki.sign_csr(device / "client.csr", ca, device / "client.crt")
    pki.create_key_and_csr(broker, "broker", name="broker")
    pki.sign_csr(broker / "broker.csr", ca, broker / "broker.crt", server=True, san=["localhost", "127.0.0.1"])
    return {
        "ca": ca / "ca.crt",
        "cert": device / "client.crt",
        "key": device / "client.key",
        "broker": broker,
    }


def test_key_is_private_and_csr_cannot_be_overwritten(tmp_path: Path):
    files = make_pki(tmp_path)
    assert files["key"].stat().st_mode & 0o777 == 0o600
    assert certificate_subject(files["cert"]) == "pixelwand-wohnzimmer"
    assert certificate_expiry(files["cert"]) is not None
    with pytest.raises(pki.PkiError, match="existiert bereits"):
        pki.create_key_and_csr(tmp_path / "device", "x")


def test_server_certificate_needs_san(tmp_path: Path):
    pki.create_ca(tmp_path / "ca")
    pki.create_key_and_csr(tmp_path / "b", "broker", name="broker")
    with pytest.raises(pki.PkiError, match="SAN"):
        pki.sign_csr(tmp_path / "b" / "broker.csr", tmp_path / "ca", tmp_path / "b" / "broker.crt", server=True)


async def _handshake(
    server_context: ssl.SSLContext, client_context: ssl.SSLContext, hostname: str = "localhost"
) -> str:
    received: asyncio.Future[str] = asyncio.get_running_loop().create_future()

    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        peer = writer.get_extra_info("peercert")
        subject = dict(item[0] for item in peer["subject"])["commonName"] if peer else ""
        if not received.done():
            received.set_result(subject)
        writer.write(b"ok")
        await writer.drain()
        writer.close()

    server = await asyncio.start_server(handle, "127.0.0.1", 0, ssl=server_context)
    port = server.sockets[0].getsockname()[1]
    try:
        reader, writer = await asyncio.open_connection("127.0.0.1", port, ssl=client_context, server_hostname=hostname)
        assert await reader.read(2) == b"ok"
        writer.close()
        return await asyncio.wait_for(received, 2)
    finally:
        server.close()
        await server.wait_closed()


def broker_context(files: dict[str, Path]) -> ssl.SSLContext:
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(files["broker"] / "broker.crt", files["broker"] / "broker.key")
    context.load_verify_locations(files["ca"])
    context.verify_mode = ssl.CERT_REQUIRED  # entspricht require_certificate true
    return context


async def test_mutual_tls_identifies_the_device(tmp_path: Path):
    files = make_pki(tmp_path)
    client = build_mqtt_ssl_context(MqttTls(ca_file=files["ca"], cert_file=files["cert"], key_file=files["key"]))
    assert client.minimum_version == ssl.TLSVersion.TLSv1_2
    assert await _handshake(broker_context(files), client) == "pixelwand-wohnzimmer"


async def test_connection_without_client_certificate_is_refused(tmp_path: Path):
    files = make_pki(tmp_path)
    client = build_mqtt_ssl_context(MqttTls(ca_file=files["ca"]))
    with pytest.raises((ssl.SSLError, ConnectionError, AssertionError, asyncio.IncompleteReadError)):
        await _handshake(broker_context(files), client)


async def test_wrong_hostname_and_foreign_ca_are_rejected(tmp_path: Path):
    files = make_pki(tmp_path)
    client = build_mqtt_ssl_context(MqttTls(ca_file=files["ca"], cert_file=files["cert"], key_file=files["key"]))
    with pytest.raises(ssl.SSLCertVerificationError):
        await _handshake(broker_context(files), client, hostname="anderer-host")
    pki.create_ca(tmp_path / "fremd")
    foreign = build_mqtt_ssl_context(MqttTls(ca_file=tmp_path / "fremd" / "ca.crt"))
    with pytest.raises(ssl.SSLCertVerificationError):
        await _handshake(broker_context(files), foreign)


def test_discovery_describes_device_and_entities(tmp_path: Path):
    power = {"supplies": [{"name": "psu-a", "panels": [0], "max_watts": 50}]}
    config = make_config(
        tmp_path, mqtt=MQTT, display={"layout": {"preset": "grid", "columns": 2, "rows": 1}, "power": power}
    )
    discovery = build_discovery(config)
    light = discovery["homeassistant/light/wohnzimmer/display/config"]
    assert light["command_topic"] == "pixelwand/wohnzimmer/set/light"
    assert light["availability_topic"] == "pixelwand/wohnzimmer/availability"
    assert light["device"]["identifiers"] == ["pixelwand_wohnzimmer"]
    assert discovery["homeassistant/select/wohnzimmer/scene/config"]["options"] == ["auto", "a", "b", "c"]
    assert discovery["homeassistant/number/wohnzimmer/max_power/config"]["max"] == 80
    assert "homeassistant/number/wohnzimmer/psu_a_max_power/config" in discovery
    assert "homeassistant/sensor/wohnzimmer/certificate_expiry/config" in discovery
    unique = [payload["unique_id"] for payload in discovery.values()]
    assert len(unique) == len(set(unique))
    json.dumps(discovery)


def bridge(tmp_path: Path, player: Player) -> tuple[MqttBridge, list[int]]:
    saved: list[int] = []
    config = make_config(tmp_path, mqtt=MQTT)
    return MqttBridge(config, lambda: player, lambda: saved.append(1)), saved


def test_mqtt_commands_control_the_player(tmp_path: Path, player: Player):
    mqtt, saved = bridge(tmp_path, player)
    base = "pixelwand/wohnzimmer/set/"
    mqtt.handle(base + "light", '{"state": "ON", "brightness": 35}')
    assert (player.brightness, player.power_on) == (35, True)
    mqtt.handle(base + "light", "OFF")
    assert not player.power_on
    mqtt.handle(base + "playlist", "other")
    assert player.scheduler.manual_playlist == "other"
    mqtt.handle(base + "playlist", "auto")
    assert player.scheduler.manual_playlist is None
    mqtt.handle(base + "scene", "c")
    assert player.scheduler.pinned == "c"
    mqtt.handle(base + "scene", "auto")
    assert player.scheduler.pinned is None
    mqtt.handle(base + "max_power", "55")
    mqtt.handle(base + "power_limit", "OFF")
    assert (player.power.max_watts, player.power.enabled) == (55.0, False)
    mqtt.handle(base + "identify", "ON")
    assert player.identify
    assert len(saved) == 9


def test_mqtt_notify_and_invalid_commands(tmp_path: Path, player: Player):
    mqtt, _ = bridge(tmp_path, player)
    mqtt.handle("pixelwand/wohnzimmer/notify", '{"text": "Fertig", "priority": 9}')
    player.set_power(True)
    player.tick()
    assert player.status()["source"] == "interrupt"
    with pytest.raises(KeyError):
        mqtt.handle("pixelwand/wohnzimmer/set/scene", "gibtsnicht")
    with pytest.raises(KeyError):
        mqtt.handle("pixelwand/wohnzimmer/set/supply_power/fremd", "10")
    with pytest.raises(ValueError):
        mqtt.handle("pixelwand/wohnzimmer/set/max_power", "viel")


def test_state_payload_matches_discovery_templates(tmp_path: Path, player: Player):
    mqtt, _ = bridge(tmp_path, player)
    player.tick()
    state = mqtt.state_payload()
    assert state["playlist_select"] == "auto" and state["scene_select"] == "auto"
    for key in (
        "scene",
        "fps",
        "power_watts",
        "effective_brightness",
        "power_limit_watts",
        "power_limit_enabled",
        "identify",
    ):
        assert key in state
    json.dumps(state)
