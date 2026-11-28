"""Installieren, Aktualisieren und Entfernen von Plugins (``.mxp``-Pakete oder Ordner)."""

from __future__ import annotations

import hashlib
import logging
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

from .manifest import MANIFEST_NAME, ManifestError, PluginManifest, load_manifest

log = logging.getLogger(__name__)

MAX_PACKAGE_BYTES = 200 * 1024 * 1024
KEEP_VERSIONS = 2


class InstallError(Exception):
    """Installation fehlgeschlagen."""


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fp:
        for chunk in iter(lambda: fp.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def pack(plugin_dir: Path, out_dir: Path) -> Path:
    """Baut aus einem Plugin-Ordner ein ``.mxp``-Paket."""
    manifest = load_manifest(plugin_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    target = out_dir / f"{manifest.id}-{manifest.plugin.version}.mxp"
    skip = {"__pycache__", ".git", ".venv", ".mypy_cache", ".ruff_cache", ".pytest_cache"}
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(plugin_dir.rglob("*")):
            if path.is_file() and not (set(path.relative_to(plugin_dir).parts) & skip):
                archive.write(path, path.relative_to(plugin_dir).as_posix())
    return target


class Installer:
    def __init__(self, data_dir: Path) -> None:
        self.plugins_dir = data_dir / "plugins"
        self.deps_dir = data_dir / "deps"
        self.plugins_dir.mkdir(parents=True, exist_ok=True)

    # --- Abfragen ---------------------------------------------------------------

    def current_dir(self, plugin_id: str) -> Path | None:
        link = self.plugins_dir / plugin_id / "current"
        return link.resolve() if link.exists() else None

    def installed(self) -> dict[str, Path]:
        result: dict[str, Path] = {}
        for entry in sorted(self.plugins_dir.iterdir()):
            current = self.current_dir(entry.name)
            if current is not None and (current / MANIFEST_NAME).is_file():
                result[entry.name] = current
        return result

    # --- Installation -----------------------------------------------------------

    def install_package(self, package: Path, expected_sha256: str | None = None) -> PluginManifest:
        """Installiert ein ``.mxp``-Paket. Prüft Hash, Pfade und Manifest."""
        if package.stat().st_size > MAX_PACKAGE_BYTES:
            raise InstallError("Paket ist zu groß")
        if expected_sha256 and sha256_file(package) != expected_sha256.lower():
            raise InstallError("SHA-256 des Pakets stimmt nicht mit dem Index überein")
        with tempfile.TemporaryDirectory(prefix="pixelwand-install-") as tmp:
            staging = Path(tmp) / "plugin"
            staging.mkdir()
            try:
                with zipfile.ZipFile(package) as archive:
                    total = 0
                    for info in archive.infolist():
                        name = Path(info.filename)
                        if name.is_absolute() or ".." in name.parts:
                            raise InstallError(f"Unsicherer Pfad im Paket: {info.filename}")
                        if (info.external_attr >> 16) & 0o170000 == 0o120000:
                            raise InstallError(f"Symbolische Links sind nicht erlaubt: {info.filename}")
                        total += info.file_size
                        if total > MAX_PACKAGE_BYTES:
                            raise InstallError("Entpackter Inhalt ist zu groß")
                    archive.extractall(staging)
            except zipfile.BadZipFile as exc:
                raise InstallError("Paket ist kein gültiges ZIP-Archiv") from exc
            root = staging
            if not (root / MANIFEST_NAME).exists():
                children = [c for c in staging.iterdir() if c.is_dir()]
                if len(children) == 1 and (children[0] / MANIFEST_NAME).exists():
                    root = children[0]
            return self.install_dir(root)

    def read_package_manifest(self, package: Path) -> PluginManifest:
        """Liest das Manifest aus einem ``.mxp``-Paket, ohne es zu installieren."""
        try:
            with zipfile.ZipFile(package) as archive:
                names = [
                    n
                    for n in archive.namelist()
                    if n == MANIFEST_NAME or (n.count("/") == 1 and n.endswith("/" + MANIFEST_NAME))
                ]
                if not names:
                    raise InstallError(f"{MANIFEST_NAME} fehlt im Paket")
                with tempfile.TemporaryDirectory(prefix="pixelwand-manifest-") as tmp:
                    (Path(tmp) / MANIFEST_NAME).write_bytes(archive.read(min(names, key=len)))
                    return load_manifest(Path(tmp))
        except zipfile.BadZipFile as exc:
            raise InstallError("Paket ist kein gültiges ZIP-Archiv") from exc
        except ManifestError as exc:
            raise InstallError(str(exc)) from exc

    def install_dir(self, source: Path) -> PluginManifest:
        """Installiert aus einem Ordner (Kopie). Die bisherige Version bleibt für ein Rollback erhalten."""
        try:
            manifest = load_manifest(source)
        except ManifestError as exc:
            raise InstallError(str(exc)) from exc
        if not manifest.api_compatible:
            raise InstallError(f"Plugin verlangt API {manifest.plugin.api}, vorhanden ist eine andere Version")
        base = self.plugins_dir / manifest.id
        target = base / manifest.plugin.version
        previous = self.current_dir(manifest.id)
        if target.exists():
            shutil.rmtree(target)
        base.mkdir(parents=True, exist_ok=True)
        shutil.copytree(source, target, ignore=shutil.ignore_patterns("__pycache__", ".git", ".venv"))
        try:
            self._install_requirements(manifest)
        except InstallError:
            shutil.rmtree(target, ignore_errors=True)
            raise
        self._switch(manifest.id, target)
        self._prune(manifest.id, keep={target, previous} if previous else {target})
        log.info("Plugin %s %s installiert", manifest.id, manifest.plugin.version)
        return manifest

    def _install_requirements(self, manifest: PluginManifest) -> None:
        if not manifest.python.requires:
            return
        deps = self.deps_dir / manifest.id
        deps.mkdir(parents=True, exist_ok=True)
        uv = shutil.which("uv")
        command = (
            [
                uv,
                "pip",
                "install",
                "--python",
                sys.executable,
                "--target",
                str(deps),
                *manifest.python.requires,
            ]
            if uv
            else [sys.executable, "-m", "pip", "install", "--target", str(deps), *manifest.python.requires]
        )
        result = subprocess.run(command, capture_output=True, text=True, timeout=600, check=False)
        if result.returncode != 0:
            raise InstallError(f"Abhängigkeiten ließen sich nicht installieren:\n{result.stderr.strip()[-800:]}")

    def _switch(self, plugin_id: str, target: Path) -> None:
        link = self.plugins_dir / plugin_id / "current"
        temp = link.with_name("current.new")
        if temp.is_symlink() or temp.exists():
            temp.unlink()
        temp.symlink_to(target.name)
        temp.replace(link)

    def _prune(self, plugin_id: str, keep: set[Path]) -> None:
        base = self.plugins_dir / plugin_id
        keep_resolved = {p.resolve() for p in keep}
        for entry in base.iterdir():
            if entry.is_dir() and not entry.is_symlink() and entry.resolve() not in keep_resolved:
                shutil.rmtree(entry, ignore_errors=True)

    def rollback(self, plugin_id: str) -> PluginManifest:
        """Schaltet auf die zuvor installierte Version zurück."""
        base = self.plugins_dir / plugin_id
        current = self.current_dir(plugin_id)
        others = [d for d in base.iterdir() if d.is_dir() and not d.is_symlink() and d.resolve() != current]
        if not others:
            raise InstallError(f"Für {plugin_id} gibt es keine frühere Version")
        target = max(others, key=lambda d: d.stat().st_mtime)
        self._switch(plugin_id, target)
        return load_manifest(target)

    def remove(self, plugin_id: str) -> None:
        base = self.plugins_dir / plugin_id
        if not base.exists():
            raise InstallError(f"Plugin {plugin_id} ist nicht installiert")
        shutil.rmtree(base)
        shutil.rmtree(self.deps_dir / plugin_id, ignore_errors=True)
        log.info("Plugin %s entfernt", plugin_id)
