"""Nachrichtenformat zwischen Kern und Plugin-Host: 4 Byte Länge + JSON."""

from __future__ import annotations

import json
import os
import select
import struct
import time
from typing import Any


def write_message(fd: int, message: dict[str, Any]) -> None:
    payload = json.dumps(message).encode("utf-8")
    data = struct.pack("<I", len(payload)) + payload
    while data:
        written = os.write(fd, data)
        data = data[written:]


def _read_exact(fd: int, count: int, deadline: float | None) -> bytes | None:
    chunks = b""
    while len(chunks) < count:
        if deadline is not None:
            remaining = deadline - time.monotonic()
            if remaining <= 0 or not select.select([fd], [], [], remaining)[0]:
                return None
        chunk = os.read(fd, count - len(chunks))
        if not chunk:
            raise EOFError("Gegenstelle hat die Verbindung geschlossen")
        chunks += chunk
    return chunks


def read_message(fd: int, timeout: float | None = None) -> dict[str, Any] | None:
    """Liest eine Nachricht. ``None`` bei Zeitüberschreitung, ``EOFError`` bei geschlossener Verbindung."""
    deadline = None if timeout is None else time.monotonic() + timeout
    header = _read_exact(fd, 4, deadline)
    if header is None:
        return None
    (length,) = struct.unpack("<I", header)
    if length > 16 * 1024 * 1024:
        raise EOFError("Nachricht zu groß")
    # Ist der Kopf da, wird der Rest zu Ende gelesen, damit der Datenstrom synchron bleibt
    body = _read_exact(fd, length, None if deadline is None else time.monotonic() + 2.0)
    if body is None:
        raise EOFError("Unvollständige Nachricht")
    return dict(json.loads(body))
