"""Plugin-Store: liest Indizes aus mehreren Quellen und lädt Pakete herunter."""

from __future__ import annotations

import json
import logging
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from pixelwand.config.models import PluginSource

from .installer import InstallError, pack, sha256_file
from .manifest import MANIFEST_NAME, ManifestError, load_manifest
from .signing import SignatureError, verify_minisign

log = logging.getLogger(__name__)

HTTP_TIMEOUT_SECONDS = 60  # aiohttp und ssl werden erst beim Download geladen: der Simulator im Browser kommt ohne aus


class StoreError(Exception):
    """Index oder Paket konnte nicht geladen werden."""


@dataclass
class StoreVersion:
    version: str
    api: str = ">=1.0,<2.0"
    url: str | None = None
    sha256: str | None = None
    path: Path | None = None  # lokale Quelle


@dataclass
class StoreEntry:
    id: str
    name: str
    source: str
    description: str = ""
    categories: list[str] = field(default_factory=list)
    authors: list[str] = field(default_factory=list)
    preview: str | None = None
    has_code: bool = False
    permissions: dict[str, Any] = field(default_factory=dict)
    versions: list[StoreVersion] = field(default_factory=list)

    @property
    def latest(self) -> StoreVersion:
        from packaging.version import Version

        return max(self.versions, key=lambda v: Version(v.version))

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "source": self.source,
            "description": self.description,
            "categories": self.categories,
            "authors": self.authors,
            "preview": self.preview,
            "has_code": self.has_code,
            "permissions": self.permissions,
            "latest": self.latest.version if self.versions else None,
        }


def _entries_from_index(data: dict[str, Any], source: str) -> list[StoreEntry]:
    entries = []
    for item in data.get("plugins", []):
        versions = [
            StoreVersion(
                version=str(v["version"]),
                api=v.get("api", ">=1.0,<2.0"),
                url=v.get("url"),
                sha256=v.get("sha256"),
            )
            for v in item.get("versions", [])
        ]
        if not versions:
            continue
        entries.append(
            StoreEntry(
                id=item["id"],
                name=item.get("name", item["id"]),
                source=source,
                description=item.get("description", ""),
                categories=list(item.get("categories", [])),
                authors=list(item.get("authors", [])),
                preview=item.get("preview"),
                has_code=bool(item.get("has_code", False)),
                permissions=dict(item.get("permissions", {})),
                versions=versions,
            )
        )
    return entries


def _entries_from_dir(path: Path, source: str) -> list[StoreEntry]:
    entries = []
    for child in sorted(path.iterdir()) if path.is_dir() else []:
        if not (child / MANIFEST_NAME).is_file():
            continue
        try:
            manifest = load_manifest(child)
        except ManifestError as exc:
            log.warning("Quelle %s: %s", source, exc)
            continue
        entries.append(
            StoreEntry(
                id=manifest.id,
                name=manifest.plugin.name,
                source=source,
                description=manifest.plugin.description,
                categories=manifest.plugin.categories,
                authors=manifest.plugin.authors,
                has_code=manifest.has_code,
                permissions=manifest.permissions.model_dump(),
                versions=[StoreVersion(version=manifest.plugin.version, api=manifest.plugin.api, path=child)],
            )
        )
    return entries


class Store:
    def __init__(self, sources: list[PluginSource], cache_dir: Path) -> None:
        self._sources = sources
        self._cache_dir = cache_dir
        self.entries: list[StoreEntry] = []
        self.errors: dict[str, str] = {}

    async def refresh(self) -> None:
        """Lädt alle Quellen neu. Fehler einzelner Quellen werden gesammelt, nicht geworfen."""
        entries: list[StoreEntry] = []
        self.errors = {}
        for source in self._sources:
            try:
                if source.path is not None:
                    index = source.path / "index.json"
                    if index.is_file():
                        entries += _entries_from_index(json.loads(index.read_text(encoding="utf-8")), source.name)
                    else:
                        entries += _entries_from_dir(source.path, source.name)
                elif source.url is not None:
                    entries += _entries_from_index(await self._fetch_index(source), source.name)
            except (StoreError, SignatureError, json.JSONDecodeError, KeyError, OSError) as exc:
                self.errors[source.name] = str(exc)
                log.warning("Plugin-Quelle %s nicht verfügbar: %s", source.name, exc)
        self.entries = entries

    async def _fetch_index(self, source: PluginSource) -> dict[str, Any]:
        assert source.url is not None
        if not source.url.startswith("https://"):
            raise StoreError("Index-URLs müssen https:// verwenden")
        if not source.key:
            raise StoreError("Für entfernte Quellen ist ein Signaturschlüssel ('key') Pflicht")
        import ssl

        import aiohttp

        context = ssl.create_default_context()
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=HTTP_TIMEOUT_SECONDS)) as session:
            try:
                async with session.get(source.url, ssl=context) as response:
                    response.raise_for_status()
                    data = await response.read()
                async with session.get(source.url + ".minisig", ssl=context) as response:
                    response.raise_for_status()
                    signature = await response.text()
            except aiohttp.ClientError as exc:
                raise StoreError(f"Download fehlgeschlagen: {exc}") from exc
        verify_minisign(data, signature, source.key)
        return dict(json.loads(data))

    def search(self, query: str = "") -> list[StoreEntry]:
        needle = query.lower().strip()
        if not needle:
            return list(self.entries)
        return [
            e
            for e in self.entries
            if needle in e.id.lower()
            or needle in e.name.lower()
            or needle in e.description.lower()
            or any(needle in c.lower() for c in e.categories)
        ]

    def find(self, plugin_id: str) -> StoreEntry | None:
        return next((e for e in self.entries if e.id == plugin_id), None)

    async def fetch_package(self, entry: StoreEntry, version: StoreVersion | None = None) -> tuple[Path, str | None]:
        """Liefert den Pfad zu einem ``.mxp``-Paket und den erwarteten Hash."""
        chosen = version or entry.latest
        self._cache_dir.mkdir(parents=True, exist_ok=True)
        if chosen.path is not None:
            return pack(chosen.path, Path(tempfile.mkdtemp(prefix="pixelwand-pack-"))), None
        if not chosen.url or not chosen.sha256:
            raise StoreError("Indexeintrag ohne URL oder SHA-256")
        if not chosen.url.startswith("https://"):
            raise StoreError("Paket-URLs müssen https:// verwenden")
        import ssl

        import aiohttp

        target = self._cache_dir / f"{entry.id}-{chosen.version}.mxp"
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=HTTP_TIMEOUT_SECONDS)) as session:
            try:
                async with session.get(chosen.url, ssl=ssl.create_default_context()) as response:
                    response.raise_for_status()
                    target.write_bytes(await response.read())
            except aiohttp.ClientError as exc:
                raise StoreError(f"Download fehlgeschlagen: {exc}") from exc
        if sha256_file(target) != chosen.sha256.lower():
            target.unlink(missing_ok=True)
            raise InstallError("SHA-256 des Pakets stimmt nicht mit dem Index überein")
        return target, chosen.sha256
