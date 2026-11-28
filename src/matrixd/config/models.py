"""Konfigurationsmodelle (pydantic). Unbekannte Schlüssel sind Fehler."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


# --- Anzeige ---------------------------------------------------------------------


class HardwareConfig(Model):
    mapping: str = "regular"
    slowdown_gpio: int = Field(3, ge=0, le=5)
    pwm_bits: int = Field(8, ge=1, le=11)
    pwm_lsb_nanoseconds: int = Field(130, ge=50, le=3000)
    limit_refresh_hz: int = Field(0, ge=0)
    brightness: int = Field(70, ge=1, le=100)
    chain_order: Literal["far_first", "near_first"] = "far_first"
    led_rgb_sequence: str = "RGB"
    drop_privileges: bool = True


class PanelType(Model):
    rows: int = Field(64, ge=8)
    cols: int = Field(64, ge=8)
    row_addr_type: int = 0
    multiplexing: int = 0
    panel_type: str = ""


class PanelConfig(Model):
    output: int = Field(ge=0, le=2)
    index: int = Field(ge=0)
    x: int = Field(ge=0)
    y: int = Field(ge=0)
    rotate: Literal[0, 90, 180, 270] = 0
    flip: Literal["h", "v"] | None = None


class LayoutPreset(Model):
    preset: Literal["grid"] = "grid"
    columns: int = Field(ge=1)
    rows: int = Field(ge=1)
    wiring: Literal["rows", "rows-serpentine", "columns", "columns-serpentine"] = "rows"
    outputs: int = Field(1, ge=1, le=3)


class PowerCalibration(Model):
    watts_per_panel_white: float = Field(40.0, gt=0)
    idle_watts_per_panel: float = Field(1.5, ge=0)


class PowerSupply(Model):
    name: str
    panels: list[int]
    max_watts: float = Field(gt=0)


class PowerConfig(Model):
    enabled: bool = True
    max_watts: float = Field(180.0, gt=0)
    calibration: PowerCalibration = PowerCalibration()
    supplies: list[PowerSupply] = []


class OutputConfig(Model):
    type: Literal["hub75", "simulator", "webpreview", "null"]
    fps: int = Field(15, ge=1, le=60)
    scale: int = Field(4, ge=1, le=16)


class DisplayConfig(Model):
    hardware: HardwareConfig = HardwareConfig()
    panel_type: PanelType = PanelType()
    panels: list[PanelConfig] = []
    layout: LayoutPreset | None = None
    power: PowerConfig = PowerConfig()
    outputs: list[OutputConfig] = [OutputConfig(type="webpreview")]
    fps: int = Field(60, ge=1, le=120)

    @model_validator(mode="after")
    def _panels_or_preset(self) -> DisplayConfig:
        if self.panels and self.layout:
            raise ValueError("Entweder 'panels' oder 'layout' angeben, nicht beides")
        if not self.panels and not self.layout:
            raise ValueError("'panels' oder 'layout' muss angegeben sein")
        return self


# --- Playlists, Zeitplan, Regeln ---------------------------------------------------


class TransitionConfig(Model):
    type: str = "core.fade"
    duration: float = Field(0.6, ge=0, le=10)
    options: dict[str, Any] = {}


class PlaylistItem(Model):
    scene: str
    duration: float = Field(20.0, ge=0)
    when: str | None = None


class Playlist(Model):
    items: list[PlaylistItem] = Field(min_length=1)
    transition: TransitionConfig = TransitionConfig()
    brightness: int | None = Field(None, ge=1, le=100)
    shuffle: bool = False


def _parse_hhmm(value: str) -> int:
    hours, _, minutes = value.partition(":")
    h, m = int(hours), int(minutes or 0)
    if not (0 <= h <= 23 and 0 <= m <= 59):
        raise ValueError(f"Ungültige Uhrzeit: {value!r}")
    return h * 60 + m


class ScheduleEntry(Model):
    between: tuple[str, str]
    playlist: str
    days: list[Literal["mon", "tue", "wed", "thu", "fri", "sat", "sun"]] | None = None
    when: str | None = None

    @field_validator("between")
    @classmethod
    def _check_times(cls, value: tuple[str, str]) -> tuple[str, str]:
        _parse_hhmm(value[0])
        _parse_hhmm(value[1])
        return value

    def minutes(self) -> tuple[int, int]:
        return (_parse_hhmm(self.between[0]), _parse_hhmm(self.between[1]))


class Trigger(Model):
    state: str | None = None
    from_: str | None = Field(None, alias="from")
    to: str | None = None
    event: str | None = None
    time: str | None = None

    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    @model_validator(mode="after")
    def _one_kind(self) -> Trigger:
        kinds = [k for k in (self.state, self.event, self.time) if k is not None]
        if len(kinds) != 1:
            raise ValueError("Trigger braucht genau eines von: state, event, time")
        if self.time is not None:
            _parse_hhmm(self.time)
        return self


class Action(Model):
    show: str | None = None
    duration: float | None = Field(None, ge=0)
    priority: int = 5
    notify: str | dict[str, Any] | None = None
    brightness: int | None = Field(None, ge=1, le=100)
    power: bool | None = None
    playlist: str | None = None
    next: bool | None = None


class Rule(Model):
    name: str | None = None
    trigger: Trigger
    condition: str | None = None
    action: Action


# --- Integrationen -----------------------------------------------------------------


class HomeAssistantConfig(Model):
    url: str
    token: str
    ca_file: Path | None = None
    verify_ssl: bool = True


class MqttTls(Model):
    ca_file: Path
    cert_file: Path | None = None
    key_file: Path | None = None
    key_password: str | None = None
    min_version: Literal["TLSv1.2", "TLSv1.3"] = "TLSv1.2"
    verify_hostname: bool = True

    @model_validator(mode="after")
    def _cert_and_key(self) -> MqttTls:
        if (self.cert_file is None) != (self.key_file is None):
            raise ValueError("cert_file und key_file gehören zusammen")
        return self


class MqttConfig(Model):
    host: str
    port: int = 8883
    device_id: str = Field("matrix", pattern=r"^[a-z0-9_-]+$")
    device_name: str = "LED-Matrix"
    client_id: str | None = None
    tls: MqttTls | None = None
    username: str | None = None
    password: str | None = None
    discovery_prefix: str = "homeassistant"
    allow_insecure: bool = False

    @model_validator(mode="after")
    def _require_tls(self) -> MqttConfig:
        if self.tls is None and not self.allow_insecure:
            raise ValueError("MQTT ohne TLS ist nur mit 'allow_insecure: true' erlaubt (nicht empfohlen)")
        return self


class WebConfig(Model):
    enabled: bool = True
    host: str = "127.0.0.1"
    port: int = 8080
    auth_token: str | None = None
    ssl_certfile: Path | None = None
    ssl_keyfile: Path | None = None


class PluginSource(Model):
    name: str
    url: str | None = None
    path: Path | None = None
    key: str | None = None

    @model_validator(mode="after")
    def _url_or_path(self) -> PluginSource:
        if (self.url is None) == (self.path is None):
            raise ValueError("Quelle braucht genau eines von: url, path")
        return self


class PluginsConfig(Model):
    sources: list[PluginSource] = []
    auto_update: Literal["off", "notify", "minor", "all"] = "notify"
    update_interval_hours: float = Field(12.0, ge=0.25, le=720)
    dirs: list[Path] = []
    data_dir: Path = Path("var")
    isolate: bool = True


# --- Wurzel ------------------------------------------------------------------------


class Config(Model):
    display: DisplayConfig
    scenes: dict[str, dict[str, Any]] = {}
    playlists: dict[str, Playlist] = {}
    schedule: list[ScheduleEntry] = []
    rules: list[Rule] = []
    default_playlist: str | None = None
    homeassistant: HomeAssistantConfig | None = None
    mqtt: MqttConfig | None = None
    web: WebConfig = WebConfig()
    plugins: PluginsConfig = PluginsConfig()
    dev_states: dict[str, Any] = {}
    assets_dir: Path = Path("assets")

    @model_validator(mode="after")
    def _references(self) -> Config:
        for name, scene in self.scenes.items():
            if "type" not in scene:
                raise ValueError(f"Szene '{name}' hat keinen 'type'")
        for pname, playlist in self.playlists.items():
            for item in playlist.items:
                if item.scene not in self.scenes:
                    raise ValueError(f"Playlist '{pname}' verweist auf unbekannte Szene '{item.scene}'")
        for entry in self.schedule:
            if entry.playlist not in self.playlists:
                raise ValueError(f"Zeitplan verweist auf unbekannte Playlist '{entry.playlist}'")
        if self.default_playlist and self.default_playlist not in self.playlists:
            raise ValueError(f"default_playlist '{self.default_playlist}' existiert nicht")
        for rule in self.rules:
            if rule.action.show and rule.action.show not in self.scenes:
                raise ValueError(f"Regel verweist auf unbekannte Szene '{rule.action.show}'")
            if rule.action.playlist and rule.action.playlist not in ("auto", *self.playlists):
                raise ValueError(f"Regel verweist auf unbekannte Playlist '{rule.action.playlist}'")
        return self
