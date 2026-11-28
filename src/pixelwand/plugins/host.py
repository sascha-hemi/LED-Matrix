"""Plugin-Host: führt genau eine Komponente eines Plugins in einem eigenen Prozess aus.

Start: ``python -m pixelwand.plugins.host``. Steuerung über stdin/stdout (siehe ``protocol``),
Bilddaten über Shared Memory. Der Host hat keinen direkten Zugriff auf Home Assistant;
er bekommt nur die Zustände, die das Manifest erlaubt.
"""

from __future__ import annotations

import importlib
import logging
import os
import sys
from multiprocessing import shared_memory
from pathlib import Path
from typing import Any

import numpy as np

from pixelwand.engine.templates import TemplateEngine
from pixelwand_sdk import Canvas, Context

from .protocol import read_message, write_message


class _LocalHA:
    """HAView über den vom Kern gelieferten Zuständen."""

    def __init__(self) -> None:
        self.states: dict[str, dict[str, Any]] = {}
        self._templates = TemplateEngine(self.states.get)

    def state(self, entity_id: str, default: str | None = None) -> str | None:
        entry = self.states.get(entity_id)
        return default if entry is None else str(entry.get("state"))

    def attr(self, entity_id: str, name: str, default: Any = None) -> Any:
        entry = self.states.get(entity_id)
        return default if entry is None else entry.get("attributes", {}).get(name, default)

    def number(self, entity_id: str, default: float = 0.0) -> float:
        try:
            return float(self.state(entity_id) or "")
        except ValueError:
            return default

    def history(self, entity_id: str, hours: float = 12.0) -> list[tuple[float, float]]:
        return []

    def render(self, template: str) -> str:
        return self._templates.render(template)


def _attach(name: str) -> shared_memory.SharedMemory:
    if sys.version_info >= (3, 13):
        return shared_memory.SharedMemory(name=name, track=False)
    shm = shared_memory.SharedMemory(name=name)  # pragma: no cover - ältere Python-Versionen
    from multiprocessing import resource_tracker  # pragma: no cover

    resource_tracker.unregister(shm._name, "shared_memory")  # type: ignore[attr-defined]  # pragma: no cover
    return shm  # pragma: no cover


def main() -> int:
    # Protokoll läuft über die originalen Deskriptoren; print() des Plugins landet auf stderr
    fd_in = os.dup(0)
    fd_out = os.dup(1)
    os.dup2(2, 1)
    sys.stdout = sys.stderr
    logging.basicConfig(level=logging.INFO, format="%(name)s: %(message)s")

    init = read_message(fd_in)
    assert init is not None
    shm = None
    try:
        for path in init.get("paths", []):
            if Path(path).is_dir():
                sys.path.insert(0, path)
        module_name, _, class_name = init["entry"].partition(":")
        cls = getattr(importlib.import_module(module_name), class_name)
        width, height = init["size"]
        shm = _attach(init["shm"])
        pixels: np.ndarray = np.ndarray((height, width, 3), dtype=np.uint8, buffer=shm.buf)
        ha = _LocalHA()
        ha.states.update(init.get("states", {}))
        storage = Path(init["storage"])
        ctx = Context(
            size=(width, height),
            ha=ha,
            assets=Path(init["assets"]),
            storage=storage,
            log=logging.getLogger(init["plugin"]),
        )
        component = cls(cls.Config.model_validate(init["config"]), ctx)
        component.setup()
        canvas = Canvas(pixels)
    except Exception as exc:
        write_message(fd_out, {"id": 0, "ok": False, "error": f"{type(exc).__name__}: {exc}"})
        return 1
    write_message(fd_out, {"id": 0, "ok": True})

    try:
        while True:
            message = read_message(fd_in)
            if message is None:
                continue
            op = message.get("op")
            reply: dict[str, Any] = {"id": message.get("id"), "ok": True}
            try:
                if op == "render":
                    if "states" in message:
                        ha.states.clear()
                        ha.states.update(message["states"])
                    component.render(canvas, float(message["t"]), float(message["dt"]))
                    done = getattr(component, "done", None)
                    reply["done"] = bool(done()) if callable(done) else False
                elif op == "show":
                    getattr(component, "on_show", lambda: None)()
                elif op == "hide":
                    getattr(component, "on_hide", lambda: None)()
                elif op == "exit":
                    write_message(fd_out, reply)
                    return 0
            except Exception as exc:
                reply = {"id": message.get("id"), "ok": False, "error": f"{type(exc).__name__}: {exc}"}
            write_message(fd_out, reply)
    except (EOFError, BrokenPipeError):
        return 0
    finally:
        del canvas, pixels
        if shm is not None:
            shm.close()


if __name__ == "__main__":
    raise SystemExit(main())
