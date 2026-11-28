"""Plugin-Updates: prüfen, nach Richtlinie einspielen, Healthcheck und automatisches Zurückrollen."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import subprocess
import sys
import time
from collections import deque
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from packaging.specifiers import SpecifierSet
from packaging.version import Version

from pixelwand.config.models import Config
from pixelwand_sdk import API_VERSION, Canvas

from .installer import InstallError
from .manager import ComponentError, LoadedPlugin, PluginManager
from .manifest import CODE_TYPES, Permissions
from .store import StoreError

if TYPE_CHECKING:
    from .store import StoreEntry

log = logging.getLogger(__name__)

IMPORT_CHECK_TIMEOUT = 60.0
WIDGET_CHECK_SIZE = (64, 64)
_IMPORT_CHECK = """
import importlib, json, sys
paths, entries = json.loads(sys.argv[1])
sys.path[:0] = paths
for entry in entries:
    module, _, name = entry.partition(":")
    getattr(importlib.import_module(module), name)
"""


class PermissionsRequired(Exception):
    """Die neue Version verlangt mehr Rechte; der Nutzer muss zustimmen."""

    def __init__(self, added: list[str]) -> None:
        super().__init__("Die neue Version verlangt zusätzliche Berechtigungen: " + "; ".join(added))
        self.added = added


class UpdateError(Exception):
    """Update nicht möglich."""


def permissions_added(old: Permissions, new: Permissions) -> list[str]:
    """Beschreibt Rechte, die ``new`` über ``old`` hinaus verlangt. Leer = keine Erweiterung."""
    added: list[str] = []
    hosts = sorted(set(new.network) - set(old.network))
    if hosts:
        added.append("Netzwerkzugriff auf " + ", ".join(hosts))
    entities = sorted(set(new.homeassistant.read) - set(old.homeassistant.read))
    if entities:
        added.append("Home-Assistant-Entities lesen: " + ", ".join(entities))
    services = sorted(set(new.homeassistant.call_services) - set(old.homeassistant.call_services))
    if services:
        added.append("Home-Assistant-Dienste aufrufen: " + ", ".join(services))
    if new.storage == "plugin" and old.storage != "plugin":
        added.append("eigene Daten speichern")
    return added


@dataclass
class UpdateInfo:
    id: str
    name: str
    installed: str
    latest: str
    has_code: bool
    new_permissions: list[str] = field(default_factory=list)
    failed: bool = False  # diese Version wurde schon einmal zurückgerollt
    automatic: bool = False  # wird nach der eingestellten Richtlinie von selbst eingespielt


@dataclass
class UpdateResult:
    id: str
    ok: bool
    version: str
    previous: str
    rolled_back: bool = False
    message: str = ""


def plugin_references(config: Config, plugin_id: str) -> tuple[list[str], list[tuple[str, dict[str, Any]]]]:
    """Szenen der Konfiguration, die das Plugin direkt nutzen, und alle Widgets des Plugins in Dashboards."""
    prefix = plugin_id + "/"
    scenes = [name for name, scene in config.scenes.items() if str(scene.get("type", "")).startswith(prefix)]
    widgets: list[tuple[str, dict[str, Any]]] = []

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            for key, value in node.items():
                if key == "widgets" and isinstance(value, list):
                    for item in value:
                        if isinstance(item, dict) and str(item.get("type", "")).startswith(prefix):
                            options = {k: v for k, v in item.items() if k not in ("type", "cell", "span")}
                            widgets.append((str(item["type"]), options))
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk(config.scenes)
    return scenes, widgets


def check_imports(manager: PluginManager, plugin: LoadedPlugin) -> str | None:
    """Lädt alle Code-Komponenten in einem eigenen Prozess. Liefert die Fehlermeldung oder ``None``."""
    entries = [c.entry for c in plugin.manifest.components if c.type in CODE_TYPES and c.entry]
    if not entries:
        return None
    paths = [str(plugin.path / "src"), str(manager.installer.deps_dir / plugin.manifest.id)]
    env = {
        "PATH": os.environ.get("PATH", ""),
        "LANG": os.environ.get("LANG", "C.UTF-8"),
        "PYTHONPATH": os.pathsep.join(p for p in sys.path if p),
    }
    try:
        result = subprocess.run(
            [sys.executable, "-c", _IMPORT_CHECK, json.dumps([paths, entries])],
            capture_output=True,
            text=True,
            timeout=IMPORT_CHECK_TIMEOUT,
            env=env,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return "Laden der Komponenten hat zu lange gedauert"
    if result.returncode != 0:
        lines = result.stderr.strip().splitlines()
        return "Komponenten lassen sich nicht laden: " + (lines[-1] if lines else "unbekannter Fehler")
    return None


def health_check(manager: PluginManager, config: Config, plugin_id: str, size: tuple[int, int]) -> str | None:
    """Prüft ein installiertes Plugin: Komponenten laden und jede genutzte Szene/jedes Widget einmal zeichnen."""
    plugin = manager.plugins.get(plugin_id)
    if plugin is None:
        return "Plugin wurde nach der Installation nicht gefunden"
    if plugin.error:
        return plugin.error
    problem = check_imports(manager, plugin)
    if problem:
        return problem
    scenes, widgets = plugin_references(config, plugin_id)
    checks: list[tuple[str, str, str, dict[str, Any], tuple[int, int]]] = []
    for name in scenes:
        options = dict(config.scenes[name])
        checks.append((f"Szene '{name}'", "scene", str(options.pop("type")), options, size))
    for type_name, options in widgets:
        checks.append((f"Widget '{type_name}'", "widget", type_name, options, WIDGET_CHECK_SIZE))
    for label, kind, type_name, options, check_size in checks:
        component = None
        try:
            component = manager.create(kind, type_name, options, check_size)
            canvas = Canvas.new(*check_size)
            if kind == "scene":
                component.on_show()
            component.render(canvas, 0.0, 0.0)
            component.render(canvas, 0.1, 0.1)
            error = getattr(component, "error", None)
            if error:
                return f"{label}: {error}"
        except ComponentError as exc:
            return f"{label}: {exc}"
        except Exception as exc:
            return f"{label}: {type(exc).__name__}: {exc}"
        finally:
            close = getattr(component, "close", None)
            if callable(close):
                close()
    return None


class UpdateService:
    """Hält die Liste verfügbarer Updates aktuell und spielt sie ein.

    ``auto_update``: ``off`` prüft nie, ``notify`` meldet nur, ``minor`` spielt Updates innerhalb
    derselben Hauptversion ein, ``all`` alle. Updates mit zusätzlichen Berechtigungen und Versionen,
    die schon einmal zurückgerollt wurden, werden nie automatisch eingespielt.
    """

    def __init__(
        self,
        get_manager: Callable[[], PluginManager],
        get_config: Callable[[], Config],
        reload: Callable[[], bool],
        get_size: Callable[[], tuple[int, int]],
    ) -> None:
        self._manager = get_manager
        self._config = get_config
        self._reload = reload
        self._size = get_size
        self.available: list[UpdateInfo] = []
        self.last_check: float | None = None
        self.in_progress: set[str] = set()
        self.history: deque[dict[str, Any]] = deque(maxlen=20)
        self._lock = asyncio.Lock()
        self._tasks: set[asyncio.Task[Any]] = set()

    # --- Zustand ------------------------------------------------------------------

    @property
    def _state_file(self) -> Path:
        return self._config().plugins.data_dir / "updates.json"

    def _failed(self) -> dict[str, str]:
        try:
            return dict(json.loads(self._state_file.read_text(encoding="utf-8")).get("failed", {}))
        except (OSError, json.JSONDecodeError):
            return {}

    def _set_failed(self, plugin_id: str, version: str | None) -> None:
        failed = self._failed()
        if version is None:
            failed.pop(plugin_id, None)
        else:
            failed[plugin_id] = version
        self._state_file.parent.mkdir(parents=True, exist_ok=True)
        self._state_file.write_text(json.dumps({"failed": failed}, indent=2), encoding="utf-8")

    # --- Prüfen -------------------------------------------------------------------

    def _automatic(self, installed: str, latest: str, blocked: bool) -> bool:
        policy = self._config().plugins.auto_update
        if blocked or policy in ("off", "notify"):
            return False
        return policy == "all" or Version(latest).major == Version(installed).major

    def compute(self) -> list[UpdateInfo]:
        """Vergleicht installierte Plugins mit dem geladenen Index (ohne Netzwerkzugriff)."""
        manager = self._manager()
        failed = self._failed()
        updates: list[UpdateInfo] = []
        for plugin_id, plugin in manager.plugins.items():
            entry = manager.store.find(plugin_id)
            if plugin.bundled or entry is None:
                continue
            installed = plugin.manifest.plugin.version
            candidates = [
                v
                for v in entry.versions
                if Version(v.version) > Version(installed) and SpecifierSet(v.api).contains(API_VERSION)
            ]
            if not candidates:
                continue
            latest = max(candidates, key=lambda v: Version(v.version)).version
            try:
                added = permissions_added(plugin.manifest.permissions, Permissions.model_validate(entry.permissions))
            except ValueError:
                added = ["unbekannte Berechtigungen im Index"]
            is_failed = failed.get(plugin_id) == latest
            updates.append(
                UpdateInfo(
                    id=plugin_id,
                    name=entry.name,
                    installed=installed,
                    latest=latest,
                    has_code=entry.has_code,
                    new_permissions=added,
                    failed=is_failed,
                    automatic=self._automatic(installed, latest, bool(added) or is_failed),
                )
            )
        self.available = updates
        return updates

    async def check(self) -> list[UpdateInfo]:
        """Lädt die Quellen neu und ermittelt verfügbare Updates."""
        await self._manager().store.refresh()
        self.last_check = time.time()
        return self.compute()

    def find(self, plugin_id: str) -> UpdateInfo | None:
        return next((u for u in self.available if u.id == plugin_id), None)

    def status(self) -> dict[str, Any]:
        return {
            "policy": self._config().plugins.auto_update,
            "last_check": self.last_check,
            "updates": [asdict(u) for u in self.available],
            "in_progress": sorted(self.in_progress),
            "history": list(self.history),
        }

    # --- Einspielen ---------------------------------------------------------------

    async def update(self, plugin_id: str, accept_permissions: bool = False) -> UpdateResult:
        """Spielt die neueste Version ein. Besteht sie den Healthcheck nicht, wird zurückgerollt."""
        async with self._lock:
            self.in_progress.add(plugin_id)
            try:
                result = await self._update(plugin_id, accept_permissions)
            finally:
                self.in_progress.discard(plugin_id)
            self.history.appendleft({"time": time.time(), **asdict(result)})
            self.compute()
            return result

    async def _update(self, plugin_id: str, accept_permissions: bool) -> UpdateResult:
        manager = self._manager()
        plugin = manager.plugins.get(plugin_id)
        entry: StoreEntry | None = manager.store.find(plugin_id)
        if plugin is None or plugin.bundled:
            raise UpdateError(f"Plugin {plugin_id} ist nicht installiert oder gehört zum Lieferumfang")
        if entry is None:
            raise UpdateError(f"Plugin {plugin_id} steht in keinem Index")
        previous = plugin.manifest.plugin.version
        info = self.find(plugin_id) or next((u for u in self.compute() if u.id == plugin_id), None)
        if info is None:
            raise UpdateError(f"Für {plugin_id} gibt es keine neuere, kompatible Version")
        chosen = next(v for v in entry.versions if v.version == info.latest)
        try:
            package, sha256 = await manager.store.fetch_package(entry, chosen)
            manifest = manager.installer.read_package_manifest(package)
            if manifest.id != plugin_id:
                raise UpdateError(f"Das Paket enthält ein anderes Plugin ({manifest.id})")
            if Version(manifest.plugin.version) <= Version(previous):
                raise UpdateError(f"Das Paket enthält keine neuere Version ({manifest.plugin.version})")
            # Maßgeblich sind die Rechte im Paket selbst, nicht die Angaben im Index
            added = permissions_added(plugin.manifest.permissions, manifest.permissions)
            if added and not accept_permissions:
                raise PermissionsRequired(added)
            manager.shutdown()  # laufende Plugin-Prozesse beenden, bevor Dateien ersetzt werden
            await asyncio.to_thread(manager.installer.install_package, package, sha256)
        except (StoreError, InstallError) as exc:
            raise UpdateError(str(exc)) from exc

        version = manifest.plugin.version
        self._reload()
        problem = await asyncio.to_thread(health_check, self._manager(), self._config(), plugin_id, self._size())
        if problem is None:
            self._set_failed(plugin_id, None)
            log.info("Plugin %s von %s auf %s aktualisiert", plugin_id, previous, version)
            return UpdateResult(plugin_id, True, version, previous, message=f"Aktualisiert auf {version}")

        log.error(
            "Plugin %s %s besteht den Healthcheck nicht (%s), rolle zurück auf %s",
            plugin_id,
            version,
            problem,
            previous,
        )
        self._manager().shutdown()
        try:
            self._manager().installer.rollback(plugin_id)
        except InstallError as exc:
            self._reload()
            return UpdateResult(
                plugin_id, False, version, previous, False, f"{problem}. Zurückrollen fehlgeschlagen: {exc}"
            )
        self._set_failed(plugin_id, version)
        self._reload()
        return UpdateResult(plugin_id, False, version, previous, True, f"{problem}. Zurückgerollt auf {previous}.")

    def request(self, plugin_id: str) -> None:
        """Startet ein Update im Hintergrund (für MQTT). Zusätzliche Berechtigungen werden nicht akzeptiert."""

        async def run() -> None:
            try:
                await self.update(plugin_id)
            except (UpdateError, PermissionsRequired) as exc:
                log.warning("Update von %s abgelehnt: %s", plugin_id, exc)
                self.history.appendleft({"time": time.time(), "id": plugin_id, "ok": False, "message": str(exc)})

        task = asyncio.create_task(run())
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def run_automatic(self) -> list[UpdateResult]:
        """Spielt alle Updates ein, die die Richtlinie erlaubt."""
        results = []
        for info in list(self.available):
            if not info.automatic:
                continue
            try:
                results.append(await self.update(info.id))
            except (UpdateError, PermissionsRequired) as exc:
                log.warning("Automatisches Update von %s übersprungen: %s", info.id, exc)
        return results

    async def loop(self) -> None:
        """Prüft regelmäßig auf Updates. Bei ``auto_update: off`` passiert nichts."""
        await asyncio.sleep(5)
        while True:
            plugins = self._config().plugins
            if plugins.auto_update != "off":
                try:
                    await self.check()
                    await self.run_automatic()
                except Exception:
                    log.exception("Update-Prüfung fehlgeschlagen")
            await asyncio.sleep(plugins.update_interval_hours * 3600.0)
