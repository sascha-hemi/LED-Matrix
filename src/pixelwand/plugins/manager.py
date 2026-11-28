"""Plugin-Manager: findet Plugins, löst Komponenten auf und erzeugt Instanzen."""

from __future__ import annotations

import importlib
import json
import logging
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image
from pydantic import ValidationError

import pixelwand
from pixelwand.config.models import PluginsConfig
from pixelwand.engine.state import StateCache
from pixelwand.engine.templates import HAAccess
from pixelwand_sdk import Context, Scene, Transition, Widget
from pixelwand_sdk.fonts import add_font_dir
from pixelwand_sdk.icons import ICONS

from .installer import Installer
from .manifest import CODE_TYPES, Component, ManifestError, PluginManifest, load_manifest
from .store import Store

log = logging.getLogger(__name__)


class ComponentError(Exception):
    """Komponente fehlt oder ihre Konfiguration ist ungültig."""


@dataclass
class LoadedPlugin:
    manifest: PluginManifest
    path: Path
    bundled: bool
    enabled: bool = True
    error: str | None = None

    @property
    def isolated_by_default(self) -> bool:
        return not self.bundled and self.manifest.has_code


@dataclass
class ComponentRef:
    plugin: LoadedPlugin
    component: Component


def bundled_plugins_dir() -> Path:
    packaged = Path(pixelwand.__file__).parent / "_bundled"
    if packaged.is_dir():
        return packaged
    return Path(pixelwand.__file__).resolve().parents[2] / "plugins"


class PluginManager:
    def __init__(self, config: PluginsConfig, user_assets: Path, cache: StateCache) -> None:
        self._config = config
        self._user_assets = user_assets
        self._cache = cache
        self.installer = Installer(config.data_dir)
        self.store = Store(config.sources, config.data_dir / "cache")
        self.plugins: dict[str, LoadedPlugin] = {}
        self._components: dict[tuple[str, str], ComponentRef] = {}
        self._content_dirs: dict[str, list[Path]] = {}
        self._remotes: list[Any] = []
        self._state_file = config.data_dir / "plugins-state.json"
        add_font_dir(user_assets / "fonts")

    # --- Erkennung --------------------------------------------------------------

    def _disabled(self) -> set[str]:
        try:
            return set(json.loads(self._state_file.read_text(encoding="utf-8")).get("disabled", []))
        except (OSError, json.JSONDecodeError):
            return set()

    def set_enabled(self, plugin_id: str, enabled: bool) -> None:
        if plugin_id not in self.plugins:
            raise ComponentError(f"Plugin {plugin_id} ist nicht installiert")
        if self.plugins[plugin_id].bundled and not enabled:
            raise ComponentError("Mitgelieferte Plugins lassen sich nicht deaktivieren")
        disabled = self._disabled()
        disabled.discard(plugin_id) if enabled else disabled.add(plugin_id)
        self._state_file.parent.mkdir(parents=True, exist_ok=True)
        self._state_file.write_text(json.dumps({"disabled": sorted(disabled)}), encoding="utf-8")
        self.discover()

    def discover(self) -> None:
        """Liest alle Plugin-Ordner neu ein."""
        self.shutdown()
        self._forget_installed_modules()
        self.plugins = {}
        self._components = {}
        self._content_dirs = {}
        disabled = self._disabled()
        candidates: list[tuple[Path, bool]] = []
        bundled = bundled_plugins_dir()
        if bundled.is_dir():
            candidates += [(p, True) for p in sorted(bundled.iterdir()) if p.is_dir()]
        for directory in self._config.dirs:
            if directory.is_dir():
                candidates += [(p, False) for p in sorted(directory.iterdir()) if p.is_dir()]
        candidates += [(path, False) for path in self.installer.installed().values()]

        for path, is_bundled in candidates:
            try:
                manifest = load_manifest(path)
            except ManifestError as exc:
                log.warning("Plugin in %s übersprungen: %s", path, exc)
                continue
            plugin = LoadedPlugin(manifest=manifest, path=path, bundled=is_bundled)
            if manifest.id in self.plugins:
                log.warning("Plugin %s ist mehrfach vorhanden, %s wird ignoriert", manifest.id, path)
                continue
            plugin.enabled = manifest.id not in disabled
            if not manifest.api_compatible:
                plugin.enabled = False
                plugin.error = f"Benötigt Plugin-API {manifest.plugin.api}"
            self.plugins[manifest.id] = plugin
            if plugin.enabled:
                self._register(plugin)
        log.info("%d Plugins geladen, %d Komponenten", len(self.plugins), len(self._components))

    def _forget_installed_modules(self) -> None:
        """Entfernt Module und Suchpfade installierter Plugins, damit Updates frisch geladen werden."""
        roots = [str(self.installer.plugins_dir.resolve()), str(self.installer.deps_dir.resolve())]
        sys.path[:] = [p for p in sys.path if not any(str(Path(p).resolve()).startswith(r) for r in roots if p)]
        for name, module in list(sys.modules.items()):
            origin = getattr(module, "__file__", None)
            if origin and any(str(Path(origin).resolve()).startswith(r) for r in roots):
                del sys.modules[name]

    def _register(self, plugin: LoadedPlugin) -> None:
        for component in plugin.manifest.components:
            if component.type in CODE_TYPES:
                name = plugin.manifest.component_name(component, plugin.bundled)
                self._components[(component.type, name)] = ComponentRef(plugin, component)
                continue
            directory = plugin.path / (component.path or "")
            if not directory.is_dir():
                continue
            if component.type == "fontpack":
                add_font_dir(directory)
            elif component.type == "iconpack":
                for image in sorted(directory.glob("*.png")):
                    ICONS.setdefault(image.stem, np.asarray(Image.open(image).convert("RGBA")))
            elif component.type == "content":
                self._content_dirs.setdefault(plugin.manifest.id, []).append(directory)

    # --- Auskunft ---------------------------------------------------------------

    def component_names(self, kind: str) -> list[str]:
        return sorted(name for (k, name) in self._components if k == kind)

    def describe(self) -> list[dict[str, Any]]:
        result = []
        for plugin in self.plugins.values():
            info = plugin.manifest.plugin
            result.append(
                {
                    "id": info.id,
                    "name": info.name,
                    "version": info.version,
                    "description": info.description,
                    "bundled": plugin.bundled,
                    "enabled": plugin.enabled,
                    "error": plugin.error,
                    "isolated": plugin.isolated_by_default and self._config.isolate,
                    "permissions": plugin.manifest.permissions.model_dump(),
                    "components": [
                        {
                            "type": c.type,
                            "name": plugin.manifest.component_name(c, plugin.bundled) if c.id else None,
                            "description": c.description,
                        }
                        for c in plugin.manifest.components
                    ],
                }
            )
        return result

    def find_asset(self, reference: str) -> Path | None:
        """``datei`` sucht in den Benutzer-Assets, ``<plugin-id>:<datei>`` in den Inhalten eines Plugins."""
        if ":" in reference:
            plugin_id, _, name = reference.partition(":")
            roots = self._content_dirs.get(plugin_id, [])
        else:
            name, roots = reference, [self._user_assets]
        for root in roots:
            candidate = (root / name).resolve()
            if candidate.is_file() and root.resolve() in candidate.parents:
                return candidate
        return None

    def config_schema(self, kind: str, type_name: str) -> dict[str, Any] | None:
        ref = self._components.get((kind, type_name))
        if ref is None or self._isolated(ref.plugin):
            return None
        return dict(self._load_class(ref).Config.model_json_schema())

    # --- Instanzen --------------------------------------------------------------

    def _isolated(self, plugin: LoadedPlugin) -> bool:
        return plugin.isolated_by_default and self._config.isolate

    def _load_class(self, ref: ComponentRef) -> Any:
        source = ref.plugin.path / "src"
        for path in (source, self.installer.deps_dir / ref.plugin.manifest.id):
            if path.is_dir() and str(path) not in sys.path:
                sys.path.insert(0, str(path))
        module_name, _, class_name = (ref.component.entry or "").partition(":")
        try:
            module = importlib.import_module(module_name)
            origin = getattr(module, "__file__", None)
            if source.is_dir() and origin and not str(Path(origin).resolve()).startswith(str(source.resolve())):
                # Gleichnamiges Modul aus einem anderen Plugin oder einer alten Version: neu aus diesem Plugin laden
                top = module_name.split(".")[0]
                for name in [n for n in sys.modules if n == top or n.startswith(top + ".")]:
                    del sys.modules[name]
                if str(source) in sys.path:
                    sys.path.remove(str(source))
                sys.path.insert(0, str(source))
                importlib.invalidate_caches()
                module = importlib.import_module(module_name)
            return getattr(module, class_name)
        except (ImportError, AttributeError) as exc:
            raise ComponentError(
                f"{ref.plugin.manifest.id}: {ref.component.entry} lässt sich nicht laden: {exc}"
            ) from exc

    def _context(self, plugin: LoadedPlugin, size: tuple[int, int]) -> Context:
        patterns = None if plugin.bundled else plugin.manifest.permissions.homeassistant.read
        storage = self._config.data_dir / "data" / plugin.manifest.id
        return Context(
            size=size,
            ha=HAAccess(self._cache, patterns),
            assets=plugin.path / "assets",
            storage=storage,
            log=logging.getLogger(f"pixelwand.plugin.{plugin.manifest.id}"),
            create_widget=lambda type_name, options, widget_size: self.create(
                "widget", type_name, options, widget_size
            ),
            find_asset=self.find_asset,
        )

    def create(self, kind: str, type_name: str, options: dict[str, Any], size: tuple[int, int]) -> Any:
        """Erzeugt eine Szene, ein Widget oder einen Übergang und ruft ``setup`` auf."""
        ref = self._components.get((kind, type_name))
        if ref is None:
            known = ", ".join(self.component_names(kind)) or "keine"
            raise ComponentError(f"Unbekannte Komponente '{type_name}' ({kind}). Verfügbar: {known}")
        min_w, min_h = ref.plugin.manifest.plugin.min_canvas
        if kind == "scene" and (size[0] < min_w or size[1] < min_h):
            raise ComponentError(f"'{type_name}' braucht mindestens {min_w}×{min_h} Pixel")

        if self._isolated(ref.plugin):
            if kind == "transition":
                raise ComponentError("Übergänge aus isolierten Plugins werden nicht unterstützt")
            from .remote import RemoteScene, RemoteWidget

            cls = RemoteScene if kind == "scene" else RemoteWidget
            remote = cls(
                ref.plugin,
                ref.component,
                options,
                self._context(ref.plugin, size),
                self._cache,
                self.installer,
            )
            self._remotes.append(remote)
            remote.setup()
            return remote

        cls = self._load_class(ref)
        expected = {"scene": Scene, "widget": Widget, "transition": Transition}.get(kind)
        if expected is not None and not issubclass(cls, expected):
            raise ComponentError(f"{ref.component.entry} ist keine {expected.__name__}-Klasse")
        try:
            config = cls.Config.model_validate(options)
        except ValidationError as exc:
            lines = "; ".join(f"{'.'.join(str(p) for p in e['loc'])}: {e['msg']}" for e in exc.errors())
            raise ComponentError(f"Konfiguration für '{type_name}' ungültig: {lines}") from exc
        instance = cls(config, self._context(ref.plugin, size))
        try:
            instance.setup()
        except Exception as exc:
            raise ComponentError(f"'{type_name}' ließ sich nicht starten: {exc}") from exc
        return instance

    def shutdown(self) -> None:
        for remote in self._remotes:
            remote.close()
        self._remotes = []
