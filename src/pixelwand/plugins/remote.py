"""Stellvertreter im Kern für Komponenten, die in einem Plugin-Host-Prozess laufen."""

from __future__ import annotations

import contextlib
import logging
import os
import subprocess
import sys
import time
from multiprocessing import shared_memory
from typing import TYPE_CHECKING, Any

import numpy as np

from pixelwand.engine.state import StateCache
from pixelwand_sdk import Canvas, Context, Scene, Widget

from .installer import Installer
from .manifest import Component
from .protocol import read_message, write_message

if TYPE_CHECKING:
    from .manager import LoadedPlugin

log = logging.getLogger(__name__)

START_TIMEOUT = 15.0
FRAME_TIMEOUT = 0.25
MAX_MISSES = 20
RESTART_DELAYS = (1.0, 5.0, 30.0)


class _RemoteMixin:
    """Gemeinsame Logik für entfernte Szenen und Widgets."""

    def __init__(
        self,
        plugin: LoadedPlugin,
        component: Component,
        options: dict[str, Any],
        ctx: Context,
        cache: StateCache,
        installer: Installer,
    ) -> None:
        self.config = options
        self.ctx = ctx
        self._plugin = plugin
        self._component = component
        self._cache = cache
        self._installer = installer
        self._process: subprocess.Popen[bytes] | None = None
        self._shm: shared_memory.SharedMemory | None = None
        self._frame: np.ndarray | None = None
        self._request = 0
        self._misses = 0
        self._restarts = 0
        self._retry_at = 0.0
        self._states_version = -1
        self._done = False
        self.error: str | None = None

    # --- Lebenszyklus -------------------------------------------------------------

    def setup(self) -> None:
        self._start()

    def on_resize(self, width: int, height: int) -> None:
        self.close()
        self.ctx.size = (width, height)
        self._start()

    def _start(self) -> None:
        self.close()
        width, height = self.ctx.size
        self._shm = shared_memory.SharedMemory(create=True, size=max(1, width * height * 3))
        self._frame = np.ndarray((height, width, 3), dtype=np.uint8, buffer=self._shm.buf)
        self._frame[:] = 0
        self.ctx.storage.mkdir(parents=True, exist_ok=True)
        env = {
            "PATH": os.environ.get("PATH", ""),
            "LANG": os.environ.get("LANG", "C.UTF-8"),
            "HOME": str(self.ctx.storage),
            "PYTHONPATH": os.pathsep.join(p for p in sys.path if p),
        }
        self._process = subprocess.Popen(
            [sys.executable, "-m", "pixelwand.plugins.host"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            env=env,
            cwd=self.ctx.storage,
        )
        patterns = self._plugin.manifest.permissions.homeassistant.read
        self._states_version = self._cache.version
        self._send(
            {
                "plugin": self._plugin.manifest.id,
                "entry": self._component.entry,
                "config": self.config,
                "size": [width, height],
                "shm": self._shm.name,
                "paths": [
                    str(self._plugin.path / "src"),
                    str(self._installer.deps_dir / self._plugin.manifest.id),
                ],
                "assets": str(self._plugin.path / "assets"),
                "storage": str(self.ctx.storage),
                "states": self._cache.snapshot(patterns),
            }
        )
        reply = self._receive(0, START_TIMEOUT)
        if reply is None or not reply.get("ok"):
            self.error = (reply or {}).get("error", "Plugin-Host hat nicht geantwortet")
            log.error("Plugin %s startet nicht: %s", self._plugin.manifest.id, self.error)
            self._kill()
        else:
            self.error = None
            self._misses = 0

    def _send(self, message: dict[str, Any]) -> bool:
        if self._process is None or self._process.stdin is None:
            return False
        try:
            write_message(self._process.stdin.fileno(), message)
            return True
        except (BrokenPipeError, OSError):
            self._kill()  # Prozess ist weg: aufräumen, damit ein Neustart geplant wird
            return False

    def _receive(self, request: int, timeout: float) -> dict[str, Any] | None:
        if self._process is None or self._process.stdout is None:
            return None
        deadline = time.monotonic() + timeout
        try:
            while (remaining := deadline - time.monotonic()) > 0:
                reply = read_message(self._process.stdout.fileno(), remaining)
                if reply is None:
                    return None
                if reply.get("id") == request:  # verspätete Antworten älterer Anfragen verwerfen
                    return reply
        except (EOFError, OSError, ValueError):
            self._kill()
        return None

    def _call(self, op: str, timeout: float = FRAME_TIMEOUT, **fields: Any) -> dict[str, Any] | None:
        self._request += 1
        if not self._send({"id": self._request, "op": op, **fields}):
            return None
        return self._receive(self._request, timeout)

    def _kill(self) -> None:
        if self._process is not None:
            with contextlib.suppress(OSError):
                self._process.kill()
            with contextlib.suppress(Exception):
                self._process.wait(timeout=2)
            for stream in (self._process.stdin, self._process.stdout):
                if stream is not None:
                    with contextlib.suppress(OSError):
                        stream.close()
            self._process = None

    def close(self) -> None:
        if self._process is not None:
            self._call("exit", timeout=0.5)
        self._kill()
        self._frame = None
        if self._shm is not None:
            self._shm.close()
            with contextlib.suppress(FileNotFoundError):
                self._shm.unlink()
            self._shm = None

    # --- Rendern ------------------------------------------------------------------

    def on_show(self) -> None:
        self._done = False
        self._call("show")

    def on_hide(self) -> None:
        self._call("hide")

    def done(self) -> bool:
        return self._done or self._process is None

    def _schedule_restart(self) -> None:
        delay = RESTART_DELAYS[min(self._restarts, len(RESTART_DELAYS) - 1)]
        self._restarts += 1
        self._retry_at = time.monotonic() + delay

    def render(self, canvas: Canvas, t: float, dt: float) -> None:
        if self._process is None:
            if self._retry_at == 0.0:
                self._schedule_restart()
            elif time.monotonic() >= self._retry_at:
                self._retry_at = 0.0
                self._start()
            self._placeholder(canvas)
            return
        fields: dict[str, Any] = {"t": t, "dt": dt}
        if self._cache.version != self._states_version:
            self._states_version = self._cache.version
            fields["states"] = self._cache.snapshot(self._plugin.manifest.permissions.homeassistant.read)
        reply = self._call("render", **fields)
        if reply is None:
            self._misses += 1
            if self._misses >= MAX_MISSES or self._process is None:
                self.error = "Plugin antwortet nicht"
                log.error("Plugin %s antwortet nicht und wird neu gestartet", self._plugin.manifest.id)
                self._kill()
        elif not reply.get("ok"):
            self.error = str(reply.get("error"))
            self._misses += 1
        else:
            self._misses = 0
            self._restarts = 0
            self.error = None
            self._done = bool(reply.get("done"))
        if self._frame is not None and self._frame.shape == canvas.pixels.shape:
            canvas.pixels[:] = self._frame
        if self.error and self._misses >= MAX_MISSES:
            self._placeholder(canvas)

    def _placeholder(self, canvas: Canvas) -> None:
        canvas.clear()
        canvas.icon("warning", 2, 2)
        canvas.text(12, 2, self._plugin.manifest.plugin.name[:20], "orange", size=9)


class RemoteScene(_RemoteMixin, Scene):
    pass


class RemoteWidget(_RemoteMixin, Widget):
    pass
