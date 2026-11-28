"""Plugin-Manifest (``plugin.toml``)."""

from __future__ import annotations

import tomllib
from pathlib import Path
from typing import Literal

from packaging.specifiers import InvalidSpecifier, SpecifierSet
from packaging.version import InvalidVersion, Version
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from pixelwand_sdk import API_VERSION

MANIFEST_NAME = "plugin.toml"
CODE_TYPES = {"scene", "widget", "transition", "integration"}


class ManifestError(Exception):
    """Manifest fehlt oder ist ungültig."""


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PluginInfo(_Model):
    id: str = Field(pattern=r"^[a-z0-9]+([.-][a-z0-9]+)*$")
    name: str
    version: str
    api: str = ">=1.0,<2.0"
    description: str = ""
    authors: list[str] = []
    license: str = ""
    homepage: str = ""
    categories: list[str] = []
    min_canvas: tuple[int, int] = (1, 1)
    alias: str | None = None  # nur für mitgelieferte Plugins: kurzer Präfix wie "core"

    @field_validator("version")
    @classmethod
    def _valid_version(cls, value: str) -> str:
        try:
            Version(value)
        except InvalidVersion as exc:
            raise ValueError(f"Ungültige Version: {value}") from exc
        return value

    @field_validator("api")
    @classmethod
    def _valid_api(cls, value: str) -> str:
        try:
            SpecifierSet(value)
        except InvalidSpecifier as exc:
            raise ValueError(f"Ungültige API-Angabe: {value}") from exc
        return value


class PythonInfo(_Model):
    requires: list[str] = []


class HAPermissions(_Model):
    read: list[str] = []
    call_services: list[str] = []


class Permissions(_Model):
    network: list[str] = []
    homeassistant: HAPermissions = HAPermissions()
    storage: Literal["none", "plugin"] = "none"


class Component(_Model):
    type: Literal["scene", "widget", "transition", "integration", "iconpack", "fontpack", "content"]
    id: str | None = Field(None, pattern=r"^[a-z0-9_]+$")
    entry: str | None = None
    path: str | None = None
    description: str = ""

    @model_validator(mode="after")
    def _shape(self) -> Component:
        if self.type in CODE_TYPES:
            if not self.id or not self.entry or ":" not in self.entry:
                raise ValueError(f"Komponente vom Typ '{self.type}' braucht 'id' und 'entry' (modul:Klasse)")
        elif not self.path:
            raise ValueError(f"Komponente vom Typ '{self.type}' braucht 'path'")
        if self.path and (Path(self.path).is_absolute() or ".." in Path(self.path).parts):
            raise ValueError("'path' muss relativ sein und im Plugin liegen")
        return self


class PluginManifest(_Model):
    plugin: PluginInfo
    python: PythonInfo = PythonInfo()
    permissions: Permissions = Permissions()
    components: list[Component] = []

    @property
    def id(self) -> str:
        return self.plugin.id

    @property
    def has_code(self) -> bool:
        return any(c.type in CODE_TYPES for c in self.components)

    @property
    def api_compatible(self) -> bool:
        return SpecifierSet(self.plugin.api).contains(API_VERSION)

    def component_name(self, component: Component, bundled: bool) -> str:
        """Name, unter dem die Komponente in der Konfiguration angesprochen wird."""
        if bundled and self.plugin.alias:
            return f"{self.plugin.alias}.{component.id}"
        return f"{self.plugin.id}/{component.id}"


def load_manifest(plugin_dir: Path) -> PluginManifest:
    path = plugin_dir / MANIFEST_NAME
    if not path.is_file():
        raise ManifestError(f"{MANIFEST_NAME} fehlt in {plugin_dir}")
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
        return PluginManifest.model_validate(data)
    except tomllib.TOMLDecodeError as exc:
        raise ManifestError(f"{path}: {exc}") from exc
    except ValidationError as exc:
        lines = [f"  {'.'.join(str(p) for p in err['loc'])}: {err['msg']}" for err in exc.errors()]
        raise ManifestError(f"{path} ungültig:\n" + "\n".join(lines)) from exc
