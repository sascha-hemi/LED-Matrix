"""Updates für Pixelwand selbst.

Zwei Rollen mit getrennten Rechten:

* Der **Dienst** prüft nur, ob es eine neuere Version gibt, und legt auf Wunsch eine Anforderungsdatei ab.
* Der **Helfer** (``pixelwand self-update apply``, unter systemd als root) lädt das Paket, prüft Signatur und
  Hash, sichert die laufende Version, installiert, testet, startet den Dienst neu und rollt bei Problemen
  zurück. Er vertraut nur seiner eigenen Einstellungsdatei, nicht dem Inhalt der Anforderung.
"""

from __future__ import annotations

import asyncio
import contextlib
import fcntl
import hashlib
import importlib.metadata
import importlib.util
import json
import logging
import os
import re
import shutil
import ssl
import subprocess
import sys
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urljoin

import aiohttp
import yaml
from packaging.specifiers import InvalidSpecifier, SpecifierSet
from packaging.version import InvalidVersion, Version
from pydantic import BaseModel, ConfigDict, Field, ValidationError

import pixelwand
from pixelwand.plugins.signing import SignatureError, verify_minisign

log = logging.getLogger(__name__)

PACKAGES = ("pixelwand", "pixelwand_sdk")
WHEEL_NAME = re.compile(r"^pixelwand-[0-9A-Za-z.+_]+-[0-9A-Za-z._]+-[0-9A-Za-z._]+-[0-9A-Za-z._]+\.whl$")
HTTP_TIMEOUT = aiohttp.ClientTimeout(total=300)
MAX_WHEEL_BYTES = 100 * 1024 * 1024
REQUEST_MAX_AGE = 20 * 60.0
SUPERVISE_SECONDS = 45.0
HELPER_ENV = "PIXELWAND_UPDATE_HELPER"  # "systemd": eine Path-Unit startet den Helfer
STATE_ENV = "PIXELWAND_UPDATE_STATE"
UNIT_ENV = "PIXELWAND_UNIT"


class SelfUpdateError(Exception):
    """Update nicht möglich."""


class UpdateSettings(BaseModel):
    """Inhalt von ``update.yaml``. Auf dem Gerät gehört die Datei root und ist für den Dienst nur lesbar."""

    model_config = ConfigDict(extra="forbid")

    manifest_url: str
    key: str | None = None
    check_interval_hours: float = Field(24.0, ge=0.25, le=720)
    allow_prerelease: bool = False

    @property
    def remote(self) -> bool:
        return "://" in self.manifest_url


@dataclass
class Release:
    version: str
    url: str
    sha256: str
    requires_python: str = ">=3.11"
    notes: str = ""
    date: str = ""


def load_settings(path: Path) -> UpdateSettings | None:
    """Liest die Einstellungen. ``None``, wenn die Datei fehlt (Updates nicht eingerichtet)."""
    if not path.is_file():
        return None
    try:
        settings = UpdateSettings.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")) or {})
    except (yaml.YAMLError, ValidationError) as exc:
        raise SelfUpdateError(f"{path} ist ungültig: {exc}") from exc
    if settings.remote:
        if not settings.manifest_url.startswith("https://"):
            raise SelfUpdateError("manifest_url muss https:// verwenden oder ein lokaler Pfad sein")
        if not settings.key:
            raise SelfUpdateError("Für eine entfernte Quelle ist ein Signaturschlüssel ('key') Pflicht")
    return settings


def default_settings_path(config_dir: Path) -> Path:
    return config_dir.resolve().parent / "update.yaml"


def parse_manifest(data: bytes) -> list[Release]:
    try:
        raw = json.loads(data)
        releases = []
        for item in raw["releases"]:
            release = Release(
                version=str(item["version"]),
                url=str(item["url"]),
                sha256=str(item["sha256"]).lower(),
                requires_python=str(item.get("requires_python", ">=3.11")),
                notes=str(item.get("notes", "")),
                date=str(item.get("date", "")),
            )
            Version(release.version)
            SpecifierSet(release.requires_python)
            if not re.fullmatch(r"[0-9a-f]{64}", release.sha256):
                raise ValueError("sha256 ungültig")
            releases.append(release)
    except (KeyError, TypeError, ValueError, InvalidVersion, InvalidSpecifier) as exc:
        raise SelfUpdateError(f"Release-Liste ist ungültig: {exc}") from exc
    return releases


async def fetch_manifest(settings: UpdateSettings) -> list[Release]:
    """Lädt die Release-Liste und prüft bei gesetztem Schlüssel ihre minisign-Signatur."""
    if settings.remote:
        context = ssl.create_default_context()
        try:
            async with aiohttp.ClientSession(timeout=HTTP_TIMEOUT) as session:
                async with session.get(settings.manifest_url, ssl=context) as response:
                    response.raise_for_status()
                    data = await response.read()
                async with session.get(settings.manifest_url + ".minisig", ssl=context) as response:
                    response.raise_for_status()
                    signature = await response.text()
        except (aiohttp.ClientError, TimeoutError) as exc:
            raise SelfUpdateError(f"Release-Liste nicht erreichbar: {exc}") from exc
    else:
        path = Path(settings.manifest_url)
        try:
            data = path.read_bytes()
            signature = Path(str(path) + ".minisig").read_text(encoding="utf-8") if settings.key else ""
        except OSError as exc:
            raise SelfUpdateError(f"Release-Liste nicht lesbar: {exc}") from exc
    if settings.key:
        try:
            verify_minisign(data, signature, settings.key)
        except SignatureError as exc:
            raise SelfUpdateError(f"Signatur der Release-Liste ungültig: {exc}") from exc
    return parse_manifest(data)


def pick_release(releases: list[Release], current: str, allow_prerelease: bool = False) -> Release | None:
    """Neueste Version, die neuer als ``current`` ist und zur laufenden Python-Version passt."""
    python = ".".join(str(part) for part in sys.version_info[:3])
    candidates = [
        r
        for r in releases
        if Version(r.version) > Version(current)
        and (allow_prerelease or not Version(r.version).is_prerelease)
        and SpecifierSet(r.requires_python).contains(python)
    ]
    return max(candidates, key=lambda r: Version(r.version)) if candidates else None


def _wheel_source(settings: UpdateSettings, release: Release) -> str:
    if settings.remote:
        url = urljoin(settings.manifest_url, release.url)
        if not url.startswith("https://"):
            raise SelfUpdateError("Paket-URLs müssen https:// verwenden")
        return url
    path = Path(release.url)
    return str(path if path.is_absolute() else Path(settings.manifest_url).parent / path)


async def download_wheel(settings: UpdateSettings, release: Release, cache: Path) -> Path:
    """Lädt das Paket in den Cache und prüft den SHA-256 aus der (signierten) Release-Liste."""
    source = _wheel_source(settings, release)
    name = source.rsplit("/", 1)[-1]
    if not WHEEL_NAME.fullmatch(name):
        raise SelfUpdateError(f"Unerwarteter Paketname: {name}")
    cache.mkdir(parents=True, exist_ok=True)
    target = cache / name
    if settings.remote:
        try:
            async with (
                aiohttp.ClientSession(timeout=HTTP_TIMEOUT) as session,
                session.get(source, ssl=ssl.create_default_context()) as response,
            ):
                response.raise_for_status()
                data = await response.content.read(MAX_WHEEL_BYTES + 1)
        except (aiohttp.ClientError, TimeoutError) as exc:
            raise SelfUpdateError(f"Download fehlgeschlagen: {exc}") from exc
        if len(data) > MAX_WHEEL_BYTES:
            raise SelfUpdateError("Paket ist zu groß")
        target.write_bytes(data)
    else:
        try:
            shutil.copyfile(source, target)
        except OSError as exc:
            raise SelfUpdateError(f"Paket nicht lesbar: {exc}") from exc
    if hashlib.sha256(target.read_bytes()).hexdigest() != release.sha256:
        target.unlink(missing_ok=True)
        raise SelfUpdateError("SHA-256 des Pakets stimmt nicht mit der Release-Liste überein")
    return target


# --- Installation (Helfer) -------------------------------------------------------------


def install_kind() -> tuple[bool, str]:
    """``(aktualisierbar, Begründung)`` für die laufende Installation."""
    try:
        dist = importlib.metadata.distribution("pixelwand")
    except importlib.metadata.PackageNotFoundError:
        return False, "Pixelwand ist nicht als Paket installiert"
    direct = dist.read_text("direct_url.json")
    if direct and json.loads(direct).get("dir_info", {}).get("editable"):
        return False, "Entwicklungsinstallation: Aktualisierung über git"
    return True, ""


def site_packages() -> Path:
    return Path(pixelwand.__file__).resolve().parent.parent


def _package_entries(directory: Path) -> list[Path]:
    entries = [directory / name for name in PACKAGES if (directory / name).is_dir()]
    return entries + sorted(directory.glob("pixelwand-*.dist-info"))


def backup_install(site: Path, backup: Path) -> None:
    """Sichert die Paketordner der laufenden Version."""
    if backup.exists():
        shutil.rmtree(backup)
    backup.mkdir(parents=True)
    for entry in _package_entries(site):
        shutil.copytree(entry, backup / entry.name, symlinks=True)


def restore_install(site: Path, backup: Path) -> None:
    """Ersetzt die installierten Paketordner durch die Sicherung."""
    if not any(backup.iterdir()):
        raise SelfUpdateError("Sicherung ist leer")
    for entry in _package_entries(site):
        shutil.rmtree(entry)
    for entry in backup.iterdir():
        shutil.copytree(entry, site / entry.name, symlinks=True)


@dataclass
class Result:
    time: float
    ok: bool
    previous: str
    version: str
    rolled_back: bool = False
    message: str = ""


def read_result(state_dir: Path) -> Result | None:
    try:
        return Result(**json.loads((state_dir / "result.json").read_text(encoding="utf-8")))
    except (OSError, ValueError, TypeError):
        return None


def _write_result(state_dir: Path, result: Result) -> None:
    state_dir.mkdir(parents=True, exist_ok=True)
    path = state_dir / "result.json"
    path.write_text(json.dumps(asdict(result), indent=2), encoding="utf-8")
    path.chmod(0o644)


class Updater:
    """Führt ein Update aus. Die äußeren Schritte sind Methoden, damit sie sich einzeln prüfen lassen."""

    def __init__(
        self,
        settings: UpdateSettings,
        config_dir: Path,
        state_dir: Path,
        restart: str = "none",
        python: str = sys.executable,
        site: Path | None = None,
        current: str = pixelwand.__version__,
    ) -> None:
        self.settings = settings
        self.config_dir = config_dir
        self.state_dir = state_dir
        self.restart_mode = restart
        self.python = python
        self.site = site or site_packages()
        self.current = current
        self.unit = os.environ.get(UNIT_ENV, "pixelwand.service")

    # --- einzelne Schritte --------------------------------------------------------

    def _run(self, command: list[str], timeout: float = 900) -> subprocess.CompletedProcess[str]:
        return subprocess.run(command, capture_output=True, text=True, timeout=timeout, check=False)

    def install_wheel(self, wheel: Path) -> None:
        if importlib.util.find_spec("pip") is not None:
            command = [self.python, "-m", "pip", "install", "--upgrade", "--no-input", str(wheel)]
        elif shutil.which("uv"):
            command = [shutil.which("uv") or "uv", "pip", "install", "--python", self.python, "--upgrade", str(wheel)]
        else:
            raise SelfUpdateError("Weder pip noch uv gefunden")
        result = self._run(command)
        if result.returncode != 0:
            raise SelfUpdateError("Installation fehlgeschlagen: " + result.stderr.strip()[-600:])

    def installed_version(self) -> str:
        result = self._run([self.python, "-c", "import pixelwand; print(pixelwand.__version__)"], timeout=60)
        return result.stdout.strip() if result.returncode == 0 else ""

    def health_check(self, version: str) -> str | None:
        """Startet die neue Version in einem eigenen Prozess und prüft die vorhandene Konfiguration."""
        installed = self.installed_version()
        if installed != version:
            return f"Nach der Installation meldet sich Version '{installed or 'unbekannt'}' statt {version}"
        command = [self.python, "-m", "pixelwand", "config", "validate", "--config", str(self.config_dir)]
        result = self._run(command, timeout=180)
        if result.returncode != 0:
            lines = (result.stderr.strip() or result.stdout.strip()).splitlines()
            return "Konfigurationsprüfung mit der neuen Version schlägt fehl: " + (lines[-1] if lines else "?")
        return None

    def _main_pid(self) -> str:
        return self._run(["systemctl", "show", "-p", "MainPID", "--value", self.unit], timeout=30).stdout.strip()

    def restart_service(self) -> str | None:
        """Startet den Dienst neu und beobachtet ihn. Liefert die Fehlermeldung oder ``None``."""
        if self.restart_mode != "systemd":
            return None
        result = self._run(["systemctl", "restart", self.unit], timeout=180)
        if result.returncode != 0:
            return "Dienst startet mit der neuen Version nicht: " + result.stderr.strip()[-300:]
        pid = self._main_pid()
        time.sleep(SUPERVISE_SECONDS)
        active = self._run(["systemctl", "is-active", self.unit], timeout=30).stdout.strip()
        if active != "active" or pid in ("", "0") or self._main_pid() != pid:
            return f"Dienst läuft mit der neuen Version nicht stabil (Zustand: {active or 'unbekannt'})"
        return None

    # --- Ablauf -------------------------------------------------------------------

    def apply(self) -> Result:
        """Kompletter Ablauf mit Sperre, Sicherung, Test und Zurückrollen. Schreibt ``result.json``."""
        self.state_dir.mkdir(parents=True, exist_ok=True)
        with (self.state_dir / "lock").open("w") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as exc:
                raise SelfUpdateError("Es läuft bereits ein Update") from exc
            try:
                result = self._apply()
            except SelfUpdateError as exc:
                result = Result(time.time(), False, self.current, self.current, False, str(exc))
            _write_result(self.state_dir, result)
            return result

    def _apply(self) -> Result:
        supported, reason = install_kind()
        if not supported and self.site == site_packages():
            raise SelfUpdateError(reason)
        release = pick_release(asyncio.run(fetch_manifest(self.settings)), self.current, self.settings.allow_prerelease)
        if release is None:
            return Result(time.time(), True, self.current, self.current, False, "Pixelwand ist aktuell")
        wheel = asyncio.run(download_wheel(self.settings, release, self.state_dir / "cache"))
        backup = self.state_dir / "backup"
        backup_install(self.site, backup)
        log.info("Installiere pixelwand %s (bisher %s)", release.version, self.current)

        def rollback(problem: str) -> Result:
            log.error("Update auf %s fehlgeschlagen: %s", release.version, problem)
            try:
                restore_install(self.site, backup)
            except (OSError, SelfUpdateError) as exc:
                return Result(
                    time.time(),
                    False,
                    self.current,
                    release.version,
                    False,
                    f"{problem}. Zurückrollen fehlgeschlagen: {exc}",
                )
            restart_problem = self.restart_service() if self.restart_mode == "systemd" else None
            note = f" Neustart der alten Version fehlgeschlagen: {restart_problem}" if restart_problem else ""
            return Result(
                time.time(),
                False,
                self.current,
                release.version,
                True,
                f"{problem}. Zurückgerollt auf {self.current}.{note}",
            )

        try:
            self.install_wheel(wheel)
        except SelfUpdateError as exc:
            return rollback(str(exc))
        problem = self.health_check(release.version)
        if problem:
            return rollback(problem)
        problem = self.restart_service()
        if problem:
            return rollback(problem)
        return Result(time.time(), True, self.current, release.version, False, f"Aktualisiert auf {release.version}")


# --- Dienstseite -----------------------------------------------------------------------


class SelfUpdateService:
    """Läuft im Dienst: prüft auf neue Versionen und stößt den Helfer an."""

    def __init__(self, settings_path: Path, config_dir: Path, data_dir: Callable[[], Path]) -> None:
        self._settings_path = settings_path
        self._config_dir = config_dir
        self._data_dir = data_dir
        self.available: Release | None = None
        self.last_check: float | None = None
        self.error: str | None = None
        self.restart_requested = asyncio.Event()
        self._helper: asyncio.Task[None] | None = None

    @property
    def state_dir(self) -> Path:
        override = os.environ.get(STATE_ENV)
        return Path(override) if override else self._data_dir() / "self-update"

    @property
    def _request_file(self) -> Path:
        return self._data_dir() / "self-update" / "request"

    def _settings(self) -> UpdateSettings | None:
        return load_settings(self._settings_path)

    @property
    def in_progress(self) -> bool:
        try:
            requested = self._request_file.stat().st_mtime
        except OSError:
            return False
        if time.time() - requested > REQUEST_MAX_AGE:
            return False
        result = read_result(self.state_dir)
        return result is None or result.time < requested

    def status(self) -> dict[str, Any]:
        supported, reason = install_kind()
        configured = True
        try:
            configured = self._settings() is not None
        except SelfUpdateError as exc:
            self.error = str(exc)
        result = read_result(self.state_dir)
        return {
            "configured": configured,
            "supported": supported,
            "reason": reason,
            "installed": pixelwand.__version__,
            "latest": self.available.version if self.available else pixelwand.__version__,
            "notes": self.available.notes if self.available else "",
            "update_available": self.available is not None,
            "in_progress": self.in_progress,
            "last_check": self.last_check,
            "last_result": asdict(result) if result else None,
            "error": self.error,
        }

    async def check(self) -> Release | None:
        """Lädt die Release-Liste und merkt sich die neueste passende Version."""
        try:
            settings = self._settings()
            if settings is None:
                self.available = None
                return None
            releases = await fetch_manifest(settings)
            self.available = pick_release(releases, pixelwand.__version__, settings.allow_prerelease)
            self.error = None
        except SelfUpdateError as exc:
            self.error = str(exc)
            self.available = None
        self.last_check = time.time()
        return self.available

    async def install(self) -> None:
        """Fordert das Update an. Unter systemd übernimmt eine Path-Unit, sonst startet der Dienst den Helfer selbst."""
        if self.available is None:
            raise SelfUpdateError("Es liegt kein Update vor")
        if self.in_progress:
            raise SelfUpdateError("Es läuft bereits ein Update")
        supported, reason = install_kind()
        if not supported:
            raise SelfUpdateError(reason)
        request = self._request_file
        try:
            request.parent.mkdir(parents=True, exist_ok=True)
            request.write_text(json.dumps({"requested_at": time.time(), "version": self.available.version}))
        except OSError as exc:
            raise SelfUpdateError(f"Anforderung ließ sich nicht ablegen: {exc}") from exc
        if os.environ.get(HELPER_ENV) == "systemd":
            return
        if not os.access(site_packages(), os.W_OK):
            request.unlink(missing_ok=True)
            raise SelfUpdateError(
                "Der Dienst darf seine Installation nicht ändern und es ist kein Update-Helfer eingerichtet"
            )
        self._helper = asyncio.create_task(self._run_helper())

    async def _run_helper(self) -> None:
        command = [sys.executable, "-m", "pixelwand", "self-update", "apply", "--config", str(self._config_dir)]
        command += ["--settings", str(self._settings_path), "--state-dir", str(self.state_dir)]
        process = await asyncio.create_subprocess_exec(*command)
        await process.wait()
        with contextlib.suppress(OSError):
            self._request_file.unlink()
        result = read_result(self.state_dir)
        if result is not None and result.ok and result.version != pixelwand.__version__:
            log.info("Pixelwand %s installiert, starte neu", result.version)
            self.restart_requested.set()
        elif result is not None:
            log.error("Update fehlgeschlagen: %s", result.message)

    async def loop(self) -> None:
        await asyncio.sleep(10)
        while True:
            interval = 24.0
            try:
                settings = self._settings()
                if settings is not None:
                    interval = settings.check_interval_hours
                    await self.check()
            except SelfUpdateError as exc:
                self.error = str(exc)
            await asyncio.sleep(interval * 3600.0)


# --- Veröffentlichen -------------------------------------------------------------------


def add_release(manifest: Path, wheel: Path, url: str | None, notes: str, requires_python: str, date: str) -> Release:
    """Trägt ein gebautes Paket in die Release-Liste ein (legt sie bei Bedarf an)."""
    match = re.fullmatch(r"pixelwand-([^-]+)-.+\.whl", wheel.name)
    if not match or not WHEEL_NAME.fullmatch(wheel.name):
        raise SelfUpdateError(f"{wheel.name} ist kein pixelwand-Paket")
    release = Release(
        version=match.group(1),
        url=url or wheel.name,
        sha256=hashlib.sha256(wheel.read_bytes()).hexdigest(),
        requires_python=requires_python,
        notes=notes,
        date=date,
    )
    data = json.loads(manifest.read_text(encoding="utf-8")) if manifest.exists() else {"releases": []}
    data["releases"] = [r for r in data["releases"] if r.get("version") != release.version] + [asdict(release)]
    data["releases"].sort(key=lambda r: Version(r["version"]))
    manifest.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return release
