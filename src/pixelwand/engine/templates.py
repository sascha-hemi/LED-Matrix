"""Jinja-Templates mit Home-Assistant-ähnlichen Funktionen (sandboxed)."""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import datetime
from fnmatch import fnmatchcase
from functools import lru_cache
from typing import Any

from jinja2 import TemplateError
from jinja2.sandbox import SandboxedEnvironment

from .state import StateCache

log = logging.getLogger(__name__)

_TRUE = {"true", "1", "yes", "on", "home"}

StateGetter = Callable[[str], dict[str, Any] | None]


def _to_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _to_int(value: Any, default: int = 0) -> int:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return default


class TemplateEngine:
    """Rendert Templates gegen eine Zustandsquelle. ``{{ states('sensor.x') | float > 5 }}``"""

    def __init__(self, getter: StateGetter) -> None:
        self._get = getter
        self._env = SandboxedEnvironment(autoescape=False)
        self._env.globals.update(
            states=self._states,
            state_attr=self._state_attr,
            is_state=self._is_state,
            now=datetime.now,
        )
        self._env.filters["float"] = _to_float
        self._env.filters["int"] = _to_int
        self._compile = lru_cache(maxsize=256)(self._env.from_string)

    def _states(self, entity_id: str, default: str = "unknown") -> str:
        entry = self._get(entity_id)
        return default if entry is None else str(entry.get("state", default))

    def _state_attr(self, entity_id: str, name: str, default: Any = None) -> Any:
        entry = self._get(entity_id)
        return default if entry is None else entry.get("attributes", {}).get(name, default)

    def _is_state(self, entity_id: str, value: str) -> bool:
        return self._states(entity_id) == str(value)

    def render(self, template: str, **variables: Any) -> str:
        """Rendert ein Template. Fehler führen zu einem leeren Ergebnis und einer Log-Meldung."""
        if "{{" not in template and "{%" not in template:
            return template
        try:
            return str(self._compile(template).render(**variables)).strip()
        except TemplateError as exc:
            log.warning("Template-Fehler in %r: %s", template, exc)
            return ""
        except Exception as exc:  # Sandbox-Verstöße u. Ä.
            log.warning("Template abgelehnt %r: %s", template, exc)
            return ""

    def truthy(self, template: str | None, **variables: Any) -> bool:
        """``None`` gilt als wahr (keine Bedingung)."""
        if template is None:
            return True
        return self.render(template, **variables).lower() in _TRUE


class HAAccess:
    """Implementiert ``pixelwand_sdk.HAView`` über dem Zustandsspeicher, optional mit Leserechten."""

    def __init__(self, cache: StateCache, patterns: list[str] | None = None) -> None:
        self._cache = cache
        self._patterns = patterns
        self._templates = TemplateEngine(self._lookup)

    def _allowed(self, entity_id: str) -> bool:
        return self._patterns is None or any(fnmatchcase(entity_id, p) for p in self._patterns)

    def _lookup(self, entity_id: str) -> dict[str, Any] | None:
        if not self._allowed(entity_id):
            return None
        entry = self._cache.get(entity_id)
        return None if entry is None else {"state": entry.state, "attributes": entry.attributes}

    def state(self, entity_id: str, default: str | None = None) -> str | None:
        entry = self._lookup(entity_id)
        return default if entry is None else entry["state"]

    def attr(self, entity_id: str, name: str, default: Any = None) -> Any:
        entry = self._lookup(entity_id)
        return default if entry is None else entry["attributes"].get(name, default)

    def number(self, entity_id: str, default: float = 0.0) -> float:
        return _to_float(self.state(entity_id), default)

    def history(self, entity_id: str, hours: float = 12.0) -> list[tuple[float, float]]:
        return self._cache.history(entity_id, hours) if self._allowed(entity_id) else []

    def render(self, template: str) -> str:
        return self._templates.render(template)

    def truthy(self, template: str | None, **variables: Any) -> bool:
        return self._templates.truthy(template, **variables)

    def render_with(self, template: str, **variables: Any) -> str:
        return self._templates.render(template, **variables)
