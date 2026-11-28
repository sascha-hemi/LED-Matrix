"""Kommandozeile: ``matrixd run``, ``matrixd config validate``, ``matrixd plugin …``, ``matrixd pki …``."""

from __future__ import annotations

import asyncio
import logging
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated

import typer

from matrixd.config import ConfigError, load_config

app = typer.Typer(help="Steuersoftware für HUB75-LED-Matrizen.", no_args_is_help=True)
config_app = typer.Typer(help="Konfiguration prüfen.", no_args_is_help=True)
plugin_app = typer.Typer(help="Plugins verwalten.", no_args_is_help=True)
pki_app = typer.Typer(help="Schlüssel und Zertifikate für MQTT (x.509).", no_args_is_help=True)
mqtt_app = typer.Typer(help="MQTT-Verbindung prüfen.", no_args_is_help=True)
power_app = typer.Typer(help="Strombegrenzung einmessen.", no_args_is_help=True)
app.add_typer(config_app, name="config")
app.add_typer(plugin_app, name="plugin")
app.add_typer(pki_app, name="pki")
app.add_typer(mqtt_app, name="mqtt")
app.add_typer(power_app, name="power")

ConfigDir = Annotated[Path, typer.Option("--config", "-c", help="Ordner mit den YAML-Dateien.")]
DEFAULT_CONFIG = Path("config")
PKI_DIR = Path("/etc/matrixd/pki")


def _fail(message: str) -> typer.Exit:
    typer.secho(message, fg=typer.colors.RED, err=True)
    return typer.Exit(1)


def _load(config_dir: Path):
    try:
        return load_config(config_dir)
    except ConfigError as exc:
        raise _fail(str(exc)) from exc


def _core(config_dir: Path):
    """Baut Konfiguration, Layout, Plugins und Player ohne Integrationen."""
    from matrixd.core.player import Player
    from matrixd.engine.state import StateCache
    from matrixd.engine.templates import HAAccess
    from matrixd.layout import LayoutError, build_layout
    from matrixd.outputs.base import NullOutput
    from matrixd.plugins import PluginManager

    config = _load(config_dir)
    try:
        layout = build_layout(config.display)
    except LayoutError as exc:
        raise _fail(f"Layout ungültig: {exc}") from exc
    cache = StateCache()
    cache.load(config.dev_states)
    plugins = PluginManager(config.plugins, config.assets_dir, cache)
    plugins.discover()
    player = Player(config, layout, plugins, HAAccess(cache), [NullOutput()])
    return config, layout, plugins, player


# --- Betrieb ------------------------------------------------------------------------


@app.command()
def run(
    config: ConfigDir = DEFAULT_CONFIG,
    simulator: Annotated[bool, typer.Option(help="Zusätzlich ein Pygame-Fenster öffnen.")] = False,
    web: Annotated[bool, typer.Option(help="Web-UI starten.")] = True,
    verbose: Annotated[bool, typer.Option("--verbose", "-v")] = False,
) -> None:
    """Startet matrixd."""
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
    )
    from matrixd.app import App
    from matrixd.layout import LayoutError

    try:
        application = App(config, simulator=simulator, web=web)
    except (ConfigError, LayoutError, RuntimeError) as exc:
        raise _fail(str(exc)) from exc
    asyncio.run(application.run())


@app.command()
def render(
    scene: Annotated[str, typer.Argument(help="Name der Szene aus scenes.yaml.")],
    out: Annotated[Path, typer.Option(help="Zieldatei (PNG).")] = Path("scene.png"),
    t: Annotated[float, typer.Option(help="Zeitpunkt in Sekunden.")] = 2.0,
    scale: Annotated[int, typer.Option(help="Vergrößerung.")] = 4,
    config: ConfigDir = DEFAULT_CONFIG,
) -> None:
    """Rendert eine Szene in eine Bilddatei (ohne Hardware)."""
    from PIL import Image

    from matrixd.plugins import ComponentError

    cfg, layout, plugins, player = _core(config)
    if scene not in cfg.scenes:
        raise _fail(f"Unbekannte Szene '{scene}'. Vorhanden: {', '.join(cfg.scenes)}")
    try:
        pixels = player.render_once(scene, t)
    except ComponentError as exc:
        raise _fail(str(exc)) from exc
    finally:
        plugins.shutdown()
    image = Image.fromarray(pixels, "RGB").resize(
        (layout.width * scale, layout.height * scale), Image.Resampling.NEAREST
    )
    image.save(out)
    typer.echo(f"{out} geschrieben ({layout.width}×{layout.height}, ×{scale})")


@config_app.command("validate")
def config_validate(config: ConfigDir = DEFAULT_CONFIG) -> None:
    """Prüft Konfiguration, Layout und alle Szenen."""
    from matrixd.plugins import ComponentError

    cfg, layout, plugins, player = _core(config)
    errors = []
    for name in cfg.scenes:
        try:
            player.render_once(name, 0.0)
        except (ComponentError, Exception) as exc:
            errors.append(f"Szene '{name}': {exc}")
    for pname, playlist in cfg.playlists.items():
        if (pname, playlist.transition.type) and playlist.transition.type not in plugins.component_names("transition"):
            errors.append(f"Playlist '{pname}': unbekannter Übergang '{playlist.transition.type}'")
    plugins.shutdown()
    if errors:
        raise _fail("\n".join(errors))
    typer.secho(
        f"Konfiguration in Ordnung: Leinwand {layout.width}×{layout.height}, {len(layout.panels)} Panels an "
        f"{layout.parallel} Ausgängen, {len(cfg.scenes)} Szenen, {len(cfg.playlists)} Playlists.",
        fg=typer.colors.GREEN,
    )


@power_app.command("calibrate")
def power_calibrate(
    panel: Annotated[int, typer.Option(help="Nummer des Panels.")] = 0,
    seconds: Annotated[float, typer.Option(help="Anzeigedauer.")] = 30.0,
    config: ConfigDir = DEFAULT_CONFIG,
) -> None:
    """Zeigt Vollweiß auf einem Panel, um dessen Leistung zu messen (Wert in display.yaml eintragen)."""
    import numpy as np

    from matrixd.layout import build_layout
    from matrixd.outputs import create_output

    cfg = _load(config)
    layout = build_layout(cfg.display)
    if not 0 <= panel < len(layout.panels):
        raise _fail(f"Panel {panel} gibt es nicht (0–{len(layout.panels) - 1})")
    outputs = [create_output(o, cfg.display) for o in cfg.display.outputs if o.type in ("hub75", "simulator")]
    if not outputs:
        raise _fail("In display.yaml ist kein hub75- oder simulator-Output aktiv")
    frame = np.zeros((layout.height, layout.width, 3), dtype=np.uint8)
    rows, cols = layout.panel_slices()[panel]
    frame[rows, cols] = 255
    typer.echo(f"Panel {panel} zeigt {seconds:.0f} s Vollweiß bei 100 % Helligkeit. Jetzt die Leistung messen.")
    try:
        for output in outputs:
            output.start(layout)
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            for output in outputs:
                output.present(frame, 1.0)
            time.sleep(0.05)
    except RuntimeError as exc:
        raise _fail(str(exc)) from exc
    finally:
        for output in outputs:
            output.stop()
    typer.echo("Fertig. Messwert als power.calibration.watts_per_panel_white eintragen.")


# --- Plugins ------------------------------------------------------------------------


@plugin_app.command("list")
def plugin_list(config: ConfigDir = DEFAULT_CONFIG) -> None:
    """Zeigt installierte Plugins und ihre Komponenten."""
    _, _, plugins, _ = _core(config)
    for plugin in plugins.describe():
        flags = [
            f
            for f, on in (
                ("mitgeliefert", plugin["bundled"]),
                ("isoliert", plugin["isolated"]),
                ("deaktiviert", not plugin["enabled"]),
            )
            if on
        ]
        typer.secho(f"{plugin['id']} {plugin['version']}" + (f"  [{', '.join(flags)}]" if flags else ""), bold=True)
        for component in plugin["components"]:
            typer.echo(f"  {component['type']:<11} {component['name'] or ''}  {component['description']}")
    plugins.shutdown()


@plugin_app.command("search")
def plugin_search(query: Annotated[str, typer.Argument()] = "", config: ConfigDir = DEFAULT_CONFIG) -> None:
    """Durchsucht die konfigurierten Quellen."""
    _, _, plugins, _ = _core(config)
    asyncio.run(plugins.store.refresh())
    for name, message in plugins.store.errors.items():
        typer.secho(f"Quelle {name}: {message}", fg=typer.colors.YELLOW, err=True)
    entries = plugins.store.search(query)
    if not entries:
        typer.echo("Nichts gefunden.")
    for entry in entries:
        kind = "Code" if entry.has_code else "Inhalte"
        typer.echo(f"{entry.id:<40} {entry.latest.version:<8} {kind:<8} {entry.description}")


@plugin_app.command("install")
def plugin_install(
    target: Annotated[str, typer.Argument(help="Plugin-ID aus dem Store, .mxp-Datei oder Plugin-Ordner.")],
    yes: Annotated[bool, typer.Option("--yes", "-y", help="Berechtigungen ohne Rückfrage bestätigen.")] = False,
    config: ConfigDir = DEFAULT_CONFIG,
) -> None:
    """Installiert ein Plugin."""
    from matrixd.plugins.installer import InstallError
    from matrixd.plugins.manifest import ManifestError, load_manifest
    from matrixd.plugins.store import StoreError

    _, _, plugins, _ = _core(config)
    path = Path(target)

    def confirm(name: str, permissions: dict) -> None:
        typer.echo(f"{name} enthält Programmcode und verlangt:")
        ha = permissions.get("homeassistant", {})
        typer.echo(f"  Home-Assistant-Entities lesen: {', '.join(ha.get('read', [])) or 'keine'}")
        typer.echo(f"  Netzwerkzugriff: {', '.join(permissions.get('network', [])) or 'keiner'}")
        if not yes and not typer.confirm("Installieren?"):
            raise typer.Exit(1)

    try:
        if path.is_dir():
            manifest = load_manifest(path)
            if manifest.has_code:
                confirm(manifest.plugin.name, manifest.permissions.model_dump())
            manifest = plugins.installer.install_dir(path)
        elif path.is_file():
            typer.echo("Hinweis: Lokale Pakete werden ohne Signaturprüfung installiert.")
            if not yes and not typer.confirm("Fortfahren?"):
                raise typer.Exit(1)
            manifest = plugins.installer.install_package(path)
        else:
            asyncio.run(plugins.store.refresh())
            entry = plugins.store.find(target)
            if entry is None:
                raise _fail(f"'{target}' ist weder Ordner, Paket noch ein Plugin aus dem Store")
            if entry.has_code:
                confirm(entry.name, entry.permissions)
            package, sha256 = asyncio.run(plugins.store.fetch_package(entry))
            manifest = plugins.installer.install_package(package, sha256)
    except (InstallError, StoreError, ManifestError) as exc:
        raise _fail(str(exc)) from exc
    typer.secho(f"{manifest.id} {manifest.plugin.version} installiert.", fg=typer.colors.GREEN)


@plugin_app.command("remove")
def plugin_remove(plugin_id: str, config: ConfigDir = DEFAULT_CONFIG) -> None:
    """Entfernt ein installiertes Plugin."""
    from matrixd.plugins.installer import InstallError

    _, _, plugins, _ = _core(config)
    try:
        plugins.installer.remove(plugin_id)
    except InstallError as exc:
        raise _fail(str(exc)) from exc
    typer.echo(f"{plugin_id} entfernt.")


@plugin_app.command("rollback")
def plugin_rollback(plugin_id: str, config: ConfigDir = DEFAULT_CONFIG) -> None:
    """Schaltet auf die vorherige Version eines Plugins zurück."""
    from matrixd.plugins.installer import InstallError

    _, _, plugins, _ = _core(config)
    try:
        manifest = plugins.installer.rollback(plugin_id)
    except InstallError as exc:
        raise _fail(str(exc)) from exc
    typer.echo(f"{plugin_id} läuft wieder in Version {manifest.plugin.version}.")


def _update_service(config_dir: Path):
    """Update-Dienst für die Kommandozeile (ohne laufenden matrixd-Prozess)."""
    from matrixd.engine.state import StateCache
    from matrixd.layout import build_layout
    from matrixd.plugins import PluginManager
    from matrixd.plugins.updates import UpdateService

    cfg = _load(config_dir)
    layout = build_layout(cfg.display)
    holder: dict = {}

    def rebuild() -> bool:
        entries = holder["manager"].store.entries if "manager" in holder else []
        manager = PluginManager(cfg.plugins, cfg.assets_dir, StateCache())
        manager.discover()
        manager.store.entries = entries
        holder["manager"] = manager
        return True

    rebuild()
    return UpdateService(lambda: holder["manager"], lambda: cfg, rebuild, lambda: (layout.width, layout.height)), holder


@plugin_app.command("outdated")
def plugin_outdated(config: ConfigDir = DEFAULT_CONFIG) -> None:
    """Zeigt Plugins, für die eine neuere Version vorliegt."""
    service, holder = _update_service(config)
    updates = asyncio.run(service.check())
    for name, message in holder["manager"].store.errors.items():
        typer.secho(f"Quelle {name}: {message}", fg=typer.colors.YELLOW, err=True)
    if not updates:
        typer.echo("Alle Plugins sind aktuell.")
    for info in updates:
        notes = []
        if info.new_permissions:
            notes.append("verlangt zusätzliche Berechtigungen")
        if info.failed:
            notes.append("wurde schon einmal zurückgerollt")
        typer.echo(f"{info.id:<40} {info.installed} → {info.latest}" + (f"  ({', '.join(notes)})" if notes else ""))


@plugin_app.command("update")
def plugin_update(
    plugin_id: Annotated[str, typer.Argument(help="Plugin-ID. Ohne Angabe mit --all alle aktualisieren.")] = "",
    all_plugins: Annotated[bool, typer.Option("--all", help="Alle Plugins mit verfügbarem Update.")] = False,
    yes: Annotated[
        bool, typer.Option("--yes", "-y", help="Zusätzliche Berechtigungen ohne Rückfrage bestätigen.")
    ] = False,
    config: ConfigDir = DEFAULT_CONFIG,
) -> None:
    """Aktualisiert Plugins. Besteht eine neue Version den Test nicht, wird zurückgerollt.

    Läuft matrixd als Dienst, übernimmt er die neue Version beim nächsten Neuladen der Konfiguration
    oder Neustart; über die Web-UI geschieht das sofort.
    """
    from matrixd.plugins.updates import PermissionsRequired, UpdateError

    if not plugin_id and not all_plugins:
        raise _fail("Plugin-ID angeben oder --all verwenden")
    service, holder = _update_service(config)
    updates = asyncio.run(service.check())
    targets = [u for u in updates if all_plugins or u.id == plugin_id]
    if not targets:
        typer.echo("Kein Update verfügbar.")
        return
    failed = False
    for info in targets:
        accept = False
        if info.new_permissions:
            typer.echo(f"{info.name} {info.latest} verlangt zusätzlich:")
            for line in info.new_permissions:
                typer.echo(f"  {line}")
            accept = yes or typer.confirm("Trotzdem aktualisieren?")
            if not accept:
                continue
        try:
            result = asyncio.run(service.update(info.id, accept))
        except PermissionsRequired as exc:
            typer.secho(f"{info.id}: {exc}", fg=typer.colors.YELLOW)
            failed = True
            continue
        except UpdateError as exc:
            typer.secho(f"{info.id}: {exc}", fg=typer.colors.RED, err=True)
            failed = True
            continue
        color = typer.colors.GREEN if result.ok else typer.colors.RED
        typer.secho(f"{info.id}: {result.message}", fg=color)
        failed = failed or not result.ok
    holder["manager"].shutdown()
    if failed:
        raise typer.Exit(1)


@plugin_app.command("validate")
def plugin_validate(directory: Path) -> None:
    """Prüft das Manifest eines Plugin-Ordners."""
    from matrixd.plugins.manifest import ManifestError, load_manifest

    try:
        manifest = load_manifest(directory)
    except ManifestError as exc:
        raise _fail(str(exc)) from exc
    if not manifest.api_compatible:
        raise _fail(f"API {manifest.plugin.api} passt nicht zu dieser matrixd-Version")
    typer.secho(f"{manifest.id} {manifest.plugin.version}: Manifest in Ordnung.", fg=typer.colors.GREEN)


@plugin_app.command("pack")
def plugin_pack(directory: Path, out: Annotated[Path, typer.Option(help="Zielordner.")] = Path("dist")) -> None:
    """Baut ein .mxp-Paket und gibt dessen SHA-256 aus."""
    from matrixd.plugins.installer import pack, sha256_file
    from matrixd.plugins.manifest import ManifestError

    try:
        package = pack(directory, out)
    except ManifestError as exc:
        raise _fail(str(exc)) from exc
    typer.echo(f"{package}\nsha256: {sha256_file(package)}")


@plugin_app.command("new")
def plugin_new(
    directory: Path,
    plugin_id: Annotated[str, typer.Option("--id", help="Eindeutige ID, z. B. de.example.mein-plugin.")],
    name: Annotated[str, typer.Option(help="Anzeigename.")] = "Mein Plugin",
) -> None:
    """Legt ein neues Plugin mit einer Beispielszene an."""
    from matrixd.plugins.scaffold import create_plugin

    try:
        create_plugin(directory, plugin_id, name)
    except (FileExistsError, ValueError) as exc:
        raise _fail(str(exc)) from exc
    typer.echo(f"Plugin angelegt in {directory}. Testen: matrixd plugin validate {directory}")


# --- PKI und MQTT -------------------------------------------------------------------


@pki_app.command("init")
def pki_init(
    common_name: Annotated[str, typer.Option("--cn", help="Name im Zertifikat, z. B. matrixd-wohnzimmer.")],
    directory: Annotated[Path, typer.Option("--dir")] = PKI_DIR,
    key_type: Annotated[str, typer.Option(help="ec (P-256) oder rsa (3072 Bit).")] = "ec",
    password: Annotated[str, typer.Option(help="Optionales Passwort für den Schlüssel.")] = "",
) -> None:
    """Erzeugt den privaten Schlüssel auf diesem Gerät und eine Zertifikatsanfrage (CSR)."""
    from matrixd.integrations.pki import PkiError, create_key_and_csr

    try:
        key, csr = create_key_and_csr(directory, common_name, key_type, password or None)
    except (PkiError, OSError) as exc:
        raise _fail(str(exc)) from exc
    typer.echo(f"Schlüssel: {key} (bleibt auf diesem Gerät)\nAnfrage:   {csr}")
    typer.echo(f"Die CSR mit der CA signieren und das Zertifikat als {directory / 'client.crt'} ablegen.")


@pki_app.command("create-ca")
def pki_create_ca(
    directory: Annotated[
        Path, typer.Option("--dir", help="Ordner der CA. Sicher und getrennt vom Display aufbewahren.")
    ],
    common_name: Annotated[str, typer.Option("--cn")] = "matrixd CA",
    days: int = 3650,
    password: Annotated[str, typer.Option(help="Passwort für den CA-Schlüssel (empfohlen).")] = "",
) -> None:
    """Legt eine einfache eigene CA an (ca.key, ca.crt)."""
    from matrixd.integrations.pki import PkiError, create_ca

    try:
        cert = create_ca(directory, common_name, days, password or None)
    except (PkiError, OSError) as exc:
        raise _fail(str(exc)) from exc
    typer.echo(f"CA angelegt: {cert}. Den Schlüssel ca.key geheim halten.")


@pki_app.command("sign")
def pki_sign(
    csr: Path,
    ca_dir: Annotated[Path, typer.Option("--ca", help="Ordner mit ca.key und ca.crt.")],
    out: Annotated[Path, typer.Option(help="Zieldatei für das Zertifikat.")],
    days: int = 365,
    server: Annotated[bool, typer.Option(help="Broker-Zertifikat statt Client-Zertifikat.")] = False,
    san: Annotated[list[str] | None, typer.Option(help="Hostname oder IP des Brokers (mehrfach möglich).")] = None,
    password: Annotated[str, typer.Option(help="Passwort des CA-Schlüssels.")] = "",
) -> None:
    """Signiert eine CSR mit der eigenen CA."""
    from matrixd.integrations.pki import PkiError, sign_csr

    try:
        sign_csr(csr, ca_dir, out, days, server, san, password or None)
    except (PkiError, OSError) as exc:
        raise _fail(str(exc)) from exc
    typer.echo(f"Zertifikat geschrieben: {out} (gültig {days} Tage)")


@pki_app.command("info")
def pki_info(certificate: Annotated[Path, typer.Argument()] = PKI_DIR / "client.crt") -> None:
    """Zeigt Inhaber und Ablaufdatum eines Zertifikats."""
    from matrixd.integrations.tls import certificate_expiry, certificate_subject

    expiry = certificate_expiry(certificate)
    if expiry is None:
        raise _fail(f"{certificate} lässt sich nicht lesen")
    days = (expiry - datetime.now(UTC)).days
    typer.echo(f"Inhaber: {certificate_subject(certificate)}\nGültig bis: {expiry:%d.%m.%Y} (noch {days} Tage)")


@mqtt_app.command("test")
def mqtt_test(config: ConfigDir = DEFAULT_CONFIG) -> None:
    """Prüft Verbindung, Zertifikatskette, Hostname und Zugriffsrechte."""
    import ssl

    import aiomqtt

    from matrixd.integrations.mqtt import test_connection

    cfg = _load(config)
    if cfg.mqtt is None:
        raise _fail("MQTT ist nicht konfiguriert (mqtt.yaml fehlt)")
    try:
        for line in asyncio.run(test_connection(cfg.mqtt)):
            typer.echo(line)
    except TimeoutError as exc:
        raise _fail("Zeitüberschreitung: Broker antwortet nicht oder die ACL erlaubt das Test-Topic nicht") from exc
    except (aiomqtt.MqttError, ssl.SSLError, OSError) as exc:
        raise _fail(f"Verbindung fehlgeschlagen: {exc}") from exc
    typer.secho("MQTT in Ordnung.", fg=typer.colors.GREEN)


if __name__ == "__main__":
    app()
