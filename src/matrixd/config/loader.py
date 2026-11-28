"""Lädt die YAML-Konfiguration aus einem Ordner und validiert sie."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml
from pydantic import ValidationError

from .models import Config

SECRETS_FILE = "secrets.yaml"


class ConfigError(Exception):
    """Konfiguration ist fehlerhaft."""


class _Secret:
    def __init__(self, name: str) -> None:
        self.name = name


class _Loader(yaml.SafeLoader):
    pass


def _secret_constructor(loader: yaml.Loader, node: yaml.Node) -> _Secret:
    return _Secret(str(loader.construct_scalar(node)))  # type: ignore[arg-type]


_Loader.add_constructor("!secret", _secret_constructor)


def _resolve(value: Any, secrets: dict[str, Any], source: str) -> Any:
    if isinstance(value, _Secret):
        if value.name not in secrets:
            raise ConfigError(f"{source}: Secret '{value.name}' fehlt in {SECRETS_FILE}")
        return secrets[value.name]
    if isinstance(value, dict):
        return {k: _resolve(v, secrets, source) for k, v in value.items()}
    if isinstance(value, list):
        return [_resolve(v, secrets, source) for v in value]
    return value


def _read(path: Path) -> dict[str, Any]:
    try:
        data = yaml.load(path.read_text(encoding="utf-8"), Loader=_Loader)
    except yaml.YAMLError as exc:
        raise ConfigError(f"{path.name}: {exc}") from exc
    if data is None:
        return {}
    if not isinstance(data, dict):
        raise ConfigError(f"{path.name}: oberste Ebene muss ein Mapping sein")
    return data


def load_raw(config_dir: Path) -> dict[str, Any]:
    """Führt alle YAML-Dateien des Ordners zu einem Mapping zusammen."""
    if not config_dir.is_dir():
        raise ConfigError(f"Konfigurationsordner nicht gefunden: {config_dir}")
    secrets_path = config_dir / SECRETS_FILE
    secrets = _read(secrets_path) if secrets_path.exists() else {}
    merged: dict[str, Any] = {}
    origin: dict[str, str] = {}
    for path in sorted(config_dir.glob("*.yaml")):
        if path.name == SECRETS_FILE or path.name.endswith(".example.yaml"):
            continue
        for key, value in _read(path).items():
            if key in merged:
                raise ConfigError(f"Schlüssel '{key}' steht in {origin[key]} und {path.name}")
            merged[key] = _resolve(value, secrets, path.name)
            origin[key] = path.name
    return merged


def _resolve_paths(config: Config, base: Path) -> None:
    def absolute(p: Path) -> Path:
        return p if p.is_absolute() else (base / p).resolve()

    config.assets_dir = absolute(config.assets_dir)
    config.plugins.data_dir = absolute(config.plugins.data_dir)
    config.plugins.dirs = [absolute(p) for p in config.plugins.dirs]
    for source in config.plugins.sources:
        if source.path is not None:
            source.path = absolute(source.path)


def load_config(config_dir: Path) -> Config:
    """Lädt und validiert die Konfiguration. Relative Pfade gelten ab dem Projektordner (über ``config/``)."""
    raw = load_raw(config_dir)
    display_keys = ("hardware", "panel_type", "panels", "layout", "power", "outputs", "fps")
    if "display" not in raw:
        raw["display"] = {k: raw.pop(k) for k in display_keys if k in raw}
    try:
        config = Config.model_validate(raw)
    except ValidationError as exc:
        lines = [f"  {'.'.join(str(p) for p in err['loc'])}: {err['msg']}" for err in exc.errors()]
        raise ConfigError("Konfiguration ungültig:\n" + "\n".join(lines)) from exc
    _resolve_paths(config, config_dir.resolve().parent)
    return config
