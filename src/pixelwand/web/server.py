"""Web-UI und REST-API."""

from __future__ import annotations

import asyncio
import hmac
from pathlib import Path
from typing import TYPE_CHECKING, Any

from fastapi import Depends, FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

import pixelwand
from pixelwand.layout import LayoutError
from pixelwand.plugins import ComponentError
from pixelwand.plugins.installer import InstallError
from pixelwand.plugins.store import StoreError
from pixelwand.plugins.updates import PermissionsRequired, UpdateError
from pixelwand.selfupdate import SelfUpdateError

if TYPE_CHECKING:
    from pixelwand.app import App

STATIC = Path(__file__).parent / "static"


class ShowRequest(BaseModel):
    scene: str | None = None
    duration: float | None = Field(None, ge=0)
    priority: int = 5


class PlaylistRequest(BaseModel):
    name: str | None = None


class BrightnessRequest(BaseModel):
    value: int = Field(ge=1, le=100)


class SwitchRequest(BaseModel):
    on: bool


class PowerLimitRequest(BaseModel):
    enabled: bool | None = None
    max_watts: float | None = Field(None, gt=0)
    supplies: dict[str, float] = {}


class LayoutRequest(BaseModel):
    panels: list[dict[str, Any]] = Field(min_length=1)


class InstallRequest(BaseModel):
    id: str = ""
    accept_permissions: bool = False


def create_app(core: App) -> FastAPI:
    api = FastAPI(title="Pixelwand", docs_url="/api/docs", redoc_url=None)
    token = core.config.web.auth_token

    def authorized(candidate: str | None) -> bool:
        return token is None or (candidate is not None and hmac.compare_digest(candidate, token))

    def require_auth(request: Request) -> None:
        header = request.headers.get("authorization", "")
        if not authorized(header.removeprefix("Bearer ").strip() if header.startswith("Bearer ") else None):
            raise HTTPException(401, "Anmeldung erforderlich")

    guard = [Depends(require_auth)]

    def fail(exc: Exception, status: int = 400) -> HTTPException:
        message = exc.args[0] if isinstance(exc, KeyError) and exc.args else str(exc)
        return HTTPException(status, str(message))

    @api.get("/")
    def index() -> FileResponse:
        return FileResponse(STATIC / "index.html")

    @api.get("/api/auth")
    def auth_info() -> dict[str, bool]:
        return {"required": token is not None}

    # --- Wiedergabe ---------------------------------------------------------------

    @api.get("/api/status", dependencies=guard)
    def status() -> dict[str, Any]:
        data = core.player.status()
        data.update(
            scenes=list(core.config.scenes),
            playlists=list(core.config.playlists),
            homeassistant=None if core.ha_client is None else core.ha_client.connected,
            mqtt=None if core.mqtt_bridge is None else core.mqtt_bridge.connected,
            config_error=core.reload_error,
            updates_available=len(core.updates.available),
            self_update_available=core.self_update.available is not None,
            version=pixelwand.__version__,
        )
        return data

    @api.post("/api/show", dependencies=guard)
    def show(body: ShowRequest) -> dict[str, bool]:
        try:
            if body.scene is None:
                core.player.unpin()
            else:
                core.player.show(body.scene, body.duration, body.priority)
        except KeyError as exc:
            raise fail(exc, 404) from exc
        return {"ok": True}

    @api.post("/api/next", dependencies=guard)
    def next_scene() -> dict[str, bool]:
        core.player.next()
        return {"ok": True}

    @api.post("/api/playlist", dependencies=guard)
    def playlist(body: PlaylistRequest) -> dict[str, bool]:
        try:
            core.player.set_playlist(body.name)
        except KeyError as exc:
            raise fail(exc, 404) from exc
        return {"ok": True}

    @api.post("/api/brightness", dependencies=guard)
    def brightness(body: BrightnessRequest) -> dict[str, bool]:
        core.player.set_brightness(body.value)
        core.save_runtime()
        return {"ok": True}

    @api.post("/api/power", dependencies=guard)
    def power(body: SwitchRequest) -> dict[str, bool]:
        core.player.set_power(body.on)
        return {"ok": True}

    @api.post("/api/identify", dependencies=guard)
    def identify(body: SwitchRequest) -> dict[str, bool]:
        core.player.identify = body.on
        return {"ok": True}

    @api.post("/api/notify", dependencies=guard)
    def notify(body: dict[str, Any]) -> dict[str, bool]:
        try:
            core.player.notify(body)
        except (KeyError, ValueError, TypeError) as exc:
            raise fail(exc) from exc
        return {"ok": True}

    @api.post("/api/power-limit", dependencies=guard)
    def power_limit(body: PowerLimitRequest) -> dict[str, bool]:
        limiter = core.player.power
        unknown = set(body.supplies) - set(limiter.supply_limits)
        if unknown:
            raise HTTPException(404, f"Unbekanntes Netzteil: {', '.join(sorted(unknown))}")
        if any(watts <= 0 for watts in body.supplies.values()):
            raise HTTPException(400, "Limits müssen größer als 0 sein")
        if body.enabled is not None:
            limiter.enabled = body.enabled
        if body.max_watts is not None:
            limiter.max_watts = body.max_watts
        limiter.supply_limits.update(body.supplies)
        core.save_runtime()
        return {"ok": True}

    # --- Layout -------------------------------------------------------------------

    @api.get("/api/layout", dependencies=guard)
    def layout() -> dict[str, Any]:
        panel = core.config.display.panel_type
        return {
            "canvas": [core.layout.width, core.layout.height],
            "panel": [panel.cols, panel.rows],
            "panels": [
                {"output": p.output, "index": p.index, "x": p.x, "y": p.y, "rotate": p.rotate, "flip": p.flip}
                for p in core.layout.panels
            ],
        }

    @api.put("/api/layout", dependencies=guard)
    def save_layout(body: LayoutRequest) -> dict[str, bool]:
        try:
            core.save_layout(body.panels)
        except (LayoutError, ValueError) as exc:
            raise fail(exc) from exc
        return {"ok": True}

    @api.post("/api/reload", dependencies=guard)
    def reload() -> dict[str, Any]:
        return {"ok": core.reload(), "error": core.reload_error}

    # --- Plugins und Store --------------------------------------------------------

    @api.get("/api/plugins", dependencies=guard)
    def plugins() -> list[dict[str, Any]]:
        listing = core.plugins.describe()
        for item in listing:
            base = core.plugins.installer.plugins_dir / item["id"]
            versions = [d for d in base.iterdir() if d.is_dir() and not d.is_symlink()] if base.is_dir() else []
            item["can_rollback"] = len(versions) > 1
            info = core.updates.find(item["id"])
            item["update"] = (
                None
                if info is None
                else {
                    "latest": info.latest,
                    "new_permissions": info.new_permissions,
                    "failed": info.failed,
                    "automatic": info.automatic,
                }
            )
        return listing

    @api.post("/api/plugins/{plugin_id}/enabled", dependencies=guard)
    def plugin_enabled(plugin_id: str, body: SwitchRequest) -> dict[str, bool]:
        try:
            core.plugins.set_enabled(plugin_id, body.on)
        except ComponentError as exc:
            raise fail(exc) from exc
        core.reload()
        return {"ok": True}

    @api.delete("/api/plugins/{plugin_id}", dependencies=guard)
    def plugin_remove(plugin_id: str) -> dict[str, bool]:
        plugin = core.plugins.plugins.get(plugin_id)
        if plugin is not None and plugin.bundled:
            raise HTTPException(400, "Mitgelieferte Plugins lassen sich nicht entfernen")
        try:
            core.plugins.shutdown()
            core.plugins.installer.remove(plugin_id)
        except InstallError as exc:
            raise fail(exc, 404) from exc
        core.reload()
        return {"ok": True}

    @api.get("/api/store", dependencies=guard)
    def store(q: str = "") -> dict[str, Any]:
        installed = {pid: p.manifest.plugin.version for pid, p in core.plugins.plugins.items()}
        entries = []
        for entry in core.plugins.store.search(q):
            item = entry.as_dict()
            item["installed"] = installed.get(entry.id)
            entries.append(item)
        return {"entries": entries, "errors": core.plugins.store.errors}

    @api.post("/api/store/refresh", dependencies=guard)
    async def store_refresh() -> dict[str, Any]:
        await core.plugins.store.refresh()
        return {"ok": True, "errors": core.plugins.store.errors}

    @api.post("/api/store/install", dependencies=guard)
    async def store_install(body: InstallRequest) -> dict[str, Any]:
        entry = core.plugins.store.find(body.id)
        if entry is None:
            raise HTTPException(404, f"Plugin {body.id} steht in keinem Index")
        if entry.has_code and not body.accept_permissions:
            raise HTTPException(
                409,
                {
                    "message": "Dieses Plugin enthält Code. Berechtigungen bestätigen.",
                    "permissions": entry.permissions,
                },
            )
        try:
            package, sha256 = await core.plugins.store.fetch_package(entry)
            manifest = core.plugins.installer.install_package(package, sha256)
        except (StoreError, InstallError) as exc:
            raise fail(exc) from exc
        core.reload()
        core.updates.compute()
        return {"ok": True, "id": manifest.id, "version": manifest.plugin.version}

    # --- Updates ------------------------------------------------------------------

    @api.get("/api/updates", dependencies=guard)
    def updates() -> dict[str, Any]:
        return core.updates.status()

    @api.post("/api/updates/check", dependencies=guard)
    async def updates_check() -> dict[str, Any]:
        await core.updates.check()
        return {**core.updates.status(), "errors": core.plugins.store.errors}

    @api.post("/api/plugins/{plugin_id}/update", dependencies=guard)
    async def plugin_update(plugin_id: str, body: InstallRequest) -> dict[str, Any]:
        try:
            result = await core.updates.update(plugin_id, body.accept_permissions)
        except PermissionsRequired as exc:
            raise HTTPException(409, {"message": str(exc), "new_permissions": exc.added}) from exc
        except UpdateError as exc:
            raise fail(exc) from exc
        return {
            "ok": result.ok,
            "version": result.version,
            "previous": result.previous,
            "rolled_back": result.rolled_back,
            "message": result.message,
        }

    @api.get("/api/self-update", dependencies=guard)
    def self_update_status() -> dict[str, Any]:
        return core.self_update.status()

    @api.post("/api/self-update/check", dependencies=guard)
    async def self_update_check() -> dict[str, Any]:
        await core.self_update.check()
        return core.self_update.status()

    @api.post("/api/self-update/install", dependencies=guard)
    async def self_update_install() -> dict[str, Any]:
        try:
            await core.self_update.install()
        except SelfUpdateError as exc:
            raise fail(exc) from exc
        return core.self_update.status()

    @api.post("/api/plugins/{plugin_id}/rollback", dependencies=guard)
    def plugin_rollback(plugin_id: str) -> dict[str, Any]:
        try:
            core.plugins.shutdown()
            manifest = core.plugins.installer.rollback(plugin_id)
        except InstallError as exc:
            raise fail(exc) from exc
        core.reload()
        core.updates.compute()
        return {"ok": True, "version": manifest.plugin.version}

    # --- Vorschau -----------------------------------------------------------------

    @api.websocket("/ws/preview")
    async def preview(socket: WebSocket) -> None:
        if not authorized(socket.query_params.get("token")):
            await socket.close(code=4401)
            return
        await socket.accept()
        sequence = 0
        try:
            while True:
                output = core.preview
                if output is None:
                    await socket.close()
                    return
                try:
                    sequence, packet = await asyncio.wait_for(
                        output.next_packet(min(sequence, output.sequence)), timeout=2.0
                    )
                except TimeoutError:
                    continue  # Ausgabe wurde evtl. nach einem Neuladen ersetzt
                await socket.send_bytes(packet)
        except (WebSocketDisconnect, RuntimeError, asyncio.CancelledError):
            return  # Client weg oder Dienst fährt herunter

    return api
